"""Keep a coding thread going when its model hits a usage or rate limit.

A thread whose model runs out ("You've hit your Fable limit · resets Nov 17
at 12am") used to stop mid-task; the lead then opened a new thread on another
model and told it to read the old one. Now the SAME thread switches to the
next model of its CLI's fallback chain and resumes its own conversation, so
context, history and links stay in one place (``runner_cli.run_cli_turn``).

This module holds the parts that need no CLI process:

* :func:`limit_from_claude_line` / :func:`limit_from_codex_error` read the
  structured signals a CLI's stream carries (Claude Code's
  ``rate_limit_event`` with ``status: rejected``, the assistant message's
  ``error: rate_limit``, the result's ``api_error_status: 429``); text is only
  the fallback (:func:`detect`).
* :func:`chain_for` / :func:`candidates` decide where a thread goes next,
  from ``[agentic_ide] model_fallback_chains`` over :data:`DEFAULT_CHAINS`.
* :func:`note_limited` remembers which model is out until when, so a later
  turn does not walk into a model already known to be spent.
* The notice and report wording, in English; the chat translates the notice
  from its fields (``kind`` ``model_fallback`` / ``model_fallback_exhausted``).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

log = logging.getLogger(__name__)

#: The thread notice that says the thread moved on to another model.
NOTICE_KIND: Final[str] = "model_fallback"
#: The thread notice that says every model of the chain is limited.
EXHAUSTED_KIND: Final[str] = "model_fallback_exhausted"
#: The thread notice that says silent fallback from a subscription runner to a
#: meter-billed API provider was refused.
PAID_FALLBACK_BLOCKED_KIND: Final[str] = "paid_fallback_blocked"

#: Coding-CLI runners backed by a flat-rate subscription or seat login rather
#: than per-token API key billing.
SUBSCRIPTION_RUNNERS: Final[frozenset[str]] = frozenset(
    {
        "claude-cli",
        "codex-cli",
        "agy-cli",
        "grok-cli",
        "kimi-cli",
        "glm-cli",
        "cursor-cli",
        "devin-cli",
        "devin-cloud-cli",
    }
)

#: Runners that bill per-token API keys unless pointed at a keyless local server.
PAID_API_RUNNERS: Final[frozenset[str]] = frozenset({"api", "brain"})

#: Keyless local-hardware providers that never meter-bill a paid API key.
KEYLESS_LOCAL_PROVIDERS: Final[frozenset[str]] = frozenset(
    {
        "ollama",
        "local-openai",
        "local",
        "llamacpp",
        "llama-cpp",
        "lmstudio",
        "vllm",
    }
)


class PaidFallbackBlockedError(RuntimeError):
    """Raised when a subscription-backed turn refuses silent fallback to a paid API."""

    def __init__(
        self,
        *,
        origin_runner: str,
        target_runner: str,
        target_provider: str = "",
        reason: str = "",
    ) -> None:
        self.origin_runner = origin_runner
        self.target_runner = target_runner
        self.target_provider = target_provider
        target = target_provider or target_runner
        self.reason = reason or (
            f"Refused silent fallback from subscription runner {origin_runner!r} "
            f"to meter-billed API target {target!r}. Pass allow_paid_fallback=True "
            "or explicitly switch the session to API-key mode to authorize paid usage."
        )
        super().__init__(self.reason)

    def to_notice(self) -> dict[str, Any]:
        return paid_fallback_blocked_notice(
            self.origin_runner,
            self.target_runner,
            target_provider=self.target_provider,
            reason=self.reason,
        )


def is_subscription_runner(runner: str | None) -> bool:
    """Return True when ``runner`` is a subscription-backed CLI runner."""
    return (runner or "").strip().lower() in SUBSCRIPTION_RUNNERS


def is_paid_api_target(target_runner: str | None, target_provider: str = "") -> bool:
    """Return True when ``(target_runner, target_provider)`` bills a paid API key."""
    runner_key = (target_runner or "").strip().lower()
    provider_key = (target_provider or "").strip().lower()
    if provider_key in KEYLESS_LOCAL_PROVIDERS:
        return False
    if runner_key in PAID_API_RUNNERS:
        return True
    if not runner_key and provider_key:
        from dodaios.agent_chat.catalog import provider_row

        row = provider_row(provider_key)
        if row is not None:
            return row.runner == "api" and not row.keyless
    return False


def paid_fallback_blocked_notice(
    origin_runner: str,
    target_runner: str,
    *,
    target_provider: str = "",
    reason: str = "",
) -> dict[str, Any]:
    """Structured thread notice emitted when paid API fallback is blocked."""
    target = target_provider or target_runner
    text = reason or (
        f"Fallback from subscription seat ({origin_runner}) to meter-billed API "
        f"({target}) was blocked to prevent unexpected charges."
    )
    return {
        "kind": PAID_FALLBACK_BLOCKED_KIND,
        "text": text,
        "origin_runner": origin_runner,
        "target_runner": target_runner,
        "target_provider": target_provider,
    }


def guard_paid_fallback(
    origin_runner: str,
    target_runner: str,
    *,
    target_provider: str = "",
    allow_paid_fallback: bool = False,
) -> None:
    """Block silent fallback from a subscription runner to a paid API target.

    Raises :class:`PaidFallbackBlockedError` unless ``allow_paid_fallback`` is
    explicitly ``True``. Same-runner subscription fallbacks and keyless local
    providers are always permitted.
    """
    if allow_paid_fallback:
        return
    if is_subscription_runner(origin_runner) and is_paid_api_target(
        target_runner, target_provider
    ):
        raise PaidFallbackBlockedError(
            origin_runner=origin_runner,
            target_runner=target_runner,
            target_provider=target_provider,
        )

#: Each CLI's fallback chain, most preferred first. A thread on a model of
#: the chain moves down it, to the next one that is not limited, never up to
#: a model before it; a thread on a model outside it tries the chain in
#: order. CLIs without an entry do not fall back unless
#: ``[agentic_ide] model_fallback_chains`` names one.
DEFAULT_CHAINS: Final[dict[str, tuple[str, ...]]] = {
    "claude-cli": ("claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5"),
    "codex-cli": ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra"),
    "agy-cli": ("gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen"),
    "devin-cli": ("swe-2.1", "swe-2", "swe-2-flash", "adaptive"),
}

#: What a resumed thread is told after the switch. The CLI has the whole
#: conversation back; this only says why it stopped and to carry on.
CONTINUE_PROMPT: Final[str] = (
    "Continue where you stopped. The previous model hit its usage limit; this "
    "conversation now runs on {model}. Do not start over and do not repeat what "
    "you already wrote."
)

#: How long a limit without a reset time keeps a model out of the chain.
_USAGE_DEFAULT_S: Final[float] = 3600.0
_RATE_DEFAULT_S: Final[float] = 120.0
#: A reset further away than this is not believed (a parsing slip).
_MAX_RESET_S: Final[float] = 31 * 24 * 3600.0

#: Model families a per-model limit message may name ("your Fable limit",
#: "Neon quota", "SWE-2.1 limit"). Ordered most-specific first so "swe-2.1"
#: and "swe-2-flash" match before "swe-2".
_FAMILIES: Final[tuple[tuple[str, str], ...]] = (
    ("fable", "Fable"),
    ("opus", "Opus"),
    ("sonnet", "Sonnet"),
    ("haiku", "Haiku"),
    ("neon", "Neon"),
    ("carbon", "Carbon"),
    ("hydrogen", "Hydrogen"),
    ("argon", "Argon"),
    ("swe-2.1", "SWE-2.1"),
    ("swe-2-1", "SWE-2.1"),
    ("swe-2-flash", "SWE-2 Flash"),
    ("swe-2", "SWE-2"),
    ("swe-1.6", "SWE-1.6"),
)
_FAMILY_LIMIT = re.compile(
    r"\b(?P<family>fable|opus|sonnet|haiku|neon|carbon|hydrogen|argon|"
    r"swe-2\.1|swe-2-1|swe-2-flash|swe-2|swe-1\.6)"
    r"(?:\s+(?:weekly|daily|5-?hour|model))?\s+(?:limit|quota)\b",
    re.IGNORECASE,
)
#: Capability tier of each family across brands, 0 the strongest. A limited
#: thread offered another brand's model is offered its peer, not that
#: brand's top: GPT Sol matches Opus, not Fable (Fable sits above every
#: brand's flagship). Most-specific token first, like :data:`_FAMILIES`.
_TIERS: Final[tuple[tuple[str, int], ...]] = (
    ("fable", 0),
    ("opus", 1),
    ("sol", 1),
    ("neon", 1),
    ("swe-2.1", 1),
    ("swe-2-1", 1),
    ("sonnet", 2),
    ("astra", 2),
    ("terra", 2),
    ("carbon", 2),
    ("swe-2-flash", 3),
    ("swe-2", 2),
    ("haiku", 3),
    ("luna", 3),
    ("hydrogen", 3),
)
_DEVIN_MODEL_LABELS: Final[dict[str, str]] = {
    "swe-2.1": "SWE-2.1",
    "swe-2": "SWE-2",
    "swe-2-flash": "SWE-2 Flash",
    "swe-1.6": "SWE-1.6",
    "swe-1.6-slow": "SWE-1.6 Slow",
    "adaptive": "Adaptive",
}
#: A model the CLI cannot run at all (Claude Code: "There's an issue with the
#: selected model"), or a login it cannot use: the next model of the chain
#: may still work, so the switch goes on past it.
_UNUSABLE_MODEL = re.compile(
    r"issue with the selected model|model_not_found|not_found_error|"
    r"(?:oauth )?token has expired|invalid api key|please run /login",
    re.IGNORECASE,
)
_EXHAUSTED_PREFIX = "Usage limit reached on every model this thread can use ("


@dataclass(frozen=True, slots=True)
class LimitHit:
    """A model that refused for its limit, as one turn saw it."""

    #: ``usage`` (a plan allowance is spent) or ``rate`` (requests too fast).
    kind: str
    #: The family the limit names ("Fable"), "" when it names none.
    family: str = ""
    #: When the model is usable again (epoch seconds), if known.
    resets_at: float | None = None
    #: ``stream`` (the CLI's structured signal) or ``text`` (its words).
    source: str = "text"
    #: The CLI's own sentence, for the log and the report.
    message: str = ""


@dataclass(slots=True)
class LimitSignal:
    """What a CLI's stream said about a limit during one run (translator state)."""

    rejected: bool = False
    rate_limited: bool = False
    usage_limit: bool = False
    resets_at: float | None = None
    limit_type: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def hit(self) -> bool:
        return self.rejected or self.rate_limited or self.usage_limit


