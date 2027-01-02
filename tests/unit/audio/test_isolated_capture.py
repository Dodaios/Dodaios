"""No PortAudio device is opened by these tests."""

import asyncio
import io
import sys
import threading
from types import SimpleNamespace

import pytest

from dodaios.audio import capture, capture_host
from dodaios.speech import pipeline


@pytest.mark.asyncio
async def test_isolated_capture_preserves_a_burst_longer_than_the_desktop_stall(monkeypatch):
    monkeypatch.setattr(
        capture_host, "_command", lambda: [sys.executable, "-u", "-m", "tests.fakes.capture_host"]
    )
    mic = capture.MicrophoneCapture(
        device=0,
        permission_feature="dictation",
        access_gate=lambda: True,
        max_queue_chunks=pipeline._DICTATION_CAPTURE_QUEUE_CHUNKS,
    )
    mic._loop = asyncio.get_running_loop()
    received = threading.Event()
    count = 0

    def sink(pcm, timestamp, lost):
        nonlocal count
        mic._accept_block(pcm, timestamp, lost)
        count += 1
        if count == 600:
            received.set()

    host = capture_host.CaptureHost(0, "", 16000, 512, 1, sink)
    assert host._process is None
    try:
        await asyncio.to_thread(host.start)
        proc = host._process
        assert proc is not None
        assert await asyncio.to_thread(received.wait, 5)
        await asyncio.sleep(0)
        assert mic.dropped_frames == mic.overflow_count == 0
        assert mic._queue.qsize() == 600
        chunks = [mic._queue.get_nowait() for _ in range(600)]
        assert [int.from_bytes(c.pcm[:2], "little") for c in chunks] == list(range(600))
        assert sum(len(c.pcm) for c in chunks) / 32000 == 19.2
        assert host.latency == 0.032
    finally:
        await asyncio.to_thread(host.close)
    assert proc.poll() is not None
    assert not host._reader.is_alive()
    host.close()


def test_parent_delay_does_not_change_capture_timestamps_or_loss_count():
    received = []
    host = capture_host.CaptureHost(0, "", 16000, 512, 1, lambda *args: received.append(args))
    pack = capture_host._HEADER.pack
    host._read(io.BytesIO(pack(0, 10000, 0) + pack(100, 2, 2) + b"ab" + pack(200, 0, 2) + b"cd"))
    assert received == [(b"ab", 100, 2), (b"cd", 200, 0)]


def test_device_change_refuses_to_open_a_different_microphone():
    source = SimpleNamespace(query_devices=lambda *_: {"name": "other"})
    with pytest.raises(OSError, match="device table changed"):
        capture_host._serve(source, io.BytesIO(b'{"name":"chosen","device":3}\n'), io.BytesIO())


@pytest.mark.parametrize("feature", ["wake_word", "dictation"])
@pytest.mark.parametrize("failed", [False, True])
def test_windows_uses_one_device_and_closes_failed_host_before_fallback(
    monkeypatch, feature, failed
):
    events = []

    class Native:
        def __init__(self, **options):
            assert options["device"] == 2
            events.append("native")

        def start(self):
            events.append("start")

        def close(self):
            events.append("close")

        def abort(self):
            events.append("abort")

    class Host(Native):
        def __init__(self, device, name, rate, block, channels, sink):
            assert (device, name, rate, block, channels) == (2, "fake", 16000, 512, 1)
            events.append("host")

        def start(self):
            if failed:
                raise OSError("unavailable")
            super().start()

    monkeypatch.setattr(capture, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(capture, "_NATIVE_INPUT", Native)
    monkeypatch.setattr(
        capture,
        "sd",
        SimpleNamespace(
            InputStream=Native, RawInputStream=Native, query_devices=lambda *_: {"name": "fake"}
        ),
    )
    monkeypatch.setattr(capture_host, "CaptureHost", Host)
    mic = capture.MicrophoneCapture(device=2, permission_feature=feature, access_gate=lambda: True)
    assert not events
    opened = mic._open_blocking(capture._NativeCall("fake"), 2, 16000, 512)
    assert mic._discard_stream(opened)
    assert events == ["host", *(["close", "native"] if failed else []), "start", "abort", "close"]
