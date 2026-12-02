"""Unit tests for the shared provider-cloud execution contract and runners."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from dodaios.agent_chat.runner_cli import agy as agy_mod
from dodaios.agent_chat.runner_cli import cloud as cloud_mod
from dodaios.agent_chat.runner_cli import cloud_runner
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.society.remote import placement_for_session
from dodaios.ui.web.agent_chat_routes.helpers import _validate_computer


class _FakeHandle:
    def __init__(self, turn_id: str = "t1") -> None:
        self.turn_id = turn_id
        self.cancel = asyncio.Event()
        self.events: list[dict[str, Any]] = []

    async def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)


def test_cloud_capability_contract_covers_every_runner_honestly() -> None:
    """Every CLI runner and ACP runtime has an explicit cloud capability answer."""
    supported = {r for r in CLI_RUNNERS if cloud_mod.cloud_capability(r) is not None}
    assert supported == {"agy-cli", "claude-cli", "codex-cli"}

    agy_cap = cloud_mod.cloud_capability("agy-cli")
    assert agy_cap is not None
    assert agy_cap.label == "Antigravity Cloud"
    assert agy_cap.mode == "stream"
    assert agy_cap.requires_env is False

    claude_cap = cloud_mod.cloud_capability("claude-cli")
    assert claude_cap is not None
    assert claude_cap.label == "Claude Cloud"
    assert claude_cap.mode == "session"
    assert claude_cap.requires_env is False
    assert claude_cap.supports_apply is True

    codex_cap = cloud_mod.cloud_capability("codex-cli")
    assert codex_cap is not None
    assert codex_cap.label == "Codex Cloud"
    assert codex_cap.mode == "task"
    assert codex_cap.requires_env is True
    assert codex_cap.supports_diff is True
    assert codex_cap.supports_apply is True

    # Non-cloud CLI runners and ACP runtimes cleanly report None.
    for runner in ("opencode-cli", "kimi-cli", "grok-cli", "glm-cli", "devin-cli", "hermes-acp"):
        assert cloud_mod.cloud_capability(runner) is None


def test_cloud_target_helpers_and_validation() -> None:
    assert cloud_mod.is_cloud_target("cloud") is True
    assert cloud_mod.is_cloud_target("cloud:env_abc") is True
    assert cloud_mod.is_cloud_target("") is False
    assert cloud_mod.is_cloud_target("srv_123") is False

    assert cloud_mod.cloud_env_from_target("cloud") == ""
    assert cloud_mod.cloud_env_from_target("cloud:env_abc") == "env_abc"
    assert cloud_mod.make_cloud_target("") == "cloud"
    assert cloud_mod.make_cloud_target("  env_abc  ") == "cloud:env_abc"

    with pytest.raises(ValueError, match="Invalid cloud environment"):
        cloud_mod.make_cloud_target("env bad spaces; rm -rf /")

    assert _validate_computer("cloud", "agent", runner="claude-cli") == "cloud"
    assert _validate_computer("cloud:env_123", "agent", runner="codex-cli") == "cloud:env_123"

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


def test_plan_agy_cloud_adds_remote_agent_and_omits_add_dir(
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
    assert plan.argv[plan.argv.index("--project") + 1] == "my-remote-proj"
    assert "--add-dir" not in plan.argv
    assert plan.after_turn is None
    assert not (tmp_path / ".agents").exists()
    assert "--output-format" in plan.argv
    assert "--conversation" in plan.argv
    assert plan.argv[plan.argv.index("--conversation") + 1] == "conv-42"


@pytest.mark.asyncio
async def test_claude_cloud_turn_creates_and_resumes_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[tuple[list[str], str | None]] = []

    async def _fake_subproc(argv: list[str], *, stdin_text: str | None = None, **_kw: Any):
        seen.append((list(argv), stdin_text))
        payload = {
            "ok": True,
            "session_id": "session_01XYZ",
            "url": "https://claude.ai/code/session_01XYZ",
        }
        return 0, json.dumps(payload), "", False

    monkeypatch.setattr("dodaios.agent_chat.runner_cli.claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr("dodaios.agent_chat.runner_cli._account_env", lambda _p: {})
    monkeypatch.setattr(cloud_runner, "_run_subproc", _fake_subproc)

    # First turn creates a new cloud session with optional environment.
    h1 = _FakeHandle("t1")
    status, err, sid = await cloud_runner.run_async_cloud_turn(
        h1,
        runner="claude-cli",
        prompt="Build feature X",
        cwd=tmp_path,
        model="claude-sonnet-4-6",
        effort="high",
        resume=None,
        cloud_env="ccpool_team",
    )
    assert (status, err, sid) == ("done", None, "session_01XYZ")
    assert seen[0][0][-3:] == ["--environment", "ccpool_team", "--cloud"]
    assert seen[0][1] == "Build feature X"
    assert any(
        "https://claude.ai/code/session_01XYZ" in e.get("payload", {}).get("text", "")
        for e in h1.events
    )

    # Follow-up turn routes directly to the saved cloud session id.
    h2 = _FakeHandle("t2")
    status2, err2, sid2 = await cloud_runner.run_async_cloud_turn(
        h2,
        runner="claude-cli",
        prompt="Also add tests",
        cwd=tmp_path,
        model="",
        effort="",
        resume="session_01XYZ",
        cloud_env="ccpool_team",
    )
    assert (status2, err2, sid2) == ("done", None, "session_01XYZ")
    assert seen[1][0][-2:] == ["--cloud", "session_01XYZ"]
    assert "--environment" not in seen[1][0]

    # Teleport helper returns the exact CLI command without running an interactive TUI.
    applied = cloud_runner.apply_cloud_result("claude-cli", "session_01XYZ", tmp_path)
    assert applied["ok"] is True
    assert applied["applied"] is False
    assert applied["command"] == "claude --teleport session_01XYZ"


@pytest.mark.asyncio
async def test_codex_cloud_turn_requires_env_and_polls_diff(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    h0 = _FakeHandle("t0")
    status0, err0, sid0 = await cloud_runner.run_async_cloud_turn(
        h0,
        runner="codex-cli",
        prompt="Fix bug",
        cwd=tmp_path,
        model="",
        effort="",
        resume=None,
        cloud_env="",
    )
    assert status0 == "error"
    assert err0 and "environment ID" in err0
    assert sid0 is None

    calls: list[list[str]] = []

    async def _fake_subproc(argv: list[str], **_kw: Any):
        calls.append(list(argv))
        if argv[1:3] == ["cloud", "exec"]:
            out = "Created task task_abc123\nhttps://chatgpt.com/codex/tasks/task_abc123"
            return 0, out, "", False
        if argv[1:3] == ["cloud", "status"]:
            return 0, "Status: ready (1 file changed)", "", False
        if argv[1:3] == ["cloud", "diff"]:
            return 0, "diff --git a/a.py b/a.py\n+fixed\n", "", False
        return 1, "", "unexpected", False

    monkeypatch.setattr("dodaios.agent_chat.runner_cli.codex_argv_prefix", lambda: ["codex"])
    monkeypatch.setattr("dodaios.agent_chat.runner_cli._account_env", lambda _p: {})
    monkeypatch.setattr(cloud_runner, "_git_branch", lambda _cwd: "main")
    monkeypatch.setattr(cloud_runner, "_run_subproc", _fake_subproc)

    h1 = _FakeHandle("t1")
    status, err, sid = await cloud_runner.run_async_cloud_turn(
        h1,
        runner="codex-cli",
        prompt="Fix bug",
        cwd=tmp_path,
        model="",
        effort="",
        resume=None,
        cloud_env="env_prod",
    )
    assert (status, err, sid) == ("done", None, "task_abc123")
    expected_exec = [
        "codex", "cloud", "exec", "--env", "env_prod", "--branch", "main", "Fix bug"
    ]
    assert calls[0] == expected_exec
    assert calls[1] == ["codex", "cloud", "status", "task_abc123"]
    assert calls[2] == ["codex", "cloud", "diff", "task_abc123"]
    full_text = "".join(e.get("payload", {}).get("text", "") for e in h1.events)
    assert "task_abc123" in full_text
    assert "+fixed" in full_text


def test_codex_cloud_environment_discovery_and_actions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("dodaios.agent_chat.runner_cli.codex_argv_prefix", lambda: ["codex"])
    monkeypatch.setattr("dodaios.agent_chat.runner_cli._account_env", lambda _p: {})

    sample_tasks = {
        "tasks": [
            {"environment_id": "env_1", "environment_label": "dodaios/main", "branch": "main"},
            {"environment_id": "env_1", "environment_label": "dodaios/main", "branch": "dev"},
            {"env_id": "env_2", "repo": "org/web"},
        ],
        "cursor": None,
    }

    def _fake_run(argv: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        if argv[1:3] == ["cloud", "list"]:
            return subprocess.CompletedProcess(argv, 0, json.dumps(sample_tasks), "")
        if argv[1:3] == ["cloud", "status"]:
            return subprocess.CompletedProcess(argv, 0, "Status: completed", "")
        if argv[1:3] == ["cloud", "diff"]:
            return subprocess.CompletedProcess(argv, 0, "--- a/x\n+++ b/x\n", "")
        if argv[1:3] == ["cloud", "apply"]:
            return subprocess.CompletedProcess(argv, 0, "Applied patch cleanly", "")
        return subprocess.CompletedProcess(argv, 1, "", "bad command")

    monkeypatch.setattr(cloud_mod.subprocess, "run", _fake_run)
    monkeypatch.setattr(cloud_runner.subprocess, "run", _fake_run)

    discovered = cloud_mod.list_cloud_environments("codex-cli", tmp_path)
    assert discovered["portal_url"] == "https://chatgpt.com/codex"
    assert [e["id"] for e in discovered["environments"]] == ["env_1", "env_2"]

    st = cloud_runner.read_cloud_status("codex-cli", "task_77", tmp_path)
    assert st["status"] == "ready"
    assert st["can_diff"] is True
    assert st["can_apply"] is True

    diff = cloud_runner.read_cloud_diff("codex-cli", "task_77", tmp_path)
    assert "+++ b/x" in diff["diff"]

    applied = cloud_runner.apply_cloud_result("codex-cli", "task_77", tmp_path)
    assert applied["ok"] is True
    assert applied["applied"] is True
    assert "Applied patch cleanly" in applied["output"]
