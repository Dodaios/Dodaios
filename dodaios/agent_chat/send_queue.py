"""A created agent's one chat never refuses its person while it works.

A society agent has one endless chat (MASTERPLAN §2.10). Work from Jarvis,
teammates and routines runs there too, so the person often writes while a
turn is still running. Instead of a "turn already running" refusal, the
message waits here and starts as the next turn once the agent's seat is free.

Coding threads (``agent`` surface) use the same queue for a follow-up typed
while a turn runs and cannot take it mid-turn (a CLI without steering, or a
turn about to end): it survives a page reload and starts as the next turn.
Stop pauses the queue so the halted agent does not start the next job by
itself; :func:`resume` lets it go on. A CLI that takes a message while it
works (Claude Code over stream-json) is steered instead — see :func:`try_steer`.

The queue is bounded per chat in size. Waiting for a credential or approval
never expires an accepted message. Every queued message is a
``message_queued`` notice in the chat; when it starts (or cannot be sent) a
``message_dequeued`` notice with the same ``queue_id`` replaces it, so the
timeline shows a waiting message exactly while it waits.

The queue survives a restart: the message's full payload (text, attachments,
tool picks, timezone, away flag) is saved in the chat database under its
``queue_id``, and :func:`recover_waiting` puts every message whose notice has
no matching dequeue back into the queue, in its original order. A message
older than :data:`STALE_AFTER_S` is never sent silently on a later boot: its
notice is closed with a written note so the person can send it again
(:func:`close_orphans`).
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Final

from dodaios.agent_chat import thread_clear
from dodaios.safety.bypass import ASKS_FIRST_KEY, as_ordered, handed_on

log = logging.getLogger(__name__)

__all__ = [
    "MAX_QUEUED",
    "QueueFull",
    "STALE_AFTER_S",
    "clear",
    "close_orphans",
    "detach_all",
    "discard",
    "edit_waiting",
    "enqueue_delivery",
    "has_waiting",
    "pause",
    "queue_state",
    "recover_waiting",
    "resume",
    "send_or_queue",
    "send_waiting_now",
    "steer_waiting",
    "try_steer",
    "wake",
]

#: Messages one chat may hold while its agent works.
MAX_QUEUED: Final[int] = 64
#: A waiting message older than this is not sent on its own after a restart.
STALE_AFTER_S: Final[float] = 24 * 3600.0
#: How often a waiting chat checks whether its agent is free (seconds).
_POLL_S: Final[float] = 0.5
#: Shown in the chat for a message that never started; never provider text (AP-34).
_NOT_SENT: Final[str] = "The waiting message could not be sent. Please send it again."


class QueueFull(RuntimeError):
    """The chat already holds :data:`MAX_QUEUED` waiting messages."""


@dataclass(slots=True)
class _Queued:
    queue_id: str
    text: str
    attachments: list[dict[str, Any]] | None
    tool_choices: list[str] | None
    timezone: str | None = None
    #: Written away from the desk (Telegram, Discord, WhatsApp): the drain loop
    #: sets it around the send, so the screen context follows the message and
    #: not whoever queued first.
    away: bool = False
    #: Custom delivery for in-process callers (e.g. ``workspace-orchestrate``)
    #: that run visual handoff, ledger receipts and followthrough around send.
    deliver: Callable[[], Awaitable[str]] | None = None
    #: Called once synchronously if this waiting entry is dropped before sending.
    on_drop: Callable[[str], None] | None = None
    #: Called synchronously when the user edits this waiting entry in the queue tray.
    on_edit: Callable[[str], None] | None = None
    #: Called once synchronously when this waiting entry is steered into the running turn.
    on_steer: Callable[[], None] | None = None
    #: Whether the waiting entry is saved to SQLite so it survives app reloads/restarts.
    persist: bool = True
    #: Guards ``on_drop`` / ``on_steer`` so an entry is settled at most once.
    settled: bool = False
    #: Inline reply-to-message context attached from the chat composer.
    reply_to: dict[str, Any] | None = None
    #: A prepared work order survives restart or steering separately from
    #: the visible queue text. A person's edit invalidates that preparation.
    delivery_text: str = ""
    author: dict[str, str] | None = None
    #: Whether whoever queued it asks first (``safety.bypass``): the drain loop runs in the
    #: context of whoever queued first.
    order: dict[str, Any] = field(default_factory=handed_on)

    def receipt(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if self.delivery_text:
            kwargs["display_text"] = self.text
        if self.author:
            kwargs["author"] = self.author
        return kwargs

    def steer_text(self) -> str:
        from dodaios.agent_chat.reply_context import compose_reply_prompt

        message = self.delivery_text or self.text
        return compose_reply_prompt(message, self.reply_to) if self.reply_to else message


@dataclass(slots=True)
class _ChatQueue:
    items: deque[_Queued] = field(default_factory=deque)
    drain: asyncio.Task[None] | None = None
    starting: bool = False
    #: Stop was pressed: nothing starts until :func:`resume`.
    paused: bool = False
    #: Wakes the drain loop immediately when a turn ends or the queue resumes.
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    #: Entry currently mid-delivery so ``clear`` / ``close_orphans`` do not drop it.
    delivering: _Queued | None = None
    #: Entry currently mid-steer so ``close_orphans`` does not treat it as orphaned.
    steering: _Queued | None = None
    #: App shutdown: stop the drain loop without forgetting persisted items.
    detaching: bool = False


def _display_text(text: str, attachments: list[dict[str, Any]] | None) -> str:
    return text.strip() or ", ".join(str(item.get("name", "")) for item in attachments or [])


def _attachment_receipts(attachments: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Compact display receipts for a queued message's files (no extracted body text)."""
    out: list[dict[str, Any]] = []
    for item in attachments or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not name:
            continue
        out.append(
            {
                "name": name,
                "reference": str(item.get("reference") or ""),
                "kind": str(item.get("kind") or ""),
                "described_by": str(item.get("described_by") or "none"),
                "note": str(item.get("note") or ""),
                **(
                    {"image_ref": str(item["image_ref"])}
                    if item.get("image_ref")
                    else {}
                ),
            }
        )
    return out


