"""Hand off active voice-call work and spawned delegates to the Dodaios chat on hangup.

A voice call can spawn delegated work (coding threads, society assignments,
missions, artifact builds, team threads) or have tools / delegates still
running when the user hangs up. Unlike a chat turn (which owns a
``DelegationWait`` inside ``run_with_delegates``), a voice call has no
``current_chat_turn``: before this module, ``register_delegated_work`` dropped
voice-spawned delegates and post-hangup tool results vanished once the voice
socket closed.

This module is stdlib-only and thread-safe so ``dodaios.core``, ``dodaios.live``,
``dodaios.realtime``, ``dodaios.speech``, and ``dodaios.agent_chat`` can share
it without import cycles.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Final

from dodaios.core.delegated_work import DelegatedWork

log = logging.getLogger(__name__)

_MAX_ENDED_CALLS: Final[int] = 200
_MAX_CARRIED_CHATS: Final[int] = 100
_MAX_CARRIED_IDS_PER_CHAT: Final[int] = 400


@dataclass(slots=True)
class VoiceSpawnedWork:
    """One delegated job spawned during a voice call."""

    work: DelegatedWork
    request: str = ""
    request_ids: set[str] = field(default_factory=set)


@dataclass(slots=True)
class InflightVoiceWork:
    """One voice tool call, background task, or delegate that may outlive hangup."""

    work_id: str
    tool: str
    summary: str = ""
    request_text: str = ""
    language: str = ""
    future: asyncio.Future[Any] | None = None
    settled: bool = False
    status: str = "running"
    result: Any = None
    reply_text: str = ""
    delivered_in_call: bool = False
    requires_followup: bool = True
    obsolete_on_new_request: bool = False


@dataclass(frozen=True, slots=True)
class ToolExecutionRecord:
    """Factual record of a tool that ran during a call, so chat never repeats it."""

    tool: str
    summary: str = ""
    succeeded: bool = True


@dataclass(frozen=True, slots=True)
class EndedCallHandoff:
    """Snapshot handed to the chat layer when a voice call ends."""

    call_id: str
    chat_id: str
    spawned: tuple[VoiceSpawnedWork, ...] = ()
    inflight: tuple[InflightVoiceWork, ...] = ()
    tools_ran: tuple[ToolExecutionRecord, ...] = ()


@dataclass
class _OpenCall:
    chat_id: str
    spawned: OrderedDict[str, VoiceSpawnedWork] = field(default_factory=OrderedDict)
    heard_keys: set[str] = field(default_factory=set)
    heard_request_ids: set[str] = field(default_factory=set)
    request_id_to_key: dict[str, str] = field(default_factory=dict)
    inflight: OrderedDict[str, InflightVoiceWork] = field(default_factory=OrderedDict)
    delivered_work_ids: set[str] = field(default_factory=set)
    tools_ran: list[ToolExecutionRecord] = field(default_factory=list)


@dataclass
class _EndedCall:
    chat_id: str
    spawned_keys: set[str] = field(default_factory=set)
    request_id_to_key: dict[str, str] = field(default_factory=dict)
    delivered_work_ids: set[str] = field(default_factory=set)
    tools_ran: list[ToolExecutionRecord] = field(default_factory=list)


_lock = Lock()
_open: dict[str, _OpenCall] = {}
_ended: OrderedDict[str, _EndedCall] = OrderedDict()
# chat_id -> set of work keys & request IDs carried by ParkedWorkBoard
_carried: OrderedDict[str, set[str]] = OrderedDict()

LateWorkCallback = Callable[[str, str, VoiceSpawnedWork], Any]
LateResultCallback = Callable[[str, str, InflightVoiceWork], Any]

_late_work_handler: tuple[LateWorkCallback, asyncio.AbstractEventLoop | None] | None = None
_late_result_handler: tuple[LateResultCallback, asyncio.AbstractEventLoop | None] | None = None


def register_late_handlers(
    *,
    on_work: LateWorkCallback | None = None,
    on_result: LateResultCallback | None = None,
    loop: asyncio.AbstractEventLoop | None = None,
) -> None:
    """Register callbacks for work/results that arrive after ``end_call``."""
    global _late_work_handler, _late_result_handler
    resolved_loop = loop
    if resolved_loop is None:
        resolved_loop = asyncio._get_running_loop()
    with _lock:
        if on_work is not None:
            _late_work_handler = (on_work, resolved_loop)
        if on_result is not None:
            _late_result_handler = (on_result, resolved_loop)


def _dispatch_callback(
    handler: tuple[Callable[..., Any], asyncio.AbstractEventLoop | None] | None,
    *args: Any,
) -> bool:
    if handler is None:
        return False
    fn, owner_loop = handler

    def _invoke() -> None:
        try:
            res = fn(*args)
            if asyncio.iscoroutine(res):
                asyncio.ensure_future(res)
        except Exception:  # broad-except: late handoff callback must never crash callers
            log.warning("voice handoff late callback failed", exc_info=True)

    current = asyncio._get_running_loop()
    if owner_loop is not None and not owner_loop.is_closed():
        if current is owner_loop:
            _invoke()
            return True
        if owner_loop.is_running():
            try:
                owner_loop.call_soon_threadsafe(_invoke)
                return True
            except RuntimeError:
                log.debug("voice handoff owner loop closed during dispatch")
                return False
    if current is not None:
        _invoke()
        return True
    try:
        res = fn(*args)
        if asyncio.iscoroutine(res):
            res.close()
            return False
        return True
    except Exception:  # broad-except: late handoff callback must never crash callers
        log.warning("voice handoff late callback failed", exc_info=True)
        return False


def open_call(call_id: str, chat_id: str) -> None:
    """Associate a live voice ``call_id`` with its owning Dodaios ``chat_id``."""
    if not call_id or not chat_id:
        return
    with _lock:
        _ended.pop(call_id, None)
        existing = _open.get(call_id)
        if existing is None:
            _open[call_id] = _OpenCall(chat_id=chat_id)
        elif not existing.chat_id:
            existing.chat_id = chat_id


def chat_for_call(call_id: str) -> str:
    """Return the chat ID mapped to an open or recently ended call, or ``""``."""
    if not call_id:
        return ""
    with _lock:
        if call_id in _open:
            return _open[call_id].chat_id
        ended = _ended.get(call_id)
        return ended.chat_id if ended is not None else ""


def _implicit_request_ids(work_key: str) -> set[str]:
    kind, _, rest = work_key.partition(":")
    if kind in ("coding", "society") and rest:
        return {rest}
    return set()


def record_delegated_work(
    call_id: str,
    work: DelegatedWork,
    *,
    request: str = "",
) -> bool:
    """Capture delegated work spawned during ``call_id`` (or a retained post-hangup tool)."""
    if not call_id:
        return False
    late_target: tuple[str, VoiceSpawnedWork] | None = None
    handler: tuple[LateWorkCallback, asyncio.AbstractEventLoop | None] | None = None
    with _lock:
        open_state = _open.get(call_id)
        if open_state is not None:
            existing = open_state.spawned.get(work.key)
            if existing is None:
                req_ids = _implicit_request_ids(work.key)
                open_state.spawned[work.key] = VoiceSpawnedWork(
                    work=work, request=request.strip(), request_ids=req_ids
                )
            else:
                if request.strip() and not existing.request:
                    existing.request = request.strip()
            return True
        ended_state = _ended.get(call_id)
        if ended_state is not None and ended_state.chat_id:
            if work.key in ended_state.spawned_keys:
                return True
            ended_state.spawned_keys.add(work.key)
            item = VoiceSpawnedWork(
                work=work,
                request=request.strip(),
                request_ids=_implicit_request_ids(work.key),
            )
            late_target = (ended_state.chat_id, item)
            handler = _late_work_handler
    if late_target is not None:
        chat_id, item = late_target
        _dispatch_callback(handler, chat_id, call_id, item)
        return True
    return False


def link_request_id(call_id: str, request_id: str, work_key: str) -> None:
    """Correlate a delegation's ``request_id`` with its ``DelegatedWork.key``."""
    if not call_id or not request_id or not work_key:
        return
    with _lock:
        open_state = _open.get(call_id)
        if open_state is not None:
            open_state.request_id_to_key[request_id] = work_key
            item = open_state.spawned.get(work_key)
            if item is not None:
                item.request_ids.add(request_id)
            return
        ended_state = _ended.get(call_id)
        if ended_state is not None:
            ended_state.request_id_to_key[request_id] = work_key
            chat_id = ended_state.chat_id
            if chat_id and work_key in _carried.get(chat_id, ()):
                _add_carried_locked(chat_id, (request_id,))


