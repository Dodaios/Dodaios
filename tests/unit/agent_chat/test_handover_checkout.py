"""Exercise the local handover action with real Git checkouts and two CLI processes."""

from __future__ import annotations

import asyncio
import os
import sys
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

import httpx
import pytest
from fastapi import FastAPI

from dodaios.agent_chat import dodaios_harness, runner_cli
from dodaios.agent_chat.handoff_workspace import git
from dodaios.agent_chat.service import AgentChatService, resolve_runner
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import cli_title, thread_folders
from dodaios.ui.web import agent_chat_routes
from tests.fakes import fake_handover_cli


class Checkout(NamedTuple):
    head: bytes
    status: bytes
    staged: bytes
    working: bytes
    test: bytes | None


def _checkout(folder: Path) -> Checkout:
    test = folder / "test_value.py"
    return Checkout(
        git(folder, "rev-parse", "HEAD"),
        git(folder, "status", "--porcelain", "-z", "--untracked-files=all", isolated=True),
        git(folder, "show", ":./value.txt"),
        (folder / "value.txt").read_bytes(),
        test.read_bytes() if test.exists() else None,
    )


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = tmp_path.resolve() / "project"
    folder = repo / "sample app"
    folder.mkdir(parents=True)
    git(repo, "init", "-q", "--template=", isolated=True)
    (folder / "value.txt").write_bytes(b"base")
    git(repo, "add", ".", isolated=True)
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "-qm",
        "base",
        isolated=True,
    )
    monkeypatch.setattr(thread_folders, "approved_chat_roots", lambda: (repo,))
    return folder


def _use_local_clis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Keep both production command builders, including stream framing and --cd.
    prefix = [sys.executable, "-I", "-X", "utf8", fake_handover_cli.__file__, str(tmp_path)]
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "PATH") if k in os.environ}
    env.update(TEST_PROOF=str(tmp_path / "ran.txt"), CODEX_HOME=str(tmp_path / "codex"))
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: [*prefix, "claude"])
    monkeypatch.setattr(runner_cli, "codex_argv_prefix", lambda: [*prefix, "codex"])
    monkeypatch.setattr(runner_cli, "_account_env", lambda _: env.copy())
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: None)
    monkeypatch.setattr(cli_title, "read_session_title_now", lambda *_: "Value")
    monkeypatch.setattr(
        "dodaios.agent_chat.runner_cli.codex._codex_title_hooks", lambda *_: (None, None)
    )
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    monkeypatch.setattr(runner_cli, "warm_claude_capabilities", lambda: None)
    monkeypatch.setattr(runner_cli, "read_codex_models", lambda **_: [])
    assert resolve_runner("claude-api") == "claude-cli"
    assert resolve_runner("openai-codex") == "codex-cli"


async def _answer(svc: AgentChatService, session_id: str, turn_id: str) -> str:
    assert turn_id
    await asyncio.wait_for(svc.wait_turn(session_id), timeout=30)
    events = [
        e for e in svc.store.list_events(session_id) if e["payload"].get("turn_id") == turn_id
    ]
    finished = [e["payload"] for e in events if e["kind"] == "turn_finished"]
    assert [turn["status"] for turn in finished] == ["done"], finished
    return "".join(e["payload"]["text"] for e in events if e["kind"] == "assistant_text")


@pytest.mark.parametrize("worktree", [False, True], ids=["in_place", "new_worktree"])
async def test_handover_checkout(
    tmp_path: Path, folder: Path, monkeypatch: pytest.MonkeyPatch, worktree: bool
) -> None:
    _use_local_clis(tmp_path, monkeypatch)
    clean = _checkout(folder)
    assert not clean.status and clean.test is None
    original_branch = git(folder, "branch", "--show-current")
    value = folder / "value.txt"
    value.write_bytes(b"staged-only")
    git(folder, "add", "value.txt", isolated=True)
    value.write_bytes(b"local-only-value")
    proof = tmp_path / "ran.txt"
    task = "Write a regression test for the working value."
    instruction = "Run the named test if present and report if missing."
    app = FastAPI()
    app.include_router(agent_chat_routes.router)
    with closing(AgentChatStore(tmp_path / "chat.db")) as store:
        svc = app.state.agent_chat = AgentChatService(store)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            created = await client.post(
                "/api/agent-chat/sessions",
                json={
                    "provider": "claude-api",
                    "surface": "agent",
                    "cwd": str(folder),
                    "title": "Value",
                },
            )
            assert created.status_code == 201, created.text
            source = created.json()["session_id"]
            url = f"/api/agent-chat/sessions/{source}"
            start = await client.post(url + "/messages", json={"text": task})
            assert start.status_code == 202, start.text
            answer = await _answer(svc, source, start.json()["turn_id"])
            assert "Created test_value.py" in answer
            assert task in (tmp_path / "claude.prompt").read_text(encoding="utf-8")
            assert Path((tmp_path / "claude.cwd").read_text(encoding="utf-8")) == folder
            dirty = _checkout(folder)
            assert dirty.head == clean.head
            assert dirty.status == b"MM sample app/value.txt\0?? sample app/test_value.py\0"
            assert dirty.staged == b"staged-only" and dirty.working == b"local-only-value"
            assert dirty.test == fake_handover_cli.TEST.encode()
            assert not proof.exists()

            response = await client.post(
                url + "/handover",
                json={
                    "provider": "openai-codex",
                    "mode": "new_thread" if worktree else "in_place",
                    "worktree": worktree,
                    "send_now": True,
                    "prompt": instruction,
                },
            )
            assert response.status_code == 201, response.text
            target = response.json()
            assert (target["session_id"] != source) == worktree
            result = await _answer(svc, target["session_id"], target["turn_id"])
            assert result == ("Test absent." if worktree else "Test passed.")

    cwd = Path((tmp_path / "codex.cwd").read_text(encoding="utf-8"))
    assert cwd == Path(target["cwd"])
    prompt = (tmp_path / "codex.prompt").read_text(encoding="utf-8")
    assert task in prompt and answer in prompt and instruction in prompt
    assert all(text not in prompt for text in ("local-only-value", "staged-only", "TEST_PROOF"))
    assert _checkout(folder) == dirty
    assert git(folder, "branch", "--show-current") == original_branch
    if worktree:
        assert cwd.parent.parent == folder.parent / ".worktrees" and cwd.name == folder.name
        assert _checkout(cwd) == clean
        assert git(cwd, "branch", "--show-current") not in (b"", original_branch)
        common = ("rev-parse", "--path-format=absolute", "--git-common-dir")
        assert git(cwd, *common) == git(folder, *common)
        assert not proof.exists()
    else:
        assert cwd == folder
        assert Path(proof.read_text(encoding="utf-8")) == folder / "test_value.py"
