"""Regression cases for continuous voice media and desktop slot ownership."""

import asyncio
import threading
from types import SimpleNamespace

import pytest

from dodaios.core.live_config import LiveConfig
from dodaios.live import runtime
from dodaios.live.playback import AudioArrivalTiming
from dodaios.live.session import LiveVoiceSession
from dodaios.live.state import LiveLedger
from dodaios.live.subscription import SubscriptionLiveVoiceSession
from dodaios.live.tools import LiveTools
from tests.fakes.fake_subscription_session import SubscriptionGateway, subscription_provider


def make_call(kind, send):
    provider = subscription_provider()
    provider.source_timed_audio = True
    return kind(
        session_id="shared-desktop-id",
        providers=[provider],
        config=SimpleNamespace(
            live=LiveConfig(configured=True), brain=SimpleNamespace(reply_language="en")
        ),
        send_json=send,
        send_binary=send,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [LiveVoiceSession, SubscriptionLiveVoiceSession])
async def test_rejected_window_cannot_release_the_speaking_window(kind):
    async def send(_frame):
        pass

    owner, rejected = (make_call(kind, send) for _ in range(2))
    runtime.claim(owner)
    try:
        await rejected.end(reason="error")
        assert runtime.owns_microphone()
        runtime.register(owner)
        rejected = make_call(kind, send)
        with pytest.raises(RuntimeError, match="already active"):
            runtime.claim(rejected)
        await rejected.end(reason="error")
        assert runtime.active() == (owner,)
        with pytest.raises(RuntimeError, match="already active"):
            runtime.claim(rejected)
    finally:
        runtime.unregister(owner.session_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [LiveVoiceSession, SubscriptionLiveVoiceSession])
async def test_audio_crosses_blocked_caption_write_in_wire_order(kind, tmp_path):
    reached = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    frames = []
    resumed = asyncio.Event()
    caption_sent = asyncio.Event()

    class Ledger(LiveLedger):
        def wait_for_disk(self):
            loop.call_soon_threadsafe(reached.set)
            assert release.wait(10)

        def append(self, fragment):
            self.wait_for_disk()
            return super().append(fragment)

        def transcript_snapshot(self, fragment):
            self.wait_for_disk()
            return super().transcript_snapshot(fragment)

    async def send(frame):
        frames.append(frame)
        if frame["type"] == "audio_timed" and frame["start_ms"] == 40:
            resumed.set()
        if frame["type"] == "transcript":
            caption_sent.set()

    session = make_call(kind, send)
    session._ledger = Ledger(tmp_path / "voice.sqlite3")
    session._tools = SimpleNamespace(user_text="")
    wire = asyncio.Queue()
    session._connection = SimpleNamespace(receive=wire.get, answer_sdp="answer")

    def audio(start):
        return {
            "type": "session.output_audio.delta",
            "delta": "AAAAAA==",
            "start_ms": start,
            "end_ms": start + 20,
        }

    wire.put_nowait(audio(0))
    wire.put_nowait(
        {
            "type": "session.output_transcript.delta",
            "delta": "word",
            "snapshot": True,
            "timestamp_source": "source_audio",
            "fragment_start_ms": 0,
            "fragment_end_ms": 20,
            "transcript": "word",
            "event_id": "one",
            "start_ms": 0,
            "end_ms": 20,
        }
    )
    pump = asyncio.create_task(session._pump())
    try:
        await asyncio.wait_for(reached.wait(), 5)
        wire.put_nowait(audio(20))  # Contiguous speech while persistence is blocked.
        wire.put_nowait({"type": "output_audio_buffer.cleared"})
        wire.put_nowait(audio(0))  # Reflection from the cancelled epoch.
        wire.put_nowait(audio(40))
        await asyncio.wait_for(resumed.wait(), 5)
        assert not caption_sent.is_set()
        assert [(f["type"], f["epoch"]) for f in frames] == [
            ("audio_timed", 0),
            ("audio_timed", 0),
            ("audio_clear", 1),
            ("audio_timed", 1),
        ]
        release.set()
        await asyncio.wait_for(caption_sent.wait(), 5)
        assert not any(f["type"] == "speech_timing" for f in frames)
    finally:
        release.set()
        pump.cancel()
        await asyncio.gather(pump, return_exceptions=True)
        session._ledger.close()


