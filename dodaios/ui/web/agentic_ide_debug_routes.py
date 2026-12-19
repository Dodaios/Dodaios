"""REST routes for the Agentic IDE's debugger.

Endpoints (all under ``/api/agentic-ide/debug``)::

    GET    /sessions                    Debug sessions; can wait for the next change
    POST   /sessions                    Start a program under the debugger
    POST   /sessions/{id}/resume        Continue, step over, step into, step out or pause
    POST   /sessions/{id}/stop          End the program
    DELETE /sessions/{id}               End the program and forget the session
    PUT    /sessions/{id}/breakpoints   Replace the session's breakpoints
    POST   /sessions/{id}/expand        The children of one variable
    POST   /sessions/{id}/evaluate      The value of an expression in one frame
    POST   /sessions/{id}/context       The text an agent receives for a paused session

A program is named relative to an open workspace and runs in that workspace's
folder, like a command typed into one of its terminals. The handlers that talk
to a program are plain ``def`` (threadpool): they wait for the program's answer.

A request that cannot be done answers 4xx with ``{"detail": {"message", "code"}}``.
"""

from __future__ import annotations

import os
import shlex
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from dodaios.agentic_ide.debugging.manager import describe, get_manager
from dodaios.agentic_ide.debugging.model import Breakpoint, DebugError
from dodaios.agentic_ide.debugging.prompt import build_context
from dodaios.agentic_ide.debugging.session import DebugSession
from dodaios.agentic_ide.folder_view import folder_of as folder_of_view
from dodaios.agentic_ide.session import get_registry

router = APIRouter(prefix="/api/agentic-ide/debug", tags=["agentic-ide-debug"])

_STATUS = {"unknown_session": 404, "not_paused": 409, "not_running": 409, "too_many": 409}


