"""REST and WebSocket routes for the clean-slate Agents surface (``/api/agents``).

Thin FastAPI router delegating all persistence, lifecycle, policy, and runner
execution to :class:`dodaios.agent_studio.service.AgentsService`. Mounted
lazily via :mod:`dodaios.ui.web.server_parts.lazy_routes` so importing the
application keeps zero ``agent_studio`` overhead on the boot critical path.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
from typing import Annotated, Any

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile, WebSocket
from fastapi.websockets import WebSocketDisconnect
from pydantic import BaseModel

from dodaios.agent_studio.atomic_io import DEFAULT_MAX_UPLOAD_BYTES
from dodaios.agent_studio.models import (
    AgentEvent,
    AgentNotFoundError,
    AgentStudioError,
    ApprovalNotFoundError,
    CreateAgentRequest,
    CreateSessionRequest,
    CreateTeamRequest,
    InvalidStateError,
    ResolveApprovalRequest,
    RollbackAgentRequest,
    SendMessageRequest,
    SessionControlRequest,
    SessionNotFoundError,
    UpdateAgentRequest,
    VersionNotFoundError,
)
from dodaios.core.path_safety import UnsafePathError
from dodaios.ui.web.surface_security import credentials_valid

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/agents", tags=["agents"])

#: Timeout for sending a single WebSocket JSON frame before dropping a wedged tab.
_WS_SEND_TIMEOUT_S = 3.0
#: Idle interval before sending a WebSocket keepalive ping frame.
_WS_KEEPALIVE_S = 25.0

_DOMAIN_ERRORS = (AgentStudioError, UnsafePathError, ValueError)

_SERVICE_INIT_LOCK = threading.Lock()


def _dump(value: Any) -> Any:
    """Serialize Pydantic models cleanly while preserving plain dicts/lists."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [_dump(item) for item in value]
    if isinstance(value, dict):
        return {k: _dump(v) for k, v in value.items()}
    return value


def _get_or_init_service(app_state: Any) -> Any:
    existing = getattr(app_state, "agents_service", None)
    if existing is not None:
        return existing
    with _SERVICE_INIT_LOCK:
        existing = getattr(app_state, "agents_service", None)
        if existing is not None:
            return existing
        from dodaios.agent_studio.service import get_service

        return get_service(app_state)


async def _service_async(request: Request) -> Any:
    """Resolve ``AgentsService`` off-loop on first hit; fast-path thereafter."""
    app_state = request.app.state
    existing = getattr(app_state, "agents_service", None)
    if existing is not None:
        return existing
    return await asyncio.to_thread(_get_or_init_service, app_state)


def _service_sync(request: Request) -> Any:
    """Resolve ``AgentsService`` inside a sync threadpool route handler."""
    return _get_or_init_service(request.app.state)


def _http_error(exc: Exception) -> HTTPException:
    """Map domain exceptions to clean HTTP status codes."""
    if isinstance(
        exc,
        (AgentNotFoundError, SessionNotFoundError, ApprovalNotFoundError, VersionNotFoundError),
    ):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, InvalidStateError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, (UnsafePathError, ValueError)):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, AgentStudioError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail="Internal agent service error.")


# ---------------------------------------------------------------------------
# Static-prefix collection & discovery endpoints (declared before /{agent_id})
# ---------------------------------------------------------------------------


@router.get("/overview")
async def get_overview(
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
) -> dict[str, Any]:
    svc = await _service_async(request)
    metrics = await svc.get_overview(days=days)
    return _dump(metrics)


@router.get("/runners")
async def list_runners(request: Request) -> dict[str, Any]:
    svc = await _service_async(request)
    runners = await svc.list_runners()
    return {"runners": _dump(runners)}


@router.get("/templates")
def list_templates(request: Request) -> dict[str, Any]:
    svc = _service_sync(request)
    return {"templates": _dump(svc.list_templates())}


@router.get("")
async def list_agents_and_teams(request: Request) -> dict[str, Any]:
    svc = await _service_async(request)
    agents, teams = await svc.list_agents_and_teams()
    return {"agents": _dump(agents), "teams": _dump(teams)}


@router.post("")
async def create_agent(
    request: Request,
    body: CreateAgentRequest | None = None,
) -> dict[str, Any]:
    svc = await _service_async(request)
    try:
        agent, session = await svc.create_agent(body or CreateAgentRequest())
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return {"agent": _dump(agent), "session": _dump(session)}


