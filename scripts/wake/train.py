"""Fit and export a small temporal convolutional wake detector on a CPU."""

from __future__ import annotations

import argparse
import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
from scipy.fft import irfft as _irfft
from scipy.fft import rfft as _rfft
from scipy.signal import butter, sosfilt
from torch import nn

from dodaios.plugins.wake.dodaios_provider import RATE, WINDOW, features, predict

CHANNELS = (56, 72, 72)
STAGE1_WINDOWS = 49_152
MINING_POOL_WINDOWS = 49_152
HARD_NEG_KEEP = 4_096
EXTRA_POS_WINDOWS = 4_096
_RIR_FFT_N = 32_768


@dataclass(frozen=True)
class _AugmentBanks:
    """Precomputed DSP banks so augmented windows synthesize quickly on CPU."""

    rir_ffts: np.ndarray  # (N, _RIR_FFT_N // 2 + 1) complex64
    hp_sos: tuple[np.ndarray, ...]
    lp_sos: tuple[np.ndarray, ...]
    rumble_sos: tuple[np.ndarray, ...]
    colored_pools: tuple[np.ndarray, ...]


def _make_colored_pool(rng: np.random.Generator, alpha: float, secs: int = 30) -> np.ndarray:
    n = RATE * secs
    white = rng.standard_normal(n).astype(np.float32)
    spec = _rfft(white)
    freqs = np.fft.rfftfreq(n, 1.0 / RATE).astype(np.float32)
    freqs[0] = 1.0
    spec /= freqs ** (alpha / 2.0)
    spec[0] = 0.0
    out = _irfft(spec, n).astype(np.float32)
    out -= float(np.mean(out))
    return (out / max(float(np.std(out)), 1e-6)).astype(np.float32)


