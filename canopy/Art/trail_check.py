"""Verify the two linked mesh levels used at Canopy's street and waterline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Tools.meshcheck import VERTEX, decode_header  # noqa: E402

FAMILIES = {
    "Douglas fir": 8,
    "Bay maple slope": 4,
    "Bay maple walk": 8,
    "Bay sapling": 3,
    "Groundcover": 4,
    "Wild bramble": 4,
    "Ground flora grass": 2,
    "Ground flora ferns": 2,
    "Ground flora scrub": 2,
}
KEYS = {f"{family} {i}" for family, n in FAMILIES.items() for i in range(n)}


def survey(path, close):
    document, start, _ = decode_header(path)
    if close and (
        len(document["groups"]) != len(KEYS)
        or document.get("nodes")
        or document.get("anchors")
    ):
        raise ValueError("Unexpected placement or rig in the near library")
    data = {}
    with path.open("rb") as f:
        f.seek(start)
        for group in document["groups"]:
            name = group["name"]
            if name not in KEYS:
                f.seek(VERTEX.itemsize * group["vertices"] + 4 * group["indices"], 1)
                continue
            if (
                name in data
                or group["glass"]
                or group["vertices"] > 100_000
                or group["indices"] > 300_000
            ):
                raise ValueError(f"Invalid woodland part {name}")
            verts = np.fromfile(f, dtype=VERTEX, count=group["vertices"])
            f.seek(4 * group["indices"], 1)
            points = verts["xyz"].astype(float) * 0.01
            low = points.min(0)
            bounds = np.stack((low, points.max(0)))
            roots = points[points[:, 2] < low[2] + 1e-5]
            roots = np.unique(roots.round(5), axis=0)
            placements = group["instances"]
            if not placements or any(row["node"] != -1 for row in placements):
                raise ValueError(f"Moving woodland instance {name}")
            if close and len(placements) != 1:
                raise ValueError(f"Extra placement in detail grid {name}")
            data[name] = bounds, roots, group["indices"] // 3, len(placements)
    if set(data) != KEYS:
        raise ValueError("Missing linked woodland meshes")
    return data


def verify(scene):
    district = survey(scene / "redwood.cny", False)
    nearby = survey(scene / "trail.cny", True)
    worst = triangles = placed = 0
    for name in sorted(KEYS):
        a, old_roots, base, instances = district[name]
        b, new_roots, high, _ = nearby[name]
        error = float(np.abs(a - b).max())
        if not (error <= 0.0001 and base < high <= 40_000):
            raise ValueError(f"Near detail changed the envelope or budget of {name}")
        if old_roots.shape != new_roots.shape or not np.allclose(
            old_roots, new_roots, atol=1e-4, rtol=0
        ):
            raise ValueError(f"Lowest root shifted in {name}")
        worst = max(worst, error)
        triangles += high
        placed += instances
    return dict(
        prototypes=len(KEYS),
        placed=placed,
        triangles=triangles,
        maximum_extent_error_mm=round(worst * 1000, 7),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("scene", type=Path)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    report = json.dumps(verify(args.scene), indent=2)
    if args.out:
        with args.out.open("x", encoding="utf-8") as file:
            file.write(report + "\n")
    print(report)
