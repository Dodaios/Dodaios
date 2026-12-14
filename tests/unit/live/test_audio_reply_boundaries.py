"""Exercise the real subscription adapter and serialized browser writer offline."""

import asyncio
import base64
from types import SimpleNamespace

import pytest

from dodaios.browser_voice.output_control import BrowserOutputControl
from dodaios.core.bus import EventBus
from dodaios.core.events import VoiceSpeakerMuteChanged, VoiceTranscriptUpdated
from dodaios.core.live_config import LiveConfig
from dodaios.live import subscription
from dodaios.live.state import LiveLedger
from dodaios.live.tools import LiveTools
from dodaios.plugins.realtime.openai_subscription_live import OpenAISubscriptionLiveConnection
from tests.fakes.fake_subscription_live_wire import SDP, FakeSubscriptionSocket
from tests.fakes.fake_subscription_session import (
    SubscriptionConnection,
    SubscriptionGateway,
    subscription_provider,
)


@pytest.fixture
def call():
    frames = []

    async def send(frame):
        frames.append(frame)

    provider = subscription_provider()
    provider.source_timed_audio = True
    gateway = SubscriptionGateway()
    session = subscription.SubscriptionLiveVoiceSession(
        session_id="offline", providers=[provider], bus=EventBus(),
        config=SimpleNamespace(
            live=LiveConfig(configured=True), brain=SimpleNamespace(reply_language="en"),
        ),
        send_json=send, send_binary=send,
    )
    session._ledger = LiveLedger(":memory:")
    session._tools = LiveTools(gateway, session._ledger, session.session_id,
                               language="en", backend_model="test")
    session._connection = SubscriptionConnection()
    yield session, frames, gateway
    session._clear_media_levels()
    session._ledger.close()


@pytest.mark.parametrize("via_events", [False, True])
async def test_browser_caption_mirror_cannot_hold_the_audio_writer(call, via_events):
    session, frames, _ = call
    delivered = asyncio.Event()
    played = asyncio.Event()
    captions = []
    writing = False

    async def record(event):
        captions.append(event.text)
        delivered.set()

    async def write(frame):
        nonlocal writing
        assert not writing
        writing = True
        try:
            frames.append(frame)
            if frame["type"] == "transcript" and (via_events or not frame["is_final"]):
                # This write would occupy the only sender indefinitely.
                await asyncio.Future()
            elif frame["type"] == "audio_timed" and frame["start_ms"] == 40:
                played.set()
            await asyncio.sleep(0)
        finally:
            writing = False

    session._bus.subscribe(VoiceTranscriptUpdated, record)
    output = BrowserOutputControl(
        bus=session._bus, pipeline=None, send_json=write, send_binary=write,
    )
    output.transcript_via_events = via_events
    session._send_json = output.send_json

    class Wire(FakeSubscriptionSocket):
        async def recv(self):
            if self.events and self.events[0].get("start_ms") == 20:
                await delivered.wait()
            return await super().recv()

    signal = base64.b64encode(b"\x00\x10" * 480).decode()
    pcm = [
        {"type": "session.output_audio.delta", "delta": signal,
         "start_ms": start, "end_ms": start + 20}
        for start in (0, 20, 40)
    ]
    wire = Wire([
        pcm[0], {"type": "input_transcript.added", "item": {"text": "Read"},
                 "start_ms": 0, "end_ms": 20},
        pcm[1],
        {"type": "turn.done", "turn": {"role": "user", "transcript": "Read the note."}},
        {"type": "output_transcript.added", "item": {"text": "OK"}, "start_ms": 40, "end_ms": 60},
        {"type": "turn.done", "turn": {"role": "assistant", "transcript": "OK."}},
        pcm[2],
    ])
    session._connection = OpenAISubscriptionLiveConnection(
        wire, session_id="rtc_test", answer_sdp=SDP,
    )
    await output.start()
    await session._transport_ready(SDP)
    task = asyncio.create_task(session._pump())
    try:
        await asyncio.wait_for(played.wait(), 5)
        assert captions == ["Read", "Read the note.", "OK", "OK."]
        finals = ["Read the note.", "OK."]
        assert [f["text"] for f in frames if f["type"] == "transcript"] == (
            [] if via_events else finals
        )
        assert [f["delta"] for f in session._ledger.transcript(session.session_id)] == finals
        assert [(f["type"], f["start_ms"]) for f in frames
                if f["type"] in {"audio_timed", "speech_timing"}] == [
            ("audio_timed", 0), ("audio_timed", 20), ("speech_timing", 40), ("audio_timed", 40),
        ]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        output.close()


