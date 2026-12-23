"""Check the walking surface wherever two ways of the campus meet.

Every path mouth, road mouth and bridge end is marked in the exported scene
("Joint ..."). This audit reads the same .cny files as the game, looks straight
down on the surface around each mark and rejects holes, steps, two stacked
surfaces, a kerb that runs across the way, and objects standing in it.

Run python Tools/jointcheck.py Saved/Scene [--out joints.json]
"""

from __future__ import annotations

import argparse
import json
import sys
import warnings
from dataclasses import dataclass, field
from math import atan2, cos, sin
from pathlib import Path

import numpy as np

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Tools import meshcheck

DISTRICTS = {
    "redwood": ("redwood", "campus", "kestrel"),
    "circuit": ("circuit", "campus", "kestrel"),
    "harbor": ("harbor", "loft", "kestrel"),
    "mesa": ("mesa", "campus", "kestrel"),
}
# The game places the landing deck at this point, see Team.cpp.
PLACES = {"kestrel": (-20.2, 24.7, 18.5)}
PREFIX = "Joint "
CELL = 0.02
REACH = 2.4  # metres checked before and behind each mark
STEP = 0.015  # tallest edge that still reads and walks as one surface
CLOSE = 0.0025  # coplanar layers flicker below this distance
# Edge courses follow a way and must never lie inside another one: packed
# colours of the cedar in the town and the brass at the canyon.
KERBS = ((206, 150, 96), (217, 159, 80))
# A painted road edge may turn with its road, but never crosses a mouth.
LINES = ((176, 170, 158),)
# These stand on their own feet, or belong to the surface they lie on.
MOVING = ("Neighbor_", "Bow spray")


@dataclass
class Joint:
    district: str
    name: str
    x: float
    y: float
    z: float
    heading: float
    width: float
    steps: bool
    mouth: bool
    reach: tuple[float, float]
    faults: list[str] = field(default_factory=list)

    @property
    def way(self) -> tuple[float, float]:
        return cos(self.heading), sin(self.heading)


def joints(folder: Path, district: str) -> list[Joint]:
    """List the marks of a district, in metres with Blender's Y axis."""
    doc = meshcheck.decode_header(folder / f"{district}.cny")[0]
    found = []
    for label, mark in doc["anchors"].items():
        if not label.startswith(PREFIX):
            continue
        t = mark["t"]
        # The exporter mirrors Y, so its rotation about Z turns the other way.
        turn = -2 * atan2(t[5], t[6])
        found.append(
            Joint(
                district,
                label.removeprefix(PREFIX),
                t[0] / 100,
                -t[1] / 100,
                t[2] / 100,
                turn,
                mark["w"],
                mark["h"] % 2 == 1,
                mark["h"] >= 2,
                (t[8], t[7]),
            )
        )
    return sorted(found, key=lambda j: j.name)


def triangles(
    folder: Path, names: tuple[str, ...], marks: list[Joint]
) -> dict[int, list]:
    """Collect the nearby geometry of every joint in one pass over the files."""
    near: dict[int, list] = {k: [] for k in range(len(marks))}
    at = np.array([(j.x, j.y, j.z) for j in marks])
    reach = np.array([max(REACH, *j.reach) + 0.6 + j.width / 2 for j in marks])
    for name in names:
        path = folder / f"{name}.cny"
        doc, offset, _ = meshcheck.decode_header(path)
        with path.open("rb") as stream:
            stream.seek(offset)
            for group in doc["groups"]:
                rows = np.fromfile(stream, meshcheck.VERTEX, group["vertices"])
                faces = np.fromfile(stream, "<i4", group["indices"]).reshape(-1, 3)
                if group["name"].startswith(MOVING):
                    continue
                for place in group.get("instances", ()):
                    if place["node"] >= 0:
                        continue
                    m = meshcheck.matrix(place["t"])
                    p = (rows["xyz"] @ m[:3, :3].T + m[:3, 3]) / 100
                    p[:, 1] *= -1
                    p += PLACES.get(name, (0, 0, 0))
                    low, high = p.min(axis=0), p.max(axis=0)
                    hit = (at[:, 0] + reach > low[0]) & (at[:, 0] - reach < high[0])
                    hit &= (at[:, 1] + reach > low[1]) & (at[:, 1] - reach < high[1])
                    hit &= (at[:, 2] + 1.8 > low[2]) & (at[:, 2] - 0.5 < high[2])
                    if not hit.any():
                        continue
                    t = p[faces]
                    a, b = t.min(axis=1), t.max(axis=1)
                    for k in np.flatnonzero(hit):
                        x, y, z = at[k]
                        r = reach[k]
                        keep = (b[:, 0] > x - r) & (a[:, 0] < x + r)
                        keep &= (b[:, 1] > y - r) & (a[:, 1] < y + r)
                        keep &= (b[:, 2] > z - 0.7) & (a[:, 2] < z + 1.8)
                        if keep.any():
                            rgb = rows["rgb"][faces[keep, 0]]
                            near[int(k)].append(
                                (group["name"], group["glass"], t[keep], rgb)
                            )
    return near


