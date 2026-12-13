"""Provider-cloud environment discovery and cloud-session actions."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from dodaios.agent_chat.runner_cli.base import CliUnavailable
from dodaios.agent_chat.runner_cli.cloud import (
    cloud_capability,
    is_cloud_target,
    list_cloud_environments,
    validate_cloud_repo,
)
from dodaios.agent_chat.runner_cli.cloud_runner import (
    apply_cloud_result,
    read_cloud_diff,
    read_cloud_status,
)
from dodaios.agent_chat.runner_cli.turn import ACCOUNT_OVERRIDE
from dodaios.ui.web import agent_chat_routes as _r
from dodaios.ui.web.agent_chat_routes.models import SurfaceName

router = APIRouter()


def _run_with_account(account_id: str, fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Invoke a sync cloud helper with ``ACCOUNT_OVERRIDE`` bound to ``account_id``."""
    token = ACCOUNT_OVERRIDE.set((account_id or "").strip())
    try:
        return fn(*args, **kwargs)
    finally:
        ACCOUNT_OVERRIDE.reset(token)


async def _cloud_session(request: Request, session_id: str) -> tuple[Any, str, Path]:
    svc = await _r._async_service(request)
    session = await _r._session_or_bound_agent_chat(svc, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    if not is_cloud_target(session.computer_id):
        raise HTTPException(status_code=400, detail="This thread is not running in provider cloud")
    runner = _r.resolve_runner(
        session.provider,
        surface=session.surface,
        account_id=session.account_id,
        runtime=session.runtime,
    )
    if cloud_capability(runner) is None:
        raise HTTPException(status_code=400, detail="This coding agent has no cloud mode")
    cwd = await asyncio.to_thread(_r._validate_cwd, session.cwd)
    if not cwd:
        cwd = await asyncio.to_thread(_r.chat_default_folder, svc, session.surface)
    return session, runner, Path(cwd)


@router.get("/cloud/environments", openapi_extra={"x-jarvis-readonly": True})
async def get_cloud_environments(
    provider: str = Query(..., min_length=1),
    surface: SurfaceName = "agent",
    account_id: str = "",
    repo: str = "",
) -> dict[str, Any]:
    """List provider-cloud capability and discovered environments for ``provider``."""
    if surface != "agent":
        return {"capability": None, "environments": [], "portal_url": ""}
    try:
        clean_repo = validate_cloud_repo(repo)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    runner = _r.resolve_runner(provider, surface=surface, account_id=account_id)
    return await asyncio.to_thread(
        _run_with_account,
        account_id,
        list_cloud_environments,
        runner,
        repo=clean_repo,
    )


@router.get("/sessions/{session_id}/cloud/status", openapi_extra={"x-jarvis-readonly": True})
async def get_session_cloud_status(request: Request, session_id: str) -> dict[str, Any]:
    """Read the current status of a provider-cloud thread."""
    session, runner, cwd = await _cloud_session(request, session_id)
    try:
        return await asyncio.to_thread(
            _run_with_account,
            session.account_id,
            read_cloud_status,
            runner,
            session.vendor_session or "",
            cwd,
        )
    except (CliUnavailable, subprocess.TimeoutExpired, OSError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/sessions/{session_id}/cloud/diff", openapi_extra={"x-jarvis-readonly": True})
async def get_session_cloud_diff(request: Request, session_id: str) -> dict[str, Any]:
    """Fetch the unified diff produced by a cloud task (Codex Cloud)."""
    session, runner, cwd = await _cloud_session(request, session_id)
    try:
        return await asyncio.to_thread(
            _run_with_account,
            session.account_id,
            read_cloud_diff,
            runner,
            session.vendor_session or "",
            cwd,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, CliUnavailable, subprocess.TimeoutExpired, OSError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/cloud/apply")
async def apply_session_cloud_result(request: Request, session_id: str) -> dict[str, Any]:
    """Apply a finished cloud task locally or return the CLI teleport command."""
    session, runner, cwd = await _cloud_session(request, session_id)
    try:
        return await asyncio.to_thread(
            _run_with_account,
            session.account_id,
            apply_cloud_result,
            runner,
            session.vendor_session or "",
            cwd,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, CliUnavailable, subprocess.TimeoutExpired, OSError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/cloud/sync")
async def sync_session_cloud(request: Request, session_id: str) -> dict[str, Any]:
    """Wake or reattach a cloud thread's live stream/poller to fetch latest cloud progress."""
    svc = await _r._async_service(request)
    session, _runner, _cwd = await _cloud_session(request, session_id)
    ensure = getattr(svc, "ensure_remote_reattach", None)
    syncing = bool(ensure(session.session_id, force=True)) if callable(ensure) else False
    return {
        "ok": True,
        "syncing": syncing,
        "running": svc.is_running(session.session_id),
    }

