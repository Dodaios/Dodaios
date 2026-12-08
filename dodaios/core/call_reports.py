"""Keep a coding report owed to its originating call until playback or hangup."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from threading import Lock

from dodaios.core.events import AnnouncementRequested, DelegationResultReady


@dataclass
class _Call:
    chat: str
    heard: set[str] = field(default_factory=set)
    pending: dict[str, DelegationResultReady] = field(default_factory=dict)


_lock = Lock()
_open: dict[str, _Call] = {}


def open_call(call_id: str, chat: str) -> None:
    with _lock:
        _open.setdefault(call_id, _Call(chat))


def call_destination(call_id: str) -> dict[str, str]:
    with _lock:
        call = _open.get(call_id)
        return {"voice_call_id": call_id, "after_call_chat": call.chat} if call else {}


def end_call(call_id: str) -> list[DelegationResultReady]:
    with _lock:
        call = _open.pop(call_id, None)
        return list(call.pending.values()) if call else []


def owed(event: AnnouncementRequested) -> bool:
    if not getattr(event, "voice_call_id", ""):
        return True
    with _lock:
        call = _open.get(event.voice_call_id)
        return bool(call and event.detail in call.pending)


def spoken(event: AnnouncementRequested) -> None:
    if getattr(event, "voice_call_id", ""):
        request_id = ""
        with _lock:
            call = _open.get(event.voice_call_id)
            if call:
                key = event.detail or ""
                settled = call.pending.pop(key, None)
                if settled is not None:
                    call.heard.add(key)
                    request_id = str(getattr(settled, "request_id", "") or "")
        if request_id:
            from dodaios.core.voice_handoff import mark_delegated_work_heard

            mark_delegated_work_heard(event.voice_call_id, request_id=request_id)


def coding_result(
    announcement: AnnouncementRequested,
    *,
    chat_id: str,
    call_id: str,
    after_call_chat: str,
    source: str,
    request_id: str,
    agent_name: str,
    status: str,
    thread_id: str = "",
) -> AnnouncementRequested | DelegationResultReady:
    """Typed jobs use their usual result. A voice job has one spoken or written delivery."""
    target = chat_id or after_call_chat
    if not target:
        return announcement
    key = announcement.detail or str(announcement.trace_id)
    message = DelegationResultReady(
        trace_id=announcement.trace_id,
        source_layer=source,
        session_id=target,
        request_id=request_id,
        agent_name=agent_name,
        status=status,
        text=announcement.text,
        report=announcement.report or "",
        thread_id=thread_id,
        voice_delivery_id=key if call_id else "",
    )
    with _lock:
        call = _open.get(call_id)
        if call and call.chat == target:
            if key not in call.heard:
                call.pending[key] = message
            return replace(announcement, voice_call_id=call_id)
    return message
