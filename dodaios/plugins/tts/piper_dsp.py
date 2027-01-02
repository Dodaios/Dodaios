"""Pure-NumPy voice colour and DSP shaping for local Piper TTS.

Zero extra dependencies (NumPy is already required by ``piper_local``) and a
bit-for-bit no-op when every control is at its neutral default ``0.0``.

Controls exposed under ``[tts]`` in ``jarvis.toml``:
- ``piper_pitch_semitones`` (-6.0..+6.0): pitch shift via linear resampling;
  ``PiperLocalTTS`` compensates synthesis speed inversely so duration stays
  constant.
- ``piper_warmth_db`` (-6.0..+6.0): low-shelf EQ around 280 Hz.
- ``piper_presence_db`` (-6.0..+6.0): high-shelf / air EQ around 3600 Hz.
- ``piper_room_mix`` (0.0..0.5): subtle 4-tap prime-delay early reflections.

Filtering uses a 63-tap linear-phase FIR kernel and stateful overlap buffers
so chunked streaming synthesis never clicks at chunk boundaries.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

#: Number of FIR taps for the linear-phase shelf EQ (odd for integer group delay).
_EQ_TAPS = 63
_WARMTH_HZ = 280.0
_PRESENCE_HZ = 3600.0

#: Subtle early-reflection tap delays (milliseconds) and relative gains.
_ROOM_TAPS_MS: tuple[tuple[float, float], ...] = (
    (13.0, 0.36),
    (23.0, 0.25),
    (37.0, 0.16),
    (53.0, 0.10),
)

#: Soft peak-limiter threshold before int16 quantization.
_LIMITER_KNEE = 0.92


def _clamp_float(value: object, low: float, high: float, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        num = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        log.debug("Piper DSP control ignored (%s)", type(exc).__name__)
        return default
    if not np.isfinite(num):
        return default
    return max(low, min(high, num))


@dataclass(frozen=True, slots=True)
class PiperDspSettings:
    """Clamped Piper voice-colour parameters."""

    pitch_semitones: float = 0.0
    warmth_db: float = 0.0
    presence_db: float = 0.0
    room_mix: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "pitch_semitones", _clamp_float(self.pitch_semitones, -6.0, 6.0)
        )
        object.__setattr__(
            self, "warmth_db", _clamp_float(self.warmth_db, -6.0, 6.0)
        )
        object.__setattr__(
            self, "presence_db", _clamp_float(self.presence_db, -6.0, 6.0)
        )
        object.__setattr__(
            self, "room_mix", _clamp_float(self.room_mix, 0.0, 0.5)
        )

    @property
    def is_neutral(self) -> bool:
        return (
            self.pitch_semitones == 0.0
            and self.warmth_db == 0.0
            and self.presence_db == 0.0
            and self.room_mix == 0.0
        )

    @property
    def has_eq(self) -> bool:
        return self.warmth_db != 0.0 or self.presence_db != 0.0

    @property
    def pitch_ratio(self) -> float:
        return float(2.0 ** (self.pitch_semitones / 12.0))

    def compensated_speed(self, base_speed: float) -> float:
        """Inverse synthesis-speed compensation to keep duration steady when pitching."""
        speed = float(base_speed) if base_speed > 0 else 1.0
        if self.pitch_semitones == 0.0:
            return speed
        return max(0.5, min(2.0, speed / self.pitch_ratio))

    @classmethod
    def from_config(cls, tts_cfg: Any) -> PiperDspSettings:
        """Build settings from a ``TTSConfig`` (or test double)."""
        if tts_cfg is None:
            return cls()
        return cls(
            pitch_semitones=getattr(tts_cfg, "piper_pitch_semitones", 0.0),
            warmth_db=getattr(tts_cfg, "piper_warmth_db", 0.0),
            presence_db=getattr(tts_cfg, "piper_presence_db", 0.0),
            room_mix=getattr(tts_cfg, "piper_room_mix", 0.0),
        )


def _design_shelf_kernel(
    sample_rate: int, warmth_db: float, presence_db: float
) -> np.ndarray:
    """Design a 63-tap linear-phase FIR kernel combining low and high shelves."""
    n_fft = 256
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(max(8000, sample_rate)))
    low_gain = float(10.0 ** (warmth_db / 20.0))
    high_gain = float(10.0 ** (presence_db / 20.0))

    # Smooth raised-cosine transitions around each shelf frequency.
    low_blend = 0.5 * (1.0 - np.tanh((freqs - _WARMTH_HZ) / (_WARMTH_HZ * 0.45)))
    high_blend = 0.5 * (1.0 + np.tanh((freqs - _PRESENCE_HZ) / (_PRESENCE_HZ * 0.35)))
    mag = (1.0 + (low_gain - 1.0) * low_blend) * (1.0 + (high_gain - 1.0) * high_blend)

    impulse = np.fft.irfft(mag, n=n_fft)
    shifted = np.fft.fftshift(impulse)
    center = n_fft // 2
    half = _EQ_TAPS // 2
    taps = shifted[center - half : center + half + 1] * np.hanning(_EQ_TAPS)
    return taps.astype(np.float32)


def _soft_limit(samples: np.ndarray) -> np.ndarray:
    """Gentle soft knee above ``_LIMITER_KNEE`` so boosts never hard-clip."""
    if samples.size == 0:
        return samples
    peak = float(np.max(np.abs(samples)))
    if peak <= _LIMITER_KNEE:
        return samples
    headroom = 1.0 - _LIMITER_KNEE
    abs_x = np.abs(samples)
    over = np.maximum(0.0, abs_x - _LIMITER_KNEE)
    shaped = np.where(
        abs_x > _LIMITER_KNEE,
        np.sign(samples) * (_LIMITER_KNEE + headroom * np.tanh(over / headroom)),
        samples,
    )
    return shaped.astype(np.float32)


class PiperDspProcessor:
    """Stateful per-utterance DSP chain for streaming or single-shot Piper audio."""

    def __init__(self, settings: PiperDspSettings, sample_rate: int) -> None:
        self._settings = settings
        self._sample_rate = max(8000, int(sample_rate))
        self._eq_kernel: np.ndarray | None = (
            _design_shelf_kernel(
                self._sample_rate, settings.warmth_db, settings.presence_db
            )
            if settings.has_eq
            else None
        )
        self._eq_tail = np.zeros(_EQ_TAPS - 1, dtype=np.float32)
        self._room_taps: tuple[tuple[int, float], ...] = (
            tuple(
                (max(1, int(round(self._sample_rate * ms / 1000.0))), gain)
                for ms, gain in _ROOM_TAPS_MS
            )
            if settings.room_mix > 0.0
            else ()
        )
        max_delay = max((d for d, _ in self._room_taps), default=0)
        self._room_history = np.zeros(max_delay, dtype=np.float32)

    def process(self, samples: Any) -> np.ndarray:
        """Process one float32 mono chunk; identity when settings are neutral."""
        arr = np.asarray(samples, dtype=np.float32).reshape(-1)
        if arr.size == 0 or self._settings.is_neutral:
            return arr

        out = arr
        if self._settings.pitch_semitones != 0.0:
            out = self._resample_pitch(out)
        if self._eq_kernel is not None:
            out = self._apply_eq(out)
        if self._room_taps:
            out = self._apply_room(out)
        return _soft_limit(out)

    def _resample_pitch(self, arr: np.ndarray) -> np.ndarray:
        ratio = self._settings.pitch_ratio
        if arr.size < 2 or ratio == 1.0:
            return arr
        out_len = max(1, int(round(arr.size / ratio)))
        src_pos = np.linspace(0.0, float(arr.size - 1), num=out_len, dtype=np.float64)
        return np.interp(src_pos, np.arange(arr.size, dtype=np.float64), arr).astype(
            np.float32
        )

    def _apply_eq(self, arr: np.ndarray) -> np.ndarray:
        assert self._eq_kernel is not None
        combined = np.concatenate((self._eq_tail, arr))
        filtered = np.convolve(combined, self._eq_kernel, mode="valid")
        tail_len = self._eq_tail.size
        self._eq_tail = combined[-tail_len:].copy()
        return filtered.astype(np.float32)

    def _apply_room(self, arr: np.ndarray) -> np.ndarray:
        hist_len = self._room_history.size
        buf = np.concatenate((self._room_history, arr))
        wet = np.zeros_like(arr)
        n = arr.size
        for delay, gain in self._room_taps:
            start = hist_len - delay
            wet += gain * buf[start : start + n]
        self._room_history = buf[-hist_len:].copy()
        mix = self._settings.room_mix
        return ((1.0 - mix * 0.35) * arr + mix * wet).astype(np.float32)


def apply_piper_dsp(
    samples: Any,
    sample_rate: int,
    settings: PiperDspSettings,
) -> np.ndarray:
    """One-shot helper for tests and non-streaming synthesis."""
    return PiperDspProcessor(settings, sample_rate).process(samples)


__all__ = [
    "PiperDspProcessor",
    "PiperDspSettings",
    "apply_piper_dsp",
]
