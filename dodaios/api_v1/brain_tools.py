"""Direct in-process Brain tools for Dodaios Control API v1.

Zero HTTP/MCP overhead: every call executes directly against
``DodaiosActionRegistry`` in the same Python process.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from .registry import get_registry

DODAIOS_API_TOOL_NAMES: tuple[str, ...] = (
    "dodaios_api",
    "dodaios_api_batch",
    "dodaios_api_catalog",
)


async def dodaios_api(
    action: str,
    params: dict[str, Any] | None = None,
    *,
    app: FastAPI | None = None,
) -> dict[str, Any]:
    """Execute one Dodaios Control API v1 action directly in-process."""
    return await get_registry().invoke(action, params or {}, app=app)


async def dodaios_api_batch(
    calls: list[dict[str, Any]],
    *,
    parallel: bool = True,
    stop_on_error: bool = False,
    app: FastAPI | None = None,
) -> dict[str, Any]:
    """Execute multiple Dodaios Control API v1 actions in parallel or sequence."""
    return await get_registry().invoke_batch(
        calls,
        parallel=parallel,
        stop_on_error=stop_on_error,
        app=app,
    )


async def dodaios_api_catalog(
    *,
    domain: str | None = None,
    q: str | None = None,
    include_routes: bool = False,
    action_name: str | None = None,
    app: FastAPI | None = None,
) -> dict[str, Any]:
    """Discover curated Dodaios actions, one action's schema, or indexed app routes."""
    reg = get_registry()
    if action_name:
        spec = reg.get(action_name.strip())
        if spec is None:
            return {
                "ok": False,
                "error": {
                    "code": "unknown_action",
                    "message": f"Unknown action '{action_name}'.",
                },
            }
        return {"ok": True, "action": spec.to_detail()}

    actions = [spec.to_summary() for spec in reg.list_actions(domain=domain, q=q)]
    result: dict[str, Any] = {
        "ok": True,
        "domains": reg.domains(),
        "action_count": len(actions),
        "actions": actions,
    }
    if include_routes:
        routes = reg.list_routes(app, domain=domain, q=q)
        result["route_count"] = len(routes)
        result["routes"] = routes
    return result


def get_dodaios_api_tool_specs() -> list[dict[str, Any]]:
    """Return JSON-Schema tool definitions ready for Brain tool registration."""
    return [
        {
            "name": "dodaios_api",
            "description": (
                "Execute any Dodaios Desktop App action directly in-process with sub-millisecond "
                "latency. Supports curated actions across system, agentic_ide, workspaces, chat, "
                "memory, skills, models, voice, ui, tasks, workflows, plus universal 'http.call' "
                "for every FastAPI route on the app."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": (
                            "Action name (e.g. 'system.health', 'ui.navigate', 'http.call')."
                        ),
                    },
                    "params": {
                        "type": "object",
                        "description": "Action parameters matching the action's schema.",
                        "default": {},
                    },
                },
                "required": ["action"],
            },
        },
        {
            "name": "dodaios_api_batch",
            "description": (
                "Execute multiple Dodaios Control API v1 actions in one call. Runs concurrently "
                "with asyncio.gather when parallel=true (default) for ultra-fast multi-read or "
                "multi-step control."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "calls": {
                        "type": "array",
                        "description": "List of {action, params} objects to execute.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string"},
                                "params": {"type": "object", "default": {}},
                            },
                            "required": ["action"],
                        },
                    },
                    "parallel": {
                        "type": "boolean",
                        "description": "Execute concurrently when true, sequentially when false.",
                        "default": True,
                    },
                    "stop_on_error": {
                        "type": "boolean",
                        "description": "Stop on first failure when parallel=false.",
                        "default": False,
                    },
                },
                "required": ["calls"],
            },
        },
        {
            "name": "dodaios_api_catalog",
            "description": (
                "Inspect available Dodaios Control API v1 actions, retrieve one action's full "
                "parameter schema, or list all indexed FastAPI routes reachable via http.call."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "domain": {
                        "type": "string",
                        "description": (
                            "Optional domain filter (e.g. 'system', 'agentic_ide', 'memory')."
                        ),
                    },
                    "q": {
                        "type": "string",
                        "description": (
                            "Optional substring search across names, summaries, and paths."
                        ),
                    },
                    "include_routes": {
                        "type": "boolean",
                        "description": (
                            "Include all indexed FastAPI routes for http.call discovery."
                        ),
                        "default": False,
                    },
                    "action_name": {
                        "type": "string",
                        "description": (
                            "If set, return full schema and example for this single action."
                        ),
                    },
                },
                "required": [],
            },
        },
    ]


async def dispatch_dodaios_api_tool(
    name: str,
    args: dict[str, Any] | None = None,
    *,
    app: FastAPI | None = None,
) -> dict[str, Any]:
    """Dispatch a Brain tool call (``dodaios_api*``) directly in-process."""
    payload = dict(args) if isinstance(args, dict) else {}
    tool_name = (name or "").strip()

    if tool_name == "dodaios_api":
        return await dodaios_api(
            str(payload.get("action") or ""),
            payload.get("params") if isinstance(payload.get("params"), dict) else {},
            app=app,
        )

    if tool_name == "dodaios_api_batch":
        raw_calls = payload.get("calls")
        calls = [c for c in raw_calls if isinstance(c, dict)] if isinstance(raw_calls, list) else []
        return await dodaios_api_batch(
            calls,
            parallel=bool(payload.get("parallel", True)),
            stop_on_error=bool(payload.get("stop_on_error", False)),
            app=app,
        )

    if tool_name == "dodaios_api_catalog":
        return await dodaios_api_catalog(
            domain=payload.get("domain"),
            q=payload.get("q"),
            include_routes=bool(payload.get("include_routes", False)),
            action_name=payload.get("action_name"),
            app=app,
        )

    return {
        "ok": False,
        "error": {
            "code": "unknown_tool",
            "message": (
                f"Unknown Dodaios API tool '{tool_name}'. "
                f"Expected one of: {', '.join(DODAIOS_API_TOOL_NAMES)}."
            ),
        },
    }
