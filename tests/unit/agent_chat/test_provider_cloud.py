"""Unit tests for the shared provider-cloud execution contract and runners."""

from __future__ import annotations

import asyncio
import json
import subprocess
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from dodaios.agent_chat.runner_cli import agy as agy_mod
from dodaios.agent_chat.runner_cli import cloud as cloud_mod
from dodaios.agent_chat.runner_cli import cloud_runner, codex_cloud_wham
from dodaios.agent_chat.runner_cli import drive as drive_mod
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.agent_chat.store import AgentChatStore
from dodaios.society.remote import placement_for_session
from dodaios.ui.web.agent_chat_routes.helpers import _validate_computer


class _FakeHandle:
    def __init__(self, turn_id: str = "t1", session: Any | None = None) -> None:
        self.turn_id = turn_id
        self.cancel = asyncio.Event()
        self.events: list[dict[str, Any]] = []
        self.conversations: list[str] = []
        self.session = session or SimpleNamespace(
            model="",
            cloud_repo="",
            cloud_branch="",
        )

    async def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    def on_conversation(self, sid: str) -> None:
        self.conversations.append(sid)


@pytest.fixture(autouse=True)
def _offline_cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("", ""))
    monkeypatch.setattr(cloud_runner, "load_claude_cloud_auth", lambda _env: None)


@pytest.mark.parametrize("with_turn_receipt", [False, True])
async def test_two_cloud_prompts_continue_one_stored_task(monkeypatch, tmp_path, with_turn_receipt):
    task = "task_example"
    posts = []
    reads = []
    old_user = {"id": "u1", "previous_turn_id": None}
    old_answer = {
        "id": "a1",
        "previous_turn_id": "u1",
        "turn_status": "completed",
        "output_items": [
            {"type": "message", "content": [{"text": "first answer"}]},
            {"type": "output_diff", "diff": "+old diff"},
        ],
    }
    new_user = {"id": "u2", "previous_turn_id": "a1"}
    new_answer = {
        "id": "a2",
        "previous_turn_id": "u2",
        "turn_status": "completed",
        "output_items": [{"type": "message", "content": [{"text": "second answer"}]}],
    }
    old = {"current_user_turn": old_user, "current_assistant_turn": old_answer}

    def post(url, _token, _account, payload):
        assert url.endswith("/wham/tasks")
        posts.append(payload)
        if len(posts) == 1:
            reads.append(old)
            return {"task": {"id": task}}
        assert payload["follow_up"] == {
            "task_id": task,
            "turn_id": "a1",
            "run_environment_in_qa_mode": False,
        }
        reads.extend(
            [
                old,
                {"current_user_turn": new_user, "current_assistant_turn": old_answer},
                {
                    "current_user_turn": new_user,
                    "current_assistant_turn": new_answer,
                    "current_diff_task_turn": old_answer,
                },
            ]
        )
        receipt = {"task": {"id": task}}
        if with_turn_receipt:
            reads.insert(
                -1,
                {
                    "current_user_turn": new_user,
                    "current_assistant_turn": {
                        **old_answer,
                        "id": "another-reply",
                        "previous_turn_id": "u2",
                    },
                },
            )
            receipt.update(turn=new_answer, user_turn=new_user)
        return receipt

    def get(url, _token, _account):
        assert url.endswith(f"/wham/tasks/{task}")
        return {"task": {"id": task}, **reads.pop(0)}

    async def immediate(_delay, _cancel):
        return False

    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("token", "account"))
    monkeypatch.setattr(codex_cloud_wham, "_chatgpt_post_json", post)
    monkeypatch.setattr(codex_cloud_wham, "_chatgpt_get_json", get)
    monkeypatch.setattr(codex_cloud_wham, "_sleep_cancel", immediate)
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _: {})
    monkeypatch.setattr(
        cloud_runner, "_run_subproc", lambda *a, **kw: pytest.fail("unexpected CLI")
    )
    path = tmp_path / "chat.db"
    store = AgentChatStore(path)
    session = store.create_session(
        provider="openai-codex",
        model="",
        effort="",
        cwd=str(tmp_path),
        computer_id="cloud:env_test",
        cloud_repo="example/repo",
        cloud_branch="main",
    )
    try:
        for i, prompt in enumerate(("First question", "Follow-up question"), 1):
            handle = _FakeHandle(f"turn-{i}", session)
            handle.on_conversation = partial(store.keep_vendor_session, session)
            _, _, outcome = await drive_mod._maybe_run_async_cloud_turn(
                handle,
                runner="codex-cli",
                prompt=prompt,
                cwd=tmp_path,
                effort="",
                resume=session.vendor_session or None,
                computer_id=session.computer_id,
            )
            assert outcome is not None and (outcome.status, outcome.vendor_session) == (
                "done",
                task,
            )
            assert posts[-1]["input_items"][0]["content"] == [
                {"content_type": "text", "text": prompt}
            ]
            if i == 1:
                assert posts[0]["new_task"]["environment_id"] == "env_test"
                assert any(e["kind"] == "setup_step" for e in handle.events)
                store.close()
                store = AgentChatStore(path)
                session = store.get_session(session.session_id)
                assert session.vendor_session == task
                reads.append(old)
                monkeypatch.setattr(
                    cloud_runner,
                    "_resolve_codex_env_or_error",
                    lambda *a: pytest.fail("follow-up provisioned an environment"),
                )
            else:
                assert [
                    e["payload"]["text"] for e in handle.events if e["kind"] == "assistant_text"
                ] == ["second answer"]
                assert all(e["kind"] != "setup_step" for e in handle.events)
        assert len(posts) == 2 and not reads
    finally:
        store.close()


