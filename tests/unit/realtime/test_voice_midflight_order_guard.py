"""Regression tests for live voice mid-flight interjections and bypass permissions.

Covers the 2026-12-06 live voice incident:
1. User orders a coding agent spawn (German).
2. Assistant runs read-only lookups (workspace-orchestrate status, catalog).
3. User interjects mid-flight with a brief question ("Wieso?").
4. Assistant calls workspace-orchestrate create — must not be falsely blocked
   by the turn-shape guard while the explicit order is uncancelled and
   unfulfilled.
5. Voice calls carrying ``approval_ref="voice:<call_id>"`` honor the app's
   ``safety.approval_mode == "bypass"`` for routine ask-tier actions without
   weakening human-only, bound-chat, or standalone-question boundaries.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig, SafetyConfig
from dodaios.core.events import ActionApproved
from dodaios.core.protocols import SupervisorToolDescriptor, ToolResult
from dodaios.realtime.tools import RealtimeToolBridge
from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor
from dodaios.speech.google_voice_tools import GoogleVoiceTools
from tests.fakes.fake_permission_tool import FakePermissionTool

_SPAWN_ORDER_DE = (
    "Kannst du mir bitte kurz ein Gemini Neon Agent spawnen, "  # i18n-allow: live utterance
    "welcher ein Review der Codebase macht?"  # i18n-allow: live utterance
)


class _StubWorkspaceGateway:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def execute(self, args: dict[str, Any], _trace_id: str) -> dict[str, Any]:
        self.calls.append(dict(args))
        if args.get("action") == "status":
            return {"status": "ok", "workspaces": [{"name": "Dodaios"}]}
        return {
            "status": "ok",
            "created": True,
            "agents": [{"terminal_id": "thread:neon-1", "cli": args.get("cli", "")}],
            "deliveries": [{"terminal_id": "thread:neon-1", "accepted": True}],
        }


class _CatalogTool:
    name = "society-agent-catalog"
    description = "List available coding models and agents."
    risk_tier = "safe"
    is_action_tool = False
    schema: dict[str, Any] = {"type": "object", "properties": {}}

    async def execute(self, _args: dict[str, Any], _ctx: Any) -> ToolResult:
        return ToolResult(success=True, output={"models": ["gemini-4-neon"]})


class _RecordingGateway:
    def __init__(self, descriptors: list[SupervisorToolDescriptor]) -> None:
        self._items = tuple(descriptors)
        self.executed: list[tuple[str, dict[str, Any]]] = []

    def catalog(self) -> tuple[SupervisorToolDescriptor, ...]:
        return self._items

    def voice_catalog(self) -> tuple[SupervisorToolDescriptor, ...]:
        return self._items

    async def execute(
        self, name: str, arguments: dict[str, Any], _request: Any
    ) -> ToolResult:
        self.executed.append((name, dict(arguments)))
        return ToolResult(success=True, output={"ok": True})

    async def publish_guard_denied(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def _workspace_descriptor() -> SupervisorToolDescriptor:
    tool = WorkspaceOrchestrationTool(_StubWorkspaceGateway())
    return SupervisorToolDescriptor(
        name=tool.name,
        description=tool.description,
        input_schema=tool.schema,
        risk_tier="monitor",
        is_action_tool=tool.is_action_tool,
        risk_tier_for_args=tool.risk_tier_for_args,
        describe_args=tool.describe_args,
    )


def _catalog_descriptor() -> SupervisorToolDescriptor:
    return SupervisorToolDescriptor(
        name="society-agent-catalog",
        description="Read catalog.",
        input_schema={"type": "object", "properties": {}},
        risk_tier="safe",
        is_action_tool=False,
    )


def _briefing(*lines: str) -> str:
    return (
        "<voice_instructions>Complete the task for the agent.</voice_instructions>\n"
        "<talker_agent_context>\n" + "\n".join(lines) + "\n</talker_agent_context>"
    )


def _hook_note(tool: str, said: str, server: str = "dodaios") -> str:
    return json.dumps({
        "toolCall": {
            "name": "call_mcp_tool",
            "args": {"ServerName": server, "ToolName": tool, "Arguments": {}},
        },
        "lastUserInput": said,
    })


def _wire_for(bridge: RealtimeToolBridge, canonical: str) -> str:
    for decl in bridge.declarations:
        if bridge._declared_name_for_wire(decl["name"]) == canonical:
            return str(decl["name"])
    raise AssertionError(f"{canonical} not declared")


def _create_args() -> dict[str, Any]:
    return {
        "action": "create",
        "cli": "antigravity",
        "model": "gemini-4-neon",
        "mode": "chat",
        "project": "Dodaios",
        "folder": "/Users/Harald/Dodaios",
        "prompt": "Review the codebase and report findings.",
    }


@pytest.mark.asyncio
async def test_google_voice_midflight_question_does_not_block_explicit_spawn_order(
    tmp_path, monkeypatch
) -> None:
    """Exact 2026-12-06 repro: order -> read-only lookups -> 'Wieso?' -> create."""
    from dodaios.live import identity

    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    gateway = _RecordingGateway([_workspace_descriptor(), _catalog_descriptor()])
    bridge = RealtimeToolBridge(
        gateway=gateway,
        language="de",
        compact=True,
        interactive_approval_ref="voice:call-repro",
    )
    cfg = JarvisConfig()
    tools = GoogleVoiceTools(cfg, "call-repro", "de", bridge)
    tools.url = "http://127.0.0.1:9999/mcp"
    workspace = tmp_path / "conversation"
    workspace.mkdir()
    tools.configure(workspace, {})
    await tools.admit(workspace)

    ws_wire = _wire_for(bridge, "workspace-orchestrate")
    cat_wire = _wire_for(bridge, "society-agent-catalog")
    req_file = workspace / ".agents" / "tool-request.json"

    # Step 1-2: read-only lookups while fulfilling the explicit spawn order.
    step1_briefing = _briefing(
        f'[17:00:01] user: "{_SPAWN_ORDER_DE}"',
        '[17:00:02] talker: "Ich schaue kurz nach."',  # i18n-allow: live utterance
    )
    req_file.write_text(_hook_note(ws_wire, step1_briefing), encoding="utf-8")
    status_res = await tools.invoke(ws_wire, {"action": "status"})
    assert status_res["success"] is True

    req_file.write_text(_hook_note(cat_wire, step1_briefing), encoding="utf-8")
    cat_res = await tools.invoke(cat_wire, {})
    assert cat_res["success"] is True

    # Step 3-4: user interjects "Wieso?" mid-flight; assistant executes create.
    step3_briefing = _briefing(
        f'[17:00:01] user: "{_SPAWN_ORDER_DE}"',
        '[17:00:02] talker: "Ich schaue kurz nach."',  # i18n-allow: live utterance
        '[17:00:05] user: "Wieso?"',  # i18n-allow: live utterance
        '[17:00:06] talker: "Ich prüfe gerade das Modell."',  # i18n-allow: live utterance
    )
    req_file.write_text(_hook_note(ws_wire, step3_briefing), encoding="utf-8")
    create_res = await tools.invoke(ws_wire, _create_args())

    assert create_res["success"] is True, create_res
    assert gateway.executed[-1][0] == "workspace-orchestrate"
    assert gateway.executed[-1][1]["action"] == "create"

    # Once fulfilled, a subsequent "Wieso?" must NOT re-trigger a second create.
    after_briefing = _briefing(
        f'[17:00:01] user: "{_SPAWN_ORDER_DE}"',
        '[17:00:02] talker: "Ich schaue kurz nach."',  # i18n-allow: live utterance
        '[17:00:05] user: "Wieso?"',  # i18n-allow: live utterance
        '[17:00:08] talker: "Der Agent läuft."',  # i18n-allow: live utterance
        '[17:00:10] user: "Wieso?"',  # i18n-allow: live utterance
    )
    req_file.write_text(_hook_note(ws_wire, after_briefing), encoding="utf-8")
    second_res = await tools.invoke(ws_wire, _create_args())
    assert second_res["success"] is False
    assert second_res.get("blocked") is True


@pytest.mark.asyncio
async def test_realtime_bridge_retains_uncancelled_order_across_midflight_interjection() -> None:
    """Direct realtime voice sessions also retain an unfulfilled order across 'Wieso?'."""
    gateway = _RecordingGateway([_workspace_descriptor(), _catalog_descriptor()])
    bridge = RealtimeToolBridge(gateway=gateway, language="de", compact=True)
    ws_wire = _wire_for(bridge, "workspace-orchestrate")

    await bridge.handle_user_transcript(_SPAWN_ORDER_DE)
    _name, status_res = await bridge.execute(wire_name=ws_wire, arguments={"action": "status"})
    assert status_res["success"] is True

    await bridge.handle_user_transcript("Wieso?")  # i18n-allow: live utterance
    _name, create_res = await bridge.execute(wire_name=ws_wire, arguments=_create_args())
    assert create_res["success"] is True, create_res

    # After fulfillment, another "Wieso?" cannot spawn again.
    await bridge.handle_user_transcript("Wieso?")  # i18n-allow: live utterance
    _name, duplicate_res = await bridge.execute(wire_name=ws_wire, arguments=_create_args())
    assert duplicate_res["success"] is False
    assert duplicate_res.get("blocked") is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "interjection",
    [
        "Nein, stopp.",  # i18n-allow: German speech fixture
        "Abbrechen.",  # i18n-allow: German speech fixture
        "Doch nicht, lass es.",  # i18n-allow: German speech fixture
        "Cancel that.",
        "And what will the weather be tomorrow?",
        "Wie wird das Wetter morgen?",  # i18n-allow: German speech fixture
        "Schau lieber auf den bestehenden Agenten drauf.",  # i18n-allow: German speech fixture
        "Hallo!",  # i18n-allow: German speech fixture
    ],
)
async def test_cancellation_topic_shift_or_greeting_revokes_active_order(
    interjection: str,
) -> None:
    gateway = _RecordingGateway([_workspace_descriptor()])
    bridge = RealtimeToolBridge(gateway=gateway, language="de", compact=True)
    ws_wire = _wire_for(bridge, "workspace-orchestrate")

    await bridge.handle_user_transcript(_SPAWN_ORDER_DE)
    await bridge.handle_user_transcript(interjection)
    _name, res = await bridge.execute(wire_name=ws_wire, arguments=_create_args())

    assert res["success"] is False
    assert res.get("blocked") is True
    assert gateway.executed == []


@pytest.mark.asyncio
async def test_standalone_question_without_prior_order_remains_blocked_in_bypass_mode() -> None:
    """Bypass mode does not let a standalone question or greeting spawn an agent."""
    bus = EventBus()
    ws_gateway = _StubWorkspaceGateway()
    ws_tool = WorkspaceOrchestrationTool(ws_gateway)
    executor = ToolExecutor(
        bus,
        RiskTierEvaluator(SafetyConfig(approval_mode="bypass")),
        ApprovalWorkflow(bus),
    )
    manager = SimpleNamespace(_tools={}, _tool_executor=executor)
    gateway = BrainSupervisorToolGateway(manager, workspace_tool=ws_tool)
    bridge = RealtimeToolBridge(
        gateway=gateway,
        language="de",
        compact=True,
        interactive_approval_ref="voice:call-standalone",
    )
    ws_wire = _wire_for(bridge, "workspace-orchestrate")

    for utterance in ("Wieso?", "Was geht ab?", "Hallo!"):  # i18n-allow: German speech fixtures
        _name, res = await bridge.execute_client_tool(
            ws_wire, _create_args(), client_prompt=utterance
        )
        assert res["success"] is False
        assert res.get("blocked") is True
    assert ws_gateway.calls == []


@pytest.mark.asyncio
async def test_google_voice_cancellation_then_question_remains_blocked(
    tmp_path, monkeypatch
) -> None:
    """Order -> cancellation -> 'Wieso?' must never revive the cancelled order."""
    from dodaios.live import identity

    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    gateway = _RecordingGateway([_workspace_descriptor()])
    bridge = RealtimeToolBridge(
        gateway=gateway,
        language="de",
        compact=True,
        interactive_approval_ref="voice:call-cancel",
    )
    tools = GoogleVoiceTools(JarvisConfig(), "call-cancel", "de", bridge)
    workspace = tmp_path / "conversation"
    workspace.mkdir()
    tools.configure(workspace, {})
    await tools.admit(workspace)

    ws_wire = _wire_for(bridge, "workspace-orchestrate")
    briefing = _briefing(
        f'[17:00:01] user: "{_SPAWN_ORDER_DE}"',
        '[17:00:02] talker: "Ich schaue kurz nach."',  # i18n-allow: live utterance
        '[17:00:04] user: "Nein, abbrechen."',  # i18n-allow: live utterance
        '[17:00:05] talker: "Okay, abgebrochen."',  # i18n-allow: live utterance
        '[17:00:07] user: "Wieso?"',  # i18n-allow: live utterance
    )
    (workspace / ".agents" / "tool-request.json").write_text(
        _hook_note(ws_wire, briefing), encoding="utf-8"
    )
    res = await tools.invoke(ws_wire, _create_args())
    assert res["success"] is False
    assert res.get("blocked") is True
    assert gateway.executed == []


@pytest.mark.asyncio
async def test_voice_interactive_ref_honors_bypass_permissions_mode() -> None:
    """Google voice calls pass approval_ref='voice:<id>'; bypass must still apply."""
    bus = EventBus()
    approvals: list[str] = []

    async def _record(event: ActionApproved) -> None:
        approvals.append(event.approved_by)

    bus.subscribe(ActionApproved, _record)
    ask_tool = FakePermissionTool("ask")
    ask_tool.name = "open_app"
    executor = ToolExecutor(
        bus,
        RiskTierEvaluator(SafetyConfig(approval_mode="bypass")),
        ApprovalWorkflow(bus),
    )
    manager = SimpleNamespace(_tools={"open_app": ask_tool}, _tool_executor=executor)
    gateway = BrainSupervisorToolGateway(manager)
    bridge = RealtimeToolBridge(
        gateway=gateway,
        language="de",
        compact=True,
        interactive_approval_ref="voice:call-bypass",
    )

    _name, result = await asyncio.wait_for(
        bridge.execute_client_tool(
            "open_app", {}, client_prompt="Öffne bitte Safari."  # i18n-allow: German fixture
        ),
        timeout=1.5,
    )
    assert result["success"] is True, result
    assert len(ask_tool.calls) == 1
    assert ask_tool.calls[0].approved_by == "bypass"
    assert approvals == ["bypass"]


@pytest.mark.asyncio
async def test_voice_interactive_ref_still_asks_when_approval_mode_is_ask() -> None:
    """Non-bypass ('ask') mode must still require approval on voice:<id> calls."""
    from dodaios.core.events import ActionApprovalRequired

    bus = EventBus()
    workflow = ApprovalWorkflow(bus)
    required: list[ActionApprovalRequired] = []

    async def _deny(event: ActionApprovalRequired) -> None:
        required.append(event)
        await workflow.deny(event.trace_id, reason="user_denied_in_test")

    bus.subscribe(ActionApprovalRequired, _deny)
    ask_tool = FakePermissionTool("ask")
    ask_tool.name = "open_app"
    executor = ToolExecutor(
        bus,
        RiskTierEvaluator(SafetyConfig(approval_mode="ask")),
        workflow,
    )
    result = await asyncio.wait_for(
        executor.execute(
            ask_tool,
            {},
            config_snapshot={
                "approval_surface": "interactive",
                "approval_ref": "voice:call-ask",
            },
        ),
        timeout=2.0,
    )
    assert result.success is False
    assert len(required) == 1
    assert required[0].approval_ref == "voice:call-ask"
    assert ask_tool.calls == []


@pytest.mark.asyncio
async def test_voice_interactive_ref_keeps_human_only_tools_protected_in_bypass() -> None:
    """Security boundary: human-only tools are never auto-approved on voice:<id>."""
    from dodaios.core.events import ActionApprovalRequired

    bus = EventBus()
    workflow = ApprovalWorkflow(bus)
    required: list[ActionApprovalRequired] = []

    async def _deny(event: ActionApprovalRequired) -> None:
        required.append(event)
        await workflow.deny(event.trace_id, reason="human_only_denied")

    bus.subscribe(ActionApprovalRequired, _deny)
    admin_tool = FakePermissionTool("ask")
    admin_tool.name = "dispatch_to_admin"
    executor = ToolExecutor(
        bus,
        RiskTierEvaluator(SafetyConfig(approval_mode="bypass")),
        workflow,
    )
    result = await asyncio.wait_for(
        executor.execute(
            admin_tool,
            {"op": {"type": "add_scheduled_task"}},
            config_snapshot={
                "approval_surface": "interactive",
                "approval_ref": "voice:call-bypass",
            },
        ),
        timeout=2.0,
    )
    assert result.success is False
    assert len(required) == 1
    assert admin_tool.calls == []


@pytest.mark.asyncio
async def test_bound_chat_ref_still_owns_its_own_approval_under_global_bypass() -> None:
    """Bound chats (agent-chat:...) must remain exempt from global bypass_default."""
    from dodaios.core.events import ActionApprovalRequired

    bus = EventBus()
    workflow = ApprovalWorkflow(bus)
    required: list[ActionApprovalRequired] = []

    async def _deny(event: ActionApprovalRequired) -> None:
        required.append(event)
        await workflow.deny(event.trace_id, reason="chat_owns_approval")

    bus.subscribe(ActionApprovalRequired, _deny)
    ask_tool = FakePermissionTool("ask")
    ask_tool.name = "open_app"
    executor = ToolExecutor(
        bus,
        RiskTierEvaluator(SafetyConfig(approval_mode="bypass")),
        workflow,
    )
    result = await asyncio.wait_for(
        executor.execute(
            ask_tool,
            {},
            config_snapshot={
                "approval_surface": "interactive",
                "approval_ref": "agent-chat:sess-1",
            },
        ),
        timeout=2.0,
    )
    assert result.success is False
    assert len(required) == 1
    assert ask_tool.calls == []
