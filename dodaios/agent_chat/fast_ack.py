"""Fast confirmation message for Dodaios Chat turns.

When the person sends a real request in Dodaios Chat (main conversation or a
mid-turn side thread), heavy frontier runners can take 20–180 seconds before
emitting their first ``assistant_text`` line. This module reuses the existing
:mod:`dodaios.voice.instant_ack` composer and pools to send a natural,
short confirmation message as a real ``assistant_text`` bubble after a brief
grace window (~1.5 s) — and cancels immediately if the main model responds
first.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any, Final

log = logging.getLogger(__name__)

#: Brief grace period before sending a fast confirmation bubble in chat.
#: Fast enough to feel immediate (~1.5 s), while letting instant replies win.
FAST_ACK_DELAY_S: Final[float] = 1.5

#: Hard latency budget for flash-LLM contextual ack composition (milliseconds).
FAST_ACK_BUDGET_MS: Final[int] = 900

#: Events that prove the main turn has already spoken or needs user input.
_SUPPRESSING_EVENT_KINDS: Final[frozenset[str]] = frozenset(
    {
        "assistant_text",
        "turn_finished",
        "approval_request",
        "question_asked",
        "credential_requested",
    }
)

_TRIVIAL_CHAT_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:hi|hey|hello|hallo|moin|servus|ok|okay|k|thx|thanks|danke|dankeschön|"  # i18n-allow
    r"merci|gracias|obrigado|obrigada|ja|yes|yep|yeah|nope|no|nein|gut|super|"  # i18n-allow
    r"cool|nice|top|alles klar|passt|perfekt|fertig|bye|tschüss|ciao)[.!?\s]*$",  # i18n-allow
    re.IGNORECASE,
)

# i18n-allow: localized runtime chat output (all supported locales equal)
_FALLBACK_POOLS: Final[dict[str, tuple[str, ...]]] = {
    "de": (  # i18n-allow
        "Ich schaue mir das direkt an.",  # i18n-allow
        "Alles klar, ich prüfe das kurz.",  # i18n-allow
        "Bin dran, ich schaue direkt nach.",  # i18n-allow
    ),
    "en": (
        "On it, taking a look right now.",
        "Got it, checking that now.",
        "I'm looking into that right away.",
    ),
    "es": (  # i18n-allow
        "En ello, lo reviso ahora mismo.",  # i18n-allow
        "Entendido, lo compruebo enseguida.",  # i18n-allow
        "Lo estoy mirando ahora.",  # i18n-allow
    ),
    "pt": (  # i18n-allow
        "Já estou a ver isso.",  # i18n-allow
        "Entendido, vou verificar agora.",  # i18n-allow
        "Estou a tratar disso neste momento.",  # i18n-allow
    ),
    "zh": (  # i18n-allow
        "好的，我马上查看。",  # i18n-allow
        "收到，正在处理。",  # i18n-allow
        "我这就看一下。",  # i18n-allow
    ),
}

_RECENT_FALLBACKS: dict[str, deque[str]] = {}


def _lang_key(language: str) -> str:
    raw = str(language or "").strip().lower().replace("_", "-")
    primary = raw.split("-", 1)[0]
    return primary if primary in _FALLBACK_POOLS else "en"


def _pick_fallback(language: str) -> str:
    key = _lang_key(language)
    pool = _FALLBACK_POOLS[key]
    recent = _RECENT_FALLBACKS.setdefault(key, deque(maxlen=2))
    candidates = [line for line in pool if line not in recent] or list(pool)
    chosen = random.choice(candidates)  # noqa: S311 - phrasing variety, not security
    recent.append(chosen)
    return chosen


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


async def compose_fast_ack_line(
    text: str,
    *,
    language: str,
    brain: Any = None,
    agent_brand: str = "",
    budget_ms: int = FAST_ACK_BUDGET_MS,
) -> str:
    """Return a short, honest confirmation message in ``language``."""
    request = str(text or "").strip()
    if not request:
        return ""
    try:
        from dodaios.voice.instant_ack import (
            compose_contextual_ack,
            pick_instant_ack_text,
            plan_instant_ack,
        )

        composer = getattr(brain, "_readback_composer", None)
        if composer is not None:
            contextual = await compose_contextual_ack(
                composer,
                utterance=request,
                language=language,
                agent_brand=agent_brand,
                budget_ms=budget_ms,
            )
            if contextual:
                return contextual

        from dodaios.brain.turn_planner import plan_turn

        plan = plan_instant_ack(plan_turn(request), request)
        if plan is not None:
            planned = pick_instant_ack_text(
                plan.work_class, language, agent_brand=agent_brand
            )
            if planned:
                return planned
    except Exception:  # broad-except: best-effort ack lookup must never fail a chat turn
        log.debug("fast_ack: contextual/planned ack unavailable, using fallback", exc_info=True)
    return _pick_fallback(language)


class FastAckGuard:
    """Race-free timer that emits one fast confirmation bubble if the turn is quiet."""

    def __init__(
        self,
        *,
        text: str,
        language: str,
        emit_ack: Callable[[str], Awaitable[None]],
        cancel_event: asyncio.Event | None = None,
        brain: Any = None,
        agent_brand: str = "",
        delay_s: float = FAST_ACK_DELAY_S,
        budget_ms: int = FAST_ACK_BUDGET_MS,
    ) -> None:
        self._text = text
        self._language = language
        self._emit_ack = emit_ack
        self._cancel_event = cancel_event
        self._brain = brain
        self._agent_brand = agent_brand
        self._delay_s = max(0.0, float(delay_s))
        self._budget_ms = budget_ms
        self._suppressed = False
        self._emitted = False
        self._task: asyncio.Task[None] | None = None

    @property
    def emitted(self) -> bool:
        return self._emitted

    def start(self) -> None:
        """Schedule the background timer once."""
        if self._task is not None or self._suppressed:
            return
        self._task = asyncio.create_task(self._run(), name="agent-chat-fast-ack")

    def suppress(self) -> None:
        """Cancel any pending confirmation bubble."""
        self._suppressed = True
        task = self._task
        if task is not None and not task.done():
            task.cancel()

    def on_event(self, event: dict[str, Any]) -> None:
        """Suppress the pending ack as soon as the main turn speaks or finishes."""
        if self._suppressed:
            return
        kind = str(event.get("kind") or "")
        if kind in _SUPPRESSING_EVENT_KINDS:
            if kind == "assistant_text":
                payload = event.get("payload") or {}
                if not str(payload.get("text") or "").strip():
                    return
            self.suppress()
            return
        if kind == "notice":
            notice_kind = str((event.get("payload") or {}).get("kind") or "")
            if notice_kind in ("approval_request", "question_asked"):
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

    async def _run(self) -> None:
        try:
            if self._delay_s > 0:
                await asyncio.sleep(self._delay_s)
            if self._suppressed or (self._cancel_event and self._cancel_event.is_set()):
                return
            line = await compose_fast_ack_line(
                self._text,
                language=self._language,
                brain=self._brain,
                agent_brand=self._agent_brand,
                budget_ms=self._budget_ms,
            )
            if not line or self._suppressed or (
                self._cancel_event and self._cancel_event.is_set()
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
    "FastAckGuard",
    "compose_fast_ack_line",
    "should_fast_ack",
]
