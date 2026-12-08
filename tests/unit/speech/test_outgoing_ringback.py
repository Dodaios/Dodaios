"""Exercise a desktop Call click and shortcut through the real native handshake."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI

from dodaios.audio.chime import CHIME_PCM
from dodaios.audio.ringback import load_ringback
from dodaios.core.events import VoiceSessionEnded
from dodaios.core.protocols import AudioChunk
from dodaios.speech import realtime_session_runner as runner
from dodaios.speech.pipeline import _SessionInputBuffer
from dodaios.ui.web import voice_call_routes
from tests.unit.speech.test_call_activation_gates import _make_pipeline
from tests.unit.speech.test_realtime_mode import _FakePlayer, _HandshakeOnlyRealtimeSession

pytestmark = pytest.mark.usefixtures("granted_microphone")


class CallSpeaker(_FakePlayer):
    def __init__(self):
        super().__init__()
        self.pulses = 0
        self.ringing = asyncio.Event()
        self.accepted = asyncio.Event()
        self.overlap = False
        self.unavailable = False

    async def play_pcm(self, pcm, sample_rate=None):
        if pcm == CHIME_PCM:
            self.overlap |= self.ringing.is_set()
            self.accepted.set()
        if pcm != load_ringback()[0]:
            return
        assert sample_rate == 48000
        if self.unavailable:
            raise OSError("no speaker")
        self.pulses += 1
        if self.pulses == 1:
            return  # Let the cadence repeat once.
        self.ringing.set()
        try:
            await asyncio.Event().wait()
        finally:
            self.ringing.clear()


@pytest.fixture
async def call(monkeypatch):
    pipe = _make_pipeline()
    speaker = CallSpeaker()
    pipe._player = speaker
    monkeypatch.setattr(pipe, "_realtime_browser_audio", lambda *_: False)
    monkeypatch.setattr("dodaios.realtime.desktop.DesktopRealtimeBargeInDetector.warmup",
                        lambda self: None)
    monkeypatch.setattr(runner, "_RINGBACK_DELAY_S", 0.02)
    monkeypatch.setattr(runner, "_RINGBACK_GAP_S", 0.01)
    buffers = []
    sessions = asyncio.Queue()
    ended = asyncio.Queue()

    @asynccontextmanager
    async def capture():
        buffer = _SessionInputBuffer()
        buffers.append(buffer)
        try:
            yield buffer
        finally:
            await buffer.close()

    async def publish(event):
        if isinstance(event, VoiceSessionEnded):
            ended.put_nowait(event)

    class Provider(_HandshakeOnlyRealtimeSession):
        def __init__(self, **kwargs):
            super().__init__(kwargs["send_binary"], kwargs["send_json"])
            self.answer = asyncio.Event()
            self.failure = None
            self.audio = asyncio.Queue()

        async def handle_control(self, message):
            sessions.put_nowait(self)
            await self.answer.wait()
            if self.failure:
                raise self.failure
            await super().handle_control(message)

        async def handle_audio_frame(self, pcm):
            self.audio.put_nowait(pcm)

    monkeypatch.setattr(pipe, "_capture_first_session_input", capture)
    monkeypatch.setattr(pipe, "_publish_event", publish)
    monkeypatch.setattr("dodaios.realtime.factory.build_realtime_session", Provider)
    monkeypatch.setattr(voice_call_routes, "_pipeline", lambda: pipe)
    app = FastAPI()
    app.include_router(voice_call_routes.router)
    task = asyncio.create_task(pipe._state_loop())
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as web:
            yield pipe, speaker, web, sessions, ended, buffers
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert not speaker.ringing.is_set()


async def test_click_rings_until_audio_ready_and_filters_buffered_echo(call):
    pipe, speaker, web, sessions, _, buffers = call
    async with asyncio.timeout(10):
        assert (await web.post("/api/voice/call")).json()["armed"]
        provider = await sessions.get()
        pipe._dispatch_hotkey_event("call")  # A repeat must not arm another loop.
        assert not pipe._call_event.is_set()
        buffer = buffers[-1]
        buffer.put(AudioChunk(pcm=b"opening word", sample_rate=16000, timestamp_ns=1))
        await speaker.ringing.wait()
        buffer.put(AudioChunk(pcm=b"speaker echo", sample_rate=16000, timestamp_ns=time.time_ns()))
        provider.answer.set()
        await speaker.accepted.wait()
        assert not speaker.ringing.is_set() and not speaker.overlap
        after_tail = time.time_ns() + 2_000_000_000
        buffer.put(AudioChunk(pcm=b"later speech", sample_rate=16000, timestamp_ns=after_tail))
        assert await provider.audio.get() == b"opening word"
        assert await provider.audio.get() == b"later speech"
        assert speaker.pulses == 2


@pytest.mark.parametrize("ending", ["hangup", "failure", "timeout"])
async def test_interrupted_dial_releases_sound_and_late_ready_cannot_stop_redial(call, ending):
    pipe, speaker, web, sessions, ended, _ = call
    async with asyncio.timeout(10):
        pipe._dispatch_hotkey_event("call")
        old = await sessions.get()
        await speaker.ringing.wait()
        if ending == "hangup":
            assert (await web.post("/api/voice/hangup")).json()["stopped"]
        else:
            old.failure = TimeoutError() if ending == "timeout" else RuntimeError("connect failed")
            old.answer.set()
        await ended.get()
        assert not speaker.ringing.is_set()
        assert (await web.post("/api/voice/call")).json()["armed"]
        new = await sessions.get()
        await speaker.ringing.wait()
        await old._send_json({"type": "audio_ready", "provider": "retired"})
        assert speaker.ringing.is_set()
        assert not speaker.accepted.is_set()
        new.answer.set()
        await speaker.accepted.wait()
        assert not speaker.ringing.is_set()


@pytest.mark.parametrize("case", ["immediate", "wake", "effects_off", "muted_speaker", "no_device"])
async def test_quiet_start_still_delivers_audio(call, case, monkeypatch):
    pipe, speaker, web, sessions, _, buffers = call
    if case == "immediate":
        monkeypatch.setattr(runner, "_RINGBACK_DELAY_S", 60)
    if case == "effects_off":
        monkeypatch.setattr(pipe, "_earcons_enabled", lambda: False)
    pipe._speaker_muted = case == "muted_speaker"
    speaker.unavailable = case == "no_device"
    async with asyncio.timeout(10):
        if case == "wake":
            pipe._call_event.set()
        else:
            assert (await web.post("/api/voice/call")).json()["armed"]
        provider = await sessions.get()
        if case != "immediate":
            await asyncio.sleep(0.07)
        buffers[-1].put(AudioChunk(pcm=b"hello!", sample_rate=16000, timestamp_ns=time.time_ns()))
        provider.answer.set()
        assert await provider.audio.get() == b"hello!"
        assert speaker.pulses == 0


async def test_cancel_before_state_loop_consumes_click(call):
    pipe, speaker, web, sessions, _, _ = call
    assert (await web.post("/api/voice/call")).json()["armed"]
    assert (await web.post("/api/voice/hangup")).json()["stopped"]
    await asyncio.sleep(0.08)
    assert sessions.empty() and not speaker.pulses
    assert not pipe.is_session_active()


async def test_disposal_during_a_pulse(call):
    pipe, speaker, _, sessions, _, _ = call
    async with asyncio.timeout(10):
        pipe._dispatch_hotkey_event("call")
        await sessions.get()
        await speaker.ringing.wait()
    # The fixture cancels the owner exactly here and checks the speaker has stopped.
