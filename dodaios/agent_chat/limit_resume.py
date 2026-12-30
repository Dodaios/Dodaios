"""Go on with a coding thread once the usage limit that stopped it has reset.

A turn that no other model, subscription or provider could carry past a spent
allowance ends with ``usage_limit`` on its ``turn_finished``. When the provider
named a reset time, the thread can continue by itself at that time: the person
asks for it on the failed turn, or ``[agentic_ide] resume_after_limit`` asks for
every thread. The wait is a one-shot task of the task scheduler, so it survives
a restart, and each step is a ``limit_resume`` event in the thread, so every
window and the Agents board tell the same.

The thread continues only if it still stands where the limit left it. Any newer
turn, a waiting message or ``/clear`` ends the wait. A continuation the provider
refuses again waits for the new reset time; without one it is tried a few more
times (:data:`RETRY_S`) and then left to the person.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final
from uuid import NAMESPACE_URL, uuid5

from dodaios.agent_chat import model_fallback as mf
from dodaios.agent_chat.events import make_event, shown_text
from dodaios.agent_chat.parked_work import BACKGROUND_ORIGIN
from dodaios.safety.bypass import as_ordered
from dodaios.tasks.schema import AgentAction, TaskSpec, TriggerAtTime

log = logging.getLogger(__name__)

#: The event kind each step of a wait is stored as.
KIND: Final[str] = "limit_resume"
#: ``created_by`` and first tag of the scheduler's task.
TAG: Final[str] = "thread-limit-resume"
#: Waited past the named reset: two clocks rarely agree to the second.
GRACE_S: Final[float] = 30.0
#: Pauses before each further try when a continuation is refused without a new reset time.
RETRY_S: Final[tuple[float, ...]] = (120.0, 300.0, 900.0)
#: A reset missed by more than this (the app was closed) is not acted on unasked.
STALE_AFTER_S: Final[float] = 24 * 3600.0

CONTINUE_PROMPT: Final[str] = (
    "Continue where you stopped. Your last run ended because the usage limit was "
    "reached, and that limit has now reset. Do not start over and do not repeat "
    "work that is already done."
)

_TURN_KINDS: Final[tuple[str, ...]] = (
    "user_message", "turn_started", "tool_call", "assistant_text", "turn_finished", KIND,
)
_tasks: set[asyncio.Task[None]] = set()


class NotResumable(Exception):
    """The thread does not stand at a turn that a usage limit with a reset time ended."""


def usage_limit(
    error: str | None, signal: mf.LimitSignal | None = None
) -> dict[str, float | None] | None:
    """``turn_finished.usage_limit`` for a turn a spent allowance ended, else ``None``.

    ``resets_at`` is the first moment something is usable again: an error that
    lists several spent models names the first of them, the signal only the last.
    """
    hit = mf.detect(error, signal)
    if hit is None or hit.kind != "usage":
        return None
    known = [at for at in (hit.resets_at, mf.parse_reset(error)) if at]
    return {"resets_at": min(known) if known else None}


def enabled() -> bool:
    """``[agentic_ide] resume_after_limit``; off unless switched on."""
    from dodaios.core.config import load_config

    try:
        return bool(load_config().agentic_ide.resume_after_limit)
    except (OSError, ValueError):
        log.warning("limit resume: config unreadable, threads wait for the person", exc_info=True)
        return False


@dataclass(frozen=True, slots=True)
class _Stopped:
    """The thread's newest turn, when a usage limit ended it."""

    turn_id: str
    resets_at: float | None
    #: The message that started the turn, as stored.
    message: dict[str, Any]
    #: The agent did something before the limit; else the message was refused outright.
    worked: bool
    #: The newest ``limit_resume`` step of this turn.
    step: dict[str, Any]


