"""FastAPI router for Dodaios Control API v1 (``/api/v1``)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from .registry import dispatched_for, get_registry

router = APIRouter(prefix="/api/v1", tags=["dodaios-api-v1"])


class InvokeBody(BaseModel):
    """Request payload for ``POST /api/v1/invoke``."""

    model_config = ConfigDict(extra="forbid")

    action: str = Field(
        ..., min_length=1, description="Action name (e.g. 'system.health' or 'http.call')."
    )
    params: dict[str, Any] = Field(default_factory=dict, description="Action parameters.")


class BatchCallBody(BaseModel):
    """Single item inside ``POST /api/v1/batch``."""

    model_config = ConfigDict(extra="forbid")

    action: str = Field(..., min_length=1, description="Action name.")
    params: dict[str, Any] = Field(default_factory=dict, description="Action parameters.")


class BatchBody(BaseModel):
    """Request payload for ``POST /api/v1/batch``."""

    model_config = ConfigDict(extra="forbid")

    calls: list[BatchCallBody] = Field(
        default_factory=list,
        max_length=50,
        description="Actions to execute (max 50 per batch).",
    )
    parallel: bool = Field(
        default=True, description="Run calls concurrently via asyncio.gather when true."
    )
    stop_on_error: bool = Field(
        default=False,
        description="When parallel=false, stop executing remaining calls after the first failure.",
    )


@router.get("/health", summary="Control API v1 health and route counts")
async def api_v1_health(request: Request) -> dict[str, Any]:
    reg = get_registry()
    routes = reg.index_fastapi_routes(request.app)
    return {
        "ok": True,
        "status": "ok",
        "api_version": "v1",
        "action_count": reg.action_count,
        "domain_count": len(reg.domains()),
        "route_count": len(routes),
        "app_bound": reg.resolve_app(request.app) is not None,
    }


@router.get("/catalog", summary="Discover curated actions and indexed FastAPI routes")
async def api_v1_catalog(
    request: Request,
    domain: str | None = Query(default=None, description="Filter actions/routes by domain."),
    q: str | None = Query(
        default=None, description="Substring search across name, summary, and path."
    ),
    include_routes: bool = Query(
        default=False,
        description="Include indexed FastAPI routes reachable via http.call.",
    ),
) -> dict[str, Any]:
    reg = get_registry()
    actions = [spec.to_summary() for spec in reg.list_actions(domain=domain, q=q)]
    payload: dict[str, Any] = {
        "ok": True,
        "api_version": "v1",
        "domains": reg.domains(),
        "action_count": len(actions),
        "actions": actions,
    }
    if include_routes:
        routes = reg.list_routes(request.app, domain=domain, q=q)
        payload["route_count"] = len(routes)
        payload["routes"] = routes
    return payload


@router.get(
    "/docs.md",
    summary="Agent-optimized Markdown documentation for Control API v1",
    response_class=PlainTextResponse,
)
async def api_v1_docs_markdown(request: Request) -> PlainTextResponse:
    reg = get_registry()
    md = reg.render_docs_markdown(request.app)
    return PlainTextResponse(content=md, media_type="text/markdown; charset=utf-8")


@router.get("/actions/{action_name}", summary="Get JSON schema and example for one action")
async def api_v1_action_detail(action_name: str) -> dict[str, Any]:
    reg = get_registry()
    spec = reg.get(action_name)
    if spec is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown action '{action_name}'. Use GET /api/v1/catalog to list actions.",
        )
    return {"ok": True, "action": spec.to_detail()}


@router.post(
    "/invoke",
    summary="Execute one Control API v1 action in-process",
    openapi_extra={"x-jarvis-exclude": True, "x-jarvis-dangerous": True},
)
async def api_v1_invoke(body: InvokeBody, request: Request) -> dict[str, Any]:
    reg = get_registry()
    with dispatched_for(request):
        return await reg.invoke(body.action, body.params, app=request.app)


@router.post(
    "/batch",
    summary="Execute multiple Control API v1 actions in parallel or sequence",
    openapi_extra={"x-jarvis-exclude": True, "x-jarvis-dangerous": True},
)
async def api_v1_batch(body: BatchBody, request: Request) -> dict[str, Any]:
    reg = get_registry()
    calls = [{"action": c.action, "params": c.params} for c in body.calls]
    with dispatched_for(request):
        return await reg.invoke_batch(
            calls,
            parallel=body.parallel,
            stop_on_error=body.stop_on_error,
            app=request.app,
        )
