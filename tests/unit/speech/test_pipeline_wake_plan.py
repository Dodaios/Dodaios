"""The production pipeline hands off a real local hit without transcribing."""

import asyncio

import numpy as np
import pytest

from dodaios.core.protocols import AudioChunk
from dodaios.plugins.wake.dodaios_provider import DodaiosWakeProvider
from dodaios.speech import pipeline as pl
from dodaios.speech.wake_phrase import resolve_wake_plan
from tests.unit.plugins.wake.test_dodaios_provider import clip
from tests.unit.speech.test_session_start_capture import _ControlledMic, _FakeTTS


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
