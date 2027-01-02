"""REST API for MCP server management.

Mounted by the WebServer. Reads bootstrap specs from
``dodaios.mcp.registry`` and user state from ``dodaios.mcp.state``.

Endpoints:
    GET  /api/mcps                       -> list servers with status + tools
    POST /api/mcps/{name}/enable         -> enable + immediately start
    POST /api/mcps/{name}/disable        -> disable + stop
    POST /api/mcps/{name}/start          -> manual start (without enable toggle)
    POST /api/mcps/{name}/stop           -> manual stop
    POST /api/mcps/import-claude-desktop -> import mcpServers from Claude Desktop config
    GET  /api/mcps/import-sources        -> discover installed CLI MCP configs
    POST /api/mcps/import-from-clis      -> import MCP servers from installed CLIs
    DELETE /api/mcps/{name}              -> delete custom spec (custom only)
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from dodaios.core.config import get_secret, set_secret
from dodaios.core.events import BrainToolsChanged
from dodaios.core.redact import redact_secrets
from dodaios.mcp import state as mcp_state
from dodaios.mcp.registry import BOOTSTRAP_SERVERS, MCPRegistry, MCPServerSpec
from dodaios.ui.web.error_text import diagnostic_text

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/mcps", tags=["mcps"])

# Starting a server runs its program, which a person approves each time, so these
# are not app actions (``app_actions.catalog``); a search names the tool that asks.
_NOT_AN_APP_ACTION = {
    "x-jarvis-exclude": True,
    "x-jarvis-instead": "manage-mcp-server with action enable: it asks the person where your "
    "chat asks.",
}


# ----------------------------------------------------------------------
# Serialization
# ----------------------------------------------------------------------

def _spec_to_dict(
    spec: MCPServerSpec,
    *,
    state: dict[str, Any],
    registry: MCPRegistry,
    bootstrap_names: set[str],
) -> dict[str, Any]:
    active = registry.active_clients()
    is_running = spec.name in active
    tools: list[dict[str, Any]] = []
    error: str | None = registry.last_error(spec.name)

    if is_running:
        client = active[spec.name]
        tools = [
            {
                "name": t.get("name", ""),
                "description": t.get("description", ""),
            }
            for t in client._tools_cache  # noqa: SLF001 — internal cache is public-ish
        ]
        if not client.is_healthy and not error:
            error = "circuit-breaker open"

    # Credential status: which required_auth keys are set in the keyring?
    credentials_status: dict[str, bool] = {}
    for auth_key in spec.required_auth:
        credentials_status[auth_key] = bool(get_secret(auth_key, env_fallback=auth_key))

    return {
        "name": spec.name,
        "display": spec.display,
        "description": spec.description,
        "transport": spec.transport,
        "mandatory": spec.mandatory,
        "required_auth": list(spec.required_auth),
        "credentials_status": credentials_status,
        "credentials_complete": all(credentials_status.values()) if credentials_status else True,
        "platform_notes": spec.platform_notes,
        "install_command": _shown_args(spec.install_command),
        "is_bootstrap": spec.name in bootstrap_names,
        "enabled": spec.name in state.get("enabled", []),
        "status": "running" if is_running else "stopped",
        "tools": tools,
        "error": error,
    }


def _get_registry(request: Request) -> MCPRegistry | None:
    return getattr(request.app.state, "mcp_registry", None)


def _require_readable_config() -> None:
    """A slip in mcp.json is the person's to repair: say where instead of replacing the file."""
    try:
        mcp_state.load_config(for_change=True)
    except mcp_state.McpConfigUnreadable as exc:
        raise HTTPException(409, str(exc)) from exc


def _get_tool_registry(request: Request) -> dict[str, Any] | None:
    return getattr(request.app.state, "tool_registry", None)