async def test_stop_cancels_blocked_caption_and_discards_queued_revisions(call):
    session, frames, _ = call
    blocked, cancelled, played = asyncio.Event(), asyncio.Event(), asyncio.Event()
    captions = []

    async def record(event):
        captions.append(event.text)
        blocked.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    async def write(frame):
        frames.append(frame)
        if frame["type"] == "audio_timed":
            played.set()

    session._bus.subscribe(VoiceTranscriptUpdated, record)
    output = BrowserOutputControl(
        bus=session._bus, pipeline=None, send_json=write, send_binary=write,
    )
    output.transcript_via_events = True
    session._send_json = output.send_json

    class Wire(FakeSubscriptionSocket):
        async def recv(self):
            if self.events and self.events[0].get("item", {}).get("text") == " the note":
                await blocked.wait()
            return await super().recv()

    wire = Wire([
        {"type": "input_transcript.added", "item": {"text": "Read"}},
        {"type": "input_transcript.added", "item": {"text": " the note"}},
        {"type": "session.output_audio.delta", "start_ms": 0, "end_ms": 20, "delta": "AQABAA=="},
        {"type": "turn.done", "turn": {"role": "user", "transcript": "Read the note."}},
    ])
    session._connection = OpenAISubscriptionLiveConnection(
        wire, session_id="rtc_test", answer_sdp=SDP,
    )
    await output.start()
    await session._transport_ready(SDP)
    session._pump_task = asyncio.create_task(session._pump())
    try:
        await asyncio.wait_for(played.wait(), 5)
        await asyncio.wait_for(session.end(), 5)
        await session.end()
        assert session._pump_task.done() and cancelled.is_set()
        assert captions == ["Read"] and wire.closed == 1
        assert [f["type"] for f in wire.sent] == ["session.close"]
        assert not any(f["type"] == "transcript" for f in frames)
    finally:
        session._pump_task.cancel()
        await asyncio.gather(session._pump_task, return_exceptions=True)
        output.close()


def _words(session, text, *, final=False, segment="one"):
    session._observe_wire_event({
        "type": "session.input_transcript.done" if final else "session.input_transcript.delta",
        "segment_id": segment, "transcript": text, "is_final": final,
    })


@pytest.fixture
def tick(call, monkeypatch):
    session, _, _ = call
    now = 0.0
    monkeypatch.setattr(subscription, "time", SimpleNamespace(monotonic=lambda: now))

    async def advance(seconds, *, speaking=False):
        nonlocal now
        session._input_active = speaking
        for _ in range(round(10 * seconds)):
            now += 0.1
            session._observe_media_sample()
            await asyncio.sleep(0)

    return advance


@pytest.mark.parametrize("answered", [False, True])
async def test_new_words_after_a_fresh_voice_edge_on_the_same_segment(call, tick, answered):
    session, frames, gateway = call
    _words(session, "Read the note")
    if answered:
        session._observe_wire_event({"type": "session.output_audio.delta", "delta": "AQABAA=="})
    await tick(16)
    first = 0 if answered else 1
    assert len(session._connection.sent) == len(frames) == first
    await tick(0.4, speaking=True)
    _words(session, "Read the note and the time")
    await tick(0.3, speaking=True)
    _words(session, "Read the note and the time.", final=True)
    await tick(8)
    assert len(session._connection.sent) == len(frames) == first + 1
    assert not gateway.calls and not session._jobs and not session._queued_requests
    assert all(f["type"] == "session.commentary.append" for f in session._connection.sent)
    assert all("Read the note" not in f["content"] for f in session._connection.sent)


@pytest.mark.parametrize(("speaking", "revision", "final"), [
    (False, "Read the note and the time", False),  # ASR catching up without a fresh mic edge.
    (True, "Read the note.", False),
    (True, "Read the notes", False),  # Completion of a token.
    (True, "Read a different letter", False),  # A rewrite, not a continuation.
    (True, "Read the note again", True),  # A late final alone is never a new request.
    (True, "Read the note mhm", False),
    (True, "Read the note please wait", False),
])
async def test_corrections_and_backchannels_do_not_reopen_an_answer(
    call, tick, speaking, revision, final,
):
    session, frames, gateway = call
    _words(session, "Read the note")
    session._observe_wire_event({"type": "session.output_transcript.delta", "transcript": "OK."})
    await tick(1)
    await tick(0.3, speaking=speaking)
    _words(session, revision, final=final)
    await tick(12)
    assert not session._connection.sent and not frames and not gateway.calls


