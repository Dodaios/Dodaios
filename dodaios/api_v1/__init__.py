"""Dodaios Control API v1 — ultra-fast in-process app control surface."""

from __future__ import annotations

from .brain_tools import (
    DODAIOS_API_TOOL_NAMES,
    dispatch_dodaios_api_tool,
    dodaios_api,
    dodaios_api_batch,
    dodaios_api_catalog,
    get_dodaios_api_tool_specs,
)
from .registry import (
    ActionError,
    ActionSpec,
    DodaiosActionRegistry,
    IndexedRoute,
    bind_app,
    dispatch_asgi_request,
    get_registry,
    index_fastapi_routes,
)
from .routes import router

__all__ = [
    "ActionError",
    "ActionSpec",
    "DODAIOS_API_TOOL_NAMES",
    "DodaiosActionRegistry",
    "IndexedRoute",
    "bind_app",
    "dispatch_asgi_request",
    "dispatch_dodaios_api_tool",
    "dodaios_api",
    "dodaios_api_batch",
    "dodaios_api_catalog",
    "get_dodaios_api_tool_specs",
    "get_registry",
    "index_fastapi_routes",
    "router",
]
