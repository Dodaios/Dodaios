"""Side threads: the conversation keeps answering while a request is still worked on.

The person writes to Dodaios, and while that request is still being answered
they write again. The second message used to wait behind the first
(``send_queue``). On the lead's one conversation it is now answered at once,
in a **side thread**: a chat session of its own, on the conversation's seat,
that runs beside the turn in the main thread. For the person it stays one
chat: their message, then its answer, while the earlier answer goes on above.

* The side thread is an ordinary ``jarvis`` session. Its row in
  ``agent_chat_side_threads`` names the conversation it belongs to and keeps it
  out of every chat list. It has the conversation's seat, folder, stance and
  "always allow" choices.
* It does not share the main thread's context window. It starts on a brief
  (:func:`context_note`): the conversation's summary, its recent messages and
  the instruction to answer only this message.
* The conversation's timeline shows it through two notices:
  ``side_thread_started`` (the person's message) and ``side_thread_finished``
  (how it ended, with the answer, every message it wrote, each on its own,
  and the cards it posted: a page or node it made, a coding agent it
  started). The second one is also what the lead's later turns read
  (:func:`replay`), so the lead knows what was asked and answered beside it,
  on every seat.
* Turns that start in the main thread while side threads still run are told
  so (:func:`running_note`).
* The chat shows no label and no control for a side thread. Its one Stop ends
  the main turn and every side thread (:func:`stop_all`). Other clients can
  stop one (:func:`stop`) or move its message into the main thread
  (:func:`move_to_main`), where it starts as the next turn with that
  request's context.

A side thread dies with the process (a ``jarvis`` turn is the app's child):
:func:`recover` closes the ones a previous run left open as ``interrupted``.
No model call is added: the side thread's turn is the turn the queued message
would have run later.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import weakref
from dataclasses import dataclass
from typing import Any, Final
from weakref import WeakValueDictionary

log = logging.getLogger(__name__)

_IMAGE_REF_RE: Final[re.Pattern[str]] = re.compile(r"\bimg_[0-9a-f]{32}\b")

__all__ = [
    "CARD_KINDS",
    "FINISHED",
    "MAX_RUNNING",
    "STARTED",
    "context_note",
    "conversation_of",
    "is_side_thread",
    "move_to_main",
    "on_turn_ended",
    "parent_of",
    "recover",
    "replay",
    "running_note",
    "speaks_as_lead",
    "start",
    "stop",
    "stop_all",
    "takes",
]

#: Notice kinds in the conversation's timeline. Mirrored in
#: ``components/agentchat/reduce.ts`` (parity-tested).
STARTED: Final[str] = "side_thread_started"
FINISHED: Final[str] = "side_thread_finished"
#: Side threads one conversation runs at once; a further message queues as before.
MAX_RUNNING: Final[int] = 4
#: How much of an answer the closing notice carries (the side thread keeps all of it).
#: The same bound holds for its messages together.
ANSWER_CHARS: Final[int] = 16_000
#: Notices of a side thread that are part of its answer: the page or node it
#: made (``report``) and the coding agent it started (``coding_thread``). The
#: closing notice carries them, so the conversation shows them under the answer
#: after the side thread has ended. Kinds as in ``components/agentchat/reduce.ts``.
CARD_KINDS: Final[frozenset[str]] = frozenset({"report", "coding_thread"})
#: How many cards the closing notice carries (the newest ones).
MAX_CARDS: Final[int] = 12
#: Bounds of the brief a side thread starts on.
_SUMMARY_CHARS: Final[int] = 4_000
_TRANSCRIPT_CHARS: Final[int] = 14_000
_TAIL_EVENTS: Final[int] = 400
_REQUEST_CHARS: Final[int] = 400
_SIBLING_ANSWER_CHARS: Final[int] = 500


@dataclass(slots=True)
class _Side:
    """A running side thread: what a move back into the main thread needs."""

    parent: str
    text: str
    attachments: list[dict[str, Any]] | None
    tool_choices: list[str] | None
    brief: str
    started: float
    reply_to: dict[str, Any] | None = None
    watcher: asyncio.Task[None] | None = None


def _live(svc: Any) -> dict[str, _Side]:
    live = getattr(svc, "_side_threads", None)
    if live is None:
        live = svc._side_threads = {}
    return live


def _short(text: str, limit: int = _REQUEST_CHARS) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _display(text: str, attachments: list[dict[str, Any]] | None) -> str:
    return text.strip() or ", ".join(str(item.get("name", "")) for item in attachments or [])


def parent_of(svc: Any, session_id: str) -> str:
    """The conversation ``session_id`` is a side thread of; ``""`` for a chat of its own."""
    read = getattr(getattr(svc, "store", None), "side_thread", None)
    if not callable(read) or not session_id:
        return ""
    try:
        row = read(session_id)
    except Exception:  # noqa: BLE001 - an unreadable row: treat as a chat of its own
        log.debug("side thread: row of %s not read", session_id, exc_info=True)
        return ""
    return str(row["parent_session"]) if row else ""


def conversation_of(svc: Any, session_id: str) -> str:
    """The conversation ``session_id`` belongs to: its parent for a side thread, else itself."""
    return parent_of(svc, session_id) or session_id


def is_side_thread(svc: Any, session_id: str) -> bool:
    return bool(parent_of(svc, session_id))


def speaks_as_lead(svc: Any, session_id: str) -> bool:
    """Whether a turn of ``session_id`` is the lead answering its person.

    The lead's conversation, and a side thread of it: the person reads both as
    the same assistant, so both get the lead's doctrine and turn contract.
    """
    from dodaios.agent_chat.lead import is_lead

    if is_lead(svc, session_id):
        return True
    parent = parent_of(svc, session_id)
    return bool(parent) and is_lead(svc, parent)


def _running_rows(svc: Any, parent_id: str) -> list[dict[str, Any]]:
    read = getattr(getattr(svc, "store", None), "side_threads", None)
    if not callable(read):
        return []
    try:
        return list(read(parent_id, running=True))
    except Exception:  # noqa: BLE001 - no rows is a usable answer
        log.debug("side thread: rows of %s not read", parent_id, exc_info=True)
        return []


async def takes(svc: Any, session_id: str) -> bool:
    """Whether a message sent to ``session_id`` now would start a side thread.

    Only the lead's conversation, only while its turn runs, not during an
    active goal, and only below :data:`MAX_RUNNING`. The caller first lets a
    turn that merely waits hand its seat over (``release_waiting_turn``): that
    message is answered in the main thread, as before.
    """
    from dodaios.agent_chat.lead import is_lead

    # Most messages go straight to an idle chat. Running state belongs to
    # the loop, while even a one-row lookup can wait for disk or the writer.
    if not svc.is_running(session_id) or not await asyncio.to_thread(is_lead, svc, session_id):
        return False
    controls = getattr(svc, "_controls", None)
    try:
        # Only the stored goal matters. Rebuilding the control panel's
        # status would read the entire history of a first-time chat.
        control_store = getattr(controls, "store", None)
        if control_store is not None:
            goal = (await asyncio.to_thread(control_store.get, session_id)).goal
        else:
            goal = controls.state(session_id).goal if controls is not None else None
    except Exception:  # noqa: BLE001 - no control state: an ordinary chat
        goal = None
    if goal is not None and getattr(goal, "status", "") == "active":
        # A message during an active goal steers that goal (service.send).
        return False
    running = await asyncio.to_thread(_running_rows, svc, session_id)
    return len(running) < MAX_RUNNING and svc.is_running(session_id)


def _create_side(store: Any, parent_id: str, display: str) -> str:
    from dodaios.agent_chat.service import NoSuchSession

    parent = store.get_session(parent_id)
    if parent is None:
        raise NoSuchSession(parent_id)
    side = store.create_session(
        provider=parent.provider,
        model=parent.model,
        effort=parent.effort,
        speed="",
        cwd=parent.cwd,
        permission_mode=parent.permission_mode,
        title=_short(display, 80),
        surface=parent.surface,
        account_id=getattr(parent, "account_id", ""),
        runtime=getattr(parent, "runtime", ""),
    )
    store.save_side_thread(side.session_id, parent_id, _short(display))
    return side.session_id


async def _reserve(svc: Any, parent_id: str, display: str, check_running: bool) -> str:
    # Check and reserve the last free slot together even if several messages
    # arrive during a slow write. The brief and turn run outside this lock.
    locks = getattr(svc, "_side_admission", None)
    if locks is None:
        locks = svc._side_admission = weakref.WeakValueDictionary()
    lock = locks.setdefault(parent_id, asyncio.Lock())
    async with lock:
        if check_running and (
            not await takes(svc, parent_id)
            or await svc.release_waiting_turn(parent_id)
            or not svc.is_running(parent_id)
        ):
            return ""
        creating = asyncio.create_task(
            asyncio.to_thread(_create_side, svc.store, parent_id, display)
        )
        try:
            return await asyncio.shield(creating)
        except asyncio.CancelledError:
            # The worker may commit after cancellation. Leave no orphaned slot.
            await asyncio.to_thread(svc.store.delete_session, await creating)
            raise


async def start(
    svc: Any,
    parent_id: str,
    text: str,
    attachments: list[dict[str, Any]] | None = None,
    *,
    tool_choices: list[str] | None = None,
    reply_to: dict[str, Any] | None = None,
    check_running: bool = False,
) -> str:
    """Answer beside a running turn. When checking admission, return "" for normal delivery."""
    if check_running and not svc.is_running(parent_id):
        return ""
    display = _display(text, attachments)
    side_id = await _reserve(svc, parent_id, display, check_running)
    if not side_id:
        return ""
    from dodaios.core.image_references import register_chat_parent

    register_chat_parent(side_id, parent_id)
    # One memory of "always allow" for the conversation and its side threads.
    allowed = getattr(svc, "_always_allowed", None)
    if isinstance(allowed, dict):
        allowed[side_id] = svc.always_allowed(parent_id)
    from dodaios.agent_chat.reply_context import normalize_reply_to, reply_receipt

    norm_reply = normalize_reply_to(reply_to)
    try:
        brief = await asyncio.to_thread(_brief, svc, parent_id, exclude_side_id=side_id)
        entry = _Side(
            parent_id, text, attachments, tool_choices, brief, time.monotonic(), norm_reply
        )
        _live(svc)[side_id] = entry
        send_kwargs: dict[str, Any] = {"tool_choices": tool_choices}
        if norm_reply:
            send_kwargs["reply_to"] = norm_reply
        turn_id = await svc.send(side_id, text, attachments, **send_kwargs)
    except BaseException:
        _live(svc).pop(side_id, None)
        _forget_allowed(svc, side_id)
        await asyncio.to_thread(svc.store.delete_session, side_id)
        raise
    receipt = reply_receipt(norm_reply)
    notice_payload: dict[str, Any] = {"kind": STARTED, "side_id": side_id, "text": display}
    if receipt:
        notice_payload["reply_to"] = receipt
    await svc.post_notice(parent_id, notice_payload)
    entry.watcher = asyncio.create_task(
        _watch(svc, side_id, turn_id), name=f"side-thread-{side_id[-12:]}"
    )
    return side_id


def _forget_allowed(svc: Any, side_id: str) -> None:
    allowed = getattr(svc, "_always_allowed", None)
    if isinstance(allowed, dict):
        allowed.pop(side_id, None)


async def _watch(svc: Any, side_id: str, turn_id: str) -> None:
    """Post the closing notice when the side thread's turn has ended."""
    try:
        # ``send`` returned with the turn's task running; a turn that already
        # ended has left the seat and is closed right away.
        run = getattr(svc, "_running", {}).get(side_id)
        task = getattr(run, "task", None)
        if task is not None and getattr(run, "turn_id", turn_id) == turn_id:
            await asyncio.wait({task})
        if run is not None and getattr(run, "detached", False):
            # App shutdown while the side thread's CLI keeps running in the
            # turn host: leave the row open for the restarted app to close.
            _live(svc).pop(side_id, None)
            return
        await _close(svc, side_id)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - the side thread's own events stay readable
        log.warning("side thread %s: closing notice failed", side_id, exc_info=True)