def _epoch(value: Any, *, relative: bool = False) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):  # malformed field, no reset time
        return None
    if relative:
        return time.time() + number if 0 < number <= _MAX_RESET_S else None
    if number > 1e12:  # milliseconds
        number /= 1000.0
    return number if 0 < number <= time.time() + _MAX_RESET_S else None


def limit_from_claude_line(signal: LimitSignal, obj: dict[str, Any]) -> None:
    """Fold one Claude Code stream line into ``signal`` (in place).

    The lines that carry it, as claude 2.1.323 prints them at a spent limit:
    ``rate_limit_event`` with ``rate_limit_info.status == "rejected"`` and
    ``resetsAt``; an ``assistant`` line with ``error: "rate_limit"`` (the
    synthetic message whose text is the limit sentence); and the ``result``
    with ``api_error_status: 429``, ``api_error_type: "rate_limit_error"`` and
    ``api_error: "usage_limit_reached"`` for a spent allowance.
    """
    kind = obj.get("type")
    if kind == "rate_limit_event":
        info = obj.get("rate_limit_info")
        if isinstance(info, dict) and str(info.get("status") or "") == "rejected":
            signal.rejected = True
            signal.resets_at = _epoch(info.get("resetsAt")) or signal.resets_at
            signal.limit_type = str(info.get("rateLimitType") or signal.limit_type)
        return
    if kind == "assistant" and str(obj.get("error") or "") == "rate_limit":
        signal.rate_limited = True
        return
    if kind == "result" and obj.get("is_error"):
        status = obj.get("api_error_status")
        if status == 429 or str(obj.get("api_error_type") or "") == "rate_limit_error":
            signal.rate_limited = True
        if str(obj.get("api_error") or "") == "usage_limit_reached":
            signal.usage_limit = True


