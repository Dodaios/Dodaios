"""The short sound when a dictation starts and stops recording.

Asked for on 2026-12-07: a cue on the key-down and one on the release, with a
switch. The switch is ``[dictation].sound``; the ``[ui].sound_effects`` master
silences it as well (``_play_earcon``).
"""
from __future__ import annotations

import asyncio

import numpy as np
import pytest

from dodaios.audio.chime import (
    CHIME_PCM,
    CHIME_SAMPLE_RATE,
    DICTATION_START_PCM,
    DICTATION_STOP_PCM,
    DISCONNECT_PCM,
    READY_PCM,
    generate_dictation_start_pcm,
    generate_dictation_stop_pcm,
)
from dodaios.core.config import DictationConfig
from dodaios.speech.pipeline import SpeechPipeline


def _pipeline(*, sound: bool = True, beside_call: bool = False):
    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._dictation_cfg = DictationConfig(sound=sound)
    pipe._dictation_beside_call = beside_call
    played: list[bytes] = []

    async def _earcon(pcm: bytes, **_: object) -> None:
        played.append(pcm)

    pipe._play_earcon = _earcon  # type: ignore[method-assign]
    return pipe, played


async def _settle() -> None:
    for _ in range(3):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_start_and_stop_have_their_own_sound() -> None:
    pipe, played = _pipeline()
    pipe._dictation_cue("start")
    pipe._dictation_cue("stop")
    await _settle()
    assert played == [DICTATION_START_PCM, DICTATION_STOP_PCM]
    assert not pipe._dictation_cue_tasks  # nothing is kept after it played


@pytest.mark.asyncio
async def test_the_switch_silences_both() -> None:
    pipe, played = _pipeline(sound=False)
    pipe._dictation_cue("start")
    pipe._dictation_cue("stop")
    await _settle()
    assert played == []


@pytest.mark.asyncio
async def test_a_dictation_beside_a_call_stays_silent() -> None:
    """The call's audio owns the output; a beep into it would be heard there."""
    pipe, played = _pipeline(beside_call=True)
    pipe._dictation_cue("start")
    await _settle()
    assert played == []


def test_without_a_running_loop_the_cue_is_skipped() -> None:
    pipe, played = _pipeline()
    pipe._dictation_cue("start")
    assert played == []


@pytest.mark.asyncio
async def test_the_cue_never_holds_up_its_caller() -> None:
    """The key handler returns before the output device has played anything."""
    pipe, _ = _pipeline()
    release = asyncio.Event()
    started: list[bool] = []

    async def _slow(pcm: bytes, **_: object) -> None:
        started.append(True)
        await release.wait()

    pipe._play_earcon = _slow  # type: ignore[method-assign]
    pipe._dictation_cue("start")  # returns at once
    await _settle()
    assert started == [True]
    assert len(pipe._dictation_cue_tasks) == 1
    release.set()
    await _settle()
    assert not pipe._dictation_cue_tasks


@pytest.mark.asyncio
async def test_a_solo_hold_key_sounds_only_once_the_hold_is_confirmed() -> None:
    """A solo key is also the first half of every shortcut: no beep for those."""
    pipe, played = _pipeline()
    pipe._dictate_key_down = False
    pipe._dictate_key_seen_at = 0.0
    pipe._dictate_early_pending = True
    pipe._dictation_cue_owed = True
    pipe.dictation_active = lambda: True  # type: ignore[method-assign]
    await _settle()
    assert played == []
    pipe._dispatch_hotkey_event("dictate_press")
    await _settle()
    assert played == [DICTATION_START_PCM]
    assert pipe._dictation_cue_owed is False


@pytest.mark.asyncio
async def test_the_master_switch_silences_the_cue() -> None:
    from types import SimpleNamespace

    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._dictation_cfg = DictationConfig()
    pipe._config = SimpleNamespace(ui=SimpleNamespace(sound_effects=False))
    plays: list[bytes] = []

    class _Player:
        async def play_pcm(self, pcm: bytes, sample_rate: int | None = None) -> None:
            plays.append(pcm)

    pipe._player = _Player()  # type: ignore[assignment]
    pipe._dictation_cue("start")
    await _settle()
    assert plays == []
    pipe._config = SimpleNamespace(ui=SimpleNamespace(sound_effects=True))
    pipe._dictation_cue("start")
    await _settle()
    assert plays == [DICTATION_START_PCM]


def test_the_sound_is_on_by_default() -> None:
    assert DictationConfig().sound is True


def _samples(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float64) / 32768.0


def test_the_cues_are_short_quiet_and_their_own() -> None:
    assert DICTATION_START_PCM == generate_dictation_start_pcm()
    assert DICTATION_STOP_PCM == generate_dictation_stop_pcm()
    assert DICTATION_START_PCM != DICTATION_STOP_PCM
    for pcm in (DICTATION_START_PCM, DICTATION_STOP_PCM):
        assert pcm not in (CHIME_PCM, READY_PCM, DISCONNECT_PCM)
        assert len(pcm) % 2 == 0
        samples = _samples(pcm)
        # Short enough not to cover the first word, quiet enough not to startle.
        assert samples.size / CHIME_SAMPLE_RATE < 0.25
        assert 0.02 < float(np.max(np.abs(samples))) <= 0.3
        # No click at either end, and no DC thump.
        assert abs(samples[0]) < 0.01
        assert abs(samples[-1]) < 0.01
        assert abs(float(np.mean(samples))) < 0.005


def test_cues_synthesize_at_other_sample_rates() -> None:
    """The band-limited felt-pop synthesis scales cleanly to non-default rates."""
    for rate in (16_000, 48_000):
        start = generate_dictation_start_pcm(sample_rate=rate)
        stop = generate_dictation_stop_pcm(sample_rate=rate)
        assert start != stop
        for pcm in (start, stop):
            assert len(pcm) % 2 == 0
            samples = _samples(pcm)
            assert samples.size / rate < 0.25
            assert 0.02 < float(np.max(np.abs(samples))) <= 0.3


def _dominant_hz(samples: np.ndarray) -> float:
    spectrum = np.abs(np.fft.rfft(samples * np.hanning(samples.size)))
    return float(np.fft.rfftfreq(samples.size, 1.0 / CHIME_SAMPLE_RATE)[int(np.argmax(spectrum))])


def test_start_rises_and_stop_falls() -> None:
    """The two are told apart without looking: up means on, down means off."""
    for pcm, rises in ((DICTATION_START_PCM, True), (DICTATION_STOP_PCM, False)):
        samples = _samples(pcm)
        voiced = np.flatnonzero(np.abs(samples) > 0.005)
        tone = samples[voiced[0] : voiced[-1] + 1]
        half = tone.size // 2
        first, second = _dominant_hz(tone[:half]), _dominant_hz(tone[half:])
        assert (second > first) is rises
