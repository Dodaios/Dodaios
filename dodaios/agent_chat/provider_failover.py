"""Automatic cross-provider failover for subscription-backed CLI seats.

When a chat or coding thread's current provider exhausts its usage quota (either by
crossing a per-provider reserve threshold or by returning a usage-limit
refusal), and neither same-seat model fallback (:mod:`.model_fallback`) nor a
second subscription seat of the same CLI (:mod:`dodaios.agentic_ide.seat_switch`)
can absorb the turn, this module routes the thread to another signed-in
subscription provider using the existing portable ``<context_handover>``
mechanism (:mod:`.mid_thread_switch` + :mod:`.context_handover`).

Core invariants:

* **Provider-agnostic.** Driven by the registered CLI runners
  (:mod:`.runner_cli.plans`) and subscription accounts (:mod:`dodaios.agent_accounts`),
  never hardcoded to a single vendor pair.
* **Subscription-only billing safety.** Automatic failover never routes work
  onto an API-key / pay-per-token login.
* **Manual-stop respect.** If the person stops a thread manually, neither
  mid-turn failover nor pre-turn switching or reset-resume runs until the
  person sends a new message.
* **Circuit breaker & hysteresis.** A single turn visits each provider at most
  once, and a provider left at its threshold is not re-entered until its
  window resets or its usage drops by at least :data:`HYSTERESIS_PERCENT`.
* **Stale-cache protection.** Cached usage readings older than
  :data:`MAX_CACHED_AGE_S` never trigger a blind preemptive switch.
* **Wait-vs-switch amortization.** If a provider hits a limit whose reset is
  imminent (within ``provider_failover_wait_if_reset_under_s``), the turn can
  wait briefly and resume natively rather than paying a cross-provider handover.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from dodaios.agent_chat import model_fallback as mf
from dodaios.agent_chat.catalog import PROVIDER_ROWS, provider_row
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.core.git_safe import passive_git
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

#: Timeline notice emitted when a thread switches providers automatically.
NOTICE_KIND: Final[str] = "provider_failover"
#: Timeline notice emitted when a thread pauses briefly for an imminent quota reset.
WAITING_NOTICE_KIND: Final[str] = "provider_failover_waiting"
#: Timeline notice emitted when every configured provider is exhausted.
EXHAUSTED_NOTICE_KIND: Final[str] = "provider_failover_exhausted"

#: Surfaces eligible for automatic cross-provider failover. Every surface that
#: seats a subscription CLI for a local conversation is covered; ``local-models``
#: cannot seat one, and remote-computer sessions stay excluded below.
ELIGIBLE_SURFACES: Final[frozenset[str]] = frozenset({"agent", "jarvis", "side", "society"})

#: Usage drop below threshold required before re-entering a previously left provider
#: if its window has not yet reset (anti-flapping hysteresis).
HYSTERESIS_PERCENT: Final[float] = 5.0

#: Maximum age (seconds) of a cached usage snapshot trusted for preemptive switches.
MAX_CACHED_AGE_S: Final[float] = 30 * 60.0

#: Fallback cooldown (seconds) when a usage-limit refusal carries no reset timestamp.
DEFAULT_EXHAUSTED_S: Final[float] = 3600.0

#: Shorter cooldown (seconds) when a burst rate-limit refusal carries no reset timestamp.
RATE_EXHAUSTED_S: Final[float] = 120.0

#: Recent failover events kept in memory and persisted for the UI digest.
MAX_EVENTS: Final[int] = 25

#: Default reserve threshold (%) when neither per-provider nor global setting is found.
DEFAULT_THRESHOLD_PERCENT: Final[float] = 97.0

#: Valid threshold bounds.
MIN_THRESHOLD_PERCENT: Final[float] = 50.0
MAX_THRESHOLD_PERCENT: Final[float] = 100.0

#: Valid return policies.
RETURN_POLICIES: Final[frozenset[str]] = frozenset({"stay", "return_on_reset"})

#: Prompt handed to the target provider when continuing a mid-turn failover.
FAILOVER_CONTINUE_PROMPT: Final[str] = (
    "Continue the task from the handed-over context above. The previous coding "
    "provider ({from_provider}) reached its usage limit, so this thread now runs "
    "on {to_provider} ({to_model}). First respect any files already edited in the "
    "workspace, do not repeat completed work or text already shown to the user, "
    "and pick up right where the previous agent stopped."
)

#: Maps runner id <-> subscription account platform id for all CLI runners that
#: participate in subscription accounts. Additional runners resolve dynamically
#: via PROVIDER_ROWS and agent_accounts.platforms().
_RUNNER_PLATFORM_ALIASES: Final[dict[str, str]] = {
    "claude-cli": "claude",
    "codex-cli": "codex",
    "grok-cli": "grok-build",
    "agy-cli": "antigravity",
    "cursor-cli": "cursor",
    "kimi-cli": "kimi",
    "glm-cli": "glm",
    "opencode-cli": "opencode",
    "devin-cli": "devin",
}
_PLATFORM_TO_RUNNER: Final[dict[str, str]] = {v: k for k, v in _RUNNER_PLATFORM_ALIASES.items()}
#: Legacy or shorthand platform names normalized onto the registry platform id.
_PLATFORM_SYNONYMS: Final[dict[str, str]] = {"grok": "grok-build"}
#: Subscription CLIs that hold a single login outside ``agent_accounts.platforms()``.
_SINGLE_LOGIN_SUBSCRIPTION_PLATFORMS: Final[tuple[str, ...]] = ("antigravity", "glm")
#: Surfaces where same-runner model fallback handles family-scoped limits before
#: cross-provider failover (kept in sync with ``runner_cli.turn._MODEL_FALLBACK_SURFACES``).
_MODEL_FALLBACK_SURFACES: Final[frozenset[str]] = frozenset({"agent"})

_SAFE_REF_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True, slots=True)
class FailoverEvent:
    """One recorded cross-provider failover event for telemetry and UI digest."""

    at: float
    session_id: str
    from_platform: str
    to_platform: str
    from_runner: str
    to_runner: str
    from_model: str
    to_model: str
    reason: str  # "limit" | "threshold" | "weekly_threshold" | "return_on_reset" | "wait"
    carried_messages: int = 0
    checkpoint_ref: str = ""
    resets_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "at": self.at,
            "session_id": self.session_id,
            "from_platform": self.from_platform,
            "to_platform": self.to_platform,
            "from_runner": self.from_runner,
            "to_runner": self.to_runner,
            "from_model": self.from_model,
            "to_model": self.to_model,
            "reason": self.reason,
            "carried_messages": self.carried_messages,
            "checkpoint_ref": self.checkpoint_ref,
            "resets_at": self.resets_at,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> FailoverEvent | None:
        try:
            return cls(
                at=float(raw["at"]),
                session_id=str(raw.get("session_id") or ""),
                from_platform=str(raw.get("from_platform") or ""),
                to_platform=str(raw.get("to_platform") or ""),
                from_runner=str(raw.get("from_runner") or ""),
                to_runner=str(raw.get("to_runner") or ""),
                from_model=str(raw.get("from_model") or ""),
                to_model=str(raw.get("to_model") or ""),
                reason=str(raw.get("reason") or "limit"),
                carried_messages=int(raw.get("carried_messages") or 0),
                checkpoint_ref=str(raw.get("checkpoint_ref") or ""),
                resets_at=float(raw["resets_at"]) if raw.get("resets_at") is not None else None,
            )
        except (KeyError, TypeError, ValueError):
            log.debug("provider_failover: skipping malformed event record", exc_info=True)
            return None


@dataclass(frozen=True, slots=True)
class FailoverDecision:
    """Outcome of a preemptive or reactive cross-provider failover check."""

    #: ``"switch"`` or ``"wait"``.
    action: str
    reason: str  # "limit" | "threshold" | "weekly_threshold" | "return_on_reset" | "wait"
    from_runner: str
    from_platform: str
    to_runner: str = ""
    to_platform: str = ""
    to_model: str = ""
    wait_seconds: float = 0.0
    resets_at: float | None = None
    spent_percent: float | None = None
    threshold_percent: float | None = None


@dataclass(slots=True)
class _RuntimeState:
    #: platform -> epoch seconds until which it is considered exhausted.
    exhausted: dict[str, float] = field(default_factory=dict)
    #: session_id -> epoch seconds when the user manually stopped the session.
    user_stopped: dict[str, float] = field(default_factory=dict)
    #: session_id -> original runner before failover (used by return_on_reset).
    home_runner: dict[str, str] = field(default_factory=dict)
    #: Recent failover events, oldest to newest.
    events: deque[FailoverEvent] = field(default_factory=lambda: deque(maxlen=MAX_EVENTS))
    loaded: bool = False


_LOCK = threading.Lock()
_STATE = _RuntimeState()


def _now() -> float:
    return time.time()


def _state_path() -> Path:
    from dodaios.core.paths import user_data_dir

    return user_data_dir() / "agentic_ide" / "provider_failover_state.json"


def _ensure_loaded_locked() -> None:
    if _STATE.loaded:
        return
    _STATE.loaded = True
    path = _state_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:  # first run before any failover state was written
        return
    except (OSError, ValueError) as exc:
        log.warning("provider_failover: state unreadable (%s); starting clean", exc)
        return
    if not isinstance(raw, dict):
        return
    now = _now()
    ex = raw.get("exhausted")
    if isinstance(ex, dict):
        for k, v in ex.items():
            if isinstance(v, int | float) and float(v) > now:
                _STATE.exhausted[str(k)] = float(v)
    stopped = raw.get("user_stopped")
    if isinstance(stopped, dict):
        for k, v in stopped.items():
            if isinstance(v, int | float):
                _STATE.user_stopped[str(k)] = float(v)
    homes = raw.get("home_runner")
    if isinstance(homes, dict):
        for k, v in homes.items():
            if isinstance(v, str) and v.strip():
                _STATE.home_runner[str(k)] = v.strip()
    events = raw.get("events")
    if isinstance(events, list):
        for item in events[-MAX_EVENTS:]:
            if isinstance(item, dict):
                parsed = FailoverEvent.from_dict(item)
                if parsed is not None:
                    _STATE.events.append(parsed)


def _save_state_locked() -> None:
    now = _now()
    payload = json.dumps(
        {
            "exhausted": {k: v for k, v in _STATE.exhausted.items() if v > now},
            "user_stopped": dict(list(_STATE.user_stopped.items())[-500:]),
            "home_runner": dict(list(_STATE.home_runner.items())[-500:]),
            "events": [ev.to_dict() for ev in _STATE.events],
        },
        indent=1,
    )
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{uuid4().hex[:8]}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        log.warning("provider_failover: could not persist state (%s)", exc)


def reset(*, clear_disk: bool = False) -> None:
    """Clear in-memory state (and optionally disk state). Primarily for tests."""
    with _LOCK:
        _STATE.exhausted.clear()
        _STATE.user_stopped.clear()
        _STATE.home_runner.clear()
        _STATE.events.clear()
        _STATE.loaded = True
    if clear_disk:
        try:
            _state_path().unlink(missing_ok=True)
        except OSError as exc:
            log.debug("provider_failover: could not remove state file during reset (%s)", exc)


# --------------------------------------------------------- config readers


def _ide_config() -> Any:
    try:
        from dodaios.core.config import load_config

        return getattr(load_config(), "agentic_ide", None)
    except (ImportError, OSError, ValueError, RuntimeError):
        log.debug("provider_failover: config unavailable; using defaults", exc_info=True)
        return None


def enabled() -> bool:
    """Whether automatic cross-provider failover is enabled in ``[agentic_ide]``."""
    ide = _ide_config()
    return bool(getattr(ide, "provider_failover", True)) if ide is not None else True


def configured_order() -> list[str]:
    """Configured provider failover order (normalized platform/runner ids)."""
    ide = _ide_config()
    raw = getattr(ide, "provider_failover_order", None) if ide is not None else None
    if not isinstance(raw, list | tuple):
        return []
    return [str(item).strip().lower() for item in raw if str(item).strip()]


def configured_thresholds() -> dict[str, float]:
    """Per-platform usage thresholds (percent)."""
    ide = _ide_config()
    raw = getattr(ide, "provider_failover_thresholds", None) if ide is not None else None
    if not isinstance(raw, dict):
        return {}
    return {
        platform_for_id(str(k)): max(MIN_THRESHOLD_PERCENT, min(MAX_THRESHOLD_PERCENT, float(v)))
        for k, v in raw.items()
        if str(k).strip()
    }


def configured_weekly_thresholds() -> dict[str, float]:
    """Optional per-platform 7-day weekly window thresholds (percent)."""
    ide = _ide_config()
    raw = getattr(ide, "provider_failover_weekly_thresholds", None) if ide is not None else None
    if not isinstance(raw, dict):
        return {}
    return {
        platform_for_id(str(k)): max(MIN_THRESHOLD_PERCENT, min(MAX_THRESHOLD_PERCENT, float(v)))
        for k, v in raw.items()
        if str(k).strip()
    }


def return_policy() -> str:
    """``'stay'`` or ``'return_on_reset'``."""
    ide = _ide_config()
    raw = str(getattr(ide, "provider_failover_return_policy", "stay") or "stay").strip().lower()
    return raw if raw in RETURN_POLICIES else "stay"


def wait_if_reset_under_s() -> int:
    """Max seconds to wait natively when a reset is imminent (0 disables)."""
    ide = _ide_config()
    raw = getattr(ide, "provider_failover_wait_if_reset_under_s", 180) if ide is not None else 180
    try:
        return max(0, min(1800, int(raw)))
    except (TypeError, ValueError):  # non-numeric config value falls back to default
        return 180


def threshold_for(platform_or_runner: str, *, default: float | None = None) -> float:
    """Effective usage threshold (%) for *platform_or_runner*."""
    platform = platform_for_id(platform_or_runner)
    per = configured_thresholds()
    if platform in per:
        return per[platform]
    if default is not None:
        return max(MIN_THRESHOLD_PERCENT, min(MAX_THRESHOLD_PERCENT, float(default)))
    try:
        from dodaios import agent_accounts

        return float(agent_accounts.auto_switch().at_percent)
    except (ImportError, OSError, ValueError, RuntimeError):
        log.debug(
            "provider_failover: auto_switch threshold unavailable; using default",
            exc_info=True,
        )
        return DEFAULT_THRESHOLD_PERCENT


def weekly_threshold_for(platform_or_runner: str) -> float | None:
    """Optional 7-day weekly threshold (%) for *platform_or_runner*, or ``None``."""
    platform = platform_for_id(platform_or_runner)
    return configured_weekly_thresholds().get(platform)


# --------------------------------------------------------- runner <-> platform


def platform_for_id(runner_or_platform: str) -> str:
    """Normalize a runner id (``claude-cli``), provider id, or platform id to a platform key."""
    key = (runner_or_platform or "").strip().lower()
    if not key:
        return ""
    key = _PLATFORM_SYNONYMS.get(key, key)
    if key in _RUNNER_PLATFORM_ALIASES:
        return _RUNNER_PLATFORM_ALIASES[key]
    if key in _PLATFORM_TO_RUNNER:
        return key
    row = provider_row(key)
    if row is not None:
        if row.runner in _RUNNER_PLATFORM_ALIASES:
            return _RUNNER_PLATFORM_ALIASES[row.runner]
        return row.id
    if key.endswith("-cli"):
        return _PLATFORM_SYNONYMS.get(key[:-4], key[:-4])
    return key


def runner_for_platform(platform_or_runner: str) -> str:
    """Map a platform or runner id back to its registered CLI runner id, or ``''``."""
    key = (platform_or_runner or "").strip().lower()
    if not key:
        return ""
    if key in CLI_RUNNERS:
        return key
    key = _PLATFORM_SYNONYMS.get(key, key)
    if key in _PLATFORM_TO_RUNNER and _PLATFORM_TO_RUNNER[key] in CLI_RUNNERS:
        return _PLATFORM_TO_RUNNER[key]
    for row in PROVIDER_ROWS:
        if row.id == key and row.runner in CLI_RUNNERS:
            return row.runner
    candidate = f"{key}-cli"
    return candidate if candidate in CLI_RUNNERS else ""


def display_name_for(platform_or_runner: str) -> str:
    """Human-readable label for a platform or runner."""
    platform = platform_for_id(platform_or_runner)
    try:
        from dodaios.workspace.agents import get_agent

        entry = get_agent(platform)
        if entry is not None and entry.display_name:
            return str(entry.display_name)
    except (ImportError, OSError, ValueError, RuntimeError):
        log.debug(
            "provider_failover: agent display name lookup failed for %s",
            platform,
            exc_info=True,
        )
    runner = runner_for_platform(platform)
    for row in PROVIDER_ROWS:
        if row.runner == runner or row.id == platform:
            return row.label
    return platform or platform_or_runner


# --------------------------------------------------------- semantic model tier


def _model_tier(model: str) -> str:
    """Classify a model id into ``flagship`` | ``balanced`` | ``fast``."""
    low = (model or "").strip().lower()
    if not low:
        return "flagship"
    if any(
        tok in low for tok in ("haiku", "mini", "nano", "flash", "lite", "terra", "luna", "small")
    ):
        return "fast"
    if any(tok in low for tok in ("sonnet", "astra", "medium", "balanced")):
        return "balanced"
    if any(tok in low for tok in ("opus", "fable", "sol", "pro", "ultra", "max", "o3", "o1")):
        return "flagship"
    return "balanced"


def _pick_target_from_pool(target_runner: str, pool: list[str], source_model: str) -> str:
    """Choose the best non-limited model from *pool*, matching *source_model*'s peer tier."""
    available = [
        model for model in pool if mf.limited_until(target_runner, "", model) is None
    ] or list(pool)
    if source_model and mf.tier_of(source_model) is not None:
        return mf.by_peer_tier(available, source_model)[0]
    tier = _model_tier(source_model)
    return next((model for model in available if _model_tier(model) == tier), available[0])


