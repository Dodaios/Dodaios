"""Voice turns appear in the Jarvis agent chat without being re-answered."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.voice_mirror import VoiceChatMirror
from dodaios.core.bus import EventBus
from dodaios.core.events import VoiceTurnCompleted


def _service(cwd: Path) -> AgentChatService:
    store = AgentChatStore(":memory:")
    return AgentChatService(store, assistant_name=lambda: "Jarvis", default_cwd=lambda: str(cwd))


def _open_session(svc: AgentChatService):
    return svc.create_session(provider="openai", model="m", effort="low", surface="jarvis")


def test_import_voice_turn_writes_user_and_finished_turn(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        session = _open_session(svc)
        q = svc.subscribe(session.session_id)
        turn_id = await svc.import_voice_turn(
            session.session_id,
            "What did I say out loud?",
            "You said this out loud.",
            voice_turn_id="v1",
        )
        assert turn_id
        kinds = []
        while True:
            ev = await asyncio.wait_for(q.get(), timeout=5.0)
            kinds.append(ev["kind"])
            if ev["kind"] == "turn_finished":
                break
        assert kinds[0] == "user_message"
        assert "turn_started" in kinds
        assert "assistant_text" in kinds
        stored = svc.store.list_events(session.session_id)
        by_kind = [e["kind"] for e in stored]
        assert by_kind == ["user_message", "turn_started", "assistant_text", "turn_finished"]
        assert stored[0]["payload"]["text"] == "What did I say out loud?"
        assert stored[2]["payload"]["text"] == "You said this out loud."
        assert stored[1]["payload"]["runner"] == "voice"
        assert stored[-1]["payload"]["status"] == "done"

    asyncio.run(scenario())


def test_import_voice_turn_dedupes_and_skips_empties(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        session = _open_session(svc)
        first = await svc.import_voice_turn(session.session_id, "hi", "hello", voice_turn_id="dup")
        second = await svc.import_voice_turn(session.session_id, "hi", "hello", voice_turn_id="dup")
        assert first
        assert second is None
        assert await svc.import_voice_turn(session.session_id, "", "  ") is None
        assert len(svc.store.list_events(session.session_id)) == 4

    asyncio.run(scenario())


def test_import_voice_turn_keeps_user_line_without_reply(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        session = _open_session(svc)
        assert await svc.import_voice_turn(session.session_id, "only heard", "") is None
        stored = svc.store.list_events(session.session_id)
        assert [e["kind"] for e in stored] == ["user_message"]

    asyncio.run(scenario())


def test_mirror_files_completed_turn_into_newest_jarvis_session(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        session = _open_session(svc)
        bus = EventBus()
        VoiceChatMirror(lambda: svc).attach(bus)
        await bus.publish(
            VoiceTurnCompleted(
                session_id="voice-1",
                turn_id="vt-1",
                user_text="spoken question",
                jarvis_text="spoken answer",
                provider="openai",
                model="m",
            )
        )
        stored = svc.store.list_events(session.session_id)
        assert [e["kind"] for e in stored] == [
            "user_message",
            "turn_started",
            "assistant_text",
            "turn_finished",
        ]
        # A redelivery of the same voice turn must not duplicate the chat.
        await bus.publish(
            VoiceTurnCompleted(
                session_id="voice-1",
                turn_id="vt-1",
                user_text="spoken question",
                jarvis_text="spoken answer",
            )
        )
        assert len(svc.store.list_events(session.session_id)) == 4

    asyncio.run(scenario())


def test_mirror_creates_the_lead_conversation_when_none_exists(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        bus = EventBus()
        VoiceChatMirror(lambda: svc).attach(bus)
        await bus.publish(
            VoiceTurnCompleted(
                session_id="voice-1",
                turn_id="vt-9",
                user_text="first words ever",
                jarvis_text="first answer ever",
                provider="openai",
            )
        )
        sessions: list[Any] = svc.store.list_sessions(limit=10, surface="jarvis")
        assert len(sessions) == 1
        stored = svc.store.list_events(sessions[0].session_id)
        assert stored[0]["payload"]["text"] == "first words ever"

    asyncio.run(scenario())


def _turn(call: str, turn: str, user: str, reply: str) -> VoiceTurnCompleted:
    return VoiceTurnCompleted(
        session_id=call, turn_id=turn, user_text=user, jarvis_text=reply, provider="openai"
    )


def test_mirror_files_into_the_bound_chat_not_the_newest(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        a = _open_session(svc)
        b = _open_session(svc)
        newest = svc.store.list_sessions(limit=1, surface="jarvis")[0]
        older = a if newest.session_id == b.session_id else b
        svc.bind_voice_chat(older.session_id)
        bus = EventBus()
        VoiceChatMirror(lambda: svc).attach(bus)
        await bus.publish(_turn("call-1", "t1", "continue here", "continuing"))
        assert len(svc.store.list_events(older.session_id)) == 4
        assert svc.store.list_events(newest.session_id) == []

    asyncio.run(scenario())


def test_one_call_stays_in_one_chat_when_another_is_opened(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        first = _open_session(svc)
        second = _open_session(svc)
        svc.bind_voice_chat(first.session_id)
        bus = EventBus()
        VoiceChatMirror(lambda: svc).attach(bus)
        await bus.publish(_turn("call-1", "t1", "one", "uno"))
        svc.bind_voice_chat(second.session_id)
        await bus.publish(_turn("call-1", "t2", "two", "dos"))
        assert len(svc.store.list_events(first.session_id)) == 8
        assert svc.store.list_events(second.session_id) == []
        # The NEXT call follows the new binding.
        await bus.publish(_turn("call-2", "t3", "three", "tres"))
        assert len(svc.store.list_events(second.session_id)) == 4

    asyncio.run(scenario())


def test_an_unbound_call_continues_the_lead_conversation(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        old = _open_session(svc)
        svc.bind_voice_chat(None)
        # No blank page any more: the call binds the lead's one conversation.
        assert svc.voice_chat_id == old.session_id
        assert not svc.voice_chat_fresh
        bus = EventBus()
        VoiceChatMirror(lambda: svc).attach(bus)
        await bus.publish(_turn("call-1", "t1", "first call", "first answer"))
        await bus.publish(_turn("call-2", "t2", "second call", "second answer"))
        assert len(svc.store.list_events(old.session_id)) == 8
        assert len(svc.store.list_sessions(limit=10, surface="jarvis")) == 1

    asyncio.run(scenario())


def test_voice_chat_history_is_the_bound_chats_prose(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        session = _open_session(svc)
        assert svc.voice_chat_history() == []
        await svc.import_voice_turn(session.session_id, "my question", "my answer")
        svc.bind_voice_chat(session.session_id)
        history = svc.voice_chat_history()
        assert [(m.role, m.content) for m in history] == [
            ("user", "my question"),
            ("assistant", "my answer"),
        ]

    asyncio.run(scenario())


def test_binding_rejects_unknown_and_foreign_surface_chats(tmp_path: Path) -> None:
    import pytest

    from dodaios.agent_chat.service import NoSuchSession

    svc = _service(tmp_path)
    coding = svc.create_session(provider="openai", model="m", effort="low", surface="agent")
    with pytest.raises(NoSuchSession):
        svc.bind_voice_chat("missing")
    with pytest.raises(NoSuchSession):
        svc.bind_voice_chat(coding.session_id)


def test_a_conversation_opened_by_a_call_keeps_the_persons_chat_model(tmp_path: Path) -> None:
    from dodaios.agent_chat.store import ChatSelection

    async def scenario() -> None:
        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
        bus = EventBus()
        VoiceChatMirror(lambda: svc).attach(bus)
        await bus.publish(
            VoiceTurnCompleted(
                session_id="call-1",
                turn_id="t1",
                user_text="hello",
                jarvis_text="hi",
                provider="openai",
                model="gpt-realtime",
            )
        )
        created = svc.lead_session()
        assert created is not None
        assert len(svc.store.list_events(created.session_id)) == 4
        # Back on the keyboard, the chat runs on the seat picked for typing,
        # never on the realtime voice model.
        assert (created.provider, created.model) == ("openai", "m")

    asyncio.run(scenario())


def test_a_continued_voice_chat_is_not_copied_into_a_typed_chat(tmp_path: Path) -> None:
    from dodaios.sessions.continuation import continue_voice_session, continued_voice_session

    async def scenario() -> None:
        svc = _service(tmp_path)
        typed = _open_session(svc)
        svc.bind_voice_chat(
            None, voice_session="archived", voice_history=lambda: [("user", "old words")]
        )
        assert continued_voice_session() == "archived"
        assert svc.voice_chat_history() == [("user", "old words")]
        bus = EventBus()
        VoiceChatMirror(lambda: svc).attach(bus)
        await bus.publish(_turn("call-1", "t1", "go on", "going on"))
        assert svc.store.list_events(typed.session_id) == []
        assert len(svc.store.list_sessions(limit=10, surface="jarvis")) == 1
        # Putting a typed chat on stage ends the continuation.
        svc.bind_voice_chat(typed.session_id)
        assert continued_voice_session() is None

    try:
        asyncio.run(scenario())
    finally:
        continue_voice_session(None)


def test_voice_turn_files_its_tool_record_before_the_reply(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        session = _open_session(svc)
        await svc.import_voice_turn(
            session.session_id,
            "Send the mail to Max",
            "Done, the mail is on its way.",
            tool_calls=["send_mail", {"name": "calendar_add", "output": "Event created"}],
        )
        events = svc.store.list_events(session.session_id)
        kinds = [e["kind"] for e in events]
        assert kinds == [
            "user_message",
            "turn_started",
            "tool_call",
            "tool_result",
            "tool_call",
            "tool_result",
            "assistant_text",
            "turn_finished",
        ]
        calls = [e["payload"] for e in events if e["kind"] == "tool_call"]
        results = [e["payload"] for e in events if e["kind"] == "tool_result"]
        assert [c["name"] for c in calls] == ["send_mail", "calendar_add"]
        assert [r["call_id"] for r in results] == [c["call_id"] for c in calls]
        assert results[1]["output"] == "Event created"
        # Honest about what is unknown: no invented result for the first tool.
        assert "not recorded" in results[0]["output"]

    asyncio.run(scenario())


def test_voice_turn_feeds_the_proactive_cues(tmp_path: Path, monkeypatch) -> None:
    seen: list[tuple[str, str, tuple[str, ...]]] = []

    async def fake_cues(session_id: str, text: str, tool_names: tuple[str, ...] = ()) -> None:
        seen.append((session_id, text, tool_names))

    monkeypatch.setattr("dodaios.agent_chat.surface_kits.read_proactive_cues", fake_cues)

    async def scenario() -> None:
        svc = _service(tmp_path)
        session = _open_session(svc)
        await svc.import_voice_turn(
            session.session_id,
            "I'll call Max tomorrow",
            "Good plan.",
            tool_calls=["schedule_routine"],
        )
        await svc.import_voice_turn(session.session_id, "hello", "", voice_turn_id="u-only")
        # An agent chat is not the lead's conversation: its words are no promise.
        other = svc.create_session(provider="openai", model="m", effort="low", surface="agent")
        await svc.import_voice_turn(other.session_id, "I'll call Anna tomorrow", "ok")
        assert seen[0] == (session.session_id, "I'll call Max tomorrow", ("schedule_routine",))
        assert [s[1] for s in seen] == ["I'll call Max tomorrow", "hello"]

    asyncio.run(scenario())


def test_the_mirror_passes_the_calls_tools_on(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        _open_session(svc)
        bus = EventBus()
        VoiceChatMirror(lambda: svc).attach(bus)
        await bus.publish(
            VoiceTurnCompleted(
                session_id="call-1",
                turn_id="v-tools",
                user_text="open the mail",
                jarvis_text="Opened.",
                tool_calls=("open_app",),
            )
        )
        await asyncio.sleep(0.1)
        sid = svc.lead_session().session_id
        names = [
            e["payload"]["name"] for e in svc.store.list_events(sid) if e["kind"] == "tool_call"
        ]
        assert names == ["open_app"]

    asyncio.run(scenario())


def test_ended_call_recap_uses_only_that_calls_words_and_original_chat(tmp_path, monkeypatch):
    from dodaios.core.events import VoiceSessionEnded, VoiceSessionStarted, VoiceTurnStarted
    from dodaios.sessions.recorder import SessionRecorder
    from dodaios.sessions.store import SessionStore

    async def scenario() -> None:
        svc = _service(tmp_path)
        chat = _open_session(svc).session_id
        other = _open_session(svc).session_id
        store = SessionStore(tmp_path / "sessions.db")
        store.open()
        bus = EventBus()
        SessionRecorder(store).attach(bus)
        mirror = VoiceChatMirror(lambda: svc, store)
        mirror.attach(bus)
        release = asyncio.Event()
        started = asyncio.Event()

        async def writer(prompt: str) -> str:
            assert "Plan Thursday" in prompt and "Thursday works." in prompt
            started.set()
            await release.wait()
            return '{"recap": "You agreed on Thursday."}'

        monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", writer)
        svc.bind_voice_chat(chat)
        await bus.publish(VoiceSessionStarted(session_id="one"))
        svc.bind_voice_chat(other)
        await bus.publish(VoiceTurnStarted(session_id="one", turn_id="first"))
        await bus.publish(_turn("one", "first", "Plan Thursday", "Thursday works."))
        end = VoiceSessionEnded(session_id="one", duration_s=27, hangup_reason="hotkey")
        await bus.publish(end)
        await asyncio.wait_for(started.wait(), 5)
        await bus.publish(end)
        await bus.publish(VoiceSessionStarted(session_id="two"))
        await bus.publish(VoiceSessionEnded(session_id="two", hangup_reason="hotkey"))
        release.set()
        await asyncio.gather(*mirror._summaries)
        cards = [ev["payload"] for ev in svc.store.list_events(chat) if ev["kind"] == "notice"]
        assert [card["status"] for card in cards] == ["pending", "done"]
        assert cards[-1]["text"] == "You agreed on Thursday."
        assert cards[-1]["duration_s"] == 27
        other_cards = [e["payload"] for e in svc.store.list_events(other) if e["kind"] == "notice"]
        assert [card["status"] for card in other_cards] == ["pending", "empty"]
        store.close()

    asyncio.run(scenario())


def test_an_account_notice_is_not_a_call_summary(monkeypatch):
    from types import SimpleNamespace

    from dodaios.agent_chat.call_recap import _summarize

    async def limited(prompt: str) -> str:
        return "Account limit reached. Try again tomorrow."

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", limited)
    turn = SimpleNamespace(user_lang="en", user_text="Thursday?", jarvis_text="Yes.")
    outcome = asyncio.run(_summarize([turn]))
    assert outcome["status"] == "excerpt"
    assert "Thursday?" in outcome["text"] and "Yes." in outcome["text"]
    assert "Account" not in outcome["text"]


def test_only_deliberately_written_call_messages_are_visible(tmp_path: Path) -> None:
    from dodaios.core.events import VoiceContentShown, VoiceSessionStarted

    async def scenario() -> None:
        svc = _service(tmp_path)
        sid = _open_session(svc).session_id
        svc.bind_voice_chat(sid)
        bus = EventBus()
        VoiceChatMirror(lambda: svc, object()).attach(bus)
        await bus.publish(VoiceSessionStarted(session_id="call"))
        await bus.publish(_turn("call", "spoken", "Which link?", "I sent it."))
        other = _open_session(svc)
        svc.bind_voice_chat(other.session_id)
        shown = VoiceContentShown(session_id="call", markdown="[Schedule](https://example.org)")
        await bus.publish(shown)
        await bus.publish(shown)
        await bus.publish(VoiceContentShown(session_id="", markdown="Other screen"))
        events = svc.store.list_events(sid)
        visible = [e for e in events if not e["payload"].get("voice_transcript")]
        assert [e["kind"] for e in visible] == ["notice"]
        assert visible[0]["payload"] == {"kind": "call_message", "text": shown.markdown}
        from dodaios.agent_chat.runner_api import messages_from_events

        assert messages_from_events(visible)[0].content == shown.markdown
        assert svc.store.list_events(other.session_id) == []
        assert [e["payload"]["voice_transcript"] for e in events[:4]] == ["call"] * 4

    asyncio.run(scenario())


def test_coding_reports_switch_to_the_original_chat_only_after_hangup(tmp_path):
    from types import SimpleNamespace

    from dodaios.core import call_reports
    from dodaios.core.delegation import ResultInbox, origin_metadata, result_announcement
    from dodaios.core.events import DelegationResultReady, VoiceSessionEnded, VoiceSessionStarted
    from dodaios.ui.web.server import WebServer

    async def scenario():
        svc = _service(tmp_path)
        chat = _open_session(svc).session_id
        other = _open_session(svc).session_id
        bus = EventBus()
        mirror = VoiceChatMirror(lambda: svc)
        mirror.attach(bus, record_turns=False)
        server = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(agent_chat=svc)))
        svc.bind_voice_chat(chat)
        await bus.publish(VoiceSessionStarted(session_id="origin"))
        origin = origin_metadata(language="en", voice_call_id="origin")
        assert origin["after_call_chat"] == chat

        def result(request, outcome):
            notice = result_announcement(source="agentic_ide.readback", request_id=request,
                name="Worker", request="Build", status="completed", report=outcome)
            return call_reports.coding_result(notice, chat_id="", call_id=origin["voice_call_id"],
                after_call_chat=origin["after_call_chat"], source="agentic_ide.chat_threads",
                request_id=request, agent_name="Worker", status="completed", thread_id="thread")

        heard = result("heard", "First change.")
        queue = ResultInbox()
        queue.add(heard)
        from dodaios.speech.pipeline import SpeechPipeline

        voice = SimpleNamespace(_agent_reply_inflight=queue.take())
        SpeechPipeline._settle_agent_reply(voice, completed=True)
        waiting = result("waiting", "Second change.")
        assert call_reports.owed(waiting)
        assert not svc.store.list_events(chat)
        svc.bind_voice_chat(other)
        await bus.publish(VoiceSessionEnded(session_id="origin", hangup_reason="client_stop"))
        assert not call_reports.owed(waiting)
        await bus.publish(VoiceSessionStarted(session_id="next"))
        late = result("late", "Third change.")
        assert isinstance(late, DelegationResultReady)
        await WebServer._forward_delegation_to_chat(server, late)
        await WebServer._forward_delegation_to_chat(server, late)
        written = [row["payload"] for row in svc.store.list_events(chat)]
        assert [row["kind"] for row in written] == ["call_message", "call_message"]
        assert [row["text"] for row in written] == ["**Worker**\n\nSecond change.", "**Worker**\n\nThird change."]
        assert not svc.store.list_events(other)
        await bus.publish(VoiceSessionEnded(session_id="next"))

    asyncio.run(scenario())


def test_phone_surface_does_not_archive_verbatim_transcripts(tmp_path: Path) -> None:
    from dodaios.core.events import (
        RealtimeSessionReady,
        VoiceSessionEnded,
        VoiceSessionStarted,
    )

    async def scenario() -> None:
        svc = _service(tmp_path)
        chat = _open_session(svc).session_id
        svc.bind_voice_chat(chat)
        bus = EventBus()
        VoiceChatMirror(lambda: svc).attach(bus)

        await bus.publish(VoiceSessionStarted(session_id="phone-CA1"))
        await bus.publish(
            RealtimeSessionReady(session_id="phone-CA1", provider="openai", surface="phone")
        )
        await bus.publish(
            _turn("phone-CA1", "pt-1", "Confidential third-party medical info", "Understood.")
        )
        # No verbatim speech archived into the owner's chat history.
        assert svc.store.list_events(chat) == []

        await bus.publish(
            VoiceSessionEnded(session_id="phone-CA1", hangup_reason="client_stop", duration_s=42)
        )
        events = svc.store.list_events(chat)
        assert [e["kind"] for e in events] == ["notice"]
        payload = events[0]["payload"]
        assert payload["kind"] == "call_recap"
        assert payload["duration_s"] == 42
        assert payload["text"] == "Phone call completed (duration 42s)."
        assert "Confidential" not in str(events)

    asyncio.run(scenario())