def mark_delegated_work_heard(
    call_id: str,
    *,
    key: str = "",
    request_id: str = "",
) -> None:
    """Mark a spawned delegate as already spoken during the call."""
    if not call_id or (not key and not request_id):
        return
    with _lock:
        open_state = _open.get(call_id)
        if open_state is None:
            return
        if key:
            open_state.heard_keys.add(key)
        if request_id:
            open_state.heard_request_ids.add(request_id)
            mapped = open_state.request_id_to_key.get(request_id)
            if mapped:
                open_state.heard_keys.add(mapped)
            for prefix in ("coding:", "society:"):
                candidate = f"{prefix}{request_id}"
                if candidate in open_state.spawned:
                    open_state.heard_keys.add(candidate)


def record_tool_executed(
    call_id: str,
    tool: str,
    *,
    summary: str = "",
    succeeded: bool = True,
) -> None:
    """Record a tool executed during ``call_id`` for post-hangup de-duplication."""
    if not call_id or not tool:
        return
    rec = ToolExecutionRecord(tool=tool, summary=summary[:240], succeeded=succeeded)
    with _lock:
        open_state = _open.get(call_id)
        if open_state is not None:
            open_state.tools_ran.append(rec)
            return
        ended_state = _ended.get(call_id)
        if ended_state is not None:
            ended_state.tools_ran.append(rec)


