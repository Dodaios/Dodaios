"""REST routes for zero-config remote access tunnels (``/api/remote-tunnel/*``)."""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from dodaios.computers.remote_tunnel import (
    DEFAULT_LOCAL_PORT,
    RemoteTunnelError,
    get_remote_tunnel_manager,
)

router = APIRouter(prefix="/api/remote-tunnel", tags=["remote-tunnel"])


class StartTunnelBody(BaseModel):
    provider: Literal["cloudflared", "tailscale_funnel"]
    port: int = Field(default=DEFAULT_LOCAL_PORT, ge=1, le=65535)


@router.get("/status", operation_id="remote_tunnel_status")
def remote_tunnel_status() -> dict[str, Any]:
    """Return the current remote tunnel status and available local providers."""
    return get_remote_tunnel_manager().status()


@router.post("/start", operation_id="remote_tunnel_start")
def remote_tunnel_start(body: StartTunnelBody) -> JSONResponse:
    """Start a zero-config remote tunnel for the selected local provider."""
    mgr = get_remote_tunnel_manager()
    try:
        payload = mgr.start(body.provider, port=body.port)
    except RemoteTunnelError as exc:
        # The HTTP response carries the tunnel failure to the caller.
        status = mgr.status()
        return JSONResponse(
            status_code=exc.status_code,
            content={**status, "detail": status.get("error") or "Tunnel unavailable."},
        )
    return JSONResponse(status_code=200, content=payload)


@router.post("/stop", operation_id="remote_tunnel_stop")
def remote_tunnel_stop() -> JSONResponse:
    """Stop the active remote tunnel, if one is running."""
    mgr = get_remote_tunnel_manager()
    try:
        return JSONResponse(mgr.stop())
    except RemoteTunnelError as exc:
        logging.getLogger(__name__).warning("Could not stop the public tunnel: %s", exc)
        return JSONResponse(mgr.status(), status_code=exc.status_code)
