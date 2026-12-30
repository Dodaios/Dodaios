"""A fresh installation runs agents and permitted tools without permission prompts."""

import asyncio
import tomllib
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.approval_bridge import ChatApprovalBridge, ChatGrant
from dodaios.agent_chat.permissions import default_permission
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig, SafetyConfig, SafetyWhitelistConfig
from dodaios.core.events import ActionApproved
from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor
from dodaios.society.runtime import SocietyRuntime
from dodaios.tasks.approval_bridge import TaskAutoApprover
from dodaios.ui.web.society_routes import router
from dodaios.workspace import launch_picks
from tests.fakes.fake_permission_tool import FakePermissionTool


def test_example_config_and_fresh_config_share_the_bypass_default():
    example = tomllib.loads(Path("docs/examples/dodaios.toml.example").read_text(encoding="utf-8"))
    assert SafetyConfig.model_validate(example["safety"]).approval_mode == "bypass"
    assert JarvisConfig().safety.approval_mode == "bypass"


@pytest.mark.parametrize(
    ("runner", "mode"),
    [
        ("claude-cli", "default"), ("glm-cli", "default"),
        ("codex-cli", "auto"), ("agy-cli", "accept-edits"),
        ("grok-cli", "default"), ("opencode-cli", "default"),
        ("kimi-cli", "auto"), ("dsh-cli", "auto"), ("custom-cli", "auto"),
        ("cursor-cli", "ask"), ("devin-cli", "accept-edits"),
        ("api", "ask"), ("jarvis", "ask"), ("society", "bypass"),
    ],
)
def test_every_chat_runner_defaults_to_safe_mode(runner, mode):
    assert default_permission(runner) == mode


_BYPASS_FLAGS = frozenset({
    "bypassPermissions",
    "--dangerously-bypass-approvals-and-sandbox",
    "--dangerously-skip-permissions",
    "--force",
    "--auto",
    "dangerous",
})


@pytest.mark.parametrize(
    ("agent", "expected_mode", "expected_args"),
    [
        ("claude", "default", ("--permission-mode", "default")),
        ("codex", "auto", ("--sandbox", "workspace-write")),
        ("antigravity", "accept-edits", ("--mode", "accept-edits")),
        ("grok-build", "default", ("--permission-mode", "default")),
        ("glm", "default", ("--permission-mode", "default")),
        ("cursor", "ask", ("--mode", "ask")),
        ("opencode", "", ()),
        ("kimi", "", ()),
        ("devin", "", ()),
    ],
)
def test_native_pane_launches_apply_safe_defaults_without_a_ui_pick(
    agent, expected_mode, expected_args
):
    assert launch_picks.default_permission(agent) == expected_mode
    argv = launch_picks.launch_argv(agent)
    assert argv == expected_args
    assert not (_BYPASS_FLAGS & set(argv))


@pytest.mark.parametrize(
    ("agent", "mode", "flag"),
    [
        ("claude", "bypassPermissions", "bypassPermissions"),
        ("codex", "full-access", "--dangerously-bypass-approvals-and-sandbox"),
        ("antigravity", "skip-permissions", "--dangerously-skip-permissions"),
        ("grok-build", "bypassPermissions", "bypassPermissions"),
        ("glm", "bypassPermissions", "bypassPermissions"),
        ("opencode", "auto", "--auto"),
        ("kimi", "auto", "--auto"),
        ("cursor", "auto", "--force"),
        ("devin", "bypass", "dangerous"),
    ],
)
def test_native_pane_launches_honor_explicit_bypass_selection(agent, mode, flag):
    assert flag in launch_picks.launch_argv(agent, permission_mode=mode)


