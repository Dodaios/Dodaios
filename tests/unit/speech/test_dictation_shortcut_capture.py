"""A stalled desktop cannot consume a press, its audio and its release atomically."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from dodaios.core.protocols import AudioChunk
from dodaios.speech.pipeline_parts import shortcut_capture
from dodaios.trigger.hotkey import _TimedEdge
from tests.unit.speech.test_dictation_mic_handoff import _wake_pipeline

_WAVE = b"\x00\x10" * 512


def block(stamp):
    return AudioChunk(pcm=_WAVE, sample_rate=16_000, timestamp_ns=stamp)


@pytest.mark.usefixtures("granted_microphone")
@pytest.mark.parametrize("start,stop", [
    ("dictate_press", "dictate_release"),
    ("dictate_toggle", "dictate_toggle"),
    ("dictate", "dictate"),
])
async def test_both_edges_precede_the_owner_loop_and_only_the_gesture_is_read(
    monkeypatch, start, stop,
):
    pipe, mic, calls = _wake_pipeline(monkeypatch)
    monkeypatch.setattr(shortcut_capture, "sys", SimpleNamespace(platform="win32"))
    levels = []
    hints = []
    trigger = SimpleNamespace(edge_feedback=lambda edge, t: hints.append(edge))
    pipe._hotkey_trigger = trigger
    pipe.hotkey_meter = lambda stamp, value: levels.append(value)
    received = []
    wake = asyncio.create_task(pipe._run_parallel_wake())
    pressed = time.time_ns() - 3_000_000_000
    released = pressed + 2_560_000_000
    begin = _TimedEdge(start, pressed)
    end = _TimedEdge(stop, released)

    async def record():
        async with pipe._capture_dictation_input() as source:
            await pipe._drain_dictation(
                source, SimpleNamespace(feed=received.append),
                SimpleNamespace(add_chunk=lambda *a, **kw: None),
            )

    async def events():
        yield begin
        yield end

    monkeypatch.setattr(pipe, "_dictation_session", record)
    try:
        async with asyncio.timeout(5):
            await mic.entered.wait()
            # No owner loop turn until both physical edges and the final
            # callback. The usual half-second wake overlap cannot cover this.
            trigger.edge_feedback(begin, time.monotonic())
            mic.shortcut_frame(block(pressed - 1))
            for n in range(80):
                mic.shortcut_frame(block(pressed + 16_000_000 + n * 32_000_000))
            trigger.edge_feedback(end, time.monotonic())
            mic.shortcut_frame(block(released + 16_000_000))
            mic.shortcut_frame(block(released + 48_000_000))
            assert hints == [start, stop]
            assert len(levels) == 80 and min(levels) > 0
            await pipe._hotkey_loop(SimpleNamespace(events=events))
            assert pipe._dictation_task is not None, "the synthetic microphone must be accepted"
            await pipe._dictation_task
            await wake
            assert b"".join(received) == _WAVE * 80
            assert len(calls) == 1
            assert mic.shortcut_frame is None
    finally:
        wake.cancel()
        await asyncio.gather(wake, return_exceptions=True)


async def test_handoff_deduplicates_replayed_frames_and_keeps_following_live_blocks():
    from dodaios.speech.pipeline_parts.wake import _DictationHandoff

    tap = shortcut_capture.ShortcutCapture(lambda *_: None, lambda *_: None, lambda: True, 10)
    tap.edge(_TimedEdge("dictate_press", 1), time.monotonic())
    tap(block(32_000_001))

    async def stream():
        yield block(32_000_001)
        yield block(64_000_001)

    source = _DictationHandoff(
        SimpleNamespace(capture=SimpleNamespace(shortcut_frame=tap), stream=stream), 1
    )
    assert [frame.timestamp_ns async for frame in source.stream()] == [32_000_001, 64_000_001]
    tap.edge(_TimedEdge("dictate_release", 80_000_001), time.monotonic())
    assert source.shortcut_stop_ns == 80_000_001
    tap.close()
    assert not source.shortcut_stop_ns


def test_failed_ui_callback_cannot_interrupt_the_audio_reader():
    def offline(*_args):
        raise RuntimeError("bar host closed")

    tap = shortcut_capture.ShortcutCapture(lambda *_: None, offline, lambda: True, 10)
    tap.edge(_TimedEdge("dictate_press", 1), time.monotonic())
    tap(block(2))
    tap(block(3))
    assert tap.claim(1) == (block(2), block(3))


def test_unowned_expired_or_cancelled_press_cannot_supply_a_later_recording():
    enabled = False
    levels = []
    tap = shortcut_capture.ShortcutCapture(
        lambda *_: None, lambda *args: levels.append(args), lambda: enabled, 10
    )
    tap.edge(_TimedEdge("dictate_press", 1), time.monotonic())
    tap(block(2))
    assert not levels and tap.claim(1) == ()
    enabled = True
    tap.edge(_TimedEdge("dictate_press", 3), time.monotonic() - 30)
    tap(block(4))
    assert not levels and tap.claim(3) == ()
    tap.edge(_TimedEdge("dictate_press", 5), time.monotonic())
    tap(block(6))
    tap.edge(_TimedEdge("dictate_cancel", 7), time.monotonic())
    assert tap.claim(5) == ()
    tap.edge(_TimedEdge("dictate_press", 8), time.monotonic())
    tap(block(9))
    assert tap.claim(10) == ()