@pytest.mark.parametrize("case", ["missing", "busy", "unconfirmed", "wrong_task", "cancelled"])
async def test_cloud_followup_never_creates_a_replacement(case, tmp_path, monkeypatch):
    task = "task_saved"
    handle = _FakeHandle()
    handle.output_language = "de"
    posts = []

    def get(*_args):
        if case == "missing":
            return None
        if case == "cancelled":
            handle.cancel.set()
        return {
            "task": {"id": task},
            "current_assistant_turn": {
                "id": "previous",
                "turn_status": "in_progress" if case == "busy" else "completed",
            },
        }

    def post(_url, _access, _account, payload):
        posts.append(payload)
        assert payload["follow_up"]["task_id"] == task
        return {"task": {"id": "unexpected"}} if case == "wrong_task" else None

    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("token", "account"))
    monkeypatch.setattr(codex_cloud_wham, "_chatgpt_get_json", get)
    monkeypatch.setattr(codex_cloud_wham, "_chatgpt_post_json", post)
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _: {})
    monkeypatch.setattr(
        cloud_runner, "_run_subproc", lambda *a, **kw: pytest.fail("unexpected CLI")
    )
    status, error, sid = await cloud_runner.run_async_cloud_turn(
        handle,
        runner="codex-cli",
        prompt="Next",
        cwd=tmp_path,
        model="",
        effort="",
        resume=task,
        cloud_env="",
    )
    assert sid == task
    assert (status, bool(error)) == (
        ("cancelled", False) if case == "cancelled" else ("error", True)
    )
    assert len(posts) == int(case in ("unconfirmed", "wrong_task"))
    assert handle.events == [] and handle.conversations == []


async def test_unconfirmed_first_cloud_post_never_repeats_creation_via_cli(tmp_path, monkeypatch):
    posts = []

    def lost_reply(_url, _access, _account, payload):
        posts.append(payload)
        return None

    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("token", "account"))
    monkeypatch.setattr(codex_cloud_wham, "_chatgpt_post_json", lost_reply)
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _: {})
    monkeypatch.setattr(
        cloud_runner, "_run_subproc", lambda *a, **kw: pytest.fail("duplicate submission")
    )
    handle = _FakeHandle()
    status, error, sid = await cloud_runner.run_async_cloud_turn(
        handle,
        runner="codex-cli",
        prompt="Hello",
        cwd=tmp_path,
        model="picked-model",
        effort="",
        resume=None,
        cloud_env="env_test",
        cloud_repo="example/repo",
        cloud_branch="main",
    )
    assert status == "error" and error and sid is None
    assert not any(e["kind"] == "notice" for e in handle.events)
    assert len(posts) == 1 and "new_task" in posts[0]


def test_cloud_capability_contract_covers_every_runner_honestly() -> None:
    """Every CLI runner and ACP runtime has an explicit cloud capability answer."""
    supported = {r for r in CLI_RUNNERS if cloud_mod.cloud_capability(r) is not None}
    assert supported == {"claude-cli", "codex-cli", "devin-cli"}

    claude_cap = cloud_mod.cloud_capability("claude-cli")
    assert claude_cap is not None
    assert claude_cap.label == "Claude Cloud"
    assert claude_cap.mode == "session"
    assert claude_cap.requires_env is False
    assert claude_cap.supports_env is False
    assert claude_cap.supports_apply is True

    codex_cap = cloud_mod.cloud_capability("codex-cli")
    assert codex_cap is not None
    assert codex_cap.label == "Codex Cloud"
    assert codex_cap.mode == "task"
    assert codex_cap.requires_env is False
    assert codex_cap.supports_env is False
    assert codex_cap.supports_diff is True
    assert codex_cap.supports_apply is True

    devin_cap = cloud_mod.cloud_capability("devin-cli")
    assert devin_cap is not None
    assert devin_cap.label == "Devin Cloud"
    assert devin_cap.mode == "session"
    assert devin_cap.portal_url == "https://app.devin.ai"

    # agy-cli (--remote-agent lacks headless print mode) and other runners report None.
    for runner in (
        "agy-cli",
        "opencode-cli",
        "kimi-cli",
        "grok-cli",
        "glm-cli",
        "cursor-cli",
        "hermes-acp",
    ):
        assert cloud_mod.cloud_capability(runner) is None


def test_cloud_session_url_follows_each_cloud_s_session_prefix() -> None:
    """The thread list's cloud mark and the backend build one session's page alike."""
    assert cloud_mod.cloud_session_url("claude-cli", "session_01ABC") == "https://claude.ai/code/session_01ABC"
    assert cloud_mod.cloud_session_url("codex-cli", "task_e_1") == "https://chatgpt.com/codex/tasks/task_e_1"
    assert cloud_mod.cloud_session_url("devin-cli", "d1") == "https://app.devin.ai/sessions/d1"
    assert cloud_mod.cloud_session_url("devin-cli", "https://app.devin.ai/sessions/d2") == "https://app.devin.ai/sessions/d2"
    assert cloud_mod.cloud_session_url("claude-cli", "") == ""
    assert cloud_mod.cloud_session_url("opencode-cli", "x") == ""
    for runner, cap in cloud_mod.RUNNER_CLOUD.items():
        assert cap.to_dict()["session_url_prefix"].startswith(cap.portal_url), runner


def test_cloud_target_and_repo_validation() -> None:
    assert cloud_mod.is_cloud_target("cloud") is True
    assert cloud_mod.is_cloud_target("cloud:env_abc") is True
    assert cloud_mod.is_cloud_target("") is False
    assert cloud_mod.is_cloud_target("srv_123") is False

    assert cloud_mod.cloud_env_from_target("cloud") == ""
    assert cloud_mod.cloud_env_from_target("cloud:env_abc") == "env_abc"
    assert cloud_mod.make_cloud_target("") == "cloud"
    assert cloud_mod.make_cloud_target("  env_abc  ") == "cloud:env_abc"

    assert cloud_mod.validate_cloud_repo("") == ""
    assert cloud_mod.validate_cloud_repo("Dodaios/Dodaios") == "Dodaios/Dodaios"
    with pytest.raises(ValueError, match="Invalid GitHub repository"):
        cloud_mod.validate_cloud_repo("not a repo; rm -rf /")

    with pytest.raises(ValueError, match="Invalid cloud environment"):
        cloud_mod.make_cloud_target("env bad spaces; rm -rf /")

    assert _validate_computer("cloud", "agent", runner="claude-cli") == "cloud"
    assert _validate_computer("cloud", "agent", runner="codex-cli") == "cloud"
    assert _validate_computer("cloud", "agent", runner="devin-cli") == "cloud"

    with pytest.raises(HTTPException) as non_agent:
        _validate_computer("cloud", "jarvis", runner="claude-cli")
    assert non_agent.value.status_code == 400

    with pytest.raises(HTTPException) as unsupported:
        _validate_computer("cloud", "agent", runner="opencode-cli")
    assert unsupported.value.status_code == 400


