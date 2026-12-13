"""In-memory chime generator — a short sine tone used as an acknowledgment.

No WAV file needed; generated once at import time and cached as int16 PCM
bytes. Play back via `AudioPlayer.play_pcm(chime_bytes, 24000)`.

Design:
- Two overlaid sine tones (880 Hz + 1320 Hz) for a "ding" quality.
- Exponential decay so it does not sound like a rectangular pulse (no click).
- Short (~180 ms) — below the perceived latency threshold.
"""
from __future__ import annotations

import numpy as np


def generate_chime_pcm(
    duration_s: float = 0.18,
    sample_rate: int = 24_000,
    frequencies: tuple[float, ...] = (880.0, 1320.0),
    amplitude: float = 0.35,
) -> bytes:
    """Generate a short ding sound as int16 PCM bytes."""
    n = int(duration_s * sample_rate)
    t = np.linspace(0, duration_s, n, endpoint=False, dtype=np.float32)
    wave = np.zeros(n, dtype=np.float32)
    for f in frequencies:
        wave += np.sin(2.0 * np.pi * f * t)
    wave /= len(frequencies)
    # Exponential decay + short fade-in to avoid clicks
    decay = np.exp(-t * 18.0)
    fade_in = np.minimum(t * 100.0, 1.0)
    wave *= decay * fade_in * amplitude
    return (np.clip(wave, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()


def generate_disconnect_pcm(
    sample_rate: int = 24_000,
    amplitude: float = 0.35,
) -> bytes:
    """Descending 2-tone call-end signal (like a telephone 'disconnected').

    Two short beeps: first 660 Hz, then 440 Hz — subtle but clearly perceived
    as 'down / finished'.
    """
    def _beep(freq: float, duration_s: float) -> np.ndarray:
        n = int(duration_s * sample_rate)
        t = np.linspace(0, duration_s, n, endpoint=False, dtype=np.float32)
        wave = np.sin(2.0 * np.pi * freq * t)
        # Fade-in 10 ms, fade-out exponential
        fade_in = np.minimum(t * 100.0, 1.0)
        decay = np.exp(-t * 14.0)
        return (wave * fade_in * decay * amplitude).astype(np.float32)

    beep1 = _beep(660.0, 0.10)  # 100 ms
    gap = np.zeros(int(0.03 * sample_rate), dtype=np.float32)  # 30 ms pause
    beep2 = _beep(440.0, 0.14)  # 140 ms
    wave = np.concatenate([beep1, gap, beep2])
    return (np.clip(wave, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()


def generate_ready_pcm(
    sample_rate: int = 24_000,
    amplitude: float = 0.32,
) -> bytes:
    """Ascending 3-tone "ready / online" cue played once when warm-up finishes.

    Rises C5 -> E5 -> G5 (a major arpeggio) — deliberately the *opposite*
    direction of ``generate_disconnect_pcm`` so the user reads it as
    "powered up / listening now", and distinct from the single-ding wake
    chime so the two are never confused. ~330 ms total.
    """
    def _beep(freq: float, duration_s: float) -> np.ndarray:
        n = int(duration_s * sample_rate)
        t = np.linspace(0, duration_s, n, endpoint=False, dtype=np.float32)
        wave = np.sin(2.0 * np.pi * freq * t)
        fade_in = np.minimum(t * 100.0, 1.0)
        decay = np.exp(-t * 9.0)
        return (wave * fade_in * decay * amplitude).astype(np.float32)

    beep1 = _beep(523.25, 0.10)  # C5
    gap = np.zeros(int(0.015 * sample_rate), dtype=np.float32)  # 15 ms
    beep2 = _beep(659.25, 0.10)  # E5
    beep3 = _beep(783.99, 0.13)  # G5
    wave = np.concatenate([beep1, gap, beep2, gap, beep3])
    return (np.clip(wave, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()


#: Silence ahead of the appshot cue. ``play_pcm`` opens a fresh output stream
#: per cue, and its 5 ms edge fade plus the device's start-up swallow the first
#: few milliseconds; a cue that starts at sample 0 loses its onset there.
SCREEN_CAPTURE_PREROLL_S: float = 0.045


def generate_screen_capture_pcm(
    sample_rate: int = 24_000,
    amplitude: float = 0.22,
) -> bytes:
    """Generate the appshot cue: a crisp, tactile "click-clack".

    Two short clicks, like a phone camera shutter. Each one is a damped high
    tick (a few kHz) over a whisper of band-limited noise, with a 1 ms attack
    so it snaps without a digital edge; the second is a touch lower and
    softer. Every onset sits after ``SCREEN_CAPTURE_PREROLL_S`` of silence,
    because a freshly opened stream fades and swallows its first milliseconds.
    Synthesized in memory: portable and free of third-party recordings.

    The peak stays low on purpose: the player's master volume adds up to 4x
    makeup gain, and a louder source would ride the peak limiter.
    """
    preroll = int(SCREEN_CAPTURE_PREROLL_S * sample_rate)
    body_s = 0.12
    n = int(body_s * sample_rate)
    t = np.arange(n, dtype=np.float64) / float(sample_rate)
    rng = np.random.default_rng(0x5C4E_454E)
    # Differentiated noise tilts the spectrum up: an airy tick, not a hiss.
    noise = np.diff(rng.uniform(-1.0, 1.0, n + 1))

    def _click(onset: float, pitch: float, strength: float) -> np.ndarray:
        local_t = np.maximum(t - onset, 0.0)
        active = t >= onset
        attack = np.clip(local_t / 0.001, 0.0, 1.0)
        tick = np.sin(2.0 * np.pi * pitch * local_t) * np.exp(-local_t * 260.0)
        body = np.sin(2.0 * np.pi * pitch * 0.5 * local_t) * np.exp(-local_t * 140.0)
        air = noise * np.exp(-local_t * 420.0)
        return strength * attack * (0.55 * tick + 0.25 * body + 0.35 * air) * active

    wave = _click(0.0, 3400.0, 1.0) + _click(0.048, 2600.0, 0.7)
    fade_out = np.clip((body_s - t) / 0.01, 0.0, 1.0)
    wave *= fade_out
    wave *= amplitude / max(float(np.max(np.abs(wave))), 1e-9)
    wave = np.concatenate([np.zeros(preroll), wave])
    return (np.clip(wave, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()


def _cosine_attack(t: np.ndarray, attack_s: float) -> np.ndarray:
    """Click-free raised-cosine attack ramp from 0 to 1 over ``attack_s``."""
    u = np.clip(t / attack_s, 0.0, 1.0)
    return 0.5 * (1.0 - np.cos(np.pi * u))


def _bandpass_noise(
    n: int,
    low_hz: float,
    high_hz: float,
    *,
    seed: int,
    sample_rate: int,
) -> np.ndarray:
    """Deterministic zero-phase band-limited noise with cosine skirt roll-off."""
    rng = np.random.default_rng(seed)
    raw = rng.standard_normal(n)
    freqs = np.fft.rfftfreq(n, 1.0 / float(sample_rate))
    spec = np.fft.rfft(raw)
    lo_edge = max(low_hz * 0.7, 20.0)
    hi_edge = min(high_hz * 1.35, sample_rate * 0.48)
    mask = np.zeros_like(freqs)
    mask[(freqs >= low_hz) & (freqs <= high_hz)] = 1.0
    lo_ramp = (freqs >= lo_edge) & (freqs < low_hz)
    if np.any(lo_ramp):
        lo_t = (freqs[lo_ramp] - lo_edge) / (low_hz - lo_edge)
        mask[lo_ramp] = 0.5 * (1.0 - np.cos(np.pi * lo_t))
    hi_ramp = (freqs > high_hz) & (freqs <= hi_edge)
    if np.any(hi_ramp):
        hi_t = (freqs[hi_ramp] - high_hz) / (hi_edge - high_hz)
        mask[hi_ramp] = 0.5 * (1.0 + np.cos(np.pi * hi_t))
    filtered = np.fft.irfft(spec * mask, n=n)
    return filtered / max(float(np.max(np.abs(filtered))), 1e-9)


def _felt_pop_body(
    t: np.ndarray,
    onset: float,
    base_hz: float,
    modes: tuple[tuple[float, float, float], ...],
    *,
    pitch_bend_ratio: float,
    sample_rate: int,
) -> np.ndarray:
    """One dampened hollow cavity pop starting at ``onset``."""
    local_t = np.maximum(t - onset, 0.0)
    active = (t >= onset).astype(np.float64)
    env_atk = _cosine_attack(local_t, 0.002) * active
    out = np.zeros_like(t, dtype=np.float64)
    for ratio, amp, decay in modes:
        inst_f = base_hz * ratio * (1.0 + pitch_bend_ratio * np.exp(-local_t / 0.007))
        phase = 2.0 * np.pi * np.cumsum(inst_f * active) / float(sample_rate)
        out += amp * np.sin(phase) * np.exp(-local_t * decay)
    return out * env_atk


def _dictation_felt_pop(
    first_hz: float,
    second_hz: float,
    *,
    sample_rate: int,
    amplitude: float,
    brightness: float,
    duration_s: float = 0.130,
) -> bytes:
    """Two-part dampened tactile felt pop (low -> high for start, reverse for stop).

    Fast-decaying hollow cavity resonances paired with a whisper of band-limited
    air transient: reads as a muted physical switch rather than a musical beep.
    Starts after ``SCREEN_CAPTURE_PREROLL_S`` of silence for the same reason
    the appshot cue does: a freshly opened stream swallows its first samples.
    """
    preroll = int(SCREEN_CAPTURE_PREROLL_S * sample_rate)
    n = int(duration_s * sample_rate)
    t = np.arange(n, dtype=np.float64) / float(sample_rate)
    rising = second_hz > first_hz
    modes1 = ((1.0, 1.0, 74.0), (1.98, 0.16 * brightness, 145.0))
    modes2 = ((1.0, 1.0, 62.0), (2.02, 0.18 * brightness, 130.0))
    p1 = _felt_pop_body(
        t,
        0.0,
        first_hz,
        modes1,
        pitch_bend_ratio=-0.12 if rising else 0.10,
        sample_rate=sample_rate,
    )
    p2 = _felt_pop_body(
        t,
        0.048,
        second_hz,
        modes2,
        pitch_bend_ratio=-0.08 if rising else 0.12,
        sample_rate=sample_rate,
    )
    air = _bandpass_noise(n, 700.0, 2100.0, seed=202, sample_rate=sample_rate)
    t2 = np.maximum(t - 0.048, 0.0)
    e1 = np.exp(-t * 240.0) * _cosine_attack(t, 0.001)
    e2 = np.exp(-t2 * 220.0) * _cosine_attack(t2, 0.001) * (t >= 0.048)
    wave = np.tanh(1.1 * (0.94 * p1 + 0.98 * p2 + 0.15 * brightness * air * (0.8 * e1 + e2)))
    wave = wave - float(np.mean(wave))
    fade_u = np.clip((duration_s - t) / 0.016, 0.0, 1.0)
    wave *= 0.5 * (1.0 - np.cos(np.pi * fade_u))
    wave *= amplitude / max(float(np.max(np.abs(wave))), 1e-9)
    wave = np.concatenate([np.zeros(preroll, dtype=np.float64), wave])
    return (np.clip(wave, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()


def generate_dictation_start_pcm(
    sample_rate: int = 24_000,
    amplitude: float = 0.22,
) -> bytes:
    """The "now listening" cue of a dictation: a tactile soft felt pop stepping UP.

    Quiet and short on purpose. It plays while the microphone opens, so on
    loudspeakers its tail can reach the recording; at this level and length
    the speech detector does not take it for speech.
    """
    return _dictation_felt_pop(
        330.0,
        560.0,
        sample_rate=sample_rate,
        amplitude=amplitude,
        brightness=1.0,
    )


def generate_dictation_stop_pcm(
    sample_rate: int = 24_000,
    amplitude: float = 0.18,
) -> bytes:
    """The "got it" cue when a dictation stops recording: a softer felt pop stepping DOWN."""
    return _dictation_felt_pop(
        540.0,
        310.0,
        sample_rate=sample_rate,
        amplitude=amplitude,
        brightness=0.78,
    )


# Pre-generated at import time — loaded once by the pipeline
CHIME_PCM: bytes = generate_chime_pcm()
CHIME_SAMPLE_RATE: int = 24_000
DISCONNECT_PCM: bytes = generate_disconnect_pcm()
READY_PCM: bytes = generate_ready_pcm()
SCREEN_CAPTURE_PCM: bytes = generate_screen_capture_pcm()
DICTATION_START_PCM: bytes = generate_dictation_start_pcm()
DICTATION_STOP_PCM: bytes = generate_dictation_stop_pcm()