def target_model_for(target_runner: str, source_model: str = "") -> str:
    """Pick a tier-matched model on *target_runner* for *source_model*."""
    chain = mf.chain_for(target_runner)
    if target_runner == "codex-cli":
        from dodaios.agent_chat import runner_cli

        try:
            models = runner_cli.read_codex_models()
        except (OSError, RuntimeError, ValueError) as exc:
            log.debug("provider_failover: target catalog unavailable (%s)", type(exc).__name__)
            return ""
        if not models:
            return ""
        offered = [str(row["id"]) for row in models]
        preferred = [model for model in chain if model in offered] or offered
        return _pick_target_from_pool(target_runner, preferred, source_model)
    if chain:
        return _pick_target_from_pool(target_runner, list(chain), source_model)
    for row in PROVIDER_ROWS:
        if row.runner == target_runner and row.default_model:
            return row.default_model
    return ""


# --------------------------------------------------------- manual-stop & home state


def mark_user_stopped(session_id: str) -> None:
    """Record that the user manually stopped *session_id* (blocks auto-switch/resume)."""
    if not session_id:
        return
    with _LOCK:
        _ensure_loaded_locked()
        _STATE.user_stopped[session_id] = _now()
        _save_state_locked()


def clear_user_stopped(session_id: str) -> None:
    """Clear the manual-stop flag when the user sends a fresh message."""
    if not session_id:
        return
    with _LOCK:
        _ensure_loaded_locked()
        if session_id in _STATE.user_stopped:
            _STATE.user_stopped.pop(session_id, None)
            _save_state_locked()