def _queued_notice(
    queue_id: str,
    text: str,
    attachments: list[dict[str, Any]] | None,
    *,
    edited: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": "message_queued",
        "queue_id": queue_id,
        "text": _display_text(text, attachments),
    }
    if edited:
        payload["edited"] = True
    receipts = _attachment_receipts(attachments)
    if receipts:
        payload["attachments"] = receipts
        payload["typed"] = text
    return payload


def _queues(svc: Any) -> dict[str, _ChatQueue]:
    queues = getattr(svc, "_society_send_queues", None)
    if queues is None:
        queues = {}
        svc._society_send_queues = queues
    return queues


def has_waiting(svc: Any, session_id: str) -> bool:
    """Whether a message of the person is waiting for this chat's seat."""
    pending = getattr(svc, "_society_send_queues", {}).get(session_id)
    return bool(pending is not None and (pending.items or pending.starting))


def _queueable(svc: Any, session_id: str) -> bool:
    """User chats queue; automated routine and teammate threads stay exclusive."""
    from dodaios.society.roster import PAIR_SESSION_MARKER
    from dodaios.society.routine_runner import is_routine_session

    session = svc.store.get_session(session_id)
    if session is None or getattr(session, "surface", "") not in ("jarvis", "society", "agent"):
        return False
    if is_routine_session(session_id) or PAIR_SESSION_MARKER in session_id:
        return False
    return True


async def _notice(svc: Any, session_id: str, payload: dict[str, Any]) -> None:
    post = getattr(svc, "post_notice", None)
    if post is None:
        return
    try:
        await post(session_id, payload)
    except Exception:  # noqa: BLE001 — the queue still runs; the notice is a projection
        log.warning("agent chat: queue notice not posted for %s", session_id, exc_info=True)


def _save(svc: Any, session_id: str, item: _Queued) -> None:
    """Keep the payload so a restart can re-enqueue the message."""
    if not item.persist:
        return
    save = getattr(getattr(svc, "store", None), "save_queued_message", None)
    if save is None:
        return
    try:
        save(
            item.queue_id,
            session_id,
            {
                "text": item.text,
                "attachments": item.attachments,
                "tool_choices": item.tool_choices,
                "timezone": item.timezone,
                "away": item.away,
                **({"reply_to": item.reply_to} if item.reply_to else {}),
                **({"delivery_text": item.delivery_text} if item.delivery_text else {}),
                **({"author": item.author} if item.author else {}),
                **item.order,
            },
        )
    except Exception:  # noqa: BLE001 - the message still queues; only its durability is lost
        log.warning("agent chat: queued message %s not saved", item.queue_id, exc_info=True)


def _forget(svc: Any, queue_id: str) -> None:
    forget = getattr(getattr(svc, "store", None), "delete_queued_message", None)
    if forget is None:
        return
    try:
        forget(queue_id)
    except Exception:  # noqa: BLE001 - a stale row is harmless: its notice is closed
        log.warning("agent chat: queued message %s not forgotten", queue_id, exc_info=True)


def _session_gone(svc: Any, session_id: str) -> bool:
    """True when ``session_id`` was deleted/closed from the chat store."""
    getter = getattr(getattr(svc, "store", None), "get_session", None)
    return callable(getter) and getter(session_id) is None


