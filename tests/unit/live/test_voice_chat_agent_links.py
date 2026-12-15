"""Regression tests for voice-to-chat clickable coding-agent link delivery.

Covers the concrete desktop repro where asking about an existing coding agent
during a live Voice call produced a spoken claim that a direct link was sent
to the chat while nothing appeared in the active chat.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.voice_chat_cards import post_voice_markdown, register_handlers
from dodaios.agent_chat.voice_mirror import VoiceChatMirror
from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core.bus import EventBus
from dodaios.core.events import VoiceSessionStarted
from dodaios.core.live_config import LiveConfig
from dodaios.core.protocols import SupervisorToolDescriptor, ToolResult
from dodaios.live import runtime as live_runtime
from dodaios.live.chat_link_delivery import (
    apply_spoken_delivery_guard,
    extract_thread_links,
    has_unbacked_chat_delivery_claim,
    strip_false_delivery_claims,
    strip_thread_link_urls,
)
from dodaios.live.state import LiveLedger
from dodaios.live.tools import LiveTools
from dodaios.plugins.tool.show_on_screen import ShowOnScreenTool
from tests.fakes.fake_subscription_session import (
    ScriptedSubscriptionReasoning,
    SubscriptionConnection,
    SubscriptionGateway,
    completed_response,
    spoken_result,
    subscription_provider,
)

THREAD_ID = "0930e642c3744c55bd02a1c3d41c6460"
AGENT_TITLE = "Wo kann ich es sehen"  # i18n-allow: concrete desktop repro title
AGENT_LINK = f"[{AGENT_TITLE}](thread:{THREAD_ID})"


def _chat_service(tmp_path: Path) -> tuple[AgentChatService, str]:
    svc = AgentChatService(
        AgentChatStore(":memory:"),
        assistant_name=lambda: "Dodaios",
        default_cwd=lambda: str(tmp_path),
    )
    session = svc.create_session(
        provider="openai", model="m", effort="medium", cwd=str(tmp_path), surface="jarvis"
    )
    svc.bind_voice_chat(session.session_id)
    return svc, session.session_id


def _wire_chat_service(monkeypatch: pytest.MonkeyPatch, svc: AgentChatService | None) -> None:
    from dodaios.agent_chat import voice_chat_cards

    register_handlers()
    monkeypatch.setattr(voice_chat_cards, "chat_service", lambda: svc)


class _ShowOnScreenGateway(SubscriptionGateway):
    """Subscription gateway exposing the real ShowOnScreenTool."""

    def __init__(self, tool: ShowOnScreenTool | None = None) -> None:
        super().__init__()
        self._show = tool or ShowOnScreenTool()

    def catalog(self) -> tuple[SupervisorToolDescriptor, ...]:
        return (
            *super().catalog(),
            SupervisorToolDescriptor(
                name=self._show.name,
                description=self._show.description,
                risk_tier=self._show.risk_tier,
                input_schema=self._show.schema,
            ),
        )

    async def execute(self, name: str, arguments: dict[str, Any], request: Any) -> ToolResult:
        if name == self._show.name:
            ctx = SimpleNamespace(
                trace_id=request.trace_id,
                user_utterance=request.user_utterance,
                config=request.config_snapshot,
            )
            return await self._show.execute(arguments, ctx)
        return await super().execute(name, arguments, request)


def _make_subscription_session(
    monkeypatch: pytest.MonkeyPatch,
    rounds: list[list[dict[str, Any]]],
    *,
    bus: EventBus,
    gateway: SubscriptionGateway,
    session_id: str = "sub-call-1",
    reply_language: str = "de",
) -> Any:
    import dodaios.live.subscription as module

    reasoning = ScriptedSubscriptionReasoning(rounds)
    monkeypatch.setattr(module, "SubscriptionReasoning", lambda **kwargs: reasoning)
    config = SimpleNamespace(
        live=LiveConfig(
            configured=True,
            auth_mode="chatgpt_subscription",
            backend_model="retained-api-model",
            voice="gleam",
            subscription_backend_model="subscription-model",
            subscription_voice="cove",
        ),
        brain=SimpleNamespace(reply_language=reply_language),
    )

    async def noop_send(_value: Any) -> None:
        return None

    session = module.SubscriptionLiveVoiceSession(
        session_id=session_id,
        providers=[subscription_provider()],
        config=config,
        send_binary=noop_send,
        send_json=noop_send,
        bus=bus,
    )
    ledger = LiveLedger(":memory:")
    session._ledger = ledger
    session._connection = SubscriptionConnection()
    session._tools = LiveTools(
        gateway,
        ledger,
        session.session_id,
        language=reply_language,
        backend_model="subscription-model",
        model_selection=session._tool_model_selection,
    )
    session._tools.user_text = f"Check status of {AGENT_TITLE}"
    session._conversation_language = reply_language
    return session


async def _run_delegation(session: Any, prompt: str, delegation_id: str = "del-1") -> None:
    await session._event(
        {
            "type": "session.input_transcript.done",
            "segment_id": delegation_id,
            "transcript": prompt,
            "snapshot": True,
            "is_final": True,
            "start_ms": 1,
            "end_ms": 2,
        }
    )
    await session._event(
        {
            "type": "session.delegation.created",
            "delegation": {"id": delegation_id},
            "prompt": prompt,
        }
    )
    if session._jobs:
        await asyncio.gather(*tuple(session._jobs))
    await asyncio.sleep(0)


def test_deferred_live_catalog_declares_show_on_screen_directly() -> None:
    ledger = LiveLedger(":memory:")
    try:
        tools = LiveTools(
            _ShowOnScreenGateway(),
            ledger,
            "sub-call-decl",
            language="de",
            backend_model="subscription-model",
        )
        declared = {item["name"] for item in tools.declarations(defer_catalog=True)}
        assert "show_on_screen" in declared
    finally:
        ledger.close()


@pytest.mark.asyncio
async def test_workspace_tool_adapts_link_guidance_only_for_voice_calls() -> None:
    class _FakeGateway:
        async def run(self, args: dict[str, Any], *, trace_id: str = "") -> dict[str, Any]:
            if args.get("action") == "find":
                return {
                    "status": "found",
                    "threads": [{"terminal_id": f"thread:{THREAD_ID}", "link": AGENT_LINK}],
                    "note": (
                        "Each row is one coding agent's chat thread. To point the person at one, "
                        "put its link inside the sentence that names it."
                    ),
                }
            return {
                "status": "observed",
                "terminal_id": f"thread:{THREAD_ID}",
                "title": AGENT_TITLE,
                "link": AGENT_LINK,
            }

    tool = WorkspaceOrchestrationTool(_FakeGateway())  # type: ignore[arg-type]

    typed_ctx = SimpleNamespace(trace_id=uuid4(), user_utterance="check agent", config={})
    typed_res = await tool.execute(
        {"action": "observe", "terminal_id": f"thread:{THREAD_ID}"}, typed_ctx
    )
    assert typed_res.success
    assert "chat_link_delivery" not in typed_res.output

    voice_ctx = SimpleNamespace(
        trace_id=uuid4(),
        user_utterance=f"Was macht {AGENT_TITLE}?",
        config={"live_session_id": "call-voice-1"},
    )
    voice_obs = await tool.execute(
        {"action": "observe", "terminal_id": f"thread:{THREAD_ID}"}, voice_ctx
    )
    assert voice_obs.success
    assert "show_on_screen" in voice_obs.output["chat_link_delivery"]
    assert "does NOT send it to the chat" in voice_obs.output["chat_link_delivery"]

    voice_find = await tool.execute({"action": "find", "query": AGENT_TITLE}, voice_ctx)
    assert voice_find.success
    assert "show_on_screen" in voice_find.output["note"]
    assert "put its link inside the sentence" not in voice_find.output["note"]


@pytest.mark.asyncio
async def test_show_on_screen_delivers_clickable_link_once_to_active_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, active_chat_id = _chat_service(tmp_path)
    other = svc.create_session(
        provider="openai", model="m", effort="medium", cwd=str(tmp_path), surface="jarvis"
    )
    svc.bind_voice_chat(active_chat_id)
    _wire_chat_service(monkeypatch, svc)

    bus = EventBus()
    VoiceChatMirror(lambda: svc).attach(bus)
    await bus.publish(VoiceSessionStarted(session_id="call-live-1"))

    ledger = LiveLedger(":memory:")
    fake_session = SimpleNamespace(session_id="call-live-1", _ledger=ledger, _bus=bus)

    async def fake_show_content(*, title: str, markdown: str, delivery_id: str = "") -> None:
        await live_runtime.record_and_publish_shown_content(
            "call-live-1",
            ledger=ledger,
            bus=bus,
            title=title,
            markdown=markdown,
            source_layer="live.session",
            delivery_id=delivery_id,
        )

    fake_session.show_content = fake_show_content
    live_runtime.register(fake_session)
    try:
        ctx = SimpleNamespace(
            trace_id=uuid4(),
            user_utterance="Schick mir den Link",
            config={"live_session_id": "call-live-1"},
        )
        res = await ShowOnScreenTool().execute(
            {"markdown": f"Direkter Link: {AGENT_LINK}"}, ctx
        )
        assert res.success is True
        assert res.output["in_chat"] is True
        assert res.output["chat_id"] == active_chat_id
        assert "chat" in res.output["spoken_hint"].lower()

        notices = [e for e in svc.store.list_events(active_chat_id) if e["kind"] == "notice"]
        assert len(notices) == 1
        assert notices[0]["payload"]["kind"] == "call_message"
        assert AGENT_LINK in notices[0]["payload"]["text"]
        assert svc.store.list_events(other.session_id) == []
    finally:
        live_runtime.unregister("call-live-1", owner=fake_session)
        ledger.close()


@pytest.mark.asyncio
async def test_subscription_voice_show_on_screen_delivers_link_and_keeps_truthful_ack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, active_chat_id = _chat_service(tmp_path)
    _wire_chat_service(monkeypatch, svc)
    bus = EventBus()
    VoiceChatMirror(lambda: svc).attach(bus)

    rounds = [
        completed_response(
            "resp-1",
            [
                {
                    "type": "function_call",
                    "call_id": "call-show-1",
                    "name": "show_on_screen",
                    "arguments": json.dumps(
                        {"markdown": f"Direct link to {AGENT_LINK}."}
                    ),
                }
            ],
        ),
        completed_response(
            "resp-2",
            [
                spoken_result(
                    "Genau dieser Agent. Ich habe dir im Chat den direkten Link "  # i18n-allow
                    "zu seinem Thread geschickt; er testet gerade die Übergaben "  # i18n-allow
                    "mit Version 0.4.4."  # i18n-allow
                )
            ],
        ),
    ]
    session = _make_subscription_session(
        monkeypatch, rounds, bus=bus, gateway=_ShowOnScreenGateway(), session_id="sub-ok-1"
    )
    live_runtime.register(session)
    try:
        await _run_delegation(session, f"Check agent {AGENT_TITLE}")
        notices = [e for e in svc.store.list_events(active_chat_id) if e["kind"] == "notice"]
        assert len(notices) == 1
        assert notices[0]["payload"]["kind"] == "call_message"
        assert AGENT_LINK in notices[0]["payload"]["text"]

        commentary = [
            msg["content"]
            for msg in session._connection.sent
            if msg.get("type") == "session.commentary.append"
        ]
        assert len(commentary) == 1
        assert "Ich habe dir im Chat den direkten Link" in commentary[0]
        assert "Nothing was delivered" not in commentary[0]
    finally:
        live_runtime.unregister("sub-ok-1", owner=session)
        session._ledger.close()


@pytest.mark.asyncio
async def test_subscription_voice_delivers_embedded_thread_link_when_tool_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, active_chat_id = _chat_service(tmp_path)
    _wire_chat_service(monkeypatch, svc)
    bus = EventBus()
    VoiceChatMirror(lambda: svc).attach(bus)

    rounds = [
        completed_response(
            "resp-embed-1",
            [
                spoken_result(
                    f"Genau dieser Agent: {AGENT_LINK} testet gerade "  # i18n-allow
                    "die Übergaben mit Version 0.4.4."  # i18n-allow
                )
            ],
        ),
    ]
    session = _make_subscription_session(
        monkeypatch, rounds, bus=bus, gateway=_ShowOnScreenGateway(), session_id="sub-embed-1",
    )
    live_runtime.register(session)
    try:
        await _run_delegation(session, f"Check agent {AGENT_TITLE}")
        notices = [e for e in svc.store.list_events(active_chat_id) if e["kind"] == "notice"]
        assert len(notices) == 1
        assert notices[0]["payload"]["kind"] == "call_message"
        assert AGENT_LINK in notices[0]["payload"]["text"]

        commentary = [
            msg["content"]
            for msg in session._connection.sent
            if msg.get("type") == "session.commentary.append"
        ]
        assert len(commentary) == 1
        # Raw internal thread URL must be stripped from spoken text, while human title stays.
        assert f"thread:{THREAD_ID}" not in commentary[0]
        assert AGENT_TITLE in commentary[0]
        assert "delivered to the user's active chat" in commentary[0]
    finally:
        live_runtime.unregister("sub-embed-1", owner=session)
        session._ledger.close()


@pytest.mark.asyncio
async def test_subscription_voice_blocks_false_ack_when_no_link_was_delivered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, active_chat_id = _chat_service(tmp_path)
    _wire_chat_service(monkeypatch, svc)
    bus = EventBus()
    VoiceChatMirror(lambda: svc).attach(bus)

    # Exact repro text without calling show_on_screen and without any link delivered.
    rounds = [
        completed_response(
            "resp-false-1",
            [
                spoken_result(
                    "Genau dieser Agent. Ich habe dir im Chat den direkten Link "  # i18n-allow
                    "zu seinem Thread geschickt; er testet gerade die Übergaben "  # i18n-allow
                    "mit Version 0.4.4."  # i18n-allow
                )
            ],
        ),
    ]
    session = _make_subscription_session(
        monkeypatch, rounds, bus=bus, gateway=_ShowOnScreenGateway(), session_id="sub-false-ack"
    )
    try:
        await _run_delegation(session, f"Check agent {AGENT_TITLE}")
        assert svc.store.list_events(active_chat_id) == []

        commentary = [
            msg["content"]
            for msg in session._connection.sent
            if msg.get("type") == "session.commentary.append"
        ]
        assert len(commentary) == 1
        assert "Ich habe dir im Chat den direkten Link" not in commentary[0]
        assert "Version 0.4.4" in commentary[0]
        assert "Nothing was delivered to the user's chat" in commentary[0]
        assert "Do NOT tell the user that you sent a link" in commentary[0]
    finally:
        session._ledger.close()


@pytest.mark.asyncio
async def test_subscription_voice_failed_delivery_emits_no_false_acknowledgment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, active_chat_id = _chat_service(tmp_path)

    async def broken_post_notice(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("chat store unavailable")

    monkeypatch.setattr(svc, "post_notice", broken_post_notice)
    _wire_chat_service(monkeypatch, svc)
    bus = EventBus()
    VoiceChatMirror(lambda: svc).attach(bus)

    rounds = [
        completed_response(
            "resp-fail-1",
            [
                spoken_result(
                    f"Ich habe dir im Chat den direkten Link zu {AGENT_LINK} "  # i18n-allow
                    "geschickt; er testet gerade Version 0.4.4."  # i18n-allow
                )
            ],
        ),
    ]
    session = _make_subscription_session(
        monkeypatch, rounds, bus=bus, gateway=_ShowOnScreenGateway(), session_id="sub-fail-1"
    )
    try:
        await _run_delegation(session, f"Check agent {AGENT_TITLE}")
        assert svc.store.list_events(active_chat_id) == []

        commentary = [
            msg["content"]
            for msg in session._connection.sent
            if msg.get("type") == "session.commentary.append"
        ]
        assert len(commentary) == 1
        assert "Ich habe dir im Chat den direkten Link" not in commentary[0]
        assert f"thread:{THREAD_ID}" not in commentary[0]
        assert "chat store unavailable" in commentary[0]
        assert "Nothing was delivered to the user's chat" in commentary[0]
    finally:
        session._ledger.close()


@pytest.mark.asyncio
async def test_deleted_pinned_chat_falls_back_to_active_bound_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, first_id = _chat_service(tmp_path)
    second = svc.create_session(
        provider="openai", model="m", effort="medium", cwd=str(tmp_path), surface="jarvis"
    )
    svc.pin_voice_call("call-stale-pin", first_id)
    svc.bind_voice_chat(second.session_id)
    svc.store.delete_session(first_id)

    outcome = await post_voice_markdown(
        "call-stale-pin",
        markdown=f"Link: {AGENT_LINK}",
        delivery_id="deliv-stale-1",
        service=svc,
    )
    assert outcome["ok"] is True
    assert outcome["in_chat"] is True
    assert outcome["chat_id"] == second.session_id
    notices = [e for e in svc.store.list_events(second.session_id) if e["kind"] == "notice"]
    assert len(notices) == 1
    assert AGENT_LINK in notices[0]["payload"]["text"]


def test_delivery_claim_helpers_distinguish_false_claims_from_honest_statements() -> None:
    assert extract_thread_links(f"Check {AGENT_LINK}") == [(AGENT_LINK, AGENT_TITLE, THREAD_ID)]
    assert strip_thread_link_urls(f"Check {AGENT_LINK}") == f"Check {AGENT_TITLE}"

    assert has_unbacked_chat_delivery_claim(
        "Ich habe dir im Chat den direkten Link zu seinem Thread geschickt."  # i18n-allow
    )
    assert has_unbacked_chat_delivery_claim("I sent you the direct link in the chat.")
    assert not has_unbacked_chat_delivery_claim(
        "Ich konnte den Link nicht in den Chat schicken."  # i18n-allow
    )
    assert not has_unbacked_chat_delivery_claim(
        "Verstanden, ich fixe den Bug, dass nichts im Chat angezeigt wird."  # i18n-allow
    )
    assert not has_unbacked_chat_delivery_claim("I could not send the link to the chat.")

    cleaned, removed = strip_false_delivery_claims(
        "Genau dieser Agent. Ich habe dir im Chat den direkten Link geschickt; "  # i18n-allow
        "er testet gerade Version 0.4.4."  # i18n-allow
    )
    assert removed is True
    assert "im Chat den direkten Link" not in cleaned
    assert "Version 0.4.4" in cleaned

    guarded = apply_spoken_delivery_guard(
        "I've sent the link to the chat. The agent is running tests.",
        delivered_to_chat=False,
        failed_deliveries=("no_chat",),
    )
    assert "sent the link" not in guarded
    assert "The agent is running tests." in guarded
    assert "Nothing was delivered to the user's chat" in guarded