async def _sync_tools_for_server(
    request: Request,
    registry: MCPRegistry,
    server_name: str,
    *,
    adding: bool,
) -> None:
    """Keep the tool_registry in sync with MCP server state.

    ``adding=True`` after start: registers all tools of the server as adapters.
    ``adding=False`` after stop: removes all tools that originated from that server.
    """
    tool_registry = _get_tool_registry(request)
    if tool_registry is None:
        return

    prefix = f"{server_name}/"

    if not adding:
        # Remove all entries beginning with "<server>/"
        for key in list(tool_registry.keys()):
            if key.startswith(prefix):
                tool_registry.pop(key, None)
    else:
        try:
            from dodaios.mcp.adapter import MCPToolAdapter

            client = registry.active_clients().get(server_name)
            if client is None:
                return
            risk_tier = "monitor"
            # Pick up risk tier from config when available
            cfg = getattr(request.app.state, "cfg", None)
            if cfg is not None and hasattr(cfg, "harness"):
                risk_tier = getattr(cfg.harness, "default_risk_tier", "monitor")

            for mcp_tool in await client.list_tools():
                adapter = MCPToolAdapter(client, mcp_tool, risk_tier=risk_tier)
                tool_registry[adapter.name] = adapter
        except Exception as exc:  # noqa: BLE001
            log.warning("Tool registry sync for %s failed: %s", server_name, exc)


async def _publish_brain_tools_changed(request: Request, reason: str) -> None:
    """Publish a BrainToolsChanged event so the live brain reloads its tool set.

    Mirrors the async/sync convention from ``plugin_registry.py`` exactly.
    No-ops silently when ``app.state.bus`` is not yet set.
    """
    bus = getattr(request.app.state, "bus", None)
    if bus is None:
        return
    event = BrainToolsChanged(
        source_layer="mcp_routes",
        reason=reason,
    )
    try:
        if asyncio.iscoroutinefunction(bus.publish):
            await bus.publish(event)
        else:
            bus.publish(event)
    except Exception as exc:  # noqa: BLE001
        log.debug("BrainToolsChanged publish failed: %s", exc)


# ----------------------------------------------------------------------
# Endpoints
# ----------------------------------------------------------------------

@router.get("")
async def list_mcps(request: Request) -> dict[str, Any]:
    registry = _get_registry(request)
    state = mcp_state.load_state()
    bootstrap_names = {s.name for s in BOOTSTRAP_SERVERS}

    if registry is None:
        return {
            "servers": [
                {
                    "name": s.name,
                    "display": s.display,
                    "description": s.description,
                    "transport": s.transport,
                    "mandatory": s.mandatory,
                    "required_auth": list(s.required_auth),
                    "platform_notes": s.platform_notes,
                    "install_command": list(s.install_command),
                    "is_bootstrap": True,
                    "enabled": s.name in state.get("enabled", []),
                    "status": "not-initialized",
                    "tools": [],
                    "error": None,
                }
                for s in BOOTSTRAP_SERVERS
            ],
            "total": len(BOOTSTRAP_SERVERS),
            "running": 0,
            "registry_ready": False,
        }

    specs = registry.all_specs()
    servers = [
        _spec_to_dict(s, state=state, registry=registry, bootstrap_names=bootstrap_names)
        for s in specs
    ]
    running = sum(1 for s in servers if s["status"] == "running")

    return {
        "servers": servers,
        "total": len(servers),
        "running": running,
        "registry_ready": True,
    }


@router.post("/{name}/enable", openapi_extra=_NOT_AN_APP_ACTION)
async def enable_mcp(name: str, request: Request) -> dict[str, Any]:
    """Enables an MCP server: status check FIRST, only persists
    ``enabled=true`` in mcp.json on success.

    Rationale: the user expects "toggle on = connected". If we wrote
    ``enabled=true`` upfront and the start then failed, we'd be left with an
    inconsistent state (enabled in config, but offline at runtime). The
    connection probe upfront avoids that.
    """
    registry = _get_registry(request)
    if registry is None:
        raise HTTPException(503, "MCP registry not initialized.")

    spec = registry.get_spec(name)
    if spec is None:
        raise HTTPException(404, f"MCP server '{name}' unknown.")
    _require_readable_config()

    # Already active? Just persist enabled=true, no restart needed.
    if name in registry.active_clients():
        mcp_state.enable(name)
        await _sync_tools_for_server(request, registry, name, adding=True)
        await _publish_brain_tools_changed(request, f"mcp_enabled:{name}")
        return {"ok": True, "name": name, "enabled": True, "started": True}

    # Probe start: stays started if it succeeds. On error, nothing is
    # persisted — the user sees the reason directly.
    try:
        await registry.start_enabled([name])
    except Exception as exc:  # noqa: BLE001
        log.warning("Enable-start of %s failed: %s", name, exc)

    # Check success: is the client in active_clients + no error?
    if name not in registry.active_clients():
        error = registry.last_error(name) or "Connection failed"
        return {
            "ok": False,
            "name": name,
            "enabled": False,
            "started": False,
            "error": error,
        }

    # Success -> persist enabled=true + register tools + notify brain
    mcp_state.enable(name)
    await _sync_tools_for_server(request, registry, name, adding=True)
    await _publish_brain_tools_changed(request, f"mcp_enabled:{name}")

    return {"ok": True, "name": name, "enabled": True, "started": True}