def _stopped(service: Any, session_id: str) -> _Stopped | None:
    """Read off the event loop: the newest turn, if it is over and a limit ended it."""
    store = service.store
    floor, _ = store.latest_turn_window(session_id)
    message: dict[str, Any] = {}
    finished: dict[str, Any] = {}
    step: dict[str, Any] = {}
    worked = False
    for event in store.list_events_of(session_id, _TURN_KINDS, after_seq=floor):
        kind, payload = event["kind"], event["payload"]
        if kind == "user_message":
            message = payload
        elif kind == "turn_started":
            finished, step, worked = {}, {}, False
        elif kind == "turn_finished":
            finished = finished or payload
        elif kind == KIND:
            step = payload
        elif not finished and (kind == "tool_call" or payload.get("text")):
            worked = True
    limit = finished.get("usage_limit")
    if finished.get("status") != "error" or not isinstance(limit, dict):
        return None
    return _Stopped(
        str(finished.get("turn_id") or ""), limit.get("resets_at"), message, worked, step
    )


def _task_id(session_id: str, turn_id: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"dodaios:{TAG}:{session_id}:{turn_id}"))


async def _record(service: Any, session_id: str, turn_id: str, state: str, **fields: Any) -> None:
    await service._emit(
        session_id, make_event(KIND, {"turn_id": turn_id, "state": state, **fields})
    )


async def _wait_until(
    service: Any, app_state: Any, session_id: str, turn_id: str, at: float, attempt: int
) -> int:
    """Hand the wait to the task scheduler; returns the due time in epoch milliseconds."""
    session = service.store.get_session(session_id)
    key = _task_id(session_id, turn_id)
    row = await app_state.task_store.schedule_summary(key)
    if row is not None and row["state"] in ("scheduled", "running"):
        return int(row["due_at_ns"] or 0) // 1_000_000
    if row is not None:  # an earlier wait of this turn that was called off
        await app_state.task_store.delete(key)
    title = str(session.cli_title or session.title or session_id)
    await app_state.task_scheduler.schedule(
        TaskSpec(
            id=key,
            title=title[:120],
            created_by=TAG,
            tags=(TAG, session_id, turn_id),
            trigger=TriggerAtTime(iso_timestamp=datetime.fromtimestamp(at, tz=UTC).isoformat()),
            action=AgentAction(prompt=CONTINUE_PROMPT),
        )
    )
    at_ms = int(at * 1000)
    await _record(service, session_id, turn_id, "scheduled", at_ms=at_ms, attempt=attempt)
    return at_ms


async def arm(service: Any, app_state: Any, session_id: str, turn_id: str) -> int:
    """The person asked: continue at the reset, or right away when it has passed."""
    stopped = await asyncio.to_thread(_stopped, service, session_id)
    if (
        stopped is None
        or stopped.turn_id != turn_id
        or not stopped.resets_at
        or service.is_running(session_id)
    ):
        raise NotResumable(session_id)
    now = time.time()
    at = stopped.resets_at + GRACE_S if stopped.resets_at > now else now
    return await _wait_until(service, app_state, session_id, turn_id, at, 0)


async def disarm(app_state: Any, session_id: str, turn_id: str) -> bool:
    """Call the wait off; :func:`install`'s listener records it in the thread."""
    return bool(await app_state.task_scheduler.cancel_task(_task_id(session_id, turn_id)))


async def forget(service: Any, app_state: Any, session_id: str) -> None:
    """The thread is being deleted: its wait goes with it."""
    stopped = await asyncio.to_thread(_stopped, service, session_id)
    if stopped is not None and stopped.step.get("state") == "scheduled":
        await disarm(app_state, session_id, stopped.turn_id)
        await app_state.task_store.delete(_task_id(session_id, stopped.turn_id))


