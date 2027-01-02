"""REST API for the task queue (Phase 5 Capability 4) — the engine under agent routines.

Agent routines (``dodaios/society/routines.py``) are tagged tasks; the agent
card reads and drives them through these endpoints.

Endpoints:
- ``POST   /api/tasks``              → create + schedule a TaskSpec.
- ``GET    /api/tasks``              → task list, optionally ``?state=...``.
- ``GET    /api/tasks/{id}``         → full task with steps timeline.
- ``POST   /api/tasks/{id}/run``     → run the action now, out of band.
- ``PATCH  /api/tasks/{id}``         → ``{"enabled": bool}`` pause / resume.
- ``POST   /api/tasks/{id}/cancel``  → soft cancel (remove from the heap).
- ``DELETE /api/tasks/{id}``         → hard delete (terminal states only).

The router expects a ``TaskStore`` + ``TaskScheduler`` on
``app.state.task_store`` resp. ``app.state.task_scheduler`` — these are
set by the DesktopApp at startup. If neither is set, the endpoints answer
with ``503`` (Service Unavailable).

Route order matters: the fixed-path routes (``/client-timezone``) are
registered BEFORE the ``/{task_id}`` routes so they are never captured as a
task id.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from dodaios.core.page_cursor import decode_cursor, encode_cursor
from dodaios.core.protocols import started_by_user
from dodaios.core.route_safety import ASSISTANT_CALL_HEADER
from dodaios.tasks.scheduler import TaskNotFound, TaskStateConflict
from dodaios.tasks.schema import PAUSABLE_TRIGGER_TYPES, TERMINAL_STATES, TaskSpec

router = APIRouter(prefix="/api/tasks", tags=["tasks"])

#: ``last_result`` is a card teaser, not the transcript — the full text stays
#: in the task's ``agent_result`` step.
LAST_RESULT_MAX_CHARS = 400
#: The reason of a pause the assistant made for the person; it may end that one.
_ASSISTANT_PAUSE = "Paused through the assistant"


def _require_store(request: Request) -> Any:
    store = getattr(request.app.state, "task_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="TaskStore not available")
    return store


def _optional_scheduler(request: Request) -> Any | None:
    return getattr(request.app.state, "task_scheduler", None)


def _require_scheduler(request: Request) -> Any:
    scheduler = _optional_scheduler(request)
    if scheduler is None:
        raise HTTPException(status_code=503, detail="TaskScheduler not available")
    return scheduler


def _last_run_state(row: dict[str, Any]) -> str | None:
    """Outcome of the most recent run, independent of the schedule state.

    A recurring task returns to ``scheduled`` after each run, so its row
    state says nothing about how the last run went; ``finished_at_ns`` +
    ``last_error`` do (the store clears ``last_error`` on a later success).
    """
    state = row["state"]
    if state == "running":
        return "running"
    if state in TERMINAL_STATES:
        return str(state)
    if row.get("finished_at_ns") is None:
        return None
    return "failed" if row.get("last_error") else "completed"


def _parse_spec(row: dict[str, Any]) -> dict[str, Any] | None:
    raw = row.get("spec_json")
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _row_to_summary(
    row: dict[str, Any],
    *,
    spec: dict[str, Any] | None = None,
    last_result: str | None = None,
) -> dict[str, Any]:
    """Converts a DB row into a UI summary dict. Flat keys only, no steps."""
    spec = spec if spec is not None else _parse_spec(row)
    trigger = (spec or {}).get("trigger") or {}
    interval = trigger.get("interval_seconds") if trigger.get("type") == "every" else None
    return {
        "id": row["id"],
        "title": row.get("title") or "",
        "state": row["state"],
        "trigger_type": row["trigger_type"],
        "trigger": trigger,
        "due_at_ns": row.get("due_at_ns"),
        "next_due_at_ns": row.get("due_at_ns"),
        "created_at_ns": row.get("created_at_ns"),
        "started_at_ns": row.get("started_at_ns"),
        "finished_at_ns": row.get("finished_at_ns"),
        "attempts": row.get("attempts", 0),
        "last_error": row.get("last_error"),
        "tags": list((spec or {}).get("tags") or []),
        "created_by": (spec or {}).get("created_by") or "user",
        "interval_seconds": interval,
        "last_run_state": _last_run_state(row),
        "last_result": last_result,
    }


class ClientTimezoneBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timezone: str = Field(min_length=1, max_length=100)


@router.post("/client-timezone")
def report_client_timezone(body: ClientTimezoneBody) -> dict[str, Any]:
    """The UI reports the person's IANA zone once per load. Voice turns carry
    no client, so their calendar routines use this zone instead of guessing."""
    from dodaios.tasks.calendar import calendar_zone
    from dodaios.tasks.context import remember_ui_timezone

    try:
        calendar_zone(body.timezone)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    remember_ui_timezone(body.timezone)
    return {"ok": True, "timezone": body.timezone}


# ----------------------------------------------------------------------
# Routes
# ----------------------------------------------------------------------


@router.post("", status_code=201)
async def create_task(spec: TaskSpec, request: Request) -> dict[str, Any]:
    """Creates a task. If a ``TaskScheduler`` is available, the complete
    ``schedule()`` path runs (incl. heap push + wakeup); otherwise it's
    a plain store insert.
    """
    from dodaios.society.inherit import caller_chat

    chat = caller_chat(request)
    if chat:  # an agent hands it in: it gets no more than the chat it was asked in
        from dodaios.society.autonomous_routines import as_asked_in
        from dodaios.society.runtime import current_runtime

        spec = as_asked_in(current_runtime(), chat, spec)
    else:
        from dodaios.society.routines import event_tags

        spec = spec.model_copy(update={"tags": (*spec.tags, *event_tags())})
    store = _require_store(request)
    scheduler = _optional_scheduler(request)
    if scheduler is not None:
        task_id = await scheduler.schedule(spec)
    else:
        task_id = await store.insert(spec)
    return {"id": task_id}


@router.get("")
async def list_tasks(
    request: Request,
    state: str | None = None,
    limit: int = 100,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Tasks, newest first, optionally filtered by state, one page at a time.

    ``total`` counts every task the filter matches; ``next_cursor`` (``null`` on
    the last page) is passed back as ``cursor`` for the next one.
    """
    store = _require_store(request)
    filter_val: str | list[str] | None
    if state is None or state == "":
        filter_val = None
    elif "," in state:
        filter_val = [s.strip() for s in state.split(",") if s.strip()]
    else:
        filter_val = state
    before = None
    if cursor:
        try:
            before = decode_cursor(cursor)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid cursor") from None
    limit = max(1, int(limit))
    rows = await store.list(state_filter=filter_val, limit=limit + 1, before=before)
    more = len(rows) > limit
    rows = rows[:limit]
    results = await store.latest_agent_results(
        [r["id"] for r in rows],
        max_chars=LAST_RESULT_MAX_CHARS,
    )
    return {
        "tasks": [_row_to_summary(r, last_result=results.get(r["id"])) for r in rows],
        "total": await store.count(filter_val),
        "next_cursor": (
            encode_cursor(rows[-1]["created_at_ns"], rows[-1]["id"]) if more and rows else None
        ),
    }