@router.post("/{name}/disable", summary="Turn an MCP server off")
async def disable_mcp(name: str, request: Request) -> dict[str, Any]:
    registry = _get_registry(request)
    if registry is None:
        raise HTTPException(503, "MCP registry not initialized.")

    active = registry.active_clients()
    if name in active:
        try:
            await active[name].stop()
        except Exception as exc:  # noqa: BLE001
            log.warning("Stop of %s failed: %s", name, exc)
        # Clean up the registry slot
        registry._clients.pop(name, None)  # noqa: SLF001

    # Remove the stopped server's tools from the tool registry + notify brain
    await _sync_tools_for_server(request, registry, name, adding=False)
    await _publish_brain_tools_changed(request, f"mcp_disabled:{name}")

    # Last, so an mcp.json that cannot be written still leaves the server stopped.
    _require_readable_config()
    mcp_state.disable(name)
    return {"ok": True, "name": name, "enabled": False, "stopped": True}


@router.post(
    "/{name}/start", summary="Start an MCP server now", openapi_extra=_NOT_AN_APP_ACTION
)
async def start_mcp(name: str, request: Request) -> dict[str, Any]:
    registry = _get_registry(request)
    if registry is None:
        raise HTTPException(503, "MCP registry not initialized.")

    if registry.get_spec(name) is None:
        raise HTTPException(404, f"MCP server '{name}' unknown.")

    if name in registry.active_clients():
        return {"ok": True, "name": name, "status": "already-running"}

    try:
        await registry.start_enabled([name])
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"Start failed: {exc}") from exc

    await _sync_tools_for_server(request, registry, name, adding=True)
    await _publish_brain_tools_changed(request, f"mcp_started:{name}")

    return {
        "ok": True,
        "name": name,
        "status": "running" if name in registry.active_clients() else "failed",
    }


@router.post("/{name}/stop", summary="Stop a running MCP server until it is started again")
async def stop_mcp(name: str, request: Request) -> dict[str, Any]:
    registry = _get_registry(request)
    if registry is None:
        raise HTTPException(503, "MCP registry not initialized.")

    active = registry.active_clients()
    if name not in active:
        return {"ok": True, "name": name, "status": "not-running"}

    try:
        await active[name].stop()
    except Exception as exc:  # noqa: BLE001
        log.warning("Stop of %s failed: %s", name, exc)
    registry._clients.pop(name, None)  # noqa: SLF001

    await _sync_tools_for_server(request, registry, name, adding=False)
    await _publish_brain_tools_changed(request, f"mcp_stopped:{name}")

    return {"ok": True, "name": name, "status": "stopped"}


def _register_imported_specs(registry: MCPRegistry | None, names: list[str]) -> None:
    """Register newly imported mcp.json entries in the live MCP registry."""
    if registry is None or not names:
        return
    state = mcp_state.load_state()
    for name in names:
        spec_dict = state["custom"].get(name)
        if not spec_dict:
            continue
        try:
            registry.register_spec(MCPServerSpec(**spec_dict))
        except (TypeError, ValueError) as exc:
            log.warning("Custom spec %s could not be registered: %s", name, exc)


@router.post("/import-claude-desktop")
async def import_claude_desktop(request: Request) -> dict[str, Any]:
    _require_readable_config()
    count, names, note, note_code, note_params = mcp_state.import_claude_desktop_coded()
    _register_imported_specs(_get_registry(request), names)

    return {
        "ok": True,
        "count": count,
        "added": names,
        "note": note,
        # Stable code + fill-ins for ``note`` (CLAUDE_DESKTOP_IMPORT_NOTE_CODES)
        # so the UI shows it in the user's language; ``note`` stays English.
        "note_code": note_code,
        "note_params": note_params,
    }