async def dispatch(service: Any, tags: tuple[str, ...]) -> str:
    """The reset has come: continue the thread, unless it has moved on meanwhile."""
    from dodaios.agent_chat.send_queue import has_waiting

    _, session_id, turn_id = tags
    if service is None or service.store.get_session(session_id) is None:
        return "gone"
    stopped = await asyncio.to_thread(_stopped, service, session_id)
    late = time.time() - float((stopped.step.get("at_ms") if stopped else 0) or 0) / 1000
    if (
        stopped is None
        or stopped.turn_id != turn_id
        or service.is_running(session_id)
        or has_waiting(service, session_id)
        or late > STALE_AFTER_S
    ):
        await _record(service, session_id, turn_id, "cancelled")
        return "superseded"
    # Recorded first: a refusal can come back before ``send`` returns, and then
    # tells from this step that it answers a continuation (``_refused_again``).
    await _record(
        service, session_id, turn_id, "started", attempt=int(stopped.step.get("attempt") or 0)
    )
    asked = str(stopped.message.get("text") or "")
    try:
        # A message refused outright never reached the agent, so it goes again.
        with as_ordered(await asyncio.to_thread(service.turn_order, session_id, turn_id)):
            await service.send(
                session_id,
                CONTINUE_PROMPT if stopped.worked or not asked else asked,
                display_text=shown_text(stopped.message),
                background_result=True,
                author=stopped.message.get("author"),
            )
    except Exception:  # broad-except: whatever failed, the thread must not read as going on
        await _record(service, session_id, turn_id, "cancelled")
        raise
    return "sent"


def _refused_again(service: Any, session_id: str, stopped: _Stopped) -> int | None:
    """Which try this was, when the turn was a continuation the provider refused outright."""
    if stopped.worked or stopped.message.get("origin") != BACKGROUND_ORIGIN:
        return None
    # An approved call or a finished sign-in continues in the background as well.
    # Only the message right after a ``started`` step is a continuation of ours.
    before = service.store.list_events_of(session_id, (KIND, "user_message"))[-2:-1]
    if not before or before[0]["kind"] != KIND or before[0]["payload"].get("state") != "started":
        return None
    return int(before[0]["payload"].get("attempt") or 0)


async def _after_limit(service: Any, app_state: Any, session_id: str, turn_id: str) -> None:
    """Decide whether a turn a limit just ended continues without anyone asking."""
    from dodaios.agent_chat.send_queue import has_waiting
    from dodaios.society.roster import LEAD_AGENT_ID

    session = await asyncio.to_thread(service.store.get_session, session_id)
    if session is None or session.surface != "agent":
        return
    stopped = await asyncio.to_thread(_stopped, service, session_id)
    if stopped is None or stopped.turn_id != turn_id or has_waiting(service, session_id):
        return
    if (stopped.message.get("author") or {}).get("agent_id") not in (None, "", LEAD_AGENT_ID):
        return  # a team, a Folio run or another agent drives this thread and decides itself
    tried = await asyncio.to_thread(_refused_again, service, session_id, stopped)
    now = time.time()
    if stopped.resets_at and stopped.resets_at > now:
        if tried is not None or await asyncio.to_thread(enabled):
            at = stopped.resets_at + GRACE_S
            await _wait_until(service, app_state, session_id, turn_id, at, 0)
    elif tried is not None and tried < len(RETRY_S):
        at = now + RETRY_S[tried]
        await _wait_until(service, app_state, session_id, turn_id, at, tried + 1)


def install(service: Any, app_state: Any, bus: Any) -> None:
    """Follow the limits of coding threads and the waits the person calls off."""
    from dodaios.core.events import TaskCancelled

    async def follow(session_id: str, turn_id: str) -> None:
        try:
            await _after_limit(service, app_state, session_id, turn_id)
        except Exception:  # noqa: BLE001 # broad-except: the failed turn and its button stand
            log.warning("limit resume: %s was not scheduled", session_id, exc_info=True)

    def on_event(session_id: str, event: dict[str, Any]) -> None:
        payload = event.get("payload") or {}
        if event.get("kind") != "turn_finished" or not payload.get("usage_limit"):
            return
        if getattr(app_state, "task_scheduler", None) is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # sealed while the service is built: no agent ran in this process
            return
        task = loop.create_task(follow(session_id, str(payload.get("turn_id") or "")), name=TAG)
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)

    async def on_cancelled(event: TaskCancelled) -> None:
        store = getattr(app_state, "task_store", None)
        spec = await store.get_spec(event.task_id) if store is not None else None
        if spec is None or spec.created_by != TAG:
            return
        _, session_id, turn_id = spec.tags
        if service.store.get_session(session_id) is not None:
            await _record(service, session_id, turn_id, "cancelled")

    service.add_event_listener(on_event)
    bus.subscribe(TaskCancelled, on_cancelled)