def track_inflight_work(call_id: str, work: InflightVoiceWork) -> None:
    """Track an in-flight voice tool / delegate that should survive hangup."""
    if not call_id or not work.work_id:
        return
    with _lock:
        open_state = _open.get(call_id)
        if open_state is None:
            return
        if work.work_id in open_state.delivered_work_ids:
            work.delivered_in_call = True
        open_state.inflight[work.work_id] = work


def mark_inflight_delivered(call_id: str, work_id: str) -> None:
    """Mark an in-flight task as already spoken/delivered before hangup."""
    if not call_id or not work_id:
        return
    with _lock:
        open_state = _open.get(call_id)
        if open_state is not None:
            open_state.delivered_work_ids.add(work_id)
            item = open_state.inflight.get(work_id)
            if item is not None:
                item.delivered_in_call = True
            return
        ended_state = _ended.get(call_id)
        if ended_state is not None:
            ended_state.delivered_work_ids.add(work_id)


def record_post_hangup_result(call_id: str, work: InflightVoiceWork) -> bool:
    """Submit a tool/delegate result that finished while or after the call closed."""
    if not call_id or not work.work_id:
        return False
    work.settled = True
    late_target: tuple[str, InflightVoiceWork] | None = None
    handler: tuple[LateResultCallback, asyncio.AbstractEventLoop | None] | None = None
    with _lock:
        open_state = _open.get(call_id)
        if open_state is not None:
            if work.work_id in open_state.delivered_work_ids:
                return False
            open_state.inflight[work.work_id] = work
            return True
        ended_state = _ended.get(call_id)
        if ended_state is not None and ended_state.chat_id:
            if work.work_id in ended_state.delivered_work_ids:
                return False
            ended_state.delivered_work_ids.add(work.work_id)
            late_target = (ended_state.chat_id, work)
            handler = _late_result_handler
    if late_target is not None:
        chat_id, item = late_target
        _dispatch_callback(handler, chat_id, call_id, item)
        return True
    return False