@router.post("/teams")
async def create_team(
    request: Request,
    body: CreateTeamRequest | None = None,
) -> dict[str, Any]:
    svc = await _service_async(request)
    try:
        team, agents, hub_session = await svc.create_team(body or CreateTeamRequest())
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return {"team": _dump(team), "agents": _dump(agents), "hub_session": _dump(hub_session)}


@router.get("/sessions/{session_id}")
async def get_session_bundle(
    request: Request,
    session_id: str,
    after_seq: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    svc = await _service_async(request)
    try:
        bundle = await svc.get_session_bundle(session_id, after_seq=after_seq)
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return _dump(bundle)


@router.post("/sessions/{session_id}/messages")
async def send_message(
    request: Request,
    session_id: str,
    body: SendMessageRequest,
) -> dict[str, Any]:
    svc = await _service_async(request)
    try:
        event, session = await svc.send_message(
            session_id, body.text, attachments=body.attachments
        )
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return {"event": _dump(event), "session": _dump(session)}


@router.post("/sessions/{session_id}/attachments")
async def upload_attachment(
    request: Request,
    session_id: str,
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    """Stage a multipart attachment into ``/session/uploads/`` with size cap."""
    limit = DEFAULT_MAX_UPLOAD_BYTES
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(
            status_code=413,
            detail=f"Attachment exceeds maximum allowed size ({limit} bytes).",
        )
    svc = await _service_async(request)
    try:
        artifact = await svc.stage_attachment(session_id, file.filename or "", data)
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return _dump(artifact)


@router.post("/sessions/{session_id}/control")
async def control_session(
    request: Request,
    session_id: str,
    body: SessionControlRequest,
) -> dict[str, Any]:
    svc = await _service_async(request)
    try:
        session = await svc.control_session(session_id, body.action, text=body.text)
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return {"session": _dump(session)}


@router.post("/sessions/{session_id}/approvals/{approval_id}")
async def resolve_approval(
    request: Request,
    session_id: str,
    approval_id: str,
    body: ResolveApprovalRequest,
) -> dict[str, Any]:
    svc = await _service_async(request)
    try:
        approval, session = await svc.resolve_approval(
            session_id, approval_id, body.decision, save_rule=body.save_rule
        )
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return {"approval": _dump(approval), "session": _dump(session)}


@router.get("/sessions/{session_id}/artifacts")
async def list_artifacts(request: Request, session_id: str) -> dict[str, Any]:
    svc = await _service_async(request)
    try:
        artifacts = await svc.list_artifacts(session_id)
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return {
        "uploads": _dump(artifacts.get("uploads", [])),
        "outputs": _dump(artifacts.get("outputs", [])),
    }


# ---------------------------------------------------------------------------
# Session WebSocket stream (?after_seq=0 + WebKit WS ticket auth)
# ---------------------------------------------------------------------------


def _parse_after_seq(ws: WebSocket) -> int | None:
    raw = ws.query_params.get("after_seq", "0")
    try:
        value = int(raw)
    except ValueError:  # Non-integer query param is rejected cleanly with WS code 4400.
        return None
    return value if value >= 0 else None


async def _send_ws_frame(
    ws: WebSocket,
    send_lock: asyncio.Lock,
    frame: dict[str, Any],
) -> bool:
    try:
        async with send_lock:
            await asyncio.wait_for(ws.send_json(frame), timeout=_WS_SEND_TIMEOUT_S)
    except (WebSocketDisconnect, TimeoutError, RuntimeError) as exc:
        log.debug("agents_ws: send ended (%s)", exc)
        return False
    return True


async def _drain_ws_client(ws: WebSocket, send_lock: asyncio.Lock) -> None:
    """Read inbound keepalive/control frames until the client disconnects."""
    while True:
        try:
            raw = await ws.receive_text()
        except WebSocketDisconnect:  # Normal client close terminates the reader cleanly.
            return
        except RuntimeError as exc:
            # AP-20: unclean disconnect raises RuntimeError — never loop on a dead socket.
            log.debug("agents_ws: client socket closed abruptly (%s)", exc)
            return
        if not raw:
            continue
        if raw.strip() == "ping":
            if not await _send_ws_frame(ws, send_lock, {"type": "pong"}):
                return
            continue
        try:
            parsed = json.loads(raw)
        except ValueError:
            log.debug("agents_ws: ignoring non-JSON client frame")
            continue
        if isinstance(parsed, dict) and parsed.get("type") == "ping":
            if not await _send_ws_frame(ws, send_lock, {"type": "pong"}):
                return


async def _stream_session_events(
    ws: WebSocket,
    send_lock: asyncio.Lock,
    queue: asyncio.Queue[AgentEvent | None],
    reader_task: asyncio.Task[None],
    last_seq: int,
) -> None:
    """Forward live session events and periodic pings until disconnect."""
    while not reader_task.done():
        get_task = asyncio.create_task(queue.get())
        try:
            done, _ = await asyncio.wait(
                {reader_task, get_task},
                timeout=_WS_KEEPALIVE_S,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if reader_task in done:
                return
            if get_task not in done:
                if not await _send_ws_frame(ws, send_lock, {"type": "ping"}):
                    return
                continue
            event = get_task.result()
        finally:
            if not get_task.done():
                get_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await get_task

        if event is None:
            return
        if event.seq <= last_seq:
            continue
        last_seq = event.seq
        if not await _send_ws_frame(ws, send_lock, _dump(event)):
            return


@router.websocket("/sessions/{session_id}/ws")
async def session_events_ws(ws: WebSocket, session_id: str) -> None:
    """Replay persisted events after ``after_seq`` and stream live events."""
    await ws.accept()
    if not credentials_valid(ws.scope):
        await ws.close(code=4401, reason="unauthorized")
        return

    after_seq = _parse_after_seq(ws)
    if after_seq is None:
        await ws.close(code=4400, reason="after_seq must be a non-negative integer")
        return

    app = ws.scope.get("app")
    if app is None:
        await ws.close(code=1011, reason="application state unavailable")
        return
    svc: Any = getattr(app.state, "agents_service", None)
    if svc is None:
        svc = await asyncio.to_thread(_get_or_init_service, app.state)

    try:
        await svc.get_session(session_id)
    except SessionNotFoundError:  # Missing session maps directly to WS close code 4404.
        await ws.close(code=4404, reason="session not found")
        return

    queue, unsubscribe = svc.subscribe_session(session_id)
    send_lock = asyncio.Lock()
    reader_task = asyncio.create_task(_drain_ws_client(ws, send_lock))
    try:
        replayed = await svc.list_events(session_id, after_seq=after_seq)
        last_seq = after_seq
        for event in replayed:
            if event.seq <= last_seq:
                continue
            last_seq = event.seq
            if not await _send_ws_frame(ws, send_lock, _dump(event)):
                return
        await _stream_session_events(ws, send_lock, queue, reader_task, last_seq)
    finally:
        reader_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reader_task
        unsubscribe()
        try:
            await ws.close()
        except (WebSocketDisconnect, RuntimeError) as exc:
            log.debug("agents_ws: socket already closed (%s)", exc)


# ---------------------------------------------------------------------------
# Agent CRUD, versioning, and per-agent session endpoints
# ---------------------------------------------------------------------------


@router.get("/{agent_id}")
async def get_agent(request: Request, agent_id: str) -> dict[str, Any]:
    svc = await _service_async(request)
    try:
        agent = await svc.get_agent(agent_id)
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return _dump(agent)


@router.patch("/{agent_id}")
async def update_agent(
    request: Request,
    agent_id: str,
    body: UpdateAgentRequest,
) -> dict[str, Any]:
    svc = await _service_async(request)
    try:
        agent = await svc.update_agent(agent_id, body)
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return _dump(agent)


@router.post("/{agent_id}/rollback")
async def rollback_agent(
    request: Request,
    agent_id: str,
    body: RollbackAgentRequest,
) -> dict[str, Any]:
    svc = await _service_async(request)
    try:
        agent = await svc.rollback_agent(agent_id, body.version)
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return _dump(agent)


@router.delete("/{agent_id}")
async def delete_agent(request: Request, agent_id: str) -> dict[str, Any]:
    svc = await _service_async(request)
    try:
        deleted = await svc.delete_agent(agent_id)
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Agent {agent_id!r} not found.")
    return {"deleted": True}


@router.get("/{agent_id}/sessions")
async def list_agent_sessions(request: Request, agent_id: str) -> dict[str, Any]:
    svc = await _service_async(request)
    try:
        sessions = await svc.list_sessions(agent_id)
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return {"sessions": _dump(sessions)}


@router.post("/{agent_id}/sessions")
async def create_agent_session(
    request: Request,
    agent_id: str,
    body: CreateSessionRequest | None = None,
) -> dict[str, Any]:
    svc = await _service_async(request)
    req = body or CreateSessionRequest()
    try:
        session = await svc.create_session(agent_id, title=req.title)
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from exc
    return _dump(session)


__all__ = ["router"]
