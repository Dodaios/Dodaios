"""REST routes for the Devin login (status, test, sign-in, sign-out)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException

from dodaios.core.interactive_terminal import InteractiveTerminalUnavailable
from dodaios.devin_auth import DevinAuthService

router = APIRouter(prefix="/api/devin", tags=["devin"])


@router.get("/status", summary="Whether Devin is installed and signed in")
async def devin_status() -> dict[str, Any]:
    """Read from disk: no process is started and no token is read."""
    return (await asyncio.to_thread(DevinAuthService().status)).to_dict()


@router.post("/test", summary="Check that the installed Devin program starts")
async def devin_test() -> dict[str, Any]:
    """Asks for its version only, so it costs nothing."""
    service = DevinAuthService()
    status = await asyncio.to_thread(service.status)
    version = await asyncio.to_thread(service.version) if status.installed else None
    ok = version is not None
    message = status.message
    if status.installed and not ok:
        message = "Devin was found but did not start."
    return {**status.to_dict(), "ok": ok, "version": version, "message": message}


@router.post("/login", summary="Start the Devin sign-in in a terminal window")
async def devin_login() -> dict[str, Any]:
    """409 when Devin is missing or this machine has no window to show."""
    try:
        launch = await asyncio.to_thread(DevinAuthService().start_login)
    except (FileNotFoundError, InteractiveTerminalUnavailable) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=500, detail=f"The Devin sign-in could not be started: {exc}"
        ) from exc
    return {"ok": True, "pid": launch.pid, "message": "The Devin sign-in was started."}


@router.post("/logout", summary="Sign out of Devin")
async def devin_logout() -> dict[str, Any]:
    """Runs Devin's own sign-out."""
    ok, error = await asyncio.to_thread(DevinAuthService().logout_blocking)
    if not ok:
        raise HTTPException(status_code=500, detail=error)
    return {"ok": True, "message": "Devin was signed out."}
