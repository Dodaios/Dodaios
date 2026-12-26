"""Fast AI-generated confirmation message for Dodaios Chat turns.

When the person sends a real request in Dodaios Chat (main conversation or a
mid-turn side thread), heavy frontier runners can take 10-180 seconds before
emitting their first token. This module runs a lightweight, low-token,
non-reasoning AI call against the fastest configured API/local provider to
emit one short, natural confirmation bubble tailored to the exact request and
language — and cancels immediately if the main lead model responds first.

No static per-language phrase tables are used: if no fast AI provider is
available, or the call times out, errors, or loses the race against the main
model, nothing is emitted.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any, Final

log = logging.getLogger(__name__)

#: Brief grace window before starting the fast AI confirmation call.
#: Lets near-instant main replies win without an extra model call while still
#: delivering a tailored confirmation bubble within ~1 s on slow turns.
FAST_ACK_DELAY_S: Final[float] = 0.5

#: Hard latency budget for the lightweight AI confirmation call (milliseconds).
FAST_ACK_BUDGET_MS: Final[int] = 1800

#: Tight output-token ceiling to keep generation snappy and single-sentence.
FAST_ACK_MAX_TOKENS: Final[int] = 48

#: Max characters of the user's message sent to the fast ack model.
_MAX_REQUEST_CHARS: Final[int] = 600

#: Bounds for one concise confirmation sentence (Unicode/CJK safe).
_MAX_ACK_CHARS: Final[int] = 220
_MAX_ACK_WORDS: Final[int] = 28

#: Events proving the main turn has already begun speaking, finished, or asked for input.
_SUPPRESSING_EVENT_KINDS: Final[frozenset[str]] = frozenset(
    {
        "text_delta",
        "assistant_text",
        "turn_finished",
        "approval_request",
        "approval_required",
        "question_asked",
        "question_required",
        "credential_requested",
    }
)

_SUPPRESSING_NOTICE_KINDS: Final[frozenset[str]] = frozenset(
    {
        "approval_request",
        "approval_required",
        "question_asked",
        "question_required",
        "credential_requested",
    }
)

#: Input filter for trivial greetings/confirmations that never need a pre-ack.
_TRIVIAL_CHAT_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:hi|hey|hello|hallo|moin|servus|ok|okay|k|thx|thanks|danke|dankeschön|"  # i18n-allow
    r"merci|gracias|obrigado|obrigada|ja|yes|yep|yeah|nope|no|nein|gut|super|"  # i18n-allow
    r"cool|nice|top|alles klar|passt|perfekt|fertig|bye|tschüss|ciao)[.!?\s]*$",  # i18n-allow
    re.IGNORECASE,
)

#: Providers where the user's configured model must outrank any tier default.
_USER_MODEL_FIRST_PROVIDERS: Final[frozenset[str]] = frozenset(
    {"openrouter", "litellm", "ollama", "local-openai"}
)

_LEADING_BULLET_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s+")
_FIRST_SENTENCE_RE: Final[re.Pattern[str]] = re.compile(r"^(.+?(?:[。！？]|[.!?](?=\s|$)))")
_FORBIDDEN_OUTPUT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:```|<[a-zA-Z/][^>]*>|\b(?:traceback|stdout|stderr|exit\s*code|openclaw)\b)",
    re.IGNORECASE,
)
_QUOTE_CHARS: Final[str] = '"\'„“”«»「」『』`'
_QUESTION_ENDINGS: Final[tuple[str, ...]] = ("?", "？", "؟")

AckGeneratorFn = Callable[[str, str, str], Awaitable[str | None]]


def should_fast_ack(text: str) -> bool:
    """Return True when ``text`` warrants a fast confirmation bubble."""
    cleaned = str(text or "").strip()
    if not cleaned or cleaned.startswith("/"):
        return False
    if _TRIVIAL_CHAT_RE.match(cleaned):
        return False
    try:
        from dodaios.brain.ack_generator import is_voice_control_utterance

        if is_voice_control_utterance(cleaned):
            return False
    except (ImportError, AttributeError, RuntimeError, ValueError):
        log.debug("fast_ack: voice-control check unavailable", exc_info=True)
    return True


def _language_instruction(language: str) -> str:
    """Language directive for the fast-ack system prompt (works for any language)."""
    raw = str(language or "").strip()
    if raw:
        try:
            from dodaios.i18n.locales import language_name

            name = language_name(raw)
        except (ImportError, AttributeError, ValueError):
            log.debug("fast_ack: locale language lookup unavailable", exc_info=True)
            name = None
        if name:
            return f"Reply in {name}, matching the user's message naturally."
    return "Reply in the exact same language as the user's message."


def build_fast_ack_prompt(*, language: str = "", agent_brand: str = "") -> str:
    """Build the compact system prompt for a tailored single-sentence fast ack."""
    name = (agent_brand or "").strip() or "Dodaios"
    lang_rule = _language_instruction(language)
    return (
        f"You are {name}, an assistant in a live chat. "
        "The user just sent a message and the main model is starting to work on it now.\n"
        "Write ONE short, natural confirmation sentence (about 6 to 16 words) that "
        "concretely reflects what you are starting to look at, check, or prepare for "
        "this exact request.\n"
        "Rules:\n"
        f"- {lang_rule}\n"
        "- Present or immediate-action tense only; never claim the task is finished, "
        "an agent was already started, or state any result.\n"
        "- Use only details present in the user's message; never invent facts, names, or numbers.\n"
        "- No questions, no markdown, no bullet points, no quotation marks, no apologies, "
        "and no generic stock fillers.\n"
        "Before that sentence, on the SAME line, put [[progress:…]] replacing … with "
        "a dedicated activity caption in the reply language. Use two to four words "
        "naming this task and the starting action, at most 32 characters. Letters "
        "and spaces only. Never include people, private thoughts, secrets, IDs, "
        "commands or tool names. Do not execute anything."
    )


def sanitize_fast_ack(raw: str | None) -> str:
    """Validate and normalize an AI-generated fast ack into one clean short sentence.

    Works across all languages and Unicode scripts. Returns ``""`` when the
    candidate is empty, malformed, asks a question, or leaks internal tokens.
    """
    text = str(raw or "").strip()
    if not text or _FORBIDDEN_OUTPUT_RE.search(text):
        return ""
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    if not first_line:
        return ""
    cleaned = _LEADING_BULLET_RE.sub("", first_line).strip(_QUOTE_CHARS).strip()
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return ""
    if cleaned.startswith("{") and cleaned.endswith("}"):
        return ""
    match = _FIRST_SENTENCE_RE.match(cleaned)
    if match:
        cleaned = match.group(1).strip(_QUOTE_CHARS).strip()
    if not cleaned or cleaned.endswith(_QUESTION_ENDINGS):
        return ""
    if len(cleaned) > _MAX_ACK_CHARS or len(cleaned.split()) > _MAX_ACK_WORDS:
        return ""
    if sum(1 for ch in cleaned if ch.isalnum()) < 2:
        return ""
    return cleaned


def _clip_request(text: str) -> str:
    flat = " ".join(str(text or "").split())
    if len(flat) <= _MAX_REQUEST_CHARS:
        return flat
    return flat[: _MAX_REQUEST_CHARS - 1].rstrip() + "…"


def _provider_auth_modes() -> dict[str, str]:
    """Map brain provider id -> declared auth_mode from the shared catalog."""
    try:
        from dodaios.providers.catalog import PROVIDERS

        return {spec.id: spec.auth_mode for spec in PROVIDERS if spec.tier == "brain"}
    except (ImportError, AttributeError):
        log.debug("fast_ack: provider catalog unavailable", exc_info=True)
        return {}


def _is_fast_transport(provider: str, auth_modes: dict[str, str]) -> bool:
    """True for fast HTTP API / local providers; False for slow CLI subprocesses."""
    mode = auth_modes.get(provider)
    return mode is None or mode in ("api_key", "none")


def _provider_credential_ready(brain: Any, provider: str, auth_modes: dict[str, str]) -> bool:
    """Check whether ``provider`` has a usable credential (or needs none)."""
    if auth_modes.get(provider) == "none":
        return True
    probe = getattr(brain, "_tool_model_credential_ready", None)
    if callable(probe):
        try:
            return bool(probe(provider))
        except Exception:  # broad-except: a broken probe marks the provider unready
            log.debug("fast_ack: credential probe failed for %s", provider, exc_info=True)
            return False
    try:
        from dodaios.core.config import PROVIDER_SECRET_CANDIDATES, get_provider_secret

        if provider not in PROVIDER_SECRET_CANDIDATES:
            return True
        return bool(get_provider_secret(provider))
    except (ImportError, AttributeError, RuntimeError):
        log.debug("fast_ack: secret lookup unavailable for %s", provider, exc_info=True)
        return True


def _pick_fast_model(brain: Any, cfg: Any, provider: str, auth_modes: dict[str, str]) -> str | None:
    """Choose the fastest appropriate model for ``provider`` without breaking user pins."""
    brain_cfg = getattr(cfg, "brain", None)
    router_cfg = getattr(brain_cfg, "router", None)
    providers_map = getattr(brain_cfg, "providers", None) or {}
    provider_cfg = providers_map.get(provider)
    picked = (getattr(provider_cfg, "model", None) or "").strip()
    router_model = (
        (getattr(router_cfg, "model", None) or "").strip()
        if getattr(router_cfg, "provider", None) == provider
        else ""
    )
    ack_providers = getattr(getattr(cfg, "ack_brain", None), "providers", None)
    ack_entry = getattr(ack_providers, provider, None) if ack_providers is not None else None
    ack_model = (getattr(ack_entry, "model", None) or "").strip()

    if provider in _USER_MODEL_FIRST_PROVIDERS or auth_modes.get(provider) == "none":
        return router_model or picked or ack_model or _brain_fast_model(brain, provider)

    if ack_model:
        return ack_model
    if router_model:
        return router_model
    try:
        from dodaios.brain.manager import TIER_DEFAULTS_BY_PROVIDER

        tier_fast = TIER_DEFAULTS_BY_PROVIDER.get("router", {}).get(provider, "").strip()
        if tier_fast:
            return tier_fast
    except (ImportError, AttributeError):
        log.debug("fast_ack: tier default lookup unavailable", exc_info=True)
    return _brain_fast_model(brain, provider) or picked or None


def _brain_fast_model(brain: Any, provider: str) -> str | None:
    fast_fn = getattr(brain, "_fast_model", None)
    if not callable(fast_fn):
        return None
    try:
        return str(fast_fn(provider) or "").strip() or None
    except Exception:  # broad-except: fall back to provider default on config helper error
        log.debug("fast_ack: _fast_model(%s) failed", provider, exc_info=True)
        return None


def _available_provider_names(brain: Any) -> list[str]:
    avail_fn = getattr(brain, "available_providers", None)
    if not callable(avail_fn):
        return []
    try:
        return [str(p) for p in avail_fn() if p]
    except Exception:  # broad-except: unavailable registry must not break ack
        log.debug("fast_ack: available_providers() failed", exc_info=True)
        return []


def _candidate_provider_order(brain_cfg: Any, ack_cfg: Any, available_list: list[str]) -> list[str]:
    ordered: list[str] = []
    for name in (
        getattr(getattr(brain_cfg, "router", None), "provider", None),
        getattr(ack_cfg, "provider", None),
        getattr(ack_cfg, "fallback_provider", None),
        getattr(brain_cfg, "primary", None),
        *available_list,
    ):
        clean = str(name or "").strip()
        if clean and clean not in ("auto", "follow_brain") and clean not in ordered:
            ordered.append(clean)
    return ordered


def _voice_key_checker() -> Callable[[Any, str | None], bool] | None:
    try:
        from dodaios.brain.voice_key import bills_voice_key as _bills_voice_key

        return _bills_voice_key
    except ImportError:
        log.debug("fast_ack: voice_key check unavailable", exc_info=True)
        return None


def _fast_brain_candidates(brain: Any) -> list[tuple[str, str | None]]:
    """Ordered ``(provider, model)`` candidates for a fast non-reasoning AI call."""
    if not callable(getattr(brain, "_get_brain", None)):
        return []
    cfg = getattr(brain, "_config", None)
    brain_cfg = getattr(cfg, "brain", None)
    ack_cfg = getattr(cfg, "ack_brain", None)
    auth_modes = _provider_auth_modes()
    available_list = _available_provider_names(brain)
    available_set = set(available_list)
    dead_providers = set(getattr(brain, "_dead_providers", ()) or ())
    dead_models = set(getattr(brain, "_dead_provider_models", ()) or ())
    rate_tracker = getattr(brain, "_rate_tracker", None)
    bills_voice_key = _voice_key_checker()
    explicit_top = {
        str(getattr(getattr(brain_cfg, "router", None), "provider", "") or "").strip(),
        str(getattr(brain_cfg, "primary", "") or "").strip(),
    }

    preferred: list[tuple[str, str | None]] = []
    deferred_voice: list[tuple[str, str | None]] = []
    local_tail: list[tuple[str, str | None]] = []

    for provider in _candidate_provider_order(brain_cfg, ack_cfg, available_list):
        if available_set and provider not in available_set:
            continue
        if provider in dead_providers or not _is_fast_transport(provider, auth_modes):
            continue
        if not _provider_credential_ready(brain, provider, auth_modes):
            continue
        model = _pick_fast_model(brain, cfg, provider, auth_modes)
        if (provider, model) in dead_models:
            continue
        if rate_tracker is not None and not rate_tracker.is_available(provider, model):
            continue
        entry = (provider, model)
        if auth_modes.get(provider) == "none" and provider not in explicit_top:
            local_tail.append(entry)
        elif cfg is not None and bills_voice_key is not None and bills_voice_key(cfg, provider):
            deferred_voice.append(entry)
        else:
            preferred.append(entry)

    return preferred + deferred_voice + local_tail


async def _complete_brain_instance(
    inst: Any,
    request_text: str,
    system_prompt: str,
    *,
    timeout_s: float,
) -> str:
    """Run one minimal streaming completion on a ``Brain`` protocol instance."""
    from dodaios.core.protocols import BrainMessage, BrainRequest

    req = BrainRequest(
        messages=(BrainMessage(role="user", content=request_text),),
        system=system_prompt,
        temperature=0.3,
        max_tokens=FAST_ACK_MAX_TOKENS,
        stream=True,
        reasoning_effort="none",
    )
    chunks: list[str] = []

    async def _collect() -> str:
        async for delta in inst.complete(req):
            piece = getattr(delta, "content", None)
            if piece:
                chunks.append(str(piece))
                joined = "".join(chunks)
                if "\n" in joined and len(joined.strip()) >= 12:
                    break
        return "".join(chunks)

    return await asyncio.wait_for(_collect(), timeout=max(0.05, timeout_s))


async def _call_ack_provider(
    provider: Any,
    request_text: str,
    language: str,
    system_prompt: str,
    *,
    timeout_s: float,
    breaker: Any = None,
) -> str:
    """Call an ``AbstractAckProvider`` (``.run``) within ``timeout_s``."""
    if breaker is not None and await breaker.is_open():
        return ""
    try:
        raw = await asyncio.wait_for(
            provider.run(
                request_text,
                language or "auto",
                persona_prompt=system_prompt,
            ),
            timeout=max(0.05, timeout_s),
        )
    except asyncio.CancelledError:
        raise
    except TimeoutError:
        if breaker is not None:
            await breaker.record_failure()
        log.debug("fast_ack: flash provider timed out after %.2fs", timeout_s)
        return ""
    except Exception:  # broad-except: fast-ack provider errors must never break chat
        if breaker is not None:
            await breaker.record_failure()
        log.debug("fast_ack: flash provider call failed", exc_info=True)
        return ""
    if breaker is not None:
        await breaker.record_success()
    return str(raw or "")


async def _try_composer_adapters(
    brain: Any,
    request_text: str,
    language: str,
    system_prompt: str,
    *,
    deadline: float,
) -> str:
    """Try wired flash adapters on ``brain._readback_composer`` while budget remains."""
    composer = getattr(brain, "_readback_composer", None)
    if composer is None:
        return ""
    pairs = (
        (getattr(composer, "_provider", None), getattr(composer, "_breaker", None)),
        (
            getattr(composer, "_fallback_provider", None),
            getattr(composer, "_fallback_breaker", None),
        ),
    )
    for adapter, breaker in pairs:
        if adapter is None or not callable(getattr(adapter, "run", None)):
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            break
        raw = await _call_ack_provider(
            adapter,
            request_text,
            language,
            system_prompt,
            timeout_s=remaining,
            breaker=breaker,
        )
        cleaned = sanitize_fast_ack(raw)
        if cleaned:
            return cleaned
    return ""


async def _try_brain_candidates(
    brain: Any,
    request_text: str,
    system_prompt: str,
    *,
    deadline: float,
) -> str:
    """Try up to two fast configured ``Brain`` candidates before ``deadline``."""
    candidates = _fast_brain_candidates(brain)
    for provider, model in candidates[:2]:
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            break
        try:
            inst = brain._get_brain(provider, model, scope="fast-ack")
            raw = await _complete_brain_instance(
                inst,
                request_text,
                system_prompt,
                timeout_s=remaining,
            )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            log.debug("fast_ack: %s/%s timed out", provider, model or "<default>")
            continue
        except Exception:  # broad-except: candidate failure falls through to next fast model
            log.debug("fast_ack: %s/%s failed", provider, model or "<default>", exc_info=True)
            continue
        cleaned = sanitize_fast_ack(raw)
        if cleaned:
            return cleaned
    return ""


async def compose_fast_ack_line(
    text: str,
    *,
    language: str = "",
    brain: Any = None,
    agent_brand: str = "",
    budget_ms: int = FAST_ACK_BUDGET_MS,
    ai_generate: AckGeneratorFn | None = None,
) -> str:
    """Generate one short, request-specific confirmation sentence via fast AI.

    Returns ``""`` when no fast AI backend is available, on timeout/error, or
    when the generated text fails validation — never falls back to a hardcoded
    phrase template.
    """
    request = _clip_request(text)
    if not request or budget_ms <= 0:
        return ""
    system_prompt = build_fast_ack_prompt(language=language, agent_brand=agent_brand)
    timeout_s = max(0.05, float(budget_ms) / 1000.0)
    deadline = time.monotonic() + timeout_s

    if ai_generate is not None:
        try:
            raw = await asyncio.wait_for(
                ai_generate(request, language, system_prompt),
                timeout=timeout_s,
            )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            log.debug("fast_ack: ai_generate timed out after %dms", budget_ms)
            return ""
        except Exception:  # broad-except: custom fast-ack generator must never fail a turn
            log.debug("fast_ack: ai_generate failed", exc_info=True)
            return ""
        return sanitize_fast_ack(raw)

    if brain is None:
        return ""

    # Direct Brain or AbstractAckProvider duck-typed instance (used in tests or standalone).
    if callable(getattr(brain, "complete", None)):
        try:
            raw = await _complete_brain_instance(
                brain, request, system_prompt, timeout_s=timeout_s
            )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            log.debug("fast_ack: direct brain timed out after %dms", budget_ms)
            return ""
        except Exception:  # broad-except: fast ack must never fail a chat turn
            log.debug("fast_ack: direct brain failed", exc_info=True)
            return ""
        return sanitize_fast_ack(raw)

    if callable(getattr(brain, "run", None)):
        raw = await _call_ack_provider(
            brain, request, language, system_prompt, timeout_s=timeout_s
        )
        return sanitize_fast_ack(raw)

    # Full BrainManager: prefer fast non-reasoning Brain plugins (handles every
    # configured provider + thinking-off), then any wired flash ack adapter.
    line = await _try_brain_candidates(brain, request, system_prompt, deadline=deadline)
    if line:
        return line
    return await _try_composer_adapters(
        brain, request, language, system_prompt, deadline=deadline
    )


def subscription_ack(
    brain: Any, provider: str, model: str, runner: str
) -> AckGeneratorFn | None:
    """Use the chat's own subscription for the existing acknowledgement, without key fallback."""
    from dodaios.brain.task_seats import subscription_seats

    config = getattr(brain, "_config", None)
    if config is None or (provider, runner) not in subscription_seats().values():
        return None

    async def generate(request: str, _language: str, system: str) -> str:
        from dodaios.society.seat_brain import Seat, bills_per_token, seat_brain

        seat = Seat(provider, model, runner)
        if bills_per_token(seat):
            return ""
        instance = await seat_brain(config, seat, caller="chat-fast-ack")
        return await _complete_brain_instance(
            instance, request, system, timeout_s=SUBSCRIPTION_ACK_BUDGET_MS / 1000
        )

    return generate