def _add_carried_locked(chat_id: str, ids: Iterable[str]) -> None:
    if not chat_id:
        return
    bucket = _carried.get(chat_id)
    if bucket is None:
        bucket = set()
        _carried[chat_id] = bucket
    else:
        _carried.move_to_end(chat_id)
    for item in ids:
        if item:
            bucket.add(item)
    if len(bucket) > _MAX_CARRIED_IDS_PER_CHAT:
        # Keep the newest half if a long-lived chat accumulates hundreds of IDs.
        trimmed = list(bucket)[-_MAX_CARRIED_IDS_PER_CHAT // 2 :]
        bucket.clear()
        bucket.update(trimmed)
    while len(_carried) > _MAX_CARRIED_CHATS:
        _carried.popitem(last=False)


def mark_carried(
    chat_id: str,
    keys: Iterable[str],
    request_ids: Iterable[str] = (),
) -> None:
    """Record work keys / request IDs adopted by ``ParkedWorkBoard`` for ``chat_id``."""
    with _lock:
        _add_carried_locked(chat_id, (*keys, *request_ids))


def is_carried_by_chat(chat_id: str, request_id: str) -> bool:
    """True when ``ParkedWorkBoard`` is carrying ``request_id`` for ``chat_id``."""
    if not chat_id or not request_id:
        return False
    with _lock:
        bucket = _carried.get(chat_id)
        if not bucket:
            return False
        return (
            request_id in bucket
            or f"coding:{request_id}" in bucket
            or f"society:{request_id}" in bucket
        )


def end_call(call_id: str, *, fallback_chat_id: str = "") -> EndedCallHandoff | None:
    """Transition ``call_id`` from open to ended and return its handoff snapshot.

    Idempotent: a second call for the same ``call_id`` (for instance when both
    the realtime session and the speech pipeline publish ``VoiceSessionEnded``)
    returns ``None``.
    """
    if not call_id:
        return None
    with _lock:
        open_state = _open.pop(call_id, None)
        if open_state is None:
            if call_id in _ended:
                return None
            if not fallback_chat_id:
                return None
            _ended[call_id] = _EndedCall(chat_id=fallback_chat_id)
            while len(_ended) > _MAX_ENDED_CALLS:
                _ended.popitem(last=False)
            return EndedCallHandoff(call_id=call_id, chat_id=fallback_chat_id)

        chat_id = open_state.chat_id or fallback_chat_id
        unheard_spawned: list[VoiceSpawnedWork] = []
        for key, item in open_state.spawned.items():
            if key in open_state.heard_keys:
                continue
            if item.request_ids & open_state.heard_request_ids:
                continue
            unheard_spawned.append(item)

        undelivered_inflight = [
            item
            for work_id, item in open_state.inflight.items()
            if not item.delivered_in_call and work_id not in open_state.delivered_work_ids
        ]

        ended_state = _EndedCall(
            chat_id=chat_id,
            spawned_keys={item.work.key for item in open_state.spawned.values()},
            request_id_to_key=dict(open_state.request_id_to_key),
            delivered_work_ids=set(open_state.delivered_work_ids)
            | {item.work_id for item in undelivered_inflight if item.settled},
            tools_ran=list(open_state.tools_ran),
        )
        _ended[call_id] = ended_state
        while len(_ended) > _MAX_ENDED_CALLS:
            _ended.popitem(last=False)

        return EndedCallHandoff(
            call_id=call_id,
            chat_id=chat_id,
            spawned=tuple(unheard_spawned),
            inflight=tuple(undelivered_inflight),
            tools_ran=tuple(open_state.tools_ran),
        )


def tools_ran_for_call(call_id: str) -> tuple[ToolExecutionRecord, ...]:
    """Return tools recorded for an open or recently ended call."""
    if not call_id:
        return ()
    with _lock:
        if call_id in _open:
            return tuple(_open[call_id].tools_ran)
        ended = _ended.get(call_id)
        return tuple(ended.tools_ran) if ended is not None else ()


def _reset_for_tests() -> None:
    """Reset module state between tests."""
    global _late_work_handler, _late_result_handler
    with _lock:
        _open.clear()
        _ended.clear()
        _carried.clear()
        _late_work_handler = None
        _late_result_handler = None


__all__ = [
    "EndedCallHandoff",
    "InflightVoiceWork",
    "ToolExecutionRecord",
    "VoiceSpawnedWork",
    "chat_for_call",
    "end_call",
    "is_carried_by_chat",
    "link_request_id",
    "mark_carried",
    "mark_delegated_work_heard",
    "mark_inflight_delivered",
    "open_call",
    "record_delegated_work",
    "record_post_hangup_result",
    "record_tool_executed",
    "register_late_handlers",
    "tools_ran_for_call",
    "track_inflight_work",
]