def is_user_stopped(session_id: str) -> bool:
    """Whether *session_id* was manually stopped by the user."""
    if not session_id:
        return False
    with _LOCK:
        _ensure_loaded_locked()
        return session_id in _STATE.user_stopped


def record_home_runner(session_id: str, runner: str) -> None:
    """Remember a session's original runner before its first cross-provider switch."""
    if not session_id or not runner:
        return
    with _LOCK:
        _ensure_loaded_locked()
        if session_id not in _STATE.home_runner:
            _STATE.home_runner[session_id] = runner
            _save_state_locked()


def clear_home_runner(session_id: str) -> None:
    """Clear the home runner (e.g. once returned home or manually switched)."""
    if not session_id:
        return
    with _LOCK:
        _ensure_loaded_locked()
        if session_id in _STATE.home_runner:
            _STATE.home_runner.pop(session_id, None)
            _save_state_locked()


def home_runner_for(session_id: str) -> str:
    if not session_id:
        return ""
    with _LOCK:
        _ensure_loaded_locked()
        return _STATE.home_runner.get(session_id, "")


def mark_exhausted(
    platform_or_runner: str, until: float | None, *, now: float | None = None
) -> float:
    """Mark a platform as exhausted until *until* (or now + DEFAULT_EXHAUSTED_S)."""
    platform = platform_for_id(platform_or_runner)
    moment = _now() if now is None else now
    deadline = until if (until is not None and until > moment) else moment + DEFAULT_EXHAUSTED_S
    with _LOCK:
        _ensure_loaded_locked()
        _STATE.exhausted[platform] = max(deadline, _STATE.exhausted.get(platform, 0.0))
        _save_state_locked()
        return _STATE.exhausted[platform]


