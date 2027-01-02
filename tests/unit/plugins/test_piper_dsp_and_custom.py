"""Tests for pure-NumPy Piper voice colour / DSP and custom Piper voice discovery."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from dodaios.core.config import TTSConfig
from dodaios.plugins.tts import _build_piper_local
from dodaios.plugins.tts.piper_dsp import (
    PiperDspProcessor,
    PiperDspSettings,
    apply_piper_dsp,
)
from dodaios.plugins.tts.piper_local import PiperLocalTTS


def _sine(freq_hz: float, sample_rate: int = 22_050, duration_s: float = 0.25) -> np.ndarray:
    t = np.arange(int(sample_rate * duration_s), dtype=np.float32) / float(sample_rate)
    return (0.4 * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)


def test_neutral_settings_are_bit_for_bit_identity() -> None:
    samples = _sine(440.0)
    settings = PiperDspSettings()
    assert settings.is_neutral is True
    assert settings.compensated_speed(1.1) == pytest.approx(1.1)

    out = apply_piper_dsp(samples, 22_050, settings)
    assert np.array_equal(out, samples)


def test_settings_clamp_extreme_and_non_finite_values() -> None:
    clamped = PiperDspSettings(
        pitch_semitones=18.0,
        warmth_db=-40.0,
        presence_db=float("nan"),
        room_mix=9.0,
    )
    assert clamped.pitch_semitones == 6.0
    assert clamped.warmth_db == -6.0
    assert clamped.presence_db == 0.0
    assert clamped.room_mix == 0.5


def test_warmth_and_presence_shape_expected_frequency_bands() -> None:
    sr = 22_050
    low = _sine(140.0, sr)
    high = _sine(5500.0, sr)

    warm = PiperDspSettings(warmth_db=5.0)
    low_warm_rms = float(np.sqrt(np.mean(apply_piper_dsp(low, sr, warm) ** 2)))
    low_flat_rms = float(np.sqrt(np.mean(low ** 2)))
    assert low_warm_rms > low_flat_rms * 1.25

    bright = PiperDspSettings(presence_db=5.0)
    high_bright_rms = float(np.sqrt(np.mean(apply_piper_dsp(high, sr, bright) ** 2)))
    high_flat_rms = float(np.sqrt(np.mean(high ** 2)))
    assert high_bright_rms > high_flat_rms * 1.25


def test_pitch_shift_and_speed_compensation_preserve_length_direction() -> None:
    samples = _sine(300.0, 22_050, 0.2)
    higher = PiperDspSettings(pitch_semitones=3.0)
    out = apply_piper_dsp(samples, 22_050, higher)
    assert out.size < samples.size
    # Synthesis speed slows proportionally so the combined output keeps duration steady.
    assert higher.compensated_speed(1.0) < 1.0


def test_room_mix_and_eq_stay_continuous_across_streaming_chunks() -> None:
    sr = 22_050
    signal = _sine(440.0, sr, 0.4) + _sine(1800.0, sr, 0.4) * 0.3
    settings = PiperDspSettings(warmth_db=3.0, presence_db=2.0, room_mix=0.25)

    whole = apply_piper_dsp(signal, sr, settings)
    proc = PiperDspProcessor(settings, sr)
    pieces = [proc.process(chunk) for chunk in np.array_split(signal, 8)]
    streamed = np.concatenate(pieces)

    assert streamed.shape == whole.shape
    assert np.allclose(streamed, whole, atol=1e-5)


def test_soft_limiter_prevents_hard_clipping_on_hot_signal() -> None:
    hot = np.full(1024, 0.98, dtype=np.float32)
    out = apply_piper_dsp(hot, 22_050, PiperDspSettings(warmth_db=6.0, room_mix=0.4))
    assert float(np.max(np.abs(out))) <= 1.0


def test_tts_config_wires_piper_dsp_into_builder() -> None:
    cfg = TTSConfig(
        provider="piper-local",
        piper_pitch_semitones=-2.0,
        piper_warmth_db=3.5,
        piper_presence_db=1.5,
        piper_room_mix=0.2,
    )
    provider = _build_piper_local(cfg)
    assert isinstance(provider, PiperLocalTTS)
    assert provider._dsp == PiperDspSettings(
        pitch_semitones=-2.0,
        warmth_db=3.5,
        presence_db=1.5,
        room_mix=0.2,
    )


@pytest.mark.asyncio
async def test_piper_local_discovers_custom_voices_and_applies_dsp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voice_dir = tmp_path / "pt-custom-narrator"
    (voice_dir / "espeak-ng-data").mkdir(parents=True)
    (voice_dir / "narrator.onnx").write_bytes(b"fake-onnx")
    (voice_dir / "tokens.txt").write_text("a 0\n", encoding="utf-8")

    # Ensure only custom voices are seen (no catalogued bundles required).
    monkeypatch.setattr(PiperLocalTTS, "_installed_voices", lambda self: {})

    captured_speeds: list[float] = []

    class _FakeEngine:
        sample_rate = 22_050

        def generate(self, text: str, sid: int, speed: float, callback=None):
            captured_speeds.append(speed)
            wave = _sine(260.0, self.sample_rate, 0.1)
            if callback is not None:
                callback(wave, 1.0)
            return SimpleNamespace(samples=wave, sample_rate=self.sample_rate)

    dsp = PiperDspSettings(pitch_semitones=2.0, warmth_db=4.0, room_mix=0.15)
    tts = PiperLocalTTS(dsp=dsp, custom_voices_dir=tmp_path)
    assert tts.list_voices() == ["pt-custom-narrator"]
    assert tts.list_voices("pt") == ["pt-custom-narrator"]
    assert tts.list_voices("de") == []
    assert tts._resolve_voice("custom-narrator", "pt-BR") == "pt-custom-narrator"

    monkeypatch.setattr(tts, "_build_engine", lambda _model_id: _FakeEngine())
    monkeypatch.setattr(
        "dodaios.plugins.tts.piper_local._sherpa_major_version", lambda _m=None: 1
    )

    chunks = [chunk async for chunk in tts.synthesize("Hello world", language_code="pt-BR")]
    assert chunks
    assert tts.last_voice == "pt-custom-narrator"
    assert captured_speeds and captured_speeds[0] == pytest.approx(dsp.compensated_speed(1.0))
    assert sum(len(c.pcm) for c in chunks) > 0