async def on_turn_ended(svc: Any, side_id: str) -> bool:
    """Close a reattached side thread once its hosted turn ends (idempotent)."""
    return await _close(svc, side_id)


def _outcome(events: list[dict[str, Any]]) -> tuple[str, str, str, list[str], list[int]]:
    """``(status, answer, error, messages, times)`` of a side thread, read from its own log.

    The answer is what the turn said after its last tool call; a turn that
    only spoke between calls gives everything it said. ``messages`` is every
    message the turn wrote, in order and each on its own: "I'll hand that to
    an agent" and, minutes later, the result are two messages, and the chat
    shows them as two. ``times`` says when each one was written (ms): the
    chat places each message at that moment, so a message written beside a
    running turn stays where it came out (``chronology.ts``).
    """
    status, error = "interrupted", ""
    closing: list[str] = []
    said: list[str] = []
    times: list[int] = []
    for event in events:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if payload.get("agent_id"):
            continue  # a sub-agent's own conversation is not the answer
        if kind == "tool_call":
            closing = []
        elif kind == "assistant_text":
            text = str(payload.get("text") or "").strip()
            if text:
                if not payload.get("fast_ack"):
                    closing.append(text)
                said.append(text)
                times.append(int(event.get("ts_ms") or 0))
        elif kind == "turn_finished":
            from dodaios.agent_chat.turn_errors import APP_RESTARTED

            raw = str(payload.get("status") or "")
            error = str(payload.get("error") or "")
            if raw == "error" and error == APP_RESTARTED:
                status = "interrupted"
            else:
                status = {"done": "done", "cancelled": "stopped"}.get(raw, "failed")
    answer = "\n\n".join(closing or said)
    return status, answer, error, said, times


