"""Production receive loop with synthetic speech, backpressure and receipt faults."""

import asyncio
import time
from types import SimpleNamespace

import pytest

from dodaios.core.events import AudioOutFirst, VoiceTranscriptUpdated
from dodaios.core.live_config import LiveConfig
from dodaios.core.protocols import ToolResult
from dodaios.live.state import LiveLedger
from dodaios.live.subscription import SubscriptionLiveVoiceSession
from dodaios.live.tools import LiveTools
from tests.fakes.fake_subscription_session import SubscriptionEvents, subscription_provider


@pytest.fixture
def call():
    provider = subscription_provider()
    provider.source_timed_audio = True
    frames = []
    wire = asyncio.Queue()

    async def send(frame):
        frames.append(frame)

    session = SubscriptionLiveVoiceSession(
        session_id="test", providers=[provider], bus=SubscriptionEvents(),
        config=SimpleNamespace(
            live=LiveConfig(configured=True), brain=SimpleNamespace(reply_language="en"),
        ),
        send_json=send, send_binary=send,
    )
    session._ledger = LiveLedger(":memory:")
    session._tools = SimpleNamespace(user_text="")
    session._connection = SimpleNamespace(receive=wire.get, answer_sdp="audio")
    yield session, frames, wire
    session._clear_media_levels()
    session._ledger.close()


def caption(i, text, delta, *, segment="reply", final=False):
    return {
        "type": "session.output_transcript.done" if final else "session.output_transcript.delta",
        "event_id": f"e{i}", "segment_id": segment, "transcript": text,
        "delta": delta, "snapshot": True, "is_final": final,
        "timestamp_source": "source_audio", "fragment_start_ms": i * 200,
        "fragment_end_ms": (i + 1) * 200, "start_ms": 0, "end_ms": (i + 1) * 200,
    }


def pcm(i):
    return {
        "type": "session.output_audio.delta", "delta": "AQABAA==",
        "start_ms": i * 200, "end_ms": (i + 1) * 200,
    }


async def test_backlog_keeps_audio_and_every_word_cue_while_the_screen_is_busy(call):
    session, frames, wire = call
    blocked, release, sent, finished = (asyncio.Event() for _ in range(4))

    class SlowScreen(SubscriptionEvents):
        async def publish(self, event):
            await super().publish(event)
            if isinstance(event, VoiceTranscriptUpdated) and not blocked.is_set():
                blocked.set()
                await release.wait()

    async def send(frame):
        frames.append(frame)
        if frame["type"] == "audio_timed" and frame["start_ms"] == 79 * 200:
            sent.set()
        if frame.get("is_final"):
            finished.set()

    session._send_json = send
    session._bus = SlowScreen()
    task = asyncio.create_task(session._pump())
    try:
        text = "One"
        wire.put_nowait(caption(0, text, text))
        await asyncio.wait_for(blocked.wait(), 4)
        wire.put_nowait(pcm(0))
        for i in range(1, 80):
            delta = " \U0001f34e" if i == 5 else f" word{i}"
            text += delta
            wire.put_nowait(caption(i, text, delta))
            wire.put_nowait(pcm(i))
        wire.put_nowait(caption(80, text + ".", "", final=True))
        await asyncio.wait_for(sent.wait(), 1)
        assert not finished.is_set()
        release.set()
        await asyncio.wait_for(finished.wait(), 4)
        assert [f["start_ms"] for f in frames if f["type"] == "audio_timed"] == [
            200 * i for i in range(80)
        ]
        cues = [f for f in frames if f["type"] == "speech_timing"]
        assert [(f["start_ms"], f["end_ms"]) for f in cues] == [
            (i * 200, (i + 1) * 200) for i in range(80)
        ]
        assert all(a["char_end"] == b["char_start"] for a, b in zip(cues, cues[1:], strict=False))
        assert cues[-1]["char_end"] == len(text.encode("utf-16-le")) // 2
        assert session._ledger.transcript("test")[0]["delta"] == text + "."
        assert session._bus.events[-1].text == text + "."
        assert len(session._bus.events) < 10
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("output", [None, {}, {"verified": True}, {"verified": False}])
def test_failure_cannot_be_a_verified_result(output):
    result = LiveTools._result(ToolResult(False, output, "unavailable"))
    assert result["success"] is False
    assert result["verified"] is False


@pytest.mark.parametrize("verified", [True, False])
def test_success_preserves_provider_verification(verified):
    assert LiveTools._result(ToolResult(True, {"verified": verified}))["verified"] is verified


