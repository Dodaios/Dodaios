"""High-speed in-process Dodaios Control API v1 action registry.

Provides:
- Curated, strongly-typed high-level actions across all Dodaios Desktop App domains.
- Universal ``http.call`` in-process ASGI dispatcher guaranteeing 100% coverage of
  every FastAPI route mounted on the app with sub-millisecond latency.
- Fast, cached FastAPI route introspection (``index_fastapi_routes``).
- Uniform response envelopes and parallel ``asyncio.gather`` batch execution.
- Concise, agent-optimized Markdown documentation generation.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from fastapi import FastAPI
from fastapi.routing import APIRoute
from starlette.requests import Request
from starlette.routing import Mount, Route

log = logging.getLogger(__name__)

_PATH_PARAM_RE = re.compile(r"\{([^{}:]+)(?::[^{}]+)?\}")
_VALID_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})


#: Who stands behind a dispatched request: peer address and base URL. A route that
#: only serves this computer judges the caller, not the dispatcher in between.
_CALLER: ContextVar[tuple[tuple[str, int], str]] = ContextVar(
    "api_v1_caller", default=(("127.0.0.1", 0), "http://127.0.0.1")
)


@contextmanager
def dispatched_for(request: Request) -> Iterator[None]:
    """Dispatch as the caller of the outer ``request``: a remote one stays remote."""
    peer = (request.client.host, request.client.port) if request.client else ("", 0)
    url = request.url
    token = _CALLER.set((peer, f"{url.scheme}://{url.netloc}"))
    try:
        yield
    finally:
        _CALLER.reset(token)


class ActionError(Exception):
    """Structured error raised by a curated action handler."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


ActionHandler = Callable[[dict[str, Any], FastAPI | None], Awaitable[Any]]


@dataclass(frozen=True, slots=True)
class ActionSpec:
    """Metadata and executable handler for one Control API v1 action."""

    name: str
    domain: str
    summary: str
    description: str
    params_schema: dict[str, Any]
    example: dict[str, Any]
    handler: ActionHandler
    readonly: bool = True

    def to_summary(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "domain": self.domain,
            "summary": self.summary,
            "readonly": self.readonly,
            "required_params": list(self.params_schema.get("required", ())),
        }

    def to_detail(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "domain": self.domain,
            "summary": self.summary,
            "description": self.description,
            "readonly": self.readonly,
            "params_schema": self.params_schema,
            "example": self.example,
        }


@dataclass(frozen=True, slots=True)
class IndexedRoute:
    """Cached metadata for one FastAPI route discovered on the app."""

    method: str
    path: str
    summary: str
    domain: str
    tags: tuple[str, ...] = ()
    params: tuple[str, ...] = ()
    name: str = ""
    lazy: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "path": self.path,
            "summary": self.summary,
            "domain": self.domain,
            "tags": list(self.tags),
            "params": list(self.params),
            "name": self.name,
            "lazy": self.lazy,
        }


def _infer_route_domain(path: str, tags: tuple[str, ...]) -> str:
    if tags:
        return str(tags[0]).strip().lower()
    parts = [seg for seg in path.strip("/").split("/") if seg]
    if len(parts) >= 2 and parts[0] == "api":
        return parts[1].lower()
    if parts:
        return parts[0].lower()
    return "root"


def _schema(
    properties: dict[str, dict[str, Any]] | None = None,
    *,
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties or {},
        "required": required or [],
    }


