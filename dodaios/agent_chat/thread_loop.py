"""One persistent interval per thread, dispatched through the normal chat service."""

from __future__ import annotations

from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from dodaios.safety.bypass import ASKS_FIRST_KEY, OUTSIDE, as_ordered, handed_on
from dodaios.safety.reversibility import autonomy_origin
from dodaios.society.autonomous_routines import ORIGIN_PERMISSION_TAG
from dodaios.society.routine_runner import set_up_by_asking
from dodaios.tasks.schema import AgentAction, TaskSpec, TriggerEvery


def loop_id(session_id: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"dodaios:thread-loop:{session_id}")


def loop_spec(session_id: str, prompt: str, minutes: int) -> TaskSpec:
    """The loop as a task. Set up by work that asks, it keeps that mark: its turns ask too."""
    asks = handed_on(in_chat=session_id).get(ASKS_FIRST_KEY)
    mark = (ORIGIN_PERMISSION_TAG + (OUTSIDE if asks == OUTSIDE else "ask"),) if asks else ()
    return TaskSpec(
        id=loop_id(session_id),
        title=prompt[:120],
        created_by="thread-loop",
        tags=("thread-loop", session_id, *mark),
        trigger=TriggerEvery(interval_seconds=minutes * 60),
        action=AgentAction(prompt=prompt),
    )


async def dispatch(service: Any, task_id: str, tags: tuple[str, ...], prompt: str) -> str:
    """Never steer an active turn or accumulate work while the person is away."""
    from dodaios.agent_chat.send_queue import queue_state

    if len(tags) < 2 or task_id != str(loop_id(tags[1])):
        raise ValueError("Invalid thread loop")
    session_id = tags[1]
    if service is None or service.store.get_session(session_id) is None:
        raise LookupError("Thread unavailable")
    queue = queue_state(service, session_id)
    if service.is_running(session_id) or queue["paused"] or queue["items"]:
        return "busy"
    order = as_ordered({ASKS_FIRST_KEY: set_up_by_asking(tags[2:])})
    with autonomy_origin("routine", task_id=task_id, session_id=session_id), order:
        await service.send(session_id, prompt, direct_user=False, routine_run=True)
    return "sent"
