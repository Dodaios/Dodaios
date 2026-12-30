"""FastAPI sub-router and metadata helper for per-plugin read-only mode."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from dodaios.marketplace.read_only import (
    grant_is_read_only,
    is_plugin_read_only,
    set_plugin_read_only,
    supports_read_only,
)
from dodaios.marketplace.token_store import TokenStore

log = logging.getLogger(__name__)
router = APIRouter()


def read_only_fields(
    plugin_id: str,
    status: str,
    store: TokenStore,
    cfg: object | None,
) -> dict[str, Any]:
    """Read-only capability, preference and current OAuth grant scope state."""
    supported = supports_read_only(plugin_id)
    grant_ro: bool | None = None
    if supported and status == "connected":
        try:
            tokens = store.load(plugin_id)
        except (OSError, RuntimeError, ValueError) as exc:
            log.debug("read-only scope check skipped for %s: %s", plugin_id, exc)
            tokens = None
        if tokens is not None:
            grant_ro = grant_is_read_only(plugin_id, tokens.extra.get("scope"))
    return {
        "read_only_supported": supported,
        "read_only": is_plugin_read_only(plugin_id, cfg) if supported else False,
        "grant_read_only": grant_ro,
    }


class PluginReadOnlyBody(BaseModel):
    read_only: bool


# Not an app action (``app_actions.catalog``): the mode limits what the assistant may
# do with the plugin, so only the person switches it.
@router.put("/plugins/{plugin_id}/read-only", openapi_extra={"x-jarvis-exclude": True})
def set_plugin_read_only_route(
    plugin_id: str,
    body: PluginReadOnlyBody,
    request: Request,
) -> dict[str, Any]:
    """Toggle read-only mode for a supported plugin and apply it live."""
    if not supports_read_only(plugin_id):
        raise HTTPException(
            status_code=400,
            detail=f"plugin {plugin_id!r} does not support read-only mode",
        )
    try:
        updated = set_plugin_read_only(plugin_id, body.read_only)
    except (OSError, ValueError, RuntimeError) as exc:
        log.warning("plugin read-only persist failed for %s: %s", plugin_id, exc)
        raise HTTPException(status_code=500, detail="could not save read-only setting") from exc
    cfg = getattr(request.app.state, "config", None)
    marketplace = getattr(cfg, "marketplace", None)
    if marketplace is not None and hasattr(marketplace, "read_only_plugins"):
        marketplace.read_only_plugins = list(updated)
    return {"ok": True, "plugin_id": plugin_id, "read_only": bool(body.read_only)}