class ImportClisPayload(BaseModel):
    sources: list[str] | None = Field(default=None, max_length=32)


@router.get("/import-sources", openapi_extra={"x-jarvis-readonly": True})
async def list_import_sources() -> dict[str, Any]:
    """List installed coding CLI MCP configs that can be imported into Dodaios."""
    from dodaios.mcp.importers import discover_cli_sources

    reports = await asyncio.to_thread(discover_cli_sources)
    return {"sources": [report.to_dict() for report in reports]}


@router.post("/import-from-clis")
async def import_from_clis(
    request: Request, payload: ImportClisPayload | None = None
) -> dict[str, Any]:
    """Import MCP servers from other installed CLIs into Dodaios' shared mcp.json."""
    from dodaios.mcp.importers import import_from_clis_coded

    selected = payload.sources if payload is not None else None
    count, names, skipped, sources_used, note, note_code, note_params = await asyncio.to_thread(
        import_from_clis_coded, selected
    )
    await asyncio.to_thread(_register_imported_specs, _get_registry(request), names)

    return {
        "ok": True,
        "count": count,
        "added": names,
        "skipped": skipped,
        "sources_used": sources_used,
        "note": note,
        "note_code": note_code,
        "note_params": note_params,
    }


class CredentialsPayload(BaseModel):
    credentials: dict[str, str]


@router.post("/{name}/check", openapi_extra=_NOT_AN_APP_ACTION)
async def check_mcp(name: str, request: Request) -> dict[str, Any]:
    """Probe start: starts the server, verifies the handshake + tool listing,
    then stops it again. Does not change `enabled` — connection test only.

    Response: ``{"ok": bool, "tools_count": int, "error": str | None}``.
    """
    registry = _get_registry(request)
    if registry is None:
        raise HTTPException(503, "MCP registry not initialized.")

    spec = registry.get_spec(name)
    if spec is None:
        raise HTTPException(404, f"MCP server '{name}' unknown.")

    # If already active → just check the tool listing (cheap, no restart cost)
    active = registry.active_clients()
    if name in active:
        client = active[name]
        try:
            tools = await client.list_tools()
            registry.clear_error(name)
            return {
                "ok": True,
                "tools_count": len(tools),
                "error": None,
                "note": "already connected",
            }
        except Exception as exc:  # noqa: BLE001
            log.warning("MCP probe of %s failed", name, exc_info=True)
            msg = diagnostic_text(exc)
            registry._errors[name] = msg  # noqa: SLF001
            return {"ok": False, "tools_count": 0, "error": msg}

    # Probe: fresh client, start, list tools, stop. No persistent
    # state — ideal as a pre-enable check.
    from dodaios.mcp.client import MCPClient
    from dodaios.mcp.registry import _env_from_mcp_json

    env = _env_from_mcp_json(name)
    client = MCPClient(spec, env_overrides=env)
    try:
        await client.start()
        tools = await client.list_tools()
        registry.clear_error(name)
        return {"ok": True, "tools_count": len(tools), "error": None}
    except Exception as exc:  # noqa: BLE001
        log.warning("MCP probe of %s failed", name, exc_info=True)
        msg = diagnostic_text(exc)
        registry._errors[name] = msg  # noqa: SLF001
        return {"ok": False, "tools_count": 0, "error": msg}
    finally:
        try:
            await client.stop()
        except Exception:  # noqa: BLE001
            pass


@router.post("/{name}/credentials")
async def set_credentials(
    name: str, payload: CredentialsPayload, request: Request
) -> dict[str, Any]:
    """Writes one or more secrets to the Windows Credential Manager.

    Body: ``{"credentials": {"gmail_oauth_token": "..."}}``.
    Empty strings are ignored (allows partial updates).
    """
    registry = _get_registry(request)
    spec = registry.get_spec(name) if registry else None
    if spec is None:
        raise HTTPException(404, f"MCP server '{name}' unknown.")

    # Only accept keys the server actually needs — protects
    # against accidentally writing arbitrary secrets.
    allowed = set(spec.required_auth)
    written: list[str] = []
    rejected: list[str] = []
    failed: list[str] = []

    for key, value in payload.credentials.items():
        if not value:
            continue
        if key not in allowed:
            rejected.append(key)
            continue
        ok = set_secret(key, value)
        if ok:
            written.append(key)
        else:
            failed.append(key)

    return {
        "ok": not failed,
        "written": written,
        "rejected": rejected,
        "failed": failed,
    }