@pytest.mark.parametrize(
    ("read_at", "expected"),
    [
        (10.02, "awaiting transport 1000 ms, local handling 0 ms"),
        (11.02, "awaiting transport 0 ms, local handling 1000 ms"),
    ],
)
def test_contiguous_frame_diagnostic_measures_wait_without_logging_content(
    caplog, read_at, expected
):
    flow = AudioArrivalTiming()

    def frame(start):
        return {
            "type": "session.output_audio.delta",
            "start_ms": start,
            "end_ms": start + 20,
            "delta": "private-content",
        }

    with caplog.at_level("INFO"):
        flow.observe(frame(0), 10, 10.02)
        flow.observe(frame(20), read_at, 11.02)
        flow.observe(frame(5000), 11.02, 16.02)
    assert expected in caplog.text
    assert "private-content" not in caplog.text
    assert caplog.text.count("Live audio arrival gap") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [LiveVoiceSession, SubscriptionLiveVoiceSession])
async def test_input_backlog_preserves_audio_interrupts_and_request_order(kind, monkeypatch):
    """Block the real caption path while the next speaker packets arrive."""
    blocked, release, played, boundary = (asyncio.Event() for _ in range(4))
    frames = []
    wire = asyncio.Queue()
    snapshots = kind is SubscriptionLiveVoiceSession
    if not snapshots:
        # The desktop prewarmed the previous adapter before the new pump arrived.
        monkeypatch.delattr(LiveVoiceSession, "input_snapshots")
        monkeypatch.delattr(LiveVoiceSession, "_observe_wire_event")

    class SlowObserver:
        async def publish(self, event):
            blocked.set()
            await release.wait()

    async def send(frame):
        frames.append(frame)
        if frame["type"] == "audio_timed" and frame["start_ms"] == 200:
            played.set()

    class Call(kind):
        async def _event(self, event, **kwargs):
            if event["type"] == "test.boundary":
                boundary.set()
                return
            await super()._event(event, **kwargs)

    session = make_call(Call, send)
    session._ledger = LiveLedger(":memory:")
    session._bus = SlowObserver()
    session._tools = LiveTools(SubscriptionGateway(), session._ledger, session.session_id,
                               language="en", backend_model="test")
    session._connection = SimpleNamespace(receive=wire.get, answer_sdp="answer")

    def caption(i, text, *, final=False):
        wire.put_nowait({
            "type": "session.input_transcript." + ("done" if final else "delta"),
            "segment_id": "input", "event_id": str(i), "is_final": final,
            "delta": text, "transcript": text, "snapshot": snapshots,
            "start_ms": 0, "end_ms": i * 10,
        })

    def audio(start):
        wire.put_nowait({
            "type": "session.output_audio.delta", "delta": "AQABAA==",
            "start_ms": start, "end_ms": start + 20,
        })

    pump = asyncio.create_task(session._pump())
    try:
        caption(1, "read")
        await asyncio.wait_for(blocked.wait(), 5)
        if snapshots:
            # More than the queue capacity. Only growing snapshots can collapse.
            for i in range(2, 172):
                caption(i, "read" + " a" * i)
            caption(172, "check" + " a" * 171)
        else:
            caption(2, " it")
            caption(3, " all")
        audio(100)
        wire.put_nowait({"type": "output_audio_buffer.cleared"})
        audio(100)
        audio(200)
        final = "Check" + " a" * 171 + "." if snapshots else "Read it all."
        caption(173, final, final=True)
        wire.put_nowait({"type": "test.boundary"})
        await asyncio.wait_for(played.wait(), 2)
        assert not boundary.is_set()
        assert [(frame["type"], frame["epoch"]) for frame in frames] == [
            ("audio_timed", 0), ("audio_clear", 1), ("audio_timed", 1),
        ]
        release.set()
        await asyncio.wait_for(boundary.wait(), 5)
        texts = [f["text"] for f in frames if f["type"] == "transcript"]
        expected = (["read" + " a" * 171, "check" + " a" * 171] if snapshots
                    else ["read it", "read it all"])
        assert texts == ["read", *expected, final]
        assert session._tools.user_text == final
        assert session._ledger.transcript(session.session_id)[-1]["delta"] == final
    finally:
        release.set()
        pump.cancel()
        await asyncio.gather(pump, return_exceptions=True)
        session._ledger.close()
