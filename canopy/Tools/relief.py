"""Make tileable material fields offline. Each tile takes one filtered sample in UE."""

from pathlib import Path

import numpy as np
from PIL import Image


def field(size, wood):
    rng = np.random.default_rng(419 if wood else 153)

    def noise(x, y):
        # Extend the lattice through all four edges before bicubic reconstruction.
        samples = rng.random((y, x), dtype=np.float32) - 0.5
        tile = Image.fromarray(np.pad(samples, 2, mode="wrap"))
        return np.asarray(
            tile.resize((size, size), Image.Resampling.BICUBIC, box=(2, 2, x + 2, y + 2))
        )

    if wood:
        # Long fibres deflect together around knots. An integral number of
        # annual rings across the sheet keeps the colour and its slopes periodic.
        phase = np.arange(size, dtype=np.float32)[None, :] * (np.pi * 2 * 73 / size)
        bend = noise(9, 4)
        phase = phase + 21 * bend + 4 * noise(33, 7) + 0.65 * noise(157, 26)
        rings = np.sin(phase) * 0.13 + np.sin(phase * 2) * 0.055
        rings -= np.maximum(np.cos(phase) - 0.87, 0) * 1.4
        fibre = noise(size // 3, 54)
        relief = rings + fibre * 0.38 + noise(size, 193) * 0.12
        tone = rings + fibre * 0.19 + bend * 0.31
        gloss = relief * 0.51 + noise(92, 12) * 0.21
    else:
        matrix = noise(29, 29)
        aggregate = noise(163, 163)
        grit = noise(size // 2, size // 2)
        pores = np.maximum(0.0, noise(512, 512) - 0.31) * 1.81
        relief = 0.35 * aggregate + 0.22 * grit - pores
        tone = 0.2 * matrix + 0.28 * aggregate + 0.25 * grit - pores
        gloss = 0.29 * matrix - relief * 0.63 + 0.22 * grit

    def pack(a):
        return np.clip(a * 255 + 128, 0, 255).astype(np.uint8)

    # Linear BGRA8 source. R/G are signed surface slopes, B modulates pigment,
    # A varies roughness. Averaging the slopes in the mip chain removes shimmer.
    pixels = np.empty((size, size, 4), dtype=np.uint8)
    pixels[:, :, 0] = pack(tone)
    for axis in (0, 1):
        slope = np.roll(relief, 1, axis) - np.roll(relief, -1, axis)
        pixels[:, :, 1 + axis] = pack(slope * 1.24)
    pixels[:, :, 3] = pack(gloss)
    return pixels


def main():
    directory = Path(__file__).resolve().parents[1] / "Intermediate" / "Relief"
    directory.mkdir(parents=True, exist_ok=True)
    for name, size in (("Timber", 4096), ("Mineral", 2048)):
        field(size, name == "Timber").tofile(directory / f"{name}.bgra")


if __name__ == "__main__":
    main()
