"""What was said in a call on the Google subscription reaches the app's own records.

The client hands the words over only once its voice chat has stopped, so the
call files all its turns in one go, just before it ends. These tests run that
through the real archive, the real chat and the real recap.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.voice_mirror import VoiceChatMirror
from dodaios.core.bus import EventBus
from dodaios.core.events import VoiceSessionEnded, VoiceSessionStarted
from dodaios.live.client_record import Turn
from dodaios.sessions.recorder import SessionRecorder
from dodaios.sessions.store import SessionStore
from dodaios.speech import google_subscription_call

#: 2026-12-04 09:58:14 UTC, as the client's record gives it.
T0 = 1_796_378_294_000_000_000
SECOND = 1_000_000_000


async def test_a_calls_text_reaches_the_archive_the_chat_and_the_recap(
    tmp_path: Path, monkeypatch,
) -> None:
    """After every call on the subscription the chat said that no conversation
    was recorded, and the next typed message knew nothing of the call."""
    svc = AgentChatService(
        AgentChatStore(":memory:"), assistant_name=lambda: "Nova",
        default_cwd=lambda: str(tmp_path),
    )
    chat = svc.create_session(
        provider="openai", model="m", effort="low", surface="jarvis",
    ).session_id
    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    bus = EventBus()
    SessionRecorder(store).attach(bus)
    mirror = VoiceChatMirror(lambda: svc, store)
    mirror.attach(bus)
    asked: list[str] = []

    async def writer(prompt: str) -> str:
        asked.append(prompt)
        return '{"recap": "You asked for the time and had the list sent."}'

    monkeypatch.setattr("dodaios.agent_chat.call_recap.seat_write", writer)
    svc.bind_voice_chat(chat)
    pipe = SimpleNamespace(_publish_event=bus.publish)
    said = (
        Turn("Wie spät ist es?", "Es ist elf Uhr drei.", T0, T0 + 3 * SECOND),  # i18n-allow
        Turn("Schick Anna die Liste.", "Ich schicke sie. Erledigt.",  # i18n-allow
             T0 + 10 * SECOND, T0 + 24 * SECOND, handed_over=True),
    )

    await bus.publish(VoiceSessionStarted(session_id="call-1"))
    await google_subscription_call._file_turns(
        pipe, "call-1", "de", said, [(T0 + 18 * SECOND, "send_mail")],
    )
    await bus.publish(VoiceSessionEnded(session_id="call-1", duration_s=41, hangup_reason="hotkey"))
    await asyncio.gather(*mirror._summaries)

    # The archive holds both turns, in order, at the times they were said.
    rows = store.get_turns("call-1")
    assert [(row.user_text, row.jarvis_text) for row in rows] == [
        ("Wie spät ist es?", "Es ist elf Uhr drei."),  # i18n-allow
        ("Schick Anna die Liste.", "Ich schicke sie. Erledigt."),  # i18n-allow
    ]
    assert [(row.started_ms, row.ended_ms) for row in rows] == [
        (T0 // 1_000_000, (T0 + 3 * SECOND) // 1_000_000),
        ((T0 + 10 * SECOND) // 1_000_000, (T0 + 24 * SECOND) // 1_000_000),
    ]
    assert {(row.user_lang, row.provider, row.tier) for row in rows} == {
        ("de", "gemini-live", "realtime"),
    }

    # The chat's card is written from those words, not "nothing was recorded".
    events = svc.store.list_events(chat)
    cards = [event["payload"] for event in events if event["kind"] == "notice"]
    assert [card["status"] for card in cards] == ["pending", "done"]
    assert cards[-1]["text"] == "You asked for the time and had the list sent."
    assert cards[-1]["duration_s"] == 41
    assert "Es ist elf Uhr drei." in asked[0] and "Schick Anna die Liste." in asked[0]  # i18n-allow

    # The next typed turn knows the call: both sides' words and the tool that ran.
    kept = [event for event in events if event["payload"].get("voice_transcript") == "call-1"]
    assert [event["payload"]["text"] for event in kept if event["kind"] == "user_message"] == [
        "Wie spät ist es?", "Schick Anna die Liste.",  # i18n-allow
    ]
    assert [event["payload"]["name"] for event in kept if event["kind"] == "tool_call"] == [
        "send_mail",
    ]
    store.close()


async def test_a_call_in_which_nobody_spoke_files_nothing(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    bus = EventBus()
    SessionRecorder(store).attach(bus)
    pipe = SimpleNamespace(_publish_event=bus.publish)

    await bus.publish(VoiceSessionStarted(session_id="call-2"))
    await google_subscription_call._file_turns(pipe, "call-2", "de", (), [(T0, "send_mail")])
    await bus.publish(VoiceSessionEnded(session_id="call-2", hangup_reason="hotkey"))

    assert store.get_turns("call-2") == []
    store.close()