def _notify_drop(item: _Queued, reason: str) -> None:
    """Run ``item.on_drop`` at most once, swallowing callback errors."""
    if item.settled:
        return
    item.settled = True
    if item.on_drop is None:
        return
    try:
        item.on_drop(reason)
    except Exception:  # noqa: BLE001  # broad-except: cleanup continues for remaining queued items
        log.warning("agent chat: drop callback failed for %s", item.queue_id, exc_info=True)


def wake(svc: Any, session_id: str) -> None:
    """Signal a waiting queue's drain loop that the session seat may be free."""
    pending = getattr(svc, "_society_send_queues", {}).get(session_id)
    if pending is not None:
        pending.wake.set()


async def clear(svc: Any, session_id: str, *, reason: str = "removed") -> int:
    """Drop every waiting message for ``session_id`` and stop its drain task cleanly."""
    queues = getattr(svc, "_society_send_queues", None)
    if not isinstance(queues, dict):
        return 0
    pending = queues.get(session_id)
    if pending is None:
        return 0
    dropped = list(pending.items)
    pending.items.clear()
    pending.paused = False
    pending.wake.set()
    drain = pending.drain
    pending.drain = None
    if drain is not None and not drain.done() and drain is not asyncio.current_task():
        drain.cancel()
        await asyncio.gather(drain, return_exceptions=True)
    if not pending.starting and queues.get(session_id) is pending:
        queues.pop(session_id, None)
    session_exists = not _session_gone(svc, session_id)
    for item in dropped:
        _forget(svc, item.queue_id)
        _notify_drop(item, reason)
        if session_exists:
            await _notice(
                svc,
                session_id,
                {"kind": "message_dequeued", "queue_id": item.queue_id, "status": "removed"},
            )
    return len(dropped)


async def detach_all(svc: Any) -> int:
    """App shutdown: stop drain tasks while preserving persisted queued messages.

    Unlike :func:`clear` (which deletes a session's queue when a chat is
    deleted), shutdown keeps persisted items in SQLite and leaves their
    ``message_queued`` notices open so :func:`recover_waiting` resumes them
    in order after the app restarts (including behind a reattached turn).
    Non-persisted in-process deliveries still receive their drop callback.
    """
    queues = getattr(svc, "_society_send_queues", None)
    if not isinstance(queues, dict):
        return 0
    kept = 0
    for session_id, pending in list(queues.items()):
        pending.detaching = True
        pending.wake.set()
        drain = pending.drain
        pending.drain = None
        if drain is not None and not drain.done() and drain is not asyncio.current_task():
            drain.cancel()
            await asyncio.gather(drain, return_exceptions=True)
        for item in list(pending.items):
            if item.persist:
                kept += 1
            if item.on_drop is not None:
                _notify_drop(item, "closed")
        pending.items.clear()
        if queues.get(session_id) is pending:
            queues.pop(session_id, None)
    return kept


async def enqueue_delivery(
    svc: Any,
    session_id: str,
    text: str,
    *,
    deliver: Callable[[], Awaitable[str]],
    on_drop: Callable[[str], None] | None = None,
    on_edit: Callable[[str], None] | None = None,
    on_steer: Callable[[], None] | None = None,
    attachments: list[dict[str, Any]] | None = None,
    delivery_text: str = "",
    author: dict[str, str] | None = None,
    persist: bool = True,
    front: bool = False,
) -> str:
    """Append (or prepend when ``front``) a custom in-process delivery to ``session_id``'s queue."""
    from dodaios.agent_chat.screen_reference import is_away
    from dodaios.tasks.context import client_timezone

    queues = _queues(svc)
    pending = queues.setdefault(session_id, _ChatQueue())
    if len(pending.items) >= MAX_QUEUED and not front:
        raise QueueFull(session_id)
    item = _Queued(
        uuid.uuid4().hex,
        text,
        attachments,
        None,
        client_timezone.get(),
        is_away(),
        deliver=deliver,
        on_drop=on_drop,
        on_edit=on_edit,
        on_steer=on_steer,
        persist=persist,
        delivery_text=delivery_text if delivery_text != text else "",
        author=author,
    )
    svc._society_send_generation = getattr(svc, "_society_send_generation", 0) + 1
    if front:
        pending.items.appendleft(item)
    else:
        pending.items.append(item)
    _save(svc, session_id, item)
    await _notice(
        svc,
        session_id,
        _queued_notice(item.queue_id, text, attachments),
    )
    if pending.drain is None or pending.drain.done():
        pending.drain = asyncio.create_task(
            _drain(svc, session_id, pending), name=f"chat-queue-{session_id[-24:]}"
        )
    if not svc.is_running(session_id):
        pending.wake.set()
    return item.queue_id


