"""Unit tests for the Agentic IDE control-plane MCP tools and routes."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agentic_ide import control_plane_mcp
from dodaios.ui.web.control_plane_mcp_routes import router as control_plane_router


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(control_plane_router)
    return TestClient(app)


class TestControlPlaneToolsCatalog:
    def test_lists_all_three_mcp_tools(self) -> None:
        tools = control_plane_mcp.list_control_plane_tools()
        names = [tool["name"] for tool in tools]
        assert names == [
            "dodaios_project_read",
            "dodaios_project_run_action",
            "dodaios_visual_verify",
        ]
        for tool in tools:
            assert tool["description"]
            assert tool["inputSchema"]["type"] == "object"


class TestProjectReadAndRunAction:
    @pytest.fixture(autouse=True)
    def connected_project(self, tmp_path, monkeypatch):
        monkeypatch.setattr("dodaios.agentic_ide.thread_folders._known_roots", lambda: [tmp_path])

    def test_project_read_returns_scripts_and_git_summary(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "dodaios.json").write_text(
            json.dumps(
                {
                    "setup": ["echo setup"],
                    "actions": [{"id": "hello", "label": "Say Hello", "command": "echo hi"}],
                }
            ),
            encoding="utf-8",
        )
        fake_git = SimpleNamespace(
            git_available=True,
            is_repo=True,
            branch="feature/control-plane",
            detached=False,
            default_branch="main",
            upstream="origin/feature/control-plane",
            ahead=1,
            behind=0,
            staged=1,
            unstaged=0,
            untracked=2,
            conflicted=0,
            unchecked=0,
            dirty=True,
            is_worktree=True,
        )
        monkeypatch.setattr(control_plane_mcp.git_ops, "inspect", lambda _folder: fake_git)

        result = control_plane_mcp.call_control_plane_tool(
            "dodaios_project_read", {"folder": str(tmp_path)}
        )

        assert result["ok"] is True
        assert result["project_scripts"]["source"] == "dodaios.json"
        assert result["project_scripts"]["actions"][0]["id"] == "hello"
        assert result["git"]["is_repo"] is True
        assert result["git"]["branch"] == "feature/control-plane"
        assert result["git"]["dirty"] is True
        assert result["git"]["is_worktree"] is True

    def test_project_read_handles_missing_folder(self, tmp_path: Path) -> None:
        missing = tmp_path / "does-not-exist"
        result = control_plane_mcp.call_control_plane_tool(
            "dodaios_project_read", {"folder": str(missing)}
        )
        assert result["ok"] is False
        assert "does not exist" in result["error"].lower()

    def test_project_run_action_executes_configured_script(self, tmp_path: Path) -> None:
        cmd = f'"{sys.executable}" -c "print(\'control-plane-ok\')"'
        (tmp_path / "t3.json").write_text(
            json.dumps({"actions": [{"id": "ping", "label": "Ping", "command": cmd}]}),
            encoding="utf-8",
        )

        result = control_plane_mcp.call_control_plane_tool(
            "dodaios_project_run_action",
            {"folder": str(tmp_path), "action_id": "ping"},
        )

        assert result["ok"] is True
        assert result["action_id"] == "ping"
        assert result["result"]["returncode"] == 0
        assert "control-plane-ok" in result["result"]["stdout"]

    def test_project_run_action_reports_missing_action(self, tmp_path: Path) -> None:
        (tmp_path / "dodaios.json").write_text(json.dumps({"actions": []}), encoding="utf-8")

        result = control_plane_mcp.call_control_plane_tool(
            "dodaios_project_run_action",
            {"folder": str(tmp_path), "action_id": "unknown"},
        )

        assert result["ok"] is False
        assert "unknown" in result["error"]


class TestVisualVerify:
    def test_valid_theme_aware_html_passes_cleanly(self) -> None:
        html = (
            '<div style="color:var(--fg);background:var(--surface)">'
            "<h2>Build Health</h2><p>All 12 checks passed.</p></div>"
        )
        result = control_plane_mcp.call_control_plane_tool("dodaios_visual_verify", {"html": html})
        assert result["ok"] is True
        assert result["issues"] == []
        assert result["warnings"] == []
        assert result["stats"]["theme_aware"] is True
        assert result["stats"]["has_scripts"] is False

    def test_valid_svg_without_theme_tokens_warns_about_theme(self) -> None:
        svg = '<svg viewBox="0 0 120 40"><rect width="120" height="40" fill="#222"/></svg>'
        result = control_plane_mcp.verify_visual_html(svg)
        assert result["ok"] is True
        assert result["issues"] == []
        assert result["stats"]["is_svg"] is True
        assert any("theme CSS variables" in w for w in result["warnings"])

    def test_external_script_is_flagged(self) -> None:
        html = (
            '<div style="color:var(--fg)">Chart</div>'
            '<script src="https://cdn.example.com/chart.js"></script>'
        )
        result = control_plane_mcp.verify_visual_html(html)
        assert result["ok"] is False
        assert any("External <script src>" in issue for issue in result["issues"])
        assert result["stats"]["has_scripts"] is True

    def test_oversized_html_fails_size_budget(self) -> None:
        filler = "x" * (control_plane_mcp.MAX_VISUAL_BYTES + 64)
        payload = f'<div style="color:var(--fg)">{filler}</div>'
        result = control_plane_mcp.verify_visual_html(payload)
        assert result["ok"] is False
        assert any("size budget" in issue for issue in result["issues"])

    def test_unbalanced_tags_report_structural_issue(self) -> None:
        html = '<div style="color:var(--fg)"><section><span>broken</div>'
        result = control_plane_mcp.verify_visual_html(html)
        assert result["ok"] is False
        assert any("Unclosed" in issue for issue in result["issues"])


class TestUnknownToolAndRoutes:
    def test_unknown_tool_raises_key_error(self) -> None:
        with pytest.raises(KeyError, match="Unknown control-plane tool"):
            control_plane_mcp.call_control_plane_tool("dodaios_does_not_exist", {})

    def test_http_routes_list_verify_and_call(self) -> None:
        client = _make_client()

        tools_resp = client.get("/api/agentic-ide/control-plane/tools")
        assert tools_resp.status_code == 200
        assert tools_resp.json()["count"] == 3

        verify_resp = client.post(
            "/api/agentic-ide/control-plane/verify-visual",
            json={"html": '<div style="color:var(--fg)">OK</div>'},
        )
        assert verify_resp.status_code == 200
        assert verify_resp.json()["ok"] is True

        unknown_resp = client.post(
            "/api/agentic-ide/control-plane/call",
            json={"tool": "nope", "arguments": {}},
        )
        assert unknown_resp.status_code == 404

        invalid_resp = client.post(
            "/api/agentic-ide/control-plane/call",
            json={"tool": "dodaios_visual_verify", "arguments": {}},
        )
        assert invalid_resp.status_code == 422


def test_http_project_calls_are_scoped_to_open_folders(tmp_path, monkeypatch):
    from dodaios.agentic_ide import thread_folders

    project = tmp_path / "workspace"
    project.mkdir()
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [project])
    client = _make_client()
    route = "/api/agentic-ide/control-plane/call"
    for tool in ("dodaios_project_read", "dodaios_project_run_action"):
        body = {"tool": tool, "arguments": {"folder": str(tmp_path), "action_id": "missing"}}
        assert client.post(route, json=body).status_code == 403
    result = client.post(route, json={
        "tool": "dodaios_project_read", "arguments": {"folder": str(project)},
    })
    assert result.status_code == 200 and result.json()["folder"] == str(project.resolve())


@pytest.mark.parametrize("tool", ["dodaios_project_read", "dodaios_project_run_action"])
def test_direct_project_tools_require_a_current_folder_grant(tool, tmp_path, monkeypatch):
    monkeypatch.setattr("dodaios.agentic_ide.thread_folders._known_roots", lambda: [])
    result = control_plane_mcp.call_control_plane_tool(
        tool, {"folder": str(tmp_path), "action_id": "unavailable"}
    )
    assert result["ok"] is False
    assert "approved" in result["error"]