def limit_from_codex_error(signal: LimitSignal, err: Any) -> None:
    """Fold a Codex error object into ``signal`` when it carries a limit code."""
    if not isinstance(err, dict):
        return
    info = err.get("codex_error_info") or err.get("codexErrorInfo") or err.get("type") or ""
    code = str(info if not isinstance(info, dict) else next(iter(info), "")).lower()
    if code.replace("_", "") in {"usagelimitexceeded", "usagelimitreached"}:
        signal.usage_limit = True
        resets = _epoch(err.get("resets_at"))
        if resets is None:
            resets = _epoch(err.get("resets_in_seconds"), relative=True)
        signal.resets_at = resets or signal.resets_at
    elif "ratelimit" in code.replace("_", ""):
        signal.rate_limited = True


def _resets_from_fields(raw: dict[str, Any]) -> float | None:
    for key in ("resets_at", "resetsAt", "reset_at", "resetAt"):
        if (val := _epoch(raw.get(key))) is not None:
            return val
    for key in ("retry_after_seconds", "retryAfterSeconds", "resets_in_seconds", "retry_after"):
        if (seconds := _epoch(raw.get(key))) is not None:
            return time.time() + seconds
    return None


def limit_from_agy_result(signal: LimitSignal, payload: Any) -> None:
    """Fold an Antigravity ``result`` or failed ``step_update`` into ``signal``."""
    if not isinstance(payload, dict):
        return
    code = str(
        payload.get("error_code")
        or payload.get("code")
        or payload.get("status")
        or ""
    ).upper()
    compact = code.replace("_", "").replace("-", "")
    if compact in {"RESOURCEEXHAUSTED", "QUOTAEXCEEDED", "MODELQUOTAEXCEEDED", "USAGELIMIT"}:
        signal.usage_limit = True
    elif compact in {"RATELIMITEXCEEDED", "TOOMANYREQUESTS", "429"}:
        signal.rate_limited = True
    else:
        return
    signal.resets_at = _resets_from_fields(payload) or signal.resets_at
    scope = str(payload.get("quota_group") or payload.get("model") or payload.get("scope") or "")
    if scope:
        signal.limit_type = scope


