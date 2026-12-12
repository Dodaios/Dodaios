"""Environment catalog, explicit connectivity checks and host-owned project drafts."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from dodaios.computers import environments as env
from dodaios.computers.pairing import get_pairing
from dodaios.computers.pairing_errors import PairingError

router = APIRouter(prefix="/api/environments", tags=["environments"])


class StartRemoteThreadBody(BaseModel):
    """The host creates a draft. Sending a turn always requires the composer."""

    project_id: str = Field(default="", max_length=128)
    cwd: str = Field(default="", max_length=4096)
    session_id: str = Field(default="", max_length=128)


async def _find(env_id: str) -> env.EnvironmentSummary:
    items = await asyncio.to_thread(env.list_environments)
    for item in items:
        if item.id == env_id:
            return item
    raise HTTPException(404, "Unknown environment")


@router.get("")
async def get_environments(probe: bool = False) -> dict[str, Any]:
    items = await asyncio.to_thread(env.list_environments)
    return {"environments": await env.probe_all(items) if probe else items}


@router.post("/{env_id}/probe")
async def post_probe_environment(env_id: str) -> env.EnvironmentSummary:
    return await env.probe_environment(await _find(env_id))


@router.get("/{env_id}/overview")
async def get_environment_overview(env_id: str) -> env.EnvironmentOverview:
    return await env.overview(await _find(env_id))


@router.post("/{env_id}/threads")
async def post_start_remote_thread(
    env_id: str, body: StartRemoteThreadBody, response: Response
) -> dict[str, Any]:
    """Open the draft on its owning server. Never dispatch a prompt during navigation."""
    item = await _find(env_id)
    if item.transport == "local":
        raise HTTPException(400, "Choose a remote computer.")
    if not item.enabled:
        raise HTTPException(409, "This computer is switched off or still being prepared.")
    overview = await env.overview(item)
    if overview.error:
        raise HTTPException(502, "Cannot read the server's projects.")
    project = next(
        (
            p
            for p in overview.projects
            if (p.id == body.project_id if body.project_id else p.path == body.cwd)
        ),
        None,
    )
    if project is None:
        raise HTTPException(409, "This project is no longer available.")
    response.headers["Cache-Control"] = "no-store"
    result = {"env_id": item.id, "project_id": project.id, "cwd": project.path}
    if item.transport == "paired":
        try:
            result["url"] = await get_pairing().launch(
                item.id, project_id=project.id, session_id=body.session_id
            )
        except PairingError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
    return result
