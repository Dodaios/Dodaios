"""The production pipeline hands off a real local hit without transcribing."""

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from dodaios.core.protocols import AudioChunk
from dodaios.plugins.wake import dodaios_provider
from dodaios.plugins.wake.dodaios_provider import DodaiosWakeProvider
from dodaios.plugins.wake.playback_reference import PlaybackReference
from dodaios.speech import pipeline as pl
from dodaios.speech.wake_phrase import resolve_wake_plan
from tests.unit.plugins.wake.test_dodaios_provider import clip
from tests.unit.speech.test_session_start_capture import _ControlledMic, _FakeTTS


@pytest.fixture(autouse=True)
def quiet_output(monkeypatch):
    # Never open a real speaker monitor in a simulated microphone test.
    monkeypatch.setattr(PlaybackReference, "touch", lambda self: None)
    monkeypatch.setattr(dodaios_provider, "_output_active", lambda: False)


@pytest.mark.asyncio
async def test_local_hit_hands_the_session_a_single_capture(monkeypatch):
    mic = _ControlledMic([])
    monkeypatch.setattr(pl, "MicrophoneCapture", lambda **kwargs: mic)
    monkeypatch.setattr(pl, "_owns_ambient_duties", lambda: True)
    pipe = pl.SpeechPipeline(
        tts=_FakeTTS(), enable_wake=True, enable_local_whisper=False, wake_plan=resolve_wake_plan()
    )
    assert isinstance(pipe._wake, DodaiosWakeProvider)
    assert pipe._stt is None and pipe._utterance_stt is None
    assert pipe._wake._model is None
    hits = []

    async def record(keyword):
        hits.append(keyword)

    monkeypatch.setattr(pipe, "_emit_wake", record)
    task = asyncio.create_task(pipe._run_parallel_wake())
    try:
        await asyncio.wait_for(mic.entered.wait(), timeout=2)
        samples = np.concatenate((clip("close"), clip("target")))
        for i in range(0, len(samples), 8000):
            await mic.frames.put(
                AudioChunk(
                    pcm=samples[i : i + 8000].tobytes(), sample_rate=16000, timestamp_ns=i * 62500
                )
            )
        await asyncio.wait_for(pipe._call_event.wait(), timeout=5)
        assert hits == ["Dodaios"]
        assert mic.open_count == 1
        assert pipe._wake_handoff_ready.is_set()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert mic.closed


@pytest.mark.asyncio
async def test_own_playback_and_device_tail_cannot_wake_but_next_word_can(monkeypatch):
    mic = _ControlledMic([])
    monkeypatch.setattr(pl, "MicrophoneCapture", lambda **kwargs: mic)
    monkeypatch.setattr(pl, "_owns_ambient_duties", lambda: True)
    pipe = pl.SpeechPipeline(tts=_FakeTTS(), enable_wake=True, enable_local_whisper=False)
    now = 10.0
    monkeypatch.setattr(pl, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(pl.level_tap, "playback_active", lambda: now == 10.0)
    word = AudioChunk(pcm=clip("target").tobytes(), sample_rate=16000, timestamp_ns=0)
    scores = pipe._wake.stream()
    task = asyncio.create_task(pipe._run_parallel_wake())
    try:
        await asyncio.wait_for(mic.entered.wait(), timeout=2)
        for timestamp in (10.0, 10.4):
            now = timestamp
            await mic.frames.put(word)
            # Wait for the real detector to drain the block before advancing time.
            assert await asyncio.wait_for(anext(scores), timeout=5) == 0
            assert pipe._wake.stats()["triggers"] == 0
        now = 10.6
        await mic.frames.put(word)
        await asyncio.wait_for(pipe._call_event.wait(), timeout=5)
        assert pipe._wake.stats()["triggers"] == 1
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await scores.aclose()


@pytest.mark.asyncio
async def test_dictation_release_discards_late_and_mixed_blocks_but_accepts_fresh_word(monkeypatch):
    mic = _ControlledMic([])
    monkeypatch.setattr(pl, "MicrophoneCapture", lambda **kwargs: mic)
    monkeypatch.setattr(pl, "_owns_ambient_duties", lambda: True)
    pipe = pl.SpeechPipeline(tts=_FakeTTS(), enable_wake=True, enable_local_whisper=False)
    pipe._dictation_pressed_ns = 1_000_000_000
    pipe._dictation_stopped_ns = 5_000_000_000
    word = clip("target").tobytes()
    scores = pipe._wake.stream()
    task = asyncio.create_task(pipe._run_parallel_wake())
    try:
        await asyncio.wait_for(mic.entered.wait(), timeout=2)
        # Both callbacks contain the dictated word, even the one stamped
        # shortly after release. A subsequent silent block must score zero.
        for stamp in (4_990_000_000, 5_010_000_000):
            await mic.frames.put(AudioChunk(pcm=word, sample_rate=16000, timestamp_ns=stamp))
        await mic.frames.put(
            AudioChunk(pcm=bytes(1920), sample_rate=16000, timestamp_ns=5_080_000_000)
        )
        assert await asyncio.wait_for(anext(scores), timeout=5) == 0
        assert pipe._wake.stats()["frames"] == 1
        assert not pipe._call_event.is_set()
        await mic.frames.put(AudioChunk(pcm=word, sample_rate=16000, timestamp_ns=6_500_000_000))
        await asyncio.wait_for(pipe._call_event.wait(), timeout=5)
        assert pipe._wake.stats()["triggers"] == 1
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await scores.aclose()