def limit_from_acp_error(signal: LimitSignal, error: Any) -> None:
    """Fold an ACP JSON-RPC error object (Devin / Hermes / OpenClaw) into ``signal``."""
    if not isinstance(error, dict):
        return
    data = error.get("data") if isinstance(error.get("data"), dict) else {}
    code_raw = data.get("code") or data.get("type") or data.get("error_code") or error.get("code")
    compact = str(code_raw or "").upper().replace("_", "").replace("-", "")
    if compact in {
        "RESOURCEEXHAUSTED",
        "QUOTAEXCEEDED",
        "USAGELIMITEXCEEDED",
        "USAGELIMITREACHED",
        "MODELQUOTAEXCEEDED",
    }:
        signal.usage_limit = True
    elif compact in {"429", "RATELIMITEXCEEDED", "RATELIMITERROR", "TOOMANYREQUESTS"}:
        signal.rate_limited = True
    else:
        return
    signal.resets_at = _resets_from_fields(data) or _resets_from_fields(error) or signal.resets_at
    scope = str(data.get("limitType") or data.get("model") or data.get("scope") or "")
    if scope:
        signal.limit_type = scope




def limit_from_opencode_error(err: dict[str, Any]) -> LimitSignal | None:
    """OpenCode 2 reports a free-tier delay in ms or wraps the provider's 429."""
    if err.get("status") != 429 or err.get("type") not in ("provider.free-limit", "provider.quota"):
        return None
    signal = LimitSignal(usage_limit=True)
    delay = err.get("retryAfterMs")
    if isinstance(delay, int) and not isinstance(delay, bool) and 0 < delay <= _MAX_RESET_S * 1000:
        signal.resets_at = time.time() + delay / 1000
    response = err.get("response")
    body = response.get("body") if isinstance(response, dict) else None
    if isinstance(body, str) and err["type"] == "provider.quota":
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            return signal  # a response body is optional and must never reach the log
        if isinstance(data, dict):
            limit_from_codex_error(signal, data.get("error"))
    return signal


