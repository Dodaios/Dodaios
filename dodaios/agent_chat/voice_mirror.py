"""Keep spoken turns as chat context, post deliberate written messages, and file call recaps."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any, Final

log = logging.getLogger(__name__)

#: The one chat surface a voice turn belongs in (see module docstring).
SURFACE: Final[str] = "jarvis"
#: Telephony surface / session-id marker (third-party callers; § 201 StGB).
_PHONE_SURFACE: Final[str] = "phone"
_PHONE_SESSION_PREFIX: Final[str] = "phone-"


class VoiceChatMirror:
    """Bus subscriber that files voice turns into the Jarvis chat."""

    def __init__(
        self,
        get_service: Callable[[], Any | None],
        session_store: Any = None,
        *,
        allow_phone_transcripts: bool = False,
    ) -> None:
        self._sessions = session_store
        self._summaries: set[asyncio.Task[None]] = set()
        self._get_service = get_service
        self._allow_phone_transcripts = bool(allow_phone_transcripts)
        self._phone_sessions: set[str] = set()
        self._attached = False

    def _is_phone_event(self, event: Any) -> bool:
        """Whether ``event`` belongs to a telephony (``phone``) call session."""
        surface = str(getattr(event, "surface", "") or "").strip().lower()
        if surface == _PHONE_SURFACE:
            return True
        session_id = str(getattr(event, "session_id", "") or "")
        return session_id.startswith(_PHONE_SESSION_PREFIX) or session_id in self._phone_sessions

    async def _on_realtime_ready(self, event: Any) -> None:
        surface = str(getattr(event, "surface", "") or "").strip().lower()
        session_id = str(getattr(event, "session_id", "") or "")
        if surface == _PHONE_SURFACE and session_id:
            self._phone_sessions.add(session_id)

    def attach(self, bus: Any, *, record_turns: bool = True) -> None:
        """Subscribe to completed voice turns. Idempotent."""
        if self._attached:
            return
        try:
            from dodaios.core.events import (
                RealtimeSessionReady,
                VoiceContentShown,
                VoiceSessionEnded,
                VoiceSessionStarted,
                VoiceTurnCompleted,
            )

            if record_turns:
                bus.subscribe(VoiceTurnCompleted, self._on_turn)
            bus.subscribe(RealtimeSessionReady, self._on_realtime_ready)
            bus.subscribe(VoiceContentShown, self._on_written_message)
            bus.subscribe(VoiceSessionStarted, self._on_start)
            bus.subscribe(VoiceSessionEnded, self._on_end)
        except Exception as exc:  # noqa: BLE001 — mirroring must never break boot
            log.warning("voice chat mirror could not attach: %s", exc)
            return
        self._attached = True
        log.info("VoiceChatMirror attached to bus")

    async def _on_turn(self, event: Any) -> None:
        """File one turn's texts into the conversation the call belongs to."""
        try:
            if self._is_phone_event(event) and not self._allow_phone_transcripts:
                # Third-party phone speech must not be silently archived verbatim
                # into chat history without explicit consent (§ 201 StGB / GDPR).
                log.debug(
                    "voice chat mirror skipped phone transcript for %s",
                    getattr(event, "session_id", ""),
                )
                return
            user_text = str(getattr(event, "user_text", "") or "")
            jarvis_text = str(getattr(event, "jarvis_text", "") or "")
            if not user_text.strip() and not jarvis_text.strip():
                return
            svc = self._get_service()
            if svc is None:
                return
            if getattr(svc, "voice_session_continued", None):
                # An archived voice chat is on stage: the recorder files this
                # turn into that row, and a typed copy would be a second chat.
                return
            call_id = str(getattr(event, "session_id", "") or "")
            session = self._target_session(svc, call_id, event)
            if session is None:
                return
            pin = getattr(svc, "pin_voice_call", None)
            if callable(pin):
                pin(call_id, session.session_id)
            await svc.import_voice_turn(
                session.session_id,
                user_text,
                jarvis_text,
                provider=str(getattr(event, "provider", "") or ""),
                model=str(getattr(event, "model", "") or ""),
                voice_call_id=call_id,
                voice_turn_id=str(getattr(event, "turn_id", "") or ""),
                tool_calls=tuple(getattr(event, "tool_calls", ()) or ()),
            )
        except Exception as exc:  # noqa: BLE001 — an observer must never break a turn
            log.warning("voice chat mirror skipped a turn: %s", exc)

    async def _on_written_message(self, event: Any) -> None:
        """Deliver only an explicit in-call send to the chat pinned at call start."""
        svc = self._get_service()
        if svc is None or not event.session_id or not event.markdown.strip():
            return
        chat_id = svc.voice_call_chat(event.session_id)
        if not chat_id:
            return
        delivery = f"shown:{event.session_id}:{event.trace_id}:{event.timestamp_ns}"
        if svc.store.claim_voice_turn(delivery, chat_id):
            body = f"**{event.title}**\n\n{event.markdown}" if event.title else event.markdown
            try:
                await svc.post_notice(chat_id, {"kind": "call_message", "text": body})
            except BaseException:  # broad-except: release the claim even if delivery was cancelled
                svc.store.release_voice_turn(delivery)
                raise

    async def _on_start(self, event: Any) -> None:
        svc = self._get_service()
        if not svc or not event.session_id:
            return
        target = self._target_session(svc, event.session_id, event)
        if target:
            from dodaios.core.call_reports import open_call

            open_call(event.session_id, target.session_id)
            if svc.voice_session_continued:
                return
            svc.pin_voice_call(event.session_id, target.session_id)

    async def _on_end(self, event: Any) -> None:
        from dodaios.sessions.constants import HANGUP_DESKTOP_FALLBACK, HANGUP_REALTIME_FALLBACK

        if event.hangup_reason in (HANGUP_DESKTOP_FALLBACK, HANGUP_REALTIME_FALLBACK):
            return
        from dodaios.core.call_reports import end_call

        remaining = end_call(event.session_id)
        svc = self._get_service()
        if svc is None:
            return
        if remaining:
            from dodaios.agent_chat.call_report_message import post_call_report

            for report in remaining:
                await post_call_report(svc, report)
        chat_id = svc.voice_call_chat(event.session_id)
        is_phone = self._is_phone_event(event)
        self._phone_sessions.discard(str(getattr(event, "session_id", "") or ""))
        if not chat_id:
            return
        if is_phone and not self._allow_phone_transcripts:
            if not svc.store.claim_voice_turn(f"call-recap:{event.session_id}", chat_id):
                return
            duration_s = max(0, int(getattr(event, "duration_s", 0) or 0))
            await svc.post_notice(
                chat_id,
                {
                    "kind": "call_recap",
                    "call_id": event.session_id,
                    "duration_s": duration_s,
                    "status": "done",
                    "text": f"Phone call completed (duration {duration_s}s).",
                },
            )
            return
        if self._sessions is None:
            return
        if not svc.store.claim_voice_turn(f"call-recap:{event.session_id}", chat_id):
            return
        from dodaios.agent_chat.call_recap import post_call_recap

        job = asyncio.create_task(post_call_recap(svc, self._sessions, chat_id, event))
        self._summaries.add(job)
        job.add_done_callback(self._summaries.discard)

    @staticmethod
    def _target_session(svc: Any, call_id: str = "", event: Any = None) -> Any | None:
        """The chat this turn belongs in.

        In order: the chat this call already files into, the chat the front
        page bound (``AgentChatService.bind_voice_chat``), and otherwise the
        lead's one conversation (``agent_chat/lead.py``), created on first use.
        """
        try:
            for chat_id in (
                getattr(svc, "voice_call_chat", lambda _c: None)(call_id),
                getattr(svc, "voice_chat_id", None),
            ):
                if not chat_id:
                    continue
                session = svc.store.get_session(chat_id)
                if session is not None and session.surface == SURFACE:
                    return session
            from dodaios.agent_chat.lead import lead_session

            hint = str(getattr(event, "provider", "") or "") if event is not None else ""
            return lead_session(svc, provider_hint=hint)
        except Exception as exc:  # noqa: BLE001
            log.warning("voice chat mirror could not find the conversation: %s", exc)
            return None


__all__ = ["SURFACE", "VoiceChatMirror"]
