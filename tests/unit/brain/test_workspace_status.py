"""workspace_status tool: localized read-only git/workspace answers."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from dodaios.brain import workspace_status as ws
from dodaios.core.protocols import ExecutionContext


def _ctx(utterance: str = "git status") -> ExecutionContext:
    return ExecutionContext(
        trace_id=uuid4(), user_utterance=utterance, config={}, memory_read=None
    )


@pytest.mark.asyncio
async def test_no_workspace_open_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws, "_active_folder", lambda: None)
    result = await ws.WorkspaceStatusTool().execute({}, _ctx())
    assert result.success
    assert "repository" in str(result.output)


@pytest.mark.asyncio
async def test_clean_repo_reports_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws, "_active_folder", lambda: Path("/repo"))

    async def fake_git(folder: Path) -> Any:
        return "main", {"staged": 0, "modified": 0, "untracked": 0}

    monkeypatch.setattr(ws, "_git_status", fake_git)
    result = await ws.WorkspaceStatusTool().execute({}, _ctx())
    assert result.success
    assert "main" in str(result.output)
    assert "clean" in str(result.output)


@pytest.mark.asyncio
async def test_dirty_repo_counts_files(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws, "_active_folder", lambda: Path("/repo"))

    async def fake_git(folder: Path) -> Any:
        return "dev", {"staged": 1, "modified": 2, "untracked": 3}

    monkeypatch.setattr(ws, "_git_status", fake_git)
    result = await ws.WorkspaceStatusTool().execute({}, _ctx("what is the git status"))
    assert result.success
    assert "dev" in str(result.output)
    assert "2" in str(result.output) and "3" in str(result.output)


@pytest.mark.asyncio
async def test_not_a_repo_is_honest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws, "_active_folder", lambda: Path("/plain"))

    async def fake_git(folder: Path) -> Any:
        return "not_repo"

    monkeypatch.setattr(ws, "_git_status", fake_git)
    result = await ws.WorkspaceStatusTool().execute({}, _ctx())
    assert result.success
    assert "not a git repository" in str(result.output)


@pytest.mark.asyncio
async def test_workspaces_section_lists_open(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Reg:
        def workspaces(self) -> list[dict[str, Any]]:
            return [{"name": "api", "folder": "/a"}, {"name": "web", "folder": "/b"}]

    import dodaios.agentic_ide.session as session_mod

    monkeypatch.setattr(session_mod, "get_registry", lambda: _Reg())
    result = await ws.WorkspaceStatusTool().execute(
        {"section": "workspaces"}, _ctx("which workspaces are open")
    )
    assert result.success
    assert "api" in str(result.output) and "web" in str(result.output)


@pytest.mark.asyncio
async def test_workspaces_section_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Reg:
        def workspaces(self) -> list[dict[str, Any]]:
            return []

    import dodaios.agentic_ide.session as session_mod

    monkeypatch.setattr(session_mod, "get_registry", lambda: _Reg())
    result = await ws.WorkspaceStatusTool().execute(
        {"section": "workspaces"}, _ctx("list workspaces")
    )
    assert result.success
    assert "No workspaces" in str(result.output)


def test_german_output_when_asked_in_german(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ws._phrase("ws_git_clean", "de", branch="main") == (
        "Auf Branch main: der Workspace ist sauber."  # i18n-allow
    )