def family_of(model: str) -> str:
    """The model family ``model`` belongs to ("Fable", "Neon", "SWE-2.1"), "" for any other."""
    low = (model or "").strip().lower()
    if not low:
        return ""
    for token, label in _FAMILIES:
        if token in low:
            return label
    return ""


def tier_of(model: str) -> int | None:
    """The cross-brand capability tier of ``model`` (0 strongest), ``None`` when unknown.

    Tokens match whole id segments, so "sol" is found in "gpt-6-sol-pro" but
    not inside an unrelated word.
    """
    low = (model or "").strip().lower()
    if not low:
        return None
    for token, tier in _TIERS:
        if re.search(rf"(?:^|[-_/.\s]){re.escape(token)}(?:$|[-_/.\s\[])", low):
            return tier
    return None


def by_peer_tier(models: list[str], current: str) -> list[str]:
    """``models`` reordered so the ones at ``current``'s tier come first.

    Then the nearest weaker tiers (a limit is no reason to pay for a larger
    model), then stronger ones, then models of no known tier; the given
    order breaks ties. With ``current`` of no known tier the order stands.
    """
    here = tier_of(current)
    if here is None:
        return list(models)

    def rank(model: str) -> tuple[int, int]:
        tier = tier_of(model)
        if tier is None:
            return (3, 0)
        if tier == here:
            return (0, 0)
        return (1, tier - here) if tier > here else (2, here - tier)

    return sorted(models, key=rank)


def _zone(name: str | None) -> Any:
    if not name:
        return None
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 — an unknown zone name: local time is the honest guess
        return None


def _hour24(hour: int, meridiem: str | None) -> int | None:
    mark = (meridiem or "").lower().replace(".", "")
    if mark:
        if not 1 <= hour <= 12:
            return None
        if mark == "pm" and hour != 12:
            return hour + 12
        if mark == "am" and hour == 12:
            return 0
        return hour
    return hour if 0 <= hour <= 23 else None


def parse_reset(text: str | None, *, now: float | None = None) -> float | None:
    """The epoch second a limit sentence says the model is usable again, or ``None``."""
    if not text:
        return None
    base = time.time() if now is None else now
    try:
        from dodaios.brain import seat_health

        dated = seat_health.parse_dated_reset(text, now=base, max_reset_s=_MAX_RESET_S)
        return dated or seat_health.parse_reset_time(text, now=base)
    except (ImportError, ValueError, OverflowError, OSError):
        log.debug("model_fallback: reset time unavailable")
        return None


def detect(
    error: str | None, signal: LimitSignal | None = None, *, model: str = ""
) -> LimitHit | None:
    """Whether a failed run was refused for a usage or rate limit.

    The stream's own signal decides first; the error text only when the
    stream said nothing (a CLI without such lines, or a run that died before
    it printed them). A tool failure that merely mentions a limit is not one:
    text needs the seat classifier's quota / rate verdict.
    """
    text = str(error or "")
    family_match = _FAMILY_LIMIT.search(text)
    family = family_of(family_match.group("family")) if family_match else ""
    if not family and signal is not None:
        # Claude Code's ``rateLimitType`` ("seven_day_opus") or an agy/ACP
        # ``quota_group``/``model`` field names the spent family where the sentence does not.
        family = family_of(signal.limit_type)
    if not family and model and text:
        low_text = text.lower()
        low_model = model.strip().lower()
        model_fam = family_of(model)
        # Error text that explicitly names the active model id (e.g.
        # "Quota exhausted for gemini-4-neon" or "swe-2.1 capacity reached")
        # scopes the limit to that model's family.
        if low_model and low_model in low_text:
            family = model_fam or model.strip()
        elif model_fam and re.search(rf"\b{re.escape(model_fam.lower())}\b", low_text):
            family = model_fam
    # The exhausted-chain summary reports the first model available again.
    # Only for that summary does the signal belong to a different (last) run.
    if signal is not None and signal.hit and not text.startswith(_EXHAUSTED_PREFIX):
        long_wait = (
            signal.resets_at is not None and signal.resets_at - time.time() > _RATE_DEFAULT_S
        )
        kind = "usage" if (signal.usage_limit or signal.rejected or long_wait) else "rate"
        return LimitHit(
            kind=kind,
            family=family,
            resets_at=signal.resets_at or parse_reset(text),
            source="stream",
            message=text,
        )
    if not text:
        return None
    try:
        from dodaios.brain import seat_health

        verdict = seat_health.classify_seat_failure(text)
    except Exception:  # noqa: BLE001 — no classifier: no fallback, the error stands
        return None
    if verdict == seat_health.CLASS_QUOTA:
        kind = "usage"
    elif verdict == seat_health.CLASS_RATE:
        kind = "rate"
    else:
        return None
    return LimitHit(kind=kind, family=family, resets_at=parse_reset(text), message=text)


