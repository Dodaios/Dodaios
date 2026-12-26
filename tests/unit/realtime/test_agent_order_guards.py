"""Regression tests for unblocking explicit coding/agent orders across voice guards.

Covers the 2026-12-09 live voice incident (session e0931c8f):
- Ordering a Gemini Neon coding agent to analyze the previous voice call hit
  the external-system research guard on ``workspace-orchestrate`` because the
  utterance contained "analysiert" without a possessive pronoun.
- Related heuristic gaps in ``RealtimeToolBridge._guard``,
  ``_turn_shape_refusal``, ``is_explicit_action_order``, and
  ``is_coding_agent_inspection`` blocked natural polite/elliptical agent orders,
  question-plus-order turns, and explicit agent debugging requests.

Each test pins both directions: explicit agent/coding orders execute while
real safety boundaries (cancellation, inspection-only turns, standalone
smalltalk/questions, pure how-to questions, external-system research) stay intact.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from dodaios.agentic_ide.dispatch_intent import is_coding_agent_inspection
from dodaios.brain.spawn_gate import OFFER_WINDOW
from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core.config import JarvisConfig
from dodaios.core.protocols import SupervisorToolDescriptor, ToolResult
from dodaios.realtime.tools import RealtimeToolBridge, is_explicit_action_order
from dodaios.speech.google_voice_tools import GoogleVoiceTools

_LIVE_2026_12_09_UTTERANCE = (
    "Hallo, kannst du mir mal bitte einen Gemini Neon Agent starten, welcher "  # i18n-allow
    "für mich bitte mal einen Deep Dive macht und die letzten Voice Call "  # i18n-allow
    "analysiert und schaut, wieso es so Ewigkeiten gedauert hat, bis du daraus "  # i18n-allow
    "die Tools gecallt hat und dann am Ende hat es ja gar nicht funktioniert."  # i18n-allow
)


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


def _action_descriptor(
    name: str, *, schema: dict[str, Any] | None = None
) -> SupervisorToolDescriptor:
    return SupervisorToolDescriptor(
        name=name,
        description=f"Test descriptor for {name}.",
        input_schema=schema or {"type": "object", "properties": {}},
        risk_tier="monitor",
        is_action_tool=True,
    )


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
        "prompt": "Analyze the previous voice call latency and tool errors.",
    }


@pytest.fixture(autouse=True)
def _reset_offer_window() -> None:
    OFFER_WINDOW.disarm()
    yield
    OFFER_WINDOW.disarm()


@pytest.mark.asyncio
async def test_google_voice_repro_2026_12_09_starts_neon_agent_for_call_analysis(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """Exact 2026-12-09 Google subscription call repro: must execute workspace-orchestrate."""
    from dodaios.live import identity

    monkeypatch.setattr(identity, "live_identity", lambda _cfg: "Identity rules")
    gateway = _RecordingGateway([_workspace_descriptor()])
    bridge = RealtimeToolBridge(
        gateway=gateway,
        language="de",
        compact=True,
        interactive_approval_ref="voice:e0931c8f",
    )
    tools = GoogleVoiceTools(JarvisConfig(), "e0931c8f", "de", bridge)
    workspace = tmp_path / "conversation"
    workspace.mkdir()
    tools.configure(workspace, {})
    await tools.admit(workspace)

    ws_wire = _wire_for(bridge, "workspace-orchestrate")
    briefing = (
        "<voice_instructions>Complete the task.</voice_instructions>\n"
        "<talker_agent_context>\n"
        f'[15:58:11] user: "{_LIVE_2026_12_09_UTTERANCE}"\n'
        "</talker_agent_context>"
    )
    (workspace / ".agents" / "tool-request.json").write_text(
        json.dumps({
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {"ServerName": "dodaios", "ToolName": ws_wire, "Arguments": _create_args()},
            },
            "lastUserInput": briefing,
        }),
        encoding="utf-8",
    )

    result = await tools.invoke(ws_wire, _create_args())

    assert result["success"] is True, result
    assert gateway.denied == []
    assert len(gateway.executed) == 1
    assert gateway.executed[0][0] == "workspace-orchestrate"
    assert gateway.executed[0][1]["action"] == "create"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "utterance",
    [
        _LIVE_2026_12_09_UTTERANCE,
        "Starte mal einen Neon Agent.",  # i18n-allow
        "Einen Gemini Neon Agent bitte, der die letzten Logs analysiert.",  # i18n-allow
        "Lass das mal einen Coding Agenten prüfen.",  # i18n-allow
        "Ein Gemini Neon Agent soll das fixen.",  # i18n-allow
        (
            "Kannst du mir einen Gemini Neon Agenten spawnen, "  # i18n-allow
            "der sich den letzten Call anschaut?"  # i18n-allow
        ),
        (
            "Warum hat der letzte Voice Call gebuggt? "  # i18n-allow
            "Kannst du einen Gemini Neon Agent starten, der das analysiert?"  # i18n-allow
        ),
        "Starte einen Agenten der den Fehler in deinem Transkript analysiert.",  # i18n-allow
        "Please spawn a coding agent to research and analyze why the call stalled.",
    ],
)
async def test_explicit_and_natural_coding_agent_orders_pass_realtime_guard(
    utterance: str,
) -> None:
    gateway = _RecordingGateway([_workspace_descriptor()])
    bridge = RealtimeToolBridge(gateway=gateway, language="de", compact=True)
    ws_wire = _wire_for(bridge, "workspace-orchestrate")

    assert is_explicit_action_order(utterance, language="de") is True
    await bridge.handle_user_transcript(utterance)
    _name, res = await bridge.execute(wire_name=ws_wire, arguments=_create_args())

    assert res["success"] is True, f"unexpected refusal for {utterance!r}: {res}"
    assert gateway.denied == []
    assert len(gateway.executed) == 1


@pytest.mark.asyncio
async def test_named_agent_and_team_handoffs_pass_on_research_wording() -> None:
    descriptors = [
        _action_descriptor(
            "delegate_to_agent",
            schema={"type": "object", "properties": {"agent": {"type": "string"}}},
        ),
        _action_descriptor(
            "delegate",
            schema={
                "type": "object",
                "properties": {"target": {"type": "string"}, "agent": {"type": "string"}},
            },
        ),
        _action_descriptor(
            "team_thread",
            schema={"type": "object", "properties": {"name": {"type": "string"}}},
        ),
        _action_descriptor("workspace-git"),
    ]
    gateway = _RecordingGateway(descriptors)
    bridge = RealtimeToolBridge(gateway=gateway, language="de", compact=True)

    await bridge.handle_user_transcript("Vega, bitte analysiere die letzten Logs.")  # i18n-allow
    _name, res1 = await bridge.execute(
        wire_name=_wire_for(bridge, "delegate_to_agent"),
        arguments={"agent": "Vega"},
    )
    assert res1["success"] is True, res1

    await bridge.handle_user_transcript(
        "Schick das an einen Agenten zum Vergleichen."  # i18n-allow
    )
    _name, res2 = await bridge.execute(
        wire_name=_wire_for(bridge, "delegate"),
        arguments={"target": "agent", "agent": "Vega"},
    )
    assert res2["success"] is True, res2

    await bridge.handle_user_transcript(
        "Lass einen Agenten den Git-Status analysieren."  # i18n-allow
    )
    _name, res3 = await bridge.execute(
        wire_name=_wire_for(bridge, "workspace-git"),
        arguments={},
    )
    assert res3["success"] is True, res3


@pytest.mark.asyncio
async def test_realtime_spawn_worker_meta_debug_allows_explicit_and_blocks_bare() -> None:
    gateway = _RecordingGateway([_action_descriptor("spawn_worker")])
    bridge = RealtimeToolBridge(gateway=gateway, language="de", compact=True)
    wire = _wire_for(bridge, "spawn_worker")

    # Explicit agent request about assistant behavior must run (parity with ToolUseLoop).
    await bridge.handle_user_transcript(
        "Spawne einen Agenten und finde raus, "  # i18n-allow
        "warum der Provider-Fallback gegriffen hat."  # i18n-allow
    )
    _name, allowed = await bridge.execute(wire_name=wire, arguments={})
    assert allowed["success"] is True, allowed
    assert len(gateway.executed) == 1

    # Bare meta complaint with no agent requested must still be blocked.
    await bridge.handle_user_transcript(
        "Der Provider-Fallback hat schon wieder gegriffen."  # i18n-allow
    )
    _name, blocked = await bridge.execute(wire_name=wire, arguments={})
    assert blocked["success"] is False
    assert blocked.get("blocked") is True
    assert len(gateway.executed) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "utterance",
    [
        "Nein, stopp.",  # i18n-allow
        "Abbrechen.",  # i18n-allow
        "Spawne bitte keinen Agenten.",  # i18n-allow
        "Schau lieber auf den bestehenden Agenten drauf.",  # i18n-allow
        "Wieso?",  # i18n-allow
        "Was geht ab?",  # i18n-allow
        "Hallo!",  # i18n-allow
        "Was ist ein Coding Agent?",  # i18n-allow
        "Wie kann ich bei Windows reinzoomen?",  # i18n-allow
    ],
)
async def test_safety_boundaries_still_block_non_orders_and_cancellations(
    utterance: str,
) -> None:
    gateway = _RecordingGateway([_workspace_descriptor()])
    bridge = RealtimeToolBridge(gateway=gateway, language="de", compact=True)
    ws_wire = _wire_for(bridge, "workspace-orchestrate")

    await bridge.handle_user_transcript(utterance)
    _name, res = await bridge.execute(wire_name=ws_wire, arguments=_create_args())

    assert res["success"] is False, f"expected refusal for {utterance!r}"
    assert res.get("blocked") is True
    assert gateway.executed == []


@pytest.mark.asyncio
async def test_inspection_turn_still_allows_readonly_workspace_observe() -> None:
    gateway = _RecordingGateway([_workspace_descriptor()])
    bridge = RealtimeToolBridge(gateway=gateway, language="de", compact=True)
    ws_wire = _wire_for(bridge, "workspace-orchestrate")

    await bridge.handle_user_transcript(
        "Schau lieber auf den bestehenden Agenten drauf."  # i18n-allow
    )
    _name, res = await bridge.execute(
        wire_name=ws_wire,
        arguments={"action": "find", "query": "neon"},
    )
    assert res["success"] is True, res


@pytest.mark.asyncio
async def test_external_mcp_research_still_blocked_without_possessive() -> None:
    gateway = _RecordingGateway([_action_descriptor("supabase/query")])
    bridge = RealtimeToolBridge(gateway=gateway, language="de", compact=True)
    wire = _wire_for(bridge, "supabase/query")

    await bridge.handle_user_transcript("Erklär mir mal Supabase.")  # i18n-allow
    _name, res = await bridge.execute(wire_name=wire, arguments={})

    assert res["success"] is False
    assert res.get("blocked") is True
    assert "research" in str(res.get("error", "")).lower()
    assert gateway.executed == []


def test_dispatch_intent_noun_before_verb_spawn_is_not_inspection() -> None:
    assert is_coding_agent_inspection(
        "Kannst du mir einen Gemini Neon Agenten spawnen, "  # i18n-allow
        "der sich den letzten Call anschaut?"  # i18n-allow
    ) is False
    assert is_coding_agent_inspection(
        "Schau lieber auf den bestehenden Agenten drauf."  # i18n-allow
    ) is True
