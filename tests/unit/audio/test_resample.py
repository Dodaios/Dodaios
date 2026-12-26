"""Unit tests for the pure-NumPy anti-aliased int16 PCM resampler."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from dodaios.audio import resample as resample_mod
from dodaios.audio.player import _resample_int16
from dodaios.audio.resample import resample_int16
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

REPO_ROOT = Path(__file__).resolve().parents[3]


def _sine_int16(
    freq_hz: float,
    sample_rate: int,
    n_samples: int,
    amplitude: float = 20_000.0,
) -> np.ndarray:
    t = np.arange(n_samples, dtype=np.float64) / sample_rate
    wave = np.sin(2.0 * np.pi * freq_hz * t) * amplitude
    return np.clip(np.rint(wave), -32768, 32767).astype(np.int16)


def _rms(arr: np.ndarray) -> float:
    return float(np.sqrt(np.mean(arr.astype(np.float64) ** 2))) if arr.size else 0.0


@pytest.mark.parametrize(
    ("src_rate", "dst_rate"),
    [
        (24_000, 48_000),
        (22_050, 48_000),
        (16_000, 48_000),
        (48_000, 16_000),
        (24_000, 44_100),
        (44_100, 48_000),
        (48_000, 44_100),
        (24_001, 48_000),
    ],
)
def test_sine_wave_fidelity_and_exact_length(src_rate: int, dst_rate: int) -> None:
    """1 kHz sine preserves exact output length, high correlation, and high SNR."""
    n_in = src_rate // 2  # 0.5 s clip
    sig = _sine_int16(1_000.0, src_rate, n_in)

    out = resample_int16(sig, src_rate, dst_rate)

    expected_len = round(n_in * dst_rate / src_rate)
    assert out.shape == (expected_len,)
    assert out.dtype == np.int16

    t_out = np.arange(expected_len, dtype=np.float64) / dst_rate
    ref = np.sin(2.0 * np.pi * 1_000.0 * t_out) * 20_000.0

    # Trim edge transition margins before evaluating steady-state fidelity.
    margin = min(256, expected_len // 10)
    out_mid = out[margin:-margin].astype(np.float64)
    ref_mid = ref[margin:-margin]

    corr = float(np.corrcoef(out_mid, ref_mid)[0, 1])
    mse = float(np.mean((out_mid - ref_mid) ** 2))
    snr_db = 10.0 * np.log10(float(np.mean(ref_mid**2)) / max(mse, 1e-12))

    assert corr > 0.999, f"{src_rate}->{dst_rate}: correlation {corr:.6f} too low"
    assert snr_db > 70.0, f"{src_rate}->{dst_rate}: SNR {snr_db:.1f} dB too low"


@pytest.mark.parametrize(
    ("src_rate", "dst_rate"),
    [
        (48_000, 16_000),
        (44_100, 16_000),
        (48_001, 16_000),
    ],
)
def test_downsampling_anti_aliases_out_of_band_tone(src_rate: int, dst_rate: int) -> None:
    """A 12 kHz tone above the 8 kHz Nyquist must be attenuated by >40 dB."""
    sig = _sine_int16(12_000.0, src_rate, src_rate // 2)
    out = resample_int16(sig, src_rate, dst_rate)

    margin = 256
    in_rms = _rms(sig[margin:-margin])
    out_rms = _rms(out[margin:-margin])
    attenuation_db = -20.0 * np.log10(max(out_rms, 1e-9) / in_rms)

    assert attenuation_db > 40.0, (
        f"{src_rate}->{dst_rate}: 12 kHz attenuation was only {attenuation_db:.1f} dB"
    )


@pytest.mark.parametrize(
    ("src_rate", "dst_rate"),
    [
        (24_000, 48_000),
        (22_050, 48_000),
        (48_000, 16_000),
        (24_001, 48_000),
    ],
)
def test_stereo_preserves_shape_dtype_and_channel_independence(
    src_rate: int, dst_rate: int
) -> None:
    """Stereo (N, 2) resamples each channel independently without cross-bleed."""
    n_in = src_rate // 4
    left = _sine_int16(600.0, src_rate, n_in)
    right = _sine_int16(1_500.0, src_rate, n_in)
    stereo = np.column_stack((left, right))

    out = resample_int16(stereo, src_rate, dst_rate)
    expected_len = round(n_in * dst_rate / src_rate)

    assert out.shape == (expected_len, 2)
    assert out.dtype == np.int16
    assert np.array_equal(out[:, 0], resample_int16(left, src_rate, dst_rate))
    assert np.array_equal(out[:, 1], resample_int16(right, src_rate, dst_rate))


def test_edge_cases_empty_single_sample_same_rate_and_invalid_inputs() -> None:
    # Same rate returns the original int16 array untouched.
    mono = _sine_int16(440.0, 24_000, 128)
    assert resample_int16(mono, 24_000, 24_000) is mono

    # Empty mono and stereo arrays preserve shape and int16 dtype.
    empty_mono = np.empty((0,), dtype=np.int16)
    out_empty_mono = resample_int16(empty_mono, 24_000, 48_000)
    assert out_empty_mono.shape == (0,)
    assert out_empty_mono.dtype == np.int16

    empty_stereo = np.empty((0, 2), dtype=np.int16)
    out_empty_stereo = resample_int16(empty_stereo, 24_000, 48_000)
    assert out_empty_stereo.shape == (0, 2)
    assert out_empty_stereo.dtype == np.int16

    # Single-sample mono and stereo arrays do not crash and preserve value.
    one_mono = np.array([12_345], dtype=np.int16)
    out_one_mono = resample_int16(one_mono, 24_000, 48_000)
    assert out_one_mono.shape == (2,)
    assert out_one_mono.dtype == np.int16
    assert np.all(out_one_mono == 12_345)

    one_down = resample_int16(one_mono, 48_000, 16_000)
    assert one_down.shape == (1,)
    assert int(one_down[0]) == 12_345

    one_stereo = np.array([[1000, -2000]], dtype=np.int16)
    out_one_stereo = resample_int16(one_stereo, 24_000, 48_000)
    assert out_one_stereo.shape == (2, 2)
    assert np.all(out_one_stereo[:, 0] == 1000)
    assert np.all(out_one_stereo[:, 1] == -2000)

    # Tiny non-trivial arrays stay within bounds across every path.
    for n in (2, 3, 5):
        tiny = np.full(n, 4321, dtype=np.int16)
        for src, dst in ((24_000, 48_000), (48_000, 16_000), (22_050, 48_000), (24_001, 48_000)):
            out_tiny = resample_int16(tiny, src, dst)
            assert out_tiny.dtype == np.int16
            assert np.all(np.abs(out_tiny.astype(np.int32) - 4321) <= 1)

    # Invalid rates and dimensions raise ValueError.
    with pytest.raises(ValueError, match="positive"):
        resample_int16(mono, 0, 48_000)
    with pytest.raises(ValueError, match="positive"):
        resample_int16(mono, 24_000, -1)
    with pytest.raises(ValueError, match="1D or 2D"):
        resample_int16(np.zeros((4, 2, 2), dtype=np.int16), 24_000, 48_000)


def test_full_scale_step_clamps_without_int16_wraparound() -> None:
    """Gibbs overshoot on a full-scale step must saturate cleanly, never wrap."""
    step = np.concatenate(
        (np.full(512, -32768, dtype=np.int16), np.full(512, 32767, dtype=np.int16))
    )
    for src, dst in ((24_000, 48_000), (22_050, 48_000), (48_000, 16_000)):
        out = resample_int16(step, src, dst)
        assert out.dtype == np.int16
        # Left plateau stays negative; right plateau stays positive (no wraparound).
        n_half = out.shape[0] // 2
        assert np.all(out[: n_half - 64] < 0)
        assert np.all(out[n_half + 64 :] > 0)


@pytest.mark.parametrize(
    ("src_rate", "dst_rate"),
    [
        (24_000, 48_000),
        (48_000, 16_000),
        (22_050, 48_000),
        (24_001, 48_000),
    ],
)
def test_long_clip_chunked_path_matches_single_pass_bit_for_bit(
    src_rate: int, dst_rate: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Long clips (>70,000 samples) chunk seamlessly with zero boundary clicks."""
    n_in = 75_000
    sig = _sine_int16(1_000.0, src_rate, n_in)

    out_chunked = resample_int16(sig, src_rate, dst_rate)
    assert out_chunked.shape == (round(n_in * dst_rate / src_rate),)
    assert out_chunked.dtype == np.int16

    # Verify bit-for-bit equality against a single-chunk pass.
    monkeypatch.setattr(resample_mod, "_CHUNK_OUT_FAST", 200_000)
    monkeypatch.setattr(resample_mod, "_CHUNK_OUT_GENERAL", 200_000)
    out_single = resample_int16(sig, src_rate, dst_rate)
    assert np.array_equal(out_chunked, out_single)


def test_player_resample_delegates_without_loading_scipy() -> None:
    """Calling ``dodaios.audio.player._resample_int16`` must NEVER import scipy."""
    sig = _sine_int16(1_000.0, 24_000, 2_400)
    assert np.array_equal(_resample_int16(sig, 24_000, 48_000), resample_int16(sig, 24_000, 48_000))

    probe = (
        "import json, sys, numpy as np; "
        "from dodaios.audio.player import _resample_int16; "
        "x = (np.sin(np.linspace(0, 200, 24000)) * 20000).astype(np.int16); "
        "y = _resample_int16(x, 24000, 48000); "
        "print(json.dumps({"
        "'scipy_loaded': 'scipy' in sys.modules, "
        "'len': int(y.shape[0]), "
        "'dtype': str(y.dtype)"
        "}))"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    proc = subprocess.run(  # noqa: S603 - current test interpreter
        [sys.executable, "-X", "utf8", "-c", probe],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload == {"scipy_loaded": False, "len": 48_000, "dtype": "int16"}
