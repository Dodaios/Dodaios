"""Full coding-agent launch options: computer/cloud, repo/branch, effort, permissions, account."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from dodaios.agent_chat import model_lists
from dodaios.agent_chat.catalog import provider_row
from dodaios.agentic_ide import github_link
from dodaios.brain.delegate_tool import DelegateTool
from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.computers import service as computers_service
from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.orchestrator.verification import workdir
from dodaios.society import coding_threads
from tests.contract import test_workspace_chat_threads as workspace

rig = workspace.rig


@pytest.fixture
def launch_env(monkeypatch, rig):
    models = {
        "claude-cli": [
            {
                "id": "claude-opus-5-5",
                "label": "Claude Opus 5.5",
                "efforts": ["low", "medium", "high", "xhigh", "max", "ultracode"],
            }
        ],
        "codex-cli": [
            {
                "id": "gpt-6.2-astra",
                "label": "GPT-6.2 Astra",
                "efforts": ["low", "medium", "high", "xhigh", "max"],
                "speeds": [{"id": "priority", "label": "Fast"}],
            }
        ],
        "agy-cli": [
            {
                "id": "gemini-4-neon",
                "label": "Gemini 4 Neon",
                "efforts": ["low", "medium", "high"],
            }
        ],
    }
    installed = {"claude": True, "codex": True, "antigravity": True}

    async def detect():
        return installed

    monkeypatch.setattr(coding_threads, "_installed_clis", detect)
    monkeypatch.setattr(model_lists, "recall", lambda runner, **kwargs: models.get(runner))
    monkeypatch.setattr(
        rig.orchestrator.threads, "default_provider", lambda *args: provider_row("claude-api")
    )
    return models, installed


async def test_cloud_computer_sets_cloud_target_and_detects_repo(
    rig, launch_env, monkeypatch
):
    monkeypatch.setattr(github_link, "folder_repository", lambda folder: "Dodaios/Dodaios")
    monkeypatch.setattr(
        workdir,
        "for_new_thread",
        lambda *args: pytest.fail("cloud thread must not allocate worktree"),
    )

    receipt = await workspace.create(
        rig,
        cli="Claude Code",
        model="Opus 5.5",
        effort="extra high",
        computer="Anthropic Cloud",
        cloud_branch="main",
    )

    assert receipt["status"] == "created", receipt
    await rig.settle()
    [session] = rig.threads()
    assert session.provider == "claude-api"
    assert session.model == "claude-opus-5-5"
    assert session.effort == "xhigh"
    assert session.computer_id == "cloud"
    assert session.cloud_repo == "Dodaios/Dodaios"
    assert session.cloud_branch == "main"
    agent_row = receipt["agents"][0]
    assert agent_row["computer_id"] == "cloud"
    assert agent_row["cloud_repo"] == "Dodaios/Dodaios"
    assert agent_row["cloud_branch"] == "main"


async def test_cloud_phrase_infers_cli_when_cli_and_model_are_omitted(rig, launch_env):
    receipt = await workspace.create(rig, cli=None, computer="Codex Cloud")
    assert receipt["status"] == "created", receipt
    await rig.settle()
    [session] = rig.threads()
    assert session.provider == "openai-codex"
    assert session.computer_id == "cloud"


async def test_cloud_target_is_refused_for_runner_without_cloud_support(rig, launch_env):
    receipt = await workspace.create(
        rig, cli="Antigravity", model="Gemini 4 Neon", computer="cloud"
    )
    assert receipt["status"] == "not_accepted", receipt
    assert receipt["kind"] == "computer"
    assert rig.threads() == []


async def test_cloud_repo_alone_enables_cloud_mode_and_validates_slug(rig, launch_env):
    bad = await workspace.create(rig, cli="Claude Code", cloud_repo="not a valid repo")
    assert bad["status"] == "not_accepted" and bad["kind"] == "cloud_repo"
    assert rig.threads() == []

    good = await workspace.create(
        rig, cli="Claude Code", cloud_repo="Dodaios/Dodaios", cloud_branch="release/6.2"
    )
    assert good["status"] == "created", good
    await rig.settle()
    [session] = rig.threads()
    assert session.computer_id == "cloud"
    assert session.cloud_repo == "Dodaios/Dodaios"
    assert session.cloud_branch == "release/6.2"


async def test_remote_ssh_computer_accepts_remote_folder_and_skips_local_cli_check(
    rig, launch_env, monkeypatch
):
    fake_computers = [
        SimpleNamespace(id="comp-linux-1", name="Linux Build Box", host="10.0.0.42", enabled=True),
        SimpleNamespace(id="comp-mac-2", name="Mac Studio", host="mac.local", enabled=True),
    ]
    monkeypatch.setattr(
        computers_service,
        "get_service",
        lambda: SimpleNamespace(all=lambda: fake_computers),
    )
    # Even if Claude Code is not installed locally, a remote SSH computer runs its own CLI.
    launch_env[1]["claude"] = False
    monkeypatch.setattr(
        workdir,
        "for_new_thread",
        lambda *args: pytest.fail("remote thread must not allocate worktree"),
    )

    receipt = await rig.orchestrator.run(
        {
            "action": "create",
            "cli": "Claude Code",
            "model": "Opus 5.5",
            "computer": "Linux Build Box",
            "folder": "/home/ruben/dodaios",
            "prompt": "Run the remote test suite.",
        }
    )

    assert receipt["status"] == "created", receipt
    await rig.settle()
    [session] = rig.threads()
    assert session.computer_id == "comp-linux-1"
    assert session.cwd == "/home/ruben/dodaios"
    assert receipt["agents"][0]["computer_id"] == "comp-linux-1"


async def test_unknown_computer_returns_clarification_with_candidates(
    rig, launch_env, monkeypatch
):
    fake_computers = [
        SimpleNamespace(id="comp-linux-1", name="Linux Build Box", host="10.0.0.42", enabled=True),
    ]
    monkeypatch.setattr(
        computers_service,
        "get_service",
        lambda: SimpleNamespace(all=lambda: fake_computers),
    )

    receipt = await workspace.create(rig, cli="Claude Code", computer="Nonexistent Box")
    assert receipt["status"] == "needs_clarification", receipt
    assert receipt["kind"] == "computer"
    assert "local" in receipt["candidates"]
    assert "cloud" in receipt["candidates"]
    assert any("Linux Build Box" in c for c in receipt["candidates"])
    assert rig.threads() == []


@pytest.mark.parametrize(
    ("spoken", "expected"),
    [
        ("maximal", "max"),
        ("extra high", "xhigh"),
        ("hoch", "high"),
        ("mittel", "medium"),
        ("niedrig", "low"),
        ("ultracode", "ultracode"),
    ],
)
async def test_spoken_effort_synonyms_resolve_cleanly(rig, launch_env, spoken, expected):
    receipt = await workspace.create(
        rig, cli="Claude Code", model="Opus 5.5", effort=spoken
    )
    assert receipt["status"] == "created", receipt
    await rig.settle()
    [session] = rig.threads()
    assert session.effort == expected
    assert receipt["agents"][0]["effort"] == expected


async def test_unknown_effort_returns_clarification(rig, launch_env):
    receipt = await workspace.create(
        rig, cli="Claude Code", model="Opus 5.5", effort="banana"
    )
    assert receipt["status"] == "needs_clarification", receipt
    assert receipt["kind"] == "effort"
    assert "high" in receipt["candidates"]
    assert rig.threads() == []


async def test_permission_mode_plan_and_ask_and_refusal(rig, launch_env):
    plan = await workspace.create(
        rig, cli="Claude Code", model="Opus 5.5", permission_mode="Plan Mode"
    )
    assert plan["status"] == "created", plan
    await rig.settle()
    [session] = rig.threads()
    assert session.permission_mode == "plan"
    assert session.build_mode != ""
    assert plan["agents"][0]["permission_mode"] == "plan"

    bad = await workspace.create(
        rig, cli="Claude Code", model="Opus 5.5", permission_mode="unknown-mode"
    )
    assert bad["status"] == "needs_clarification" and bad["kind"] == "permission_mode"


async def test_account_selection_by_label_and_unknown_refusal(rig, launch_env, monkeypatch):
    from dodaios import agent_accounts

    accounts = [
        SimpleNamespace(id="claude:default", label="Default", platform="claude", builtin=True),
        SimpleNamespace(id="claude:work", label="Work Max", platform="claude", builtin=False),
    ]
    monkeypatch.setattr(agent_accounts, "platforms", lambda: ("claude",))
    monkeypatch.setattr(agent_accounts, "list_accounts", lambda platform: accounts)
    monkeypatch.setattr(
        agent_accounts,
        "resolve",
        lambda aid: next((a for a in accounts if a.id == aid), None),
    )
    monkeypatch.setattr(
        agent_accounts, "describe", lambda acc: SimpleNamespace(connected=True)
    )
    from dodaios.agent_chat import launch_models

    monkeypatch.setattr(
        launch_models, "check_launch_login", lambda row, *, account_id="": None
    )

    receipt = await workspace.create(
        rig, cli="Claude Code", model="Opus 5.5", account="Work Max"
    )
    assert receipt["status"] == "created", receipt
    await rig.settle()
    [session] = rig.threads()
    assert session.account_id == "claude:work"
    assert receipt["agents"][0]["account_id"] == "claude:work"

    bad = await workspace.create(
        rig, cli="Claude Code", model="Opus 5.5", account="Missing Account"
    )
    assert bad["status"] == "needs_clarification" and bad["kind"] == "account"


async def test_workspace_tool_and_delegate_forward_all_coding_agent_options(rig, launch_env):
    tool = WorkspaceOrchestrationTool(rig.orchestrator)
    props = tool.schema["properties"]
    for key in ("computer", "cloud_repo", "cloud_branch", "permission_mode", "account"):
        assert key in props
        assert key in props["agents"]["items"]["properties"]

    ctx = ExecutionContext(
        trace_id=uuid4(),
        user_utterance="Start an Opus 5.5 agent in Anthropic Cloud",
        config={},
        memory_read=None,
    )
    result = await tool.execute(
        {
            "action": "create",
            "cli": "Claude Code",
            "model": "Opus 5.5",
            "effort": "high",
            "computer": "cloud",
            "cloud_repo": "Dodaios/Dodaios",
            "cloud_branch": "main",
            "permission_mode": "plan",
            "prompt": "Investigate the settings persistence bug.",
        },
        ctx,
    )
    assert result.success and result.output["status"] == "created", result
    await rig.settle()
    [session] = rig.threads()
    assert session.computer_id == "cloud"
    assert session.cloud_repo == "Dodaios/Dodaios"
    assert session.cloud_branch == "main"
    assert session.permission_mode == "plan"

    captured: list[dict] = []

    class FakeOrchestratorTool:
        async def execute(self, args: dict, _ctx: ExecutionContext) -> ToolResult:
            captured.append(args)
            return ToolResult(True, {"status": "created", "job_id": "job_1234abcd"})

    delegate = DelegateTool(lambda: {"workspace-orchestrate": FakeOrchestratorTool()})
    d_res = await delegate.execute(
        {
            "target": "coding_agent:claude",
            "task": "Fix the voice settings bug.",
            "options": {
                "model": "Opus 5.5",
                "effort": "max",
                "computer_id": "cloud",
                "cloud_repo": "Dodaios/Dodaios",
                "cloud_branch": "main",
                "permission_mode": "auto",
                "account_id": "claude:work",
            },
        },
        ctx,
    )
    assert d_res.success, d_res
    assert len(captured) == 1
    sent = captured[0]
    assert sent["computer"] == "cloud"
    assert sent["cloud_repo"] == "Dodaios/Dodaios"
    assert sent["cloud_branch"] == "main"
    assert sent["permission_mode"] == "auto"
    assert sent["account"] == "claude:work"
    assert sent["effort"] == "max"
    assert sent["model"] == "Opus 5.5"