def corridor(joint: Joint) -> tuple[np.ndarray, np.ndarray]:
    """The strip people walk along. Half a cell off the mark, so that no
    sample falls exactly on a shared edge."""
    half = max(0.4, 0.36 * joint.width)
    cols = max(13, round(half / 0.1) + 1)
    return (
        np.arange(CELL / 2 - joint.reach[0], joint.reach[1], CELL),
        # Uneven columns, or a deck with boards along the way looks all gaps.
        np.linspace(-half, half, cols) + 0.03 * np.sin(2.4 * np.arange(cols)),
    )


def layers(joint: Joint, near: list, u: np.ndarray, v: np.ndarray) -> tuple:
    """Look down on a grid along the way. Return every surface it meets."""
    c, s = joint.way
    grid_u, grid_v = np.meshgrid(u, v, indexing="ij")
    x = joint.x + grid_u * c - grid_v * s
    y = joint.y + grid_u * s + grid_v * c
    hits: list[tuple] = []
    names = []
    for index, (name, glass, tris, rgb) in enumerate(near):
        names.append(name)
        if glass:
            continue
        e, f = tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
        det = e[:, 0] * f[:, 1] - e[:, 1] * f[:, 0]
        for k in np.flatnonzero(np.abs(det) > 1e-9):
            # Work in corridor coordinates, so the bounds reject most cells.
            q = tris[k, :, :2] - (joint.x, joint.y)
            qu, qv = q @ (c, s), q @ (-s, c)
            i0, i1 = np.searchsorted(u, (qu.min() - 1e-6, qu.max() + 1e-6))
            j0, j1 = np.searchsorted(v, (qv.min() - 1e-6, qv.max() + 1e-6))
            if i0 == i1 or j0 == j1:
                continue
            dx = x[i0:i1, j0:j1] - tris[k, 0, 0]
            dy = y[i0:i1, j0:j1] - tris[k, 0, 1]
            a = (dx * f[k, 1] - dy * f[k, 0]) / det[k]
            b = (dy * e[k, 0] - dx * e[k, 1]) / det[k]
            inside = (a >= -1e-6) & (b >= -1e-6) & (a + b <= 1 + 1e-6)
            if not inside.any():
                continue
            z = tris[k, 0, 2] + a * e[k, 2] + b * f[k, 2]
            normal = abs(det[k]) / max(np.linalg.norm(np.cross(e[k], f[k])), 1e-12)
            for i, j in np.argwhere(inside):
                hits.append((i + i0, j + j0, z[i, j], normal, index, *map(int, rgb[k])))
    return np.array(hits, float).reshape(-1, 8), names


def surface(joint: Joint, hits: np.ndarray, shape: tuple) -> tuple:
    """Keep the topmost floor of each sample, and what lies right below it."""
    dz = hits[:, 2] - joint.z
    floor = hits[(hits[:, 3] > 0.7) & (np.abs(dz) < 0.6)]
    floor = floor[np.lexsort((-floor[:, 2], floor[:, 1], floor[:, 0]))]
    top = np.full(shape, np.nan)
    paint = np.zeros((*shape, 3), int)
    below = []
    last = None
    for row in floor:
        cell = (int(row[0]), int(row[1]))
        if last is None or last[0] != cell:
            top[cell] = row[2]
            paint[cell] = row[5:8]
            last = (cell, row)
        elif last[1][2] - row[2] < CLOSE and (row[5:8] != last[1][5:8]).any():
            below.append((int(last[1][4]), int(row[4])))
    return top, paint, below