def clear_exhausted(platform_or_runner: str) -> None:
    """Allow an explicit provider selection to retry a previously refused seat."""
    platform = platform_for_id(platform_or_runner)
    with _LOCK:
        _ensure_loaded_locked()
        if platform in _STATE.exhausted:
            _STATE.exhausted.pop(platform)
            _save_state_locked()


def is_exhausted(platform_or_runner: str, *, now: float | None = None) -> bool:
    """Whether *platform_or_runner* is currently marked exhausted."""
    platform = platform_for_id(platform_or_runner)
    moment = _now() if now is None else now
    with _LOCK:
        _ensure_loaded_locked()
        until = _STATE.exhausted.get(platform)
        if until is None:
            return False
        if until <= moment:
            _STATE.exhausted.pop(platform, None)
            return False
        return True


def exhausted_until(platform_or_runner: str, *, now: float | None = None) -> float | None:
    platform = platform_for_id(platform_or_runner)
    moment = _now() if now is None else now
    with _LOCK:
        _ensure_loaded_locked()
        until = _STATE.exhausted.get(platform)
        return until if (until is not None and until > moment) else None


def record_event(event: FailoverEvent) -> None:
    with _LOCK:
        _ensure_loaded_locked()
        _STATE.events.append(event)
        _save_state_locked()


def recent_events() -> list[FailoverEvent]:
    with _LOCK:
        _ensure_loaded_locked()
        return list(reversed(_STATE.events))


# --------------------------------------------------------- usage evaluation


def _window_resets_epoch(window: Any) -> float | None:
    raw = getattr(window, "resets_at", None)
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except ValueError:  # unparseable reset timestamp is treated as unknown
        return None


def _is_reading_fresh(usage: Any, *, now: float) -> bool:
    """Cached readings older than MAX_CACHED_AGE_S are not trusted for preemptive switches."""
    if usage is None or getattr(usage, "status", "") != "ok":
        return False
    source = str(getattr(usage, "source", "live") or "live").lower()
    if source == "live":
        return True
    as_of = getattr(usage, "as_of", None)
    if not isinstance(as_of, int | float):
        return False
    return (now - float(as_of)) <= MAX_CACHED_AGE_S