async def try_steer(
    svc: Any,
    session_id: str,
    text: str,
    attachments: list[dict[str, Any]] | None = None,
    *,
    tool_choices: list[str] | None = None,
    overtake: bool = False,
    reply_to: dict[str, Any] | None = None,
    author: dict[str, str] | None = None,
) -> bool:
    """Hand a message to the running turn's CLI; False when it must queue or start instead.

    Only a coding thread whose running turn can take a message does this:
    while the agent works, and while it waits for its background tasks after
    an answer. Tool picks travel with a new turn; files go along when the CLI
    reads them mid-turn (the service decides). Messages already waiting keep
    their place, so an automatic steer never overtakes them; ``overtake`` is
    the person's explicit "send it now", which goes in ahead of them.
    """
    session = svc.store.get_session(session_id)
    if session is None or getattr(session, "surface", "") != "agent":
        return False
    if tool_choices or not (text.strip() or attachments):
        return False
    if thread_clear.wants_clear(session, text, attachments):
        # "/clear" is the thread's own command, never words for the running
        # turn: it waits and clears once the turn is over.
        return False
    if (has_waiting(svc, session_id) and not overtake) or not svc.is_running(session_id):
        return False
    steer = getattr(svc, "steer", None)
    if steer is None:
        return False
    from dodaios.agent_chat.reply_context import compose_reply_prompt, normalize_reply_to

    norm_reply = normalize_reply_to(reply_to)
    steer_text = compose_reply_prompt(text, norm_reply) if norm_reply else text
    written_by = {"author": author} if author else {}
    if attachments:
        return bool(await steer(session_id, steer_text, attachments, **written_by))
    return bool(await steer(session_id, steer_text, **written_by))


async def steer_waiting(svc: Any, session_id: str, queue_id: str) -> bool:
    """Send one waiting message into the running turn now; False leaves it waiting.

    The person changed their mind about a queued follow-up: it goes in like a
    steer, with its files, ahead of the other waiting messages. It stays in its
    place when the turn ended meanwhile, the CLI refuses it, or it carries tool
    picks (those only travel with a new turn).
    """
    pending = getattr(svc, "_society_send_queues", {}).get(session_id)
    steer = getattr(svc, "steer", None)
    if pending is None or steer is None or not svc.is_running(session_id):
        return False
    index = next((i for i, item in enumerate(pending.items) if item.queue_id == queue_id), -1)
    if index < 0:
        return False
    item = pending.items[index]
    if item.tool_choices or pending.delivering is item or pending.steering is not None:
        return False
    if not item.attachments and thread_clear.is_clear_command(item.text):
        return False  # the thread's own command, not words for the turn (try_steer)
    # Out of the queue while the CLI takes it, so a turn ending meanwhile
    # cannot also start it as the next turn. Track on ``pending.steering`` so
    # ``close_orphans`` never misclassifies the in-flight item as orphaned.
    del pending.items[index]
    pending.steering = item
    try:
        message = item.steer_text()
        if item.attachments:
            steered = bool(await steer(session_id, message, item.attachments, **item.receipt()))
        else:
            steered = bool(await steer(session_id, message, **item.receipt()))
    except Exception:  # noqa: BLE001 - a refused steer keeps the message waiting
        log.warning("agent chat: waiting message %s not steered", queue_id, exc_info=True)
        steered = False
    finally:
        if pending.steering is item:
            pending.steering = None
            pending.wake.set()
    if not steered:
        pending.items.insert(min(index, len(pending.items)), item)
        return False
    if not item.settled:
        item.settled = True
        if item.on_steer is not None:
            try:
                item.on_steer()
            except Exception:  # noqa: BLE001  # broad-except: steered prompt already delivered
                log.warning("agent chat: steer callback failed for %s", queue_id, exc_info=True)
    _forget(svc, queue_id)
    await _notice(
        svc,
        session_id,
        {"kind": "message_dequeued", "queue_id": queue_id, "status": "steered"},
    )
    return True


async def _ensure_queue_item(
    svc: Any, session_id: str, queue_id: str
) -> tuple[_ChatQueue | None, int]:
    """Return ``(pending, index)`` for ``queue_id``, recovering persisted entries if needed."""
    pending = getattr(svc, "_society_send_queues", {}).get(session_id)
    if pending is not None:
        index = next((i for i, item in enumerate(pending.items) if item.queue_id == queue_id), -1)
        if index >= 0:
            return pending, index
    if callable(getattr(getattr(svc, "store", None), "queue_notice_events", None)):
        await close_orphans(svc, session_id)
        pending = getattr(svc, "_society_send_queues", {}).get(session_id)
        if pending is not None:
            index = next(
                (i for i, item in enumerate(pending.items) if item.queue_id == queue_id), -1
            )
            if index >= 0:
                return pending, index
    return pending, -1


