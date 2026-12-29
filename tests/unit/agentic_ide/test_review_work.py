"""Coding sessions are reviewable with no PR, and a shared main is never their diff."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import code_review, github_link, review_work
from dodaios.agentic_ide.session_branches import PaneBranchRecord
from dodaios.ui.web.code_review_routes import router
from tests.fakes.canary_repository import git as plain_git


def test_index_includes_every_thread_without_github(monkeypatch: pytest.MonkeyPatch) -> None:
    store = AgentChatStore()
    for i in range(63):
        session = store.create_session(
            provider="local",
            model="base",
            effort="",
            cwd="",
            title=f"Work {i}",
            surface="agent",
        )
        if i:
            store.append_event(
                session.session_id,
                {
                    "kind": "user_message",
                    "ts_ms": session.created_ms,
                    "payload": {"text": f"Work {i}", "author": {"agent_id": "team"}},
                },
            )
    store.create_session(provider="local", model="base", effort="", cwd="", surface="jarvis")
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = SimpleNamespace(store=store)
    monkeypatch.setattr(github_link, "credential", lambda: pytest.fail("GitHub not needed"))
    c = TestClient(app)
    url = "/api/agentic-ide/git/github/review/threads"
    first = c.get(url).json()
    second = c.get(url, params={"offset": 60}).json()
    assert first["more"] and not second["more"]
    rows = first["sessions"] + second["sessions"]
    assert len({s["session_id"] for s in rows}) == 63
    assert all(not s["pulls"] for s in rows)
    assert sum(s["started_by"] == "team" for s in rows) == 62
    assert c.get(url, params={"search": "WORK 62"}).json()["sessions"][0]["title"] == "Work 62"


@pytest.mark.parametrize(
    ("status", "included"),
    [
        ("ahead", False),
        ("behind", True),
        ("identical", True),
        ("diverged", False),
        ("unknown", None),
    ],
)
def test_main_checks_the_live_target(
    monkeypatch: pytest.MonkeyPatch, status: str, included: bool | None
) -> None:
    def compare(token: str, path: str) -> dict:
        assert path == "org/repo/compare/main..." + "a" * 40 + "?per_page=1"
        return {"status": status}

    monkeypatch.setattr(code_review, "_rest", compare)
    assert code_review.github_main("test", "org/repo", "a" * 40) is included


def test_missing_remote_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    def offline(*args: object) -> None:
        raise github_link.GitHubError("Offline", code="unreachable")

    monkeypatch.setattr(code_review, "_rest", offline)
    assert code_review.github_main("test", "org/repo", "a" * 40) is None


@pytest.mark.skipif(not shutil.which("git"), reason="git unavailable")
def test_rebased_agent_keeps_only_its_work_after_landing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty.gitconfig"))

    def git(*args: str) -> str:
        name = ("-c", "user.name=Tester", "-c", "user.email=t@example.invalid")
        return plain_git(tmp_path, *name, *args).strip()

    def commit(file: str) -> None:
        (tmp_path / file).write_text(file + "\n", encoding="utf-8")
        git("add", file)
        git("commit", "-qm", file)

    git("init", "-b", "main")
    commit("base")
    git("switch", "-c", "feature")
    commit("owned")
    git("switch", "main")
    commit("unrelated")
    git("switch", "feature")
    git("rebase", "main")
    (tmp_path / "pending").write_text("pending\n", encoding="utf-8")
    record = PaneBranchRecord("a", "history", str(tmp_path), created_branch="feature")
    assert not review_work.snapshot(PaneBranchRecord("b", "empty", str(tmp_path)))
    work = review_work.snapshot(record)
    assert work["localMain"] is False
    assert [row["messageHeadline"] for row in work["commits"]] == ["owned"]
    assert [row["path"] for row in work["files"]] == ["owned"]
    assert [row["path"] for row in work["pending"]] == ["pending"]
    assert review_work.snapshot(record, file="owned", revision=work["head"])["hunks"]
    with pytest.raises(github_link.GitHubError):
        review_work.snapshot(record, file="unrelated", revision=work["head"])
    git("switch", "main")
    git("merge", "--ff-only", "feature")
    assert review_work.snapshot(record)["localMain"] is True
    assert review_work.in_main(tmp_path, "f" * 40) is None
    git("switch", "feature")
    commit("second")
    with pytest.raises(github_link.GitHubError):
        review_work.snapshot(record, file="owned", revision=work["head"])


def test_a_file_git_cannot_check_is_no_pending_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    changes = review_work.git_changes
    files = [changes.ChangedFile("a.txt", "modified"), changes.ChangedFile("a.key", "unchecked")]
    answers = {"worktree": "", "symbolic-ref": "refs/heads/x", "rev-parse": "same"}
    monkeypatch.setattr(review_work, "_text", lambda _root, command, *_args: answers[command])
    monkeypatch.setattr(
        changes, "workspace_changes", lambda _folder: changes.WorkspaceChanges(True, files=files)
    )
    _checkout, pending, incomplete = review_work._uncommitted(tmp_path, "refs/heads/x")
    assert [item.path for item in pending] == ["a.txt"]
    assert incomplete
