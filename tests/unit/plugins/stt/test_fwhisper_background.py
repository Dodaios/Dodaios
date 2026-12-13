"""Silence cannot produce a request, even with a confident decoder."""
from __future__ import annotations

import numpy as np

from dodaios.plugins.stt.fwhisper import FasterWhisperProvider, _only_background


async def test_silence_and_stationary_hiss_do_not_reach_decode():
    provider = FasterWhisperProvider()
    provider._model = object()  # A decode would fail: the guard precedes native inference.
    noise = np.random.default_rng(42).normal(0, 180, 40001).astype("<i2")
    for pcm in (bytes(64000), noise.tobytes()):
        transcript = await provider.transcribe_pcm(pcm)
        assert transcript.text == transcript.raw_text == ""
        assert not transcript.segments


def test_quiet_voicing_short_speech_and_a_late_syllable_survive():
    voice = np.sin(np.arange(32000) / 12).astype(np.float32) * 0.001
    assert not _only_background(voice)
    assert not _only_background(voice[:1000])
    bed = np.random.default_rng(55).normal(0, 0.001, 32001).astype(np.float32)
    bed[-800:] += voice[:800] * 2
    assert not _only_background(bed)
    assert not _only_background(np.concatenate((np.zeros(32000), voice[:300])))
