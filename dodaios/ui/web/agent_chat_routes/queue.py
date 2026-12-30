"""The send queue and side threads."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import (
    APIRouter,
    HTTPException,
    Request,
)
from pydantic import BaseModel, Field

from dodaios.agent_chat import send_queue
from dodaios.ui.web import agent_chat_routes as _r
from dodaios.ui.web.agent_chat_routes.models import (
    QueuedEditBody,
)

router = APIRouter()


@router.get("/sessions/{session_id}/queue")
async def get_queue(session_id: str, request: Request) -> dict[str, Any]:
    """Messages waiting for this chat's next turn (server side, survives a reload)."""
    svc = await _r._async_service(request)
    if svc.store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session not found")
    return send_queue.queue_state(svc, session_id)


@router.post("/sessions/{session_id}/queue/resume")
async def resume_queue(session_id: str, request: Request) -> dict[str, Any]:
    """Let waiting messages start again after Stop paused them."""
    svc = await _r._async_service(request)
    if svc.store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session not found")
    send_queue.resume(svc, session_id)
    return send_queue.queue_state(svc, session_id)


@router.delete("/sessions/{session_id}/queue/{queue_id}")
async def discard_queued(session_id: str, queue_id: str, request: Request) -> dict[str, Any]:
    """Take one waiting message back before it starts."""
    svc = await _r._async_service(request)
    if svc.store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session not found")
    return {"removed": await send_queue.discard(svc, session_id, queue_id)}


@router.patch("/sessions/{session_id}/queue/{queue_id}")
async def edit_queued(
    session_id: str, queue_id: str, body: QueuedEditBody, request: Request
) -> dict[str, Any]:
    """Change the words of one waiting message before it starts."""
    svc = await _r._async_service(request)
    if svc.store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session not found")
    return {"edited": await send_queue.edit_waiting(svc, session_id, queue_id, body.text)}


@router.post(
    "/sessions/{session_id}/queue/{queue_id}/send-now",
    summary="Send one waiting message now instead of after the running turn",
    # An agent that cannot take a message mid-turn has that turn stopped so
    # the message starts at once: work in flight is lost, like Stop.
    openapi_extra={"x-jarvis-dangerous": True},
)
async def send_queued_now(session_id: str, queue_id: str, request: Request) -> dict[str, Any]:
    """Steer the message into the running turn, or stop the turn and start it next."""
    svc = await _r._async_service(request)
    if svc.store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session not found")
    outcome = await send_queue.send_waiting_now(svc, session_id, queue_id)
    return {"steered": outcome == "steered", "next": outcome == "next"}


@router.post(
    "/sessions/{session_id}/side-threads/{side_id}/stop",
    summary="Stop one side thread of this conversation; everything else goes on",
)
async def stop_side_thread(session_id: str, side_id: str, request: Request) -> dict[str, Any]:
    """Stop the answer to a message that was sent while another request was running."""
    from dodaios.agent_chat import side_threads

    svc = await _r._async_service(request)
    if side_threads.parent_of(svc, side_id) != session_id:
        raise HTTPException(status_code=404, detail="side thread not found")
    return {"stopped": await side_threads.stop(svc, session_id, side_id)}


@router.post(
    "/sessions/{session_id}/side-threads/{side_id}/to-main",
    summary="Move a side thread's message into the main thread, behind the running request",
)
async def side_thread_to_main(session_id: str, side_id: str, request: Request) -> dict[str, Any]:
    """The message belongs to the running request, not to a task of its own.

    Its side thread stops without an answer. The message starts as the next
    turn of the main thread, with the running request's context (``queued``,
    or ``sent`` when the main thread is free by now).
    """
    from dodaios.agent_chat import side_threads

    svc = await _r._async_service(request)
    if side_threads.parent_of(svc, side_id) != session_id:
        raise HTTPException(status_code=404, detail="side thread not found")
    try:
        outcome = await side_threads.move_to_main(svc, session_id, side_id)
    except send_queue.QueueFull as exc:
        raise HTTPException(status_code=409, detail="too many messages are waiting") from exc
    if not outcome:
        raise HTTPException(status_code=409, detail="the side thread has already ended")
    return {"outcome": outcome}