def switch_helps(hit: LimitHit) -> bool:
    """Whether another model can carry on past ``hit``.

    Only a spent allowance of one model family ("You've hit your Fable
    limit") is left behind by switching. A limit that names no family is the
    whole account's (every model of the chain shares it), and a rate limit is
    a burst that passes in a minute or two: switching would only walk the
    chain and leave the thread on a lesser model for nothing.
    """
    return hit.kind == "usage" and bool(hit.family)


def model_unusable(error: str | None) -> bool:
    """Whether a run failed because its model (or the login) cannot be used at all.

    Such a model is skipped and the next one of the chain is tried; any other
    failure ends the switch with its own error.
    """
    text = str(error or "")
    if not text:
        return False
    if _UNUSABLE_MODEL.search(text):
        return True
    try:
        from dodaios.brain import seat_health

        return seat_health.classify_seat_failure(text) in {
            seat_health.CLASS_MODEL,
            seat_health.CLASS_AUTH,
        }
    except Exception:  # noqa: BLE001 — no classifier: the failure stands
        return False


# ------------------------------------------------------------- the setting


def enabled() -> bool:
    """``[agentic_ide] model_fallback``; on unless switched off."""
    try:
        from dodaios.core.config import load_config

        return bool(getattr(load_config().agentic_ide, "model_fallback", True))
    except Exception:  # noqa: BLE001 — an unreadable config keeps the default
        return True


def _configured_chains() -> dict[str, Any]:
    try:
        from dodaios.core.config import load_config

        raw = getattr(load_config().agentic_ide, "model_fallback_chains", None)
    except Exception:  # noqa: BLE001 — an unreadable config keeps the defaults
        return {}
    return dict(raw) if isinstance(raw, dict) else {}


def chain_for(runner: str, configured: dict[str, Any] | None = None) -> tuple[str, ...]:
    """The fallback chain of ``runner``: the configured one, else the default.

    A configured empty list switches fallback off for that CLI.
    """
    chains = _configured_chains() if configured is None else configured
    if runner in chains:
        value = chains[runner]
        if isinstance(value, str):
            value = [part for part in value.split(",")]
        if isinstance(value, list | tuple):
            return tuple(dict.fromkeys(str(v).strip() for v in value if str(v).strip()))
        return ()
    return DEFAULT_CHAINS.get(runner, ())


def effective_chains() -> dict[str, list[str]]:
    """Every CLI's chain as it applies now (defaults with the configured ones on top)."""
    configured = _configured_chains()
    names = {*DEFAULT_CHAINS, *configured}
    return {name: list(chain_for(name, configured)) for name in sorted(names)}


# ------------------------------------------------- models known to be spent

_LOCK = threading.Lock()
#: (runner, seat, family-or-model) -> epoch second it is usable again.
_LIMITED: dict[tuple[str, str, str], float] = {}


def _key(runner: str, seat: str, model: str) -> tuple[str, str, str]:
    return runner, seat or "", (family_of(model) or model or "").lower()


def note_limited(runner: str, seat: str, model: str, hit: LimitHit) -> float:
    """Remember that ``model`` is out on ``seat``; returns until when."""
    now = time.time()
    until = hit.resets_at if hit.resets_at and hit.resets_at > now else None
    if until is None:
        until = now + (_USAGE_DEFAULT_S if hit.kind == "usage" else _RATE_DEFAULT_S)
    with _LOCK:
        for stale in [k for k, v in _LIMITED.items() if v <= now]:
            _LIMITED.pop(stale, None)
        for name in {model, hit.family}:
            if name:
                _LIMITED[_key(runner, seat, name)] = until
    return until


