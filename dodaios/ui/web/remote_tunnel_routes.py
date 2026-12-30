"""REST routes for zero-config remote access tunnels (``/api/remote-tunnel/*``)."""

from __future__ import annotations

import logging
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from dodaios.computers.remote_tunnel import (
    RemoteTunnelError,
    get_remote_tunnel_manager,
)
from dodaios.core import runtime_refs

router = APIRouter(prefix="/api/remote-tunnel", tags=["remote-tunnel"])


class StartTunnelBody(BaseModel):
    provider: Literal["cloudflared", "tailscale_funnel"]
    port: int | None = Field(default=None, ge=1, le=65535)


@router.get("/status", operation_id="remote_tunnel_status")
def remote_tunnel_status() -> dict[str, Any]:
    """Return the current remote tunnel status and available local providers."""
    return get_remote_tunnel_manager().status()


@router.post(
    "/start",
    operation_id="remote_tunnel_start",
    # Anyone with the address reaches the app through it.
    openapi_extra={"x-jarvis-dangerous": True},
)
def remote_tunnel_start(body: StartTunnelBody, request: Request) -> JSONResponse:
    """Start a zero-config remote tunnel for the selected local provider."""
    # Only expose this listener. Neither the Host header nor a client-supplied
    # port may redirect the public tunnel to another local service.
    server = request.scope.get("server")
    port = server[1] if server else None
    if port is None:  # an app action: it reaches this route without a connection
        port = urlsplit(runtime_refs.get_api_base_url() or "").port
    if type(port) is not int or not 1 <= port <= 65535:
        raise HTTPException(503, "No local TCP listener is available.")
    if body.port is not None and body.port != port:
        raise HTTPException(400, "The tunnel must use the current app port.")
    mgr = get_remote_tunnel_manager()
    try:
        payload = mgr.start(body.provider, port=port)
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