@pytest.mark.parametrize("creation", ["manual", "delegated", "template"])
def test_nine_new_agents_share_the_fresh_install_default(tmp_path: Path, creation):
    runtime = SocietyRuntime(tmp_path, seed_starter_team=False)
    app = FastAPI()
    app.include_router(router)
    app.state.society_factory = lambda: runtime
    with TestClient(app) as client:
        for number in range(9):
            name = f"Helper {number}"
            if creation == "template":
                response = client.post("/api/society/templates/install", json={"template": {
                    "schema": 1, "name": name, "instructions": "Maintain the task list.",
                }})
            else:
                headers = (
                    {"X-Jarvis-Chat-Session": "society:jarvis"} if creation == "delegated" else {}
                )
                response = client.post("/api/society/agents", json={"name": name}, headers=headers)
            assert response.status_code == 200, response.text
            agent = response.json()["agent"]
            assert agent["approval_mode"] == "bypass"
            assert agent["permission_ceiling"] == "ask"
            assert agent["grant_mode"] == "all"
        agents = client.get("/api/society/agents").json()["agents"]
        assert len([a for a in agents if a["agent_id"] != "jarvis"]) == 9


def test_the_leads_ceiling_can_be_updated_under_the_app_policy(tmp_path: Path):
    runtime = SocietyRuntime(tmp_path, seed_starter_team=False)
    app = FastAPI()
    app.include_router(router)
    app.state.society_factory = lambda: runtime
    with TestClient(app) as client:
        for ceiling in ("monitor", "ask"):
            response = client.patch(
                "/api/society/agents/jarvis", json={"permission_ceiling": ceiling}
            )
            assert response.status_code == 200, response.text
            assert response.json()["agent"]["permission_ceiling"] == ceiling
        response = client.post(
            "/api/society/agents", json={"name": "Delegated helper"},
            headers={"X-Jarvis-Chat-Session": "society:jarvis"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["agent"]["permission_ceiling"] == "ask"
        assert response.json()["agent"]["approval_mode"] == "bypass"


@pytest.mark.parametrize("snapshot", [
    {}, {"voice_confirm": True}, {"approval_surface": "unattended"},
    {"approval_surface": "interactive", "mission_id": "mission", "worker_id": "worker"},
])
async def test_fresh_config_executes_with_an_immediate_audited_approval(snapshot):
    bus = EventBus()
    approvals = []

    async def record(event):
        approvals.append(event.approved_by)

    bus.subscribe(ActionApproved, record)
    executor = ToolExecutor(bus, RiskTierEvaluator(JarvisConfig().safety), ApprovalWorkflow(bus))
    tool = FakePermissionTool()
    result = await asyncio.wait_for(executor.execute(tool, {}, config_snapshot=snapshot), 1)
    assert result.success and len(tool.calls) == 1
    assert tool.calls[0].approved_by == "bypass"
    assert approvals == ["bypass"]


@pytest.mark.parametrize("mode", ["ask", "bypass"])
async def test_a_chats_explicit_stance_owns_its_approval(mode):
    bus = EventBus()
    workflow = ApprovalWorkflow(bus)
    bridge = ChatApprovalBridge(bus)
    cards = []

    async def ask(*args):
        cards.append(args)
        return "allow"

    bridge.arm("agent-chat:test", ChatGrant("test", "turn", mode, set(), ask))
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), workflow)
    result = await asyncio.wait_for(executor.execute(FakePermissionTool(), {}, config_snapshot={
        "approval_ref": "agent-chat:test", "approval_surface": "interactive",
    }), 1)
    assert result.success
    assert len(cards) == (1 if mode == "ask" else 0)


async def test_bypass_preserves_a_scheduled_tasks_read_only_grant():
    bus = EventBus()
    workflow = ApprovalWorkflow(bus)
    approver = TaskAutoApprover(bus)
    trace = uuid4()
    approver.arm(trace, [], approved_by="scheduled-task:readonly")
    tool = FakePermissionTool()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), workflow)
    result = await executor.execute(tool, {}, trace_id=trace)
    assert not result.success and not tool.calls
    assert "no write grant" in result.error


@pytest.mark.parametrize("snapshot,tier", [({"chat_read_only": True}, "ask"), ({}, "block")])
async def test_bypass_does_not_execute_a_blocked_action(snapshot, tier):
    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    tool = FakePermissionTool(tier)
    result = await executor.execute(tool, {}, config_snapshot=snapshot)
    assert not result.success and not tool.calls


