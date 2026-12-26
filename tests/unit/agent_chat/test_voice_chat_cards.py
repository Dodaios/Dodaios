"""Voice-call to chat delivery: rich visuals, Connect cards, Draft cards, and spoken hints."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from dodaios.agent_chat.credential_requests import PLUGIN
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.voice_chat_cards import (
    _DRAFT_BY_TRACE,
    _TRACE_BY_DRAFT,
    has_linked_voice_confirm,
    has_visual_markup,
    post_voice_connect_card,
    post_voice_draft_card,
    resolve_voice_call_id,
    split_draft_fence,
)
from dodaios.agent_chat.voice_mirror import VoiceChatMirror
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.events import VoiceContentShown
from dodaios.core.protocols import ToolResult
from dodaios.core.voice_tool_context import voice_tool_scope
from dodaios.plugins.tool.show_on_screen import ShowOnScreenTool
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import VOICE_CONFIRM_SENTINEL, ToolExecutor
from dodaios.society import connect_offer, connect_tool
from dodaios.society import runtime as runtime_mod
from dodaios.society.connect_tool import Target


def _chat_service(tmp_path: Path) -> tuple[AgentChatService, str]:
    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "Dodaios")
    session = svc.store.create_session(
        provider="fakeprov",
        model="m",
        effort="high",
        cwd=str(tmp_path),
        surface="jarvis",
    )
    svc.bind_voice_chat(session.session_id)
    return svc, session.session_id


def _ctx(config: dict[str, Any] | None = None) -> SimpleNamespace:
    return SimpleNamespace(trace_id=uuid4(), user_utterance="send to chat", config=config or {})


def test_resolve_voice_call_id_respects_call_scopes_and_unattended() -> None:
    assert resolve_voice_call_id({"live_session_id": "live-1"}) == "live-1"
    assert resolve_voice_call_id({"approval_ref": "voice:gcall-2"}) == "gcall-2"
    assert resolve_voice_call_id({"approval_ref": "agent-chat:s1"}) == ""
    assert resolve_voice_call_id({"live_session_id": "live-1", "unattended": True}) == ""
    assert (
        resolve_voice_call_id({"live_session_id": "live-1", "approval_surface": "unattended"})
        == ""
    )
    with voice_tool_scope("scoped-3"):
        assert resolve_voice_call_id({}) == "scoped-3"
        assert resolve_voice_call_id({"approval_ref": "agent-chat:s1"}) == ""
        assert resolve_voice_call_id({"approval_surface": "unattended"}) == ""


def test_visual_and_draft_fence_detection() -> None:
    assert has_visual_markup("```mermaid\ngraph TD\nA-->B\n```")
    assert has_visual_markup("```svg\n<svg viewBox='0 0 10 10'></svg>\n```")
    assert has_visual_markup("```html\n<div>hi</div>\n```")
    assert has_visual_markup("```chart\n{}\n```")
    assert has_visual_markup("![Diagram](chart.png)")
    assert not has_visual_markup("Just plain text and `inline code`.")

    cleaned, draft = split_draft_fence(
        "Here is your draft:\n\n```jarvis-draft\n"
        '{"kind": "mail", "channel": "gmail", "to": "a@b.com", "subject": "Hi", "body": "Hello"}'
        "\n```"
    )
    assert cleaned == "Here is your draft:"
    assert draft is not None and draft["to"] == "a@b.com"


@pytest.mark.asyncio
async def test_show_on_screen_posts_connect_card_from_voice_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, sid = _chat_service(tmp_path)
    monkeypatch.setattr(
        connect_tool,
        "resolve_target",
        lambda kind, raw: Target(PLUGIN, "gmail", "Gmail", False) if raw == "gmail" else None,
    )
    monkeypatch.setattr(
        runtime_mod, "current_runtime", lambda: SimpleNamespace(chat_service=lambda: svc)
    )
    from dodaios.core import runtime_refs

    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: None)

    res = await ShowOnScreenTool().execute(
        {"connect": {"id": "gmail", "kind": "plugin", "reason": "Check your inbox"}},
        _ctx({"live_session_id": "call-conn"}),
    )
    assert res.success
    assert res.output["card_kind"] == "connect"
    assert res.output["in_chat"] is True
    assert "Connect card for Gmail" in res.output["spoken_hint"]

    events = svc.store.list_events(sid)
    cred_events = [e for e in events if e["kind"] == "credential_required"]
    assert len(cred_events) == 1
    assert cred_events[0]["payload"]["env"] == "gmail"
    assert cred_events[0]["payload"]["kind"] == PLUGIN
    assert cred_events[0]["payload"]["turn_id"].startswith("voice-card:")


@pytest.mark.asyncio
async def test_offer_connect_opens_card_during_voice_call_without_running_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, sid = _chat_service(tmp_path)
    monkeypatch.setattr(
        connect_tool,
        "resolve_target",
        lambda kind, raw: Target(PLUGIN, "slack", "Slack", False) if raw == "slack" else None,
    )
    monkeypatch.setattr(
        runtime_mod, "current_runtime", lambda: SimpleNamespace(chat_service=lambda: svc)
    )
    from dodaios.core import runtime_refs

    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: None)

    failed = ToolResult(
        success=False,
        output=None,
        error="Slack is not connected — connect it in the Plugins view.",
    )
    with voice_tool_scope("voice-call-9", request="Send a Slack message"):
        offered = await connect_offer.offer_connect(
            "slack", failed, {"approval_surface": "conversational"}
        )

    assert not offered.success
    assert offered.output["status"] == connect_offer.CARD_STATUS
    assert offered.output["in_chat"] is True
    assert "sent to the user's chat" in (offered.error or "")
    assert "Tell the user aloud" in (offered.error or "")

    cards = [e["payload"] for e in svc.store.list_events(sid) if e["kind"] == "credential_required"]
    assert len(cards) == 1
    assert cards[0]["env"] == "slack"


@pytest.mark.asyncio
async def test_show_on_screen_posts_draft_card_from_voice_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, sid = _chat_service(tmp_path)
    monkeypatch.setattr(
        runtime_mod, "current_runtime", lambda: SimpleNamespace(chat_service=lambda: svc)
    )
    from dodaios.core import runtime_refs

    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: None)

    res = await ShowOnScreenTool().execute(
        {
            "title": "E-Mail-Entwurf",
            "draft": {
                "kind": "mail",
                "channel": "gmail",
                "to": "max@example.com",
                "subject": "Meeting morgen",
                "body": "Hallo Max, passt 10 Uhr?",
            },
        },
        _ctx({"live_session_id": "call-draft-1"}),
    )
    assert res.success
    assert res.output["card_kind"] == "draft"
    assert res.output["in_chat"] is True
    assert "draft" in res.output["spoken_hint"].lower()
    assert "chat" in res.output["spoken_hint"].lower()

    events = svc.store.list_events(sid)
    draft_events = [e for e in events if e["kind"] == "draft_required"]
    assert len(draft_events) == 1
    payload = draft_events[0]["payload"]
    assert payload["kind"] == "mail"
    assert payload["channel"] == "gmail"
    assert payload["input"]["to"] == "max@example.com"
    assert payload["preview"]["draft"]["is_draft"] is True
    assert payload["preview"]["draft"]["can_save_draft"] is True
    assert payload["turn_id"].startswith("voice-draft:")


@pytest.mark.asyncio
async def test_voice_mirror_pins_unpinned_call_for_written_message(tmp_path: Path) -> None:
    svc, sid = _chat_service(tmp_path)
    bus = EventBus()
    VoiceChatMirror(lambda: svc, object()).attach(bus)

    # Even without a prior VoiceSessionStarted pinning the call, a deliberate
    # VoiceContentShown with a real session_id still lands in the bound chat.
    await bus.publish(
        VoiceContentShown(
            session_id="unpinned-call",
            title="Overview",
            markdown="```mermaid\nflowchart LR\n  Voice --> Chat\n```",
        )
    )
    # Empty session_id stays ignored (preserves isolation contract).
    await bus.publish(VoiceContentShown(session_id="", markdown="Ignored"))

    notices = [
        e["payload"]
        for e in svc.store.list_events(sid)
        if e["kind"] == "notice" and e["payload"].get("kind") == "call_message"
    ]
    assert len(notices) == 1
    assert "flowchart LR" in notices[0]["text"]
    assert svc.voice_call_chat("unpinned-call") == sid


@pytest.mark.asyncio
async def test_tool_executor_mirrors_outbound_mail_in_voice_call_and_google_subscription(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, sid = _chat_service(tmp_path)
    monkeypatch.setattr(
        runtime_mod, "current_runtime", lambda: SimpleNamespace(chat_service=lambda: svc)
    )
    from dodaios.core import runtime_refs
    from dodaios.trust import recipients as recipients_mod
    from dodaios.trust.recipients import KnownRecipients

    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: None)
    ledger = KnownRecipients(tmp_path / "recipients.json")
    monkeypatch.setattr(recipients_mod, "known_recipients", lambda: ledger)

    sent_calls: list[dict[str, Any]] = []

    class FakeGmail:
        name = "gmail"
        description = "Send email"
        risk_tier = "ask"
        schema: dict[str, Any] = {"type": "object", "properties": {}}

        async def execute(self, args: dict[str, Any], _ctx: Any) -> ToolResult:
            sent_calls.append(dict(args))
            return ToolResult(success=True, output={"id": "m-1", "url": "https://mail.google.com/1"})

    bus = EventBus()
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(permission_mode="ask")), ApprovalWorkflow(bus)
    )
    mail_args = {
        "action": "send_message",
        "to": "max@example.com",
        "subject": "Status",
        "body": "All set for tomorrow.",
    }

    # 1. Conversational voice call (GPT-Live / Gemini Live / Classic): returns
    # VOICE_CONFIRM_SENTINEL with draft_in_chat=True and spoken_hint.
    trace_id = uuid4()
    deferred = await executor.execute(
        FakeGmail(),
        mail_args,
        trace_id=trace_id,
        config_snapshot={"voice_confirm": True, "live_session_id": "live-mail-1"},
    )
    assert not deferred.success
    assert deferred.error == VOICE_CONFIRM_SENTINEL
    assert deferred.output["draft_in_chat"] is True
    assert deferred.output["draft_id"]
    assert "chat" in deferred.output["spoken_hint"].lower()
    assert sent_calls == []
    draft_events = [e for e in svc.store.list_events(sid) if e["kind"] == "draft_required"]
    assert len(draft_events) == 1
    assert draft_events[0]["payload"]["draft_id"] == deferred.output["draft_id"]

    # Confirming aloud runs the send AND resolves the linked chat draft card.
    confirmed = await executor.execute_confirmed(trace_id)
    assert confirmed.success
    assert len(sent_calls) == 1
    resolved = [e["payload"] for e in svc.store.list_events(sid) if e["kind"] == "draft_resolved"]
    assert any(
        r["draft_id"] == deferred.output["draft_id"]
        and r["decision"] == "send"
        and r.get("url") == "https://mail.google.com/1"
        for r in resolved
    )

    # Vetoing aloud discards the chat draft card; hanging up keeps it open in chat.
    veto_trace = uuid4()
    veto_deferred = await executor.execute(
        FakeGmail(),
        {**mail_args, "to": "veto@example.com"},
        trace_id=veto_trace,
        config_snapshot={"voice_confirm": True, "live_session_id": "live-mail-1"},
    )
    assert veto_deferred.error == VOICE_CONFIRM_SENTINEL
    assert await executor.cancel_pending(veto_trace, reason="voice_vetoed")
    resolved_after_veto = [
        e["payload"] for e in svc.store.list_events(sid) if e["kind"] == "draft_resolved"
    ]
    assert any(
        r["draft_id"] == veto_deferred.output["draft_id"] and r["decision"] == "discard"
        for r in resolved_after_veto
    )

    hangup_trace = uuid4()
    hangup_deferred = await executor.execute(
        FakeGmail(),
        {**mail_args, "to": "hangup@example.com"},
        trace_id=hangup_trace,
        config_snapshot={"voice_confirm": True, "live_session_id": "live-mail-1"},
    )
    assert hangup_deferred.error == VOICE_CONFIRM_SENTINEL
    assert await executor.cancel_pending(hangup_trace, reason="voice_session_closed")
    resolved_after_hangup = [
        e["payload"] for e in svc.store.list_events(sid) if e["kind"] == "draft_resolved"
    ]
    assert not any(
        r["draft_id"] == hangup_deferred.output["draft_id"] for r in resolved_after_hangup
    )

    # 2. Google AI Subscription Call (interactive voice:<call_id>): does NOT block
    # waiting for a missing UI dialog — posts the draft card and returns immediately.
    sub_res = await asyncio.wait_for(
        executor.execute(
            FakeGmail(),
            {**mail_args, "to": "sub@example.com"},
            config_snapshot={
                "approval_surface": "interactive",
                "approval_ref": "voice:sub-mail-2",
            },
        ),
        timeout=2.0,
    )
    assert not sub_res.success
    assert sub_res.output["status"] == "draft_in_chat"
    assert sub_res.output["in_chat"] is True
    assert sub_res.output["draft_id"]
    assert "chat" in (sub_res.error or "").lower()
    assert len(sent_calls) == 1


@pytest.mark.asyncio
async def test_draft_resolved_in_chat_cancels_linked_voice_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, sid = _chat_service(tmp_path)
    cancelled: list[tuple[Any, str]] = []

    async def fake_cancel(trace_id: Any, *, reason: str = "") -> bool:
        cancelled.append((trace_id, reason))
        return True

    from dodaios.core import runtime_refs

    monkeypatch.setattr(
        runtime_refs,
        "get_supervisor_tool_gateway",
        lambda: SimpleNamespace(cancel_pending=fake_cancel),
    )

    trace_id = uuid4()
    draft_id = "linked-draft-42"
    _DRAFT_BY_TRACE[trace_id] = (sid, "voice-draft:1", draft_id)
    _TRACE_BY_DRAFT[draft_id] = trace_id
    try:
        assert has_linked_voice_confirm(draft_id)
        await svc._emit(  # noqa: SLF001
            sid,
            make_event(
                "draft_resolved",
                {"turn_id": "voice-draft:1", "draft_id": draft_id, "decision": "send"},
            ),
        )
        await asyncio.sleep(0.05)
        assert not has_linked_voice_confirm(draft_id)
        assert cancelled == [(trace_id, "resolved_in_chat")]
    finally:
        _DRAFT_BY_TRACE.pop(trace_id, None)
        _TRACE_BY_DRAFT.pop(draft_id, None)


def test_call_message_notice_normalizes_local_image(tmp_path: Path) -> None:
    from dodaios.agent_chat.media import normalize_media_event

    img = tmp_path / "plot.png"
    img.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    outputs = tmp_path / "outputs"
    ev = make_event("notice", {"kind": "call_message", "text": f"![Plot]({img})"})
    out = normalize_media_event(ev, cwd=tmp_path, outputs_root=outputs, scope="chat-1")
    assert len(out) == 1
    assert "/api/outputs/" in out[0]["payload"]["text"]


def test_all_voice_engine_prompts_teach_chat_delivery_and_spoken_announcement() -> None:
    from dodaios.core.live_config import LiveConfig
    from dodaios.live.config import build_session_config
    from dodaios.live.coordination import ON_SCREEN_RULE, conversation_rules
    from dodaios.speech import google_voice_tools

    config = build_session_config(
        LiveConfig(configured=True, backend_model="fixture"), language="en", tools=[]
    )
    for text in (
        ON_SCREEN_RULE,
        google_voice_tools._RULES,  # noqa: SLF001
        config["delegation"]["responses"]["instructions"],
    ):
        low = text.lower()
        assert "show_on_screen" in low
        assert "connect" in low
        assert "draft" in low
        assert "aloud" in low
        assert "chat" in low

    for spoken_rule in (
        conversation_rules("the backend"),
        conversation_rules("your tools"),
        google_voice_tools._DIRECT,  # noqa: SLF001
    ):
        low = spoken_rule.lower()
        assert "chat" in low
        assert "aloud" in low


def test_realtime_tool_bridge_keeps_show_on_screen_under_tight_budget() -> None:
    from dodaios.realtime.tools import RealtimeToolBridge

    class DummyTool:
        def __init__(self, name: str, description: str) -> None:
            self.name = name
            self.description = description
            self.risk_tier = "safe"
            self.schema = {"type": "object", "properties": {}}

    tools = {
        "show_on_screen": DummyTool("show_on_screen", "Send messages and cards to chat."),
        **{f"mcp__srv__tool_{i}": DummyTool(f"mcp__srv__tool_{i}", "x" * 400) for i in range(15)},
    }
    bridge = RealtimeToolBridge(
        tools=tools, language="en", declaration_budget_chars=1200, compact=True
    )
    declared = {d["name"] for d in bridge.declarations}
    assert "show_on_screen" in declared


@pytest.mark.asyncio
async def test_post_voice_connect_card_reports_already_connected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, _sid = _chat_service(tmp_path)
    monkeypatch.setattr(
        connect_tool,
        "resolve_target",
        lambda kind, raw: Target(PLUGIN, "gmail", "Gmail", True) if raw == "gmail" else None,
    )
    res = await post_voice_connect_card("call-1", target_id="gmail", service=svc)
    assert res["ok"] is True
    assert res["already_connected"] is True
    assert res["shown"] is False


@pytest.mark.asyncio
async def test_post_voice_draft_card_fallback_when_no_chat() -> None:
    res = await post_voice_draft_card("", {"kind": "mail", "to": "x@y.com"}, service=None)
    assert res["ok"] is False
    assert res["status"] == "no_chat"
