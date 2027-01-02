"""Replay held-out clips and continuous noise through the shipped streaming detector."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np

from dodaios.core.wake_constants import PRODUCTION_WAKE_THRESHOLD
from dodaios.plugins.wake.dodaios_provider import RATE, STRIDE, Detector


def background(rng: np.random.Generator, length: int, kind: int) -> np.ndarray:
    hiss = rng.standard_normal(length)
    t = np.arange(length) / RATE
    if kind == 1:
        hiss = np.convolve(hiss, np.ones(24), mode="same") + 6 * np.sin(2 * np.pi * 100 * t)
    elif kind == 2:
        for i in rng.integers(0, length - 800, 12):
            hiss[i : i + 800] += 18 * rng.standard_normal(800) * np.exp(-np.arange(800) / 120)
    elif kind == 3:
        for freq in rng.uniform(110, 1500, 5):
            hiss += 2 * np.sin(2 * np.pi * freq * t) * np.sin(np.pi * t * freq / 500)
    return hiss / hiss.std()


def room_reverb(rng: np.random.Generator, audio: np.ndarray, rt60: float = 0.40) -> np.ndarray:
    """Pure-NumPy diffuse room impulse response for offline reverb evaluation."""
    ir_len = int(RATE * rt60 * 1.4)
    t = np.arange(ir_len, dtype=np.float64) / RATE
    ir = rng.standard_normal(ir_len) * np.exp(-6.9078 * t / rt60) * 0.12
    ir[0] = 1.0
    for delay_ms, amp in ((8, 0.22), (17, 0.16), (29, 0.12), (43, 0.08)):
        idx = int(delay_ms * RATE / 1000)
        if idx < ir_len:
            ir[idx] += amp
    ir /= np.sqrt(np.sum(ir * ir))
    n_fft = 1 << (len(audio) + ir_len - 1).bit_length()
    out = np.fft.irfft(np.fft.rfft(audio, n_fft) * np.fft.rfft(ir, n_fft), n_fft)
    return out[: len(audio) + int(0.15 * RATE)]


def pcm(audio: np.ndarray) -> bytes:
    return np.clip(audio * 32767, -32768, 32767).astype("<i2").tobytes()


def _count_stream_hits(model: Detector, audio: np.ndarray) -> int:
    model.reset()
    hits = 0
    next_allowed = 0
    for j, score in enumerate(model.feed(pcm(audio))):
        sample = (j + 1) * STRIDE
        if score >= PRODUCTION_WAKE_THRESHOLD and sample >= next_allowed:
            hits += 1
            next_allowed = sample + 2 * RATE
    return hits


def evaluate(path: Path, minutes: int) -> None:
    rng = np.random.default_rng(31241)
    model = Detector()
    total: Counter[str] = Counter()
    hits: Counter[str] = Counter()
    neg_pool: list[np.ndarray] = []
    with np.load(path, allow_pickle=False) as data:
        for name in data.files:
            label, voice, _, _ = name.split("_")
            variant = voice.split("+")[1]
            raw_clip = data[name].astype(np.float64)
            if label != "target":
                neg_pool.append(raw_clip)
            clip = raw_clip * rng.uniform(0.03, 0.8)
            audio = np.pad(clip, (int(rng.integers(3000, 8500)), 6400))
            conditions: list[tuple[str, np.ndarray]] = [
                ("clean", audio),
                (
                    "10",
                    audio
                    + background(rng, len(audio), int(rng.integers(4)))
                    * np.sqrt(np.mean(clip**2))
                    * 10 ** (-10 / 20),
                ),
                ("reverb", room_reverb(rng, audio, rt60=0.40)),
            ]
            for tag, signal in conditions:
                model.reset()
                scores = model.feed(pcm(signal))
                fired = bool(scores) and max(scores) >= PRODUCTION_WAKE_THRESHOLD
                group = f"{label}_{tag}"
                for key in (group, f"{group}_{variant}"):
                    total[key] += 1
                    hits[key] += int(fired)
    print(json.dumps({key: [hits[key], n] for key, n in sorted(total.items())}, indent=2))

    # Reverberant 2-talker babble stream from held-out negative clips (3 minutes).
    if neg_pool:
        babble_len = RATE * 180
        streams = []
        for _ in range(2):
            parts: list[np.ndarray] = []
            cur = 0
            while cur < babble_len:
                seg = neg_pool[int(rng.integers(len(neg_pool)))] * float(rng.uniform(0.15, 0.5))
                gap = np.zeros(int(rng.uniform(0.05, 0.25) * RATE))
                parts.extend([seg, gap])
                cur += len(seg) + len(gap)
            streams.append(np.concatenate(parts)[:babble_len])
        babble = room_reverb(rng, 0.5 * (streams[0] + streams[1]), rt60=0.40)[:babble_len]
        babble_hits = _count_stream_hits(model, babble)
        print(f"{babble_hits} false activations in 3 minutes of reverberant 2-talker babble")

    model.reset()
    noise_hits = 0
    next_allowed = 0
    for i in range(60 * minutes):
        noise = background(rng, RATE, i % 4) * rng.uniform(0.002, 0.12)
        for j, score in enumerate(model.feed(pcm(noise))):
            sample = (i * RATE // STRIDE + j + 1) * STRIDE
            if score >= PRODUCTION_WAKE_THRESHOLD and sample >= next_allowed:
                noise_hits += 1
                next_allowed = sample + 2 * RATE
    print(f"{noise_hits} false activations in {minutes} minutes of continuous noise")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--minutes", type=int, default=60)
    args = parser.parse_args()
    evaluate(args.corpus, args.minutes)
