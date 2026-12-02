"""A spoken marker preserves timing metadata from either Live wire."""

import asyncio
import base64
import json
from types import SimpleNamespace

import pytest

from dodaios.core.live_config import LiveConfig
from dodaios.live.session import LiveVoiceSession
from dodaios.live.subscription import SubscriptionLiveVoiceSession
from dodaios.plugins.realtime.openai_live import OpenAILiveConnection, OpenAILiveProvider
from dodaios.plugins.realtime.openai_subscription_live import OpenAISubscriptionLiveConnection
from tests.fakes.fake_subscription_live_wire import (
    SDP,
    FakeSubscriptionLiveWire,
    FakeSubscriptionSocket,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [LiveVoiceSession, SubscriptionLiveVoiceSession])
@pytest.mark.parametrize("case", ["incoming", "delayed", "overlap"])
async def test_spoken_marker_records_only_timings(kind, case, monkeypatch, tmp_path):
    import dodaios.live.playback_marker as marker

    now = [100.0]
    monkeypatch.setattr(marker, "clock", lambda: now[0])
    monkeypatch.setattr(marker, "user_data_dir", lambda: tmp_path)
    browser_requests = asyncio.Queue()
    audio_forwarded = asyncio.Queue()

    async def send(frame):
        if frame["type"] == "playback_marker_request":
            browser_requests.put_nowait(frame)
        if frame["type"] == "audio_timed":
            audio_forwarded.put_nowait(True)

    wire = asyncio.Queue()

    class PacedSocket(FakeSubscriptionSocket):
        async def recv(self):
            self.events.append(await wire.get())
            return await super().recv()

    subscription = kind is SubscriptionLiveVoiceSession
    provider = (
        FakeSubscriptionLiveWire().provider()
        if subscription
        else OpenAILiveProvider(api_key="private-token")
    )
    conn = OpenAISubscriptionLiveConnection if subscription else OpenAILiveConnection
    session = kind(
        session_id="secret-session",
        providers=[provider],
        send_json=send,
        send_binary=send,
        config=SimpleNamespace(
            live=LiveConfig(configured=True), brain=SimpleNamespace(reply_language="en")
        ),
    )
    session._connection = conn(PacedSocket(), session_id="secret-session", answer_sdp=SDP)
    session._tools = SimpleNamespace(
        user_text="", revision=0, note_user_caption=lambda *_: None, accept_new_input=lambda: None
    )
    session._ledger = SimpleNamespace(append=lambda _: True, transcript_snapshot=lambda _: None)
    wire_audio = base64.b64encode(b"private-data" * 80).decode()

    def raw_audio(start):
        return {
            "type": "session.output_audio.delta",
            "start_ms": start,
            "end_ms": start + 20,
            "delta": wire_audio,
        }

    command = "Markier die Stelle."
    if kind is SubscriptionLiveVoiceSession:
        utterance = [
            {
                "type": "turn.done",
                "turn": {
                    "id": "secret-turn",
                    "role": "user",
                    "transcript": command,
                    "start_ms": 40,
                    "end_ms": 60,
                },
            }
        ]
    else:
        utterance = [
            {
                "type": "session.input_transcript.delta",
                "event_id": str(i),
                "start_ms": 40 + i,
                "end_ms": 41 + i,
                "delta": word,
            }
            for i, word in enumerate(["Markier ", "die ", "Stelle."])
        ]
    pump = asyncio.create_task(session._pump())
    try:
        for i in range(2):
            if i:
                now[0] += 1.020 if case == "incoming" else 0.020
            wire.put_nowait(raw_audio(i * 20))
            await asyncio.wait_for(audio_forwarded.get(), 3)
        now[0] = 102
        for word_event in utterance:
            wire.put_nowait(word_event)
        request = await asyncio.wait_for(browser_requests.get(), 3)
        # A busy/disconnected device may take time to reply to the marker.
        # The next packet must be playable while that reply is outstanding.
        wire.put_nowait(raw_audio(40))
        await asyncio.wait_for(audio_forwarded.get(), 1)
        second = -980 if case == "incoming" else -1980
        start = {"incoming": -950, "delayed": -750, "overlap": -1960}[case]
        await session.handle_control(
            {
                "type": "playback_marker_snapshot",
                "token": request["token"],
                "arrivals": [[1, -2000, 20], [2, second, 20]],
                "playback": [[1, -1970, -1950], [2, start, start + 20]],
                "transcript": command,
                "credential": "private-token",
                "audio": wire_audio,
            }
        )
        await asyncio.wait_for(asyncio.gather(*session._playback_marker.jobs), 3)
        files = list(tmp_path.rglob("*.json"))
        assert len(files) == 1
        data = json.loads(files[0].read_text(encoding="utf-8"))
        assert set(data) == {"version", "window_ms", "wire_arrivals", "device", "timing_ms"}
        assert set(data["device"]) == {"arrivals", "playback"}
        assert len(data["wire_arrivals"]) == 2  # frozen before the third packet
        metrics = data["timing_ms"]
        assert metrics["wire_gap"] == (1000 if case == "incoming" else 0)
        assert (
            metrics["max_playout_delay"] == {"incoming": 30, "delayed": 1230, "overlap": 30}[case]
        )
        assert metrics["playout_overlap"] == (10 if case == "overlap" else 0)
        for private in (command, wire_audio, "secret-session", "secret-turn", "private-token"):
            assert private not in files[0].read_text(encoding="utf-8")
    finally:
        pump.cancel()
        await asyncio.gather(pump, return_exceptions=True)


@pytest.mark.asyncio
async def test_wire_only_marker_survives_disconnect_and_enforces_both_bounds(tmp_path, monkeypatch):
    from dodaios.live import playback_marker as module

    now = [0.0]
    monkeypatch.setattr(module, "clock", lambda: now[0])
    monkeypatch.setattr(module, "user_data_dir", lambda: tmp_path)

    async def disconnected(_frame):
        raise ConnectionError

    marker = module.PlaybackMarker(disconnected)
    packet = {"type": "session.output_audio.delta", "delta": "AAAA"}
    for _ in range(module.MAX_ROWS + 10):
        marker.observe(packet)
    assert len(marker.wire) == module.MAX_ROWS
    now[0] = 16.0
    marker.observe(packet)
    marker.observe({"type": "session.output_transcript.done", "transcript": "Mark this spot"})
    assert not marker.jobs
    final = {
        "type": "session.input_transcript.done",
        "event_id": "one",
        "transcript": "Mark this spot.",
    }
    marker.observe(final)
    marker.observe(final)
    await asyncio.gather(*marker.jobs)
    records = list(tmp_path.rglob("*.json"))
    assert len(records) == 1
    data = json.loads(records[0].read_text(encoding="utf-8"))
    assert data["wire_arrivals"] == [[0, 0]]
    assert data["device"] is None
    assert all(value is None for value in data["timing_ms"].values())