_HIDDEN = "••••••"
_REFERENCE = re.compile(r"(?:\w+ )?\$\{?\w+\}?")
_SECRET_NAME = re.compile(
    r"(?i)pass(word|wd|phrase)|secret|token|(api|access)[_-]?key|credential|cookie|auth(?!ors?\b)"
    r"|(?<!com)(?<!by)pass(?!-?[a-z])"
    r"|(?<![a-z])(key|bearer|pat|jwt|otp|pin|pw|pwd|sig|signature)(?![a-z])"
)
#: ``-u name:password``, but no ``-u 1000:1000`` and no address.
_LOGIN_OPTIONS = frozenset({"-u", "-U", "--user", "--login", "--proxy-user", "--basic"})
_LOGIN = re.compile(
    rf"""((?:^|\s)(?:{"|".join(sorted(_LOGIN_OPTIONS))})[\s=]*["']?[\w.@+-]+:)"""
    r"(?!//|(?:\d+|\$\{?\w+\}?)(?:\s|$))\S+"
)
#: Short options that carry a password or key as often as a port or a package.
_SHORT_SECRETS = frozenset({"-p", "-k"})
_PORT_OR_PACKAGE = re.compile(r"[\d.:]+|@[a-z\d./@-]+")
_HEADER_OPTIONS = frozenset({"-H", "--header", "--headers"})
_OPTION = re.compile(r"-[A-Za-z]|--[a-z][a-z\d-]*(=.*)?")
#: An argument that is one URL and nothing else, or ``--url=…`` / ``MCP_URL=…`` with one.
_ONE_URL = re.compile(r"(?:[\w.-]+=)?\w[\w+.-]*://\S*")
_URL_IN_TEXT = re.compile(r"\w[\w+.-]*://\S+")
#: ``--api-key=…``, ``TOKEN=…`` or the ``Authorization: …`` of a header argument.
_NAMED_VALUE = re.compile(r"([\w. -]+)([=:]\s*)(.+)", re.DOTALL)
#: Long enough for a key, and no word: letters and digits mixed, or a UUID.
_OPAQUE = re.compile(
    r"(?<![\w-])(?:(?=\w*\d)(?=\w*[A-Za-z])\w{20,}"
    r"|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})(?![\w-])"
)


def _hidden(value: Any) -> str:
    """Hides ``value``, unless it is a ``$NAME`` that the credential store resolves."""
    return value if isinstance(value, str) and _REFERENCE.fullmatch(value) else _HIDDEN


def _shown_text(text: str) -> str:
    return _OPAQUE.sub(_HIDDEN, redact_secrets(_LOGIN.sub(rf"\1{_HIDDEN}", text)))


def _shown_url(url: str) -> str:
    """``url`` without its login and any key in its path or query."""
    address = re.split(r"[?#]", url, maxsplit=1)[0]
    query = url[len(address) :]
    address = _shown_text(re.sub(r"(?<=://)[^/]*@", f"{_HIDDEN}@", address))
    # A path names things in words; letters and digits mixed are an account's own part.
    address = re.sub(r"(?<=/)(?=\w*\d)(?=\w*[A-Za-z])\w{12,}(?=/|$)", _HIDDEN, address)
    if not query:
        return address
    shown = []
    for name, equals, value in (part.partition("=") for part in query[1:].split("&")):
        if not equals:
            shown.append(_hidden(name) if name else "")
        else:
            shown.append(f"{name}={value if _is_setting(name, value) else _hidden(value)}")
    return address + query[0] + "&".join(shown)


def _is_setting(name: str, value: str) -> bool:
    """``read_only=true``: a short word or number under a name that is no key's."""
    return not _SECRET_NAME.search(name) and bool(re.fullmatch(r"[a-z_,]{1,20}|\d{1,6}", value))


