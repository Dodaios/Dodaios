"""Import MCP server definitions from other installed coding CLIs into Dodaios.

Reads each CLI's own user-level MCP configuration file (read-only, cross-OS:
Windows, macOS, Linux) and merges discovered stdio and HTTP/SSE servers into
Dodaios' single ``mcp.json`` hub. Existing entries in ``mcp.json`` are never
overwritten, newly imported servers default to ``enabled=false``, and entries
pointing back at Dodaios' own MCP endpoints are skipped to prevent self-loops.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import tomllib
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

from dodaios.mcp import state as mcp_state

log = logging.getLogger(__name__)

_OWN_MCP_PATHS: Final[frozenset[str]] = frozenset(
    {"/api/control/mcp", "/api/control/mcp/agents", "/api/control/assistant-tools"}
)
_OWN_BRIDGE_MODULES: Final[frozenset[str]] = frozenset(
    {"dodaios.mcp.agents.bridge", "jarvis.mcp.agents.bridge"}
)

#: Stable ``note_code`` values returned by :func:`import_from_clis_coded`.
#: Translated in ``mcps_view.cli_import_note.<code>`` across all 5 locales and
#: pinned by ``tests/unit/ui/test_backend_message_codes.py``.
CLI_IMPORT_NOTE_CODES: Final[tuple[str, ...]] = (
    "no_sources",
    "no_servers",
    "imported",
    "imported_with_skipped",
    "all_skipped",
)


@dataclass(frozen=True, slots=True)
class CliSourceSpec:
    """One external CLI or desktop client whose user config may declare MCPs."""

    id: str
    label: str
    path: Path | None
    #: ``"json_mcp_servers"`` | ``"toml_mcp_servers"`` | ``"opencode_json"``
    shape: str


@dataclass(frozen=True, slots=True)
class CliSourceReport:
    """Read-only discovery summary for one external MCP source."""

    id: str
    label: str
    path: str
    found: bool
    server_count: int
    new_count: int
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "path": self.path,
            "found": self.found,
            "server_count": self.server_count,
            "new_count": self.new_count,
            "error": self.error,
        }


def _home() -> Path:
    return Path.home()


def _first_existing(candidates: list[Path]) -> Path | None:
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0] if candidates else None


def _claude_desktop_path() -> Path | None:
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "").strip()
        return Path(appdata) / "Claude" / "claude_desktop_config.json" if appdata else None
    if sys.platform == "darwin":
        return _home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else _home() / ".config"
    return base / "Claude" / "claude_desktop_config.json"


def _opencode_path() -> Path | None:
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    primary = (Path(xdg) if xdg else _home() / ".config") / "opencode" / "opencode.json"
    return _first_existing([primary, _home() / ".opencode" / "opencode.json"])


def _antigravity_path() -> Path | None:
    home = _home()
    return _first_existing(
        [
            home / ".gemini" / "antigravity" / "mcp_config.json",
            home / ".gemini" / "antigravity-cli" / "mcp_config.json",
        ]
    )


def _devin_path() -> Path | None:
    home = _home()
    candidates = [home / ".devin" / "mcp_config.json"]
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            candidates.append(Path(appdata) / "devin" / "mcp_config.json")
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        base = Path(xdg) if xdg else home / ".config"
        candidates.append(base / "devin" / "mcp_config.json")
    return _first_existing(candidates)


def source_specs() -> list[CliSourceSpec]:
    """Every known CLI / desktop client config location on this OS."""
    home = _home()
    return [
        CliSourceSpec(
            "claude-desktop", "Claude Desktop", _claude_desktop_path(), "json_mcp_servers"
        ),
        CliSourceSpec("claude-code", "Claude Code", home / ".claude.json", "json_mcp_servers"),
        CliSourceSpec("codex", "Codex", home / ".codex" / "config.toml", "toml_mcp_servers"),
        CliSourceSpec("antigravity", "Antigravity", _antigravity_path(), "json_mcp_servers"),
        CliSourceSpec("cursor", "Cursor", home / ".cursor" / "mcp.json", "json_mcp_servers"),
        CliSourceSpec("opencode", "OpenCode", _opencode_path(), "opencode_json"),
        CliSourceSpec("grok", "Grok Build", home / ".grok" / "config.toml", "toml_mcp_servers"),
        CliSourceSpec("devin", "Devin", _devin_path(), "json_mcp_servers"),
    ]


def _is_dodaios_own_server(entry: dict[str, Any]) -> bool:
    """True when an entry points back at Dodaios' own MCP server or bridge."""
    url = entry.get("url") or entry.get("serverUrl")
    if isinstance(url, str) and urlsplit(url).path.rstrip("/") in _OWN_MCP_PATHS:
        return True
    args = entry.get("args")
    if isinstance(args, list):
        str_args = [str(a) for a in args]
        if any(a == "-m" and b in _OWN_BRIDGE_MODULES for a, b in pairwise(str_args)):
            return True
    cmd_list = entry.get("command")
    if isinstance(cmd_list, list):
        str_cmd = [str(a) for a in cmd_list]
        if any(a == "-m" and b in _OWN_BRIDGE_MODULES for a, b in pairwise(str_cmd)):
            return True
    return False