@router.get("/{task_id}")
async def get_task(task_id: str, request: Request) -> dict[str, Any]:
    """Full task incl. steps timeline."""
    store = _require_store(request)
    task = await store.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")

    spec_obj = _parse_spec(task)
    results = await store.latest_agent_results(
        [task_id],
        max_chars=LAST_RESULT_MAX_CHARS,
    )
    task_out = _row_to_summary(task, spec=spec_obj, last_result=results.get(task_id))
    task_out["spec"] = spec_obj
    task_out["steps"] = task.get("steps", [])
    return task_out


def pause_reason(request: Request, task_id: str, owner_reason: str) -> str:
    """Why this pause holds. One made through the assistant says so, and never
    replaces the owner's."""
    from dodaios.safety.stop_hold import stop_holds

    if ASSISTANT_CALL_HEADER not in request.headers:
        return owner_reason
    held = stop_holds().get("routine", task_id)
    return held.reason if held else _ASSISTANT_PAUSE


def may_lift_pause(request: Request, task_id: str) -> bool:
    """The owner lifts any pause of a routine, the assistant only one it made."""
    from dodaios.safety.stop_hold import stop_holds

    if ASSISTANT_CALL_HEADER not in request.headers:
        return True
    held = stop_holds().get("routine", task_id)
    return held is not None and held.reason == _ASSISTANT_PAUSE


class TaskPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


@router.patch("/{task_id}")
async def patch_task(
    task_id: str,
    body: TaskPatchRequest,
    request: Request,
) -> dict[str, Any]:
    """``{"enabled": false}`` pauses a recurring task, ``true`` resumes it at
    its next occurrence. 409 for one-shot triggers or a conflicting state.

    The assistant resumes what was paused through it, never a routine the owner
    paused: that hold is the owner's to lift (``dodaios/safety/stop_hold.py``)."""
    store = _require_store(request)
    task = await store.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    if task["trigger_type"] not in PAUSABLE_TRIGGER_TYPES:
        raise HTTPException(
            status_code=409,
            detail=f"Only recurring tasks can be paused (trigger={task['trigger_type']})",
        )
    scheduler = _require_scheduler(request)
    try:
        if body.enabled:
            await scheduler.resume(task_id, owner=may_lift_pause(request, task_id))
            new_state = "scheduled"
        else:
            reason = pause_reason(request, task_id, "Paused by the owner")
            await scheduler.pause(task_id, owner_reason=reason)
            new_state = "paused"
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    except TaskStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    refreshed = await store.get(task_id)
    return {
        "ok": True,
        "id": task_id,
        "state": new_state,
        "due_at_ns": (refreshed or {}).get("due_at_ns"),
    }


@router.post("/{task_id}/run", openapi_extra={"x-jarvis-dangerous": True})
async def run_task_now(task_id: str, request: Request) -> dict[str, Any]:
    """Runs the task's action NOW, out of band — the schedule of a recurring
    task is not shifted. 409 while it is already running."""
    store = _require_store(request)
    task = await store.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    if task["state"] == "running":
        raise HTTPException(status_code=409, detail="Task is already running")
    scheduler = _require_scheduler(request)
    try:
        with started_by_user():
            await scheduler.run_now(task_id)
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    except TaskStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "id": task_id}


@router.post("/{task_id}/cancel", openapi_extra={"x-jarvis-dangerous": True})
async def cancel_task(task_id: str, request: Request) -> dict[str, Any]:
    """Soft cancel: removes the task from the heap/event index and sets
    its state to ``cancelled``. Does **not** abort a hard CU loop — that's
    what the global kill switch is for.
    """
    store = _require_store(request)
    scheduler = _optional_scheduler(request)
    # 404 for unknown tasks
    task = await store.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    if task["state"] in TERMINAL_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"Task is already final (state={task['state']})",
        )

    if scheduler is not None:
        ok = await scheduler.cancel_task(task_id, reason="web_ui_cancel")
    else:
        await store.update_state(task_id, "cancelled", error="web_ui_cancel")
        await store.append_step(task_id, "log", {"event": "cancelled", "reason": "web_ui_cancel"})
        ok = True
    return {"ok": bool(ok), "id": task_id, "state": "cancelled"}


@router.delete("/{task_id}")
async def delete_task(task_id: str, request: Request) -> dict[str, Any]:
    """Hard delete — only allowed when the task is in a terminal state."""
    store = _require_store(request)
    task = await store.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    if task["state"] not in TERMINAL_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"Task is still active (state={task['state']}) — cancel it first",
        )
    deleted = await store.delete(task_id)
    return {"ok": deleted, "id": task_id}