class LimitResumeChange(BaseModel):
    operation: Literal["schedule", "cancel"]
    #: The failed turn on screen; a thread that moved on meanwhile refuses.
    turn_id: str = Field(min_length=1, max_length=128)


@router.post(
    "/sessions/{session_id}/limit-resume",
    summary="Continue a thread a usage limit stopped once that limit resets, or call that off",
    # The continued turn spends the subscription's allowance without another click.
    openapi_extra={"x-jarvis-dangerous": True},
)
async def change_limit_resume(
    session_id: str, body: LimitResumeChange, request: Request
) -> dict[str, Any]:
    """``at_ms`` is when the thread goes on. The thread's events carry every change."""
    from dodaios.agent_chat import limit_resume

    svc = await _r._async_service(request)
    if svc.store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session not found")
    state = request.app.state
    if getattr(state, "task_scheduler", None) is None:
        raise HTTPException(status_code=503, detail="Scheduler unavailable")
    if body.operation == "cancel":
        return {"cancelled": await limit_resume.disarm(state, session_id, body.turn_id)}
    try:
        return {"at_ms": await limit_resume.arm(svc, state, session_id, body.turn_id)}
    except limit_resume.NotResumable as exc:
        raise HTTPException(status_code=409, detail="The thread has moved on") from exc


class LoopChange(BaseModel):
    operation: Literal["save", "pause", "resume", "remove"]
    prompt: str = Field(default="", max_length=16384)
    minutes: int = Field(default=60, ge=1, le=527040)


async def _loop_context(session_id: str, request: Request) -> tuple[Any, Any, str]:
    from dodaios.agent_chat.thread_loop import loop_id

    svc = await _r._async_service(request)
    if svc.store.get_session(session_id) is None:
        raise HTTPException(404, "Session not found")
    state = request.app.state
    if getattr(state, "task_scheduler", None) is None:
        raise HTTPException(503, "Scheduler unavailable")
    return state.task_store, state.task_scheduler, str(loop_id(session_id))


@router.get("/sessions/{session_id}/loop")
async def thread_loop(session_id: str, request: Request) -> dict[str, Any]:
    import json

    store, _, key = await _loop_context(session_id, request)
    row = await store.schedule_summary(key)
    if not row:
        return {"loop": None}
    spec = json.loads(row["spec_json"])
    return {"loop": {
        "prompt": spec["action"]["prompt"],
        "minutes": int(spec["trigger"]["interval_seconds"] / 60),
        "state": row["state"],
        "next": (row["due_at_ns"] or 0) // 1_000_000,
    }}


@router.post(
    "/sessions/{session_id}/loop",
    summary="Repeat a prompt in a chat every few minutes, or stop that",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def change_loop(session_id: str, body: LoopChange, request: Request) -> dict[str, Any]:
    from sqlite3 import IntegrityError

    from dodaios.agent_chat.thread_loop import loop_spec
    from dodaios.safety.stop_hold import stop_holds
    from dodaios.tasks.scheduler import TaskNotFound, TaskStateConflict
    from dodaios.tasks.schema import TERMINAL_STATES
    from dodaios.ui.web.tasks_routes import may_lift_pause, pause_reason

    store, scheduler, key = await _loop_context(session_id, request)
    row = await store.schedule_summary(key)
    try:
        if body.operation == "save":
            if not body.prompt.strip():
                raise HTTPException(422, "Missing prompt")
            spec = loop_spec(session_id, body.prompt.strip(), body.minutes)
            if row:
                await scheduler.update_task(key, spec)
            else:
                # A pause of an earlier loop here does not hold the owner's new one.
                if may_lift_pause(request, key):
                    stop_holds().release("routine", key)
                await scheduler.schedule(spec)
        elif body.operation == "pause":
            await scheduler.pause(key, owner_reason=pause_reason(request, key, "thread-loop"))
        elif body.operation == "resume":
            await scheduler.resume(key, owner=may_lift_pause(request, key))
        elif row:
            if row["state"] not in TERMINAL_STATES:
                await scheduler.pause(key)
            lift = may_lift_pause(request, key)
            await store.delete(key)
            if lift:
                stop_holds().release("routine", key)
    except (IntegrityError, TaskNotFound, TaskStateConflict) as exc:
        raise HTTPException(409, "Schedule changed or running") from exc
    return await thread_loop(session_id, request)