def _shown_args(args: Iterable[Any]) -> list[str]:
    """A server's command line without the keys written into it."""
    shown: list[str] = []
    option = ""  # the one this argument may be the value of
    for arg in map(str, args):
        named = _NAMED_VALUE.fullmatch(arg)
        is_value = bool(option) and not _OPTION.fullmatch(arg)
        if is_value and option in _HEADER_OPTIONS:
            name = named[1] + named[2] if named and named[2].startswith(":") else ""
            shown.append(name + _hidden(arg[len(name) :]))
        elif is_value and option in _SHORT_SECRETS:
            shown.append(arg if _PORT_OR_PACKAGE.fullmatch(arg) else _hidden(arg))
        elif is_value and option in _LOGIN_OPTIONS and not _ONE_URL.fullmatch(arg):
            shown.append(_shown_text(f"{option} {arg}")[len(option) + 1 :])
        elif is_value and _SECRET_NAME.search(option):
            shown.append(_hidden(arg))
        else:
            shown.append(_shown_arg(arg, named))
        option = arg if arg.startswith("-") and not named else ""
    return shown


def _shown_arg(arg: str, named: re.Match[str] | None) -> str:
    """One argument that no option in front of it explains."""
    if _ONE_URL.fullmatch(arg):
        return _shown_url(arg)
    name = named[1] if named and not re.search(r"\s", named[1]) else ""
    if named and (_SECRET_NAME.search(name) or name in _HEADER_OPTIONS):
        return name + named[2] + _hidden(named[3])
    if _SECRET_NAME.search(arg) and re.search(r"[\s{]", arg):
        return _hidden(arg)  # a whole command line, or settings as JSON, a key among them
    return _shown_text(_URL_IN_TEXT.sub(lambda url: _shown_url(url[0]), arg))


def _without_literals(block: dict[str, Any]) -> dict[str, Any]:
    """A copy of an mcp.json server block with every value hidden that may be a pasted key."""
    out = dict(block)
    for field in ("env", "headers"):
        if isinstance(out.get(field), dict):
            out[field] = {k: _hidden(v) for k, v in out[field].items()}
    if isinstance(out.get("args"), list):
        out["args"] = _shown_args(out["args"])
    if isinstance(out.get("url"), str):
        out["url"] = _shown_url(out["url"])
    return out


@router.get("/{name}/files", openapi_extra={"x-jarvis-readonly": True})
async def mcp_files(name: str, request: Request) -> dict[str, Any]:
    """What defines one MCP server, as readable files — the detail page's file card.

    ``mcp.json`` is the server's own block from the user's config (absent for a
    built-in default that was never written there); ``definition.json`` is the
    spec the registry actually runs — command, transport, URL, required
    credentials, platform notes — so a built-in server is readable too.
    Literal ``env`` and ``headers`` values are masked, and so is what an option's name
    or its own shape shows to be a key in the arguments or the URL. A short key that
    nothing announces (``mysql -pX``) stays readable.
    """
    import json

    registry = _get_registry(request)
    spec = registry.get_spec(name) if registry is not None else None
    spec = spec or next((s for s in BOOTSTRAP_SERVERS if s.name == name), None)
    entry = mcp_state.get_server_entry(name)
    if spec is None and entry is None:
        raise HTTPException(404, f"MCP server '{name}' unknown.")

    files: list[dict[str, Any]] = []
    if entry is not None:
        text = json.dumps(
            {"mcpServers": {name: _without_literals(entry)}}, indent=2, ensure_ascii=False
        )
        files.append({"path": "mcp.json", "size": len(text.encode("utf-8")), "text": text})
    if spec is not None:
        definition = {
            "name": spec.name,
            "display": spec.display,
            "description": spec.description,
            "transport": spec.transport,
            "install_command": _shown_args(spec.install_command),
            "url": spec.url and _shown_url(spec.url),
            "required_auth": list(spec.required_auth),
            "platform_notes": spec.platform_notes,
            "mandatory": spec.mandatory,
        }
        text = json.dumps(definition, indent=2, ensure_ascii=False)
        files.append({"path": "definition.json", "size": len(text.encode("utf-8")), "text": text})
    return {
        "name": name,
        "config_path": str(mcp_state._active_mcp_json_path()),  # noqa: SLF001 — same helper the info route uses
        "files": files,
    }