def _seat_usage_summary(
    usage: Any, *, moment: float, platform: str = ""
) -> tuple[float, float | None, float | None] | None:
    """Return ``(overall_pct, weekly_pct, earliest_reset)`` for one fresh seat reading."""
    if not _is_reading_fresh(usage, now=moment):
        return None
    windows = getattr(usage, "windows", None) or ()
    if not windows:
        return None
    seat_overall: float | None = None
    seat_weekly: float | None = None
    earliest_reset: float | None = None
    for win in windows:
        kind = str(getattr(win, "kind", "") or "")
        if kind == "weekly_scoped":
            continue
        # Antigravity emits secondary vendor-group 5h buckets as ``other`` while
        # its primary Gemini Models quota uses ``session``/``weekly``; a spent
        # secondary group must not hide a healthy primary Gemini seat.
        if platform == "antigravity" and kind == "other":
            continue
        resets = _window_resets_epoch(win)
        if resets is not None and resets <= moment:
            continue
        pct = float(getattr(win, "percent", 0.0) or 0.0)
        seat_overall = pct if seat_overall is None else max(seat_overall, pct)
        if kind == "weekly":
            seat_weekly = pct if seat_weekly is None else max(seat_weekly, pct)
        if resets is not None and (earliest_reset is None or resets < earliest_reset):
            earliest_reset = resets
    if seat_overall is None:
        return None
    return seat_overall, seat_weekly, earliest_reset


def evaluate_platform_usage(
    platform: str,
    usages: list[Any],
    *,
    now: float | None = None,
) -> tuple[float | None, float | None, float | None]:
    """Summarize the healthiest subscription seat on *platform*.

    Returns ``(best_session_or_worst_pct, best_weekly_pct, earliest_reset_epoch)``
    across all fresh readings on *platform*. Lower spent percent is healthier.
    """
    canonical = platform_for_id(platform)
    moment = _now() if now is None else now
    best_overall: float | None = None
    best_weekly: float | None = None
    earliest_reset: float | None = None

    for usage in usages:
        summary = _seat_usage_summary(usage, moment=moment, platform=canonical)
        if summary is None:
            continue
        seat_overall, seat_weekly, seat_reset = summary
        if best_overall is None or seat_overall < best_overall:
            best_overall = seat_overall
        if seat_weekly is not None and (best_weekly is None or seat_weekly < best_weekly):
            best_weekly = seat_weekly
        if seat_reset is not None and (earliest_reset is None or seat_reset < earliest_reset):
            earliest_reset = seat_reset

    return best_overall, best_weekly, earliest_reset


def _subscription_platforms() -> list[str]:
    """All subscription-capable platforms in deterministic order."""
    platforms: list[str] = []
    try:
        from dodaios import agent_accounts

        platforms.extend(agent_accounts.platforms())
    except (ImportError, OSError, RuntimeError):
        log.debug("provider_failover: agent_accounts platforms unavailable", exc_info=True)
    for platform in _SINGLE_LOGIN_SUBSCRIPTION_PLATFORMS:
        if platform not in platforms:
            platforms.append(platform)
    return platforms


def _single_login_subscription_seat(platform: str) -> Any | None:
    """Return the read-only subscription snapshot for single-login CLIs outside agent_accounts."""
    if platform == "antigravity":
        from dodaios.google_cli import usage as google_usage

        return google_usage.seat()
    return None


def _single_login_subscription_connected(platform: str) -> bool:
    """Whether a single-login subscription CLI outside ``agent_accounts`` is ready to run."""
    if platform == "antigravity":
        seat = _single_login_subscription_seat(platform)
        return bool(seat is not None and seat.connected and seat.mode == "subscription")
    if platform == "glm":
        from dodaios.agent_chat.runner_cli import cli_installed
        from dodaios.workspace.agents import glm_spawn_env

        return glm_spawn_env() is not None and cli_installed("glm-cli")
    return False


def _has_connected_subscription(platform: str) -> bool:
    """Billing safety: True only when *platform* has a signed-in subscription seat."""
    canonical = platform_for_id(platform)
    try:
        from dodaios import agent_accounts

        if canonical in agent_accounts.platforms():
            for snap in agent_accounts.snapshots(canonical):
                if snap.connected and snap.mode == "subscription":
                    return True
            return False
        return _single_login_subscription_connected(canonical)
    except (ImportError, OSError, ValueError, RuntimeError):
        log.debug("provider_failover: subscription check failed for %s", platform, exc_info=True)
        return False


def _usage_accounts_for_platforms(platforms: list[str]) -> list[Any]:
    """Resolve connected subscription accounts whose usage ``agent_usage`` can read."""
    try:
        from dodaios import agent_accounts, agent_usage
    except ImportError:
        log.debug("provider_failover: usage modules unavailable", exc_info=True)
        return []
    account_platforms = set(agent_accounts.platforms())
    accounts: list[Any] = []
    for platform in platforms:
        canonical = platform_for_id(platform)
        if not agent_usage.supports_usage(canonical):
            continue
        if canonical not in account_platforms:
            try:
                seat = _single_login_subscription_seat(canonical)
            except (ImportError, OSError, ValueError, RuntimeError):
                log.debug(
                    "provider_failover: single-login seat unavailable for %s",
                    canonical,
                    exc_info=True,
                )
                seat = None
            if seat is not None and seat.connected and seat.mode == "subscription":
                accounts.append(seat.account)
            continue
        try:
            snaps = agent_accounts.snapshots(canonical)
        except (OSError, ValueError, RuntimeError):
            log.debug("provider_failover: snapshots unavailable for %s", canonical, exc_info=True)
            continue
        for snap in snaps:
            if snap.connected and snap.mode == "subscription":
                accounts.append(snap.account)
    return accounts


def _collect_usage_for_platforms(platforms: list[str]) -> dict[str, list[Any]]:
    """Read cached/live usage for connected subscription seats of *platforms*."""
    out: dict[str, list[Any]] = {}
    accounts = _usage_accounts_for_platforms(platforms)
    if not accounts:
        return out
    try:
        from dodaios import agent_usage

        readings = agent_usage.collect(accounts)
    except (ImportError, OSError, ValueError, RuntimeError):
        log.debug("provider_failover: usage collection failed", exc_info=True)
        return out
    for acct in accounts:
        reading = readings.get(acct.id)
        if reading is not None:
            out.setdefault(platform_for_id(acct.platform), []).append(reading)
    return out