async def test_playback_edge_precedes_slow_observer_and_does_not_expire_mid_dispatch(call):
    session, frames, _ = call
    reached, release = asyncio.Event(), asyncio.Event()

    class SlowPhase(SubscriptionEvents):
        async def publish(self, event):
            if not reached.is_set():
                reached.set()
                await release.wait()
            await super().publish(event)

    session._bus = SlowPhase()
    session._media_received = True
    loop = asyncio.get_running_loop()
    session._media_timeout = loop.call_later(0.1, session._expire_media_levels)
    task = asyncio.create_task(session.handle_control({"type": "playback_state", "active": True}))
    try:
        await asyncio.wait_for(reached.wait(), 2)
        await asyncio.sleep(0.15)
        assert session.playback_active
        before_release = time.time_ns()
        release.set()
        await task
        first, = [e for e in session._bus.events if isinstance(e, AudioOutFirst)]
        assert first.timestamp_ns < before_release
        assert not any(f["type"] == "listening" for f in frames)
        assert session._media_timeout is not None
        assert not session._media_timeout.cancelled()
    finally:
        release.set()
        await task


async def test_queued_filler_cannot_confirm_a_later_report(call):
    session, frames, wire = call
    first, release, queued, finished = (asyncio.Event() for _ in range(4))

    class SlowScreen(SubscriptionEvents):
        async def publish(self, event):
            if isinstance(event, VoiceTranscriptUpdated) and not first.is_set():
                first.set()
                await release.wait()

    async def send(frame):
        frames.append(frame)
        if frame["type"] == "audio_timed":
            queued.set()
        if frame.get("is_final"):
            finished.set()

    session._send_json = send
    session._bus = SlowScreen()
    task = asyncio.create_task(session._pump())
    try:
        wire.put_nowait(caption(0, "One", "One", segment="first"))
        await asyncio.wait_for(first.wait(), 3)
        wire.put_nowait(caption(1, "Checking", "Checking", segment="older"))
        wire.put_nowait(pcm(1))
        await asyncio.wait_for(queued.wait(), 3)
        session._report_sent()
        session._subscription_report_excluded_segments = set(session._assistant_caption_segments)
        session._subscription_report_submitted = True
        wire.put_nowait(caption(2, "Checking.", "", segment="older", final=True))
        release.set()
        await asyncio.wait_for(finished.wait(), 3)
        assert session.report_pending
        assert session.take_report_outcome() == ""
        finished.clear()
        wire.put_nowait(caption(3, "Ready.", "", segment="new", final=True))
        await asyncio.wait_for(finished.wait(), 3)
        assert session.take_report_outcome() == "completed"
    finally:
        session._cancel_report_timeout()
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_clear_during_grouped_cues_stops_old_epoch_immediately(call):
    session, frames, _ = call
    store = session._output_snapshots
    first = store.offer(caption(0, "First", "First"), 0)
    assert store.offer(caption(1, "First then", " then"), 0) is None
    assert store.offer(caption(2, "First then last", " last"), 0) is None

    async def send(frame):
        frames.append(frame)
        if frame["type"] == "speech_timing":
            await session._clear_playback()

    session._send_json = send
    await session._event(first, caption_epoch=0)
    assert [f["type"] for f in frames] == ["transcript", "speech_timing", "audio_clear"]
    assert session._ledger.transcript("test")[0]["delta"] == "First then last"
    assert store.offer(caption(3, "First then last again", " again"), 1) is not None


@pytest.mark.parametrize("separator", [
    {"type": "output_audio_buffer.cleared"},
    {"type": "session.input_transcript.delta"},
    {"type": "session.delegation.created"},
    {"type": "session.output_transcript.done"},
    {"type": "session.closed"},
])
def test_control_boundaries_keep_snapshots_separate(call, separator):
    session, _, _ = call
    store = session._output_snapshots
    first = store.offer(caption(0, "First", "First"), 0)
    assert store.offer(separator, 0) is separator
    assert store.offer(caption(1, "First now", " now"), 0) is not None
    assert first["transcript"] == "First"


def test_rewrites_new_segments_and_in_flight_snapshots_are_never_combined(call):
    session, _, _ = call
    store = session._output_snapshots
    first = store.offer(caption(0, "First", "First"), 0)
    second = store.offer(caption(1, "Changed", "ged"), 0)
    assert first["transcript"] == "First"
    assert second is not None
    store.claim(second)
    assert store.offer(caption(2, "Changed now", " now"), 0) is not None
    assert store.offer(caption(3, "Changed now too", " too", segment="other"), 0) is not None
    assert store.offer(caption(4, "Changed now too!", "!", segment="other"), 1) is not None
