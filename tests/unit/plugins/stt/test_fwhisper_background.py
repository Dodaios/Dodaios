"""Silence cannot produce a request, even with a confident decoder."""
from __future__ import annotations

import numpy as np
import pytest

from dodaios.plugins.stt.fwhisper import (
    FasterWhisperProvider,
    _only_background,
    _single_window_model,
    _speech_window,
    reuse_first_window,
)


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


@pytest.mark.parametrize(("beam", "expected", "lead"), [(None, 3, .32), (5, 5, .25)])
async def test_short_voice_windows_keep_the_input_clock(beam, expected, lead):
    from types import SimpleNamespace

    pcm = b"\x00\x08\x00\xf8" * 8000

    def decode(samples, **options):
        assert samples.size == 16000 + int(lead * 16000)
        assert not samples[: -16000].any()
        assert np.allclose(samples[-16000:], np.frombuffer(pcm, "<i2") / 32768)
        assert options["beam_size"] == expected
        assert options.get("without_timestamps", False) is (beam is None)
        line = SimpleNamespace(start=.1, end=lead + .9, text="heard", avg_logprob=-.1)
        return iter([line]), SimpleNamespace(language="en")

    provider = FasterWhisperProvider(beam_size=beam)
    provider._model = SimpleNamespace(transcribe=decode)
    transcript = await provider.transcribe_pcm(pcm)
    assert transcript.segments[0]["start"] == 0
    assert transcript.segments[0]["end"] == pytest.approx(.9)


@pytest.mark.parametrize(("size", "timed"), [(8000, False), (320001, False), (32000, True)])
def test_short_probes_long_input_and_timed_audio_keep_the_original_path(size, timed):
    samples = np.ones(size, dtype="f")
    original, width, offset, single = _speech_window(samples, None, timed=timed)
    assert original is samples
    assert (width, offset, single) == (5, 0., False)


class _Encoder:
    def encode(self, features):
        return object()

    def detect_language(self, *, features):
        return self.encode(features)


def test_language_detector_and_decoder_agree_on_endpoint_without_mutating_the_audio():
    model = _single_window_model(_Encoder)()
    features = np.arange(64).reshape(4, 16)
    original = features.copy()
    with reuse_first_window(model, True):
        detected = model.detect_language(features=features)
        assert model.encode(features[:, :-1]) is detected
    with reuse_first_window(model, True):
        detected = model.detect_language(features=features)
        assert model.encode(features) is not detected
    assert np.array_equal(features, original)


def test_auto_language_reuses_only_an_identical_first_window_within_one_decode():
    model = _single_window_model(_Encoder)()
    a = np.arange(32, dtype=np.float32)
    with reuse_first_window(model, True):
        first = model.encode(a)
        assert model.encode(a.copy()) is first
        assert model.encode(a) is not first
    with reuse_first_window(model, True):
        original = model.encode(a)
        assert original is not first
        a[0] += 1
        assert model.encode(a) is not original
    with reuse_first_window(model, False):
        assert model.encode(a) is not model.encode(a)


def test_language_detection_error_does_not_retain_a_window():
    model = _single_window_model(_Encoder)()
    features = np.arange(16)
    with pytest.raises(RuntimeError), reuse_first_window(model, True):
        first = model.encode(features)
        raise RuntimeError("interrupted during detection")
    assert model._first_encoding is None
    assert model.encode(features) is not first
