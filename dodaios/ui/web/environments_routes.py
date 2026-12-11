"""REST API for the multi-environment sidebar switcher.

    GET  /api/environments?probe=false    list local + paired remote environments
    POST /api/environments/{env_id}/probe probe one environment and return its summary

Plain ``def`` handlers run on FastAPI's worker threadpool so short HTTP health
probes never block the main asyncio event loop.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from dodaios.computers.environments import list_environments, probe_environment

router = APIRouter(prefix="/api/environments", tags=["environments"])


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
