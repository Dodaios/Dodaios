"""REST API for the multi-environment sidebar switcher.

    GET  /api/environments?probe=false    list local + paired remote environments
    POST /api/environments/{env_id}/probe probe one environment and return its summary
    GET  /api/environments/{env_id}/overview  live project & reachability overview
    POST /api/environments/{env_id}/threads   forward a new-thread request to a remote host

Plain ``def`` handlers run on FastAPI's worker threadpool so short HTTP probes
and remote forwards never block the main asyncio event loop.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from dodaios.computers.environments import (
    fetch_environment_overview,
    list_environments,
    probe_environment,
    start_remote_thread,
)

router = APIRouter(prefix="/api/environments", tags=["environments"])


class StartRemoteThreadBody(BaseModel):
    """Request payload for creating a coding thread on a paired remote environment."""

    cwd: str = Field(default="", max_length=1024)
    prompt: str = Field(default="", max_length=4000)
    runner: str = Field(default="", max_length=120)


@router.get("")
def get_environments(probe: bool = False) -> dict[str, Any]:
    """List the local machine and every paired remote environment."""
    items = list_environments(check_health=probe)
    return {"environments": [item.model_dump(mode="json") for item in items]}


@router.post("/{env_id}/probe")
def post_probe_environment(env_id: str) -> dict[str, Any]:
    """Run a lightweight health probe against one environment."""
    summary = probe_environment(env_id)
    if summary is None:
        raise HTTPException(
            status_code=404,
            detail={"message": f"Unknown environment: {env_id}"},
        )
    return summary.model_dump(mode="json")


@router.get("/{env_id}/overview")
def get_environment_overview(env_id: str) -> dict[str, Any]:
    """Return a live overview of one environment's reachability and projects."""
    overview = fetch_environment_overview(env_id)
    if overview is None:
        raise HTTPException(
            status_code=404,
            detail={"message": f"Unknown environment: {env_id}"},
        )
    return overview.model_dump(mode="json")


@router.post("/{env_id}/threads")
def post_start_remote_thread(env_id: str, body: StartRemoteThreadBody) -> dict[str, Any]:
    """Forward a new-thread creation request to a paired remote environment."""
    try:
        return start_remote_thread(
            env_id,
            cwd=body.cwd,
            prompt=body.prompt,
            runner=body.runner,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail={"message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc)}) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail={"message": str(exc)}) from exc