# A subscription may need to start a local process. The guard cancels it
# as soon as the lead speaks, a tool starts or the turn ends.
SUBSCRIPTION_ACK_BUDGET_MS: Final = 15000


class FastAckGuard:
    """Race-free guard that emits one fast AI confirmation bubble if the turn is quiet."""

    def __init__(
        self,
        *,
        text: str,
        language: str = "",
        emit_ack: Callable[[str], Awaitable[None]],
        cancel_event: asyncio.Event | None = None,
        brain: Any = None,
        agent_brand: str = "",
        delay_s: float = FAST_ACK_DELAY_S,
        budget_ms: int = FAST_ACK_BUDGET_MS,
        ai_generate: AckGeneratorFn | None = None,
    ) -> None:
        self._text = text
        self._language = language
        self._emit_ack = emit_ack
        self._cancel_event = cancel_event
        self._brain = brain
        self._agent_brand = agent_brand
        self._delay_s = max(0.0, float(delay_s))
        self._budget_ms = budget_ms
        self._ai_generate = ai_generate
        self._suppressed = False
        self._emitted = False
        self._task: asyncio.Task[None] | None = None

    @property
    def emitted(self) -> bool:
        return self._emitted

    def start(self) -> None:
        """Schedule the background fast-ack task once."""
        if self._task is not None or self._suppressed:
            return
        self._task = asyncio.create_task(self._run(), name="agent-chat-fast-ack")

    def suppress(self) -> None:
        """Cancel any pending confirmation bubble immediately."""
        self._suppressed = True
        task = self._task
        if task is not None and not task.done():
            task.cancel()

    def on_event(self, event: dict[str, Any]) -> None:
        """Suppress the pending ack as soon as the main turn emits tokens or finishes."""
        if self._suppressed:
            return
        kind = str(event.get("kind") or "")
        payload = event.get("payload") or {}
        if kind == "tool_call" and not payload.get("agent_id"):
            self.suppress()
            return
        if kind in _SUPPRESSING_EVENT_KINDS:
            if kind in ("text_delta", "assistant_text"):
                if payload.get("agent_id") or payload.get("fast_ack"):
                    return
                if not str(payload.get("text") or "").strip():
                    return
            self.suppress()
            return
        if kind == "notice":
            notice_kind = str(payload.get("kind") or "")
            if notice_kind in _SUPPRESSING_NOTICE_KINDS:
                self.suppress()

    async def close(self) -> None:
        """Cancel and await the background task cleanly."""
        self.suppress()
        task = self._task
        self._task = None
        if task is None:
            return
        try:
            await task
        except asyncio.CancelledError:
            log.debug("fast_ack: cancelled before emitting confirmation bubble")
        except Exception:  # broad-except: best-effort background task cleanup
            log.debug("fast_ack: task cleanup ignored error", exc_info=True)

    async def _compose_cancellable(self) -> str:
        """Run ``compose_fast_ack_line`` while aborting immediately on ``cancel_event``."""
        coro = compose_fast_ack_line(
            self._text,
            language=self._language,
            brain=self._brain,
            agent_brand=self._agent_brand,
            budget_ms=self._budget_ms,
            ai_generate=self._ai_generate,
        )
        if self._cancel_event is None:
            return await coro
        compose_task = asyncio.create_task(coro, name="agent-chat-fast-ack-llm")
        cancel_task = asyncio.create_task(
            self._cancel_event.wait(), name="agent-chat-fast-ack-cancel"
        )
        try:
            done, pending = await asyncio.wait(
                {compose_task, cancel_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if compose_task in done and not self._cancel_event.is_set():
                return compose_task.result()
            return ""
        except asyncio.CancelledError:
            compose_task.cancel()
            cancel_task.cancel()
            await asyncio.gather(compose_task, cancel_task, return_exceptions=True)
            raise

    async def _run(self) -> None:
        try:
            if self._delay_s > 0:
                await asyncio.sleep(self._delay_s)
            if self._suppressed or (self._cancel_event and self._cancel_event.is_set()):
                return
            line = await self._compose_cancellable()
            if (
                not line
                or self._suppressed
                or (self._cancel_event and self._cancel_event.is_set())
            ):
                return
            self._suppressed = True
            self._emitted = True
            await self._emit_ack(line)
        except asyncio.CancelledError:
            raise
        except Exception:  # broad-except: a fast ack task must never crash a chat turn
            log.debug("fast_ack: failed to emit confirmation bubble", exc_info=True)


__all__ = [
    "FAST_ACK_BUDGET_MS",
    "FAST_ACK_DELAY_S",
    "FAST_ACK_MAX_TOKENS",
    "FastAckGuard",
    "build_fast_ack_prompt",
    "compose_fast_ack_line",
    "sanitize_fast_ack",
    "should_fast_ack",
]
