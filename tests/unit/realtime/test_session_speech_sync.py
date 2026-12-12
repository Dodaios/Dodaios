"""Cross-provider speech sync tests for RealtimeVoiceSession, desktop, and classic TTS."""

from __future__ import annotations

import asyncio
import struct
import time
from types import SimpleNamespace

import pytest

from dodaios.core.events import AssistantTextDelta
from dodaios.realtime.protocol import RealtimeEvent
from dodaios.realtime.session import RealtimeVoiceSession
from dodaios.speech import pipeline as _speech_pipeline  # noqa: F401
from dodaios.speech.pipeline_parts.speak_playback import SpeakPlaybackMixin
from dodaios.speech.realtime_session_runner import RealtimeSessionRunner


def _voiced_pcm(ms: int, *, rate: int = 24_000, amplitude: int = 4000) -> bytes:
    count = int(rate * ms / 1000)
    return struct.pack(f"<{count}h", *([amplitude] * count))


class _FakeBus:
    def __init__(self) -> None:
        self.events: list[object] = []

    async def publish(self, event: object) -> None:
        self.events.append(event)


@pytest.mark.asyncio
async def test_realtime_voice_session_browser_emits_timed_cues_alongside_binary_pcm():
    sent_json: list[dict] = []
    sent_binary: list[bytes] = []
    bus = _FakeBus()

    async def send_json(msg: dict) -> None:
        sent_json.append(msg)

    async def send_binary(data: bytes) -> None:
        sent_binary.append(data)

    provider = SimpleNamespace(
        name="openai-realtime",
        input_sample_rate=24_000,
        output_sample_rate=24_000,
        requires_webrtc_offer=False,
    )
    session = RealtimeVoiceSession(
        session_id="rt-browser-1",
        send_binary=send_binary,
        send_json=send_json,
        config=SimpleNamespace(
            brain=SimpleNamespace(reply_language="en"),
            ui=SimpleNamespace(sound_effects=False),
        ),
        provider=provider,
        bus=bus,
        surface="browser",
    )
    ready: dict = {"type": "audio_ready"}
    session._attach_browser_timing_ready(ready, reset=True)
    assert ready["output_transport"] == "timed_pcm"
    assert ready["session_id"] == "rt-browser-1"

    session._turn_id = "turn-1"
    session._output_transcript = ["Hello world, testing realtime sync."]
    session._note_reply_delta()
    pcm = _voiced_pcm(600)
    await session._deliver_audio_pcm(pcm, 24_000)
    await session._flush_browser_turn_cues()

    # Raw binary PCM contract stays intact while speech_timing cues ride alongside.
    assert sent_binary == [pcm]
    cues = [m for m in sent_json if m.get("type") == "speech_timing"]
    assert cues
    assert all(c["line_id"] == "rt:rt-browser-1:turn-1" for c in cues)
    assert cues[0]["char_start"] == 0
    assert max(c["char_end"] for c in cues) == len("Hello world, testing realtime sync.")

    # Cancel preserves exact tts_cancel payload and resets the cue timeline.
    await session._emit_tts_cancel()
    assert {"type": "tts_cancel"} in sent_json
    assert session._cue_planner().timeline_ms == 0.0


@pytest.mark.asyncio
async def test_desktop_realtime_runner_tracks_played_seconds_onto_assistant_deltas():
    bus = _FakeBus()
    pipe = SimpleNamespace(
        _bus=bus,
        _current_voice_session_id="desk-1",
        _outgoing_voice_session_id=None,
    )
    runner = RealtimeSessionRunner(pipe, None)  # type: ignore[arg-type]
    runner.session_id = "desk-1"
    runner.speaking = True
    runner.playback = SimpleNamespace(played_seconds=0.35)
    runner.assistant_transcript_parts = ["Hello world, this is desktop realtime."]

    runner._start_cursor_tracking()
    await asyncio.sleep(0.08)
    runner.playback.played_seconds = 1.2
    await asyncio.sleep(0.08)
    await runner._stop_cursor_tracking(complete=True)

    deltas = [e for e in bus.events if isinstance(e, AssistantTextDelta)]
    assert len(deltas) >= 2
    cursors = [d.estimated_spoken_chars for d in deltas if d.estimated_spoken_chars is not None]
    assert cursors == sorted(cursors)
    assert cursors[-1] == len("Hello world, this is desktop realtime.")


@pytest.mark.asyncio
async def test_classic_tts_cursor_tracks_audio_player_progress():
    class _Host(SpeakPlaybackMixin):
        def __init__(self, bus: _FakeBus, player: object) -> None:
            self._bus = bus
            self._player = player

        async def _publish_event(self, event: object) -> None:
            await self._bus.publish(event)

    bus = _FakeBus()
    player = SimpleNamespace(
        first_write_ns=time.monotonic_ns() - 400_000_000,
        frames_written=24_000,
        output_latency_s=0.2,
        output_buffer_s=0.4,
        last_write_owner_task_id=None,
    )
    host = _Host(bus, player)
    gate = asyncio.Event()
    play_task = asyncio.create_task(gate.wait())
    player.last_write_owner_task_id = id(play_task)
    state = {"written_s": 2.0}
    text = "Classic text to speech words turn white in lockstep."

    cursor_task = host._start_classic_tts_cursor(text, "reply", play_task, state)
    assert cursor_task is not None
    await asyncio.sleep(0.09)
    gate.set()
    await play_task
    await host._stop_classic_tts_cursor(cursor_task, text, state, completed=True)

    deltas = [e for e in bus.events if isinstance(e, AssistantTextDelta)]
    assert deltas
    assert all(d.channel == "voice" for d in deltas)
    assert any((d.estimated_spoken_chars or 0) > 0 for d in deltas)
    assert RealtimeEvent(type="turn_complete").type == "turn_complete"
