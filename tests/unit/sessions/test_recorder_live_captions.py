"""A continuous call's words reach the store while it runs, not only at close.

Live 2026-10-01 (session 0071cf3a): the running GPT-Live call had no
``user_text`` in its turn row, so ``session-latest-turn`` returned the previous
call and the backend model resumed that call's task. The pipeline then sealed
the session before the live archive arrived, and the call was stored empty.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from dodaios.core.bus import EventBus
from dodaios.core.events import (
    TerminalOutput,
    TranscriptPolished,
    VoiceSessionEnded,
    VoiceSessionStarted,
    VoiceTranscriptUpdated,
    VoiceTurnCompleted,
    VoiceTurnStarted,
)
from dodaios.sessions.recorder import SessionRecorder
from dodaios.sessions.store import SessionStore


@pytest.mark.asyncio
async def test_live_recorder_skips_terminal_traffic_before_entering_worker(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    try:
        bus = EventBus()
        recorder = SessionRecorder(store)
        recorder.attach(bus)
        await _start_call(bus, "call", "turn")
        handled = []
        monkeypatch.setattr(recorder, "_dispatch_serialized", handled.append)
        await bus.publish(TerminalOutput(data="progress"))
        polished = TranscriptPolished(text="Correction.")
        await bus.publish(polished)
        assert handled == [polished]
    finally:
        store.close()


async def _start_call(
    bus: EventBus, session_id: str, turn_id: str, *, timestamp_ns: int | None = None
) -> None:
    timing = {} if timestamp_ns is None else {"timestamp_ns": timestamp_ns}
    await bus.publish(
        VoiceSessionStarted(
            source_layer="speech.pipeline", session_id=session_id, language="de", **timing
        )
    )
    await bus.publish(
        VoiceTurnStarted(
            source_layer="live.session", session_id=session_id, turn_id=turn_id, **timing
        )
    )


def _caption(
    session_id: str, segment: str, role: str, text: str, start_ms: int, revision: int = 1
) -> VoiceTranscriptUpdated:
    return VoiceTranscriptUpdated(
        source_layer="live.transcript",
        session_id=session_id,
        segment_id=segment,
        role=role,  # type: ignore[arg-type]
        text=text,
        start_ms=start_ms,
        end_ms=start_ms + 500,
        revision=revision,
    )


@pytest.mark.asyncio
async def test_running_call_is_the_latest_turn_not_the_previous_call(tmp_path) -> None:
    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    try:
        bus = EventBus()
        SessionRecorder(store).attach(bus)

        # Both sessions start within the same persisted millisecond on a coarse clock.
        start = 1_800_000_000_000_000_000
        await _start_call(bus, "old-call", "old-turn", timestamp_ns=start)
        await bus.publish(
            VoiceTurnCompleted(
                source_layer="live.session",
                session_id="old-call",
                turn_id="old-turn",
                user_text="Send the macOS task.",
                jarvis_text="Sent.",
            )
        )
        await bus.publish(VoiceSessionEnded(source_layer="test", session_id="old-call"))

        await _start_call(bus, "new-call", "new-turn", timestamp_ns=start + 1)
        await bus.publish(_caption("new-call", "u1", "user", " Create a", 100))
        await bus.publish(
            _caption("new-call", "u1", "user", " Create a Trendfinder agent", 100, 2)
        )
        await bus.publish(_caption("new-call", "a1", "assistant", " On it.", 900))

        latest = store.get_latest_user_turn()
        assert latest is not None
        assert latest.session_id == "new-call"
        assert latest.user_text == "Create a Trendfinder agent"
        assert latest.ended_ms is None
        scoped = store.get_latest_user_turn(session_id="new-call")
        assert scoped is not None and scoped.jarvis_text == "On it."
    finally:
        store.close()


@pytest.mark.asyncio
async def test_call_sealed_before_its_archive_keeps_its_words(tmp_path) -> None:
    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    try:
        bus = EventBus()
        SessionRecorder(store).attach(bus)
        await _start_call(bus, "call", "turn")
        await bus.publish(_caption("call", "u1", "user", " Hello", 100))
        await bus.publish(_caption("call", "u2", "user", " and more", 4000))
        await bus.publish(_caption("call", "a1", "assistant", " Hi.", 1000))
        # The pipeline seals the session first; the live archive comes later
        # and finds no open session.
        await bus.publish(VoiceSessionEnded(source_layer="test", session_id="call"))
        await bus.publish(
            VoiceTurnCompleted(
                source_layer="live.session",
                session_id="call",
                turn_id="turn",
                user_text=" Hello and more",
            )
        )

        (turn,) = store.get_turns("call")
        assert turn.user_text == "Hello and more"
        assert turn.jarvis_text == "Hi."
        assert turn.ended_ms is not None
    finally:
        store.close()


@pytest.mark.asyncio
async def test_captions_never_replace_an_authoritative_text(tmp_path) -> None:
    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    try:
        bus = EventBus()
        SessionRecorder(store).attach(bus)
        await _start_call(bus, "call", "turn")
        await bus.publish(_caption("call", "u1", "user", " draft", 100))
        await bus.publish(
            VoiceTurnCompleted(
                source_layer="live.session",
                session_id="call",
                turn_id="turn",
                user_text="The archived words.",
            )
        )
        # Another session's caption is not this call's words.
        await bus.publish(_caption("other", "x1", "user", " stray", 200))
        await bus.publish(VoiceSessionEnded(source_layer="test", session_id="call"))

        (turn,) = store.get_turns("call")
        assert turn.user_text == "The archived words."
    finally:
        store.close()

@pytest.mark.asyncio
async def test_live_caption_translation_reaches_the_raw_event_store(tmp_path) -> None:
    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    try:
        bus = EventBus()
        SessionRecorder(store).attach(bus)
        await _start_call(bus, "call", "turn")
        original = _caption("call", "u1", "user", " Hello", 100)
        translated = replace(original, display_text=" Olá", display_language="pt", revision=2)
        await bus.publish(original)
        await bus.publish(translated)

        captions = [row for row in store.get_events("call") if row.kind == "VoiceTranscriptUpdated"]
        assert len(captions) == 2
        assert captions[-1].payload["display_text"] == " Olá"
        assert captions[-1].payload["display_language"] == "pt"
    finally:
        store.close()
