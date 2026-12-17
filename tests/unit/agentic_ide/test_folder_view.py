"""A thread's project with no open workspace is still readable by the side panel.

In the thread layout the IDE's side panel follows the open thread. Its
project may have no workspace open in the grid, so the panel names the folder
with a folder view id; the workspace routes read that folder, and only a
folder of a connected project.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agentic_ide import folder_view, thread_folders
from dodaios.ui.web import agentic_ide_git_routes, agentic_ide_routes, agentic_ide_scm_routes


class _NoWorkspaces:
    """A registry with nothing open: every workspace id is unknown."""

    sessions: list[object] = []

    def get(self, workspace_id: str | None) -> None:
        return None


def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "mit"
    folder.mkdir()
    _git(["init", "-q"], folder)
    _git(["config", "user.email", "test@example.com"], folder)
    _git(["config", "user.name", "Test"], folder)
    (folder / "notes.md").write_text("one\n", encoding="utf-8")
    _git(["add", "notes.md"], folder)
    _git(["commit", "-q", "-m", "init"], folder)
    return folder


@pytest.fixture
def client(project: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [project.resolve()])
    for module in (agentic_ide_routes, agentic_ide_git_routes, agentic_ide_scm_routes):
        monkeypatch.setattr(module, "get_registry", _NoWorkspaces)
    app = FastAPI()
    app.include_router(agentic_ide_routes.router)
    app.include_router(agentic_ide_git_routes.router)
    app.include_router(agentic_ide_scm_routes.router)
    return TestClient(app)


def test_a_view_id_round_trips_its_folder(project: Path, monkeypatch) -> None:
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [project.resolve()])
    view = folder_view.view_id(project)

    assert folder_view.is_view_id(view)
    assert not folder_view.is_view_id("ide_0b055b88ae87")
    assert folder_view.folder_of(view) == project.resolve()
    assert folder_view.folder_of("ide_0b055b88ae87") is None
    assert folder_view.folder_of("folder:%%%") is None


def test_a_folder_of_no_connected_project_is_refused(tmp_path: Path, monkeypatch) -> None:
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [])

    assert folder_view.folder_of(folder_view.view_id(other)) is None


def test_the_folder_tab_lists_the_thread_project(client: TestClient, project: Path) -> None:
    view = folder_view.view_id(project)

    listing = client.get(f"/api/agentic-ide/workspaces/{view}/files").json()

    assert listing["root_name"] == "mit"
    assert "notes.md" in [entry["name"] for entry in listing["entries"]]


def test_changes_search_and_the_editor_read_the_thread_project(
    client: TestClient, project: Path
) -> None:
    (project / "notes.md").write_text("one\ntwo\n", encoding="utf-8")
    view = folder_view.view_id(project)

    changes = client.get(f"/api/agentic-ide/workspaces/{view}/changes").json()
    assert [(item["path"], item["status"]) for item in changes["files"]] == [
        ("notes.md", "modified")
    ]
    text = client.get(f"/api/agentic-ide/workspaces/{view}/text-file", params={"path": "notes.md"})
    assert text.status_code == 200 and "two" in text.json()["text"]
    status = client.get("/api/agentic-ide/git/scm/status", params={"workspace_id": view})
    assert status.status_code == 200


def test_thread_commits_exclude_other_work_and_follow_worktrees(
    client: TestClient, project: Path, tmp_path: Path
) -> None:
    from dodaios.agent_chat.service import AgentChatService
    from dodaios.agent_chat.store import AgentChatStore

    store = AgentChatStore(tmp_path / "chat.sqlite")
    client.app.state.agent_chat = AgentChatService(store, default_cwd=lambda: str(project))
    session = store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(project),
        permission_mode="default",
        surface="agent",
    )
    url = "/api/agentic-ide/git/thread-commits"
    params = {"session_id": session.session_id}
    assert client.get(url, params={"session_id": "missing"}).status_code == 404
    assert client.get(url, params=params).json() == []
    other = tmp_path / "worktree"
    _git(["worktree", "add", "-b", "topic", str(other)], project)
    _git(["commit", "--allow-empty", "-m", "Shared subject"], other)
    sha = (project / ".git/refs/heads/topic").read_text().strip()
    _git(["commit", "--allow-empty", "-m", "Shared subject"], project)
    for call_id, command, output in (
        ("a", "git log", "[main 1234567] Other"),
        ("b", "git commit -m 'Shared subject'", f"[topic {sha[:9]}] Shared subject"),
        ("c", "git commit", f"[topic {sha}] Shared subject"),
        ("d", "git commit", "[topic deadbeef12345678] Missing"),
    ):
        for kind, data in (
            ("tool_call", {"name": "exec_command", "input": {"cmd": command}}),
            ("tool_result", {"output": output}),
        ):
            store.append_event(
                session.session_id,
                {
                    "kind": kind,
                    "ts_ms": session.created_ms,
                    "payload": {"call_id": call_id, **data},
                },
            )
    assert [row["id"] for row in client.get(url, params=params).json()] == [sha]


def test_thread_commits_include_only_own_descendants(
    client: TestClient, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from dodaios.agent_chat import subagent_transcripts, thread_sessions
    from dodaios.agent_chat.service import AgentChatService
    from dodaios.agent_chat.store import AgentChatStore
    from tests.unit.agent_chat.test_subagent_transcripts import (
        CHILD,
        GRANDCHILD,
        OTHER,
        PARENT,
        _item,
        _meta,
        _write,
    )

    store = AgentChatStore(tmp_path / "chat.sqlite")
    svc = AgentChatService(store, default_cwd=lambda: str(project))
    client.app.state.agent_chat = svc
    session = svc.create_session(provider="openai-codex", cwd=str(project), surface="agent")
    store.update_session(session.session_id, vendor_session=PARENT)
    monkeypatch.setattr(subagent_transcripts, "codex_homes", lambda account_id=None: [tmp_path])

    def make_commit(name: str) -> str:
        _git(["checkout", "-q", "-b", name], project)
        _git(["commit", "--allow-empty", "-q", "-m", "Shared subject"], project)
        return (project / ".git/refs/heads" / name).read_text().strip()

    own, inline, child, nested, foreign = (
        make_commit(name) for name in ("own", "inline", "child", "nested", "foreign")
    )

    def call(index: int, ref: str) -> list[dict]:
        return [
            _item(
                index,
                {
                    "type": "function_call",
                    "name": "exec_command",
                    "arguments": json.dumps({"cmd": "git commit"}),
                    "call_id": str(index),
                },
            ),
            _item(
                index + 1,
                {
                    "type": "function_call_output",
                    "call_id": str(index),
                    "output": f"[topic {ref[:10]}] Shared subject",
                },
            ),
        ]

    for thread, parent, sha in (
        (CHILD, PARENT, child),
        (GRANDCHILD, CHILD, nested),
        (OTHER, "unrelated", foreign),
    ):
        _write(
            tmp_path,
            thread,
            [
                _meta(thread, parent, start=3, path="/root/task"),
                *call(1, foreign),
                *call(3, sha),
            ],
        )

    def commits(session_id: str = session.session_id) -> set[str]:
        response = client.get(
            "/api/agentic-ide/git/thread-commits", params={"session_id": session_id}
        )
        assert response.status_code == 200
        return {row["id"] for row in response.json()}

    assert commits() == {child, nested}
    for agent, sha in (("", own), ("inline", inline), ("duplicate", child)):
        for kind, data in (
            ("tool_call", {"name": "RunCommand", "input": {"command": "git commit"}}),
            ("tool_result", {"output": f"[topic {sha}] Shared subject"}),
        ):
            store.append_event(
                session.session_id,
                {
                    "kind": kind,
                    "ts_ms": session.created_ms,
                    "payload": {"call_id": "shared", "agent_id": agent, **data},
                },
            )
    assert commits() == {own, inline, child, nested}
    store.append_event(
        session.session_id,
        {
            "kind": "turn_finished",
            "ts_ms": session.created_ms,
            "payload": {"turn_id": "done"},
        },
    )
    fork = thread_sessions.fork_session(svc, session, runner="test")
    assert store.commit_events(fork.session_id)
    assert commits(fork.session_id) == set()


def test_commit_count_follows_head_beyond_the_first_history_page(
    client: TestClient, project: Path
) -> None:
    params = {"workspace_id": folder_view.view_id(project)}
    url = "/api/agentic-ide/git/scm/commit-count"
    assert client.get(url, params=params).json() == {"count": 1}
    for number in range(6):
        _git(["commit", "--allow-empty", "-q", "-m", f"step {number}"], project)
    assert client.get(url, params=params).json() == {"count": 7}
    _git(["checkout", "-q", "--detach", "HEAD~3"], project)
    assert client.get(url, params=params).json() == {"count": 4}
    _git(["checkout", "-q", "--orphan", "new"], project)
    assert client.get(url, params=params).json() == {"count": 0}


def test_pane_routes_answer_empty_for_a_folder_view(client: TestClient, project: Path) -> None:
    view = folder_view.view_id(project)

    gate = client.get("/api/agentic-ide/git/done-gate", params={"workspace_id": view})
    github = client.get(
        "/api/agentic-ide/git/session-status", params={"workspace_id": view, "instant": True}
    )

    assert gate.json() == {"panes": {}}
    assert github.json()["panes"] == {}


def test_a_view_of_an_unconnected_folder_is_not_found(client: TestClient, tmp_path: Path) -> None:
    other = tmp_path / "secret"
    other.mkdir()
    (other / "key.txt").write_text("x", encoding="utf-8")
    view = folder_view.view_id(other)

    assert client.get(f"/api/agentic-ide/workspaces/{view}/files").status_code == 404
    assert (
        client.get(
            "/api/agentic-ide/git/scm/commit-count", params={"workspace_id": view}
        ).status_code
        == 404
    )
    assert (
        client.get("/api/agentic-ide/git/scm/status", params={"workspace_id": view}).status_code
        == 404
    )


def test_external_worktree_needs_an_independent_grant(
    project: Path, tmp_path: Path, monkeypatch
) -> None:
    worktree = tmp_path / "mit-feature"
    _git(["worktree", "add", "-q", "-b", "feature", str(worktree)], project)
    roots = [project.resolve()]
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: roots)
    view = folder_view.view_id(worktree)
    assert folder_view.folder_of(view) is None
    roots.append(worktree.resolve())
    assert folder_view.folder_of(view) == worktree.resolve()
    roots.pop()
    assert folder_view.folder_of(view) is None