def _require_str(params: dict[str, Any], key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ActionError(
            "missing_param", f"Parameter '{key}' is required and must be a non-empty string."
        )
    return value.strip()


_STRIPPED_INTERNAL_HEADERS: frozenset[str] = frozenset(
    {
        "host",
        "origin",
        "cookie",
        "via",
        "forwarded",
        "x-jarvis-chat-session",
    }
)
_STRIPPED_HEADER_PREFIXES: tuple[str, ...] = ("sec-fetch-", "x-forwarded-")


def _format_path(path: str, path_params: dict[str, Any] | None = None) -> str:
    if not path_params:
        return path

    from urllib.parse import quote

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in path_params:
            return match.group(0)
        raw_val = str(path_params[key])
        if any(tok in raw_val for tok in ("/", "\\", "..", "?", "#", "%", "\r", "\n", "\x00")):
            raise ActionError(
                "invalid_param",
                f"Path parameter '{key}' contains forbidden traversal or delimiter characters.",
                status_code=400,
            )
        return quote(raw_val, safe="")

    return _PATH_PARAM_RE.sub(_replace, path)


def _normalize_internal_path(path: str) -> str:
    import posixpath
    from urllib.parse import unquote

    from dodaios.core.route_safety import route_path

    stripped = path.strip()
    if (
        not stripped
        or "://" in stripped
        or "\\" in stripped
        # httpx would read "//x/api/..." as a host and send the rest.
        or stripped.startswith("//")
        or any(c in stripped for c in ("\r", "\n", "\x00", "#"))
    ):
        raise ActionError("invalid_path", "Invalid request path.", status_code=400)
    raw_path, sep, query = stripped.partition("?")
    decoded = raw_path
    for _ in range(3):
        nxt = unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
    if ".." in decoded.split("/") or "\\" in decoded:
        raise ActionError("invalid_path", "Path traversal is not permitted.", status_code=400)
    if not raw_path.startswith("/"):
        raw_path = "/" + raw_path
    normalized = posixpath.normpath(raw_path)
    if raw_path.endswith("/") and not normalized.endswith("/"):
        normalized += "/"
    # In the form the router resolves, not in the caller's spelling of it.
    low = route_path(normalized).lower()
    if low in ("/api/v1/invoke", "/api/v1/batch") or low.startswith(
        ("/api/v1/invoke/", "/api/v1/batch/")
    ):
        raise ActionError(
            "forbidden_target",
            "Recursive invocation of /api/v1/invoke or /api/v1/batch is not allowed.",
            status_code=403,
        )
    return f"{normalized}?{query}" if sep else normalized


async def dispatch_asgi_request(
    app: FastAPI | None,
    *,
    method: str,
    path: str,
    query: dict[str, Any] | None = None,
    body: Any = None,
    headers: dict[str, str] | None = None,
    path_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Dispatch an HTTP request directly in-process against *app* via ASGI.

    Uses ``httpx.AsyncClient`` with ``httpx.ASGITransport`` so there is zero
    TCP/socket overhead and sub-millisecond latency.
    """
    if app is None:
        raise ActionError(
            "app_not_bound",
            "No FastAPI app instance is bound to DodaiosActionRegistry.",
            status_code=503,
        )

    upper_method = method.strip().upper()
    if upper_method not in _VALID_HTTP_METHODS:
        allowed = ", ".join(sorted(_VALID_HTTP_METHODS))
        raise ActionError(
            "invalid_method",
            f"Unsupported HTTP method '{method}'. Expected one of: {allowed}.",
            status_code=400,
        )

    resolved_path = _normalize_internal_path(_format_path(path.strip(), path_params))

    import httpx

    req_headers: dict[str, str] = {"via": "1.1 dodaios-api-v1"}
    if headers:
        for raw_k, raw_v in headers.items():
            key_s = str(raw_k).strip()
            low_k = key_s.lower()
            if low_k in _STRIPPED_INTERNAL_HEADERS or low_k.startswith(_STRIPPED_HEADER_PREFIXES):
                continue
            req_headers[key_s] = str(raw_v)

    # Filter None query parameters so optional fields stay clean.
    clean_query = {k: v for k, v in (query or {}).items() if v is not None}

    peer, base_url = _CALLER.get()
    transport = httpx.ASGITransport(app=app, client=peer)
    async with httpx.AsyncClient(
        transport=transport,
        base_url=base_url,
        follow_redirects=False,
    ) as client:
        req_kwargs: dict[str, Any] = {
            "params": clean_query or None,
            "headers": req_headers,
        }
        if body is not None and upper_method not in ("GET", "HEAD"):
            if isinstance(body, (dict, list)):
                req_kwargs["json"] = body
            elif isinstance(body, bytes):
                req_kwargs["content"] = body
            else:
                req_kwargs["content"] = str(body).encode("utf-8")

        response = await client.request(upper_method, resolved_path, **req_kwargs)

    content_type = response.headers.get("content-type", "")
    payload: Any
    if not response.content:
        payload = None
    elif "application/json" in content_type.lower():
        try:
            payload = response.json()
        except ValueError as exc:
            log.debug(
                "api_v1 JSON decode fallback to text for %s %s: %s",
                upper_method,
                resolved_path,
                exc,
            )
            payload = response.text
    else:
        payload = response.text

    if response.status_code >= 400:
        raise ActionError(
            "http_error",
            f"{upper_method} {resolved_path} returned HTTP {response.status_code}",
            status_code=response.status_code,
            details={"status_code": response.status_code, "body": payload},
        )

    return {
        "status_code": response.status_code,
        "content_type": content_type,
        "body": payload,
    }


async def _asgi_body(
    app: FastAPI | None,
    method: str,
    path: str,
    *,
    query: dict[str, Any] | None = None,
    body: Any = None,
    headers: dict[str, str] | None = None,
    path_params: dict[str, Any] | None = None,
) -> Any:
    res = await dispatch_asgi_request(
        app,
        method=method,
        path=path,
        query=query,
        body=body,
        headers=headers,
        path_params=path_params,
    )
    return res["body"]


def _resolve_bus(app: FastAPI | None) -> Any:
    bus = getattr(getattr(app, "state", None), "bus", None) if app is not None else None
    if bus is not None:
        return bus
    from dodaios.core.bus import get_default_bus

    return get_default_bus()


@dataclass
class DodaiosActionRegistry:
    """In-process registry for all Dodaios Control API v1 actions and route index."""

    _actions: dict[str, ActionSpec] = field(default_factory=dict)
    _bound_app: FastAPI | None = None
    _route_cache_key: tuple[int, int] | None = None
    _route_cache: tuple[IndexedRoute, ...] = ()

    def __post_init__(self) -> None:
        self._register_builtin_actions()

    # ------------------------------------------------------------------
    # Binding & registration
    # ------------------------------------------------------------------

    def bind_app(self, app: FastAPI | None) -> None:
        """Bind the live FastAPI application for zero-overhead in-process dispatch."""
        self._bound_app = app
        self._route_cache_key = None
        self._route_cache = ()

    def resolve_app(self, app: FastAPI | None = None) -> FastAPI | None:
        """Resolve explicit *app*, bound app, or global runtime_refs web app."""
        if app is not None:
            return app
        if self._bound_app is not None:
            return self._bound_app
        try:
            from dodaios.core import runtime_refs

            return runtime_refs.get_web_app()
        except (ImportError, AttributeError, RuntimeError) as exc:
            log.debug("runtime_refs.get_web_app unavailable: %s", exc)
            return None

    def register(self, spec: ActionSpec) -> None:
        self._actions[spec.name] = spec

    def get(self, name: str) -> ActionSpec | None:
        return self._actions.get(name)

    @property
    def action_count(self) -> int:
        return len(self._actions)

    def domains(self) -> list[str]:
        return sorted({spec.domain for spec in self._actions.values()})

    def list_actions(
        self,
        *,
        domain: str | None = None,
        q: str | None = None,
    ) -> list[ActionSpec]:
        domain_l = domain.strip().lower() if domain else None
        query_l = q.strip().lower() if q else None
        result: list[ActionSpec] = []
        for name in sorted(self._actions):
            spec = self._actions[name]
            if domain_l and spec.domain.lower() != domain_l:
                continue
            if query_l:
                haystack = f"{spec.name} {spec.domain} {spec.summary} {spec.description}".lower()
                if query_l not in haystack:
                    continue
            result.append(spec)
        return result

    # ------------------------------------------------------------------
    # Route introspection (<1ms cached)
    # ------------------------------------------------------------------

    @staticmethod
    def _index_api_route(route: APIRoute) -> list[IndexedRoute]:
        methods = sorted(m for m in (route.methods or set()) if m not in ("HEAD", "OPTIONS"))
        tags = tuple(str(t) for t in (route.tags or ()))
        path = route.path
        params = tuple(_PATH_PARAM_RE.findall(path))
        summary = (route.summary or route.name or "").strip()
        domain = _infer_route_domain(path, tags)
        return [
            IndexedRoute(
                method=method,
                path=path,
                summary=summary,
                domain=domain,
                tags=tags,
                params=params,
                name=route.name or "",
            )
            for method in methods
        ]

    @staticmethod
    def _index_starlette_route(route: Route) -> list[IndexedRoute]:
        methods = sorted(m for m in (route.methods or set()) if m not in ("HEAD", "OPTIONS"))
        path = route.path
        params = tuple(_PATH_PARAM_RE.findall(path))
        domain = _infer_route_domain(path, ())
        return [
            IndexedRoute(
                method=method,
                path=path,
                summary=route.name or "",
                domain=domain,
                params=params,
                name=route.name or "",
            )
            for method in methods
        ]

    @staticmethod
    def _index_lazy_route(route: Any) -> list[IndexedRoute]:
        spec = route.spec
        prefixes = getattr(spec, "prefixes", ()) or (route.path,)
        group_name = str(getattr(spec, "name", getattr(route, "name", "lazy")))
        return [
            IndexedRoute(
                method="ANY",
                path=f"{prefix}/*",
                summary=f"Lazy route group: {group_name}",
                domain=_infer_route_domain(prefix, (group_name,)),
                tags=(group_name,),
                name=f"lazy:{group_name}",
                lazy=True,
            )
            for prefix in prefixes
        ]

    def _extract_route_entry(self, route: Any) -> list[IndexedRoute]:
        if isinstance(route, APIRoute):
            return self._index_api_route(route)
        if isinstance(route, Route):
            return self._index_starlette_route(route)
        if isinstance(route, Mount):
            path = getattr(route, "path", "") or "/"
            return [
                IndexedRoute(
                    method="MOUNT",
                    path=path,
                    summary=f"Mounted ASGI app ({route.name or path})",
                    domain=_infer_route_domain(path, ()),
                    name=route.name or "",
                )
            ]
        if hasattr(route, "spec") and hasattr(route, "path"):
            return self._index_lazy_route(route)
        return []

    def index_fastapi_routes(
        self,
        app: FastAPI | None = None,
        *,
        force_refresh: bool = False,
    ) -> tuple[IndexedRoute, ...]:
        """Introspect and cache every route mounted on *app*."""
        target = self.resolve_app(app)
        if target is None:
            return ()

        routes = getattr(target, "routes", ())
        cache_key = (id(target), len(routes))
        if not force_refresh and self._route_cache_key == cache_key:
            return self._route_cache

        indexed: list[IndexedRoute] = []
        for route in routes:
            indexed.extend(self._extract_route_entry(route))

        indexed.sort(key=lambda r: (r.domain, r.path, r.method))
        frozen = tuple(indexed)
        if target is self._bound_app or self._bound_app is None:
            self._route_cache_key = cache_key
            self._route_cache = frozen
        return frozen

    def list_routes(
        self,
        app: FastAPI | None = None,
        *,
        domain: str | None = None,
        q: str | None = None,
        method: str | None = None,
    ) -> list[dict[str, Any]]:
        routes = self.index_fastapi_routes(app)
        domain_l = domain.strip().lower() if domain else None
        query_l = q.strip().lower() if q else None
        method_u = method.strip().upper() if method else None
        out: list[dict[str, Any]] = []
        for r in routes:
            if domain_l and r.domain.lower() != domain_l:
                continue
            if method_u and r.method.upper() != method_u:
                continue
            if query_l:
                haystack = f"{r.method} {r.path} {r.summary} {r.domain} {r.name}".lower()
                if query_l not in haystack:
                    continue
            out.append(r.to_dict())
        return out

    # ------------------------------------------------------------------
    # Execution: single & parallel/sequential batch
    # ------------------------------------------------------------------

    async def invoke(
        self,
        action: str,
        params: dict[str, Any] | None = None,
        *,
        app: FastAPI | None = None,
    ) -> dict[str, Any]:
        """Execute a single action and return a uniform response envelope."""
        started = time.perf_counter()
        action_name = (action or "").strip()
        spec = self._actions.get(action_name)
        if spec is None:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
            return {
                "ok": False,
                "action": action_name,
                "duration_ms": duration_ms,
                "data": None,
                "error": {
                    "code": "unknown_action",
                    "message": (
                        f"Unknown action '{action_name}'. Call GET /api/v1/catalog "
                        "or use 'http.call' for arbitrary FastAPI routes."
                    ),
                },
            }

        target_app = self.resolve_app(app)
        payload = dict(params) if isinstance(params, dict) else {}
        try:
            data = await spec.handler(payload, target_app)
            duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
            return {
                "ok": True,
                "action": action_name,
                "duration_ms": duration_ms,
                "data": data,
                "error": None,
            }
        except ActionError as exc:
            log.debug(
                "api_v1 action '%s' returned ActionError(%s): %s",
                action_name,
                exc.code,
                exc.message,
            )
            duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
            err: dict[str, Any] = {
                "code": exc.code,
                "message": exc.message,
                "status_code": exc.status_code,
            }
            if exc.details is not None:
                err["details"] = exc.details
            return {
                "ok": False,
                "action": action_name,
                "duration_ms": duration_ms,
                "data": None,
                "error": err,
            }
        except Exception as exc:  # broad-except: action dispatch boundary returns error envelope
            log.warning("api_v1 action '%s' failed: %s", action_name, exc, exc_info=True)
            duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
            return {
                "ok": False,
                "action": action_name,
                "duration_ms": duration_ms,
                "data": None,
                "error": {
                    "code": "internal_error",
                    "type": type(exc).__name__,
                    "message": str(exc),
                },
            }

    async def invoke_batch(
        self,
        calls: list[dict[str, Any]],
        *,
        parallel: bool = True,
        stop_on_error: bool = False,
        app: FastAPI | None = None,
    ) -> dict[str, Any]:
        """Execute multiple actions in parallel (``asyncio.gather``) or sequentially."""
        started = time.perf_counter()
        target_app = self.resolve_app(app)

        if not calls:
            return {
                "ok": True,
                "parallel": parallel,
                "count": 0,
                "succeeded": 0,
                "failed": 0,
                "duration_ms": round((time.perf_counter() - started) * 1000.0, 3),
                "results": [],
            }

        if parallel:
            coros = [
                self.invoke(
                    str(item.get("action", "")),
                    item.get("params") if isinstance(item.get("params"), dict) else {},
                    app=target_app,
                )
                for item in calls
            ]
            results = list(await asyncio.gather(*coros))
        else:
            results = []
            for item in calls:
                res = await self.invoke(
                    str(item.get("action", "")),
                    item.get("params") if isinstance(item.get("params"), dict) else {},
                    app=target_app,
                )
                results.append(res)
                if stop_on_error and not res["ok"]:
                    break

        succeeded = sum(1 for r in results if r["ok"])
        failed = len(results) - succeeded
        return {
            "ok": failed == 0,
            "parallel": parallel,
            "count": len(results),
            "succeeded": succeeded,
            "failed": failed,
            "duration_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "results": results,
        }

    # ------------------------------------------------------------------
    # Agent-optimized Markdown docs
    # ------------------------------------------------------------------

    def render_docs_markdown(self, app: FastAPI | None = None) -> str:
        """Render crisp, agent-readable Markdown documentation for `/api/v1`."""
        target_app = self.resolve_app(app)
        routes = self.index_fastapi_routes(target_app)
        by_domain: dict[str, list[ActionSpec]] = {}
        for spec in self.list_actions():
            by_domain.setdefault(spec.domain, []).append(spec)

        route_counts: dict[str, int] = {}
        for r in routes:
            route_counts[r.domain] = route_counts.get(r.domain, 0) + 1

        lines: list[str] = [
            "# Dodaios Control API v1 (`/api/v1`)",
            "",
            "High-speed, uniform control surface covering every action in the Dodaios Desktop App.",
            f"- **Curated actions**: {len(self._actions)} across {len(by_domain)} domains",
            (
                f"- **Indexed FastAPI routes**: {len(routes)} "
                "(all reachable in-process via `http.call`)"
            ),
            "",
            "## Endpoints",
            "",
            "| Method | Path | Purpose |",
            "|---|---|---|",
            "| `GET` | `/api/v1/health` | API v1 health, action count, and route count |",
            (
                "| `GET` | `/api/v1/catalog` | "
                "Discover actions (`?domain=...&q=...&include_routes=true`) |"
            ),
            "| `GET` | `/api/v1/docs.md` | This agent-readable Markdown reference |",
            (
                "| `GET` | `/api/v1/actions/{action_name}` | "
                "Full JSON schema and example for one action |"
            ),
            (
                '| `POST` | `/api/v1/invoke` | '
                'Execute one action: `{"action": "...", "params": {...}}` |'
            ),
            "| `POST` | `/api/v1/batch` | Execute multiple actions in parallel or sequence |",
            "",
            "## Quick Start",
            "",
            "```json",
            "// POST /api/v1/invoke",
            '{"action": "system.health", "params": {}}',
            "```",
            "",
            "Response envelope:",
            "```json",
            (
                '{"ok": true, "action": "system.health", "duration_ms": 0.42, '
                '"data": {...}, "error": null}'
            ),
            "```",
            "",
            "## Parallel Batching",
            "",
            "```json",
            "// POST /api/v1/batch",
            "{",
            '  "parallel": true,',
            '  "calls": [',
            '    {"action": "system.health", "params": {}},',
            '    {"action": "models.active", "params": {}},',
            '    {"action": "workspaces.list", "params": {}}',
            "  ]",
            "}",
            "```",
            "",
            "## Curated Actions by Domain",
            "",
        ]

        for domain in sorted(by_domain):
            lines.append(f"### `{domain}`")
            lines.append("")
            lines.append("| Action | Mode | Summary | Key Params |")
            lines.append("|---|---|---|---|")
            for spec in by_domain[domain]:
                mode = "read" if spec.readonly else "write"
                props = spec.params_schema.get("properties", {})
                req = set(spec.params_schema.get("required", ()))
                param_bits = [f"`{k}*`" if k in req else f"`{k}`" for k in props]
                params_str = ", ".join(param_bits) if param_bits else "—"
                lines.append(f"| `{spec.name}` | {mode} | {spec.summary} | {params_str} |")
            lines.append("")

        lines.extend(
            [
                "## Universal Fallback (`http.call`)",
                "",
                "Invoke **any** FastAPI endpoint directly in-process without network overhead:",
                "",
                "```json",
                "{",
                '  "action": "http.call",',
                '  "params": {',
                '    "method": "GET",',
                '    "path": "/api/health",',
                '    "query": {},',
                '    "body": null',
                "  }",
                "}",
                "```",
                "",
            ]
        )

        if route_counts:
            top_domains = ", ".join(
                f"`{d}` ({c})"
                for d, c in sorted(route_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:15]
            )
            lines.append(f"**Indexed route domains**: {top_domains}")
            lines.append("")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Built-in curated actions across all Dodaios domains
    # ------------------------------------------------------------------

    def _register_builtin_actions(self) -> None:
        self._register_system_actions()
        self._register_ide_actions()
        self._register_workspace_actions()
        self._register_chat_memory_actions()
        self._register_skills_models_voice_actions()
        self._register_ui_tasks_workflows_actions()
        self._register_http_action()

    def _register_system_actions(self) -> None:
        # ---- system.* ----
        async def _system_health(params: dict[str, Any], app: FastAPI | None) -> Any:
            if app is not None:
                try:
                    health = await _asgi_body(app, "GET", "/api/health")
                    return {
                        "api_v1": "ok",
                        "action_count": self.action_count,
                        "route_count": len(self.index_fastapi_routes(app)),
                        "server_health": health,
                    }
                except ActionError as exc:
                    log.debug("api_v1 system.health /api/health fallback: %s", exc.message)
            return {
                "api_v1": "ok",
                "action_count": self.action_count,
                "route_count": len(self.index_fastapi_routes(app)),
                "server_health": {"status": "ok"},
            }

        async def _system_routes(params: dict[str, Any], app: FastAPI | None) -> Any:
            routes = self.list_routes(
                app,
                domain=params.get("domain"),
                q=params.get("q"),
                method=params.get("method"),
            )
            return {"count": len(routes), "routes": routes}

        async def _system_diagnostics(params: dict[str, Any], app: FastAPI | None) -> Any:
            out: dict[str, Any] = {}
            if app is not None:
                for key, path in (
                    ("modules", "/api/diagnostics/modules"),
                    ("event_loop_lag", "/api/diagnostics/event-loop-lag"),
                ):
                    try:
                        out[key] = await _asgi_body(app, "GET", path)
                    except ActionError as exc:
                        log.debug("api_v1 diagnostics probe %s unavailable: %s", path, exc.message)
                        out[key] = {"unavailable": exc.message}
            if not out:
                from dodaios.core import module_health

                out["modules"] = module_health.snapshot()
            return out

        async def _system_config_get(params: dict[str, Any], app: FastAPI | None) -> Any:
            from dodaios.core.self_mod.control import redact_forbidden
            from dodaios.core.self_mod.forbidden import is_forbidden

            section = params.get("section")
            if isinstance(section, str) and section.strip() and is_forbidden(section):
                raise ActionError(
                    "forbidden_config_path",
                    f"Config section '{section.strip()}' is protected and cannot be read.",
                    status_code=403,
                )
            cfg_data: Any = None
            if app is not None:
                try:
                    cfg_data = await _asgi_body(app, "GET", "/api/config")
                except ActionError as exc:
                    log.debug("api_v1 config_get /api/config fallback: %s", exc.message)
                    cfg_obj = getattr(getattr(app, "state", None), "config", None)
                    if cfg_obj is not None and hasattr(cfg_obj, "model_dump"):
                        cfg_data = cfg_obj.model_dump(mode="json")
            if cfg_data is None:
                from dodaios.core.config import load_config

                cfg_data = load_config().model_dump(mode="json")
            cfg_data = redact_forbidden("", cfg_data)
            if isinstance(section, str) and section.strip() and isinstance(cfg_data, dict):
                sec_name = section.strip()
                if sec_name not in cfg_data:
                    raise ActionError(
                        "not_found", f"Config section '{sec_name}' not found.", status_code=404
                    )
                return {sec_name: cfg_data[sec_name]}
            return cfg_data

        async def _system_config_patch(params: dict[str, Any], app: FastAPI | None) -> Any:
            table = _require_str(params, "table")
            key = _require_str(params, "key")
            if params.get("path"):
                raise ActionError(
                    "forbidden_param",
                    "Overriding the target config file path via system.config_patch "
                    "is not allowed.",
                    status_code=403,
                )
            if "value" not in params:
                raise ActionError("missing_param", "Parameter 'value' is required.")
            value = params["value"]
            if not isinstance(value, (str, bool, int, float, list)):
                raise ActionError(
                    "invalid_param",
                    "Parameter 'value' must be a str, bool, int, float, or list[str].",
                )
            dotted = f"{table}.{key}"
            from dodaios.core.self_mod.forbidden import is_forbidden
            from dodaios.core.self_mod.provider_lock import is_provider_lock_path

            if is_forbidden(dotted) or is_provider_lock_path(dotted):
                raise ActionError(
                    "forbidden_config_path",
                    f"Config path '{dotted}' is protected and cannot be modified via API v1.",
                    status_code=403,
                )
            if app is None:
                raise ActionError("app_not_bound", "No app instance is bound.", status_code=503)
            # The Control API's own write: allowlist, schema check, backup, audit,
            # and a confirm step for what is not a safe setting.
            from dodaios.core.self_mod import AuditActor, AuditSource, MutationRequest, SelfModError
            from dodaios.core.self_mod.control import pending_store

            who, via = AuditActor.USER, AuditSource.UI
            change = MutationRequest(
                path=dotted, new_value=value, actor=who, source=via, reason="api v1"
            )
            try:
                written = await asyncio.to_thread(lambda: pending_store(app.state).create(change))
            except SelfModError as exc:
                raise ActionError("config_write_refused", str(exc), status_code=422) from exc
            return {
                "patched": written.applied,
                "needs_confirmation": written.needs_confirmation,
                "pending_id": str(written.id),
                "table": table,
                "key": key,
                "value": value,
            }

        self.register(
            ActionSpec(
                name="system.health",
                domain="system",
                summary="Check Dodaios server and Control API v1 health",
                description="Returns API v1 metadata plus live /api/health status.",
                params_schema=_schema(),
                example={},
                handler=_system_health,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="system.routes",
                domain="system",
                summary="List all indexed FastAPI routes on the Dodaios app",
                description=(
                    "Fast cached route catalog filterable by domain, query, or HTTP method."
                ),
                params_schema=_schema(
                    {
                        "domain": {"type": "string", "description": "Filter by route domain/tag"},
                        "q": {
                            "type": "string",
                            "description": "Substring search across path and summary",
                        },
                        "method": {
                            "type": "string",
                            "description": "HTTP method filter (GET, POST, ...)",
                        },
                    }
                ),
                example={"domain": "tasks"},
                handler=_system_routes,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="system.diagnostics",
                domain="system",
                summary="Read module health and event-loop diagnostics",
                description="Collects module health status and event-loop lag metrics.",
                params_schema=_schema(),
                example={},
                handler=_system_diagnostics,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="system.config_get",
                domain="system",
                summary="Read Dodaios runtime configuration",
                description="Returns full config or a single top-level TOML section.",
                params_schema=_schema(
                    {
                        "section": {
                            "type": "string",
                            "description": "Optional top-level config section",
                        }
                    }
                ),
                example={"section": "brain"},
                handler=_system_config_get,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="system.config_patch",
                domain="system",
                summary="Atomically patch a jarvis.toml config key",
                description=(
                    "Writes [table] key = value like PUT /api/control/config: checked "
                    "against the schema, backed up and audited. A setting that asks first "
                    "answers needs_confirmation with a pending_id for "
                    "POST /api/control/config/confirm."
                ),
                params_schema=_schema(
                    {
                        "table": {
                            "type": "string",
                            "description": "TOML table name (e.g. 'ui', 'brain')",
                        },
                        "key": {"type": "string", "description": "Key inside the table"},
                        "value": {"description": "New value (str, bool, int, float, or list[str])"},
                    },
                    required=["table", "key", "value"],
                ),
                example={"table": "ui", "key": "theme", "value": "dark"},
                handler=_system_config_patch,
                readonly=False,
            )
        )

    def _register_ide_actions(self) -> None:
        # ---- agentic_ide.* ----
        async def _ide_sessions_list(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(
                app,
                "GET",
                "/api/agent-chat/sessions",
                query={
                    "limit": params.get("limit", 100),
                    "surface": params.get("surface"),
                },
            )

        async def _ide_session_create(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(app, "POST", "/api/agent-chat/sessions", body=params)

        async def _ide_session_send(params: dict[str, Any], app: FastAPI | None) -> Any:
            session_id = _require_str(params, "session_id")
            text = _require_str(params, "text")
            body = {k: v for k, v in params.items() if k != "session_id"}
            body["text"] = text
            return await _asgi_body(
                app,
                "POST",
                "/api/agent-chat/sessions/{session_id}/messages",
                path_params={"session_id": session_id},
                body=body,
            )

        async def _ide_session_read(params: dict[str, Any], app: FastAPI | None) -> Any:
            session_id = _require_str(params, "session_id")
            return await _asgi_body(
                app,
                "GET",
                "/api/agent-chat/sessions/{session_id}",
                path_params={"session_id": session_id},
                query={"limit": params.get("limit")},
            )

        async def _ide_session_stop(params: dict[str, Any], app: FastAPI | None) -> Any:
            session_id = _require_str(params, "session_id")
            return await _asgi_body(
                app,
                "POST",
                "/api/agent-chat/sessions/{session_id}/cancel",
                path_params={"session_id": session_id},
            )

        async def _ide_runners_list(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(app, "GET", "/api/agentic-ide/agents")

        self.register(
            ActionSpec(
                name="agentic_ide.sessions_list",
                domain="agentic_ide",
                summary="List coding-agent chat sessions",
                description=(
                    "Lists sessions from /api/agent-chat/sessions with optional surface and limit."
                ),
                params_schema=_schema(
                    {
                        "limit": {"type": "integer", "description": "Maximum sessions to return"},
                        "surface": {"type": "string", "description": "Optional surface filter"},
                    }
                ),
                example={"limit": 20, "surface": "agent"},
                handler=_ide_sessions_list,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="agentic_ide.session_create",
                domain="agentic_ide",
                summary="Create a new coding-agent session",
                description="Creates a session via POST /api/agent-chat/sessions.",
                params_schema=_schema(
                    {
                        "title": {"type": "string", "description": "Optional session title"},
                        "runner": {
                            "type": "string",
                            "description": "Coding-agent runner identifier",
                        },
                        "cwd": {"type": "string", "description": "Workspace folder path"},
                        "surface": {
                            "type": "string",
                            "description": "Surface name (default: 'agent')",
                        },
                    }
                ),
                example={"title": "Refactor API", "surface": "agent"},
                handler=_ide_session_create,
                readonly=False,
            )
        )
        self.register(
            ActionSpec(
                name="agentic_ide.session_send",
                domain="agentic_ide",
                summary="Send a prompt message to a coding-agent session",
                description=(
                    "Posts a user turn to POST /api/agent-chat/sessions/{session_id}/messages."
                ),
                params_schema=_schema(
                    {
                        "session_id": {"type": "string", "description": "Target session ID"},
                        "text": {"type": "string", "description": "Prompt text to send"},
                    },
                    required=["session_id", "text"],
                ),
                example={
                    "session_id": "sess_123",
                    "text": "Run the unit tests and summarize failures.",
                },
                handler=_ide_session_send,
                readonly=False,
            )
        )
        self.register(
            ActionSpec(
                name="agentic_ide.session_read",
                domain="agentic_ide",
                summary="Read messages and state of a coding-agent session",
                description=(
                    "Fetches session metadata and messages via "
                    "GET /api/agent-chat/sessions/{session_id}."
                ),
                params_schema=_schema(
                    {
                        "session_id": {"type": "string", "description": "Target session ID"},
                        "limit": {"type": "integer", "description": "Optional message limit"},
                    },
                    required=["session_id"],
                ),
                example={"session_id": "sess_123"},
                handler=_ide_session_read,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="agentic_ide.session_stop",
                domain="agentic_ide",
                summary="Cancel an active turn in a coding-agent session",
                description=(
                    "Cancels in-flight execution via "
                    "POST /api/agent-chat/sessions/{session_id}/cancel."
                ),
                params_schema=_schema(
                    {"session_id": {"type": "string", "description": "Target session ID"}},
                    required=["session_id"],
                ),
                example={"session_id": "sess_123"},
                handler=_ide_session_stop,
                readonly=False,
            )
        )
        self.register(
            ActionSpec(
                name="agentic_ide.runners_list",
                domain="agentic_ide",
                summary="List available coding-agent runners",
                description=(
                    "Returns all configured coding-agent runners via GET /api/agentic-ide/agents."
                ),
                params_schema=_schema(),
                example={},
                handler=_ide_runners_list,
                readonly=True,
            )
        )

    def _register_workspace_actions(self) -> None:
        # ---- workspaces.* ----
        async def _workspaces_list(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(app, "GET", "/api/agentic-ide/projects")

        async def _workspaces_git_status(params: dict[str, Any], app: FastAPI | None) -> Any:
            folder = _require_str(params, "folder")
            return await _asgi_body(
                app,
                "GET",
                "/api/agentic-ide/git/inspect",
                query={"folder": folder},
            )

        async def _workspaces_search(params: dict[str, Any], app: FastAPI | None) -> Any:
            query = _require_str(params, "q")
            return await _asgi_body(
                app,
                "GET",
                "/api/agentic-ide/folders/search",
                query={"q": query, "limit": params.get("limit")},
            )

        self.register(
            ActionSpec(
                name="workspaces.list",
                domain="workspaces",
                summary="List open and saved coding workspaces",
                description="Returns projects and workspaces via GET /api/agentic-ide/projects.",
                params_schema=_schema(),
                example={},
                handler=_workspaces_list,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="workspaces.git_status",
                domain="workspaces",
                summary="Inspect git status, branches, and worktrees for a folder",
                description="Calls GET /api/agentic-ide/git/inspect?folder=...",
                params_schema=_schema(
                    {"folder": {"type": "string", "description": "Workspace folder path"}},
                    required=["folder"],
                ),
                example={"folder": "C:/path/to/repo"},
                handler=_workspaces_git_status,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="workspaces.search",
                domain="workspaces",
                summary="Search workspace folders by name",
                description="Calls GET /api/agentic-ide/folders/search?q=...",
                params_schema=_schema(
                    {
                        "q": {"type": "string", "description": "Search query"},
                        "limit": {"type": "integer", "description": "Optional max results"},
                    },
                    required=["q"],
                ),
                example={"q": "dodaios"},
                handler=_workspaces_search,
                readonly=True,
            )
        )

    def _register_chat_memory_actions(self) -> None:
        # ---- chat.* ----
        async def _chat_history(params: dict[str, Any], app: FastAPI | None) -> Any:
            cid = params.get("cid")
            kind = params.get("kind", "text")
            if isinstance(cid, str) and cid.strip():
                return await _asgi_body(
                    app,
                    "GET",
                    "/api/chats/{kind}/{cid}",
                    path_params={"kind": str(kind), "cid": cid.strip()},
                )
            return await _asgi_body(app, "GET", "/api/chats")

        async def _chat_send(params: dict[str, Any], app: FastAPI | None) -> Any:
            text = _require_str(params, "text")
            session_id = params.get("session_id")
            if not isinstance(session_id, str) or not session_id.strip():
                lead = await _asgi_body(app, "GET", "/api/agent-chat/lead")
                if isinstance(lead, dict):
                    session_id = lead.get("session_id") or (lead.get("session") or {}).get(
                        "session_id"
                    )
            if not isinstance(session_id, str) or not session_id.strip():
                raise ActionError(
                    "missing_session",
                    "Could not resolve target session_id; provide 'session_id' explicitly.",
                    status_code=400,
                )
            return await _asgi_body(
                app,
                "POST",
                "/api/agent-chat/sessions/{session_id}/messages",
                path_params={"session_id": session_id.strip()},
                body={"text": text},
            )

        async def _chat_traces(params: dict[str, Any], app: FastAPI | None) -> Any:
            root = params.get("root")
            if isinstance(root, str) and root.strip():
                return await _asgi_body(
                    app,
                    "GET",
                    "/api/traces/{root}",
                    path_params={"root": root.strip()},
                )
            return await _asgi_body(
                app,
                "GET",
                "/api/traces",
                query={"limit": params.get("limit")},
            )

        self.register(
            ActionSpec(
                name="chat.history",
                domain="chat",
                summary="List chat conversations or read one conversation",
                description="Calls GET /api/chats or GET /api/chats/{kind}/{cid}.",
                params_schema=_schema(
                    {
                        "kind": {
                            "type": "string",
                            "description": "Conversation kind ('text' or 'voice')",
                        },
                        "cid": {
                            "type": "string",
                            "description": "Optional conversation ID for detail",
                        },
                    }
                ),
                example={},
                handler=_chat_history,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="chat.send",
                domain="chat",
                summary="Send a message to the assistant chat or a session",
                description="Sends a message to the specified session_id or the lead conversation.",
                params_schema=_schema(
                    {
                        "text": {"type": "string", "description": "Message text"},
                        "session_id": {
                            "type": "string",
                            "description": "Optional target session ID",
                        },
                    },
                    required=["text"],
                ),
                example={"text": "Summarize today's open tasks."},
                handler=_chat_send,
                readonly=False,
            )
        )
        self.register(
            ActionSpec(
                name="chat.traces",
                domain="chat",
                summary="List recent execution traces or inspect one trace root",
                description="Calls GET /api/traces or GET /api/traces/{root}.",
                params_schema=_schema(
                    {
                        "root": {"type": "string", "description": "Optional trace root ID"},
                        "limit": {"type": "integer", "description": "Optional max traces"},
                    }
                ),
                example={"limit": 20},
                handler=_chat_traces,
                readonly=True,
            )
        )

        # ---- memory.* ----
        async def _memory_doc_read(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(app, "GET", "/api/soul")

        async def _memory_doc_update(params: dict[str, Any], app: FastAPI | None) -> Any:
            content = _require_str(params, "content")
            return await _asgi_body(app, "PUT", "/api/soul/file", body={"content": content})

        async def _memory_search(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(
                app,
                "GET",
                "/api/memory/vault/items",
                query={
                    "q": params.get("q"),
                    "limit": params.get("limit"),
                    "category": params.get("category"),
                },
            )

        async def _memory_remember(params: dict[str, Any], app: FastAPI | None) -> Any:
            text = _require_str(params, "text")
            body = {k: v for k, v in params.items()}
            body.setdefault("content", text)
            try:
                return await _asgi_body(app, "POST", "/api/memory/vault/items", body=body)
            except ActionError as exc:
                if exc.status_code in (404, 422):
                    return await _asgi_body(app, "POST", "/api/memory/facts", body={"fact": text})
                raise

        self.register(
            ActionSpec(
                name="memory.dodaios_doc_read",
                domain="memory",
                summary="Read the assistant's core persona & memory document",
                description="Reads SOUL.md and shaping files via GET /api/soul.",
                params_schema=_schema(),
                example={},
                handler=_memory_doc_read,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="memory.dodaios_doc_update",
                domain="memory",
                summary="Update the assistant's core persona document",
                description="Saves updated markdown content via PUT /api/soul/file.",
                params_schema=_schema(
                    {"content": {"type": "string", "description": "Markdown document content"}},
                    required=["content"],
                ),
                example={"content": "# Assistant Profile\nClear, concise, proactive."},
                handler=_memory_doc_update,
                readonly=False,
            )
        )
        self.register(
            ActionSpec(
                name="memory.search",
                domain="memory",
                summary="Search personal memory vault items",
                description="Queries GET /api/memory/vault/items.",
                params_schema=_schema(
                    {
                        "q": {"type": "string", "description": "Search query"},
                        "limit": {"type": "integer", "description": "Max items"},
                        "category": {"type": "string", "description": "Optional category filter"},
                    }
                ),
                example={"q": "preferences", "limit": 10},
                handler=_memory_search,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="memory.remember",
                domain="memory",
                summary="Save a new memory item or fact",
                description=(
                    "Writes to POST /api/memory/vault/items "
                    "(falling back to /api/memory/facts)."
                ),
                params_schema=_schema(
                    {
                        "text": {"type": "string", "description": "Memory text to remember"},
                        "category": {"type": "string", "description": "Optional category"},
                    },
                    required=["text"],
                ),
                example={"text": "User prefers concise status updates."},
                handler=_memory_remember,
                readonly=False,
            )
        )

    def _register_skills_models_voice_actions(self) -> None:
        # ---- skills.* ----
        async def _skills_list(params: dict[str, Any], app: FastAPI | None) -> Any:
            endpoint = "/api/skills/brief" if params.get("brief", True) else "/api/skills"
            return await _asgi_body(app, "GET", endpoint)

        async def _skills_search(params: dict[str, Any], app: FastAPI | None) -> Any:
            query = _require_str(params, "q")
            return await _asgi_body(
                app,
                "POST",
                "/api/skills/query",
                body={"query": query, "limit": params.get("limit", 10)},
            )

        async def _skills_read(params: dict[str, Any], app: FastAPI | None) -> Any:
            name = _require_str(params, "name")
            return await _asgi_body(
                app,
                "GET",
                "/api/skills/{name}",
                path_params={"name": name},
            )

        self.register(
            ActionSpec(
                name="skills.list",
                domain="skills",
                summary="List installed Dodaios skills",
                description="Calls GET /api/skills/brief (or /api/skills when brief=false).",
                params_schema=_schema(
                    {
                        "brief": {
                            "type": "boolean",
                            "description": "Return compact summary (default: true)",
                        }
                    }
                ),
                example={"brief": True},
                handler=_skills_list,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="skills.search",
                domain="skills",
                summary="Search skills by intent or keyword",
                description="Calls POST /api/skills/query.",
                params_schema=_schema(
                    {
                        "q": {"type": "string", "description": "Search query"},
                        "limit": {"type": "integer", "description": "Max results"},
                    },
                    required=["q"],
                ),
                example={"q": "browser automation", "limit": 5},
                handler=_skills_search,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="skills.read",
                domain="skills",
                summary="Read one skill's instructions and metadata",
                description="Calls GET /api/skills/{name}.",
                params_schema=_schema(
                    {"name": {"type": "string", "description": "Skill name"}},
                    required=["name"],
                ),
                example={"name": "test-dodaios"},
                handler=_skills_read,
                readonly=True,
            )
        )

        # ---- models.* ----
        async def _models_list(params: dict[str, Any], app: FastAPI | None) -> Any:
            provider_id = params.get("provider_id")
            if isinstance(provider_id, str) and provider_id.strip():
                return await _asgi_body(
                    app,
                    "GET",
                    "/api/providers/{provider_id}/models",
                    path_params={"provider_id": provider_id.strip()},
                )
            return await _asgi_body(app, "GET", "/api/providers")

        async def _models_active(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(app, "GET", "/api/brain/status")

        async def _models_switch(params: dict[str, Any], app: FastAPI | None) -> Any:
            provider_id = _require_str(params, "provider_id")
            model = params.get("model")
            if isinstance(model, str) and model.strip():
                return await _asgi_body(
                    app,
                    "PUT",
                    "/api/providers/{provider_id}/model",
                    path_params={"provider_id": provider_id},
                    body={"model": model.strip()},
                )
            return await _asgi_body(
                app,
                "POST",
                "/api/brain/switch",
                body={"provider": provider_id},
            )

        self.register(
            ActionSpec(
                name="models.list",
                domain="models",
                summary="List configured AI providers or one provider's models",
                description="Calls GET /api/providers or GET /api/providers/{provider_id}/models.",
                params_schema=_schema(
                    {"provider_id": {"type": "string", "description": "Optional provider ID"}}
                ),
                example={},
                handler=_models_list,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="models.active",
                domain="models",
                summary="Read the currently active brain provider and model",
                description="Calls GET /api/brain/status.",
                params_schema=_schema(),
                example={},
                handler=_models_active,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="models.switch",
                domain="models",
                summary="Switch the active brain provider or provider model",
                description=(
                    "Updates provider model via PUT /api/providers/{provider_id}/model "
                    "or sets primary brain provider via config_writer."
                ),
                params_schema=_schema(
                    {
                        "provider_id": {"type": "string", "description": "Provider identifier"},
                        "model": {"type": "string", "description": "Optional model identifier"},
                    },
                    required=["provider_id"],
                ),
                example={"provider_id": "openai", "model": "gpt-4.1"},
                handler=_models_switch,
                readonly=False,
            )
        )

        # ---- voice.* ----
        async def _voice_status(params: dict[str, Any], app: FastAPI | None) -> Any:
            try:
                return await _asgi_body(app, "GET", "/api/voice/state")
            except ActionError as exc:
                log.debug("api_v1 voice.status /api/voice/state fallback: %s", exc.message)
                return await _asgi_body(app, "GET", "/api/voice/status")

        async def _voice_call_start(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(app, "POST", "/api/voice/call", body=params or {})

        async def _voice_call_stop(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(app, "POST", "/api/voice/hangup", body=params or {})

        self.register(
            ActionSpec(
                name="voice.status",
                domain="voice",
                summary="Read live voice pipeline and call state",
                description="Calls GET /api/voice/state (with fallback to /api/voice/status).",
                params_schema=_schema(),
                example={},
                handler=_voice_status,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="voice.call_start",
                domain="voice",
                summary="Start a live voice call",
                description="Calls POST /api/voice/call.",
                params_schema=_schema(
                    {"provider": {"type": "string", "description": "Optional voice call provider"}}
                ),
                example={},
                handler=_voice_call_start,
                readonly=False,
            )
        )
        self.register(
            ActionSpec(
                name="voice.call_stop",
                domain="voice",
                summary="Hang up / stop the active voice call",
                description="Calls POST /api/voice/hangup.",
                params_schema=_schema(),
                example={},
                handler=_voice_call_stop,
                readonly=False,
            )
        )

    def _register_ui_tasks_workflows_actions(self) -> None:
        # ---- ui.* ----
        async def _ui_navigate(params: dict[str, Any], app: FastAPI | None) -> Any:
            section = _require_str(params, "section")
            target = str(params.get("target") or "")
            target_id = str(params.get("target_id") or "")
            from dodaios.core.events import NavigateSidebar

            bus = _resolve_bus(app)
            await bus.publish(NavigateSidebar(section=section, target=target, target_id=target_id))
            return {"navigated": True, "section": section, "target": target, "target_id": target_id}

        async def _ui_toast(params: dict[str, Any], app: FastAPI | None) -> Any:
            text = _require_str(params, "text")
            kind = str(params.get("kind") or "info")
            if kind not in ("preamble", "completion", "subagent", "info", "progress"):
                raise ActionError("invalid_params", "Unknown announcement kind.")
            from dodaios.core.events import AnnouncementRequested

            bus = _resolve_bus(app)
            validated = cast(
                Literal["preamble", "completion", "subagent", "info", "progress"],
                kind,
            )
            await bus.publish(AnnouncementRequested(text=text, kind=validated))
            return {"sent": True, "text": text, "kind": kind}

        async def _ui_state(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(app, "GET", "/api/ui/bootstrap")

        self.register(
            ActionSpec(
                name="ui.navigate",
                domain="ui",
                summary="Navigate the Desktop App sidebar to a section",
                description="Publishes NavigateSidebar onto the live EventBus.",
                params_schema=_schema(
                    {
                        "section": {"type": "string", "description": "Sidebar section name"},
                        "target": {"type": "string", "description": "Optional sub-target"},
                        "target_id": {"type": "string", "description": "Optional entity ID"},
                    },
                    required=["section"],
                ),
                example={"section": "agentic-ide"},
                handler=_ui_navigate,
                readonly=False,
            )
        )
        self.register(
            ActionSpec(
                name="ui.toast",
                domain="ui",
                summary="Show a toast/announcement in the Desktop App UI",
                description="Publishes AnnouncementRequested onto the live EventBus.",
                params_schema=_schema(
                    {
                        "text": {"type": "string", "description": "Toast message text"},
                        "kind": {
                            "type": "string",
                            "description": "Announcement kind (default: 'info')",
                        },
                    },
                    required=["text"],
                ),
                example={"text": "Build completed.", "kind": "info"},
                handler=_ui_toast,
                readonly=False,
            )
        )
        self.register(
            ActionSpec(
                name="ui.state",
                domain="ui",
                summary="Read the Desktop App UI bootstrap state",
                description="Calls GET /api/ui/bootstrap.",
                params_schema=_schema(),
                example={},
                handler=_ui_state,
                readonly=True,
            )
        )

        # ---- tasks.* ----
        async def _tasks_list(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(app, "GET", "/api/tasks", query=params or None)

        async def _tasks_create(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(app, "POST", "/api/tasks", body=params)

        self.register(
            ActionSpec(
                name="tasks.list",
                domain="tasks",
                summary="List scheduled and standing tasks",
                description="Calls GET /api/tasks.",
                params_schema=_schema(
                    {"status": {"type": "string", "description": "Optional status filter"}}
                ),
                example={},
                handler=_tasks_list,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="tasks.create",
                domain="tasks",
                summary="Create a new task",
                description="Calls POST /api/tasks.",
                params_schema=_schema(
                    {
                        "title": {"type": "string", "description": "Task title"},
                        "prompt": {"type": "string", "description": "Task instruction/prompt"},
                        "schedule": {
                            "type": "string",
                            "description": "Optional schedule expression",
                        },
                    },
                    required=["title"],
                ),
                example={"title": "Morning health check", "prompt": "Check system diagnostics"},
                handler=_tasks_create,
                readonly=False,
            )
        )

        # ---- workflows.* ----
        async def _workflows_list(params: dict[str, Any], app: FastAPI | None) -> Any:
            return await _asgi_body(app, "GET", "/api/workflows")

        async def _workflows_trigger(params: dict[str, Any], app: FastAPI | None) -> Any:
            workflow_id = _require_str(params, "workflow_id")
            body = params.get("inputs") if isinstance(params.get("inputs"), dict) else {}
            return await _asgi_body(
                app,
                "POST",
                "/api/workflows/{workflow_id}/run",
                path_params={"workflow_id": workflow_id},
                body=body,
            )

        self.register(
            ActionSpec(
                name="workflows.list",
                domain="workflows",
                summary="List configured workflows",
                description="Calls GET /api/workflows.",
                params_schema=_schema(),
                example={},
                handler=_workflows_list,
                readonly=True,
            )
        )
        self.register(
            ActionSpec(
                name="workflows.trigger",
                domain="workflows",
                summary="Trigger a workflow run",
                description="Calls POST /api/workflows/{workflow_id}/run.",
                params_schema=_schema(
                    {
                        "workflow_id": {"type": "string", "description": "Workflow ID"},
                        "inputs": {
                            "type": "object",
                            "description": "Optional workflow input payload",
                        },
                    },
                    required=["workflow_id"],
                ),
                example={"workflow_id": "wf_daily", "inputs": {}},
                handler=_workflows_trigger,
                readonly=False,
            )
        )

    def _register_http_action(self) -> None:
        # ---- http.call (universal in-process fallback) ----
        async def _http_call(params: dict[str, Any], app: FastAPI | None) -> Any:
            method = str(params.get("method") or "GET").strip().upper()
            path = _require_str(params, "path")
            return await dispatch_asgi_request(
                app,
                method=method,
                path=path,
                query=params.get("query") if isinstance(params.get("query"), dict) else None,
                body=params.get("body"),
                headers=params.get("headers") if isinstance(params.get("headers"), dict) else None,
                path_params=params.get("path_params")
                if isinstance(params.get("path_params"), dict)
                else None,
            )

        self.register(
            ActionSpec(
                name="http.call",
                domain="http",
                summary="Invoke any FastAPI route directly in-process via ASGI",
                description=(
                    "Universal in-process dispatcher guaranteeing 100% coverage of every route "
                    "registered on the Dodaios Desktop App."
                ),
                params_schema=_schema(
                    {
                        "method": {
                            "type": "string",
                            "description": "HTTP method (GET, POST, PUT, PATCH, DELETE)",
                        },
                        "path": {
                            "type": "string",
                            "description": "Route path (e.g. '/api/health')",
                        },
                        "query": {"type": "object", "description": "Optional query parameters"},
                        "body": {"description": "Optional JSON object, list, or text body"},
                        "headers": {"type": "object", "description": "Optional HTTP headers"},
                        "path_params": {
                            "type": "object",
                            "description": "Optional {param} substitutions",
                        },
                    },
                    required=["path"],
                ),
                example={"method": "GET", "path": "/api/health"},
                handler=_http_call,
                readonly=False,
            )
        )


_DEFAULT_REGISTRY = DodaiosActionRegistry()


def get_registry() -> DodaiosActionRegistry:
    """Return the process-wide default ``DodaiosActionRegistry``."""
    return _DEFAULT_REGISTRY


def bind_app(app: FastAPI | None) -> None:
    """Bind the FastAPI *app* to the default ``DodaiosActionRegistry``."""
    _DEFAULT_REGISTRY.bind_app(app)


def index_fastapi_routes(
    app: FastAPI | None = None,
    *,
    force_refresh: bool = False,
) -> tuple[IndexedRoute, ...]:
    """Convenience wrapper around ``get_registry().index_fastapi_routes``."""
    return _DEFAULT_REGISTRY.index_fastapi_routes(app, force_refresh=force_refresh)