def effective_order() -> list[str]:
    """Effective ordered list of platforms participating in cross-provider failover."""
    available = _subscription_platforms()
    configured = [platform_for_id(item) for item in configured_order()]
    ordered: list[str] = []
    for item in configured:
        if item and item in available and item not in ordered and runner_for_platform(item):
            ordered.append(item)
    for item in available:
        if item not in ordered and runner_for_platform(item):
            ordered.append(item)
    return ordered


def _any_runner(_runner: str) -> bool:
    return True


def _order_of(takes_over: Callable[[str], bool]) -> list[str]:
    """:func:`effective_order` of the platforms whose runner can take the turn over."""
    runners = ((platform, runner_for_platform(platform)) for platform in effective_order())
    return [platform for platform, runner in runners if runner and takes_over(runner)]


def _exceeds_threshold(
    platform: str,
    overall_pct: float | None,
    weekly_pct: float | None,
    *,
    hysteresis: float = 0.0,
) -> tuple[str, float, float] | None:
    """Return ``(reason, spent_pct, threshold_pct)`` if *platform* is over threshold."""
    w_thresh = weekly_threshold_for(platform)
    if w_thresh is not None and weekly_pct is not None and weekly_pct >= (w_thresh - hysteresis):
        return "weekly_threshold", weekly_pct, w_thresh
    thresh = threshold_for(platform)
    if overall_pct is not None and overall_pct >= (thresh - hysteresis):
        return "threshold", overall_pct, thresh
    return None


def _pick_target_platform(
    *,
    exclude_platforms: set[str],
    usage_by_platform: dict[str, list[Any]],
    now: float,
    order: list[str] | None = None,
) -> tuple[str, float | None] | None:
    """Choose the healthiest eligible subscription platform not in *exclude_platforms*."""
    candidates_order = order if order is not None else effective_order()
    ranked: list[tuple[int, float, int, str, float | None]] = []
    for idx, platform in enumerate(candidates_order):
        if platform in exclude_platforms:
            continue
        if not runner_for_platform(platform):
            continue
        if not _has_connected_subscription(platform):
            continue
        if is_exhausted(platform, now=now):
            continue
        overall, weekly, _reset = evaluate_platform_usage(
            platform, usage_by_platform.get(platform, []), now=now
        )
        if _exceeds_threshold(platform, overall, weekly, hysteresis=0.0) is not None:
            continue
        # Prefer measured platforms with the most remaining headroom; unmeasured
        # connected subscriptions act as a last resort in configured order.
        if overall is not None:
            ranked.append((0, overall, idx, platform, overall))
        else:
            ranked.append((1, 0.0, idx, platform, None))
    if not ranked:
        return None
    ranked.sort(key=lambda item: (item[0], item[1], item[2]))
    return ranked[0][3], ranked[0][4]


# --------------------------------------------------------- decision entrypoints


def _session_eligible(session: Any) -> str:
    """Return the session id when *session* may use automatic failover, else ``''``."""
    if not enabled():
        return ""
    if getattr(session, "surface", "") not in ELIGIBLE_SURFACES:
        return ""
    if getattr(session, "computer_id", ""):
        return ""
    session_id = str(getattr(session, "session_id", "") or "")
    return "" if is_user_stopped(session_id) else session_id


def _return_home_decision(
    session: Any,
    *,
    session_id: str,
    current_runner: str,
    current_platform: str,
    usages: dict[str, list[Any]],
    moment: float,
) -> FailoverDecision | None:
    """Return a clean turn-boundary switch-back decision when ``return_on_reset`` applies."""
    if return_policy() != "return_on_reset":
        return None
    home = home_runner_for(session_id)
    if not home or home == current_runner:
        return None
    home_platform = platform_for_id(home)
    if (
        not home_platform
        or not _has_connected_subscription(home_platform)
        or is_exhausted(home_platform, now=moment)
    ):
        return None
    h_overall, h_weekly, _h_reset = evaluate_platform_usage(
        home_platform, usages.get(home_platform, []), now=moment
    )
    if _exceeds_threshold(home_platform, h_overall, h_weekly, hysteresis=HYSTERESIS_PERCENT):
        return None
    return FailoverDecision(
        action="switch",
        reason="return_on_reset",
        from_runner=current_runner,
        from_platform=current_platform,
        to_runner=home,
        to_platform=home_platform,
        to_model=target_model_for(home, str(getattr(session, "model", "") or "")),
        spent_percent=h_overall,
        threshold_percent=threshold_for(home_platform),
    )


def check_preemptive_switch(
    session: Any,
    *,
    current_runner: str,
    usage_by_platform: dict[str, list[Any]] | None = None,
    now: float | None = None,
    takes_over: Callable[[str], bool] = _any_runner,
) -> FailoverDecision | None:
    """Decide before starting a turn whether to switch provider preemptively. A runner that
    ``takes_over`` refuses is passed over."""
    session_id = _session_eligible(session)
    current_platform = platform_for_id(current_runner)
    if not session_id or not current_platform:
        return None

    moment = _now() if now is None else now
    order = _order_of(takes_over)
    usages = (
        usage_by_platform
        if usage_by_platform is not None
        else _collect_usage_for_platforms(order)
    )

    home_decision = _return_home_decision(
        session,
        session_id=session_id,
        current_runner=current_runner,
        current_platform=current_platform,
        usages=usages,
        moment=moment,
    )
    if home_decision is not None and takes_over(home_decision.to_runner):
        return home_decision

    overall, weekly, earliest_reset = evaluate_platform_usage(
        current_platform, usages.get(current_platform, []), now=moment
    )
    over = _exceeds_threshold(current_platform, overall, weekly, hysteresis=0.0)
    if over is None and overall is not None and is_exhausted(current_platform, now=moment):
        # A fresh healthy seat reading supersedes a persisted platform-wide refusal.
        # A model-specific refusal is handled after the runner actually responds.
        clear_exhausted(current_platform)
    if over is None and not is_exhausted(current_platform, now=moment):
        return None

    picked = _pick_target_platform(
        exclude_platforms={current_platform},
        usage_by_platform=usages,
        now=moment,
        order=order,
    )
    if picked is None:
        return None
    target_runner = runner_for_platform(picked[0])
    if not target_runner or target_runner == current_runner:
        return None
    return FailoverDecision(
        action="switch",
        reason=over[0] if over is not None else "limit",
        from_runner=current_runner,
        from_platform=current_platform,
        to_runner=target_runner,
        to_platform=picked[0],
        to_model=target_model_for(target_runner, str(getattr(session, "model", "") or "")),
        resets_at=earliest_reset,
        spent_percent=over[1] if over is not None else overall,
        threshold_percent=over[2] if over is not None else threshold_for(current_platform),
    )