_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_ENV_REFERENCE = re.compile(r"(?:Bearer )?\$[A-Za-z_][A-Za-z0-9_]*\Z")


def _str_dict(raw: Any) -> dict[str, str]:
    """Keep only references; literal values may contain credentials."""
    if not isinstance(raw, dict):
        return {}
    return {
        str(k): v.strip()
        for k, v in raw.items()
        if isinstance(v, str) and _ENV_REFERENCE.fullmatch(v.strip())
    }


def _normalize_standard_entry(entry: dict[str, Any], label: str) -> dict[str, Any] | None:
    """Convert a JSON/TOML ``mcpServers`` or ``mcp_servers`` entry into mcp.json shape."""
    if _is_dodaios_own_server(entry):
        return None
    command = entry.get("command")
    if isinstance(command, str) and command.strip():
        raw_args = entry.get("args")
        args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
        return {
            "command": command.strip(),
            "args": args,
            "env": _str_dict(entry.get("env")),
            "enabled": False,
            "description": f"Imported from {label}.",
        }
    url = entry.get("url") or entry.get("serverUrl")
    if isinstance(url, str) and url.strip():
        raw_transport = str(entry.get("transport") or entry.get("type") or "http").lower()
        transport = "sse" if raw_transport == "sse" else "http"
        headers = {**_str_dict(entry.get("headers")), **_str_dict(entry.get("http_headers"))}
        token_env = entry.get("bearer_token_env_var")
        if (
            isinstance(token_env, str)
            and _ENV_NAME.fullmatch(token_env.strip())
            and not any(k.lower() == "authorization" for k in headers)
        ):
            headers["Authorization"] = f"Bearer ${token_env.strip()}"
        out: dict[str, Any] = {
            "url": url.strip(),
            "transport": transport,
            "enabled": False,
            "description": f"Imported from {label}.",
        }
        if headers:
            out["headers"] = headers
        return out
    return None


def _normalize_opencode_entry(entry: dict[str, Any], label: str) -> dict[str, Any] | None:
    """Convert an OpenCode ``mcp.<name>`` entry into mcp.json shape."""
    if _is_dodaios_own_server(entry):
        return None
    kind = str(entry.get("type") or "").lower()
    cmd = entry.get("command")
    if kind == "local" or isinstance(cmd, list):
        if isinstance(cmd, list) and cmd:
            return {
                "command": str(cmd[0]),
                "args": [str(a) for a in cmd[1:]],
                "env": _str_dict(entry.get("environment") or entry.get("env")),
                "enabled": False,
                "description": f"Imported from {label}.",
            }
        return None
    url = entry.get("url")
    if isinstance(url, str) and url.strip():
        headers = _str_dict(entry.get("headers"))
        out: dict[str, Any] = {
            "url": url.strip(),
            "transport": "http",
            "enabled": False,
            "description": f"Imported from {label}.",
        }
        if headers:
            out["headers"] = headers
        return out
    return None


