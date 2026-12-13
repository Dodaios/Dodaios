"""``import_claude_desktop_coded`` names each English note with a stable code."""

from __future__ import annotations

import json
import sys

from dodaios.mcp import state


def _isolate(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("JARVIS_MCP_CONFIG", raising=False)
    monkeypatch.setattr(state, "MCP_JSON_PATH", tmp_path / "project" / "mcp.json")


def test_missing_appdata_has_a_code(monkeypatch, tmp_path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("APPDATA", raising=False)
    count, added, note, code, params = state.import_claude_desktop_coded()
    assert (count, added, code, params) == (0, [], "appdata_missing", {})
    assert note == "APPDATA variable not set."


def test_missing_config_names_the_path(monkeypatch, tmp_path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    _count, _added, note, code, params = state.import_claude_desktop_coded()
    assert code == "config_not_found"
    assert params["path"] in note


def test_import_counts_added_and_skipped(monkeypatch, tmp_path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    appdata = tmp_path / "appdata"
    (appdata / "Claude").mkdir(parents=True)
    (appdata / "Claude" / "claude_desktop_config.json").write_text(
        json.dumps({"mcpServers": {"one": {"command": "a"}, "two": {"command": "b"}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("APPDATA", str(appdata))
    state.save_config({"mcpServers": {"two": {"command": "b", "enabled": False}}})

    count, added, note, code, params = state.import_claude_desktop_coded()

    assert (count, added) == (1, ["one"])
    assert code == "imported_with_skipped"
    assert params == {"added": "1", "skipped": "1"}
    assert note == "1 new servers imported, 1 skipped (already exist)."
    # The legacy three-value API is unchanged.
    assert state.import_claude_desktop()[2] == "0 new servers imported, 2 skipped (already exist)."


def test_import_resolves_macos_and_linux_paths_and_url_servers(monkeypatch, tmp_path) -> None:
    _isolate(monkeypatch, tmp_path)
    # macOS path
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(state.Path, "home", staticmethod(lambda: tmp_path / "home"))
    mac_cfg = (
        tmp_path
        / "home"
        / "Library"
        / "Application Support"
        / "Claude"
        / "claude_desktop_config.json"
    )
    mac_cfg.parent.mkdir(parents=True)
    mac_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "remote-http": {
                        "type": "http",
                        "url": "https://mcp.example.test/http",
                        "headers": {"Authorization": "Bearer $TOK"},
                    },
                    "remote-sse": {
                        "type": "sse",
                        "url": "https://mcp.example.test/sse",
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    count, added, _note, code, _params = state.import_claude_desktop_coded()
    assert (count, code) == (2, "imported")
    assert set(added) == {"remote-http", "remote-sse"}
    saved = state.load_config()["mcpServers"]
    assert saved["remote-http"]["transport"] == "http"
    assert saved["remote-http"]["url"] == "https://mcp.example.test/http"
    assert saved["remote-http"]["headers"] == {"Authorization": "Bearer $TOK"}
    assert saved["remote-http"]["enabled"] is False
    assert saved["remote-sse"]["transport"] == "sse"
    assert saved["remote-sse"]["url"] == "https://mcp.example.test/sse"

    # Linux XDG_CONFIG_HOME path
    monkeypatch.setattr(sys, "platform", "linux")
    xdg = tmp_path / "xdg"
    (xdg / "Claude").mkdir(parents=True)
    (xdg / "Claude" / "claude_desktop_config.json").write_text(
        json.dumps({"mcpServers": {"linux-srv": {"url": "https://linux.example.test/mcp"}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))

    count2, added2, _note2, code2, _params2 = state.import_claude_desktop_coded()
    assert (count2, added2, code2) == (1, ["linux-srv"], "imported")
    saved2 = state.load_config()["mcpServers"]
    assert saved2["linux-srv"]["transport"] == "http"
    assert saved2["linux-srv"]["url"] == "https://linux.example.test/mcp"
