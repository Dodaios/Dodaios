"""Audit the native foot planner on actual CNY7 stairs. No rendering.

Build Tools/walk_samples.cpp in a temporary directory, from a developer shell:
    cl /std:c++17 /O2 /EHsc /LD <project>/Tools/walk_samples.cpp /Fe:walk.dll
    # or c++ -std=c++17 -shared -fPIC -O2 <project>/Tools/walk_samples.cpp -o walk.so
Run blender -b --factory-startup --python-exit-code 1 --python Art/walk_check.py
    -- --library <path-to-shared-library> [--fps 60] [--scene Saved/Scene] [--out report.json]
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE / "Tools"))
import meshcheck  # noqa: E402

SPEED = 97.65
DOWN = (0.0, 0.0, -1.0)
RAY = ctypes.CFUNCTYPE(
    ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double
)
ARRAY = np.ctypeslib.ndpointer(dtype=np.float64, ndim=2, flags="C_CONTIGUOUS")


def meshes(path):
    doc, offset, _ = meshcheck.decode_header(path)
    with path.open("rb") as stream:
        stream.seek(offset)
        for group in doc["groups"]:
            v = np.fromfile(stream, meshcheck.VERTEX, group["vertices"])["xyz"]
            f = np.fromfile(stream, "<i4", group["indices"]).reshape(-1, 3)
            for place in group["instances"]:
                m = meshcheck.matrix(place["t"])
                xyz = v @ m[:3, :3].T + m[:3, 3]
                yield group["name"], place["node"], group["glass"], xyz, f


def tree(xyz, faces):
    return BVHTree.FromPolygons(xyz.tolist(), faces.tolist(), all_triangles=True)


class Hall:
    def __init__(self, path):
        self.marks = meshcheck.decode_header(path)[0]["anchors"]
        vertices, faces, survey = [], [], []
        self.labels = []
        start = 0
        for label, node, glass, v, f in meshes(path):
            if node >= 0:
                continue
            tri = v[f]
            use = (
                (tri.max(axis=1) >= [-2200, -1900, -15])
                & (tri.min(axis=1) <= [2200, 1700, 600])
            ).all(axis=1)
            if not use.any():
                continue
            t = tri[use]
            vertices.append(v)
            faces.append(f[use] + start)
            self.labels.extend([label] * len(t))
            if not glass:
                area = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
                # Same top, area and movable-object exclusions as Sight::Add.
                ok = (t[:, :, 2].max(axis=1) >= 1) & ((area * area).sum(axis=1) >= 1800)
                survey.append(f[use][ok] + start)
            start += len(v)
        xyz = np.vstack(vertices)
        self.mesh = tree(xyz, np.vstack(faces))
        self.survey = tree(xyz, np.vstack(survey))

    def height(self, x, y, z):
        p, _, _, _ = self.survey.ray_cast(
            (x, y, z + 8 - 16 * 0.008), DOWN, 16 * (1 - 0.008)
        )
        return z if p is None else float(p.z)

    def poses(self, dll, branch, fps):
        src = [
            self.marks[k]["t"][:3]
            for k in sorted(self.marks)
            if k.startswith(f"Walk{branch}_")
        ]
        points = np.asarray(src, dtype=np.float64)
        rows = np.zeros((fps * 165, 19))
        sample = dll.SampleWalk
        sample.argtypes = [
            ARRAY,
            ctypes.c_int,
            RAY,
            ctypes.c_double,
            ARRAY,
            ctypes.c_int,
        ]
        sample.restype = ctypes.c_int
        count = sample(
            points, len(points), RAY(self.height), SPEED / fps, rows, len(rows)
        )
        assert count > 0
        rows = rows[:count]
        assert np.isfinite(rows).all()
        assert np.allclose(rows[0, 1:], rows[-1, 1:], atol=1.0e-7)
        return rows


def leg(row, j):
    """Solve the 435/410 mm chain in the exported, Y-mirrored world."""
    x, y, z, yaw, pitch = row[9 + j * 5 : 14 + j * 5]
    origin = row[1:4]
    dx, dy, _ = row[4:7]
    mount = np.array([[dy, dx, 0], [-dx, dy, 0], [0, 0, 1]])
    foot = np.array([x, -y, z]) * 0.1
    ankle = origin + mount @ foot
    a, b = math.radians(-yaw), math.radians(-pitch)
    c, s = math.cos(a), math.sin(a)
    k, h = math.cos(b), math.sin(b)
    rot = mount @ np.array([[c, -s * k, s * h], [s, c * k, -c * h], [0, h, k]])

    side = 1 - 2 * j
    hip = np.array([1.6 * math.sin(math.tau * row[7]) + side * 9.4, 0, row[8] * 0.1])
    delta = foot - hip
    d = np.linalg.norm(delta)
    assert 2.51 < d < 84.496, "The solver would clamp a requested contact"
    along = delta / d
    pole = np.array([side * 0.115, 1, 0])
    tangent = pole - along * np.dot(along, pole)
    tangent /= np.linalg.norm(tangent)
    run = 0.5 * (d + (43.5**2 - 41.0**2) / d)
    upper = along * run + tangent * math.sqrt(43.5**2 - run**2)
    lower = delta - upper
    # Mirroring reverses the order of the cross product at the hinge.
    right = np.cross(lower, upper)
    right /= np.linalg.norm(right)
    up = -lower / 41.0
    shin = mount @ np.column_stack((right, np.cross(up, right), up))
    knee = origin + mount @ (hip + upper)
    return ankle, rot, knee, shin, d


class Part:
    def __init__(self, v, faces):
        self.v = v
        self.faces = faces
        self.rim = None
        self.boxes = []
        # Every face belongs to a bounding sphere. Skip exact triangle checks
        # only if the entire limb has provable separation from the hall.
        bins = np.floor(v[faces, 2].mean(axis=1) / 6.0)
        for band in np.unique(bins):
            points = v[faces[bins == band].ravel()]
            centre = (points.min(axis=0) + points.max(axis=0)) * 0.5
            radius = np.linalg.norm(points - centre, axis=1).max() + 0.01
            self.boxes.append((centre, radius))

    def collisions(self, hall, at, orientation):
        for centre, radius in self.boxes:
            if hall.mesh.find_nearest(orientation @ centre + at, radius)[0] is not None:
                world = self.v @ orientation.T + at
                cross = hall.mesh.overlap(tree(world, self.faces))
                return {hall.labels[x] for x, _ in cross}
        return set()

    def shoe_rim(self):
        if self.rim is None:
            triangles = self.v[self.faces]
            pad = triangles[(triangles[:, :, 2] < -9.19).all(axis=1)]
            self.rim = np.unique(
                np.vstack(
                    [
                        a * pad[:, 0] + b * pad[:, 1] + (1 - a - b) * pad[:, 2]
                        for a in np.linspace(0, 1, 9)
                        for b in np.linspace(0, 1 - a, 9)
                    ]
                ),
                axis=0,
            )
        return self.rim


def support_gap(hall, part, ankle, rot):
    # Include the interior of the flat rubber pad. A thin brass strip can
    # support the middle of the sole without touching any perimeter vertex.
    grid = [[x, y, -9.5] for x in (-3.5, 0.0, 3.5) for y in np.linspace(-5.0, 15.4, 23)]
    pad = np.vstack((part.v[part.v[:, 2] < -9.19], grid))
    gap = math.inf
    for p in pad @ rot.T + ankle:
        loc, _, _, _ = hall.mesh.ray_cast((p[0], p[1], p[2] + 2.0), DOWN, 5.0)
        if loc is not None:
            gap = min(gap, p[2] - loc.z)
    if gap > 0.2:
        # A strip can touch the sloping rubber bevel between the two outer
        # vertex rings. Refine the upper bound against those actual faces.
        for p in part.shoe_rim() @ rot.T + ankle:
            _, _, _, distance = hall.mesh.find_nearest(p, gap)
            if distance is not None:
                gap = min(gap, distance)
    assert math.isfinite(gap), "A support foot has left the floor"
    return gap


def opposite(parts, limbs, row):
    """Test shoe/shin pairs across the legs, excluding the shared ankle joint."""
    lateral = np.array([row[5], -row[4], 0])
    intervals = {}
    for key, (point, orientation) in limbs.items():
        projection = parts[key].v @ (orientation.T @ lateral) + point @ lateral
        intervals[key] = (projection.min(), projection.max())
    posed = {}
    for left in ("ankle_l", "knee_l"):
        for right in ("ankle_r", "knee_r"):
            if intervals[left][0] > intervals[right][1]:
                continue
            for key in (left, right):
                if key not in posed:
                    point, orientation = limbs[key]
                    world = parts[key].v @ orientation.T + point
                    posed[key] = (world, world.min(axis=0), world.max(axis=0))
            a, low, high = posed[left]
            b, lo, hi = posed[right]
            if (low > hi).any() or (lo > high).any():
                continue
            if tree(a, parts[left].faces).overlap(tree(b, parts[right].faces)):
                yield left + " / " + right


def run(hall, rows, parts, fps):
    hits = Counter()
    first = {}
    max_drift = 0.0
    fixed = {}
    gaps = []
    heights = []
    reach = 0.0
    for i, r in enumerate(rows):
        support = int((r[7] % 1.0) >= 0.5)
        limbs = {}
        for j, suffix in enumerate(("l", "r")):
            key = "ankle_" + suffix
            ankle, rot, knee, shin, d = leg(r, j)
            limbs[key] = (ankle, rot)
            limbs["knee_" + suffix] = (knee, shin)
            reach = max(reach, d)
            tests = [("knee_" + suffix, knee, shin)]
            if j == support and key in fixed:
                start, orientation = fixed[key]
                max_drift = max(
                    max_drift,
                    np.linalg.norm(ankle - start),
                    np.linalg.norm(rot - orientation),
                )
            else:
                tests.append((key, ankle, rot))
                if j == support:
                    fixed[key] = (ankle, rot)
                    gaps.append(support_gap(hall, parts[key], ankle, rot))
                    heights.append((ankle + rot @ np.array([0, 5.2, -9.5]))[2])
                else:
                    fixed.pop(key, None)
            for part, at, orientation in tests:
                for label in parts[part].collisions(hall, at, orientation):
                    name = part + " / " + label
                    hits[name] += 1
                    first.setdefault(
                        name,
                        dict(
                            frame=i,
                            travel_cm=round(r[0], 3),
                            position_cm=at.round(2).tolist(),
                        ),
                    )
        for name in opposite(parts, limbs, r):
            hits[name] += 1
            first.setdefault(name, dict(frame=i, travel_cm=round(r[0], 3)))
    delta = np.linalg.norm(np.diff(rows[:, 1:4], axis=0), axis=1) * fps
    hip = rows[:, 3] + rows[:, 8] * 0.1
    rise = np.diff(heights)
    return dict(
        samples=len(rows),
        duration_s=round(rows[-1, 0] / SPEED, 3),
        contacts=len(gaps),
        ascending=int((rise > 11.0).sum()),
        descending=int((rise < -11.0).sum()),
        peak_speed_cm_s=round(float(delta.max()), 3),
        min_speed_cm_s=round(float(delta[:-1].min()), 3),
        peak_hip_vspeed_cm_s=round(float(np.max(np.abs(np.diff(hip))) * fps), 3),
        max_leg_extension_mm=round(reach * 10, 3),
        foot_drift_mm=round(max_drift * 10, 6),
        min_gap_mm=round(min(gaps) * 10, 4),
        max_gap_mm=round(max(gaps) * 10, 4),
        intersections=dict(hits),
        first=first,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--library", required=True, type=Path)
    parser.add_argument("--scene", type=Path, default=HERE / "Saved" / "Scene")
    parser.add_argument("--fps", type=int, default=60)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--hall", nargs="+", choices=("campus", "loft"), default=["campus", "loft"]
    )
    parser.add_argument("--branches", nargs="+", choices=("A", "B"), default=["A", "B"])
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    if args.fps < 30:
        parser.error("Use at least 30 Hz.")
    dll = ctypes.CDLL(str(args.library.resolve()))
    parts = {
        name.split(" | ")[1]: Part(v, faces)
        for name, _, _, v, faces in meshes(args.scene / "robots.cny")
        if "ankle" in name or "knee" in name
    }
    report = {}
    for name in args.hall:
        hall = Hall(args.scene / (name + ".cny"))
        for branch in args.branches:
            rows = hall.poses(dll, branch, args.fps)
            result = run(hall, rows, parts, args.fps)
            report[name + branch] = result
            print(name, branch, json.dumps(result), flush=True)
    if args.out:
        args.out.write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
    expected = {"campusA": 40, "campusB": 28, "loftA": 58, "loftB": 28}
    for key, test in report.items():
        assert not test["intersections"], (key, test["first"])
        assert test["ascending"] == test["descending"] == expected[key], key
        assert test["foot_drift_mm"] < 0.01, key
        assert 0.05 < test["min_gap_mm"] <= test["max_gap_mm"] < 4.0, key
        assert (
            test["min_speed_cm_s"] > 0.96 * SPEED
            and test["peak_speed_cm_s"] < 1.04 * SPEED
        ), key


if __name__ == "__main__":
    main()