def limited_until(runner: str, seat: str, model: str) -> float | None:
    """When ``model`` is usable again on ``seat``, if it is known to be out now."""
    with _LOCK:
        until = _LIMITED.get(_key(runner, seat, model))
    return until if until is not None and until > time.time() else None


def reset() -> None:
    """Forget every remembered limit (tests)."""
    with _LOCK:
        _LIMITED.clear()


def candidates(
    runner: str,
    current: str,
    *,
    hit: LimitHit | None = None,
    tried: set[str] | frozenset[str] = frozenset(),
    seat: str = "",
    chain: tuple[str, ...] | None = None,
    target_runner: str | None = None,
    target_provider: str = "",
    allow_paid_fallback: bool = False,
) -> list[str]:
    """The models a limited thread may move to, in the order to try them.

    Down the chain from the current model: a thread on Opus goes on to Sonnet,
    never up to Fable (its limit is no reason to pay for a larger model). A
    model outside the chain tries the chain from the top. Never the current
    model, one tried this turn, one of the family the limit names (a "Fable
    limit" spends every Fable model), or one still known to be out on this
    seat. Refuses silent fallback from a subscription runner to a meter-billed
    API target unless ``allow_paid_fallback=True``.
    """
    effective_target = target_runner if target_runner is not None else runner
    guard_paid_fallback(
        runner,
        effective_target,
        target_provider=target_provider,
        allow_paid_fallback=allow_paid_fallback,
    )
    order = chain_for(runner) if chain is None else chain
    at = _position(order, current)
    if at is not None:
        order = order[at + 1 :]
    spent = {current, *tried}
    families = {family_of(m) for m in spent if family_of(m)}
    if hit is not None and hit.family:
        families.add(hit.family)
    elif family_of(current):
        families.add(family_of(current))
    out: list[str] = []
    for model in order:
        if model in spent or model in out:
            continue
        if family_of(model) and family_of(model) in families:
            continue
        if limited_until(runner, seat, model) is not None:
            continue
        out.append(model)
    return out


def _position(chain: tuple[str, ...], model: str) -> int | None:
    """Where ``model`` sits in ``chain``: by id, else by its family."""
    if model in chain:
        return chain.index(model)
    family = family_of(model)
    if family:
        for index, entry in enumerate(chain):
            if family_of(entry) == family:
                return index
    return None


# ------------------------------------------------------------- the words


