"""Fit and export a small temporal convolutional network on a CPU."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import numpy as np
import torch
from torch import nn

from dodaios.plugins.wake.dodaios_provider import WINDOW, features, predict


def example(clips: dict, rng: np.random.Generator) -> tuple[np.ndarray, bool]:
    label = rng.choice(["target", "close", "other", "noise"], p=[0.35, 0.32, 0.21, 0.12])
    x = np.zeros(WINDOW, dtype=np.float32)
    if label != "noise":
        voice = clips[label][rng.integers(len(clips[label]))]
        # Speaker size, distance, microphone response and one early reflection.
        voice = np.interp(
            np.arange(0, len(voice), rng.uniform(0.86, 1.16)), np.arange(len(voice)), voice
        ).astype(np.float32)
        voice[1:] += rng.uniform(-0.55, 0.8) * voice[:-1]
        delay = rng.integers(100, 1450)
        voice[delay:] += rng.uniform(-0.35, 0.45) * voice[:-delay]
        end = WINDOW - rng.integers(-300, 3300)
        if label != "target" and rng.random() < 0.6:
            end = rng.integers(4000, WINDOW + len(voice) - 3000)
        start = end - len(voice)
        x[max(start, 0) : min(end, WINDOW)] = voice[
            max(-start, 0) : len(voice) - max(end - WINDOW, 0)
        ]
        if rng.random() < 0.4:
            other = clips["other"][rng.integers(len(clips["other"]))]
            count = min(max(start, 0), len(other))
            if count:
                x[:count] += other[-count:] * rng.uniform(0.1, 1)
            if end < WINDOW:
                x[end : end + len(other)] += other[: WINDOW - end] * rng.uniform(0.1, 1)
    noise = rng.standard_normal(WINDOW, dtype=np.float32)
    kind = rng.integers(6)
    if kind == 1:
        noise = np.cumsum(noise)
        noise -= noise.mean()
    elif kind == 2:
        noise = np.convolve(noise, np.ones(rng.integers(3, 60)), mode="same")
    elif kind == 3:
        for i in rng.integers(0, WINDOW - 600, rng.integers(2, 20)):
            noise[i : i + 600] *= rng.uniform(2, 45)
    elif kind >= 4:
        t = np.arange(WINDOW) / 16000
        for freq in rng.uniform(45, 3200, rng.integers(1, 8)):
            noise += rng.uniform(0.25, 10) * np.sin(2 * np.pi * freq * t)
        if rng.random() < 0.5:
            noise[: rng.integers(1, WINDOW)] *= rng.uniform(0.01, 1)
    level = max(0.01, np.sqrt(np.mean(x**2)))
    x += noise * (level * 10 ** (-rng.uniform(4, 50) / 20) / noise.std())
    x *= rng.uniform(0.04, 0.98) / max(np.abs(x).max(), 0.001)
    return x, label == "target"


def dataset(path: Path, rng: np.random.Generator, count: int) -> tuple[torch.Tensor, torch.Tensor]:
    clips: dict[str, list[np.ndarray]] = {"target": [], "close": [], "other": []}
    with np.load(path, allow_pickle=False) as data:
        for name in data.files:
            clips[name.split("_")[0]].append(data[name])
    rows = []
    labels = []
    for _ in range(count // 64):
        audio, target = zip(*(example(clips, rng) for _ in range(64)), strict=True)
        rows.append(features(np.stack(audio)))
        labels.extend(target)
    return torch.from_numpy(np.concatenate(rows)).transpose(1, 2).contiguous(), torch.Tensor(labels)


def train(path: Path, output: Path) -> None:
    torch.set_num_threads(3)
    torch.manual_seed(20261212)
    torch.use_deterministic_algorithms(True)
    rng = np.random.default_rng(20261212)
    model = nn.Sequential(
        nn.Conv1d(32, 48, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool1d(2),
        nn.Conv1d(48, 64, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool1d(2),
        nn.Conv1d(64, 64, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool1d(2),
        nn.Dropout(0.25),
        nn.Flatten(),
        nn.Linear(512, 1),
    )
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.002)
    loss_fn = nn.BCEWithLogitsLoss()
    print("Generating 32768 augmented windows", flush=True)
    sounds, labels = dataset(path, rng, 32768)
    for epoch in range(18):
        losses = []
        if epoch in (11, 15):
            optimizer.param_groups[0]["lr"] *= 0.35
        for indices in torch.randperm(len(labels)).split(128):
            optimizer.zero_grad()
            loss = loss_fn(model(sounds[indices]).flatten(), labels[indices])
            loss.backward()
            optimizer.step()
            losses.append(loss.item())
        print(epoch + 1, np.mean(losses), flush=True)

    params = {}
    model.eval()
    for i, layer in enumerate((model[0], model[3], model[6], model[-1])):
        params[f"w{i}"] = (
            layer.weight.detach().numpy().reshape(layer.out_channels if i < 3 else 1, -1).T.copy()
        )
        params[f"b{i}"] = layer.bias.detach().numpy()
    # Verify channel order, pooling and the final flatten on real windows.
    weights = [(params[f"w{i}"], params[f"b{i}"]) for i in range(4)]
    reference = torch.sigmoid(model(sounds[:128])).detach().numpy().ravel()
    exported = [predict(x.numpy().T, weights) for x in sounds[:128]]
    np.testing.assert_allclose(exported, reference, atol=1e-5)
    np.savez(output, **params)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix(".sha256").write_text(digest + "\n", encoding="ascii")
    print(output, digest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    train(args.corpus, args.output)