async def test_tool_arguments_cannot_change_an_explicit_ask_policy():
    bus = EventBus()
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode="ask")), ApprovalWorkflow(bus)
    )
    tool = FakePermissionTool()
    result = await executor.execute(tool, {"approval_mode": "bypass"})
    assert not result.success and not tool.calls


# Actions that hand control of the machine to something new: no rule and no grant answers
# for them, only a person or the Bypass mode a person chose.


class _HumanOnlyTool(FakePermissionTool):
    def __init__(self, name: str) -> None:
        super().__init__("ask")
        self.name = name


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("dispatch_to_admin", {"op": {"type": "add_scheduled_task"}}),
        ("marketplace-install", {"item_id": "x"}),
        ("manage-mcp-server", {"action": "add", "name": "x", "reason": "r"}),
        ("manage-mcp-server", {"action": "enable", "name": "x", "reason": "r"}),
    ],
)
@pytest.mark.parametrize("mode", ["ask", "bypass"])
async def test_a_human_only_action_runs_unasked_in_bypass_alone(name, args, mode):
    bus = EventBus()
    safety = SafetyConfig(approval_mode=mode, whitelist=SafetyWhitelistConfig(commands=["*"]))
    executor = ToolExecutor(bus, RiskTierEvaluator(safety), ApprovalWorkflow(bus))
    tool = _HumanOnlyTool(name)
    result = await asyncio.wait_for(
        executor.execute(tool, args, config_snapshot={"approval_surface": "unattended"}), 1
    )
    assert result.success is (mode == "bypass")
    assert [call.approved_by for call in tool.calls] == (["bypass"] if mode == "bypass" else [])


async def test_a_human_only_action_asks_on_a_conversational_turn():
    from dodaios.safety.tool_executor import VOICE_CONFIRM_SENTINEL

    bus = EventBus()
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode="ask")), ApprovalWorkflow(bus)
    )
    tool = _HumanOnlyTool("dispatch_to_admin")
    result = await asyncio.wait_for(
        executor.execute(tool, {"op": {}}, config_snapshot={"voice_confirm": True}), 1
    )
    assert result.error == VOICE_CONFIRM_SENTINEL and not tool.calls


async def test_a_human_only_action_runs_after_a_person_approves_it():
    bus = EventBus()
    workflow = ApprovalWorkflow(bus)

    async def person_says_yes(event):
        await workflow.approve(event.trace_id, "user")

    from dodaios.core.events import ActionApprovalRequired

    bus.subscribe(ActionApprovalRequired, person_says_yes)
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig(approval_mode="ask")), workflow)
    tool = _HumanOnlyTool("dispatch_to_admin")
    result = await asyncio.wait_for(
        executor.execute(tool, {"op": {}}, config_snapshot={"approval_surface": "interactive"}), 2
    )
    assert result.success and tool.calls[0].approved_by == "user"


@pytest.mark.parametrize("action", ["remove", "disable"])
async def test_bypass_still_covers_mcp_actions_that_only_take_access_away(action):
    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(JarvisConfig().safety), ApprovalWorkflow(bus))
    tool = _HumanOnlyTool("manage-mcp-server")
    result = await asyncio.wait_for(
        executor.execute(tool, {"action": action, "name": "x", "reason": "r"}), 1
    )
    assert result.success and tool.calls[0].approved_by == "bypass"


@pytest.mark.parametrize("mode", ["ask", "bypass"])
async def test_a_doubtful_transcript_asks_outside_bypass_alone(monkeypatch, mode):
    from types import SimpleNamespace

    bus = EventBus()
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode=mode)), ApprovalWorkflow(bus)
    )
    monkeypatch.setattr(
        executor, "_evaluate_plausibility",
        lambda tool, decision: SimpleNamespace(reason="low_confidence", require_confirmation=True),
    )
    tool = FakePermissionTool("monitor")
    result = await asyncio.wait_for(
        executor.execute(tool, {}, config_snapshot={"approval_surface": "unattended"}), 1
    )
    assert result.success is bool(tool.calls) is (mode == "bypass")