@router.get("/config/info")
async def config_info() -> dict[str, Any]:
    """Path + existence + raw content of mcp.json (for the UI editor)."""
    active_path = mcp_state._active_mcp_json_path()  # noqa: SLF001

    exists = active_path.exists()
    content: str | None = None
    if exists:
        try:
            content = active_path.read_text(encoding="utf-8")
        except OSError:
            content = None
    return {
        "path": str(active_path),
        "exists": exists,
        "content": content,
    }


@router.put("/config/raw")
async def update_raw_config(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    """Writes raw mcp.json — allows direct editing from the UI.

    The body is the complete root dict (``{"mcpServers": {...}}``). Only
    validates the basics — a syntax error would block the next boot.
    """
    if not isinstance(payload, dict) or "mcpServers" not in payload:
        raise HTTPException(400, "Payload needs the 'mcpServers' key.")
    servers = payload.get("mcpServers")
    if not isinstance(servers, dict):
        raise HTTPException(400, "'mcpServers' must be an object.")

    mcp_state.save_config(payload)

    # Reload registry from the freshly written file and sync running clients
    registry = _get_registry(request)
    if registry is not None:
        registry.load_from_mcp_json()
        active_fn = getattr(registry, "active_clients", None)
        active = active_fn() if callable(active_fn) else {}
        enabled_names = [
            name
            for name, entry in servers.items()
            if isinstance(entry, dict) and bool(entry.get("enabled"))
        ]
        enabled_set = set(enabled_names)
        for running_name, client in list(active.items()):
            if running_name not in enabled_set:
                try:
                    await client.stop()
                except Exception as exc:  # noqa: BLE001
                    log.warning("Stop of %s after raw config update failed: %s", running_name, exc)
                if hasattr(registry, "_clients"):
                    registry._clients.pop(running_name, None)  # noqa: SLF001
                await _sync_tools_for_server(request, registry, running_name, adding=False)

        to_start = [name for name in enabled_names if name not in active]
        start_enabled_fn = getattr(registry, "start_enabled", None)
        if to_start and callable(start_enabled_fn):
            try:
                await start_enabled_fn(to_start)
            except Exception as exc:  # noqa: BLE001
                log.warning("Start of newly enabled MCP servers from raw config failed: %s", exc)
            now_active = active_fn() if callable(active_fn) else {}
            for name in to_start:
                if name in now_active:
                    await _sync_tools_for_server(request, registry, name, adding=True)

    await _publish_brain_tools_changed(request, "mcp_config_raw")

    return {"ok": True, "servers": len(servers)}


@router.delete("/{name}")
async def delete_mcp(name: str, request: Request) -> dict[str, Any]:
    """Removes a server's mcp.json entry.

    Bootstrap specs stay in the code — if the server exists there, the
    registry falls back to the code default spec after the delete (without
    overrides or a custom env). So the user still sees it as available, just
    without the enable flag.
    """
    registry = _get_registry(request)
    _require_readable_config()

    # Check the spec — block a mandatory server (bootstrap-only, no mcp.json entry)
    entry = mcp_state.get_server_entry(name)
    spec = registry.get_spec(name) if registry else None
    if entry is None and spec is not None and spec.mandatory:
        raise HTTPException(
            400, f"'{name}' is an essential bootstrap server — can only be disabled."
        )

    # Stop the active client and unregister its tools
    if registry is not None:
        active = registry.active_clients()
        if name in active:
            try:
                await active[name].stop()
            except Exception as exc:  # noqa: BLE001
                log.warning("Stop of %s on delete failed: %s", name, exc)
            registry._clients.pop(name, None)  # noqa: SLF001
        await _sync_tools_for_server(request, registry, name, adding=False)

    # Delete the mcp.json entry
    removed = mcp_state.remove_server(name)

    # If no bootstrap exists, remove it entirely from the registry
    if registry is not None and spec is not None and not any(
        s.name == name for s in BOOTSTRAP_SERVERS
    ):
        registry._specs.pop(name, None)  # noqa: SLF001

    # After removing, reload the registry from mcp.json — this restores
    # bootstrap specs in case the mcp.json entry was an override.
    if registry is not None:
        registry.load_from_mcp_json()

    await _publish_brain_tools_changed(request, f"mcp_deleted:{name}")

    return {"ok": True, "name": name, "deleted": removed}
