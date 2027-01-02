"""Dictation feedback must not wait behind disk work or change speech buffering."""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from dodaios.audio import player as audio
from dodaios.audio.chime import CHIME_SAMPLE_RATE, DICTATION_START_PCM, DICTATION_STOP_PCM
from dodaios.speech.pipeline import SpeechPipeline


def _device(monkeypatch, *, reject_fast=False):
    """The real player and stream lifecycle with a controlled PortAudio endpoint."""
    owner = threading.get_ident()
    calls = []
    writes = []

    class Stream:
        def __init__(self, *, latency, **_kwargs):
            calls.append(latency)
            self.latency = latency
            if reject_fast and latency < 0.1:
                raise audio._PortAudioError("Unsupported short buffer")

        def start(self):
            pass

        def stop(self):
            pass

        def close(self):
            pass

    def query(*args):
        assert threading.get_ident() != owner
        return {"default_samplerate": 24_000, "max_output_channels": 2}

    monkeypatch.setattr(audio, "sd", SimpleNamespace(OutputStream=Stream, query_devices=query))
    player = audio.AudioPlayer.__new__(audio.AudioPlayer)
    player._device = 1
    player._sample_rate = CHIME_SAMPLE_RATE
    player._device_logged = False
    player._play_lock = None
    player._active_stream = None
    player._active_source_rate = None
    player._active_device_rate = None
    player._device_rate_cache = {}
    player._bus = None
    player._output_buffer_s = 0.4

    def write(stream, samples, rate, _device_rate, **kwargs):
        writes.append((rate, len(samples), stream.latency, threading.get_ident()))

    monkeypatch.setattr(player, "_write_samples", write)
    return player, calls, writes


@pytest.mark.asyncio
async def test_dictation_tones_survive_shared_pool_contention_and_keep_the_speech_buffer(
    monkeypatch,
):
    player, calls, writes = _device(monkeypatch)
    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._player = player
    pipe._config = SimpleNamespace(ui=SimpleNamespace(sound_effects=True))
    pipe._dictation_cfg = SimpleNamespace(sound=True)
    loop = asyncio.get_running_loop()
    release = threading.Event()
    entered = asyncio.Event()
    original = loop.run_in_executor

    def occupy():
        loop.call_soon_threadsafe(entered.set)
        release.wait(5)

    with ThreadPoolExecutor(max_workers=1) as pool:
        # Saturate just this loop's default submission path. No global pool change.
        monkeypatch.setattr(
            loop, "run_in_executor", lambda ex, fn, *a: original(ex or pool, fn, *a)
        )
        busy = loop.run_in_executor(None, occupy)
        try:
            await asyncio.wait_for(entered.wait(), 2)
            for kind in ("start", "stop"):
                pipe._dictation_cue(kind)
                await asyncio.wait_for(asyncio.gather(*pipe._dictation_cue_tasks), 2)
            assert not busy.done()
            assert calls == [0.04, 0.04]
            assert [size for _, size, _, _ in writes] == [
                len(blob) // 2 + int(CHIME_SAMPLE_RATE * (0.04 + 0.05))
                for blob in (DICTATION_START_PCM, DICTATION_STOP_PCM)
            ]
            assert all(tid != threading.get_ident() for _, _, _, tid in writes)
        finally:
            release.set()
            await busy
        await player.play_pcm(DICTATION_START_PCM)
        assert calls[-1] == 0.4


@pytest.mark.asyncio
async def test_short_buffer_refusal_falls_back_without_playing_twice(monkeypatch):
    player, calls, writes = _device(monkeypatch, reject_fast=True)
    await player.play_dictation_cue(DICTATION_START_PCM, sample_rate=CHIME_SAMPLE_RATE)
    assert calls == [0.04, 0.4]
    assert len(writes) == 1
    assert player._active_stream is None


@pytest.mark.asyncio
async def test_disabled_sound_never_opens_a_cue_stream(monkeypatch):
    player, calls, writes = _device(monkeypatch)
    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._player = player
    pipe._config = SimpleNamespace(ui=SimpleNamespace(sound_effects=False))
    await pipe._play_earcon(DICTATION_START_PCM, dictation_at=time.perf_counter())
    assert calls == writes == []


@pytest.mark.asyncio
async def test_release_supersedes_a_start_queued_behind_the_speaker_lock(monkeypatch):
    player, calls, writes = _device(monkeypatch)
    async with player._get_play_lock():
        first = asyncio.create_task(
            player.play_dictation_cue(DICTATION_START_PCM, sample_rate=24_000)
        )
        await asyncio.sleep(0)
        second = asyncio.create_task(
            player.play_dictation_cue(DICTATION_STOP_PCM, sample_rate=24_000)
        )
        await asyncio.sleep(0)
    await asyncio.gather(first, second)
    assert calls == [0.04]
    assert len(writes) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("delay_in_open", [False, True])
async def test_an_expired_confirmation_never_sounds(monkeypatch, delay_in_open):
    player, calls, writes = _device(monkeypatch)
    clock = [10.0]
    monkeypatch.setattr(audio, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    original = player._open_output_stream

    def open_slowly(*args, **kwargs):
        clock[0] += 3
        return original(*args, **kwargs)

    monkeypatch.setattr(player, "_open_output_stream", open_slowly)
    async with player._get_play_lock():
        task = asyncio.create_task(
            player.play_dictation_cue(DICTATION_START_PCM, sample_rate=24_000)
        )
        await asyncio.sleep(0)
        if not delay_in_open:
            clock[0] += 3
    await task
    assert len(calls) == int(delay_in_open)
    assert not writes
    assert player._active_stream is None


@pytest.mark.asyncio
@pytest.mark.parametrize("old", [False, True])
async def test_key_up_before_the_cue_task_runs_suppresses_late_tones(monkeypatch, old):
    player, calls, writes = _device(monkeypatch)
    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._player = player
    pipe._config = SimpleNamespace(ui=SimpleNamespace(sound_effects=True))
    pipe._dictation_cfg = SimpleNamespace(sound=True)
    pipe._dictation_pressed_ns = time.time_ns() - 3_000_000_000
    pipe._dictation_cue("start")
    pipe._dictation_stopped_ns = time.time_ns() - (2_000_000_000 if old else 0)
    pipe._note_recording_end("stop", 1.0, discarded=False)
    await asyncio.gather(*pipe._dictation_cue_tasks)
    assert len(calls) == len(writes) == int(not old)
    if not old:
        assert writes[0][1] == len(DICTATION_STOP_PCM) // 2 + int(CHIME_SAMPLE_RATE * 0.09)
