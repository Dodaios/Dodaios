"""Google Colab on Settings -> Subscriptions.

    GET  /api/colab             -> units left, units per hour, running machines
    POST /api/colab/stop        -> shut one machine down
    POST /api/colab/login-flow  -> start the sign-in inside the app

Installing goes through ``POST /api/clis/colab/install`` like every catalog
CLI. A started sign-in is followed on ``/api/agent-accounts/login-flow/{id}``.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from dodaios.clis import colab
from dodaios.clis.shared import get_active_registry

router = APIRouter(prefix="/api/colab", tags=["colab"])


class StopBody(BaseModel):
    endpoint: str = Field(..., min_length=1, max_length=200)


@router.get("", summary="Google Colab units and running machines")
async def colab_status() -> dict[str, Any]:
    """Asks the Colab CLI, which takes a few seconds, so nothing may poll this."""
    registry = get_active_registry()
    job = registry.installer().latest_for(colab.CLI_NAME) if registry is not None else None
    if job is not None and not job.done:
        return {"state": "installing", "balance": None, "hourly": None, "machines": None}
    result = await colab.status()
    if result["state"] == "not_installed" and job is not None:
        # The install ended and left no command behind.
        result["state"] = "install_failed"
    return result


@router.post("/stop", summary="Stop one Google Colab machine")
async def stop_machine(body: StopBody) -> dict[str, bool]:
    try:
        await colab.stop(body.endpoint)
    except colab.ColabError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True}


@router.post("/login-flow", summary="Start the in-app sign-in to Google Colab")
async def start_login_flow() -> dict[str, Any]:
    from dodaios.agent_login_flow import GuidedLoginUnavailable

    try:
        flow = await asyncio.to_thread(colab.start_login)
    except (colab.ColabError, GuidedLoginUnavailable) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "flow": flow}