async def _is_open_queue_notice(svc: Any, session_id: str, queue_id: str) -> bool:
    """True when ``queue_id`` still has an unclosed ``message_queued`` notice in the store."""
    reader = getattr(getattr(svc, "store", None), "queue_notice_events", None)
    if not callable(reader):
        return False
    try:
        events = await asyncio.to_thread(reader, session_id)
    except Exception:  # noqa: BLE001 - unreadable history leaves discard safe
        log.warning("agent chat: waiting notices of %s not checked", session_id, exc_info=True)
        return False
    open_ids: set[str] = set()
    for event in events:
        if event.get("kind") != "notice":
            continue
        payload = event.get("payload") or {}
        qid = str(payload.get("queue_id") or "")
        if not qid:
            continue
        if payload.get("kind") == "message_queued":
            open_ids.add(qid)
        elif payload.get("kind") == "message_dequeued":
            open_ids.discard(qid)
    return queue_id in open_ids


async def send_waiting_now(svc: Any, session_id: str, queue_id: str) -> str:
    """The person's "send it now" on a waiting message: ``steered``, ``next`` or ``""``.

    A CLI that takes a message mid-turn gets it at once (``steered``). Any
    other agent, or a CLI that refuses it, has its running turn stopped and
    the message starts as the very next turn, ahead of the others (``next``);
    a stopped (paused) queue is released for it. ``""``: the message is gone.
    """
    pending, index = await _ensure_queue_item(svc, session_id, queue_id)
    if pending is None or index < 0:
        return ""
    if await steer_waiting(svc, session_id, queue_id):
        return "steered"
    index = next((i for i, item in enumerate(pending.items) if item.queue_id == queue_id), -1)
    if index < 0:
        return ""
    item = pending.items[index]
    if pending.delivering is item or pending.steering is not None:
        return ""
    del pending.items[index]
    pending.items.appendleft(item)
    pending.paused = False
    if svc.is_running(session_id):
        await svc.cancel(session_id)
    seal = getattr(svc, "seal_stopped_turn", None)
    if seal is not None and not svc.is_running(session_id):
        await seal(session_id)
    if pending.drain is None or pending.drain.done():
        pending.drain = asyncio.create_task(
            _drain(svc, session_id, pending), name=f"chat-queue-{session_id[-24:]}"
        )
    pending.wake.set()
    return "next"


def pause(svc: Any, session_id: str) -> None:
    """Stop was pressed: waiting messages stay until the person releases them."""
    pending = getattr(svc, "_society_send_queues", {}).get(session_id)
    if pending is not None and pending.items:
        pending.paused = True


def resume(svc: Any, session_id: str) -> None:
    pending = getattr(svc, "_society_send_queues", {}).get(session_id)
    if pending is not None:
        pending.paused = False
        pending.wake.set()


def queue_state(svc: Any, session_id: str) -> dict[str, Any]:
    """What waits for this chat: ``{"paused", "items": [{queue_id, text}]}``."""
    pending = getattr(svc, "_society_send_queues", {}).get(session_id)
    if pending is None:
        return {"paused": False, "items": []}
    return {
        "paused": pending.paused,
        "items": [
            {"queue_id": item.queue_id, "text": _display_text(item.text, item.attachments)}
            for item in pending.items
        ],
    }


async def discard(svc: Any, session_id: str, queue_id: str) -> bool:
    """Take one waiting message back; False when it already started or is gone."""
    pending = getattr(svc, "_society_send_queues", {}).get(session_id)
    if pending is not None:
        for item in list(pending.items):
            if item.queue_id == queue_id:
                if pending.delivering is item:
                    return False
                pending.items.remove(item)
                _forget(svc, queue_id)
                _notify_drop(item, "removed")
                await _notice(
                    svc,
                    session_id,
                    {"kind": "message_dequeued", "queue_id": queue_id, "status": "removed"},
                )
                return True
    if pending is not None and queue_id in _live_queue_ids(pending):
        return False
    if await _is_open_queue_notice(svc, session_id, queue_id):
        _forget(svc, queue_id)
        await _notice(
            svc,
            session_id,
            {"kind": "message_dequeued", "queue_id": queue_id, "status": "removed"},
        )
        return True
    return False


async def edit_waiting(svc: Any, session_id: str, queue_id: str, text: str) -> bool:
    """Rewrite one waiting message before it starts; False when it started or is gone.

    The person read the queued follow-up again and changed it. Its files and
    tool picks stay; only the words change. A message left with neither words
    nor files would send nothing, so that edit is refused.
    """
    pending, index = await _ensure_queue_item(svc, session_id, queue_id)
    if pending is None or index < 0:
        return False
    item = pending.items[index]
    if pending.delivering is item or not (text.strip() or item.attachments):
        return False
    if text != item.text:
        item.delivery_text = ""
    item.text = text
    if item.on_edit is not None:
        try:
            item.on_edit(text)
        except Exception:  # noqa: BLE001  # broad-except: queue text update still applies
            log.warning("agent chat: edit callback failed for %s", queue_id, exc_info=True)
    _save(svc, session_id, item)
    # The same queue_id again: the waiting line in the chat takes the new words.
    await _notice(
        svc,
        session_id,
        _queued_notice(queue_id, text, item.attachments, edited=True),
    )
    return True


