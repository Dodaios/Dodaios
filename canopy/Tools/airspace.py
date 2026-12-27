"""Bake a two-metre elevation grid for the flight sandbox into the Kestrel header."""

import base64
import json
import struct
import sys
from pathlib import Path

import numpy as np
from meshcheck import VERTEX, matrix

CELL = 2.0


def district(path):
    size = {"redwood": 1536, "harbor": 1024}.get(path.stem, 544)
    grid = np.zeros((size, size), dtype=np.uint8)

    def mark(points):
        ix = np.floor(points[:, :2] / (100 * CELL) + size / 2).astype(int)
        valid = (ix.min(axis=1) >= 0) & (ix.max(axis=1) < size)
        x, y = ix[valid].T
        z = np.clip(np.ceil(points[valid, 2] / 100), 0, 255).astype("u1")
        np.maximum.at(grid, (y, x), z)

    with path.open("rb") as f:
        _, length = struct.unpack("<4sI", f.read(8))
        doc = json.loads(f.read(length))
        for group in doc["groups"]:
            pos = np.fromfile(f, VERTEX, group["vertices"])["xyz"]
            face = np.fromfile(f, "<u4", group["indices"]).reshape(-1, 3)
            for item in group["instances"]:
                if item["node"] >= 0:
                    continue
                t = matrix(item["t"])
                world = pos @ t[:3, :3].T + t[:3, 3]
                if world[:, 2].max() < 1400:
                    continue
                mark(world)
                # Refine broad roof and ridge triangles. Fine details already
                # occupy adjacent cells and need no extra samples.
                for i in range(0, len(face), 16000):
                    triangles = world[face[i : i + 16000]]
                    high = triangles[:, :, 2].max(axis=1) > 1400
                    wide = np.ptp(triangles[:, :, :2], axis=1).max(axis=1) > 200
                    for a, b, c in triangles[high & wide]:
                        n = int(min(80, np.ceil(max(abs(b - a).max(), abs(c - a).max()) / 170)))
                        if n < 2:
                            continue
                        u, v = np.tril_indices(n + 1)
                        mark(a + (b - a) * ((u - v) / n)[:, None] + (c - a) * (v / n)[:, None])
        for key, row in doc["anchors"].items():
            if key.startswith("Tree_"):
                x, y, z = row["t"][:3]
                mark(
                    np.array(
                        [
                            [x + i * 165, y + j * 165, z + 2350 * row["t"][9]]
                            for i in range(-2, 3)
                            for j in range(-2, 3)
                        ]
                    )
                )
    print(path.stem, int(grid.max()), "m", flush=True)
    return base64.b64encode(grid.tobytes()).decode("ascii")


def bake(folder):
    file = folder / "kestrel.cny"
    with file.open("rb") as f:
        magic, n = struct.unpack("<4sI", f.read(8))
        if magic != b"CNY7":
            raise ValueError("Invalid Kestrel library")
        doc = json.loads(f.read(n))
        body = f.read()
    doc["airspace"] = [
        district(folder / (name + ".cny")) for name in ("redwood", "circuit", "harbor", "mesa")
    ]
    header = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    temporary = file.with_suffix(".tmp")
    temporary.write_bytes(struct.pack("<4sI", magic, len(header)) + header + body)
    temporary.replace(file)


if __name__ == "__main__":
    bake(Path(sys.argv[1]))