class BreakpointBody(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    line: int = Field(ge=1, le=10_000_000)
    condition: str = Field(default="", max_length=400)


class StartBody(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=200)
    program: str = Field(min_length=1, max_length=1024)
    args: str = Field(default="", max_length=2000)
    module: bool = False
    runtime: str = Field(default="", max_length=1024)
    breakpoints: list[BreakpointBody] = Field(default_factory=list, max_length=200)


class ResumeBody(BaseModel):
    action: str = Field(pattern="^(continue|next|step|out|pause)$")


class BreakpointsBody(BaseModel):
    breakpoints: list[BreakpointBody] = Field(default_factory=list, max_length=200)


class ExpandBody(BaseModel):
    ref: int = Field(ge=1)


class EvaluateBody(BaseModel):
    frame: int = Field(ge=0)
    expression: str = Field(min_length=1, max_length=2000)


class ContextBody(BaseModel):
    kind: str = Field(default="session", pattern="^(session|scope|variable|expression)$")
    frame: int = Field(default=0, ge=0)
    scope: int = Field(default=0, ge=0)
    name: str = Field(default="", max_length=400)
    expression: str = Field(default="", max_length=2000)


def _refuse(error: DebugError) -> HTTPException:
    return HTTPException(
        status_code=_STATUS.get(error.code, 422),
        detail={"message": str(error), "code": error.code},
    )


def _workspace_root(workspace_id: str) -> Path:
    session = get_registry().get(workspace_id)
    # No open workspace: a thread's folder view (see folder_view.py).
    folder = session.folder if session else folder_of_view(workspace_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="That workspace is not open.")
    return Path(str(folder)).resolve()


def split_args(text: str) -> list[str]:
    """Program arguments as the person typed them, quotes honoured on every system."""
    try:
        parts = shlex.split(text, posix=os.name != "nt")
    except ValueError as exc:
        raise DebugError("bad_request", f"The arguments cannot be read: {exc}") from exc
    if os.name == "nt":
        # Without POSIX rules a quoted argument keeps its quotes; a backslash stays a backslash.
        parts = [
            part[1:-1] if len(part) >= 2 and part[0] == part[-1] and part[0] in "\"'" else part
            for part in parts
        ]
    return parts


def _breakpoints(root: Path, items: list[BreakpointBody]) -> list[Breakpoint]:
    """Editor paths (relative to the workspace, or absolute) as files on disk."""
    return [
        Breakpoint(file=str(root / item.path), line=item.line, condition=item.condition.strip())
        for item in items
    ]


def _session(session_id: str) -> DebugSession:
    try:
        return get_manager().get(session_id)
    except DebugError as exc:
        raise _refuse(exc) from exc


@router.get("/sessions", summary="Debug sessions, optionally waiting for the next change")
async def list_sessions(
    workspace_id: Annotated[str | None, Query(max_length=200)] = None,
    since: int = -1,
    wait: Annotated[float, Query(ge=0, le=25)] = 0,
) -> dict[str, Any]:
    """``since`` is the revision the caller has; with ``wait`` the answer is held
    back up to that many seconds until something changes."""
    manager = get_manager()
    await manager.wait_for_change(since, wait)
    return {
        "revision": manager.revision,
        "sessions": [describe(item) for item in manager.sessions(workspace_id)],
    }


@router.post("/sessions", summary="Start a program under the debugger")
def start_session(body: StartBody) -> dict[str, Any]:
    root = _workspace_root(body.workspace_id)
    try:
        session = get_manager().start(
            workspace_id=body.workspace_id,
            root=root,
            program=body.program,
            args=split_args(body.args),
            module=body.module,
            runtime=body.runtime,
            breakpoints=_breakpoints(root, body.breakpoints),
        )
    except DebugError as exc:
        raise _refuse(exc) from exc
    return describe(session)


@router.post("/sessions/{session_id}/resume", summary="Continue, step or pause a debugged program")
def resume_session(session_id: str, body: ResumeBody) -> dict[str, Any]:
    session = _session(session_id)
    try:
        if body.action == "pause":
            session.pause()
        else:
            session.resume(body.action)
    except DebugError as exc:
        raise _refuse(exc) from exc
    return describe(session)


@router.post("/sessions/{session_id}/stop", summary="End a debugged program")
def stop_session(session_id: str) -> dict[str, Any]:
    session = _session(session_id)
    session.stop()
    return describe(session)


@router.delete("/sessions/{session_id}", summary="End a debugged program and forget its session")
def remove_session(session_id: str) -> dict[str, bool]:
    get_manager().remove(session_id)
    return {"removed": True}


@router.put("/sessions/{session_id}/breakpoints", summary="Replace a debug session's breakpoints")
def set_breakpoints(session_id: str, body: BreakpointsBody) -> dict[str, Any]:
    session = _session(session_id)
    try:
        session.set_breakpoints(_breakpoints(session.root, body.breakpoints))
    except DebugError as exc:
        raise _refuse(exc) from exc
    return describe(session)


def _variable_dict(item: Any) -> dict[str, Any]:
    return {
        "name": item.name,
        "type": item.type,
        "value": item.value,
        "kind": item.kind,
        "ref": item.ref,
    }


@router.post("/sessions/{session_id}/expand", summary="The children of one variable")
def expand_variable(session_id: str, body: ExpandBody) -> dict[str, Any]:
    session = _session(session_id)
    try:
        return {"variables": [_variable_dict(item) for item in session.expand(body.ref)]}
    except DebugError as exc:
        raise _refuse(exc) from exc


@router.post("/sessions/{session_id}/evaluate", summary="The value of an expression in a frame")
def evaluate_expression(session_id: str, body: EvaluateBody) -> dict[str, Any]:
    session = _session(session_id)
    try:
        return {"variable": _variable_dict(session.evaluate(body.frame, body.expression))}
    except DebugError as exc:
        raise _refuse(exc) from exc


@router.post(
    "/sessions/{session_id}/context",
    summary="The text a coding agent receives for a paused debug session",
)
def session_context(session_id: str, body: ContextBody) -> dict[str, Any]:
    session = _session(session_id)
    try:
        return build_context(session, body.model_dump())
    except DebugError as exc:
        raise _refuse(exc) from exc