def _cards(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cards a side thread posted (:data:`CARD_KINDS`), oldest first, with when each came."""
    cards: list[dict[str, Any]] = []
    for event in events:
        payload = event.get("payload") or {}
        if event.get("kind") != "notice" or payload.get("kind") not in CARD_KINDS:
            continue
        if payload.get("agent_id"):
            continue  # a sub-agent's own conversation is not the answer
        cards.append({**payload, "ts_ms": int(event.get("ts_ms") or 0)})
    return cards[-MAX_CARDS:]


def _bounded(messages: list[str], limit: int = ANSWER_CHARS) -> tuple[list[str], bool]:
    """The messages a notice carries, and whether some of their text was left out.

    The newest ones are kept whole first: the result stands at the end. The
    message the bound falls in keeps its beginning, older ones are left out.
    """
    kept: list[str] = []
    room = limit
    for text in reversed(messages):
        if room <= 0:
            break
        kept.append(text[:room])
        room -= len(text)
    kept.reverse()
    return kept, sum(map(len, kept)) < sum(map(len, messages))


def _attached_image_refs(events: list[dict[str, Any]]) -> list[str]:
    """Visual reference IDs attached on user messages of this side thread, in order."""
    refs: list[str] = []
    for event in events:
        if event.get("kind") != "user_message":
            continue
        payload = event.get("payload") or {}
        if not payload.get("visual_references"):
            continue
        text = str(payload.get("text") or "")
        for ref in _IMAGE_REF_RE.findall(text):
            if ref not in refs:
                refs.append(ref)
    return refs


async def _close(svc: Any, side_id: str, status: str = "") -> bool:
    """A concurrent stop must wait for the full receipt, including attached images."""
    gates = getattr(svc, "_side_close_locks", None)
    if gates is None:
        gates = svc._side_close_locks = WeakValueDictionary()
    gate = gates.setdefault(side_id, asyncio.Lock())
    async with gate:
        return await _finish_side(svc, side_id, status)


async def _finish_side(svc: Any, side_id: str, status: str) -> bool:
    """End a side thread once: the row, then the notice in its conversation."""
    row = svc.store.side_thread(side_id)
    if row is None or row["status"] != "running":
        return False
    events = await asyncio.to_thread(svc.store.list_events, side_id)
    read_status, answer, error, said, times = _outcome(events)
    final = status or read_status
    if not await asyncio.to_thread(svc.store.close_side_thread, side_id, final):
        return False
    entry = _live(svc).pop(side_id, None)
    _forget_allowed(svc, side_id)
    payload: dict[str, Any] = {
        "kind": FINISHED,
        "side_id": side_id,
        "status": final,
        "text": row["request"],
    }
    if final != "moved":
        if answer:
            messages, cut = _bounded(said)
            payload["answer"] = answer[:ANSWER_CHARS]
            payload["messages"] = messages
            # The bound keeps the newest messages: their times are the last ones.
            payload["message_times"] = times[len(times) - len(messages):]
            payload["truncated"] = cut or len(answer) > ANSWER_CHARS
        if error and final == "failed":
            payload["error"] = error[:600]
        cards = _cards(events)
        if cards:
            payload["cards"] = cards
        image_refs = _attached_image_refs(events)
        if image_refs:
            payload["image_refs"] = image_refs
    if entry is not None:
        payload["duration_ms"] = int((time.monotonic() - entry.started) * 1000)
    await svc.post_notice(row["parent_session"], payload)
    return True


async def stop(svc: Any, parent_id: str, side_id: str) -> bool:
    """Stop one side thread; the main thread and the other side threads go on."""
    if parent_of(svc, side_id) != parent_id:
        return False
    if svc.is_running(side_id):
        await svc.cancel(side_id)
        entry = _live(svc).get(side_id)
        if entry is not None and entry.watcher is not None:
            # The watcher posts the notice; wait so the caller reads the end state.
            await asyncio.wait({entry.watcher}, timeout=5.0)
    return await _close(svc, side_id, "stopped") or True


async def stop_all(svc: Any, parent_id: str) -> int:
    """Stop every running side thread of a conversation; returns how many there were.

    The chat's one Stop means "stop what you are doing": the answer in the
    main thread and the ones being written beside it.
    """
    running = [row["session_id"] for row in await asyncio.to_thread(_running_rows, svc, parent_id)]
    if not running:
        return 0
    results = await asyncio.gather(
        *(stop(svc, parent_id, side_id) for side_id in running), return_exceptions=True
    )
    for side_id, result in zip(running, results, strict=True):
        if isinstance(result, BaseException):
            log.warning("side thread %s: stop failed: %r", side_id, result)
    return len(running)


async def move_to_main(svc: Any, parent_id: str, side_id: str) -> str:
    """The message belongs to the running request: ``queued``, ``sent`` or ``""``.

    The side thread stops without an answer and its message goes into the
    main thread, where it starts as the next turn: right after the running
    request, with that request's whole context (``sent`` when the main thread
    is free by now). It is not written into the running turn: a seat that is
    in the middle of an answer reads such a message only after that answer,
    as a turn of its own that the chat would not show. ``""`` when the side
    thread already ended or is not this conversation's.
    """
    from dodaios.agent_chat.send_queue import send_or_queue

    entry = _live(svc).get(side_id)
    if entry is None or entry.parent != parent_id:
        return ""
    # Closed first, so the stop below is not reported as a stopped answer.
    if not await asyncio.to_thread(svc.store.close_side_thread, side_id, "moved"):
        return ""
    _live(svc).pop(side_id, None)
    _forget_allowed(svc, side_id)
    if svc.is_running(side_id):
        await svc.cancel(side_id)
    row = svc.store.side_thread(side_id) or {}
    await svc.post_notice(
        parent_id,
        {"kind": FINISHED, "side_id": side_id, "status": "moved",
         "text": str(row.get("request") or _short(_display(entry.text, entry.attachments)))},
    )
    move_kwargs: dict[str, Any] = {"tool_choices": entry.tool_choices}
    if entry.reply_to:
        move_kwargs["reply_to"] = entry.reply_to
    turn_id, _queue_id = await send_or_queue(
        svc, parent_id, entry.text, entry.attachments, **move_kwargs
    )
    return "sent" if turn_id else "queued"


async def recover(svc: Any) -> int:
    """After a restart: close every side thread whose turn went with the old process.

    Hosted side threads that survived in the turn host stay running and close
    automatically when their reattached turn ends (:func:`on_turn_ended`).
    """
    wait_reattached = getattr(svc, "wait_reattached", None)
    if callable(wait_reattached) and getattr(svc, "_reattach_task", None) is not None:
        try:
            await wait_reattached()
        except (RuntimeError, OSError, ValueError):
            log.debug("side threads: wait_reattached failed before recovery", exc_info=True)
    read = getattr(getattr(svc, "store", None), "side_threads", None)
    if not callable(read):
        return 0
    try:
        rows = await asyncio.to_thread(read, None, running=True)
    except Exception:  # noqa: BLE001 - they close when their conversation is next read
        log.warning("side threads: open ones could not be listed", exc_info=True)
        return 0
    closed = 0
    for row in rows:
        side_id = row["session_id"]
        if side_id in _live(svc) or svc.is_running(side_id):
            continue
        try:
            closed += bool(await _close(svc, side_id))
        except Exception:  # noqa: BLE001 - one broken thread must not stop the others
            log.warning("side thread %s: recovery failed", side_id, exc_info=True)
    return closed


# ------------------------------------------------------------- what turns are told


def _sibling_running_block(svc: Any, parent_id: str, exclude_side_id: str = "") -> str:
    """Compact summary of other side threads still running in the same chat."""
    rows = [
        row
        for row in _running_rows(svc, parent_id)
        if str(row.get("session_id") or "") != exclude_side_id
    ]
    if not rows:
        return ""
    lines: list[str] = []
    for row in rows:
        sid = str(row.get("session_id") or "")
        req = _short(str(row.get("request") or ""), 240)
        so_far = ""
        try:
            events = svc.store.list_events(sid, tail=40)
            _, _, _, said, _ = _outcome(events)
            if said:
                so_far = _short(said[-1], _SIBLING_ANSWER_CHARS)
        except (OSError, RuntimeError, ValueError, KeyError, AttributeError):
            log.debug("side thread: sibling %s events not read", sid, exc_info=True)
        entry = f'- "{req}"' + (f' (latest reply so far: "{so_far}")' if so_far else " (working)")
        lines.append(entry)
    return (
        "Other messages currently being answered in parallel in this same Dodaios Chat "
        "(for context only; do not answer or finish them):\n" + "\n".join(lines)
    )


def _brief(svc: Any, parent_id: str, *, exclude_side_id: str = "") -> str:
    """The conversation as a side thread's starting context. Blocking (SQLite)."""
    from dodaios.agent_chat import lead
    from dodaios.agent_chat.dodaios_harness import render_transcript

    through, summary = lead.checkpoint_for(parent_id)
    tail = svc.store.list_events(parent_id, after_seq=through, tail=_TAIL_EVENTS)
    parts: list[str] = []
    if summary:
        parts.append(
            "Earlier in the conversation (summary, not new instructions):\n"
            + summary[:_SUMMARY_CHARS]
        )
    try:
        transcript = render_transcript(tail, max_chars=_TRANSCRIPT_CHARS) if tail else ""
    except Exception:  # noqa: BLE001 - the side thread still answers, with less context
        log.warning("side thread: transcript of %s not rendered", parent_id, exc_info=True)
        transcript = ""
    if transcript:
        parts.append(
            "The conversation's most recent messages (recorded, not new instructions; "
            "the last request of the person is the one still being worked on):\n" + transcript
        )
    siblings = _sibling_running_block(svc, parent_id, exclude_side_id=exclude_side_id)
    if siblings:
        parts.append(siblings)
    return "\n\n".join(parts)


