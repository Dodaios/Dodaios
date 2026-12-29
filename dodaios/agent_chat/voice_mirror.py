"""Keep spoken turns as chat context, post deliberate written messages, and file call recaps."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any, Final

log = logging.getLogger(__name__)

#: The one chat surface a voice turn belongs in (see module docstring).
SURFACE: Final[str] = "jarvis"


class VoiceChatMirror:
    """Bus subscriber that files voice turns into the Jarvis chat."""

    def __init__(self, get_service: Callable[[], Any | None], session_store: Any = None) -> None:
        self._sessions = session_store
        self._summaries: set[asyncio.Task[None]] = set()
        self._continuations: set[asyncio.Task[None]] = set()
        self._get_service = get_service
        self._attached = False

    def attach(self, bus: Any, *, record_turns: bool = True) -> None:
        """Subscribe to completed voice turns. Idempotent."""
        if self._attached:
            return
        try:
            from dodaios.core.events import (
                VoiceContentShown,
                VoiceSessionEnded,
                VoiceSessionStarted,
                VoiceTurnCompleted,
            )
            from dodaios.core.voice_handoff import register_late_handlers

            if record_turns:
                bus.subscribe(VoiceTurnCompleted, self._on_turn)
            bus.subscribe(VoiceContentShown, self._on_written_message)
            bus.subscribe(VoiceSessionStarted, self._on_start)
            bus.subscribe(VoiceSessionEnded, self._on_end)
            register_late_handlers(
                on_work=self._on_late_work,
                on_result=self._on_late_result,
            )
        except Exception as exc:  # noqa: BLE001 — mirroring must never break boot
            log.warning("voice chat mirror could not attach: %s", exc)
            return
        self._attached = True
        log.info("VoiceChatMirror attached to bus")

    def _track_continuation(self, coro: Any) -> asyncio.Task[None]:
        job = asyncio.create_task(coro)
        self._continuations.add(job)
        job.add_done_callback(self._continuations.discard)
        return job

    def _on_late_work(self, chat_id: str, call_id: str, item: Any) -> None:
        svc = self._get_service()
        if svc is None or not chat_id:
            return
        from dodaios.agent_chat.voice_continuation import adopt_spawned_work

        adopt_spawned_work(svc, chat_id, call_id, (item,))

    def _on_late_result(self, chat_id: str, call_id: str, work: Any) -> None:
        svc = self._get_service()
        if svc is None or not chat_id:
            return
        from dodaios.agent_chat.voice_continuation import deliver_inflight_result

        self._track_continuation(deliver_inflight_result(svc, chat_id, call_id, work))

    async def _on_turn(self, event: Any) -> None:
        """File one turn's texts into the conversation the call belongs to."""
        try:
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
            if call_id:
                from dodaios.core.voice_handoff import open_call as open_handoff

                open_handoff(call_id, session.session_id)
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
        """Deliver an explicit in-call send (message, graphic, or draft) to the call's chat."""
        svc = self._get_service()
        if svc is None or not event.session_id or not event.markdown.strip():
            return
        chat_id = svc.voice_call_chat(event.session_id)
        if chat_id:
            pinned = svc.store.get_session(chat_id)
            if pinned is None or getattr(pinned, "surface", "") != SURFACE:
                chat_id = None
        if not chat_id and not getattr(svc, "voice_session_continued", None):
            session = self._target_session(svc, event.session_id, event)
            if session is not None:
                chat_id = session.session_id
                pin = getattr(svc, "pin_voice_call", None)
                if callable(pin):
                    pin(event.session_id, chat_id)
        if not chat_id:
            return
        delivery = (
            str(getattr(event, "delivery_id", "") or "").strip()
            or f"shown:{event.session_id}:{event.trace_id}:{event.timestamp_ns}"
        )
        if svc.store.claim_voice_turn(delivery, chat_id):
            try:
                await self._deliver_written_message(svc, chat_id, event)
            except BaseException:  # broad-except: release the claim even if delivery was cancelled
                svc.store.release_voice_turn(delivery)
                raise

    @staticmethod
    async def _deliver_written_message(svc: Any, chat_id: str, event: Any) -> None:
        from dodaios.agent_chat.voice_chat_cards import post_voice_draft_card, split_draft_fence

        cleaned, draft_payload = split_draft_fence(event.markdown)
        if draft_payload is not None:
            outcome = await post_voice_draft_card(
                event.session_id,
                draft_payload,
                title=event.title,
                intro=cleaned,
                service=svc,
            )
            if outcome.get("ok"):
                return
        body = f"**{event.title}**\n\n{event.markdown}" if event.title else event.markdown
        await svc.post_notice(chat_id, {"kind": "call_message", "text": body})

    async def _on_start(self, event: Any) -> None:
        svc = self._get_service()
        if not svc or not event.session_id:
            return
        target = self._target_session(svc, event.session_id, event)
        if target:
            from dodaios.core.call_reports import open_call
            from dodaios.core.voice_handoff import open_call as open_handoff

            open_call(event.session_id, target.session_id)
            open_handoff(event.session_id, target.session_id)
            if svc.voice_session_continued:
                return
            svc.pin_voice_call(event.session_id, target.session_id)

    def _schedule_post_call_jobs(
        self, svc: Any, target_chat: str, event: Any, handoff: Any,
    ) -> None:
        recap_task_future: asyncio.Future[str] | None = None
        if self._sessions is not None and svc.store.claim_voice_turn(
            f"call-recap:{event.session_id}", target_chat
        ):
            from dodaios.agent_chat.call_recap import post_call_recap

            recap_task_future = asyncio.get_running_loop().create_future()
            tools_names = (
                tuple(dict.fromkeys(r.tool for r in handoff.tools_ran))
                if handoff is not None
                else ()
            )
            spawned_names = (
                tuple(dict.fromkeys(item.work.name for item in handoff.spawned if item.work.name))
                if handoff is not None
                else ()
            )
            job = asyncio.create_task(
                post_call_recap(
                    svc,
                    self._sessions,
                    target_chat,
                    event,
                    unfinished_task_future=recap_task_future,
                    tools_ran=tools_names,
                    spawned_names=spawned_names,
                )
            )
            self._summaries.add(job)
            job.add_done_callback(self._summaries.discard)
        if handoff is not None and event.owner_on_line:
            from dodaios.agent_chat.voice_continuation import continue_after_call

            self._track_continuation(
                continue_after_call(
                    svc,
                    self._sessions,
                    target_chat,
                    event.session_id,
                    event,
                    handoff,
                    recap_task_future=recap_task_future,
                )
            )

    async def _on_end(self, event: Any) -> None:
        from dodaios.sessions.constants import HANGUP_DESKTOP_FALLBACK, HANGUP_REALTIME_FALLBACK

        if event.hangup_reason in (HANGUP_DESKTOP_FALLBACK, HANGUP_REALTIME_FALLBACK):
            return
        from dodaios.core.call_reports import end_call
        from dodaios.core.voice_handoff import (
            chat_for_call,
            is_carried_by_chat,
        )
        from dodaios.core.voice_handoff import (
            end_call as end_handoff,
        )

        remaining = end_call(event.session_id)
        svc = self._get_service()
        if svc is None:
            return
        chat_id = svc.voice_call_chat(event.session_id) or chat_for_call(event.session_id)
        handoff = end_handoff(event.session_id, fallback_chat_id=chat_id or "")
        if handoff is not None and handoff.chat_id and handoff.spawned:
            from dodaios.agent_chat.voice_continuation import adopt_spawned_work

            adopt_spawned_work(svc, handoff.chat_id, event.session_id, handoff.spawned)
        if remaining:
            from dodaios.agent_chat.call_report_message import post_call_report

            for report in remaining:
                if not is_carried_by_chat(report.session_id, getattr(report, "request_id", "")):
                    await post_call_report(svc, report)
        target_chat = (handoff.chat_id if handoff is not None else "") or chat_id
        if target_chat:
            self._schedule_post_call_jobs(svc, target_chat, event, handoff)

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