def over_gaps(top: np.ndarray, span: int) -> np.ndarray:
    """Look across the gap between two boards or slabs, up to ``span`` samples.
    Keep every lip that stands up, however narrow it is."""
    size = 2 * span + 1
    if len(top) < size:
        return top
    around = np.stack([top[k : len(top) - size + 1 + k] for k in range(size)])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # no surface at all
        middle = np.nanmedian(around, axis=0)
    middle[np.isnan(around).sum(axis=0) > span] = np.nan
    smooth = top.copy()
    smooth[span:-span] = np.fmax(top[span:-span], middle)
    return smooth


def longest(mask: np.ndarray) -> int:
    """Longest unbroken run along the first axis."""
    best = run = np.zeros(mask.shape[1], int)
    for row in mask:
        run = np.where(row, run + 1, 0)
        best = np.maximum(best, run)
    return int(best.max(initial=0))


def lips(rise: np.ndarray, reach: int) -> tuple[int, int]:
    """Follow an edge from column to column, as it may cross the way at an angle.
    Return how many columns the longest one spans, and the row where it ends."""
    best = (0, 0)
    for edge in (rise > STEP, rise < -STEP):
        run = np.zeros(len(rise), int)
        for column in edge.T:
            wide = np.pad(run, reach)
            near = np.max(
                [wide[k : k + len(run)] for k in range(2 * reach + 1)], axis=0
            )
            run = np.where(column, near + 1, 0)
            best = max(best, (int(run.max()), int(run.argmax())))
    return best


def inspect(joint: Joint, near: list) -> None:
    u, v = corridor(joint)
    rows, cols = len(u), len(v)
    hits, names = layers(joint, near, u, v)
    top, paint, below = surface(joint, hits, (rows, cols))
    stacked: dict[tuple[str, str], int] = {}
    for one, two in below:
        pair = tuple(sorted((names[one], names[two])))
        stacked[pair] = stacked.get(pair, 0) + 1
    smooth = over_gaps(over_gaps(top, 2).T, 1).T
    if joint.steps:
        # Stairs or a sill follow. The way that leads there is still level.
        smooth = smooth[u < -2 * CELL]
    total = max(smooth.size, 1)
    holes = int(np.isnan(smooth).sum())
    if holes > 0.004 * total:
        joint.faults.append(
            f"hole: {100 * holes / total:.1f} % of the way has no surface"
        )
    if len(smooth) > 1:
        rise = np.diff(smooth, axis=0)
        reach = int(np.ceil((v[-1] - v[0]) / (cols - 1) / CELL)) + 1
        across = (np.abs(rise) > STEP).sum(axis=1)
        span, i = lips(rise, reach)
        # A single line over a fixing or a pebble is no edge across the way.
        if across.max() >= 3 or span >= 4:
            i = int(across.argmax()) if across.max() >= 3 else i
            bad = np.nanmax(np.abs(rise[max(0, i - reach) : i + reach + 1]))
            at = (i + 1) * CELL - joint.reach[0]
            joint.faults.append(f"step: {100 * bad:.1f} cm, {at:+.2f} m from the mark")
        # A ledge that runs along the way divides it into two levels. Ground that
        # falls off evenly to one side has none.
        fall = 3 * np.median(np.diff(smooth, axis=1), axis=1)
        for k in range(3, cols - 2):
            sides = (smooth[:, k - 3 : k], smooth[:, k : k + 3])
            # The highest of three, so that a gap between boards is no lower level.
            left, right = (np.max(side, axis=1) for side in sides)
            length = (np.abs(right - left - fall) > STEP + 0.01).sum() * CELL
            if length > 0.3:
                joint.faults.append(f"step: a ledge along {length:.1f} m of the way")
                break
    for pair, count in stacked.items():
        # Where one surface runs into another they are close for a few samples.
        if count >= 3 * cols:
            joint.faults.append(f"stacked: {pair[0]} / {pair[1]} in {count} samples")
    for kerb in KERBS + LINES:
        run = (np.abs(paint - kerb).max(axis=2) <= 2).mean(axis=1)
        line = np.flatnonzero(run > 0.6)
        # Broad boards may share the colour. An edge course is a narrow line.
        if 0 < len(line) * CELL <= 0.13 and not joint.steps:
            at = u[line[0]]
            joint.faults.append(f"kerb: runs across at {at:+.2f} m")
    if joint.mouth and joint.reach[0] > 0.8:
        # An edge with paving on both sides reaches into the first way. The
        # outer edge of that way has the open ground beside it.
        inner = u[u < -0.35]
        wide = np.arange(-0.5 * joint.width - 0.2, 0.5 * joint.width + 0.2, 0.05)
        top, paint, _ = surface(
            joint, layers(joint, near, inner, wide)[0], (len(inner), len(wide))
        )
        level = np.zeros(top.shape, bool)
        level[:, 3:-3] = (np.abs(top[:, 6:] - top[:, 3:-3]) < 0.04) & (
            np.abs(top[:, :-6] - top[:, 3:-3]) < 0.04
        )
        for kerb in KERBS:
            line = (np.abs(paint - kerb).max(axis=2) <= 2) & level
            if longest(line) * CELL > 0.45:
                joint.faults.append("kerb: the edge of one way lies inside the other")
    if len(smooth) > 1:
        for name in sorted(obstacles(joint, near, u[: len(smooth)], v, smooth)):
            joint.faults.append(f"object: {name} stands in the way")


