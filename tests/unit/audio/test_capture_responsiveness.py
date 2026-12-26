"""A busy desktop executor must neither delay nor perform microphone work."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from anyio.to_thread import current_default_thread_limiter

from dodaios.audio import capture


@pytest.mark.asyncio
async def test_device_open_and_close_finish_while_desktop_workers_are_busy(monkeypatch):
    loop = asyncio.get_running_loop()
    loop_thread = threading.get_ident()
    busy = asyncio.Event()
    release = threading.Event()
    calls = []
    queries = []
    fallback_probes = []

    def occupy():
        loop.call_soon_threadsafe(busy.set)
        release.wait(5)

    def query(device):
        queries.append((threading.get_ident(), device))
        return {"name": "Test input"}

    def resolve(*_args):
        calls.append(("resolve", threading.get_ident()))
        return 2

    class Stream:
        def __init__(self, *, device, **kwargs):
            self.device = device

        def start(self):
            calls.append(("open", threading.get_ident()))

        def abort(self):
            calls.append(("abort", threading.get_ident()))

        def close(self):
            calls.append(("close", threading.get_ident()))

    monkeypatch.setattr(capture, "sd", SimpleNamespace(InputStream=Stream, query_devices=query))
    monkeypatch.setattr(capture, "_resolve_input_device", resolve)
    monkeypatch.setattr(
        capture, "_fallback_input_devices", lambda n: fallback_probes.append(n) or []
    )
    monkeypatch.setattr(capture, "_RESOLVE_CACHE", {})
    with ThreadPoolExecutor(max_workers=1) as pool, monkeypatch.context() as patch:
        patch.setattr(loop, "_default_executor", pool)
        blocked = loop.run_in_executor(None, occupy)
        try:
            await asyncio.wait_for(busy.wait(), 1)
            mic = capture.MicrophoneCapture(
                device="auto-headset", access_gate=lambda: True, resolve_on_open=True
            )
            assert calls == [] and queries == []
            limiter = current_default_thread_limiter()
            patch.setattr(limiter, "total_tokens", 1)
            async with asyncio.timeout(2), limiter, mic:
                assert mic._device == 2
            assert not blocked.done()
            assert [name for name, _ in calls] == ["resolve", "open", "abort", "close"]
            assert queries and all(worker != loop_thread for worker, _ in queries)
            assert all(worker != loop_thread for _, worker in calls)
            assert not fallback_probes
        finally:
            release.set()
            await blocked


@pytest.mark.asyncio
async def test_refused_capture_never_probes_an_audio_device(monkeypatch):
    probes = []
    monkeypatch.setattr(capture, "_resolve_input_device", lambda *_: probes.append("resolved"))
    mic = capture.MicrophoneCapture(
        device="test-input", access_gate=lambda: False, resolve_on_open=True
    )
    with pytest.raises(capture.MicrophoneAccessError):
        async with mic:
            pytest.fail("A denied microphone was opened")
    assert probes == []


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["resolution", "fallback"])
async def test_stalled_query_is_bounded_and_blocks_new_attempts_only_until_recovery(
    stage, monkeypatch
):
    probes = []
    release = threading.Event()
    entered = threading.Event()
    recovered = asyncio.Event()

    def report(event):
        assert isinstance(event, capture.MicrophoneRecovered)
        recovered.set()

    monkeypatch.setattr(capture, "_publish_in_background", report)

    def hold(*_args):
        probes.append(stage)
        entered.set()
        release.wait(5)
        return 2 if stage == "resolution" else []

    def refuse(**_kwargs):
        raise RuntimeError("The first device failed")

    monkeypatch.setattr(capture, "_UNANSWERED", capture._Unanswered())
    monkeypatch.setattr(capture, "_OPEN_TIMEOUT_S", 0.3)
    monkeypatch.setattr(capture, "_RESOLVE_CACHE", {})
    monkeypatch.setattr(capture, "_input_name_of", lambda _device: "Synthetic microphone")
    monkeypatch.setattr(capture, "sd", SimpleNamespace(InputStream=refuse))
    monkeypatch.setattr(
        capture, "_resolve_input_device", hold if stage == "resolution" else lambda *_: 2
    )
    monkeypatch.setattr(capture, "_fallback_input_devices", hold)
    mic = capture.MicrophoneCapture(
        device="auto-headset", access_gate=lambda: True, resolve_on_open=True
    )
    try:
        async with asyncio.timeout(2):
            with pytest.raises(capture.MicrophoneStuckError):
                await mic._try_open_stream()
            assert entered.is_set() and capture.stuck_microphone() is not None
            with pytest.raises(capture.MicrophoneStuckError):
                await mic._try_open_stream()
            assert probes == [stage]
    finally:
        release.set()
    await asyncio.wait_for(recovered.wait(), 2)
    assert capture.stuck_microphone() is None
