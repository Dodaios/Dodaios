"""Per-turn local MCP hub mounts for coding-agent CLIs.

Each runner in ``runner_cli`` consumes Dodaios' Streamable HTTP tool hub
(``/api/control/mcp/``) in its own config shape. This module provides the
local mount helpers for runners without an inline argv flag, pairing every
project-file or temp-file write with a restore/cleanup callback run from
``CliPlan.after_turn`` so a turn never leaves credentials or untracked files
in a user's workspace.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dodaios.agent_chat import dodaios_harness
from dodaios.core.mcp_names import TOOLS_SERVER_NAMES

log = logging.getLogger(__name__)

_SERVER_NAME, *_LEGACY_SERVER_NAMES = TOOLS_SERVER_NAMES


def _http_headers(key: str, session_id: str | None) -> dict[str, str]:
    headers: dict[str, str] = {"Authorization": f"Bearer {key}"}
    if session_id:
        headers[dodaios_harness.HEADER_NAME] = session_id
        if span := dodaios_harness._turn_span(session_id):  # noqa: SLF001
            headers[dodaios_harness.SPAN_HEADER_NAME] = span
    return headers


def _atomic_write_bytes(path: Path, data: bytes, *, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_bytes(data)
    if private and os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _prune_empty_dirs(dirs: list[Path]) -> None:
    for folder in dirs:
        try:
            folder.rmdir()
        except OSError:
            # Non-empty or already gone — leave user files untouched.
            break


def _restore_file(
    path: Path,
    previous: bytes | None,
    expected: bytes,
    prune_dirs: list[Path],
) -> None:
    """Restore ``path`` to ``previous`` if nothing else modified it mid-turn."""
    try:
        if not path.is_file():
            return
        if path.read_bytes() != expected:
            return
        if previous is None:
            path.unlink()
            _prune_empty_dirs(prune_dirs)
        else:
            _atomic_write_bytes(path, previous)
    except OSError:
        log.warning("agent chat: failed to restore temporary MCP config %s", path, exc_info=True)


def _is_own_mcp_url(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    url = entry.get("url")
    if not isinstance(url, str):
        return False
    return urlsplit(url).path.rstrip("/") == "/api/control/mcp"


def opencode_mcp_config_json(
    session_id: str | None = None,
    *,
    existing: str = "",
) -> str | None:
    """``OPENCODE_CONFIG_CONTENT`` JSON mounting the Dodaios MCP hub.

    Merges cleanly into any existing JSON object in ``OPENCODE_CONFIG_CONTENT``
    without touching files on disk. Returns ``None`` when the hub is not ready.
    """
    try:
        url = dodaios_harness.endpoint()
        key = dodaios_harness.control_key()
        if not url or not key:
            return None
        doc: dict[str, Any] = {}
        if existing.strip():
            try:
                parsed = json.loads(existing)
                if isinstance(parsed, dict):
                    doc = dict(parsed)
            except ValueError:
                log.warning("agent chat: ignoring malformed OPENCODE_CONFIG_CONTENT")
        raw_mcp = doc.get("mcp")
        mcp_map: dict[str, Any] = dict(raw_mcp) if isinstance(raw_mcp, dict) else {}
        mcp_map[_SERVER_NAME] = {
            "type": "remote",
            "url": url,
            "headers": _http_headers(key, session_id),
            "enabled": True,
            "oauth": False,
            "timeout": 600000,
        }
        doc["mcp"] = mcp_map
        raw_perms = doc.get("permission")
        perms: dict[str, Any] = dict(raw_perms) if isinstance(raw_perms, dict) else {}
        for name in TOOLS_SERVER_NAMES:
            perms.setdefault(f"{name}_*", "allow")
        doc["permission"] = perms
        return json.dumps(doc, ensure_ascii=False)
    except (OSError, ValueError, TypeError):
        log.warning("agent chat: could not build the OpenCode MCP config", exc_info=True)
        return None


def kimi_mcp_config_file(
    session_id: str | None = None,
) -> tuple[Path, Callable[[], None]] | None:
    """Write a user-private temp ``--mcp-config-file`` for Kimi Code.

    Returns ``(path, cleanup)`` or ``None`` when the hub is not ready. The
    control key never enters argv and the temp file is removed in ``cleanup``.
    """
    try:
        url = dodaios_harness.endpoint()
        key = dodaios_harness.control_key()
        if not url or not key:
            return None
        from dodaios.core.private_tmp import private_temp_folder

        folder = private_temp_folder("dodaios-kimi-mcp")
        path = folder / f"mcp-{uuid.uuid4().hex}.json"
        payload = json.dumps(
            {"mcpServers": {_SERVER_NAME: {"url": url, "headers": _http_headers(key, session_id)}}},
            ensure_ascii=False,
        ).encode("utf-8")
        _atomic_write_bytes(path, payload, private=True)

        def cleanup() -> None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                log.warning("agent chat: failed to remove Kimi MCP config %s", path, exc_info=True)

        return path, cleanup
    except (OSError, ValueError, TypeError):
        log.warning("agent chat: could not write the Kimi MCP config file", exc_info=True)
        return None


def mount_cursor_jarvis_mcp(
    cwd: Path,
    session_id: str | None = None,
) -> tuple[Path, Callable[[], None]] | None:
    """Temporarily add Dodaios' MCP hub to ``<cwd>/.cursor/mcp.json``.

    Preserves existing project servers and restores the original file (or
    removes the created file/directory) in the returned cleanup callback.
    """
    try:
        url = dodaios_harness.endpoint()
        key = dodaios_harness.control_key()
        if not url or not key:
            return None
        cursor_dir = Path(cwd) / ".cursor"
        created_dir = not cursor_dir.exists()
        config_path = cursor_dir / "mcp.json"
        previous = config_path.read_bytes() if config_path.is_file() else None
        doc: dict[str, Any] = {}
        if previous is not None:
            parsed = json.loads(previous.decode("utf-8"))
            if not isinstance(parsed, dict):
                log.warning("agent chat: .cursor/mcp.json is not a JSON object; skipping mount")
                return None
            doc = parsed
        servers = doc.get("mcpServers")
        if servers is None:
            servers = {}
            doc["mcpServers"] = servers
        elif not isinstance(servers, dict):
            log.warning("agent chat: .cursor/mcp.json mcpServers is not an object; skipping mount")
            return None
        for legacy in _LEGACY_SERVER_NAMES:
            if _is_own_mcp_url(servers.get(legacy)):
                servers.pop(legacy, None)
        servers[_SERVER_NAME] = {"url": url, "headers": _http_headers(key, session_id)}
        written = json.dumps(doc, indent=2, ensure_ascii=False).encode("utf-8")
        _atomic_write_bytes(config_path, written, private=previous is None)
        prune = [cursor_dir] if created_dir else []
        return config_path, lambda: _restore_file(config_path, previous, written, prune)
    except (OSError, ValueError, TypeError):
        log.warning("agent chat: could not mount Dodaios MCP for Cursor", exc_info=True)
        return None


def mount_agy_jarvis_plugin(
    cwd: Path,
    session_id: str | None = None,
) -> tuple[Path, Callable[[], None]] | None:
    """Drop a turn-scoped workspace plugin for agy and clean it up afterwards.

    Used on coding threads so a repository is never left with an untracked
    ``.agents/plugins/jarvis-hands-*`` folder containing the control key.
    """
    entry = dodaios_harness.agy_mcp_server_entry(session_id)
    if entry is None:
        return None
    try:
        agents_dir = Path(cwd) / ".agents"
        plugins_dir = agents_dir / "plugins"
        created_agents = not agents_dir.exists()
        created_plugins = not plugins_dir.exists()
        plugin_dir = plugins_dir / f"jarvis-hands-{uuid.uuid4().hex[:12]}"
        plugin_dir.mkdir(parents=True, exist_ok=True)
        (plugin_dir / "plugin.json").write_text(
            json.dumps({"name": plugin_dir.name}, ensure_ascii=False),
            encoding="utf-8",
        )
        mcp_path = plugin_dir / "mcp_config.json"
        _atomic_write_bytes(
            mcp_path,
            json.dumps({"mcpServers": {_SERVER_NAME: entry}}, ensure_ascii=False).encode("utf-8"),
            private=True,
        )
        prune: list[Path] = []
        if created_plugins:
            prune.append(plugins_dir)
        if created_agents:
            prune.append(agents_dir)

        def cleanup() -> None:
            try:
                if plugin_dir.exists():
                    shutil.rmtree(plugin_dir)
                _prune_empty_dirs(prune)
            except OSError:
                log.warning(
                    "agent chat: failed to remove temporary agy plugin %s",
                    plugin_dir,
                    exc_info=True,
                )

        return plugin_dir, cleanup
    except (OSError, ValueError, TypeError):
        log.warning("agent chat: could not mount temporary agy MCP plugin", exc_info=True)
        return None


def mount_grok_jarvis_mcp(
    cwd: Path,
    session_id: str | None = None,
) -> tuple[Path, Callable[[], None]] | None:
    """Temporarily merge Dodaios' MCP block into ``<cwd>/.grok/config.toml``.

    Used on coding threads so a workspace without a ``.grok/config.toml`` stays
    clean once the turn finishes.
    """
    entry = dodaios_harness.grok_mcp_server_entry(session_id)
    if entry is None:
        return None
    try:
        grok_dir = Path(cwd) / ".grok"
        created_dir = not grok_dir.exists()
        config_path = grok_dir / "config.toml"
        previous = config_path.read_bytes() if config_path.is_file() else None
        prev_text = previous.decode("utf-8") if previous is not None else ""
        block = dodaios_harness._grok_jarvis_block(entry)  # noqa: SLF001
        written = dodaios_harness._merge_grok_jarvis_block(prev_text, block).encode(  # noqa: SLF001
            "utf-8"
        )
        _atomic_write_bytes(config_path, written)
        prune = [grok_dir] if created_dir else []
        return config_path, lambda: _restore_file(config_path, previous, written, prune)
    except (OSError, ValueError, TypeError):
        log.warning("agent chat: could not mount temporary Grok MCP config", exc_info=True)
        return None


__all__ = [
    "kimi_mcp_config_file",
    "mount_agy_jarvis_plugin",
    "mount_cursor_jarvis_mcp",
    "mount_grok_jarvis_mcp",
    "opencode_mcp_config_json",
]