def obstacles(joint: Joint, near: list, u, v, floor: np.ndarray) -> set[str]:
    """Meshes with surface between knee and head height above the corridor."""
    found = set()
    c, s = joint.way
    for name, _, tris, _ in near:
        q = tris - (joint.x, joint.y, 0)
        a, b = q[..., 0] * c + q[..., 1] * s, q[..., 1] * c - q[..., 0] * s
        hit = (
            (a.max(1) > u[0])
            & (a.min(1) < u[-1])
            & (b.max(1) > v[0])
            & (b.min(1) < v[-1])
        )
        if not hit.any():
            continue
        p = np.stack((a[hit], b[hit], tris[hit][..., 2]), axis=2)
        size = np.linalg.norm(p.max(1) - p.min(1), axis=1)
        for tri, reach in zip(p, size, strict=True):
            n = int(np.clip(np.ceil(reach / 0.08), 1, 90))
            i, k = np.tril_indices(n + 1)
            grid = tri[0] + (tri[1] - tri[0]) * ((i - k) / n)[:, None]
            grid = grid + (tri[2] - tri[0]) * (k / n)[:, None]
            row = np.floor((grid[:, 0] - u[0]) / CELL + 0.5).astype(int)
            col = np.searchsorted(v, grid[:, 1])
            keep = (row >= 0) & (row < len(u)) & (col > 0) & (col < len(v))
            clear = grid[keep, 2] - floor[row[keep], col[keep]]
            if ((clear > 0.25) & (clear < 1.6)).any():
                found.add(name)
                break
    return found


def check(
    folder: Path, only: tuple[str, ...] = tuple(DISTRICTS), marked: Path | None = None
) -> list[Joint]:
    found = []
    for district in only:
        marks = joints(marked or folder, district)
        if not marks:
            raise ValueError(f"{district} has no marked joints")
        near = triangles(folder, DISTRICTS[district], marks)
        for k, joint in enumerate(marks):
            inspect(joint, near[k])
        found += marks
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--marks",
        type=Path,
        help="Take the marks from this scene, to audit an older one",
    )
    parser.add_argument("--district", choices=DISTRICTS, action="append")
    args = parser.parse_args()
    found = check(args.scene, tuple(args.district or DISTRICTS), args.marks)
    if args.out:
        args.out.write_text(
            json.dumps([vars(joint) for joint in found], indent=1), encoding="utf-8"
        )
    for joint in found:
        for fault in joint.faults:
            print(f"{joint.district}: {joint.name}: {fault}")
    broken = sum(bool(joint.faults) for joint in found)
    print(f"Checked {len(found)} joints, {broken} with faults")
    return int(broken > 0)


if __name__ == "__main__":
    sys.exit(main())