def _make_banks(rng: np.random.Generator, rir_count: int = 256) -> _AugmentBanks:
    """Precompute synthetic RIRs (RT60 0.10-0.75 s), EQ SOS banks, and noise pools."""
    rir_ffts = np.empty((rir_count, _RIR_FFT_N // 2 + 1), dtype=np.complex64)
    for i in range(rir_count):
        rt60 = float(rng.uniform(0.10, 0.75))
        wet = float(rng.uniform(0.15, 0.80))
        length = int(RATE * min(rt60 * 1.35, 1.0))
        t = np.arange(length, dtype=np.float32) / RATE
        decay = np.exp(-6.9078 * t / rt60).astype(np.float32)
        ir = rng.standard_normal(length).astype(np.float32) * decay * wet * 0.25
        ir[0] = 1.0
        for _ in range(int(rng.integers(3, 7))):
            idx = int(rng.uniform(0.004, 0.048) * RATE)
            if idx < length:
                ir[idx] += float(rng.uniform(-0.5, 0.5)) * wet
        ir /= float(np.sqrt(np.sum(ir * ir))) + 1e-8
        rir_ffts[i] = _rfft(ir, n=_RIR_FFT_N).astype(np.complex64)

    nyq = RATE / 2.0
    hp_sos = tuple(
        butter(2, f / nyq, btype="high", output="sos") for f in np.linspace(180, 360, 12)
    )
    lp_sos = tuple(
        butter(2, f / nyq, btype="low", output="sos") for f in np.linspace(2600, 5800, 12)
    )
    rumble_sos = tuple(
        butter(3, f / nyq, btype="low", output="sos") for f in np.linspace(70, 280, 12)
    )
    colored_pools = tuple(_make_colored_pool(rng, a) for a in (1.0, 1.5, 2.0))
    return _AugmentBanks(
        rir_ffts=rir_ffts,
        hp_sos=hp_sos,
        lp_sos=lp_sos,
        rumble_sos=rumble_sos,
        colored_pools=colored_pools,
    )


def _apply_reverb(x: np.ndarray, banks: _AugmentBanks, rng: np.random.Generator) -> np.ndarray:
    ir_fft = banks.rir_ffts[int(rng.integers(len(banks.rir_ffts)))]
    y = _irfft(_rfft(x, n=_RIR_FFT_N) * ir_fft, n=_RIR_FFT_N)
    return y[: len(x)].astype(np.float32)


def _apply_eq(x: np.ndarray, banks: _AugmentBanks, rng: np.random.Generator) -> np.ndarray:
    """Apply microphone / laptop-speaker spectral tilt and band coloration."""
    out = x.copy()
    if len(out) > 1:
        out[1:] += float(rng.uniform(-0.55, 0.80)) * out[:-1]
    mode = int(rng.integers(10))
    if mode < 3:
        sos = banks.hp_sos[int(rng.integers(len(banks.hp_sos)))]
        out = sosfilt(sos, out).astype(np.float32)
    elif mode < 5:
        sos = banks.lp_sos[int(rng.integers(len(banks.lp_sos)))]
        out = sosfilt(sos, out).astype(np.float32)
    return out


def _warp_clip(voice: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    step = float(rng.uniform(0.84, 1.16))
    return np.interp(
        np.arange(0, len(voice), step), np.arange(len(voice)), voice
    ).astype(np.float32)


def _stitch_stream(
    clips: dict[str, list[np.ndarray]],
    rng: np.random.Generator,
    min_len: int,
) -> np.ndarray:
    """Concatenate random negative clips with realistic inter-word gaps."""
    parts: list[np.ndarray] = []
    total = 0
    while total < min_len:
        bucket = "close" if rng.random() < 0.25 else "other"
        seg = _warp_clip(clips[bucket][int(rng.integers(len(clips[bucket])))], rng)
        seg = seg * float(rng.uniform(0.35, 1.0))
        gap = np.zeros(int(rng.uniform(0.0, 0.26) * RATE), dtype=np.float32)
        parts.append(seg)
        parts.append(gap)
        total += len(seg) + len(gap)
    full = np.concatenate(parts)
    if len(full) <= WINDOW:
        return np.pad(full, (0, WINDOW - len(full))).astype(np.float32)
    start = int(rng.integers(0, len(full) - WINDOW + 1))
    return full[start : start + WINDOW].astype(np.float32)


def _slice_colored(banks: _AugmentBanks, rng: np.random.Generator, length: int) -> np.ndarray:
    pool = banks.colored_pools[int(rng.integers(len(banks.colored_pools)))]
    start = int(rng.integers(0, len(pool) - length))
    return pool[start : start + length].copy()


def _procedural_noise(banks: _AugmentBanks, rng: np.random.Generator, length: int) -> np.ndarray:
    """Generate diverse ambient, impulsive, tonal, and low-frequency noises."""
    kind = int(rng.integers(7))
    t = np.arange(length, dtype=np.float32) / RATE
    if kind == 0:
        noise = rng.standard_normal(length).astype(np.float32)
    elif kind == 1:
        noise = _slice_colored(banks, rng, length)
    elif kind == 2:
        raw = _slice_colored(banks, rng, length)
        sos = banks.rumble_sos[int(rng.integers(len(banks.rumble_sos)))]
        noise = sosfilt(sos, raw).astype(np.float32)
        if rng.random() < 0.5:
            f0 = float(rng.choice([50.0, 60.0, 120.0, 180.0]))
            noise += float(rng.uniform(0.3, 1.2)) * np.sin(2 * np.pi * f0 * t)
        mod = 0.5 + 0.5 * np.sin(2 * np.pi * float(rng.uniform(0.4, 3.0)) * t)
        noise = (noise * mod).astype(np.float32)
    elif kind == 3:
        noise = _slice_colored(banks, rng, length) * 0.05
        for pos in rng.integers(0, length - 400, int(rng.integers(3, 18))):
            dur = int(rng.integers(100, 380))
            ct = np.arange(dur, dtype=np.float32) / RATE
            f = float(rng.uniform(150.0, 3600.0))
            click = (
                rng.standard_normal(dur).astype(np.float32) * np.exp(-ct * 260.0)
                + 0.7 * np.sin(2 * np.pi * f * ct) * np.exp(-ct * 180.0)
            )
            noise[pos : pos + dur] += click * float(rng.uniform(2.0, 20.0))
    elif kind == 4:
        noise = _slice_colored(banks, rng, length) * 0.05
        for pos in rng.integers(0, length - 2400, int(rng.integers(1, 5))):
            dur = int(rng.integers(800, 2400))
            ct = np.arange(dur, dtype=np.float32) / RATE
            f = float(rng.uniform(35.0, 150.0))
            thud = np.sin(2 * np.pi * f * ct) * np.exp(-ct * float(rng.uniform(10.0, 35.0)))
            noise[pos : pos + dur] += thud * float(rng.uniform(4.0, 25.0))
    elif kind == 5:
        noise = _slice_colored(banks, rng, length) * 0.04
        for pos in rng.integers(0, length - 4000, int(rng.integers(1, 4))):
            dur = int(rng.integers(1200, 3800))
            ct = np.arange(dur, dtype=np.float32) / RATE
            f0 = float(rng.uniform(90.0, 210.0))
            buzz = np.tanh(2.0 * np.sin(2 * np.pi * f0 * ct))
            turb = rng.standard_normal(dur).astype(np.float32)
            env = np.hanning(dur).astype(np.float32)
            amp = float(rng.uniform(3.0, 18.0))
            noise[pos : pos + dur] += (0.5 * buzz + 0.7 * turb) * env * amp
    else:
        noise = rng.standard_normal(length).astype(np.float32) * 0.05
        for freq in rng.uniform(80.0, 3200.0, int(rng.integers(1, 7))):
            amp = float(rng.uniform(0.3, 6.0))
            decay = np.exp(-t * float(rng.uniform(0.0, 5.0)))
            noise += amp * decay * np.sin(2 * np.pi * float(freq) * t)
        if rng.random() < 0.5:
            noise[: int(rng.integers(1, length))] *= float(rng.uniform(0.01, 1.0))
    noise = noise - float(np.mean(noise))
    std = float(np.std(noise))
    return (noise / std if std > 1e-6 else noise).astype(np.float32)


def _place_with_context(
    voice: np.ndarray,
    clips: dict[str, list[np.ndarray]],
    rng: np.random.Generator,
    *,
    is_target: bool,
) -> np.ndarray:
    """Place a target or close clip into a WINDOW with optional flanking speech."""
    x = np.zeros(WINDOW, dtype=np.float32)
    if is_target:
        end = WINDOW - int(rng.integers(-250, 3400))
    elif rng.random() < 0.6:
        end = int(rng.integers(3600, WINDOW + len(voice) - 2400))
    else:
        end = WINDOW - int(rng.integers(-250, 3400))
    start = end - len(voice)
    x[max(start, 0) : min(end, WINDOW)] = voice[
        max(-start, 0) : len(voice) - max(end - WINDOW, 0)
    ]
    flank_prob = 0.45 if is_target else 0.60
    if rng.random() < flank_prob:
        gap_s = rng.uniform(0.04, 0.25) if is_target else rng.uniform(0.0, 0.15)
        gap = int(gap_s * RATE)
        other = _warp_clip(clips["other"][int(rng.integers(len(clips["other"])))], rng)
        pre_end = max(0, start - gap)
        if pre_end > 0:
            take = min(pre_end, len(other))
            x[pre_end - take : pre_end] += other[-take:] * float(rng.uniform(0.15, 0.85))
        post_start = min(WINDOW, end + gap)
        if post_start < WINDOW:
            other2 = _warp_clip(clips["other"][int(rng.integers(len(clips["other"])))], rng)
            take = min(WINDOW - post_start, len(other2))
            x[post_start : post_start + take] += other2[:take] * float(rng.uniform(0.15, 0.85))
    return x


def example(
    clips: dict[str, list[np.ndarray]],
    banks: _AugmentBanks,
    rng: np.random.Generator,
    *,
    mode: str = "mixed",
) -> tuple[np.ndarray, bool]:
    """Synthesize one labeled 970 ms training window."""
    if mode == "positive":
        label = "target"
    elif mode == "negative":
        label = str(
            rng.choice(["close", "continuous", "babble", "noise"], p=[0.34, 0.28, 0.26, 0.12])
        )
    else:
        label = str(
            rng.choice(
                ["target", "close", "continuous", "babble", "noise"],
                p=[0.22, 0.24, 0.20, 0.18, 0.16],
            )
        )

    if label in ("target", "close"):
        voice = _warp_clip(clips[label][int(rng.integers(len(clips[label])))], rng)
        x = _place_with_context(voice, clips, rng, is_target=(label == "target"))
        x = _apply_eq(x, banks, rng)
        if rng.random() < 0.65:
            x = _apply_reverb(x, banks, rng)
    elif label == "continuous":
        x = _stitch_stream(clips, rng, WINDOW + RATE)
        x = _apply_eq(x, banks, rng)
        if rng.random() < 0.70:
            x = _apply_reverb(x, banks, rng)
    elif label == "babble":
        n_talkers = 2 if rng.random() < 0.65 else 3
        x = np.zeros(WINDOW, dtype=np.float32)
        for _ in range(n_talkers):
            x += _stitch_stream(clips, rng, WINDOW + RATE) * float(rng.uniform(0.35, 1.0))
        x = _apply_eq(x, banks, rng)
        if rng.random() < 0.75:
            x = _apply_reverb(x, banks, rng)
    else:
        x = _procedural_noise(banks, rng, WINDOW)
        if rng.random() < 0.45:
            x = _apply_reverb(x, banks, rng)

    noise = _procedural_noise(banks, rng, WINDOW)
    peak_x = max(float(np.max(np.abs(x))), 1e-6)
    active = np.abs(x) > (0.05 * peak_x)
    ref = x[active] if np.any(active) else x
    level = max(0.01, float(np.sqrt(np.mean(ref * ref))))
    if label == "target":
        low_snr = rng.random() < 0.40
        snr_db = float(rng.uniform(3.0, 16.0) if low_snr else rng.uniform(16.0, 48.0))
    else:
        snr_db = float(rng.uniform(3.0, 48.0))
    if label != "noise":
        x = x + noise * (level * (10.0 ** (-snr_db / 20.0)))
    target_peak = float(10.0 ** rng.uniform(-2.2, -0.01))
    x = x * (target_peak / max(float(np.max(np.abs(x))), 0.001))
    x = np.clip(np.rint(x * 32767.0), -32768.0, 32767.0).astype(np.float32) / 32768.0
    return x, label == "target"


def build_dataset(
    clips: dict[str, list[np.ndarray]],
    banks: _AugmentBanks,
    rng: np.random.Generator,
    count: int,
    *,
    mode: str = "mixed",
) -> tuple[torch.Tensor, torch.Tensor]:
    rows: list[np.ndarray] = []
    labels: list[bool] = []
    for _ in range(count // 64):
        batch = (example(clips, banks, rng, mode=mode) for _ in range(64))
        audio, target = zip(*batch, strict=True)
        rows.append(features(np.stack(audio)))
        labels.extend(target)
    feats = torch.from_numpy(np.concatenate(rows)).transpose(1, 2).contiguous()
    return feats, torch.tensor(labels, dtype=torch.float32)


def _spec_augment(batch: torch.Tensor, gen: torch.Generator) -> torch.Tensor:
    """Gentle frequency/time masking on mel features during training."""
    x = batch.clone()
    bsz, n_mels, n_steps = x.shape
    mask_f = torch.rand(bsz, generator=gen) < 0.25
    for idx in torch.nonzero(mask_f, as_tuple=False).flatten().tolist():
        width = int(torch.randint(1, 3, (1,), generator=gen).item())
        f0 = int(torch.randint(0, n_mels - width, (1,), generator=gen).item())
        x[idx, f0 : f0 + width, :] = x[idx].mean()
    mask_t = torch.rand(bsz, generator=gen) < 0.20
    for idx in torch.nonzero(mask_t, as_tuple=False).flatten().tolist():
        width = int(torch.randint(1, 3, (1,), generator=gen).item())
        t0 = int(torch.randint(0, n_steps - width, (1,), generator=gen).item())
        x[idx, :, t0 : t0 + width] = x[idx].mean()
    return x


def _build_model() -> nn.Sequential:
    c0, c1, c2 = CHANNELS
    return nn.Sequential(
        nn.Conv1d(32, c0, 3, padding=1),
        nn.BatchNorm1d(c0),
        nn.ReLU(),
        nn.MaxPool1d(2),
        nn.Conv1d(c0, c1, 3, padding=1),
        nn.BatchNorm1d(c1),
        nn.ReLU(),
        nn.MaxPool1d(2),
        nn.Dropout(0.15),
        nn.Conv1d(c1, c2, 3, padding=1),
        nn.BatchNorm1d(c2),
        nn.ReLU(),
        nn.MaxPool1d(2),
        nn.Dropout(0.25),
        nn.Flatten(),
        nn.Linear(c2 * 8, 1),
    )


def _fuse_conv_bn(conv: nn.Conv1d, bn: nn.BatchNorm1d) -> tuple[np.ndarray, np.ndarray]:
    """Fold BatchNorm1d into Conv1d so inference stays pure 4-layer NumPy."""
    assert conv.bias is not None and bn.running_mean is not None and bn.running_var is not None
    scale = bn.weight / torch.sqrt(bn.running_var + bn.eps)
    weight = conv.weight * scale[:, None, None]
    bias = (conv.bias - bn.running_mean) * scale + bn.bias
    w_out = weight.detach().numpy().reshape(conv.out_channels, -1).T.copy()
    return w_out, bias.detach().numpy().copy()


def _run_epochs(
    model: nn.Sequential,
    sounds: torch.Tensor,
    labels: torch.Tensor,
    epochs: int,
    lr_start: float,
    lr_end: float,
    gen: torch.Generator,
    tag: str,
) -> None:
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr_start, weight_decay=1e-3)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs, eta_min=lr_end)
    loss_fn = nn.BCEWithLogitsLoss()
    for epoch in range(epochs):
        model.train()
        losses: list[float] = []
        perm = torch.randperm(len(labels), generator=gen)
        for indices in perm.split(128):
            optimizer.zero_grad()
            batch = _spec_augment(sounds[indices], gen)
            loss = loss_fn(model(batch).flatten(), labels[indices])
            loss.backward()
            optimizer.step()
            losses.append(loss.item())
        scheduler.step()
        print(f"{tag} epoch {epoch + 1}/{epochs} loss={np.mean(losses):.5f}", flush=True)


def _mine_hard_negatives(
    model: nn.Sequential,
    clips: dict[str, list[np.ndarray]],
    banks: _AugmentBanks,
    rng: np.random.Generator,
    pool_count: int,
    keep_count: int,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Score a fresh training-only negative pool and retain the hardest confusions."""
    neg_x, neg_y = build_dataset(clips, banks, rng, pool_count, mode="negative")
    model.eval()
    logits_list: list[torch.Tensor] = []
    with torch.no_grad():
        for start in range(0, len(neg_x), 512):
            logits_list.append(model(neg_x[start : start + 512]).flatten())
    logits = torch.cat(logits_list)
    top_idx = torch.topk(logits, keep_count).indices
    n_ge_99 = int((torch.sigmoid(logits) >= 0.99).sum().item())
    print(
        f"Mined {keep_count} hard negatives from {pool_count} pool "
        f"(raw>=0.99 in pool: {n_ge_99}, min kept prob: {torch.sigmoid(logits[top_idx[-1]]):.4f})",
        flush=True,
    )
    return neg_x[top_idx], neg_y[top_idx]


def train(path: Path, output: Path) -> None:
    torch.set_num_threads(3)
    torch.manual_seed(20261227)
    torch.use_deterministic_algorithms(True)
    gen = torch.Generator().manual_seed(20261227)
    rng = np.random.default_rng(20261227)

    clips: dict[str, list[np.ndarray]] = {"target": [], "close": [], "other": []}
    with np.load(path, allow_pickle=False) as data:
        for name in sorted(data.files):
            clips[name.split("_")[0]].append(data[name].astype(np.float32))
    banks = _make_banks(rng, rir_count=256)

    print(f"Generating {STAGE1_WINDOWS} stage-1 augmented windows", flush=True)
    sounds, labels = build_dataset(clips, banks, rng, STAGE1_WINDOWS, mode="mixed")
    model = _build_model()
    _run_epochs(
        model, sounds, labels, epochs=16, lr_start=2.5e-3, lr_end=1.5e-4, gen=gen, tag="stage1"
    )

    print(f"Mining hard negatives from {MINING_POOL_WINDOWS} training-only windows", flush=True)
    hard_x, hard_y = _mine_hard_negatives(
        model, clips, banks, rng, MINING_POOL_WINDOWS, HARD_NEG_KEEP
    )
    extra_pos_x, extra_pos_y = build_dataset(clips, banks, rng, EXTRA_POS_WINDOWS, mode="positive")
    stage2_x = torch.cat([sounds, extra_pos_x, hard_x], dim=0)
    stage2_y = torch.cat([labels, extra_pos_y, hard_y], dim=0)
    _run_epochs(
        model, stage2_x, stage2_y, epochs=8, lr_start=6e-4, lr_end=6e-5, gen=gen, tag="stage2"
    )

    model.eval()
    params: dict[str, np.ndarray] = {}
    conv_bn_pairs = ((model[0], model[1]), (model[4], model[5]), (model[9], model[10]))
    for i, (conv, bn) in enumerate(conv_bn_pairs):
        assert isinstance(conv, nn.Conv1d) and isinstance(bn, nn.BatchNorm1d)
        params[f"w{i}"], params[f"b{i}"] = _fuse_conv_bn(conv, bn)
    linear = model[-1]
    assert isinstance(linear, nn.Linear)
    params["w3"] = linear.weight.detach().numpy().reshape(1, -1).T.copy()
    params["b3"] = linear.bias.detach().numpy().copy()

    # Verify fused Conv+BN channel order, pooling and final flatten on real windows.
    weights = [(params[f"w{i}"], params[f"b{i}"]) for i in range(4)]
    with torch.no_grad():
        reference = torch.sigmoid(model(sounds[:128])).detach().numpy().ravel()
    exported = [predict(x.numpy().T, weights) for x in sounds[:128]]
    np.testing.assert_allclose(exported, reference, atol=1e-5)

    np.savez(output, **params)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix(".sha256").write_text(digest + "\n", encoding="ascii")
    print(f"Exported {output} ({output.stat().st_size} bytes) sha256={digest}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    train(args.corpus, args.output)