def model_label(model: str) -> str:
    """The short name a person knows a model by ("claude-opus-5-5" -> "Opus 5.5")."""
    picked = (model or "").strip()
    if not picked:
        return "the default model"
    if picked in _DEVIN_MODEL_LABELS:
        return _DEVIN_MODEL_LABELS[picked]
    try:
        from dodaios.agent_chat import catalog
        from dodaios.agent_chat.runner_cli.agy import AGY_FALLBACK_MODELS

        rows = (*catalog.claude_code_models(), *catalog.CODEX_FALLBACK_MODELS)
        for row in rows:
            if row.id == picked and row.label:
                return row.label.removeprefix("Claude ").strip()
        for mid, label, _efforts in AGY_FALLBACK_MODELS:
            if mid == picked and label:
                return label.removeprefix("Claude ").strip()
    except Exception:  # noqa: BLE001 — the id below is still a name
        log.debug("Model fallback: catalog unavailable for labels")
    match = re.fullmatch(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?(\[1m\])?", picked)
    if match:
        version = match.group(2) + (f".{match.group(3)}" if match.group(3) else "")
        return f"{match.group(1).capitalize()} {version}" + (" (1M)" if match.group(4) else "")
    return picked


def limit_label(hit: LimitHit, model: str) -> str:
    """What ran out, as the notice names it ("Fable", "Opus 5.5")."""
    return hit.family or model_label(model)


def _when(at: float | None) -> str:
    if not at:
        return ""
    moment = datetime.fromtimestamp(at)
    return f"{moment:%b} {moment.day}, {moment:%H:%M}"


def iso_utc(at: float | None) -> str:
    """``at`` as the "2026-11-16T23:00Z" form the failed-turn card reads."""
    if not at:
        return ""
    moment = datetime.fromtimestamp(at, tz=UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ" if moment.second else "%Y-%m-%dT%H:%MZ")


def switch_notice(
    hit: LimitHit, from_model: str, to_model: str, until: float | None
) -> dict[str, Any]:
    """The thread notice for a move to ``to_model``; the chat words it from the fields."""
    what = limit_label(hit, from_model)
    to = model_label(to_model)
    if hit.kind == "rate":
        text = f"{what} is rate limited – continued on {to}."
    elif until:
        text = f"{what} limit reached until {_when(until)} – continued on {to}."
    else:
        text = f"{what} limit reached – continued on {to}."
    return {
        "kind": NOTICE_KIND,
        "text": text,
        "limit": hit.kind,
        "limit_label": what,
        "from_model": from_model,
        "from_label": model_label(from_model),
        "to_model": to_model,
        "to_label": to,
        "resets_at": until,
        "source": hit.source,
    }


@dataclass(frozen=True, slots=True)
class Spent:
    """One model of the chain that refused this turn."""

    model: str
    label: str
    until: float | None


def exhausted_notice(spent: list[Spent]) -> dict[str, Any]:
    """The thread notice when every model of the chain is limited."""
    parts = [f"{s.label} until {_when(s.until)}" if s.until else s.label for s in spent]
    first = min((s.until for s in spent if s.until), default=None)
    text = "Every model this thread can switch to is at its limit (" + "; ".join(parts) + ")."
    if first:
        text += f" Stopped; the first one is free again {_when(first)}."
    else:
        text += " Stopped."
    return {
        "kind": EXHAUSTED_KIND,
        "text": text,
        "models": [{"model": s.model, "label": s.label, "resets_at": s.until} for s in spent],
        "resets_at": first,
    }


def exhausted_error(spent: list[Spent]) -> str:
    """The turn's error when the chain ran out: the card reads "usage limit" and the time."""
    labels = ", ".join(s.label for s in spent)
    first = min((s.until for s in spent if s.until), default=None)
    text = f"{_EXHAUSTED_PREFIX}{labels})."
    if first:
        text += f" The first one resets at {iso_utc(first)}."
    return text


def report_line(events: list[dict[str, Any]], turn_id: str) -> str:
    """One sentence for the lead's report: which model finished a turn that switched."""
    moves = [
        (event.get("payload") or {})
        for event in events
        if event.get("kind") == "notice"
        and (event.get("payload") or {}).get("kind") in {NOTICE_KIND, EXHAUSTED_KIND}
        and (not turn_id or str((event.get("payload") or {}).get("turn_id") or "") == turn_id)
    ]
    if not moves:
        return ""
    last = moves[-1]
    if last.get("kind") == EXHAUSTED_KIND:
        return str(last.get("text") or "")
    first = moves[0]
    return (
        f"Finished on {last.get('to_label') or 'another model'}: "
        f"{first.get('limit_label') or first.get('from_label') or 'the first model'} hit its "
        f"{'rate' if first.get('limit') == 'rate' else 'usage'} limit"
        + (f" (until {_when(first.get('resets_at'))})" if first.get("resets_at") else "")
        + " and the thread switched models in place."
    )


__all__ = [
    "CONTINUE_PROMPT",
    "DEFAULT_CHAINS",
    "EXHAUSTED_KIND",
    "KEYLESS_LOCAL_PROVIDERS",
    "NOTICE_KIND",
    "PAID_API_RUNNERS",
    "PAID_FALLBACK_BLOCKED_KIND",
    "SUBSCRIPTION_RUNNERS",
    "LimitHit",
    "LimitSignal",
    "PaidFallbackBlockedError",
    "Spent",
    "by_peer_tier",
    "candidates",
    "chain_for",
    "detect",
    "effective_chains",
    "enabled",
    "exhausted_error",
    "exhausted_notice",
    "family_of",
    "guard_paid_fallback",
    "is_paid_api_target",
    "is_subscription_runner",
    "limit_from_acp_error",
    "limit_from_agy_result",
    "limit_from_claude_line",
    "limit_from_codex_error",
    "limit_from_opencode_error",
    "limit_label",
    "limited_until",
    "model_label",
    "model_unusable",
    "note_limited",
    "paid_fallback_blocked_notice",
    "parse_reset",
    "report_line",
    "reset",
    "switch_helps",
    "switch_notice",
    "tier_of",
]
