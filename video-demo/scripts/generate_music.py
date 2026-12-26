"""Synthesize tasteful dark-electronic underscore, Signal Gold outro sting, and UI SFX.

Produces 48 kHz 16-bit PCM stereo WAV assets strictly outside git under
``/tmp/dodaios-video-build/audio/``:
- ``underscore_bed.wav`` (~430s continuous modern dark-electronic bed, zero dead air)
- ``sting_outro.wav`` (exact 2.00s Signal Gold D-major-9 synth resolve)
- ``sfx/click.wav``, ``sfx/keytick.wav``, ``sfx/snap.wav``, ``sfx/speed_hum.wav``,
  ``sfx/alert_c1.wav``, ``sfx/card_tick.wav``

Verifies every file via ``ffprobe`` + ``ffmpeg volumedetect`` and updates the
``music_and_sfx`` section of ``video-demo/audio-manifest.json``.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any

import numpy as np
from scipy import signal

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

DEFAULT_AUDIO_DIR = Path(tempfile.gettempdir()) / "dodaios-video-build" / "audio"
DEFAULT_MANIFEST = REPO_ROOT / "video-demo" / "audio-manifest.json"
SAMPLE_RATE = 48000
BPM = 104.0
UNDERSCORE_DURATION_S = 430.0
STING_DURATION_S = 2.00

MEAN_VOL_RE = re.compile(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")
MAX_VOL_RE = re.compile(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")


def midi_to_hz(midi_note: float) -> float:
    return 440.0 * (2.0 ** ((midi_note - 69.0) / 12.0))


def _save_stereo_wav(stereo: np.ndarray, out_path: Path, sample_rate: int = SAMPLE_RATE) -> None:
    """Write float64 stereo array shaped (N, 2) as 16-bit PCM WAV."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(stereo, -0.999969, 0.999969)
    pcm = np.round(clipped * 32767.0).astype("<i2")
    tmp = out_path.with_suffix(".wav.tmp")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    tmp.replace(out_path)


def _normalize_rms_and_ceiling(
    stereo: np.ndarray,
    target_rms_dbfs: float,
    ceiling_dbfs: float = -2.0,
) -> np.ndarray:
    rms = float(np.sqrt(np.mean(stereo * stereo) + 1e-18))
    gain = (10.0 ** (target_rms_dbfs / 20.0)) / rms
    scaled = stereo * gain
    peak = float(np.max(np.abs(scaled)) + 1e-18)
    ceiling = 10.0 ** (ceiling_dbfs / 20.0)
    if peak > ceiling:
        # Soft-saturate gentle overs above ceiling rather than hard clipping.
        scaled = ceiling * np.tanh(scaled / ceiling)
    return scaled


def _normalize_peak(stereo: np.ndarray, target_peak_dbfs: float) -> np.ndarray:
    peak = float(np.max(np.abs(stereo)) + 1e-18)
    target = 10.0 ** (target_peak_dbfs / 20.0)
    return stereo * (target / peak)


def _butter_lowpass(audio: np.ndarray, cutoff_hz: float, order: int = 3) -> np.ndarray:
    sos = signal.butter(order, cutoff_hz, btype="lowpass", fs=SAMPLE_RATE, output="sos")
    return signal.sosfilt(sos, audio, axis=0)


def _butter_highpass(audio: np.ndarray, cutoff_hz: float, order: int = 2) -> np.ndarray:
    sos = signal.butter(order, cutoff_hz, btype="highpass", fs=SAMPLE_RATE, output="sos")
    return signal.sosfilt(sos, audio, axis=0)


def _butter_bandpass(
    audio: np.ndarray, low_hz: float, high_hz: float, order: int = 2
) -> np.ndarray:
    sos = signal.butter(order, [low_hz, high_hz], btype="bandpass", fs=SAMPLE_RATE, output="sos")
    return signal.sosfilt(sos, audio, axis=0)


