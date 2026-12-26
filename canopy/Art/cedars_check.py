"""Audit the two interchangeable cedar mesh libraries independently of Blender.

Pass a directory containing cedars.cny and cedars_mid.cny. Use --redwood
to compare against a separate export of the district.
"""

import argparse
from pathlib import Path
import sys

import numpy as np

EXPECTED = {f"Ridge cedar {tier} {i}" for tier in range(4) for i in range(8)}
RANGES = {"cedars": (8000, 13000), "cedars_mid": (1400, 2400)}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def read(path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
    try:
        from meshcheck import VERTEX, KINDS, decode_header
    finally:
        sys.path.pop(0)
    doc, start, _ = decode_header(path)
    samples = {}
    translated = []
    prototype = path.stem in RANGES
    if prototype:
        require(
            not doc.get("anchors") and not doc.get("nodes"), f"Unexpected rig in {path}"
        )
        require(len(doc["groups"]) == len(EXPECTED), f"Unexpected mesh count in {path}")
    with path.open("rb") as f:
        f.seek(start)
        for group in doc["groups"]:
            label = group["name"]
            if not label.startswith("Ridge cedar "):
                f.seek(VERTEX.itemsize * group["vertices"] + 4 * group["indices"], 1)
                continue
            require(
                label in EXPECTED and label not in samples and not group["glass"],
                f"Bad mesh {label}",
            )
            verts = np.fromfile(f, dtype=VERTEX, count=group["vertices"])
            faces = np.fromfile(f, dtype="<u4", count=group["indices"]).reshape(-1, 3)
            pts = verts["xyz"].astype(float) * 0.01
            bark = verts["kind"] == KINDS.index("bark")
            leaf = verts["kind"] == KINDS.index("leaf")
            require(
                (leaf | bark).all() and leaf.any() and bark.any(),
                f"Bad materials in {label}",
            )
            leaf_faces = pts[faces[leaf[faces[:, 0]]]]
            a, b, c = leaf_faces.transpose((1, 0, 2))
            areas = np.linalg.norm(np.cross(a - b, a - c), axis=1) * 0.5
            if prototype:
                lo, hi = RANGES[path.stem]
                require(
                    lo <= len(faces) <= hi,
                    f"Triangle budget in {label} is {len(faces)}",
                )
                require(
                    len(group["instances"]) == 1,
                    f"Unexpected placement count for {label}",
                )
                entry = group["instances"][0]
                t = entry["t"]
                require(
                    entry["node"] == -1 and t[2:] == [0, 0, 0, 0, 1, 1, 1, 1],
                    f"Unexpected transform on {label}",
                )
                for mask in (bark, leaf):
                    require(
                        len(np.unique(verts["rgb"][mask], axis=0)) >= 4,
                        f"Insufficient material variation on {label}",
                    )
                foot = pts[bark & (abs(pts[:, 2]) < 0.0001)]
                require(
                    len(foot) > 0
                    and np.linalg.norm(np.unique(foot, axis=0).mean(0)) < 0.001,
                    f"Root moved on {label}",
                )
                xy = pts[:, :2] + np.array(t[:2]) * 0.01
                for other_min, other_max in translated:
                    require(
                        np.any(xy.max(0) < other_min) or np.any(other_max < xy.min(0)),
                        f"Overlapping display layout at {label}",
                    )
                translated.append((xy.min(0), xy.max(0)))
            samples[label] = {
                "triangles": len(faces),
                "extents": np.r_[
                    pts.min(0),
                    pts.max(0),
                    pts[bark, 2].max(),
                    pts[leaf, 2].min(),
                    pts[leaf, 2].max(),
                ],
                "spray_area": float(np.quantile(areas, 0.95)),
                "foliage": pts[leaf],
            }
    require(set(samples) == EXPECTED, f"Missing cedar mesh in {path}")
    return samples


def shape(points):
    """Directional distances to the crown edge in four horizontal slices."""
    z = points[:, 2]
    h = (z - z.min()) / np.ptp(z)
    angles = np.arange(12) * np.pi / 6.0
    directions = np.stack((np.cos(angles), np.sin(angles)))
    return np.stack(
        [
            (points[(h >= k / 4) & (h <= (k + 1) / 4), :2] @ directions).max(0)
            for k in range(4)
        ]
    )


def verify(directory, landscape):
    original = read(landscape)
    detail = {}
    for tag in RANGES:
        examples = read(directory / (tag + ".cny"))
        counts = []
        errors = []
        ratios = []
        for key, sample in examples.items():
            baseline = original[key]
            counts.append(sample["triangles"])
            gap = float(abs(sample["extents"] - baseline["extents"]).max())
            require(
                gap < 0.002, f"Original root, bole or crown differs on {key} by {gap} m"
            )
            errors.append(gap)
            ratios.append(sample["spray_area"] / baseline["spray_area"])
        require(max(ratios) < 0.42, f"Foliage facets still too coarse in {tag}")
        print(
            f"{tag}: {len(counts)} trees, {min(counts)} to {max(counts)} triangles. Maximum extent error {1000 * max(errors):.4f} mm. Largest P95 leaf area ratio to distant model {max(ratios):.3f}."
        )
        detail[tag] = examples
    changes = []
    for key in EXPECTED:
        a, b = (shape(detail[tag][key]["foliage"]) for tag in RANGES)
        changes.extend((abs(a - b) / max(a.max(), b.max())).ravel())
    require(
        np.quantile(changes, 0.95) < 0.15, "Crown widths are inconsistent across levels"
    )
    print(
        f"{len(changes)} crown cross-sections, P95 radial difference {np.quantile(changes, 0.95):.2%}."
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    cli.add_argument("--redwood", type=Path)
    args = cli.parse_args()
    verify(args.directory, args.redwood or args.directory / "redwood.cny")
