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


def pcm(audio: np.ndarray) -> bytes:
    return np.clip(audio * 32767, -32768, 32767).astype("<i2").tobytes()


def evaluate(path: Path, minutes: int) -> None:
    rng = np.random.default_rng(31241)
    model = Detector()
    total: Counter[str] = Counter()
    hits: Counter[str] = Counter()
    with np.load(path, allow_pickle=False) as data:
        for name in data.files:
            label, voice, _, _ = name.split("_")
            variant = voice.split("+")[1]
            clip = data[name] * rng.uniform(0.03, 0.8)
            audio = np.pad(clip, (rng.integers(3000, 8500), 6400))
            for snr in (None, 10):
                signal = audio
                if snr:
                    noise = background(rng, len(audio), int(rng.integers(4)))
                    signal = audio + noise * np.sqrt(np.mean(clip**2)) * 10 ** (-snr / 20)
                model.reset()
                scores = model.feed(pcm(signal))
                fired = max(scores) >= PRODUCTION_WAKE_THRESHOLD
                group = f"{label}_{snr or 'clean'}"
                for key in (group, f"{group}_{variant}"):
                    total[key] += 1
                    hits[key] += int(fired)
    print(json.dumps({key: [hits[key], n] for key, n in sorted(total.items())}, indent=2))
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