async def test_lost_or_expired_mic_activity_cannot_be_reused(call, tick, monkeypatch):
    session, frames, _ = call
    _words(session, "Read")
    session._observe_wire_event({"type": "session.delegation.created"})
    await tick(1)
    await tick(0.4, speaking=True)
    await tick(2)
    _words(session, "Read this")
    await tick(10)
    await tick(0.4, speaking=True)
    with monkeypatch.context() as patch:
        patch.setattr(subscription, "time", SimpleNamespace(monotonic=lambda: 30))
        _words(session, "Read this line")
    await tick(10)
    assert not session._connection.sent and not frames


async def test_wait_prefix_can_grow_into_a_question_and_a_real_answer_disarms_it(call, tick):
    session, frames, _ = call
    _words(session, "Wait")
    await tick(10)
    assert not session._connection.sent
    _words(session, "Wait, what happened?")
    await tick(5)
    assert len(session._connection.sent) == 1
    session._observe_wire_event({"type": "session.output_transcript.delta", "transcript": "OK."})
    await tick(12)
    assert len(session._connection.sent) == 1 and not frames


async def test_one_speech_edge_cannot_prompt_again_after_an_answer(call, tick):
    session, frames, gateway = call
    _words(session, "Read this")
    await tick(10)
    await tick(0.3, speaking=True)
    _words(session, "Read this again")
    await tick(4.5)
    assert len(session._connection.sent) == 2
    session._observe_wire_event({"type": "session.output_audio.delta", "delta": "AQABAA=="})
    _words(session, "Read this again please")
    _words(session, "Read this again, please.", final=True)
    await tick(12)
    assert len(session._connection.sent) == 2 and len(frames) == 1
    assert not gateway.calls


async def test_an_active_job_or_pending_approval_prevents_a_recovery_hint(call, tick):
    session, frames, gateway = call
    waiting = asyncio.create_task(asyncio.Event().wait())
    session._jobs.add(waiting)
    try:
        _words(session, "Read this")
        await tick(10)
    finally:
        waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)
        session._jobs.discard(waiting)
    await tick(1)
    session._tools.arm_hangup("prior")
    await tick(0.5, speaking=True)
    _words(session, "Read this line")
    await tick(12)
    assert not session._connection.sent and not frames and not gateway.calls


async def test_one_hint_per_speech_phase_and_a_hard_call_budget(call, tick):
    session, frames, gateway = call
    await tick(1)
    for i in range(6):
        await tick(0.4, speaking=True)
        text = "Read" + " line another" * i
        _words(session, text)
        _words(session, text + " line")
        await tick(15)
        assert len(session._connection.sent) == min(i + 1, 3)
        assert len(frames) == min(i + 1, 3)
    assert not gateway.calls


@pytest.mark.parametrize("with_bus", [False, True])
async def test_final_writes_controls_and_legacy_transcripts_stay_serialized(with_bus):
    bus = EventBus() if with_bus else None
    frames = []
    blocked, release = asyncio.Event(), asyncio.Event()
    busy = False

    async def write(frame):
        nonlocal busy
        assert not busy
        busy = True
        try:
            if frame.get("is_final"):
                blocked.set()
                await release.wait()
            frames.append(frame)
        finally:
            busy = False

    output = BrowserOutputControl(bus=bus, pipeline=None, send_json=write, send_binary=write)
    await output.start()
    partial = {"type": "transcript", "event_id": "id", "role": "assistant", "is_final": False}
    await output.send_json(partial)  # No browser audio negotiation yet.
    assert frames[-1] == partial
    await output.send_json({"type": "audio_ready", "output_transport": "timed_pcm",
                            "webrtc_answer_sdp": SDP})
    await output.send_json(partial)
    await output.send_json({"type": "audio_ready", "output_transport": "timed_pcm",
                            "reuse_webrtc": True})
    await output.send_json(partial)
    assert frames.count(partial) == (1 if with_bus else 3)
    for frame in ({"type": "transcript"}, {**partial, "fragment": "a"},
                  {"type": "speech_timing"}):
        await output.send_json(frame)
        assert frames[-1] == frame
    last = {**partial, "is_final": True, "text": "Final."}
    final = asyncio.create_task(output.send_json(last))
    await asyncio.wait_for(blocked.wait(), 2)
    clear = asyncio.create_task(output.send_json({"type": "audio_clear"}))
    await asyncio.sleep(0)
    assert not clear.done()
    release.set()
    await asyncio.gather(final, clear)
    assert frames[-2:] == [last, {"type": "audio_clear"}]
    if bus:
        await bus.publish(VoiceSpeakerMuteChanged(muted=True, revision=1))
        assert frames[-1]["type"] == "output_state" and frames[-1]["muted"]
    output.close()