def _bandlimited_warm_osc(t: np.ndarray, freq_hz: float, phase_offset: float = 0.0) -> np.ndarray:
    """Additive warm analog-style wave (fundamental + soft harmonics up to 5th)."""
    w = 2.0 * math.pi * freq_hz * t + phase_offset
    return (
        0.58 * np.sin(w)
        + 0.22 * np.sin(2.0 * w + 0.3)
        + 0.12 * np.sin(3.0 * w + 0.6)
        + 0.05 * np.sin(4.0 * w + 0.9)
        + 0.03 * np.sin(5.0 * w + 1.2)
    )


def _render_chord_bar(
    bar_samples: int,
    chord_midi: list[int],
    rng: np.random.Generator,
) -> np.ndarray:
    """Render one smooth 1-bar stereo pad chord with subtle stereo detuning."""
    t = np.arange(bar_samples, dtype=np.float64) / SAMPLE_RATE
    left = np.zeros(bar_samples, dtype=np.float64)
    right = np.zeros(bar_samples, dtype=np.float64)

    for idx, note in enumerate(chord_midi):
        base_hz = midi_to_hz(note)
        # Alternate subtle stereo detune (+/- 4 cents) for lush dark-ambient width.
        detune_l = 2.0 ** ((-3.8 if idx % 2 == 0 else 2.6) / 1200.0)
        detune_r = 2.0 ** ((3.8 if idx % 2 == 0 else -2.6) / 1200.0)
        ph_l = float(rng.uniform(0.0, 2.0 * math.pi))
        ph_r = float(rng.uniform(0.0, 2.0 * math.pi))
        weight = 1.0 / (len(chord_midi) ** 0.72)
        left += weight * _bandlimited_warm_osc(t, base_hz * detune_l, ph_l)
        right += weight * _bandlimited_warm_osc(t, base_hz * detune_r, ph_r)

    # Smooth overlap envelope so chord changes bloom without clicks.
    env = np.ones(bar_samples, dtype=np.float64)
    xfade = int(round(0.28 * SAMPLE_RATE))
    env[:xfade] = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, xfade)))
    env[-xfade:] = 0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, xfade)))
    return np.column_stack([left * env, right * env])


