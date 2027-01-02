"""Coding sessions are reviewable with no PR, and a shared main is never their diff."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import code_review, git_changes, github_link, review_work
from tests.fakes.canary_repository import git as plain_git
from dodaios.agentic_ide.session_branches import PaneBranchRecord
from dodaios.ui.web.code_review_routes import router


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
    assert store.set_cli_title(session.session_id, "Generated title")
    store.append_event(
        session.session_id,
        {
            "kind": "assistant_text",
            "ts_ms": session.created_ms,
            "payload": {"text": "Summary"},
        },
    )
    found = c.get(url, params={"search": "generated"}).json()["sessions"]
    assert len(found) == 1 and found[0]["cli_title"] == "Generated title"
    assert found[0]["preview"] == "Summary"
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
        return plain_git(
            tmp_path, "-c", "user.name=Tester", "-c", "user.email=t@example.invalid", *args
        ).strip()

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
    events = [
        {
            "kind": "tool_call",
            "payload": {
                "name": "shell",
                "call_id": "c",
                "input": {"command": "git commit -m owned"},
            },
        },
        {
            "kind": "tool_result",
            "payload": {"call_id": "c", "output": f"[main {work['head'][:9]}] owned"},
        },
        {
            "kind": "tool_call",
            "payload": {"name": "Write", "call_id": "w", "input": {"file_path": "pending"}},
        },
    ]
    shared = PaneBranchRecord("a", "shared", str(tmp_path), events=lambda: events)
    (tmp_path / "not-ours").write_text("private", encoding="utf-8")
    direct = review_work.snapshot(shared)
    assert [row["messageHeadline"] for row in direct["commits"]] == ["owned"]
    assert [row["path"] for row in direct["files"]] == ["owned"]
    assert [row["path"] for row in direct["pending"]] == ["pending"]
    assert review_work.snapshot(shared, file="owned", revision=work["head"])["hunks"]
    with pytest.raises(github_link.GitHubError):
        review_work.snapshot(shared, file="not-ours", revision=work["head"], pending=True)
    git("switch", "feature")
    commit("second")
    with pytest.raises(github_link.GitHubError):
        review_work.snapshot(record, file="owned", revision=work["head"])


def test_local_checks_are_scoped_and_do_not_echo_arguments() -> None:
    events = []
    for i, cmd in enumerate(["pytest", "git status", "python -m pytest private", "npm run build"]):
        events.extend(
            [
                {
                    "kind": "tool_call",
                    "ts_ms": i * 1000,
                    "payload": {"call_id": str(i), "input": {"command": cmd}},
                },
                {
                    "kind": "tool_result",
                    "ts_ms": i * 1000,
                    "payload": {
                        "call_id": str(i),
                        "output": "1 passed in 0.12s",
                        "is_error": i == 3,
                    },
                },
            ]
        )
    record = PaneBranchRecord("a", "history", "", started_at=1, events=lambda: events)
    assert review_work.recorded_checks(record) == [
        {"name": "pytest", "state": "SUCCESS"},
        {"name": "npm run build", "state": "FAILURE"},
    ]
