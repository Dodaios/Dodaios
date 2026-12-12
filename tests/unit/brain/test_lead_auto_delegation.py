"""Lead auto-delegation rules, tool descriptions, initiative boundaries, and voice guards.

Verifies that clear code, UI, bugfix, and feature requests (including annotated
bug/UI screenshots) auto-delegate to a coding agent without requiring the user
to say "spawn an agent", that no conflicting "only offer / explicit request
required" rule blocks implicit software work, and that guardrails for pure
questions, small talk, explicit thinking out loud, and sensitive external
actions remain intact.
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from dodaios.agent_chat import dodaios_harness
from dodaios.brain import proactivity
from dodaios.brain.delegate_tool import DelegateTool
from dodaios.brain.lead_doctrine import LEAD_DOCTRINE, LEAD_DOCTRINE_MAX_CHARS
from dodaios.brain.manager import _CORE_CONTRACT
from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core.live_config import LiveConfig
from dodaios.core.protocols import SupervisorToolDescriptor, ToolResult
from dodaios.live import native
from dodaios.live.config import build_session_config
from dodaios.live.coordination import WORKSPACE_INSPECTION_RULE, conversation_rules
from dodaios.realtime.tools import RealtimeToolBridge
from dodaios.speech import google_voice_tools


class _RecordingGateway:
    def __init__(self, descriptors: list[SupervisorToolDescriptor]) -> None:
        self._items = tuple(descriptors)
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.denied: list[tuple[str, str]] = []

    def catalog(self) -> tuple[SupervisorToolDescriptor, ...]:
        return self._items

    def voice_catalog(self) -> tuple[SupervisorToolDescriptor, ...]:
        return self._items

    async def execute(
        self, name: str, arguments: dict[str, Any], _request: Any
    ) -> ToolResult:
        self.executed.append((name, dict(arguments)))
        return ToolResult(success=True, output={"ok": True})

    async def publish_guard_denied(self, name: str, reason: str, **_kwargs: Any) -> None:
        self.denied.append((name, reason))


def _workspace_descriptor() -> SupervisorToolDescriptor:
    tool = WorkspaceOrchestrationTool(None)  # type: ignore[arg-type]
    return SupervisorToolDescriptor(
        name=tool.name,
        description=tool.description,
        input_schema=tool.schema,
        risk_tier="monitor",
        is_action_tool=tool.is_action_tool,
        risk_tier_for_args=tool.risk_tier_for_args,
        describe_args=tool.describe_args,
    )


def _wire_for(bridge: RealtimeToolBridge, canonical: str) -> str:
    for decl in bridge.declarations:
        if bridge._declared_name_for_wire(decl["name"]) == canonical:
            return str(decl["name"])
    raise AssertionError(f"{canonical} not declared")


def test_lead_doctrine_auto_delegates_coding_work_and_preserves_guardrails() -> None:
    assert len(LEAD_DOCTRINE) <= LEAD_DOCTRINE_MAX_CHARS
    lowered = LEAD_DOCTRINE.lower()
    assert "auto-delegate" in lowered
    assert "code, ui, bugfix, or feature" in lowered
    assert "annotated" in lowered and "screenshot" in lowered
    assert "coding_agent" in lowered
    assert "without waiting for 'spawn an agent'" in lowered
    assert "pure questions" in lowered
    assert "small talk" in lowered
    assert "thinking out loud" in lowered
    assert "external actions" in lowered
    assert "only for an explicit request" not in lowered


def test_harness_preamble_guides_auto_delegation_only_on_lead_surface() -> None:
    guidance = dodaios_harness.AUTO_DELEGATION_GUIDANCE
    lowered = guidance.lower()
    assert guidance in dodaios_harness.SYSTEM_PREAMBLE
    assert guidance not in dodaios_harness.SOCIETY_PREAMBLE
    assert guidance not in dodaios_harness.CODING_PREAMBLE
    assert "code, ui, bugfix, or feature" in lowered
    assert "annotated" in lowered and "screenshot" in lowered
    assert "without waiting for 'spawn an agent'" in lowered
    assert "pure questions" in lowered
    assert "small talk" in lowered
    assert "thinking out loud" in lowered
    assert "sensitive external actions" in lowered


def test_workspace_and_delegate_tool_descriptions_allow_implicit_coding_tasks() -> None:
    ws_desc = WorkspaceOrchestrationTool.description.lower()
    assert "create is only for an explicit request for a new agent" not in ws_desc
    assert "code, ui, bugfix, or feature" in ws_desc
    assert "annotated" in ws_desc and "screenshot" in ws_desc
    assert "without saying 'spawn an agent'" in ws_desc
    assert "pure questions" in ws_desc
    assert "small talk" in ws_desc
    assert "thinking out loud" in ws_desc
    assert "sensitive external actions" in ws_desc
    assert "inspecting an existing agent" in ws_desc

    del_desc = DelegateTool.description.lower()
    assert "code, ui, bugfix, or feature" in del_desc
    assert "annotated" in del_desc and "screenshot" in del_desc
    assert "without waiting for 'spawn an agent'" in del_desc
    assert "pure questions" in del_desc
    assert "small talk" in del_desc
    assert "thinking out loud" in del_desc
    assert "sensitive external actions" in del_desc


def test_core_contract_and_proactivity_have_no_conflicting_offer_only_coding_rule() -> None:
    contract = _CORE_CONTRACT.lower()
    assert "code, ui, bugfix, or feature" in contract
    assert "without waiting for 'spawn an agent'" in contract
    assert "pure questions" in contract
    assert "thinking out loud" in contract
    assert "sensitive external actions" in contract

    for level in ("balanced", "high"):
        full = proactivity.directive(level)
        compact = proactivity.directive(level, compact=True)
        assert "or starts agents, background work or schedules, is only offered" not in full
        assert "starts unrequested agents, background work or schedules" in full
        assert "without waiting for 'spawn an agent'" in full
        assert "sends a message" in full
        assert "spends money" in full
        assert "deletes" in full

        assert "starts unrequested background work" in compact
        assert "without waiting for 'spawn an agent'" in compact
        assert "sends" in compact and "spends" in compact and "deletes" in compact


def test_live_and_google_voice_rules_remove_explicit_only_create_blocker() -> None:
    inspection = WORKSPACE_INSPECTION_RULE.lower()
    assert "use create only when the user requests a new agent" not in inspection
    assert "code, ui, bugfix, or feature" in inspection
    assert "without waiting for 'spawn an agent'" in inspection
    assert "pure questions" in inspection
    assert "thinking out loud" in inspection
    assert "inspecting an existing agent" in inspection

    conv = conversation_rules("the backend").lower()
    assert "clear code, ui, bugfix, or feature request" in conv

    wire = build_session_config(
        LiveConfig(configured=True, backend_model="chosen-model"),
        language="en",
        tools=[],
    )
    backend_instructions = wire["delegation"]["responses"]["instructions"].lower()
    assert "code, ui, bugfix, or feature" in backend_instructions
    assert "use create only when the user requests a new agent" not in backend_instructions

    native_source = inspect.getsource(native.NativeLiveVoiceSession).lower()
    assert "code, ui, bugfix, or feature" in native_source

    google_rules = google_voice_tools._RULES.lower()
    assert "code, ui, bugfix, or feature" in google_rules
    assert "without waiting for 'spawn an agent'" in google_rules
    assert "pure questions" in google_rules
    assert "thinking out loud" in google_rules


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("utterance", "extra_args"),
    [
        ("Fix this bug", {}),
        ("Make screenshots smaller", {}),
        ("It would be cool if thread chips showed live status", {"image_refs": ["img_1"]}),
        ("Add feature X to my app", {}),
        ("Ich möchte, dass die beiden Animationen gleich sind.", {}),  # i18n-allow
        ("Behebe diesen Bug in der Sidebar.", {}),  # i18n-allow
        ("The spacing here is broken", {"image_refs": ["img_2"]}),
    ],
)
async def test_realtime_guard_allows_implicit_coding_requests_without_spawn_wording(
    utterance: str,
    extra_args: dict[str, Any],
) -> None:
    gateway = _RecordingGateway([_workspace_descriptor()])
    bridge = RealtimeToolBridge(gateway=gateway, language="de", compact=True)  # type: ignore[arg-type]
    ws_wire = _wire_for(bridge, "workspace-orchestrate")

    await bridge.handle_user_transcript(utterance)
    args = {
        "action": "create",
        "prompt": f"Implement the requested change: {utterance}",
        **extra_args,
    }
    _name, res = await bridge.execute(wire_name=ws_wire, arguments=args)

    assert res["success"] is True, f"unexpected block for {utterance!r}: {res}"
    assert gateway.denied == []
    assert len(gateway.executed) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "utterance",
    [
        "Just thinking out loud: it would be cool if thread chips showed live status.",
        "Ich denke nur laut nach, bau noch nichts.",  # i18n-allow
        "Don't build it yet, just brainstorming how thread chips could look.",
        "What is a thread chip?",
        "Was ist ein Coding Agent?",  # i18n-allow
        "Hallo!",  # i18n-allow
        "How is it going?",
        "Schau lieber auf den bestehenden Agenten drauf.",  # i18n-allow
    ],
)
async def test_realtime_guard_still_blocks_non_implementation_turns_from_auto_spawning(
    utterance: str,
) -> None:
    gateway = _RecordingGateway([_workspace_descriptor()])
    bridge = RealtimeToolBridge(gateway=gateway, language="de", compact=True)  # type: ignore[arg-type]
    ws_wire = _wire_for(bridge, "workspace-orchestrate")

    await bridge.handle_user_transcript(utterance)
    args = {
        "action": "create",
        "prompt": f"Implement: {utterance}",
    }
    _name, res = await bridge.execute(wire_name=ws_wire, arguments=args)

    assert res["success"] is False, f"expected refusal for {utterance!r}"
    assert res.get("blocked") is True
    assert gateway.executed == []


@pytest.mark.asyncio
async def test_realtime_guard_still_blocks_external_actions_on_implicit_coding_wishes() -> None:
    email_tool = SupervisorToolDescriptor(
        name="gmail/send",
        description="Send an email through Gmail.",
        input_schema={"type": "object", "properties": {"to": {"type": "string"}}},
        risk_tier="ask",
        is_action_tool=True,
    )
    gateway = _RecordingGateway([email_tool])
    bridge = RealtimeToolBridge(gateway=gateway, language="en", compact=True)  # type: ignore[arg-type]
    wire = _wire_for(bridge, "gmail/send")

    await bridge.handle_user_transcript("It would be cool if thread chips showed live status")
    _name, res = await bridge.execute(wire_name=wire, arguments={"to": "alice@example.com"})

    assert res["success"] is False
    assert res.get("blocked") is True
    assert gateway.executed == []