def _render_underscore_cycle(rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Render one seamless 8-bar (18.46s) loop split into dark pad, bright pad, and pulse."""
    beat_s = 60.0 / BPM
    bar_s = 4.0 * beat_s
    bar_n = int(round(bar_s * SAMPLE_RATE))
    cycle_bars = 8
    cycle_n = bar_n * cycle_bars

    # D minor 9 -> Bb maj9 -> C add9 -> A minor 9 (repeated with gentle upper voicing turn).
    chords = [
        [50, 57, 60, 64, 65],  # Dm9
        [46, 53, 57, 60, 62],  # Bbmaj9
        [48, 55, 60, 62, 64],  # Cadd9
        [45, 52, 55, 59, 60],  # Am9
        [50, 57, 60, 64, 69],  # Dm9 (open top)
        [46, 53, 57, 60, 65],  # Bbmaj9 (fifth lift)
        [48, 55, 59, 62, 67],  # Cmaj9
        [45, 52, 57, 59, 64],  # Am9 (resolve back to D)
    ]
    roots = [38, 34, 36, 33, 38, 34, 36, 33]  # D2, Bb1, C2, A1

    pad_raw = np.zeros((cycle_n, 2), dtype=np.float64)
    sub_layer = np.zeros((cycle_n, 2), dtype=np.float64)
    pulse_layer = np.zeros((cycle_n, 2), dtype=np.float64)

    xfade = int(round(0.28 * SAMPLE_RATE))
    for bar_idx in range(cycle_bars):
        start = bar_idx * bar_n
        chord_clip = _render_chord_bar(bar_n + xfade, chords[bar_idx], rng)
        end = start + len(chord_clip)
        if end <= cycle_n:
            pad_raw[start:end] += chord_clip
        else:
            first = cycle_n - start
            pad_raw[start:cycle_n] += chord_clip[:first]
            pad_raw[: len(chord_clip) - first] += chord_clip[first:]

        # Warm sub-bass + muted 8th-note rhythmic groove per bar.
        root_hz = midi_to_hz(roots[bar_idx])
        t_bar = np.arange(bar_n, dtype=np.float64) / SAMPLE_RATE
        sub_env = np.ones(bar_n, dtype=np.float64)
        edge = int(round(0.06 * SAMPLE_RATE))
        sub_env[:edge] = np.linspace(0.0, 1.0, edge)
        sub_env[-edge:] = np.linspace(1.0, 0.0, edge)
        sub = (
            0.82 * np.sin(2.0 * math.pi * root_hz * t_bar)
            + 0.18 * np.sin(4.0 * math.pi * root_hz * t_bar)
        )
        sub *= sub_env * 0.28
        sub_layer[start : start + bar_n, 0] += sub
        sub_layer[start : start + bar_n, 1] += sub

        # Muted electronic 8th-note bass pulse + soft studio kick/shaker texture.
        eighth_n = bar_n // 8
        accent_pattern = [0.85, 0.32, 0.55, 0.30, 0.78, 0.35, 0.62, 0.40]
        for step_idx, accent in enumerate(accent_pattern):
            s0 = start + step_idx * eighth_n
            seg_n = min(eighth_n, cycle_n - s0)
            t_st = np.arange(seg_n, dtype=np.float64) / SAMPLE_RATE
            pluck_env = np.exp(-t_st / 0.095) * (1.0 - np.exp(-t_st / 0.004))
            note_hz = root_hz * (2.0 if step_idx % 4 != 0 else 1.0)
            pluck = (
                0.70 * np.sin(2.0 * math.pi * note_hz * t_st)
                + 0.30 * np.sin(4.0 * math.pi * note_hz * t_st)
            ) * pluck_env * accent * 0.22
            pan_l = 0.54 if step_idx % 2 == 0 else 0.46
            pan_r = 1.0 - pan_l
            pulse_layer[s0 : s0 + seg_n, 0] += pluck * pan_l
            pulse_layer[s0 : s0 + seg_n, 1] += pluck * pan_r

            # Soft muted kick thump on beats 1 and 3 (steps 0 and 4).
            if step_idx in (0, 4):
                kick_n = min(int(round(0.11 * SAMPLE_RATE)), seg_n)
                tk = np.arange(kick_n, dtype=np.float64) / SAMPLE_RATE
                freq_sweep = 46.0 + 68.0 * np.exp(-tk / 0.022)
                phase = 2.0 * math.pi * np.cumsum(freq_sweep) / SAMPLE_RATE
                kick = np.sin(phase) * np.exp(-tk / 0.045) * 0.24
                pulse_layer[s0 : s0 + kick_n, 0] += kick
                pulse_layer[s0 : s0 + kick_n, 1] += kick

            # Micro-texture brushed tick on off-beats (steps 2 and 6), tucked very low.
            if step_idx in (2, 6):
                hat_n = min(int(round(0.024 * SAMPLE_RATE)), seg_n)
                th = np.arange(hat_n, dtype=np.float64) / SAMPLE_RATE
                noise = rng.normal(0.0, 1.0, (hat_n, 2))
                hat = _butter_bandpass(noise, 4200.0, 7400.0, order=2)
                hat *= np.exp(-th / 0.008)[:, None] * 0.028
                pulse_layer[s0 : s0 + hat_n] += hat

    # Tile twice before filtering and take second half so loop seam is phase-continuous.
    pad_tiled = np.vstack([pad_raw, pad_raw])
    dark_pad = _butter_lowpass(pad_tiled, 440.0, order=3)[cycle_n:] + sub_layer
    open_pad = _butter_lowpass(pad_tiled, 1050.0, order=3)[cycle_n:] + sub_layer

    pulse_tiled = np.vstack([pulse_layer, pulse_layer])
    pulse_clean = _butter_lowpass(pulse_tiled, 580.0, order=2)[cycle_n:]
    # Preserve the faint brushed off-beat texture above the bass pulse filter.
    hat_air = _butter_highpass(pulse_tiled, 3800.0, order=2)[cycle_n:] * 0.65
    pulse_final = pulse_clean + hat_air
    return dark_pad, open_pad, pulse_final


def synthesize_underscore_bed(out_path: Path, duration_s: float = UNDERSCORE_DURATION_S) -> None:
    """Build a 430s continuous dark-electronic bed with chapter-aware energy arc."""
    rng = np.random.default_rng(20260606)
    dark_c, open_c, pulse_c = _render_underscore_cycle(rng)
    dark_f = dark_c.astype(np.float32)
    open_f = open_c.astype(np.float32)
    pulse_f = pulse_c.astype(np.float32)
    cycle_n = len(dark_f)
    total_n = int(round(duration_s * SAMPLE_RATE))

    # Build smooth piecewise-linear macro curves (Hook -> Workflows -> Tour -> CTA).
    knots_t = np.array([0.0, 79.0, 83.0, 293.0, 297.0, 339.0, 343.0, duration_s])
    bright_k = np.array([0.62, 0.62, 0.22, 0.22, 0.48, 0.48, 0.58, 0.58])
    pulse_k = np.array([0.92, 0.92, 0.58, 0.58, 0.80, 0.80, 0.88, 0.88])

    mix = np.empty((total_n, 2), dtype=np.float32)
    for start in range(0, total_n, cycle_n):
        end = min(total_n, start + cycle_n)
        n = end - start
        t_chunk = (np.arange(start, end, dtype=np.float64)) / SAMPLE_RATE
        lfo = (0.5 + 0.5 * np.sin(2.0 * math.pi * t_chunk / 18.46)).astype(np.float32)
        br = np.interp(t_chunk, knots_t, bright_k).astype(np.float32) + 0.18 * lfo
        br = np.clip(br, 0.0, 1.0)
        pg = np.interp(t_chunk, knots_t, pulse_k).astype(np.float32)
        mix[start:end] = (
            dark_f[:n] * (1.0 - br)[:, None]
            + open_f[:n] * br[:, None]
            + pulse_f[:n] * pg[:, None]
        )

    # High-pass + gentle vocal-clarity scoop in chunk-safe float64->float32 pass.
    sos_hp = signal.butter(2, 32.0, btype="highpass", fs=SAMPLE_RATE, output="sos")
    sos_bp = signal.butter(2, [1400.0, 3600.0], btype="bandpass", fs=SAMPLE_RATE, output="sos")
    mix = signal.sosfilt(sos_hp, mix, axis=0).astype(np.float32)
    mid = signal.sosfilt(sos_bp, mix, axis=0).astype(np.float32)
    mix -= 0.35 * mid
    del mid

    # Crisp 80ms fade-in (zero dead air at 00:00.0) and clean 1.5s fade-out at end.
    fade_in = int(round(0.08 * SAMPLE_RATE))
    fade_out = int(round(1.50 * SAMPLE_RATE))
    mix[:fade_in] *= np.linspace(0.15, 1.0, fade_in, dtype=np.float32)[:, None]
    mix[-fade_out:] *= np.linspace(1.0, 0.0, fade_out, dtype=np.float32)[:, None]

    # Master to -18.0 dBFS RMS (-3.0 dBFS ceiling) so Phase 4 sidechain ducking has rich headroom.
    rms = float(np.sqrt(np.mean(mix.astype(np.float64) ** 2) + 1e-18))
    gain = np.float32((10.0 ** (-18.0 / 20.0)) / rms)
    mix *= gain
    ceiling = np.float32(10.0 ** (-3.0 / 20.0))
    if float(np.max(np.abs(mix))) > float(ceiling):
        mix = ceiling * np.tanh(mix / ceiling)
    _save_stereo_wav(mix, out_path)


def synthesize_sting_outro(out_path: Path, duration_s: float = STING_DURATION_S) -> None:
    """Synthesize the exact 2.00s Signal Gold closing D-major-9 synth resolve."""
    n = int(round(duration_s * SAMPLE_RATE))
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE

    # Resolve the D minor underscore into a luminous, confident D major 9 chord.
    voicing = [38, 45, 50, 54, 57, 61, 64, 69]  # D2 A2 D3 F#3 A3 C#4 E4 A4
    left = np.zeros(n, dtype=np.float64)
    right = np.zeros(n, dtype=np.float64)

    for idx, note in enumerate(voicing):
        hz = midi_to_hz(note)
        det_l = 2.0 ** ((-4.5 if idx % 2 == 0 else 3.2) / 1200.0)
        det_r = 2.0 ** ((4.5 if idx % 2 == 0 else -3.2) / 1200.0)
        # Stagger high shimmer notes gently by a few ms for a golden bloom.
        onset_s = 0.0 if idx < 3 else 0.015 * (idx - 2)
        dt = np.maximum(0.0, t - onset_s)
        decay_tau = 0.72 if idx < 4 else 0.56
        env = (1.0 - np.exp(-dt / 0.018)) * np.exp(-dt / decay_tau)
        env = np.where(t >= onset_s, env, 0.0)
        weight = 0.34 if idx < 2 else (0.22 if idx < 5 else 0.14)
        left += weight * _bandlimited_warm_osc(t, hz * det_l, idx * 0.7) * env
        right += weight * _bandlimited_warm_osc(t, hz * det_r, idx * 1.1) * env

    # Tactile sub-anchor impact on logo scale-in (t=0.00s).
    freq_sweep = 48.0 + 75.0 * np.exp(-t / 0.025)
    phase = 2.0 * math.pi * np.cumsum(freq_sweep) / SAMPLE_RATE
    sub_hit = np.sin(phase) * np.exp(-t / 0.14) * (1.0 - np.exp(-t / 0.004)) * 0.48
    left += sub_hit
    right += sub_hit

    stereo = np.column_stack([left, right])
    stereo = _butter_lowpass(stereo, 4200.0, order=2)
    stereo = _butter_highpass(stereo, 34.0, order=2)

    # Guarantee smooth natural decay to exact silence by 2.000s.
    tail_fade = int(round(0.32 * SAMPLE_RATE))
    stereo[-tail_fade:] *= (0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, tail_fade))))[:, None]

    # Peak around -2.0 dBFS (~ -16 dBFS RMS), safely below -1.1 dBFS brickwall ceiling.
    mastered = _normalize_rms_and_ceiling(stereo, target_rms_dbfs=-16.0, ceiling_dbfs=-2.0)
    _save_stereo_wav(mastered, out_path)


def synthesize_sfx_library(sfx_dir: Path) -> list[Path]:
    """Generate restrained, modern studio UI SFX assets."""
    sfx_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(7711)
    outputs: list[Path] = []

    # 1. click.wav — soft tactile pointer click (0.08s)
    n = int(round(0.08 * SAMPLE_RATE))
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    freq = 540.0 + 980.0 * np.exp(-t / 0.0045)
    ph = 2.0 * math.pi * np.cumsum(freq) / SAMPLE_RATE
    click = (
        np.sin(ph) * np.exp(-t / 0.008)
        + 0.35 * np.sin(2.0 * math.pi * 240.0 * t) * np.exp(-t / 0.015)
    )
    click_st = _normalize_peak(np.column_stack([click, click]), -6.0)
    p_click = sfx_dir / "click.wav"
    _save_stereo_wav(click_st, p_click)
    outputs.append(p_click)

    # 2. keytick.wav — understated mechanical keystroke tick (0.06s)
    n = int(round(0.06 * SAMPLE_RATE))
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    burst = _butter_bandpass(rng.normal(0.0, 1.0, (n, 2)), 2000.0, 4800.0, order=2)
    burst *= np.exp(-t / 0.0045)[:, None]
    thock = np.sin(2.0 * math.pi * 340.0 * t) * np.exp(-t / 0.011) * 0.45
    keytick = burst * 0.85 + np.column_stack([thock, thock])
    keytick = _normalize_peak(keytick, -6.0)
    p_key = sfx_dir / "keytick.wav"
    _save_stereo_wav(keytick, p_key)
    outputs.append(p_key)

    # 3. snap.wav — clean magnetic workspace collapse snap (0.18s)
    n = int(round(0.18 * SAMPLE_RATE))
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    transient = _butter_bandpass(rng.normal(0.0, 1.0, (n, 2)), 1400.0, 3800.0, order=2)
    transient *= np.exp(-t / 0.007)[:, None] * 0.55
    ping_l = np.sin(2.0 * math.pi * 587.33 * t) * np.exp(-t / 0.055)
    ping_r = np.sin(2.0 * math.pi * 589.20 * t) * np.exp(-t / 0.055)
    body = np.sin(2.0 * math.pi * 146.83 * t) * np.exp(-t / 0.032) * 0.65
    snap = transient + np.column_stack([ping_l * 0.45 + body, ping_r * 0.45 + body])
    snap[-int(0.02 * SAMPLE_RATE) :] *= np.linspace(1.0, 0.0, int(0.02 * SAMPLE_RATE))[:, None]
    snap = _normalize_peak(snap, -5.0)
    p_snap = sfx_dir / "snap.wav"
    _save_stereo_wav(snap, p_snap)
    outputs.append(p_snap)

    # 4. speed_hum.wav — light modern time-ramp pulse texture for SpeedBadge (4.00s)
    n = int(round(4.00 * SAMPLE_RATE))
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    # Gentle 16th-note airy harmonic shimmer in D minor (A3 + D4 + E4).
    pulse_hz = 6.5
    pulse_env = 0.55 + 0.45 * np.sin(2.0 * math.pi * pulse_hz * t)
    hum_l = (
        0.42 * np.sin(2.0 * math.pi * 220.0 * t)
        + 0.34 * np.sin(2.0 * math.pi * 293.66 * t)
        + 0.24 * np.sin(2.0 * math.pi * 329.63 * t)
    ) * pulse_env
    hum_r = (
        0.42 * np.sin(2.0 * math.pi * 220.8 * t + 0.4)
        + 0.34 * np.sin(2.0 * math.pi * 294.2 * t + 0.7)
        + 0.24 * np.sin(2.0 * math.pi * 330.3 * t + 1.1)
    ) * pulse_env
    hum = _butter_lowpass(np.column_stack([hum_l, hum_r]), 1200.0, order=2)
    edge = int(round(0.15 * SAMPLE_RATE))
    hum[:edge] *= np.linspace(0.0, 1.0, edge)[:, None]
    hum[-edge:] *= np.linspace(1.0, 0.0, edge)[:, None]
    hum = _normalize_rms_and_ceiling(hum, target_rms_dbfs=-20.0, ceiling_dbfs=-6.0)
    p_hum = sfx_dir / "speed_hum.wav"
    _save_stereo_wav(hum, p_hum)
    outputs.append(p_hum)

    # 5. alert_c1.wav — dry, understated two-tone deadpan red-flag chime for scene_23 (0.45s)
    n = int(round(0.45 * SAMPLE_RATE))
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    # Two dry electric-bell notes (Eb4 -> A3, crisp tritone step) with short decay.
    t1 = t
    e1 = (1.0 - np.exp(-t1 / 0.003)) * np.exp(-t1 / 0.085)
    n1 = (
        0.78 * np.sin(2.0 * math.pi * 311.13 * t1)
        + 0.22 * np.sin(2.0 * math.pi * 622.25 * t1)
    ) * e1
    t2 = np.maximum(0.0, t - 0.115)
    e2 = np.where(t >= 0.115, (1.0 - np.exp(-t2 / 0.003)) * np.exp(-t2 / 0.135), 0.0)
    n2 = (
        0.80 * np.sin(2.0 * math.pi * 220.0 * t2)
        + 0.20 * np.sin(2.0 * math.pi * 440.0 * t2)
    ) * e2
    alert = np.column_stack([n1 * 0.85 + n2, n1 * 0.82 + n2 * 0.98])
    alert = _butter_lowpass(alert, 2400.0, order=2)
    alert[-int(0.03 * SAMPLE_RATE) :] *= np.linspace(1.0, 0.0, int(0.03 * SAMPLE_RATE))[:, None]
    alert = _normalize_peak(alert, -5.0)
    p_alert = sfx_dir / "alert_c1.wav"
    _save_stereo_wav(alert, p_alert)
    outputs.append(p_alert)

    # 6. card_tick.wav — soft subtle tick for capability cards / bullet reveals (0.09s)
    n = int(round(0.09 * SAMPLE_RATE))
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    tick = (
        0.65 * np.sin(2.0 * math.pi * 440.0 * t) * np.exp(-t / 0.016)
        + 0.35 * np.sin(2.0 * math.pi * 880.0 * t) * np.exp(-t / 0.009)
    )
    card_st = _normalize_peak(np.column_stack([tick, tick]), -7.0)
    p_card = sfx_dir / "card_tick.wav"
    _save_stereo_wav(card_st, p_card)
    outputs.append(p_card)

    return outputs


def _run_cmd(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr.strip()}"
        )
    return proc


def verify_wav_file(path: Path) -> dict[str, Any]:
    """Verify non-zero WAV integrity, duration, and loudness via ffprobe + ffmpeg."""
    probe = _run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration,size:stream=sample_rate,channels",
            "-of",
            "json",
            str(path),
        ]
    )
    info = json.loads(probe.stdout)
    duration_s = round(float(info["format"]["duration"]), 3)
    size_bytes = int(info["format"]["size"])
    stream = info["streams"][0]

    vol = _run_cmd(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ]
    )
    mean_m = MEAN_VOL_RE.search(vol.stderr)
    max_m = MAX_VOL_RE.search(vol.stderr)
    mean_db = round(float(mean_m.group(1)), 2) if mean_m else -99.0
    max_db = round(float(max_m.group(1)), 2) if max_m else -99.0

    if size_bytes <= 0 or duration_s <= 0:
        raise RuntimeError(f"Corrupted or empty WAV: {path}")
    if max_db > -1.0:
        raise RuntimeError(f"Clipped audio peak ({max_db} dBFS > -1.0 dBFS) in {path}")

    return {
        "file": str(path),
        "duration_s": duration_s,
        "sample_rate_hz": int(stream["sample_rate"]),
        "channels": int(stream["channels"]),
        "size_bytes": size_bytes,
        "mean_volume_dbfs": mean_db,
        "max_volume_dbfs": max_db,
    }


def update_manifest_music(manifest_path: Path, music_stats: dict[str, Any]) -> None:
    """Merge verified music & SFX metadata cleanly into audio-manifest.json."""
    if manifest_path.is_file():
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        data = {"schema_version": "1.0"}
    data["music_and_sfx"] = music_stats
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Synthesize underscore bed, Signal Gold outro sting, and UI SFX."
    )
    parser.add_argument("--audio-dir", type=Path, default=DEFAULT_AUDIO_DIR)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--duration", type=float, default=UNDERSCORE_DURATION_S)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    audio_dir: Path = args.audio_dir
    sfx_dir = audio_dir / "sfx"

    underscore_path = audio_dir / "underscore_bed.wav"
    sting_path = audio_dir / "sting_outro.wav"

    print(
        f"[music] Synthesizing {args.duration:.0f}s dark-electronic underscore bed...",
        flush=True,
    )
    synthesize_underscore_bed(underscore_path, duration_s=args.duration)

    print(f"[music] Synthesizing {STING_DURATION_S:.2f}s Signal Gold outro sting...", flush=True)
    synthesize_sting_outro(sting_path, duration_s=STING_DURATION_S)

    print("[sfx]   Synthesizing UI SFX library...", flush=True)
    sfx_paths = synthesize_sfx_library(sfx_dir)

    music_stats: dict[str, Any] = {
        "key": "D minor 9 (resolves to D major 9 on sting_outro)",
        "bpm": BPM,
        "underscore_bed": verify_wav_file(underscore_path),
        "sting_outro": verify_wav_file(sting_path),
        "sfx": {},
    }
    for sfx_path in sfx_paths:
        music_stats["sfx"][sfx_path.name] = verify_wav_file(sfx_path)

    for label, entry in [
        ("underscore_bed.wav", music_stats["underscore_bed"]),
        ("sting_outro.wav", music_stats["sting_outro"]),
    ]:
        print(
            f"[ok]    {label:18s}: {entry['duration_s']:6.2f}s | "
            f"mean {entry['mean_volume_dbfs']:5.1f} dBFS | "
            f"peak {entry['max_volume_dbfs']:5.1f} dBFS",
            flush=True,
        )
    for name, entry in music_stats["sfx"].items():
        print(
            f"[ok]    sfx/{name:14s}: {entry['duration_s']:6.3f}s | "
            f"mean {entry['mean_volume_dbfs']:5.1f} dBFS | "
            f"peak {entry['max_volume_dbfs']:5.1f} dBFS",
            flush=True,
        )

    update_manifest_music(args.manifest, music_stats)
    print(f"\nUpdated music_and_sfx metadata in {args.manifest}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