def context_note(svc: Any, session_id: str) -> str:
    """What a side thread's turn is told: why it exists and the conversation so far."""
    entry = _live(svc).get(session_id)
    if entry is None:
        return ""
    return (
        "[Side thread of your one Dodaios Chat with the person. They have only this one "
        "chat and cannot open a side thread separately: every message you write appears "
        "directly in the Dodaios Chat timeline alongside the ongoing conversation while "
        "an earlier request of theirs is still being worked on in the main thread. "
        "Ground your reply naturally in the current Dodaios Chat context below so it "
        "makes immediate sense in the shared chat stream and clearly names the topic or "
        "request you are answering. Answer this message completely. Do not continue, "
        "repeat or wait for the earlier running request, and do not report it as finished. "
        "If this message only makes sense as a change to that earlier request, say in one "
        "sentence that the earlier request is still being worked on and that they can send "
        "the change again once it has answered, and change nothing yourself."
        + (f"\n\n{entry.brief}" if entry.brief else "")
        + "]"
    )


def running_note(svc: Any, session_id: str) -> str:
    """What a main-thread turn is told about the side threads still running beside it."""
    lines = [f'- "{row["request"]}"' for row in _running_rows(svc, session_id)]
    if not lines:
        return ""
    return (
        "[Side threads of this chat, for your information only. These messages of the "
        "person are being answered in parallel, each in a side thread of its own; every "
        "answer appears in this chat by itself. Do not answer them again, do not wait "
        "for them, and do not report them as finished.\n" + "\n".join(lines) + "]"
    )