@pytest.mark.asyncio
async def test_cloud_target_never_routes_to_ssh_placement() -> None:
    for target in ("cloud", "cloud:env_99"):
        session = SimpleNamespace(surface="agent", session_id="s1", computer_id=target)
        assert await placement_for_session(session) is None


def test_plan_agy_cloud_omits_local_only_flags(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("dodaios.agent_chat.runner_cli.agy_argv_prefix", lambda: ["agy"])
    monkeypatch.setattr("dodaios.agent_chat.runner_cli._account_env", lambda _p: {})
    monkeypatch.setattr("dodaios.agent_chat.runner_cli._agy_catalog_cached", lambda: None)

    plan = agy_mod.plan_agy(
        prompt="hello cloud",
        cwd=tmp_path,
        model="gemini-4-neon",
        effort="high",
        permission_mode="accept-edits",
        resume="conv-42",
        cloud=True,
        cloud_env="my-remote-proj",
    )
    assert "--remote-agent" in plan.argv
    assert "--project" in plan.argv
    assert "--add-dir" not in plan.argv
    assert plan.after_turn is None
    assert not (tmp_path / ".agents").exists()
    assert "--output-format" in plan.argv
    assert "--dangerously-skip-permissions" not in plan.argv
    assert "--conversation" in plan.argv


@pytest.mark.asyncio
async def test_drive_async_cloud_turn_returns_sid_as_vendor_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression test: sid must land in _Outcome.vendor_session, never cost_usd."""

    async def _fake_run_async_cloud_turn(handle: Any, **kwargs: Any):
        assert kwargs["cloud_repo"] == "Dodaios/Dodaios"
        assert kwargs["cloud_branch"] == "main"
        return "done", None, "session_cloud_99"

    monkeypatch.setattr(cloud_runner, "run_async_cloud_turn", _fake_run_async_cloud_turn)
    session = SimpleNamespace(
        model="claude-sonnet-4-6",
        cloud_repo="Dodaios/Dodaios",
        cloud_branch="main",
    )
    handle = _FakeHandle("t1", session=session)
    is_cloud, _env, outcome = await drive_mod._maybe_run_async_cloud_turn(
        handle,
        runner="claude-cli",
        prompt="Hello",
        cwd=tmp_path,
        effort="",
        resume=None,
        computer_id="cloud",
    )
    assert is_cloud is True
    assert outcome is not None
    assert outcome.status == "done"
    assert outcome.cost_usd is None
    assert outcome.vendor_session == "session_cloud_99"


@pytest.mark.asyncio
async def test_claude_cloud_turn_create_vs_followup_and_ansi_stripping(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pty_calls: list[list[str]] = []
    pipe_calls: list[tuple[list[str], str | None]] = []

    async def _fake_pty(argv: list[str], **_kw: Any):
        pty_calls.append(list(argv))
        out = "Created session \x1b]0;Claude\x07\x1b[32mhttps://claude.ai/code/session_01XYZ\x1b[0m\n"
        return 0, out, "", False

    async def _fake_subproc(argv: list[str], *, stdin_text: str | None = None, **_kw: Any):
        pipe_calls.append((list(argv), stdin_text))
        payload = {
            "ok": True,
            "session_id": "session_01XYZ",
            "url": "https://claude.ai/code/session_01XYZ",
        }
        return 0, json.dumps(payload), "", False

    monkeypatch.setattr("dodaios.agent_chat.runner_cli.claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr("dodaios.agent_chat.runner_cli._account_env", lambda _p: {})
    monkeypatch.setattr(cloud_runner, "run_pty_for_url", _fake_pty)
    monkeypatch.setattr(cloud_runner, "_run_subproc", _fake_subproc)

    # First turn creates a new cloud session inside a PTY WITHOUT -p / --output-format json.
    h1 = _FakeHandle("t1")
    status, err, sid = await cloud_runner.run_async_cloud_turn(
        h1,
        runner="claude-cli",
        prompt="Build feature X",
        cwd=tmp_path,
        model="claude-sonnet-4-6",
        effort="ultracode",
        resume=None,
        cloud_env="",
        cloud_repo="Dodaios/Dodaios",
    )
    assert (status, err, sid) == ("done", None, "session_01XYZ")
    assert len(pty_calls) == 1
    assert len(pipe_calls) == 0
    assert "-p" not in pty_calls[0]
    assert "--output-format" not in pty_calls[0]
    assert "--effort" in pty_calls[0]
    assert pty_calls[0][pty_calls[0].index("--effort") + 1] == "xhigh"
    assert "--settings" in pty_calls[0]
    assert pty_calls[0][-2:] == ["--cloud", "Build feature X"]
    assert h1.conversations == ["session_01XYZ"]

    # Follow-up turn uses headless -p --output-format json --cloud <sid> with stdin prompt.
    h2 = _FakeHandle("t2")
    status2, err2, sid2 = await cloud_runner.run_async_cloud_turn(
        h2,
        runner="claude-cli",
        prompt="Also add tests",
        cwd=tmp_path,
        model="claude-sonnet-4-6",
        effort="high",
        resume="session_01XYZ",
        cloud_env="",
    )
    assert (status2, err2, sid2) == ("done", None, "session_01XYZ")
    assert len(pipe_calls) == 1
    assert pipe_calls[0][0] == [
        "claude",
        "--model",
        "claude-sonnet-4-6",
        "--effort",
        "high",
        "-p",
        "--output-format",
        "json",
        "--cloud",
        "session_01XYZ",
    ]
    assert pipe_calls[0][1] == "Also add tests"

    # Rejects non-ccpool_ environment IDs cleanly.
    h3 = _FakeHandle("t3")
    st3, err3, _ = await cloud_runner.run_async_cloud_turn(
        h3,
        runner="claude-cli",
        prompt="Hi",
        cwd=tmp_path,
        model="",
        effort="",
        resume=None,
        cloud_env="env_anthropic_123",
    )
    assert st3 == "error"
    assert err3 and "ccpool_" in err3

    # Teleport helper returns the exact CLI command.
    applied = cloud_runner.apply_cloud_result("claude-cli", "session_01XYZ", tmp_path)
    assert applied["ok"] is True
    assert applied["applied"] is False
    assert applied["command"] == "claude --teleport session_01XYZ"


@pytest.mark.asyncio
async def test_codex_cloud_auto_resolves_env_and_handles_exit_code_1_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[list[str], str | None]] = []
    status_poll = 0

    async def _fake_subproc(argv: list[str], *, stdin_text: str | None = None, **_kw: Any):
        nonlocal status_poll
        calls.append((list(argv), stdin_text))
        if argv[1:3] == ["cloud", "exec"]:
            out = "https://chatgpt.com/codex/tasks/task_abc123\n"
            return 0, out, "", False
        if argv[1:3] == ["cloud", "status"]:
            status_poll += 1
            if status_poll == 1:
                # codex cloud status exits 1 for PENDING, and title contains "error"!
                return 1, "[PENDING] Fix error in auth flow\ndodaios • 2s ago\nno diff", "", False
            return 0, "[READY] Fix error in auth flow\ndodaios • 10s ago\n+2/-1 • 1 file", "", False
        if argv[1:3] == ["cloud", "diff"]:
            return 0, "diff --git a/a.py b/a.py\n+fixed\n", "", False
        return 1, "", "unexpected", False

    monkeypatch.setattr("dodaios.agent_chat.runner_cli.codex_argv_prefix", lambda: ["codex"])
    monkeypatch.setattr("dodaios.agent_chat.runner_cli._account_env", lambda _p: {})
    monkeypatch.setattr(
        cloud_runner,
        "resolve_codex_environment",
        lambda repo, _cwd, **_kw: cloud_mod.CodexEnvResolution(
            env_id="env_auto_dodaios",
            label="Dodaios/Dodaios",
            environments=({"id": "env_auto_dodaios", "label": "Dodaios/Dodaios", "detail": ""},),
        ),
    )
    monkeypatch.setattr(cloud_runner, "_POLL_INITIAL_S", 0.01)
    monkeypatch.setattr(cloud_runner, "_run_subproc", _fake_subproc)

    h1 = _FakeHandle("t1")
    status, err, sid = await cloud_runner.run_async_cloud_turn(
        h1,
        runner="codex-cli",
        prompt="-Fix error in auth flow",
        cwd=tmp_path,
        model="",
        effort="",
        resume=None,
        cloud_env="",
        cloud_repo="Dodaios/Dodaios",
        cloud_branch="main",
    )
    assert (status, err, sid) == ("done", None, "task_abc123")
    assert h1.conversations == ["task_abc123"]
    assert calls[0][0] == [
        "codex", "cloud", "exec", "--env", "env_auto_dodaios", "--branch", "main", "-"
    ]
    assert calls[0][1] == "-Fix error in auth flow"
    assert status_poll == 2
    full_text = "".join(e.get("payload", {}).get("text", "") for e in h1.events)
    assert "Dodaios/Dodaios" in full_text
    assert "+fixed" in full_text


@pytest.mark.asyncio
async def test_codex_cloud_reports_caas_split_cleanly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        cloud_runner,
        "resolve_codex_environment",
        lambda _repo, _cwd, **_kw: cloud_mod.CodexEnvResolution(caas_only=True),
    )
    h = _FakeHandle("t1")
    status, err, sid = await cloud_runner.run_async_cloud_turn(
        h,
        runner="codex-cli",
        prompt="Hi",
        cwd=tmp_path,
        model="",
        effort="",
        resume=None,
        cloud_env="",
        cloud_repo="Dodaios/Dodaios",
    )
    assert status == "error"
    assert sid is None
    assert err and "chatgpt.com/codex" in err


def test_codex_status_classification_and_wham_discovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Leading header only: "error" in task title must NOT misclassify PENDING as failed.
    assert cloud_runner._classify_codex_status("[PENDING] Fix error in login") == "pending"
    assert cloud_runner._classify_codex_status("[READY] Fix error in login") == "ready"
    assert cloud_runner._classify_codex_status("[APPLIED] Fix error in login") == "applied"
    assert cloud_runner._classify_codex_status("[ERROR] Build failed") == "failed"

    monkeypatch.setattr("dodaios.agent_chat.runner_cli.codex_argv_prefix", lambda: ["codex"])
    monkeypatch.setattr("dodaios.agent_chat.runner_cli._account_env", lambda _p: {})
    monkeypatch.setattr(cloud_mod, "_codex_auth_tokens", lambda _env: ("tok_123", "acct_1"))
    monkeypatch.setattr(
        cloud_mod,
        "_chatgpt_get_json",
        lambda url, _tok, _acct: (
            [{"id": "env_repo", "label": "Dodaios/Dodaios", "is_pinned": True}]
            if "by-repo/github/Dodaios/Dodaios" in url
            else []
        ),
    )

    res = cloud_mod.resolve_codex_environment("Dodaios/Dodaios", tmp_path)
    assert res.env_id == "env_repo"
    assert res.label == "Dodaios/Dodaios"

    def _fake_run(argv: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        if argv[1:3] == ["cloud", "status"]:
            # Exit code 1 on PENDING must still report status == "pending", not "error".
            return subprocess.CompletedProcess(argv, 1, "[PENDING] Working on error fix\n", "")
        if argv[1:3] == ["cloud", "diff"]:
            return subprocess.CompletedProcess(argv, 0, "--- a/x\n+++ b/x\n", "")
        if argv[1:3] == ["cloud", "apply"]:
            return subprocess.CompletedProcess(argv, 0, "Applied patch cleanly", "")
        return subprocess.CompletedProcess(argv, 1, "", "bad command")

    monkeypatch.setattr(cloud_runner.subprocess, "run", _fake_run)

    st = cloud_runner.read_cloud_status("codex-cli", "task_77", tmp_path)
    assert st["status"] == "pending"
    assert st["can_diff"] is False
    assert st["can_apply"] is False

    diff = cloud_runner.read_cloud_diff("codex-cli", "task_77", tmp_path)
    assert "+++ b/x" in diff["diff"]

    applied = cloud_runner.apply_cloud_result("codex-cli", "task_77", tmp_path)
    assert applied["ok"] is True
    assert applied["applied"] is True


@pytest.mark.asyncio
async def test_devin_cloud_turn_creates_and_resumes_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[list[str]] = []

    async def _fake_subproc(argv: list[str], **_kw: Any):
        seen.append(list(argv))
        return 0, "Session started: https://app.devin.ai/sessions/devin_sess_42\n", "", False

    monkeypatch.setattr("dodaios.agent_chat.runner_cli.devin_argv_prefix", lambda: ["devin"])
    monkeypatch.setattr("dodaios.agent_chat.runner_cli._account_env", lambda _p: {})
    monkeypatch.setattr("dodaios.agent_chat.runner_cli._registry_env", lambda _p, e: e)
    monkeypatch.setattr(cloud_runner, "_run_subproc", _fake_subproc)

    h1 = _FakeHandle("t1")
    st1, err1, sid1 = await cloud_runner.run_async_cloud_turn(
        h1,
        runner="devin-cli",
        prompt="Refactor router",
        cwd=tmp_path,
        model="",
        effort="",
        resume=None,
        cloud_env="",
        cloud_repo="Dodaios/Dodaios",
    )
    assert (st1, err1, sid1) == ("done", None, "devin_sess_42")
    assert seen[0] == ["devin", "--cloud", "-p", "Refactor router"]
    assert h1.conversations == ["devin_sess_42"]

    h2 = _FakeHandle("t2")
    st2, err2, sid2 = await cloud_runner.run_async_cloud_turn(
        h2,
        runner="devin-cli",
        prompt="Add tests",
        cwd=tmp_path,
        model="",
        effort="",
        resume="devin_sess_42",
        cloud_env="",
    )
    assert (st2, err2, sid2) == ("done", None, "devin_sess_42")
    assert seen[1] == ["devin", "--cloud", "-r", "devin_sess_42", "-p", "Add tests"]


def test_store_persists_cloud_repo_and_branch(tmp_path: Path) -> None:
    store = AgentChatStore(tmp_path / "chat.db")
    try:
        s = store.create_session(
            provider="codex",
            model="",
            effort="",
            cwd=str(tmp_path),
            computer_id="cloud",
            cloud_repo="Dodaios/Dodaios",
            cloud_branch="main",
        )
        assert s.cloud_repo == "Dodaios/Dodaios"
        assert s.cloud_branch == "main"

        updated = store.update_session(
            s.session_id,
            cloud_repo="Dodaios/other-repo",
            cloud_branch="dev",
        )
        assert updated is not None
        assert updated.cloud_repo == "Dodaios/other-repo"
        assert updated.cloud_branch == "dev"
    finally:
        store.close()


@pytest.mark.parametrize("target", [{"cloud_branch": "dev"}, {"cloud_repo": "example/other"}])
def test_cloud_target_change_releases_task_and_ignores_late_completion(tmp_path, target):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from dodaios.agent_chat.service import AgentChatService
    from dodaios.ui.web.agent_chat_routes import router

    store = AgentChatStore(tmp_path / "chat.db")
    try:
        service = AgentChatService(store, default_cwd=lambda *_: str(tmp_path))
        app = FastAPI()
        app.include_router(router)
        app.state.agent_chat = service
        session = service.create_session(
            provider="openai-codex",
            surface="agent",
            computer_id="cloud",
            cloud_repo="example/repo",
            cloud_branch="main",
        )
        store.keep_vendor_session(session, "task_before")
        url = f"/api/agent-chat/sessions/{session.session_id}"
        with TestClient(app) as client:
            same = client.patch(url, json={"cloud_branch": "main", "cloud_repo": "example/repo"})
            assert same.status_code == 200 and same.json()["vendor_session"] == "task_before"
            moved = client.patch(url, json=target)
            assert moved.status_code == 200 and not moved.json()["vendor_session"]
        store.keep_vendor_session(session, "task_before")
        assert not store.get_session(session.session_id).vendor_session
    finally:
        store.close()


def test_codex_auto_provisions_wham_environment_when_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    posted: list[tuple[str, dict[str, Any]]] = []

    monkeypatch.setattr("dodaios.agent_chat.runner_cli._account_env", lambda _p: {})
    monkeypatch.setattr(cloud_mod, "_codex_auth_tokens", lambda _env: ("tok_123", "acct_1"))
    monkeypatch.setattr(cloud_mod, "_chatgpt_get_json", lambda *_a: [])
    monkeypatch.setattr(cloud_mod, "_codex_cloud_environments", lambda _cwd: [])
    monkeypatch.setattr(cloud_mod, "_github_numeric_repo_id", lambda repo: 987654321)

    def _fake_post(url: str, tok: str, acct: str, payload: dict[str, Any]) -> dict[str, Any]:
        assert tok == "tok_123"
        assert acct == "acct_1"
        posted.append((url, payload))
        return {"id": "env_wham_created_1", "label": payload["label"]}

    monkeypatch.setattr(cloud_mod, "_chatgpt_post_json", _fake_post)

    # Read-only discovery (auto_provision=False) does NOT POST.
    readonly = cloud_mod.resolve_codex_environment("Dodaios/Dodaios", tmp_path)
    assert readonly.env_id == ""
    assert posted == []

    # Turn dispatch (auto_provision=True) provisions a WHAM env for Dodaios/Dodaios.
    res = cloud_mod.resolve_codex_environment(
        "Dodaios/Dodaios", tmp_path, auto_provision=True
    )
    assert res.env_id == "env_wham_created_1"
    assert res.label == "Dodaios/Dodaios"
    assert len(posted) == 1
    assert posted[0][0].endswith("/backend-api/wham/environments")
    assert posted[0][1] == {
        "machine_id": "wham-public/wham-universal",
        "label": "Dodaios/Dodaios",
        "repos": ["github-987654321"],
    }


@pytest.mark.asyncio
async def test_cloud_pty_handles_dsr_and_early_exits_attached_tui(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from dodaios.agent_chat.runner_cli import cloud_pty

    class _FakePtyHandle:
        def __init__(self) -> None:
            self.writes: list[str] = []
            self.terminated = False
            self._alive = True
            self._reads = [
                "\x1b[6n",
                "Starting...\r\nView: \x1b[32mhttps://claude.ai/code/session_pty_99\x1b[0m\r\n",
            ]

        @property
        def pid(self) -> int:
            return 4242

        @property
        def exitstatus(self) -> int | None:
            return None if self._alive else 0

        def write(self, data: str) -> None:
            self.writes.append(data)

        def setwinsize(self, rows: int, cols: int) -> None:
            del rows, cols

        def read(self, size: int) -> str:
            del size
            if self._reads:
                return self._reads.pop(0)
            if not self._alive:
                raise EOFError
            return ""

        def isalive(self) -> bool:
            return self._alive

        def terminate(self, force: bool) -> None:
            del force
            self.terminated = True
            self._alive = False

    fake_handle = _FakePtyHandle()

    class _FakeBackend:
        def spawn(self, **kwargs: Any) -> _FakePtyHandle:
            assert kwargs["cols"] == 1000
            assert kwargs["rows"] == 50
            return fake_handle

    monkeypatch.setattr("dodaios.terminal.backend.make_pty_backend", lambda: _FakeBackend())

    code, raw, err, cancelled = await cloud_pty.run_pty_for_url(
        ["claude", "--cloud", "Hallo"],
        cwd=tmp_path,
        env={},
        url_pattern=cloud_runner._CLAUDE_URL_RE,
        timeout_s=5.0,
        grace_s=0.05,
    )
    assert cancelled is False
    assert err == ""
    assert code == 0
    assert "\x1b[1;1R" in fake_handle.writes
    assert fake_handle.terminated is True
    sid, url, parse_err = cloud_runner._parse_claude_cloud_output(raw, "")
    assert (sid, url, parse_err) == (
        "session_pty_99",
        "https://claude.ai/code/session_pty_99",
        None,
    )


@pytest.mark.parametrize("followup", [False, True])
@pytest.mark.asyncio
async def test_claude_cloud_streams_setup_and_real_assistant_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, followup: bool
) -> None:
    """Claude Cloud streams setup steps and real assistant answers via /v1/code/sessions/*."""
    from dodaios.agent_chat.runner_cli import claude_cloud_stream, cloud_runner

    assert claude_cloud_stream.to_cse_id("session_01abc") == "cse_01abc"
    assert claude_cloud_stream.to_cse_id("cse_01abc") == "cse_01abc"

    handle = _FakeHandle("turn-claude-live")
    auth = claude_cloud_stream.ClaudeCloudAuth(
        access_token="test-oauth-bearer",  # noqa: S106
        org_uuid="org_1",
    )

    def _ev_line(payload: dict[str, Any], seq: str = "") -> str:
        env: dict[str, Any] = {"payload": payload}
        if seq:
            env["sequence_num"] = seq
        return f"data: {json.dumps(env)}"

    sse_lines = [
        "event: session_update",
        'data: {"connection_status":"connecting","worker_status":"WORKER_STATUS_UNSPECIFIED"}',
        "",
        "event: client_event",
        "id: 1",
        _ev_line({"type": "env_manager_log", "message": "Cloning repo Dodaios/Dodaios..."}, "1"),
        "",
        "event: client_event",
        "id: 2",
        _ev_line({"type": "system", "subtype": "init", "model": "claude-opus-4-6"}, "2"),
        "",
        "event: ephemeral_event",
        _ev_line(
            {
                "type": "stream_event",
                "event": {
                    "type": "content_block_delta",
                    "delta": {"type": "text_delta", "text": "I am in "},
                },
            }
        ),
        "",
        "event: client_event",
        "id: 3",
        _ev_line(
            {
                "type": "assistant",
                "message": {
                    "id": "msg_1",
                    "content": [
                        {"type": "text", "text": "I am in Claude Cloud working on Dodaios/Dodaios."}
                    ],
                },
            },
            "3",
        ),
        "",
        "event: client_event",
        "id: 4",
        _ev_line({"type": "result", "subtype": "success", "is_error": False}, "4"),
        "",
    ]

    class _FakeResp:
        status_code = 200

        async def __aenter__(self) -> _FakeResp:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def aiter_lines(self):
            for line in sse_lines:
                yield line

    class _FakeAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        def stream(self, method: str, url: str, headers: dict[str, str]):
            assert method == "GET"
            cursor = 2 if followup else 0
            assert f"/v1/code/sessions/cse_01abc/events/stream?from_sequence_num={cursor}" in url
            assert headers["Authorization"] == "Bearer test-oauth-bearer"
            assert headers["x-organization-uuid"] == "org_1"
            return _FakeResp()

    monkeypatch.setattr(claude_cloud_stream.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr(cloud_runner._rc, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(cloud_runner, "load_claude_cloud_auth", lambda _env=None: auth)

    async def _fake_pty(*args: Any, **kwargs: Any):
        assert not followup
        return 0, "https://claude.ai/code/session_01abc\n", "", False

    async def latest(*args):
        return 2

    async def resume_session(argv, **kwargs):
        assert followup and argv[-2:] == ["--cloud", "session_01abc"]
        return 0, json.dumps({"session_id": "session_01abc"}), "", False

    monkeypatch.setattr(cloud_runner, "run_pty_for_url", _fake_pty)
    monkeypatch.setattr(cloud_runner, "fetch_latest_sequence_num", latest)
    monkeypatch.setattr(cloud_runner, "_run_subproc", resume_session)

    status, err, sid = await cloud_runner.run_async_cloud_turn(
        handle,
        runner="claude-cli",
        prompt="Auf welchem PC bist du?",
        cwd=tmp_path,
        model="",
        effort="",
        resume="session_01abc" if followup else None,
        cloud_env="",
        cloud_repo="Dodaios/Dodaios",
    )
    assert (status, err, sid) == ("done", None, "session_01abc")
    steps = [ev["payload"]["step"] for ev in handle.events if ev["kind"] == "setup_step"]
    assert steps == ([] if followup else ["connect", "fetch", "start"])
    texts = [ev["payload"]["text"] for ev in handle.events if ev["kind"] == "assistant_text"]
    assert any("Claude Cloud working on Dodaios/Dodaios" in t for t in texts)
    assert not any("Started a **Claude Cloud** session" in t for t in texts)


@pytest.mark.asyncio
async def test_codex_cloud_wham_returns_real_assistant_answer_for_qa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex Cloud uses WHAM directly and renders real assistant answers even with no diff."""
    from dodaios.agent_chat.runner_cli import cloud_runner, codex_cloud_wham
    from dodaios.agent_chat.runner_cli.cloud import CodexEnvResolution

    expected_answer = "I am running in a Codex Cloud Linux VM on Dodaios/Dodaios."
    parsed = codex_cloud_wham.parse_wham_task_details(
        "task_qa_1",
        {
            "task": {
                "id": "task_qa_1",
                "title": "Where are you running?",
                "task_status_display": {
                    "state": "ready",
                    "latest_turn_status_display": {"turn_status": "completed"},
                },
            },
            "current_assistant_turn": {
                "turn_status": "completed",
                "output_items": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"content_type": "text", "text": expected_answer}],
                    }
                ],
                "worklog": {
                    "messages": [
                        {
                            "author": {"role": "tool"},
                            "content": {"parts": ["Checking hostname and git remote"]},
                        },
                        {
                            "author": {"role": "assistant"},
                            "content": {
                                "parts": [
                                    "I am running in a Codex Cloud Linux VM on Dodaios/Dodaios."
                                ]
                            },
                        },
                    ]
                },
            },
        },
    )
    assert parsed.state == "ready"
    assert parsed.diff == ""
    assert parsed.assistant_messages == (
        "I am running in a Codex Cloud Linux VM on Dodaios/Dodaios.",
    )
    assert "Checking hostname and git remote" in parsed.worklog_steps

    handle = _FakeHandle("turn-codex-qa")
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(
        cloud_runner,
        "resolve_codex_environment",
        lambda repo, cwd, auto_provision=False: CodexEnvResolution(
            env_id="env_wham_1", label="Dodaios/Dodaios"
        ),
    )
    monkeypatch.setattr(
        cloud_runner,
        "submit_wham_turn",
        lambda prompt, target, env: codex_cloud_wham.WhamTurnReceipt("task_qa_1", ""),
    )
    polls = [
        codex_cloud_wham.CodexTaskDetails(
            task_id="task_qa_1",
            state="pending",
            turn_status="in_progress",
            title="Where are you running?",
            assistant_messages=(),
            worklog_steps=("Cloning Dodaios/Dodaios",),
            diff="",
            error="",
        ),
        parsed,
    ]
    monkeypatch.setattr(
        codex_cloud_wham,
        "get_wham_task_details",
        lambda tid, **kwargs: polls.pop(0) if len(polls) > 1 else polls[0],
    )

    async def _fast_sleep(_delay: float, _cancel: Any) -> bool:
        return False

    monkeypatch.setattr(codex_cloud_wham, "_sleep_cancel", _fast_sleep)

    status, err, sid = await cloud_runner.run_async_cloud_turn(
        handle,
        runner="codex-cli",
        prompt="Auf welchem PC bist du?",
        cwd=tmp_path,
        model="",
        effort="",
        resume=None,
        cloud_env="",
        cloud_repo="Dodaios/Dodaios",
        cloud_branch="main",
    )
    assert (status, err, sid) == ("done", None, "task_qa_1")
    steps = [ev["payload"]["step"] for ev in handle.events if ev["kind"] == "setup_step"]
    assert steps == ["connect", "fetch", "start"]
    deltas = [ev["payload"]["text"] for ev in handle.events if ev["kind"] == "reasoning_delta"]
    assert any("Cloning Dodaios/Dodaios" in d for d in deltas)
    texts = [ev["payload"]["text"] for ev in handle.events if ev["kind"] == "assistant_text"]
    assert texts == ["I am running in a Codex Cloud Linux VM on Dodaios/Dodaios."]


def test_cloud_capabilities_publish_model_and_effort_support() -> None:
    """Every cloud runner declares honest model/effort support for the composer."""
    claude_cap = cloud_mod.RUNNER_CLOUD["claude-cli"]
    codex_cap = cloud_mod.RUNNER_CLOUD["codex-cli"]
    devin_cap = cloud_mod.RUNNER_CLOUD["devin-cli"]
    assert (claude_cap.supports_model, claude_cap.supports_effort) == (True, True)
    assert (codex_cap.supports_model, codex_cap.supports_effort) == (True, True)
    assert (devin_cap.supports_model, devin_cap.supports_effort) == (True, False)


def test_codex_cloud_model_pick_follows_the_live_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Codex Cloud offers a model only while its App-Server WebSocket is on."""
    monkeypatch.delenv("DODAIOS_CODEX_CLOUD_WS", raising=False)
    wire = cloud_mod.cloud_capability_dict("codex-cli")
    assert wire is not None
    assert (wire["supports_model"], wire["supports_effort"]) == (True, True)

    monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS", "0")
    wire = cloud_mod.cloud_capability_dict("codex-cli")
    assert wire is not None
    assert (wire["supports_model"], wire["supports_effort"]) == (False, False)
    # The other clouds do not depend on the Codex switch.
    claude = cloud_mod.cloud_capability("claude-cli")
    assert claude is not None and claude.supports_model is True


def test_claude_cloud_resume_preserves_model_and_effort() -> None:
    """Follow-up turns in Claude Cloud forward updated model and effort flags."""
    argv, stdin_text, err = cloud_runner._build_claude_cloud_argv(
        prefix=["claude"],
        prompt="Follow up",
        model="claude-opus-5-5",
        effort="high",
        resume="session_01ABC",
        cloud_env="",
    )
    assert err is None
    assert stdin_text == "Follow up"
    assert argv == [
        "claude",
        "--model",
        "claude-opus-5-5",
        "--effort",
        "high",
        "-p",
        "--output-format",
        "json",
        "--cloud",
        "session_01ABC",
    ]


@pytest.mark.asyncio
async def test_devin_cloud_passes_devin_model_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Devin Cloud forwards the selected model via DEVIN_MODEL on turn 1 and follow-up."""
    captured_envs: list[dict[str, str]] = []

    async def fake_subproc(
        argv: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        stdin_text: str | None = None,
        cancel: Any = None,
        timeout_s: float = 0.0,
    ) -> tuple[int, str, str, bool]:
        del argv, cwd, stdin_text, cancel, timeout_s
        captured_envs.append(dict(env))
        return 0, "https://app.devin.ai/sessions/devin-abc123", "", False

    monkeypatch.setattr(cloud_runner, "_run_subproc", fake_subproc)
    monkeypatch.setattr(cloud_runner._rc, "devin_argv_prefix", lambda: ["devin"])
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(cloud_runner._rc, "_registry_env", lambda _p, base: dict(base))

    handle = _FakeHandle("turn-devin-model")
    status, err, sid = await cloud_runner.run_async_cloud_turn(
        handle,
        runner="devin-cli",
        prompt="Check build",
        cwd=tmp_path,
        model="devin-model-x",
        effort="",
        resume=None,
        cloud_env="",
    )
    assert (status, err, sid) == ("done", None, "devin-abc123")
    assert captured_envs[-1]["DEVIN_MODEL"] == "devin-model-x"


def test_parse_wham_task_details_captures_model_version() -> None:
    """WHAM task snapshots preserve the server-reported assistant model_version."""
    details = codex_cloud_wham.parse_wham_task_details(
        "task_1",
        {
            "task": {"title": "Model check"},
            "current_assistant_turn": {
                "id": "a1",
                "turn_status": "completed",
                "model_version": "gpt-5.6-sol",
                "output_items": [{"type": "message", "content": [{"text": "OK"}]}],
            },
        },
    )
    assert details.model_version == "gpt-5.6-sol"


def test_wham_worklog_reasoning_never_leaks_into_assistant_messages() -> None:
    """Assistant-authored worklog messages with reasoning content_type stay out of answers."""
    details = codex_cloud_wham.parse_wham_task_details(
        "task_2",
        {
            "task": {"title": "Reasoning separation"},
            "current_assistant_turn": {
                "id": "a2",
                "turn_status": "completed",
                "worklog": {
                    "messages": [
                        {
                            "author": {"role": "assistant"},
                            "content": {"content_type": "thoughts", "parts": ["Hidden thought."]},
                        },
                        {
                            "author": {"role": "assistant"},
                            "content": {"content_type": "text", "parts": ["Visible answer."]},
                        },
                    ]
                },
            },
        },
    )
    assert details.assistant_messages == ("Visible answer.",)
    assert "Hidden thought." in details.worklog_steps





def test_saved_cloud_edits_status_diff_and_apply(monkeypatch, tmp_path):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.autocrlf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "false")
    edits = [
        {"path": "/workspace/repo/new.txt", "kind": {"type": "add"}, "diff": "hello"},
        {"path": "/workspace/repo/old.txt", "kind": {"type": "delete"}, "diff": "gone\n"},
        {"path": "/workspace/repo/modified.txt", "kind": {"type": "update"},
         "diff": "@@ -1 +1 @@\n-before\n+after\n"},
    ]
    turn = {"status": "completed", "items": [
        {"type": "fileChange", "status": "completed", "changes": edits},
        {"type": "agentMessage", "text": "Finished"},
    ]}
    monkeypatch.setattr(cloud_runner, "read_ws_turn", lambda *args: turn)
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _: {})
    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _: ("token", "account"))
    args = ("codex-cli", "thread-1", tmp_path)
    (tmp_path / "old.txt").write_bytes(b"gone\n")
    (tmp_path / "modified.txt").write_bytes(b"before\n")
    status = cloud_runner.read_cloud_status(*args)
    assert status["status"] == "ready" and status["can_apply"] and status["can_diff"]
    assert status["summary"] == "Finished"
    assert "+hello" in cloud_runner.read_cloud_diff(*args)["diff"]
    assert cloud_runner.apply_cloud_result(*args)["applied"]
    assert (tmp_path / "new.txt").read_bytes() == b"hello"
    assert not (tmp_path / "old.txt").exists()
    assert (tmp_path / "modified.txt").read_bytes() == b"after\n"
    turn["status"] = "inProgress"
    assert not cloud_runner.read_cloud_status(*args)["can_apply"]
    with pytest.raises(ValueError):
        cloud_runner.apply_cloud_result(*args)


@pytest.mark.parametrize("path", ["/workspace/another/file", "/workspace/repo/../file",
                                  "/workspace/repo/.git/config", "/outside/file", "file"])
def test_cloud_patch_never_returns_partial_edits(path):
    from dodaios.agent_chat.runner_cli.cloud_patch import saved_turn_patch

    changes = [{"path": p, "kind": {"type": "add"}, "diff": "line\n"}
               for p in ("/workspace/repo/a.txt", path)]
    assert not saved_turn_patch({"items": [
        {"type": "fileChange", "status": "completed", "changes": changes}
    ]})
