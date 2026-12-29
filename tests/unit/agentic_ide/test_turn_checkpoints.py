"""Unit tests for per-turn git checkpoints and revert routes."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agentic_ide.git_ops import GitError
from dodaios.agentic_ide.turn_checkpoints import (
    CHECKPOINT_REF_PREFIX,
    capture_turn_checkpoint,
    checkpoint_ref_for,
    diff_checkpoint_to_head,
    get_turn_checkpoint_diff,
    list_checkpoints,
    restore_checkpoint,
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.ui.web.checkpoint_routes import router as checkpoint_router


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    return res.stdout


def _init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init")
    _git(path, "config", "user.name", "Test User")
    _git(path, "config", "user.email", "test@example.com")
    (path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    _git(path, "add", "app.py")
    _git(path, "commit", "-m", "initial")
    return path


def test_non_git_folder_returns_none_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Stop git from walking up into the enclosing Dodaios repo when --basetemp lives inside it.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    plain = tmp_path / "not-a-repo"
    plain.mkdir()
    (plain / "note.txt").write_text("hello", encoding="utf-8")

    assert capture_turn_checkpoint(plain, "sess-1", "turn-1") is None
    assert list_checkpoints(plain, "sess-1") == []
    assert diff_checkpoint_to_head(plain, checkpoint_ref_for("sess-1", "turn-1")) == []
    with pytest.raises(GitError) as exc_info:
        restore_checkpoint(plain, checkpoint_ref_for("sess-1", "turn-1"))
    assert exc_info.value.code == "not_repo"


def test_capture_list_diff_and_restore_with_safety_ref(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")

    # Stage a separate change to verify the user's staging area stays untouched.
    (repo / "staged.txt").write_text("staged-content\n", encoding="utf-8")
    _git(repo, "add", "staged.txt")

    # Turn 1 edits tracked app.py and adds untracked helper.py.
    (repo / "app.py").write_text("print('v2')\n", encoding="utf-8")
    (repo / "helper.py").write_text("def help_me(): return 1\n", encoding="utf-8")

    cp1 = capture_turn_checkpoint(repo, "sess/alpha", "turn:1")
    assert cp1 is not None
    assert cp1.ref == "refs/dodaios/checkpoints/sess-alpha/turn-turn-1"
    assert cp1.files_changed == 3  # app.py, helper.py, staged.txt vs HEAD
    # User's staging area is untouched and no branch was created.
    assert "staged.txt" in _git(repo, "diff", "--cached", "--name-only")
    raw_branches = _git(repo, "for-each-ref", "--format=%(refname)", "refs/heads/")
    branches = [b.strip() for b in raw_branches.splitlines()]
    assert all("checkpoints" not in b for b in branches)

    # Turn 2 modifies app.py again and creates an extra file that did not exist at turn 1.
    (repo / "app.py").write_text("print('v3')\n", encoding="utf-8")
    (repo / "nested").mkdir()
    (repo / "nested" / "extra.py").write_text("extra = True\n", encoding="utf-8")
    (repo / "helper.py").unlink()

    cp2 = capture_turn_checkpoint(repo, "sess/alpha", "turn:2")
    assert cp2 is not None

    listed = list_checkpoints(repo, "sess/alpha")
    assert {c.turn_id for c in listed} == {"turn:1", "turn:2"}

    # Diff against cp1 shows app.py, helper.py, and nested/extra.py.
    would_change = diff_checkpoint_to_head(repo, cp1.ref)
    assert set(would_change) == {"app.py", "helper.py", "nested/extra.py"}

    # Restore to cp1 with safety ref.
    restored = restore_checkpoint(repo, cp1.ref, create_safety_ref=True)
    assert restored.safety_ref is not None
    assert restored.safety_ref.startswith(f"{CHECKPOINT_REF_PREFIX}sess-alpha/pre-revert-")
    assert set(restored.files_restored) == {"app.py", "helper.py", "nested/extra.py"}
    assert (repo / "app.py").read_text(encoding="utf-8") == "print('v2')\n"
    assert (repo / "helper.py").read_text(encoding="utf-8") == "def help_me(): return 1\n"
    assert not (repo / "nested" / "extra.py").exists()

    # The safety ref lets the user undo the revert completely.
    undone = restore_checkpoint(repo, restored.safety_ref, create_safety_ref=False)
    assert undone.safety_ref is None
    assert (repo / "app.py").read_text(encoding="utf-8") == "print('v3')\n"
    assert (repo / "nested" / "extra.py").read_text(encoding="utf-8") == "extra = True\n"
    assert not (repo / "helper.py").exists()


def test_restore_rejects_invalid_and_missing_refs(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    with pytest.raises(GitError) as bad_ref:
        restore_checkpoint(repo, "refs/heads/main")
    assert bad_ref.value.code == "invalid"

    with pytest.raises(GitError) as missing_ref:
        restore_checkpoint(repo, checkpoint_ref_for("sess-1", "missing"))
    assert missing_ref.value.code == "not_found"


@dataclass
class _FakeSession:
    session_id: str
    cwd: str


class _FakeStore:
    def __init__(self, sessions: dict[str, _FakeSession]) -> None:
        self._sessions = sessions

    def get_session(self, session_id: str) -> _FakeSession | None:
        return self._sessions.get(session_id)


class _FakeAgentChatService:
    def __init__(self, sessions: dict[str, _FakeSession]) -> None:
        self.store = _FakeStore(sessions)
        self.emitted: list[tuple[str, dict[str, Any]]] = []
        self.running: set[str] = set()

    def is_running(self, session_id: str) -> bool:
        return session_id in self.running

    async def _emit(self, session_id: str, event: dict[str, Any]) -> None:
        self.emitted.append((session_id, event))


def test_checkpoint_routes_list_and_revert(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    (repo / "app.py").write_text("print('turn-1')\n", encoding="utf-8")
    cp = capture_turn_checkpoint(repo, "s-1", "t-1")
    assert cp is not None

    # Mutate file after checkpoint.
    (repo / "app.py").write_text("print('turn-2')\n", encoding="utf-8")

    app = FastAPI()
    app.include_router(checkpoint_router)
    svc = _FakeAgentChatService({"s-1": _FakeSession(session_id="s-1", cwd=str(repo))})
    app.state.agent_chat = svc

    client = TestClient(app)

    # List checkpoints shows 1 file to restore.
    resp = client.get("/api/agent-chat/sessions/s-1/checkpoints")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["checkpoints"]) == 1
    assert body["checkpoints"][0]["turn_id"] == "t-1"
    assert body["checkpoints"][0]["files_to_restore"] == ["app.py"]

    # Chat-only revert leaves file untouched and emits checkpoint_reverted.
    resp_chat = client.post(
        "/api/agent-chat/sessions/s-1/checkpoints/revert",
        json={"turn_id": "t-1", "restore_code": False},
    )
    assert resp_chat.status_code == 200
    assert (repo / "app.py").read_text(encoding="utf-8") == "print('turn-2')\n"
    assert svc.emitted[-1][1]["kind"] == "checkpoint_reverted"
    assert svc.emitted[-1][1]["payload"]["restore_code"] is False

    # Full revert restores file and creates safety_ref.
    resp_code = client.post(
        "/api/agent-chat/sessions/s-1/checkpoints/revert",
        json={"turn_id": "t-1", "restore_code": True},
    )
    assert resp_code.status_code == 200
    data = resp_code.json()
    assert data["ok"] is True
    assert data["restored_count"] == 1
    assert data["safety_ref"].startswith(f"{CHECKPOINT_REF_PREFIX}s-1/pre-revert-")
    assert (repo / "app.py").read_text(encoding="utf-8") == "print('turn-1')\n"
    assert svc.emitted[-1][1]["kind"] == "checkpoint_reverted"
    assert svc.emitted[-1][1]["payload"]["restore_code"] is True


def test_routes_name_the_files_a_checkpoint_lacks(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _git(repo, "config", "filter.own.clean", "tr a-z A-Z")
    (repo / ".git" / "info" / "attributes").write_text("*.key filter=own\n", encoding="utf-8")
    (repo / "a.key").write_text("text\n", encoding="utf-8")
    assert capture_turn_checkpoint(repo, "s-1", "t-1") is not None
    app = FastAPI()
    app.include_router(checkpoint_router)
    svc = _FakeAgentChatService({"s-1": _FakeSession(session_id="s-1", cwd=str(repo))})
    app.state.agent_chat = svc
    client = TestClient(app)
    path = "/api/agent-chat/sessions/s-1/checkpoints"

    assert client.get(f"{path}/t-1/diff").json()["left_out"] == ["a.key"]
    (repo / "a.key").write_text("edit\n", encoding="utf-8")
    done = client.post(f"{path}/revert", json={"turn_id": "t-1"}).json()
    assert (done["files_restored"], done["not_restored"]) == ([], ["a.key"])
    assert svc.emitted[-1][1]["payload"]["not_restored"] == ["a.key"]
    assert (repo / "a.key").read_text(encoding="utf-8") == "edit\n"


def test_get_turn_checkpoint_diff_isolates_each_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path / "repo")

    # Turn 1 edits file A (app.py).
    (repo / "app.py").write_text("print('v1')\nprint('from-turn-1')\n", encoding="utf-8")
    cp1 = capture_turn_checkpoint(repo, "sess-diff", "turn-1")
    assert cp1 is not None

    # Turn 2 creates file B (feature.py) while leaving app.py at Turn 1's state.
    (repo / "feature.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    cp2 = capture_turn_checkpoint(repo, "sess-diff", "turn-2")
    assert cp2 is not None

    # Turn 1 diff compares against its parent commit (cp1.ref^) and shows only app.py.
    diff1 = get_turn_checkpoint_diff(repo, "sess-diff", "turn-1")
    assert diff1.turn_id == "turn-1"
    assert diff1.ref == cp1.ref
    assert diff1.base_ref == f"{cp1.ref}^"
    assert [(f.path, f.added, f.removed) for f in diff1.files] == [("app.py", 1, 0)]
    assert "+print('from-turn-1')" in diff1.patch
    assert "feature.py" not in diff1.patch
    assert diff1.truncated is False

    # Turn 2 diff compares against cp1.ref and shows ONLY feature.py (never app.py).
    diff2 = get_turn_checkpoint_diff(repo, "sess-diff", "turn-2")
    assert diff2.turn_id == "turn-2"
    assert diff2.ref == cp2.ref
    assert diff2.base_ref == cp1.ref
    assert [(f.path, f.added, f.removed) for f in diff2.files] == [("feature.py", 2, 0)]
    assert "+def greet():" in diff2.patch
    assert "app.py" not in diff2.patch
    assert diff2.truncated is False

    # Truncation caps patch length while preserving full file stats.
    capped = get_turn_checkpoint_diff(repo, "sess-diff", "turn-2", max_chars=24)
    assert capped.truncated is True
    assert len(capped.patch) == 24
    assert [f.path for f in capped.files] == ["feature.py"]

    # Missing turn raises not_found; non-git folder raises not_repo.
    with pytest.raises(GitError) as missing_exc:
        get_turn_checkpoint_diff(repo, "sess-diff", "no-such-turn")
    assert missing_exc.value.code == "not_found"

    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(GitError) as non_repo_exc:
        get_turn_checkpoint_diff(plain, "sess-diff", "turn-1")
    assert non_repo_exc.value.code == "not_repo"


def test_checkpoint_diff_route_returns_turn_scoped_diff(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")

    (repo / "app.py").write_text("print('turn-1')\n", encoding="utf-8")
    cp1 = capture_turn_checkpoint(repo, "s-diff", "t-1")
    assert cp1 is not None

    (repo / "only_t2.py").write_text("VALUE = 42\n", encoding="utf-8")
    cp2 = capture_turn_checkpoint(repo, "s-diff", "t-2")
    assert cp2 is not None

    app = FastAPI()
    app.include_router(checkpoint_router)
    svc = _FakeAgentChatService({"s-diff": _FakeSession(session_id="s-diff", cwd=str(repo))})
    app.state.agent_chat = svc
    client = TestClient(app)

    resp = client.get("/api/agent-chat/sessions/s-diff/checkpoints/t-2/diff")
    assert resp.status_code == 200
    body = resp.json()
    assert body["turn_id"] == "t-2"
    assert body["ref"] == cp2.ref
    assert body["base_ref"] == cp1.ref
    assert body["files"] == [{"path": "only_t2.py", "added": 1, "removed": 0}]
    assert "+VALUE = 42" in body["patch"]
    assert "app.py" not in body["patch"]
    assert body["truncated"] is False

    # Missing turn and missing session return 404.
    assert client.get("/api/agent-chat/sessions/s-diff/checkpoints/unknown/diff").status_code == 404
    assert client.get("/api/agent-chat/sessions/missing/checkpoints/t-2/diff").status_code == 404
