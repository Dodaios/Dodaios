"""Multi-CLI MCP importer: discovery, normalization, self-loop protection and routes."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.mcp import importers
from dodaios.mcp import state as mcp_state
from dodaios.mcp.registry import MCPRegistry
from dodaios.ui.web.mcp_routes import router as mcp_router


def _isolate(monkeypatch, tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    appdata = tmp_path / "appdata"
    appdata.mkdir()
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("JARVIS_MCP_CONFIG", raising=False)
    monkeypatch.setattr(mcp_state, "MCP_JSON_PATH", tmp_path / "project" / "mcp.json")
    monkeypatch.setattr(importers, "_home", lambda: home)
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    return home


def test_discover_and_import_across_json_toml_and_opencode(monkeypatch, tmp_path: Path) -> None:
    home = _isolate(monkeypatch, tmp_path)

    # Claude Code (~/.claude.json) with stdio + self-loop Dodaios entry (must be skipped)
    (home / ".claude.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "filesystem": {"command": "npx", "args": ["-y", "@mcp/fs"], "env": {"A": "1"}},
                    "dodaios": {"type": "http", "url": "http://127.0.0.1:47821/api/control/mcp/"},
                    "current_self": {
                        "type": "http",
                        "url": "http://127.0.0.1:47821/api/control/assistant-tools/",
                    },
                    "dodaios-agents": {
                        "command": "python",
                        "args": ["-m", "dodaios.mcp.agents.bridge"],
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    # Codex (~/.codex/config.toml) with stdio + HTTP + bearer_token_env_var
    (home / ".codex").mkdir(parents=True)
    (home / ".codex" / "config.toml").write_text(
        "\n".join(
            [
                "[mcp_servers.postgres]",
                'command = "uvx"',
                'args = ["mcp-postgres"]',
                "",
                "[mcp_servers.linear]",
                'url = "https://mcp.linear.app/mcp"',
                'bearer_token_env_var = "LINEAR_TOKEN"',
                "",
                "[mcp_servers.self_loop]",
                'url = "http://127.0.0.1:47821/api/control/mcp/agents"',
            ]
        ),
        encoding="utf-8",
    )

    # Antigravity (~/.gemini/antigravity/mcp_config.json) using serverUrl
    (home / ".gemini" / "antigravity").mkdir(parents=True)
    (home / ".gemini" / "antigravity" / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "blender": {"command": "uvx", "args": ["blender-mcp"]},
                    "remote_docs": {"serverUrl": "https://docs.example.test/mcp"},
                }
            }
        ),
        encoding="utf-8",
    )

    # OpenCode (~/.config/opencode/opencode.json) with local + remote
    (home / ".config" / "opencode").mkdir(parents=True)
    (home / ".config" / "opencode" / "opencode.json").write_text(
        json.dumps(
            {
                "mcp": {
                    "local_search": {
                        "type": "local",
                        "command": ["npx", "-y", "search-mcp"],
                        "environment": {"SEARCH_KEY": "$SEARCH_KEY"},
                    },
                    "remote_wiki": {
                        "type": "remote",
                        "url": "https://wiki.example.test/mcp",
                        "headers": {
                            "Authorization": "Bearer literal-test-secret",
                            "X-Env": "$DOCS_TOKEN",
                        },
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    # Pre-existing server in Dodaios must not be overwritten.
    mcp_state.save_config(
        {"mcpServers": {"blender": {"command": "my-custom-blender", "enabled": True}}}
    )

    reports = {r.id: r for r in importers.discover_cli_sources()}
    assert reports["claude-code"].found is True
    assert (reports["claude-code"].server_count, reports["claude-code"].new_count) == (1, 1)
    assert (reports["codex"].server_count, reports["codex"].new_count) == (2, 2)
    assert (reports["antigravity"].server_count, reports["antigravity"].new_count) == (2, 1)
    assert (reports["opencode"].server_count, reports["opencode"].new_count) == (2, 2)
    assert reports["cursor"].found is False

    count, added, skipped, used, _note, code, params = importers.import_from_clis_coded()
    assert count == 6
    assert set(added) == {
        "filesystem",
        "postgres",
        "linear",
        "remote_docs",
        "local_search",
        "remote_wiki",
    }
    assert skipped == 1
    assert code == "imported_with_skipped"
    assert params["added"] == "6" and params["skipped"] == "1"
    assert {"Claude Code", "Codex", "Antigravity", "OpenCode"} <= set(used)

    saved = mcp_state.load_config()["mcpServers"]
    # Existing entry preserved untouched.
    assert saved["blender"] == {"command": "my-custom-blender", "enabled": True}
    # Self-loop entries never imported.
    assert "dodaios" not in saved
    assert "current_self" not in saved
    assert "dodaios-agents" not in saved
    assert "self_loop" not in saved
    # Newly imported servers start disabled and keep secret placeholders.
    assert saved["linear"]["headers"]["Authorization"] == "Bearer $LINEAR_TOKEN"
    assert saved["linear"]["enabled"] is False
    assert saved["remote_docs"]["url"] == "https://docs.example.test/mcp"
    assert saved["remote_wiki"]["headers"] == {"X-Env": "$DOCS_TOKEN"}
    assert saved["filesystem"]["env"] == {}
    assert "literal-test-secret" not in json.dumps(saved)
    assert saved["local_search"]["command"] == "npx"
    assert saved["local_search"]["args"] == ["-y", "search-mcp"]
    assert saved["local_search"]["env"] == {"SEARCH_KEY": "$SEARCH_KEY"}

    # Re-importing reports all_skipped.
    count2, added2, skipped2, _used2, _note2, code2, _params2 = importers.import_from_clis_coded()
    assert (count2, added2, skipped2, code2) == (0, [], 7, "all_skipped")


def test_import_note_codes_for_empty_cases(monkeypatch, tmp_path: Path) -> None:
    home = _isolate(monkeypatch, tmp_path)
    assert importers.import_from_clis_coded()[5] == "no_sources"

    (home / ".cursor").mkdir(parents=True)
    (home / ".cursor" / "mcp.json").write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    assert importers.import_from_clis_coded(["cursor"])[5] == "no_servers"


def test_mcp_routes_expose_import_sources_and_register_imported_specs(
    monkeypatch, tmp_path: Path
) -> None:
    home = _isolate(monkeypatch, tmp_path)
    (home / ".cursor").mkdir(parents=True)
    (home / ".cursor" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"unity": {"command": "uvx", "args": ["unity-mcp"]}}}),
        encoding="utf-8",
    )

    app = FastAPI()
    registry = MCPRegistry()
    app.state.mcp_registry = registry
    app.include_router(mcp_router)
    client = TestClient(app)

    res_sources = client.get("/api/mcps/import-sources")
    assert res_sources.status_code == 200
    by_id = {row["id"]: row for row in res_sources.json()["sources"]}
    assert by_id["cursor"]["found"] is True
    assert by_id["cursor"]["new_count"] == 1

    res_import = client.post("/api/mcps/import-from-clis", json={"sources": ["cursor"]})
    assert res_import.status_code == 200
    body = res_import.json()
    assert body["ok"] is True
    assert body["count"] == 1
    assert body["added"] == ["unity"]
    assert body["note_code"] == "imported"
    assert registry.get_spec("unity") is not None