def _imminent_wait_decision(
    current_runner: str,
    current_platform: str,
    resets_at: float | None,
    *,
    moment: float,
) -> FailoverDecision | None:
    """Wait-vs-switch guard: wait natively when quota resets within ``wait_if_reset_under_s``."""
    wait_cap = wait_if_reset_under_s()
    if wait_cap <= 0 or resets_at is None:
        return None
    remaining = resets_at - moment
    if not (0 < remaining <= wait_cap):
        return None
    return FailoverDecision(
        action="wait",
        reason="wait",
        from_runner=current_runner,
        from_platform=current_platform,
        wait_seconds=remaining,
        resets_at=resets_at,
    )


def _record_reactive_limit(
    session: Any,
    *,
    current_runner: str,
    current_platform: str,
    current_model: str,
    hit: mf.LimitHit,
    moment: float,
    allow_wait: bool,
    seat: str,
) -> tuple[bool, FailoverDecision | None]:
    """Record a mid-turn limit and return ``(stop, optional_wait_decision)``."""
    surface = str(getattr(session, "surface", "") or "")
    family_only = mf.switch_helps(hit) and bool(
        mf.candidates(current_runner, current_model, hit=hit, seat=seat)
    )
    if family_only:
        mf.note_limited(current_runner, seat, current_model, hit)
        return (surface in _MODEL_FALLBACK_SURFACES and mf.enabled()), None
    if allow_wait:
        wait_decision = _imminent_wait_decision(
            current_runner, current_platform, hit.resets_at, moment=moment
        )
        if wait_decision is not None:
            return True, wait_decision
    exhaust_until = (
        hit.resets_at
        if hit.resets_at is not None
        else (moment + RATE_EXHAUSTED_S if hit.kind == "rate" else None)
    )
    mark_exhausted(current_platform, exhaust_until, now=moment)
    return False, None


def choose_reactive_target(
    session: Any,
    *,
    current_runner: str,
    error: str | None,
    signal: mf.LimitSignal | None = None,
    visited_runners: set[str] | None = None,
    usage_by_platform: dict[str, list[Any]] | None = None,
    now: float | None = None,
    allow_wait: bool = True,
    seat: str = "",
    takes_over: Callable[[str], bool] = _any_runner,
) -> FailoverDecision | None:
    """Decide how to recover when *current_runner* fails mid-turn with a usage limit. A runner
    that ``takes_over`` refuses is passed over."""
    if not _session_eligible(session):
        return None
    current_model = str(getattr(session, "model", "") or "")
    hit = mf.detect(error, signal, model=current_model)
    current_platform = platform_for_id(current_runner)
    if hit is None or hit.kind not in {"usage", "rate"} or not current_platform:
        return None

    moment = _now() if now is None else now
    stop, wait_decision = _record_reactive_limit(
        session,
        current_runner=current_runner,
        current_platform=current_platform,
        current_model=current_model,
        hit=hit,
        moment=moment,
        allow_wait=allow_wait,
        seat=seat,
    )
    if stop:
        return wait_decision
    visited = set(visited_runners or ()) | {current_runner}

    exclude_platforms = {platform_for_id(r) for r in visited if platform_for_id(r)}
    order = _order_of(takes_over)
    usages = (
        usage_by_platform
        if usage_by_platform is not None
        else _collect_usage_for_platforms(order)
    )
    picked = _pick_target_platform(
        exclude_platforms=exclude_platforms,
        usage_by_platform=usages,
        now=moment,
        order=order,
    )
    if picked is None:
        return None
    target_runner = runner_for_platform(picked[0])
    if not target_runner or target_runner in visited:
        return None
    return FailoverDecision(
        action="switch",
        reason="limit",
        from_runner=current_runner,
        from_platform=current_platform,
        to_runner=target_runner,
        to_platform=picked[0],
        to_model=target_model_for(target_runner, str(getattr(session, "model", "") or "")),
        resets_at=hit.resets_at,
    )


# --------------------------------------------------------- lightweight git checkpoint