def _parse_source(spec: CliSourceSpec) -> tuple[dict[str, dict[str, Any]], str | None]:
    """Read and normalize importable MCP servers from ``spec.path``."""
    if spec.path is None or not spec.path.is_file():
        return {}, None
    try:
        raw_text = spec.path.read_text(encoding="utf-8")
        if spec.shape == "toml_mcp_servers":
            doc = tomllib.loads(raw_text)
            raw_map = doc.get("mcp_servers")
        elif spec.shape == "opencode_json":
            doc = json.loads(raw_text)
            raw_map = doc.get("mcp") if isinstance(doc, dict) else None
        else:
            doc = json.loads(raw_text)
            raw_map = doc.get("mcpServers") if isinstance(doc, dict) else None
    except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        log.warning("mcp import: could not read %s (%s): %s", spec.id, spec.path, exc)
        return {}, str(exc)

    if not isinstance(raw_map, dict):
        return {}, None

    out: dict[str, dict[str, Any]] = {}
    for name, entry in raw_map.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(entry, dict):
            continue
        normalized = (
            _normalize_opencode_entry(entry, spec.label)
            if spec.shape == "opencode_json"
            else _normalize_standard_entry(entry, spec.label)
        )
        if normalized is not None:
            out[name.strip()] = normalized
    return out, None


def discover_cli_sources() -> list[CliSourceReport]:
    """Inspect all known CLI config paths without modifying any files."""
    existing = set((mcp_state.load_config().get("mcpServers") or {}).keys())
    reports: list[CliSourceReport] = []
    for spec in source_specs():
        found = bool(spec.path and spec.path.is_file())
        parsed, error = _parse_source(spec) if found else ({}, None)
        new_count = sum(1 for name in parsed if name not in existing)
        reports.append(
            CliSourceReport(
                id=spec.id,
                label=spec.label,
                path=str(spec.path) if spec.path else "",
                found=found,
                server_count=len(parsed),
                new_count=new_count,
                error=error,
            )
        )
    return reports


def import_from_clis_coded(
    source_ids: list[str] | None = None,
) -> tuple[int, list[str], int, list[str], str, str, dict[str, str]]:
    """Import MCP servers from the chosen (or all installed) CLI configs.

    Returns ``(added_count, added_names, skipped_count, sources_used, note,
    note_code, note_params)``. Existing entries in ``mcp.json`` are preserved.
    """
    all_specs = source_specs()
    wanted = set(source_ids) if source_ids else None
    selected = [s for s in all_specs if wanted is None or s.id in wanted]
    present = [s for s in selected if s.path is not None and s.path.is_file()]
    if not present:
        return (
            0,
            [],
            0,
            [],
            "No installed CLI MCP configs were found.",
            "no_sources",
            {},
        )

    added: list[str] = []
    skipped: list[str] = []
    sources_used: list[str] = []
    saw_any = False

    with mcp_state._lock:  # noqa: SLF001 — serialize against concurrent mcp.json writes
        cfg = mcp_state.load_config()
        servers = cfg.setdefault("mcpServers", {})
        for spec in present:
            parsed, _err = _parse_source(spec)
            if not parsed:
                continue
            saw_any = True
            sources_used.append(spec.label)
            for name, entry in parsed.items():
                if name in servers:
                    skipped.append(name)
                    continue
                servers[name] = entry
                added.append(name)
        if added:
            mcp_state.save_config(cfg)

    if not saw_any:
        return (
            0,
            [],
            0,
            [],
            "No MCP servers found in the selected CLI configs.",
            "no_servers",
            {},
        )

    sources_text = ", ".join(sources_used)
    if added and skipped:
        note = (
            f"{len(added)} new servers imported from {sources_text}, "
            f"{len(skipped)} skipped (already exist)."
        )
        return (
            len(added),
            added,
            len(skipped),
            sources_used,
            note,
            "imported_with_skipped",
            {"added": str(len(added)), "sources": sources_text, "skipped": str(len(skipped))},
        )
    if added:
        note = f"{len(added)} new servers imported from {sources_text}."
        return (
            len(added),
            added,
            0,
            sources_used,
            note,
            "imported",
            {"added": str(len(added)), "sources": sources_text},
        )
    note = f"All {len(skipped)} servers from {sources_text} are already in Dodaios."
    return (
        0,
        [],
        len(skipped),
        sources_used,
        note,
        "all_skipped",
        {"skipped": str(len(skipped)), "sources": sources_text},
    )


__all__ = [
    "CLI_IMPORT_NOTE_CODES",
    "CliSourceReport",
    "CliSourceSpec",
    "discover_cli_sources",
    "import_from_clis_coded",
    "source_specs",
]
