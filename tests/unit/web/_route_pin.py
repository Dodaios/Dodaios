"""Describe a router's routes in order, so a split of a routes module can be proved.

``route_table`` turns every route (HTTP and websocket) into a plain dict: path, methods,
endpoint name, status code, response model, tags, summary, the router-level and the
endpoint-level dependencies, and the names of every path / query / header / cookie / body
parameter. The module a class or function lives in is left out on purpose, so moving code
between modules does not change the table, while a lost, added, renamed or reordered route does.

Regenerate a pin after a deliberate route change::

    python -m tests.unit.web._route_pin agentic_ide_routes
    python -m tests.unit.web._route_pin settings_routes
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from fastapi.routing import APIRoute, APIWebSocketRoute, iter_route_contexts

PIN_DIR = Path(__file__).parent / "route_pins"
_MODULE_PREFIX = re.compile(r"dodaios\.ui\.web\.(?:agentic_ide_routes|settings_routes)(?:\.\w+)*\.")


def _plain(value: Any) -> str | None:
    if value is None:
        return None
    return _MODULE_PREFIX.sub("", str(value))


def _dependant(dep: Any) -> dict[str, Any]:
    return {
        "path": [p.name for p in dep.path_params],
        "query": [p.name for p in dep.query_params],
        "header": [p.name for p in dep.header_params],
        "cookie": [p.name for p in dep.cookie_params],
        "body": [p.name for p in dep.body_params],
        "calls": [getattr(d.call, "__qualname__", _plain(d.call)) for d in dep.dependencies],
    }


def _websocket_path(ctx: Any) -> str:
    # an included websocket route carries its full path on the resolved starlette route
    resolved = getattr(ctx, "starlette_route", None)
    return resolved.path if resolved is not None else ctx.original_route.path


def route_table(router: Any) -> list[dict[str, Any]]:
    """Every effective route in registration order, nested includes flattened.

    ``iter_route_contexts`` resolves an included router into its routes with the include prefix,
    tags and dependencies applied, so one flat table covers a single-file router and a package.
    """
    table: list[dict[str, Any]] = []
    for ctx in iter_route_contexts(router.routes):
        original = ctx.original_route
        if isinstance(original, APIRoute):
            table.append(
                {
                    "kind": "http",
                    "path": ctx.path,
                    "methods": sorted(ctx.methods or []),
                    "name": ctx.name,
                    "endpoint": ctx.endpoint.__name__,
                    "status_code": ctx.status_code,
                    "response_model": _plain(ctx.response_model),
                    "response_class": getattr(
                        ctx.response_class, "value", ctx.response_class
                    ).__name__,
                    "tags": list(ctx.tags),
                    "summary": ctx.summary,
                    "include_in_schema": ctx.include_in_schema,
                    "deprecated": ctx.deprecated,
                    "openapi_extra": ctx.openapi_extra,
                    "router_dependencies": [
                        getattr(d.dependency, "__qualname__", _plain(d.dependency))
                        for d in ctx.dependencies
                    ],
                    "dependant": _dependant(ctx.dependant),
                }
            )
        elif isinstance(original, APIWebSocketRoute):
            table.append(
                {
                    "kind": "websocket",
                    "path": _websocket_path(ctx),
                    "name": original.name,
                    "endpoint": original.endpoint.__name__,
                    "dependant": _dependant(original.dependant),
                }
            )
        else:  # a mount or a plain Route: pin it too, so none slips in unnoticed
            table.append({"kind": type(original).__name__, "path": getattr(ctx, "path", None)})
    return table


def load_router(area: str) -> Any:
    if area == "agentic_ide_routes":
        from dodaios.ui.web.agentic_ide_routes import router
    elif area == "settings_routes":
        from dodaios.ui.web.settings_routes import router
    else:
        raise SystemExit(f"unknown area {area!r}")
    return router


def pin_path(area: str) -> Path:
    return PIN_DIR / f"{area}.json"


def write_pin(area: str) -> None:
    PIN_DIR.mkdir(exist_ok=True)
    text = json.dumps(route_table(load_router(area)), indent=1, sort_keys=True) + "\n"
    pin_path(area).write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    for name in sys.argv[1:]:
        write_pin(name)