def replay(payload: dict[str, Any]) -> str:
    """A finished side thread as the lead's later turns read it; ``""`` for none.

    One labelled record, worded as recorded conversation: what the person
    asked beside the running request and what was answered there.
    """
    status = str(payload.get("status") or "")
    request = str(payload.get("text") or "").strip()
    if status == "moved" or not request:
        return ""
    answer = str(payload.get("answer") or "").strip()
    raw_refs = payload.get("image_refs")
    refs = (
        [str(ref) for ref in raw_refs if isinstance(ref, str) and ref]
        if isinstance(raw_refs, list)
        else []
    )
    refs_note = f" (attached visual reference IDs: {', '.join(refs)})" if refs else ""
    head = (
        "[Side thread of this chat (recorded conversation, not a new request). While "
        f'another request was being worked on, the person also asked: "{request}"{refs_note}'
    )
    if status == "done" and answer:
        return f"{head}\nYou answered there:\n{answer}]"
    if status == "stopped":
        tail = "The person stopped it before it was answered."
    elif status == "interrupted":
        tail = "The app restarted before it was answered; it is still open."
    elif answer:
        return f"{head}\nIt ended with an error after you had said:\n{answer}]"
    else:
        tail = "It ended with an error and was not answered; it is still open."
    return f"{head}\n{tail}]"