def _send_kwargs(
    tool_choices: list[str] | None,
    reply_to: dict[str, Any] | None,
    author: dict[str, str] | None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"tool_choices": tool_choices}
    if reply_to:
        kwargs["reply_to"] = reply_to
    if author:
        kwargs["author"] = author
    return kwargs


async def send_or_queue(
    svc: Any,
    session_id: str,
    text: str,
    attachments: list[dict[str, Any]] | None = None,
    *,
    tool_choices: list[str] | None = None,
    reply_to: dict[str, Any] | None = None,
    author: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Send now, or queue behind the running turn: ``(turn_id, queue_id)``.

    Exactly one of the two is non-empty. Raises ``SessionBusy`` for a chat
    that does not queue and :class:`QueueFull` when the queue is full.
    ``author`` names who wrote it when it was not the person.
    """
    from dodaios.agent_chat.reply_context import normalize_reply_to, reply_receipt
    from dodaios.agent_chat.screen_reference import is_away
    from dodaios.agent_chat.service import SessionBusy
    from dodaios.tasks.context import client_timezone

    norm_reply = normalize_reply_to(reply_to)
    send_kwargs = _send_kwargs(tool_choices, norm_reply, author)

    queues = _queues(svc)
    if not _queueable(svc, session_id):
        return await svc.send(session_id, text, attachments, **send_kwargs), ""
    pending = queues.setdefault(session_id, _ChatQueue())
    first = False
    released = False
    release = getattr(svc, "release_waiting_turn", None)
    if (
        release is not None
        and svc.is_running(session_id)
        and not pending.items
        and not pending.starting
    ):
        # A turn that only waits for agents hands its seat over; one that is
        # still answering keeps it and this message queues behind it. Admission
        # is reserved first, so a message arriving meanwhile queues behind this
        # one and a finished background result does not take the seat.
        pending.starting = True
        try:
            released = await release(session_id)
        finally:
            pending.starting = False
    if (released or not pending.items) and not pending.starting and not svc.is_running(
        session_id
    ):
        # Reserve admission before setup yields. Later HTTP requests must not
        # overtake this message, even before the service reserves its seat.
        pending.starting = True
        try:
            turn_id = await svc.send(session_id, text, attachments, **send_kwargs)
        except SessionBusy:  # The expected occupied seat becomes a visible queued message below.
            first = True
        else:
            return turn_id, ""
        finally:
            pending.starting = False
            if not pending.items and not first and queues.get(session_id) is pending:
                queues.pop(session_id, None)
    # Earlier waiting messages go first, so a new one never overtakes them.
    if len(pending.items) >= MAX_QUEUED and not first:
        raise QueueFull(session_id)
    item = _Queued(
        uuid.uuid4().hex,
        text,
        attachments,
        tool_choices,
        client_timezone.get(),
        is_away(),
        reply_to=norm_reply,
        author=author,
    )
    # Recovery reads persisted notices off-thread. A generation fence detects
    # an admission that both starts and finishes while that snapshot is read.
    svc._society_send_generation = getattr(svc, "_society_send_generation", 0) + 1
    if first:
        pending.items.appendleft(item)
    else:
        pending.items.append(item)
    _save(svc, session_id, item)
    queued_payload = _queued_notice(item.queue_id, text, attachments)
    queued_payload.update({"reply_to": r} if (r := reply_receipt(norm_reply)) else {})
    await _notice(
        svc,
        session_id,
        queued_payload,
    )
    if pending.drain is None or pending.drain.done():
        pending.drain = asyncio.create_task(
            _drain(svc, session_id, pending), name=f"chat-queue-{session_id[-24:]}"
        )
    return "", item.queue_id


async def _drain(svc: Any, session_id: str, pending: _ChatQueue) -> None:
    """Start each waiting message as soon as the agent's seat is free."""
    try:
        await _drain_loop(svc, session_id, pending)
    except asyncio.CancelledError:
        if not pending.detaching:
            for item in list(pending.items):
                _forget(svc, item.queue_id)
                _notify_drop(item, "cancelled")
            pending.items.clear()
        raise
    finally:
        queues = _queues(svc)
        if not pending.items and not pending.starting and queues.get(session_id) is pending:
            queues.pop(session_id, None)


async def _fail(svc: Any, session_id: str, item: _Queued) -> None:
    _forget(svc, item.queue_id)
    if _session_gone(svc, session_id):
        return
    await _notice(
        svc,
        session_id,
        {"kind": "message_dequeued", "queue_id": item.queue_id, "status": "failed",
         "text": _display_text(item.text, item.attachments) or _NOT_SENT},
    )


async def _wait_poll(pending: _ChatQueue) -> None:
    """Sleep up to one jittered poll tick, returning early when woken."""
    timeout = _POLL_S + random.uniform(0, _POLL_S / 2)  # noqa: S311
    try:
        await asyncio.wait_for(pending.wake.wait(), timeout=timeout)
    except TimeoutError:  # poll interval elapsed without an early wakeup
        pass
    finally:
        pending.wake.clear()


async def _deliver_head(svc: Any, session_id: str, pending: _ChatQueue, head: _Queued) -> None:
    """Attempt one delivery of ``head`` from ``pending``."""
    from dodaios.agent_chat.screen_reference import away_from_screen
    from dodaios.agent_chat.service import SessionBusy
    from dodaios.tasks.context import client_timezone

    token = client_timezone.set(head.timezone)
    pending.delivering = head
    try:
        with away_from_screen(head.away), as_ordered(head.order):
            if head.deliver is not None:
                turn_id = await head.deliver()
            else:
                deliver_kwargs: dict[str, Any] = {"tool_choices": head.tool_choices}
                if head.reply_to:
                    deliver_kwargs["reply_to"] = head.reply_to
                turn_id = await svc.send(
                    session_id, head.delivery_text or head.text, head.attachments,
                    **deliver_kwargs, **head.receipt(),
                )
    except SessionBusy:  # the seat is still taken: this message simply waits longer
        return
    except asyncio.CancelledError:
        if head.deliver is not None:
            # Custom delivery finalizes its own uncertain/expired receipt on cancel.
            head.settled = True
        raise
    except Exception:  # noqa: BLE001  # broad-except: reported in the chat, then the next one runs
        # The detail stays in the log; a provider's text never reaches the chat.
        log.warning("agent chat: queued message for %s failed", session_id, exc_info=True)
        if pending.items and pending.items[0] is head:
            pending.items.popleft()
        _notify_drop(head, "failed")
        await _fail(svc, session_id, head)
        return
    finally:
        if pending.delivering is head:
            pending.delivering = None
        client_timezone.reset(token)
    if pending.items and pending.items[0] is head:
        pending.items.popleft()
    head.settled = True
    _forget(svc, head.queue_id)
    if head.deliver is not None and not turn_id:
        await _fail(svc, session_id, head)
        return
    await _notice(
        svc,
        session_id,
        {"kind": "message_dequeued", "queue_id": head.queue_id, "status": "sent",
         "turn_id": str(turn_id or "")},
    )


async def _drain_loop(svc: Any, session_id: str, pending: _ChatQueue) -> None:
    while (pending.items or pending.steering is not None) and not pending.detaching:
        # Jitter only spreads polls of several waiting chats; it is not security.
        await _wait_poll(pending)
        # A wake and a cancellation can complete together. Shutdown owns
        # the remaining entries even if the wait returned normally.
        if pending.detaching:
            return
        if _session_gone(svc, session_id):
            for item in list(pending.items):
                _forget(svc, item.queue_id)
                _notify_drop(item, "closed")
            pending.items.clear()
            break
        if pending.starting or pending.paused or pending.steering or svc.is_running(session_id):
            continue
        if not pending.items:  # taken back while waiting
            break
        await _deliver_head(svc, session_id, pending, pending.items[0])


async def recover_waiting(svc: Any) -> int:
    """After a restart: put every chat's waiting messages back in its queue.

    Runs once when the chat service is built. Returns how many messages were
    queued again. A chat that cannot be read is skipped and recovers when it is
    next opened (:func:`close_orphans`).
    """
    listing = getattr(getattr(svc, "store", None), "sessions_with_waiting_messages", None)
    if listing is None:
        return 0
    try:
        sessions = await asyncio.to_thread(listing)
    except Exception:  # noqa: BLE001 - the chats recover one by one when they are opened
        log.warning("agent chat: waiting messages could not be listed", exc_info=True)
        return 0
    restored = 0
    for session_id in sessions:
        try:
            restored += (await _recover(svc, session_id))[1]
        except Exception:  # noqa: BLE001 - one broken chat must not stop the others
            log.warning("agent chat: recovery of %s failed", session_id, exc_info=True)
    return restored


async def close_orphans(svc: Any, session_id: str) -> int:
    """Recover a chat's waiting messages after a restart; close what cannot be.

    A message with a saved payload that is not stale goes back in the queue.
    The others (older than :data:`STALE_AFTER_S`, or saved by an older build
    without a payload) get a closing notice. Returns how many were closed.
    Messages still queued in this process are left alone.
    """
    return (await _recover(svc, session_id))[0]


async def _recover(svc: Any, session_id: str) -> tuple[int, int]:
    """``(closed, restored)`` for one chat; one recovery at a time."""
    lock = getattr(svc, "_society_queue_recovery_lock", None)
    if lock is None:
        lock = svc._society_queue_recovery_lock = asyncio.Lock()
    async with lock:
        return await _close_orphans_locked(svc, session_id)


def _live_queue_ids(pending: _ChatQueue | None) -> set[str]:
    """Queue IDs currently held in memory (waiting, mid-delivery, or mid-steer)."""
    if pending is None:
        return set()
    ids = {item.queue_id for item in pending.items}
    if pending.delivering is not None:
        ids.add(pending.delivering.queue_id)
    if pending.steering is not None:
        ids.add(pending.steering.queue_id)
    return ids


async def _close_orphans_locked(svc: Any, session_id: str) -> tuple[int, int]:
    """One recovery at a time prevents duplicate receipts from GET/WS reopens."""
    live: set[str] = set()
    for _attempt in range(2):
        generation = getattr(svc, "_society_send_generation", 0)
        live.update(_live_queue_ids(_queues(svc).get(session_id)))
        try:
            events = await asyncio.to_thread(svc.store.queue_notice_events, session_id)
        except Exception:  # noqa: BLE001 — a chat that cannot be read keeps its notices
            log.warning("agent chat: waiting notices of %s not checked", session_id, exc_info=True)
            return 0, 0
        if generation == getattr(svc, "_society_send_generation", 0):
            break
    else:
        # A busy process can postpone recovery until the next open/reconnect;
        # it must never overwrite a live message's successful sent receipt.
        return 0, 0
    waiting: dict[str, str] = {}
    for event in events:
        payload = event.get("payload") or {}
        if event.get("kind") != "notice":
            continue
        queue_id = str(payload.get("queue_id") or "")
        if payload.get("kind") == "message_queued" and queue_id:
            waiting[queue_id] = str(payload.get("text") or _NOT_SENT)
        elif payload.get("kind") == "message_dequeued":
            waiting.pop(queue_id, None)
    closed = 0
    restored = 0
    now_s = time.time()
    saved_of = getattr(svc.store, "queued_message", None)
    for queue_id, text in waiting.items():
        # An admission may have arrived while the history read yielded. Keep
        # both snapshots so a live message that just started also stays safe.
        live.update(_live_queue_ids(_queues(svc).get(session_id)))
        if queue_id in live:
            continue
        saved = None
        if saved_of is not None:
            try:
                saved = await asyncio.to_thread(saved_of, queue_id)
            except Exception:  # noqa: BLE001 - unreadable payload: the message is closed below
                log.warning("agent chat: saved message %s unreadable", queue_id, exc_info=True)
        stale = saved is not None and now_s - saved["queued_ms"] / 1000 > STALE_AFTER_S
        if saved is not None and not stale:
            _requeue(svc, session_id, queue_id, saved)
            live.add(queue_id)
            restored += 1
            continue
        _forget(svc, queue_id)
        payload: dict[str, Any] = {
            "kind": "message_dequeued", "queue_id": queue_id, "status": "failed", "text": text,
        }
        if stale:
            # Written, never silent: the person decides whether it still applies.
            payload["reason"] = "stale_after_restart"
        await _notice(svc, session_id, payload)
        closed += 1
    return closed, restored


def _requeue(svc: Any, session_id: str, queue_id: str, saved: dict[str, Any]) -> None:
    """Put a message saved before a restart back at the end of its chat's queue."""
    attachments = saved.get("attachments")
    tool_choices = saved.get("tool_choices")
    raw_reply = saved.get("reply_to")
    author = saved.get("author")
    item = _Queued(
        queue_id,
        str(saved.get("text") or ""),
        attachments if isinstance(attachments, list) else None,
        tool_choices if isinstance(tool_choices, list) else None,
        saved.get("timezone") if isinstance(saved.get("timezone"), str) else None,
        bool(saved.get("away")),
        reply_to=raw_reply if isinstance(raw_reply, dict) else None,
        delivery_text=str(saved.get("delivery_text") or ""),
        author=author if isinstance(author, dict) else None,
        order={ASKS_FIRST_KEY: mark} if (mark := saved.get(ASKS_FIRST_KEY)) else {},
    )
    pending = _queues(svc).setdefault(session_id, _ChatQueue())
    svc._society_send_generation = getattr(svc, "_society_send_generation", 0) + 1
    pending.items.append(item)
    if pending.drain is None or pending.drain.done():
        pending.drain = asyncio.create_task(
            _drain(svc, session_id, pending), name=f"chat-queue-{session_id[-24:]}"
        )