def capture_git_checkpoint(cwd: str | Path | None, session_id: str) -> str:
    """Create a silent git snapshot ref (``git stash create``) without touching the worktree.

    Returns the created ref name (``refs/dodaios/failover/...``) or ``""`` when
    *cwd* is not a git repo, has no uncommitted changes, or git is unavailable. Also
    when files are behind a content filter only the repository defines: it must not
    run here, and without it the text it keeps back would be stored.
    """
    if not cwd:
        return ""
    folder = Path(cwd)
    if not folder.is_dir():
        return ""
    try:
        argv, env = passive_git(folder, ["stash", "create"], exact=True)
        created = subprocess.run(
            argv,
            cwd=str(folder),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5.0,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("provider_failover: no git snapshot before the switch (%s)", exc)
        return ""
    commit = (created.stdout or "").strip()
    if created.returncode != 0 or not commit:
        return ""
    safe_id = _SAFE_REF_RE.sub("-", session_id or "session")[:32].strip("-") or "session"
    ref_name = f"refs/dodaios/failover/{safe_id}/{int(_now())}"
    try:
        argv, env = passive_git(folder, ["update-ref", ref_name, commit])
        updated = subprocess.run(
            argv,
            cwd=str(folder),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5.0,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("provider_failover: git update-ref skipped (%s)", exc)
        return ""
    return ref_name if updated.returncode == 0 else ""


# --------------------------------------------------------- notices & UI status


def failover_notice(
    decision: FailoverDecision, *, carried_messages: int = 0, checkpoint_ref: str = ""
) -> dict[str, Any]:
    """Structured timeline notice payload for an automatic cross-provider switch."""
    from_label = display_name_for(decision.from_platform)
    to_label = display_name_for(decision.to_platform)
    model_label = mf.model_label(decision.to_model) if decision.to_model else ""
    if decision.reason == "return_on_reset":
        text = (
            f"{to_label} quota reset; returning to {to_label}"
            + (f" ({model_label})" if model_label else "")
            + "."
        )
    elif (
        decision.reason in {"threshold", "weekly_threshold"}
        and decision.threshold_percent is not None
    ):
        pct_val = (
            decision.spent_percent
            if decision.spent_percent is not None
            else decision.threshold_percent
        )
        pct = f"{pct_val:.0f}%"
        window_note = " weekly" if decision.reason == "weekly_threshold" else ""
        text = (
            f"{from_label} reached its{window_note} reserve threshold ({pct} / "
            f"{decision.threshold_percent:.0f}%); switching to {to_label}"
            + (f" ({model_label})" if model_label else "")
            + " with context handover."
        )
    else:
        text = (
            f"{from_label} reached its usage limit; continuing on {to_label}"
            + (f" ({model_label})" if model_label else "")
            + " with context handover."
        )
    return {
        "kind": NOTICE_KIND,
        "text": text,
        "reason": decision.reason,
        "from_runner": decision.from_runner,
        "to_runner": decision.to_runner,
        "from_platform": decision.from_platform,
        "to_platform": decision.to_platform,
        "from_label": from_label,
        "to_label": to_label,
        "to_model": decision.to_model,
        "carried_messages": carried_messages,
        "checkpoint_ref": checkpoint_ref,
        "resets_at": (
            datetime.fromtimestamp(decision.resets_at, tz=UTC).isoformat()
            if decision.resets_at
            else None
        ),
    }


def waiting_notice(decision: FailoverDecision) -> dict[str, Any]:
    """Structured notice payload when waiting briefly for an imminent quota reset."""
    from_label = display_name_for(decision.from_platform)
    secs = max(1, int(round(decision.wait_seconds)))
    return {
        "kind": WAITING_NOTICE_KIND,
        "text": f"{from_label} quota resets in ~{secs}s; waiting briefly to resume natively.",
        "platform": decision.from_platform,
        "runner": decision.from_runner,
        "wait_seconds": secs,
        "resets_at": (
            datetime.fromtimestamp(decision.resets_at, tz=UTC).isoformat()
            if decision.resets_at
            else None
        ),
    }


def status() -> dict[str, Any]:
    """Full status + live routing preview for the Subscriptions side panel."""
    moment = _now()
    order = effective_order()
    usages = _collect_usage_for_platforms(order)
    thresholds_map = configured_thresholds()
    weekly_map = configured_weekly_thresholds()
    platform_rows: list[dict[str, Any]] = []
    preview: list[dict[str, Any]] = []

    for platform in order:
        runner = runner_for_platform(platform)
        connected_sub = _has_connected_subscription(platform)
        overall, weekly, _reset = evaluate_platform_usage(
            platform, usages.get(platform, []), now=moment
        )
        ex_until = exhausted_until(platform, now=moment)
        thresh = threshold_for(platform)
        w_thresh = weekly_threshold_for(platform)
        over = _exceeds_threshold(platform, overall, weekly, hysteresis=0.0)
        platform_rows.append(
            {
                "platform": platform,
                "runner": runner,
                "display_name": display_name_for(platform),
                "connected_subscription": connected_sub,
                "spent_percent": round(overall, 1) if overall is not None else None,
                "weekly_percent": round(weekly, 1) if weekly is not None else None,
                "threshold": thresh,
                "weekly_threshold": w_thresh,
                "exhausted_until": ex_until,
                "available": connected_sub and ex_until is None and over is None,
            }
        )
        picked = _pick_target_platform(
            exclude_platforms={platform},
            usage_by_platform=usages,
            now=moment,
            order=order,
        )
        preview.append(
            {
                "from_platform": platform,
                "from_label": display_name_for(platform),
                "next_platform": picked[0] if picked else None,
                "next_label": display_name_for(picked[0]) if picked else None,
                "next_model": target_model_for(runner_for_platform(picked[0])) if picked else "",
                "next_spent_percent": (
                    round(picked[1], 1) if (picked and picked[1] is not None) else None
                ),
            }
        )

    return {
        "enabled": enabled(),
        "order": order,
        "thresholds": thresholds_map,
        "weekly_thresholds": weekly_map,
        "return_policy": return_policy(),
        "wait_if_reset_under_s": wait_if_reset_under_s(),
        "platforms": platform_rows,
        "preview": preview,
        "events": [ev.to_dict() for ev in recent_events()],
    }


__all__ = [
    "DEFAULT_THRESHOLD_PERCENT",
    "EXHAUSTED_NOTICE_KIND",
    "FAILOVER_CONTINUE_PROMPT",
    "FailoverDecision",
    "FailoverEvent",
    "HYSTERESIS_PERCENT",
    "MAX_CACHED_AGE_S",
    "NOTICE_KIND",
    "WAITING_NOTICE_KIND",
    "capture_git_checkpoint",
    "check_preemptive_switch",
    "choose_reactive_target",
    "clear_exhausted",
    "clear_home_runner",
    "clear_user_stopped",
    "configured_order",
    "configured_thresholds",
    "configured_weekly_thresholds",
    "display_name_for",
    "effective_order",
    "enabled",
    "evaluate_platform_usage",
    "exhausted_until",
    "failover_notice",
    "home_runner_for",
    "is_exhausted",
    "is_user_stopped",
    "mark_exhausted",
    "mark_user_stopped",
    "platform_for_id",
    "recent_events",
    "record_event",
    "record_home_runner",
    "reset",
    "return_policy",
    "runner_for_platform",
    "status",
    "target_model_for",
    "threshold_for",
    "wait_if_reset_under_s",
    "waiting_notice",
    "weekly_threshold_for",
]
