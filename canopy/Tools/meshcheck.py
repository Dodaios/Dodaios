"""Read-only geometric audit of exported Canopy CNY7 libraries, using only NumPy.

Run from the checkout with python Tools/meshcheck.py Saved/Scene --out <directory>.
The on-disk vertices are in centimetres. Gap options are in millimetres and areas
in square centimetres. Examples include both engine centimetres and Blender metres.

Inspect every stored vertex and triangle. Resolve the parent chain and apply every
authored instance before checking identical faces. The overlap pass clips pairs of
parallel triangles against each other, even across different tessellations. Its area
floor is explicit and applies to partial overlaps only. Pairwise areas may include
multiple surfaces covering the same patch. Contacts, back-to-back surfaces and
candidate overlays are observations, never automatic deletion instructions.

Dynamic parts are checked at their authored rest transforms. Only one head variant
can be active at a time. Runtime actors such as moving cars, workers and tree
placements are separate libraries and have no implied common origin. Shared-world
checks use the static campus footprint and map combinations listed below.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import struct
import sys
import tempfile
import time

import numpy as np


KINDS = (
    "paint",
    "metal",
    "stone",
    "wood",
    "glass",
    "cloth",
    "leaf",
    "glow",
    "rubber",
    "bark",
    "water",
    "turf",
    "paper",
    "asphalt",
    "cedar",
    "sand",
)
VERTEX = np.dtype(
    [
        ("xyz", "<f4", (3,)),
        ("normal", "<i2", (3,)),
        ("rgb", "u1", (3,)),
        ("kind", "u1"),
        ("rough", "u1"),
        ("metal", "u1"),
        ("glow", "<f4"),
    ]
)
# Keep transformed geometry compact. 'appearance' copies the ten material bytes.
FACE = np.dtype(
    [
        ("p", "<f4", (3, 3)),
        ("appearance", "V10"),
        ("kind", "u1"),
        ("instance", "<u4"),
        ("triangle", "<u4"),
        ("hash", "<u8"),
    ]
)
HEADER = struct.Struct("<4sI")
CHUNK = 65536
PAIR_BATCH = 32768
MAX_HEADER = 64 << 20
MAX_FACES = 5_000_000
MAX_VERTICES_PER_GROUP = 8_000_000
NORMAL_EPS = 2.0 / 32767
PARALLEL_SIN = 0.00052  # 0.03 degrees
WORLD_LO = np.array((-3750.0, -2550.0, -100.0))
WORLD_HI = np.array((3750.0, 2550.0, 3300.0))
MAPS = {
    "campus": 1 | 2 | 8,
    "garden": 1 | 2 | 8,
    "stations": 15,
    "archive": 15,
    "review": 15,
    "instruments": 15,
    "redwood": 1,
    "circuit": 2,
    "pitlane": 2,
    "loft": 4,
    "harbor": 4,
    "mesa": 8,
    "sandstone": 8,
}


class FormatError(ValueError):
    """The declared binary layout could not be decoded safely."""


@dataclass(frozen=True)
class Options:
    area_cm2: float = 25.0
    gap_mm: float = 1.0
    coplanar_mm: float = 0.02

    def __post_init__(self):
        if not (
            0 <= self.coplanar_mm <= self.gap_mm < math.inf
            and 0 <= self.area_cm2 < math.inf
        ):
            raise ValueError(
                "Require finite 0 <= coplanar_mm <= gap_mm and area_cm2 >= 0"
            )


@dataclass(frozen=True)
class Placement:
    asset: str
    group: int
    name: str
    number: int
    head: int = -1
    motion: str = ""

    def describe(self, triangle):
        return dict(
            asset=self.asset,
            group=self.group,
            mesh=self.name,
            instance=self.number,
            triangle=int(triangle),
            motion=self.motion,
        )


@dataclass
class Audit:
    options: Options = field(default_factory=Options)
    placements: list[Placement] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    rows: dict = field(default_factory=dict)
    cross_faces: int = 0

    def error(self, asset, location, message):
        self.errors.append(dict(asset=asset, location=location, problem=message))


def matrix(t):
    """Decode a normalised XYZW quaternion and nonuniform UE scale."""
    try:
        values = np.asarray(t, dtype=np.float64)
    except (TypeError, ValueError, OverflowError) as exc:
        raise FormatError("Transform must contain ten numbers") from exc
    if values.shape != (10,) or not np.isfinite(values).all():
        raise FormatError("Non-finite or incomplete transform")
    q = values[3:7]
    norm = np.linalg.norm(q)
    if abs(norm - 1) > 0.0005 or np.any(np.abs(values[7:]) < 1.0e-7):
        raise FormatError("Invalid quaternion or collapsed axis")
    x, y, z, w = q / norm
    result = np.eye(4)
    result[:3, :3] = (
        np.array(
            [
                [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
            ]
        )
        * values[7:]
    )
    result[:3, 3] = values[:3]
    return result


def checked_count(value, upper, description):
    if type(value) is not int or not 0 <= value <= upper:
        raise FormatError(f"Bad {description}: {value!r}")
    return value


def decode_header(path):
    size = path.stat().st_size
    with path.open("rb") as stream:
        raw = stream.read(HEADER.size)
        if len(raw) != HEADER.size:
            raise FormatError("Truncated header")
        magic, n = HEADER.unpack(raw)
        if magic != b"CNY7" or n > MAX_HEADER or n > size - HEADER.size:
            raise FormatError("Invalid CNY7 signature or header length")
        try:
            doc = json.loads(stream.read(n))
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise FormatError(f"Malformed JSON header: {exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("groups"), list):
        raise FormatError("No group table")
    start = HEADER.size + n
    offset = start
    count = 0
    for g in doc["groups"]:
        if not isinstance(g, dict) or not isinstance(g.get("name"), str):
            raise FormatError("Malformed group")
        n = checked_count(
            g.get("vertices"),
            min(MAX_VERTICES_PER_GROUP, size // VERTEX.itemsize),
            "vertex count",
        )
        k = checked_count(g.get("indices"), size // 4, "index count")
        if not n or not k or k % 3:
            raise FormatError(f"Empty or non-triangular group {g['name']}")
        placements = g.get("instances", [])
        if not isinstance(placements, list):
            raise FormatError("Malformed placements")
        offset += n * VERTEX.itemsize + k * 4
        count += max(1, len(placements)) * (k // 3)
    if offset != size:
        raise FormatError(f"Expected {offset:,} bytes, found {size:,}")
    if count > MAX_FACES:
        raise FormatError(
            f"Expanded triangle budget exceeded ({count:,} > {MAX_FACES:,})"
        )
    return doc, start, count


def references(doc, result, asset):
    nodes = doc.get("nodes", [])
    anchors = doc.get("anchors", {})
    if not isinstance(nodes, list) or not isinstance(anchors, dict):
        raise FormatError("Malformed rig or anchor table")
    transforms = []
    for i, node in enumerate(nodes):
        if not isinstance(node, dict):
            raise FormatError(f"Bad node {i}")
        parent = node.get("parent")
        checked_count(parent + 1 if type(parent) is int else None, i, "parent index")
        base, head, motion = (np.eye(4), -1, "") if parent == -1 else transforms[parent]
        role = node.get("role")
        if role == "head":
            head = i
        if role in ("joint", "move"):
            motion = str(node.get("name", ""))
        transforms.append((base @ matrix(node.get("t")), head, motion))
    for label, a in anchors.items():
        try:
            matrix(a.get("t"))
            if not np.isfinite([float(a.get(k, 0)) for k in ("w", "h")]).all():
                raise FormatError("Invalid anchor dimensions")
        except (AttributeError, TypeError, ValueError, OverflowError) as exc:
            result.error(asset, "anchor " + str(label), str(exc))
    return transforms


def canonical_hash(points):
    """Order-invariant broad-phase keys. Verify all hits by full component equality."""
    # Hash through float32 bits. Numeric (+0,-0) is one coordinate.
    raw = points.copy()
    raw[raw == 0] = 0
    bits = raw.view("<u4").astype(np.uint64)
    v = (
        (bits[:, :, 0] * 0xD6E8FEB86659FD93)
        ^ (bits[:, :, 1] * 0x9E3779B185EBCA87)
        ^ (bits[:, :, 2] * 0xA0761D6478BD642F)
    )
    v = (v ^ (v >> 30)) * 0xBF58476D1CE4E5B9
    v = (v ^ (v >> 27)) * 0x94D049BB133111EB
    return (v ^ (v >> 31)).sum(axis=1, dtype=np.uint64)


def area_vector(p):
    p = np.asarray(p, dtype=np.float64)
    return np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])


def length(x):
    return np.sqrt(np.einsum("ij,ij->i", x, x))


def slabs(n):
    for start in range(0, n, CHUNK):
        yield slice(start, min(start + CHUNK, n))


def read_faces(path, result):
    """Load one library at a time. Per-group streams and expansions use fixed slabs."""
    before = path.stat()
    doc, start, upper = decode_header(path)
    asset = path.stem
    rig = references(doc, result, asset)
    stats = Counter(
        groups=len(doc["groups"]), nodes=len(rig), anchors=len(doc.get("anchors", {}))
    )
    cloud = np.empty(upper, dtype=FACE)
    used = 0
    max_error = 0.0
    with path.open("rb") as source:
        digest = hashlib.sha256(source.read(start))
        for group, g in enumerate(doc["groups"]):
            n, k = g["vertices"], g["indices"]
            desc = f"{group} {g['name']}"
            vertices = np.fromfile(source, dtype=VERTEX, count=n)
            indexes = np.fromfile(source, dtype="<u4", count=k)
            if len(vertices) != n or len(indexes) != k:
                raise FormatError("File changed during scan")
            digest.update(vertices)
            digest.update(indexes)
            indexes = indexes.reshape(-1, 3)
            stats.update(
                vertices=n, triangles=k // 3, instances=len(g.get("instances", []))
            )
            counts = Counter()
            witnesses = {}
            finite = np.isfinite(vertices["xyz"]).all(axis=1) & np.isfinite(
                vertices["glow"]
            )
            counts["nonfinite_vertices"] = int((~finite).sum())
            if not finite.all():
                witnesses["nonfinite_vertices"] = np.flatnonzero(~finite)[:8].tolist()
            counts["invalid_kinds"] = int((vertices["kind"] >= len(KINDS)).sum())
            counts["glass_mismatch"] = int(
                np.count_nonzero((vertices["kind"] == 4) != bool(g.get("glass", False)))
            )
            for cut in slabs(n):
                normals = vertices["normal"][cut].astype(np.float64) / 32767.0
                error = np.abs(length(normals) - 1.0)
                max_error = max(max_error, float(error.max()))
                counts["invalid_normals"] += int((error > NORMAL_EPS).sum())
                if (error > NORMAL_EPS).any() and "invalid_normals" not in witnesses:
                    witnesses["invalid_normals"] = (
                        np.flatnonzero(error > NORMAL_EPS)[:8] + cut.start
                    ).tolist()
            # Bad primitives do not enter the spatial index. All primitive counts
            # here refer to stored triangles, not to the number of placements.
            good = np.ones(k // 3, dtype=bool)
            for cut in slabs(len(indexes)):
                block = indexes[cut]
                within = (block < n).all(axis=1)
                counts["bad_index_faces"] += int((~within).sum())
                if not within.all() and "bad_index_faces" not in witnesses:
                    witnesses["bad_index_faces"] = (
                        np.flatnonzero(~within)[:8] + cut.start
                    ).tolist()
                safe = block.clip(max=n - 1)
                valid = within & finite[safe].all(axis=1)
                pts = vertices["xyz"][safe[valid]]
                doubled = length(area_vector(pts))
                counts["zero_area"] += int((doubled == 0).sum())
                if (doubled == 0).any() and "zero_area" not in witnesses:
                    witnesses["zero_area"] = (
                        np.flatnonzero(valid)[doubled == 0][:8] + cut.start
                    ).tolist()
                counts["slivers"] += int(((doubled > 0) & (doubled <= 2.0e-6)).sum())
                repeated = (
                    (block[:, 0] == block[:, 1])
                    | (block[:, 1] == block[:, 2])
                    | (block[:, 0] == block[:, 2])
                )
                counts["repeated_indices"] += int(np.sum(repeated & within))
                good[cut] = valid
                good[cut][valid] = doubled > 0
            stats.update(counts)
            if counts.total():
                result.details[f"{asset}:{desc}"] = {
                    "counts": {k: v for k, v in counts.items() if v},
                    "example_indices": witnesses,
                }
                for key, val in counts.items():
                    if val and key not in ("slivers", "repeated_indices"):
                        result.error(asset, desc, f"{key}: {val}")
            styles = (
                vertices.view(np.uint8)
                .reshape(n, VERTEX.itemsize)[:, 18:]
                .copy()
                .view("V10")
                .reshape(-1)
            )
            for number, item in enumerate(g.get("instances", [])):
                if not isinstance(item, dict):
                    raise FormatError(f"Bad instance {desc}")
                node = item.get("node", -1)
                checked_count(
                    node + 1 if type(node) is int else None, len(rig), "node index"
                )
                base, head, motion = (np.eye(4), -1, "") if node == -1 else rig[node]
                try:
                    transform = base @ matrix(item.get("t"))
                except FormatError as exc:
                    result.error(asset, f"{desc} instance {number}", str(exc))
                    continue
                instance = len(result.placements)
                result.placements.append(
                    Placement(asset, group, g["name"], number, head, motion)
                )
                identity = np.array_equal(transform, np.eye(4))
                with np.errstate(over="ignore", invalid="ignore"):
                    positions = (
                        vertices["xyz"]
                        if identity
                        else (
                            vertices["xyz"].astype(np.float64) @ transform[:3, :3].T
                            + transform[:3, 3]
                        ).astype("f4")
                    )
                for cut in slabs(len(indexes)):
                    ids = np.flatnonzero(good[cut]) + cut.start
                    if not len(ids):
                        continue
                    idx = indexes[ids]
                    p = positions[idx]
                    if not identity:
                        finite = np.isfinite(p).all(axis=(1, 2))
                        ok = finite.copy()
                        ok[finite] = length(area_vector(p[finite])) > 0
                        if not ok.all():
                            stats["collapsed_instances"] += int((~ok).sum())
                            result.error(
                                asset,
                                f"{desc} instance {number}",
                                f"{(~ok).sum()} non-finite or collapsed transformed triangles",
                            )
                            ids, idx, p = ids[ok], idx[ok], p[ok]
                    part = cloud[used : used + len(ids)]
                    used += len(ids)
                    part["p"] = p
                    part["instance"] = instance
                    part["triangle"] = ids
                    part["appearance"] = styles[idx[:, 0]]
                    part["kind"] = vertices["kind"][idx[:, 0]]
                    part["hash"] = canonical_hash(p)
    after = path.stat()
    if (after.st_mtime_ns, after.st_size) != (before.st_mtime_ns, before.st_size):
        raise FormatError(
            "Library was replaced while being checked. Rerun after export completes."
        )
    stats["valid_world_faces"] = used
    stats["sha256"] = digest.hexdigest()
    stats["file_bytes"] = after.st_size
    stats["max_normal_error"] = max_error
    result.stats[asset] = dict(stats)
    return cloud[:used]


def coincident(a, b):
    """Match complete triangle coordinates, including permutations and reversed cuts."""
    x, y = (
        np.lexsort(a.transpose(2, 0, 1), axis=1),
        np.lexsort(b.transpose(2, 0, 1), axis=1),
    )
    left = np.take_along_axis(a, x[:, :, None], axis=1)
    right = np.take_along_axis(b, y[:, :, None], axis=1)
    return (left == right).all(axis=(1, 2))


def instance_tables(result):
    sources = result.placements
    heads = np.array([p.head for p in sources], dtype=np.int32)
    maps = np.array([MAPS.get(p.asset, 0) for p in sources], dtype=np.uint8)
    labels = {asset: i for i, asset in enumerate(result.stats)}
    libraries = np.array([labels[p.asset] for p in sources], dtype=np.int32)
    return heads, maps, libraries


def compatible(cloud, left, right, tables, cross):
    ia, ib = cloud["instance"][left], cloud["instance"][right]
    heads, maps, libraries = tables
    if cross:
        ok = (libraries[ia] != libraries[ib]) & ((maps[ia] & maps[ib]) != 0)
    else:
        a, b = heads[ia], heads[ib]
        ok = (a == -1) | (b == -1) | (a == b)
    return left[ok], right[ok]


def kind_name(k):
    return KINDS[k] if k < len(KINDS) else "unknown"


def record(result, cloud, left, right, area, normal, reverse, point, gap, exact):
    """Aggregate repeated parts, keeping one reproducible source address per pair."""
    if not len(left):
        return
    a, b = cloud[left], cloud[right]
    si, sj = a["instance"], b["instance"]
    same = a["appearance"] == b["appearance"]
    for i in range(len(left)):
        p = result.placements[si[i]]
        q = result.placements[sj[i]]
        aa, bb = a[i], b[i]
        n = normal[i]
        if (p.asset, p.group, p.number) > (q.asset, q.group, q.number):
            p, q = q, p
            aa, bb = bb, aa
            if reverse[i]:
                n = -n
        k = int(aa["kind"])
        m = int(bb["kind"])
        g = float(gap[i])
        size = float(area[i])
        horizontal = abs(n[2]) > 0.9998
        level = abs(point[i, 2])
        layer = (
            "glass"
            if k == m == 4
            else "glazing junction"
            if 4 in (k, m)
            else "water"
            if 10 in (k, m)
            else "ground"
            if horizontal and level < 100
            else "horizontal"
            if horizontal
            else "wall"
            if abs(n[2]) < 0.001
            else "inclined"
        )
        match = (
            "exact"
            if exact
            else "coplanar"
            if g <= result.options.coplanar_mm
            else "near"
        )
        style = "same" if same[i] else "different"
        winding = "opposed" if reverse[i] else "aligned"
        if layer == "glass":
            signal = "double glazing" if match != "near" else "glass skins"
        elif reverse[i]:
            signal = "construction contact"
        elif match == "near":
            signal = "near overlay"
        elif not same[i]:
            signal = "competing materials"
        else:
            signal = "matching paint"
        key = (
            p.asset,
            p.group,
            q.asset,
            q.group,
            k,
            m,
            signal,
            match,
            layer,
            winding,
            style,
        )
        row = result.rows.get(key)
        if row is None:
            row = dict(
                asset_a=p.asset,
                mesh_a=p.name,
                asset_b=q.asset,
                mesh_b=q.name,
                kind_a=kind_name(k),
                kind_b=kind_name(m),
                signal=signal,
                match=match,
                layer=layer,
                winding=winding,
                appearance=style,
                pairs=0,
                summed_cm2=0.0,
                largest_cm2=0.0,
                gap_min_mm=g,
                gap_max_mm=g,
            )
            result.rows[key] = row
        row["pairs"] += 1
        row["summed_cm2"] += size
        row["gap_min_mm"] = min(row["gap_min_mm"], g)
        row["gap_max_mm"] = max(row["gap_max_mm"], g)
        if size > row["largest_cm2"]:
            row["largest_cm2"] = size
            pt = point[i]
            row["example"] = dict(
                a=p.describe(aa["triangle"]),
                b=q.describe(bb["triangle"]),
                engine_cm=[round(float(t), 6) for t in pt],
                blender_m=[
                    round(float(t), 7) for t in pt * np.array((0.01, -0.01, 0.01))
                ],
                cross_normal=[round(float(t), 7) for t in n],
                gap_mm=round(g, 7),
                paint_a=aa["appearance"].tobytes().hex(),
                paint_b=bb["appearance"].tobytes().hex(),
            )


def exact_scan(result, cloud, tables, cross=False):
    if len(cloud) < 2:
        return
    order = np.argsort(cloud["hash"])
    keys = cloud["hash"][order]
    # The kth shift enumerates pairs from buckets with k+1 or more members.
    # Touch shrinking candidate runs rather than materialising an N by N table.
    starts = np.flatnonzero(keys[:-1] == keys[1:])
    shift = 1
    while len(starts):
        for sl in slabs(len(starts)):
            i = starts[sl]
            left, right = compatible(cloud, order[i], order[i + shift], tables, cross)
            hit = coincident(cloud["p"][left], cloud["p"][right])
            if not hit.any():
                continue
            left, right = left[hit], right[hit]
            a, b = (
                cloud["p"][left].astype(np.float64),
                cloud["p"][right].astype(np.float64),
            )
            na, nb = area_vector(a), area_vector(b)
            size = length(na)
            opposed = np.einsum("ij,ij->i", na, nb) < 0
            record(
                result,
                cloud,
                left,
                right,
                size * 0.5,
                na / size[:, None],
                opposed,
                a.mean(axis=1),
                np.zeros(len(a)),
                True,
            )
        shift += 1
        starts = starts[starts + shift < len(keys)]
        starts = starts[keys[starts] == keys[starts + shift]]


def _spread(bits):
    """Interleave three 20-bit coordinates for the spatial hierarchy."""
    a = bits.astype(np.uint64)
    a = (a | (a << 32)) & 0x1F00000000FFFF
    a = (a | (a << 16)) & 0x1F0000FF0000FF
    a = (a | (a << 8)) & 0x100F00F00F00F00F
    a = (a | (a << 4)) & 0x10C30C30C30C30C3
    return (a | (a << 2)) & 0x1249249249249249


def _index(cloud, options):
    selections = []
    for cut in slabs(len(cloud)):
        rows = cloud[cut]
        area = length(area_vector(rows["p"])) * 0.5
        keep = (area >= options.area_cm2) | (
            (rows["kind"] == 4) & (area >= min(1.0, options.area_cm2))
        )
        selections.append(np.flatnonzero(keep).astype(np.int32) + cut.start)
    if not selections:
        return np.empty(0, dtype=np.int32), []
    ids = np.concatenate(selections)
    n = len(ids)
    if n < 2:
        return ids, []
    low = np.empty((n, 6), dtype=np.float32)
    high = np.empty_like(low)
    for sl in slabs(n):
        pos = cloud["p"][ids[sl]]
        low[sl, :3] = np.min(pos, axis=1)
        high[sl, :3] = np.max(pos, axis=1)
        normal = area_vector(pos)
        low[sl, 3:] = np.abs(normal) / length(normal)[:, None]
        high[sl, 3:] = low[sl, 3:]
    start = np.min(low[:, :3], axis=0).astype(np.float64)
    scale = (2**20 - 1) / np.maximum(
        1.0e-6, high[:, :3].max(axis=0).astype(np.float64) - start
    )
    keys = np.empty(n, dtype=np.uint64)
    for sl in slabs(n):
        mid = (low[sl, :3].astype(np.float64) + high[sl, :3]) * 0.5
        xyz = (mid - start) * scale
        keys[sl] = (
            _spread(xyz[:, 0]) | (_spread(xyz[:, 1]) << 1) | (_spread(xyz[:, 2]) << 2)
        )
    order = np.argsort(keys)
    ids = ids[order]
    low, high = low[order], high[order]
    # All levels including the leaves use less than 96 bytes per retained face.
    levels = [(low, high)]
    while len(low) > 1:
        n = len(low)
        out_low = np.empty(((n + 1) // 2, 6), dtype=np.float32)
        out_high = np.empty_like(out_low)
        np.minimum(low[: n - 1 : 2], low[1::2], out=out_low[: n // 2])
        np.maximum(high[: n - 1 : 2], high[1::2], out=out_high[: n // 2])
        if n % 2:
            out_low[-1] = low[-1]
            out_high[-1] = high[-1]
        low, high = out_low, out_high
        levels.append((low, high))
    return ids, levels


def _pairs(levels, gap_cm):
    """Visit overlapping leaf pairs once, pruning by both space and normal cone."""
    first = np.array([0], dtype=np.int32)
    margin = np.array([gap_cm] * 3 + [PARALLEL_SIN + 1.0e-6] * 3, dtype=np.float32)

    def visit(level, a, b):
        if level == 0:
            keep = a != b
            if keep.any():
                yield a[keep], b[keep]
            return
        lo, hi = levels[level - 1]
        width = len(lo)
        left = np.repeat(a * 2, 4)
        right = np.repeat(b * 2, 4)
        left[1::4] += 1
        left[3::4] += 1
        right[2::4] += 1
        right[3::4] += 1
        ok = (left <= right) & (right < width)
        left, right = left[ok], right[ok]
        for axis in (0, 1, 2, 5, 3, 4):
            keep = (lo[left, axis] <= hi[right, axis] + margin[axis]) & (
                lo[right, axis] <= hi[left, axis] + margin[axis]
            )
            if not keep.any():
                return
            left, right = left[keep], right[keep]
        for start in range(0, len(left), PAIR_BATCH):
            yield from visit(
                level - 1,
                left[start : start + PAIR_BATCH],
                right[start : start + PAIR_BATCH],
            )

    if levels:
        yield from visit(len(levels) - 1, first, first)


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def intersection(a, b, normals):
    """Batched convex half-plane clipping. Return area and one point inside each patch."""
    count = len(a)
    if not count:
        return np.empty(0), np.empty((0, 3))
    # Use an orthonormal local frame to avoid cancellation at kilometre coordinates.
    origin = a[:, 0]
    axis = a[:, 1] - origin
    axis /= length(axis)[:, None]
    other = np.cross(normals, axis)
    basis = np.stack((axis, other), axis=2)
    aa = (a - origin[:, None]) @ basis
    bb = (b - origin[:, None]) @ basis
    sign = np.sign(_cross(bb[:, 1] - bb[:, 0], bb[:, 2] - bb[:, 0]))
    # Reject edge-only contacts before constructing polygon buffers.
    keep = np.ones(count, dtype=bool)
    for x, y, s in ((aa, bb, 1.0), (bb, aa, sign[:, None])):
        for j in range(3):
            u = x[:, j]
            edge = x[:, (j + 1) % 3] - u
            d = _cross(edge[:, None], y - u[:, None]) * s
            keep &= d.max(axis=1) > 1.0e-10
    area = np.zeros(count)
    centers = origin.copy()
    if not keep.any():
        return area, centers
    aa, bb, sign = aa[keep], bb[keep], sign[keep]
    size = len(aa)
    rows = np.arange(size)[:, None]
    poly = aa
    lengths = np.full(size, 3, dtype=np.int32)
    # Sutherland–Hodgman. One clipping half-plane adds at most one vertex.
    for j in range(3):
        k = poly.shape[1]
        cols = np.arange(k)
        active = cols[None, :] < lengths[:, None]
        prev = np.where(cols == 0, lengths[:, None] - 1, cols - 1)
        start = poly[rows, prev]
        anchor = bb[:, j]
        direction = bb[:, (j + 1) % 3] - anchor
        d = _cross(direction[:, None], poly - anchor[:, None]) * sign[:, None]
        d0 = d[rows, prev]
        crossing = (((d0 > 0) & (d < 0)) | ((d0 < 0) & (d > 0))) & active
        inside = (d >= 0) & active
        offsets = np.cumsum(crossing.astype(np.int32) + inside, axis=1)
        out = np.zeros((size, k + 1, 2))
        r, c = np.nonzero(crossing)
        f = d0[r, c] / (d0[r, c] - d[r, c])
        out[r, offsets[r, c] - 1 - inside[r, c]] = start[r, c] + f[:, None] * (
            poly[r, c] - start[r, c]
        )
        r, c = np.nonzero(inside)
        out[r, offsets[r, c] - 1] = poly[r, c]
        lengths = offsets[:, -1]
        poly = out
    cols = np.arange(poly.shape[1])
    prev = np.where(cols == 0, lengths[:, None] - 1, cols - 1)
    signed = _cross(poly[rows, prev], poly)
    area[keep] = np.abs(signed.sum(axis=1)) * 0.5
    mean = poly.sum(axis=1) / np.maximum(lengths, 1)[:, None]
    centers[keep] += mean[:, 0, None] * axis[keep] + mean[:, 1, None] * other[keep]
    return area, centers


def _clip_pairs(result, cloud, left, right):
    if not len(left):
        return
    same = cloud["hash"][left] == cloud["hash"][right]
    if same.any():
        same[same] = coincident(cloud["p"][left[same]], cloud["p"][right[same]])
        left, right = left[~same], right[~same]
    if not len(left):
        return
    a = cloud["p"][left].astype(np.float64)
    b = cloud["p"][right].astype(np.float64)
    na, nb = area_vector(a), area_vector(b)
    na /= length(na)[:, None]
    nb /= length(nb)[:, None]
    dot = np.einsum("ij,ij->i", na, nb)
    parallel = np.abs(dot) >= math.sqrt(1 - PARALLEL_SIN**2)
    # The smaller of the two maximum plane deviations is conservative for an
    # overlap where a small marking rests on a much larger slab.
    delta_a = np.abs(np.einsum("ijk,ik->ij", b - a[:, 0, None, :], na)).max(axis=1)
    delta_b = np.abs(np.einsum("ijk,ik->ij", a - b[:, 0, None, :], nb)).max(axis=1)
    error = np.minimum(delta_a, delta_b)
    valid = parallel & (error <= result.options.gap_mm * 0.1 + 1.0e-8)
    if not valid.any():
        return
    area, point = intersection(a[valid], b[valid], na[valid])
    threshold = np.where(
        (cloud["kind"][left[valid]] == 4) | (cloud["kind"][right[valid]] == 4),
        min(1.0, result.options.area_cm2),
        result.options.area_cm2,
    )
    use = (area >= threshold) & (area > 1.0e-8)
    if use.any():
        ix = np.flatnonzero(valid)[use]
        record(
            result,
            cloud,
            left[ix],
            right[ix],
            area[use],
            na[ix],
            dot[ix] < 0,
            point[use],
            10.0 * error[ix],
            False,
        )


def overlap_scan(result, cloud, tables, cross=False):
    ids, levels = _index(cloud, result.options)
    for i, j in _pairs(levels, result.options.gap_mm * 0.1 + 1.0e-7):
        a, b = compatible(cloud, ids[i], ids[j], tables, cross)
        _clip_pairs(result, cloud, a, b)
    return len(ids)


def _first_hits(cloud, points, directions, ray_maps, tables):
    """Probe the first metre in front of each example with opaque triangle rays."""
    ids, levels = _index(cloud, Options(area_cm2=0))
    distance = np.full(len(points), 100.0)
    if not levels:
        return distance
    maps = tables[1]
    inv = np.full_like(directions, 1.0e20)
    np.divide(1.0, directions, out=inv, where=np.abs(directions) > 1.0e-14)

    def descend(level, rays, cells):
        lo, hi = levels[level]
        ok = cells < len(lo)
        rays, cells = rays[ok], cells[ok]
        one = (lo[cells, :3] - points[rays]) * inv[rays]
        two = (hi[cells, :3] - points[rays]) * inv[rays]
        start = np.maximum(0.0, np.minimum(one, two).max(axis=1))
        stop = np.minimum(distance[rays], np.maximum(one, two).min(axis=1))
        ok = start <= stop
        if not ok.any():
            return
        rays, cells = rays[ok], cells[ok]
        if level:
            for start in range(0, len(rays), PAIR_BATCH):
                subset = slice(start, start + PAIR_BATCH)
                children = np.repeat(2 * cells[subset], 2)
                children[1::2] += 1
                descend(level - 1, np.repeat(rays[subset], 2), children)
            return
        rows = cloud[ids[cells]]
        mask = (rows["kind"] != 4) & (
            (ray_maps[rays] == 0) | ((maps[rows["instance"]] & ray_maps[rays]) != 0)
        )
        v = rows["p"][mask].astype(np.float64)
        rays = rays[mask]
        a = v[:, 1] - v[:, 0]
        b = v[:, 2] - v[:, 0]
        p = np.cross(directions[rays], b)
        det = np.einsum("ij,ij->i", p, a)
        delta = points[rays] - v[:, 0]
        q = np.cross(delta, a)
        with np.errstate(divide="ignore", invalid="ignore"):
            u = np.einsum("ij,ij->i", delta, p) / det
            w = np.einsum("ij,ij->i", directions[rays], q) / det
            t = np.einsum("ij,ij->i", b, q) / det
            hit = (
                (np.abs(det) > 1.0e-10)
                & (u >= 0)
                & (w >= 0)
                & (u + w <= 1)
                & (t > 1.0e-6)
            )
        np.minimum.at(distance, rays[hit], t[hit])

    descend(
        len(levels) - 1, np.arange(len(points)), np.zeros(len(points), dtype=np.int32)
    )
    return distance


def exposure(result, cloud, tables, cross):
    relevant = [
        r
        for r in result.rows.values()
        if (r["asset_a"] != r["asset_b"]) == cross
        and "exposure" not in r
        and r["signal"] not in ("matching paint", "construction contact")
    ]
    if not relevant:
        return
    origins = []
    directions = []
    masks = []
    for row in relevant:
        sample = row["example"]
        # The writer flips Blender Y without reordering triangle indices.
        n = -np.array(sample["cross_normal"])
        side = np.eye(3)[np.argmin(np.abs(n))]
        u = np.cross(n, side)
        u /= np.linalg.norm(u)
        w = np.cross(n, u)
        start = np.array(sample["engine_cm"]) + n * (0.003 + 0.1 * sample["gap_mm"])
        mask = MAPS.get(row["asset_a"], 0) & MAPS.get(row["asset_b"], 0)
        for d in (n, n + 0.61 * u, n - 0.61 * u, n + 0.61 * w, n - 0.61 * w):
            origins.append(start)
            directions.append(d / np.linalg.norm(d))
            masks.append(mask)
    hits = _first_hits(
        cloud, np.array(origins), np.array(directions), np.array(masks), tables
    )
    for row, h in zip(relevant, hits.reshape(-1, 5)):
        row["exposure"] = dict(
            clear_rays=int(np.sum(h >= 100.0)),
            front_depth_cm=round(float(h[0]), 5),
            longest_cm=round(float(max(h)), 5),
        )


def _priority(row):
    if row["signal"] == "construction contact":
        return "contact"
    if row["signal"] == "matching paint":
        return "redundant"
    hint = row.get("exposure", {}).get("clear_rays")
    if row["layer"] == "glass":
        return "review" if row["match"] != "near" else "inspect"
    if hint == 0:
        return "covered sample"
    pt = row["example"]
    if pt["cross_normal"][2] > 0.9998 and pt["engine_cm"][2] < 0.1:
        return "underside"
    if row["match"] == "near":
        return "inspect" if row["gap_min_mm"] < 0.12 else "close detail"
    return "review"


def _world_parts(cloud, result, stream):
    """Persist only static, common-frame geometry that reaches the building."""
    keep = np.array(
        [p.head < 0 and not p.motion for p in result.placements], dtype=bool
    )
    written = 0
    start = stream.tell()
    lower = np.full(3, np.inf)
    upper = np.full(3, -np.inf)
    for cut in slabs(len(cloud)):
        block = cloud[cut]
        pts = block["p"]
        selected = (
            keep[block["instance"]]
            & np.all(pts.max(axis=1) >= WORLD_LO, axis=1)
            & (np.all(pts.min(axis=1) <= WORLD_HI, axis=1))
        )
        if selected.any():
            sub = block[selected]
            sub.tofile(stream)
            lower = np.minimum(lower, sub["p"].min(axis=(0, 1)))
            upper = np.maximum(upper, sub["p"].max(axis=(0, 1)))
            written += len(sub)
    return start, written, lower, upper


def _joint_cloud(stream, a, b, margin):
    # Select a pair of simultaneously active libraries at a time. Gather only
    # triangles that can reach the other contributor's bounds.
    low = np.maximum(a[2], b[2]) - margin
    high = np.minimum(a[3], b[3]) + margin
    if np.any(low > high):
        return None
    joined = np.empty(a[1] + b[1], dtype=FACE)
    n = 0
    for pos, count, _, _ in (a, b):
        before = n
        stream.seek(pos)
        for sl in slabs(count):
            face = np.fromfile(stream, dtype=FACE, count=sl.stop - sl.start)
            points = face["p"]
            valid = (points.max(axis=1) >= low).all(axis=1) & (
                points.min(axis=1) <= high
            ).all(axis=1)
            part = face[valid]
            joined[n : n + len(part)] = part
            n += len(part)
        if n == before:
            return None
    return joined[:n]


def audit(paths, options=None, *, joined=True, probe=True, progress=False):
    """Return a structured audit. No source file or authored primitive is changed."""
    result = Audit(options or Options())

    def inspect(cloud, cross):
        tables = instance_tables(result)
        exact_scan(result, cloud, tables, cross)
        count = overlap_scan(result, cloud, tables, cross)
        if probe:
            exposure(result, cloud, tables, cross)
        return count

    with tempfile.TemporaryFile() as staging:
        included = {}
        for path in map(Path, paths):
            if path.stem in result.stats:
                raise ValueError(f"Duplicate library name {path.stem}")
            start = time.perf_counter()
            try:
                cloud = read_faces(path, result)
            except (OSError, FormatError) as exc:
                result.error(path.stem, "file", str(exc))
                continue
            result.stats[path.stem]["overlap_candidates"] = inspect(cloud, False)
            if joined and path.stem in MAPS:
                span = _world_parts(cloud, result, staging)
                included[path.stem] = span
                result.cross_faces += span[1]
            if progress:
                console(
                    f"{path.name}  {len(cloud):,} placed faces  {time.perf_counter() - start:.1f}s"
                )
            del cloud
        if len(included) > 1:
            if progress:
                console(f"Shared footprint  {result.cross_faces:,} faces")
            for i, (name, span) in enumerate(included.items()):
                for other, second in list(included.items())[:i]:
                    if not (MAPS[name] & MAPS[other]):
                        continue
                    cloud = _joint_cloud(
                        staging, span, second, result.options.gap_mm * 0.1 + 1.0e-7
                    )
                    if cloud is not None:
                        if progress:
                            console(f"Comparing {other} + {name}  {len(cloud):,} faces")
                        inspect(cloud, True)
                    del cloud
        else:
            result.cross_faces = 0
    return result


def report(result):
    rows = []
    for source in result.rows.values():
        tag = _priority(source)
        rows.append(dict(source, priority=tag))
    rows.sort(
        key=lambda r: (
            r["priority"] != "review",
            r["priority"] != "inspect",
            r["priority"],
            -r["summed_cm2"],
            r["asset_a"],
            r["mesh_a"],
        )
    )
    total = Counter()
    for r in rows:
        total[r["priority"]] += r["pairs"]
    return dict(
        settings=dict(
            area_cm2=result.options.area_cm2,
            gap_mm=result.options.gap_mm,
            coplanar_mm=result.options.coplanar_mm,
            glass_floor_cm2=min(1.0, result.options.area_cm2),
            minimum_normal_length=1.0 - NORMAL_EPS,
            maximum_normal_length=1.0 + NORMAL_EPS,
        ),
        files=result.stats,
        problems=result.errors,
        groups=result.details,
        cross_faces=result.cross_faces,
        pair_counts=dict(total),
        overlaps=rows,
    )


def summary(doc):
    stats = doc["files"]
    cfg = doc["settings"]
    lines = [
        "# Canopy geometry audit",
        "",
        f"Read {len(stats)} libraries with {sum(v['triangles'] for v in stats.values()):,} stored triangles "
        f"and {sum(v['valid_world_faces'] for v in stats.values()):,} valid rest-pose triangles.",
        f"Found {len(doc['problems'])} integrity problems. "
        f"{doc['pair_counts'].get('review', 0):,} overlapping pairs are flagged for visual review.",
        "",
        "| Library | Stored triangles | Placed triangles | Exact duplicate pairs | Largest normal error |",
        "|---|---:|---:|---:|---:|",
    ]
    for asset, st in sorted(stats.items()):
        exact = sum(
            r["pairs"]
            for r in doc["overlaps"]
            if r["match"] == "exact" and r["asset_a"] == r["asset_b"] == asset
        )
        lines.append(
            f"| {asset} | {st['triangles']:,} | {st['valid_world_faces']:,} | {exact:,} | "
            f"{st['max_normal_error']:.7f} |"
        )
    lines.extend(
        [
            "",
            "## How to read the findings",
            "",
            "Exact matching covers all sizes and both windings after per-instance transforms. "
            f"Partial overlaps require at least {cfg['area_cm2']:g} cm² per source triangle and patch. "
            f"The floor for glass-to-glass patches is {cfg['glass_floor_cm2']:g} cm². "
            f"Planes separated by up to {cfg['coplanar_mm']:g} mm count as coplanar. "
            f"The near-surface check extends to {cfg['gap_mm']:g} mm.",
            "",
            "An exposure sample casts five outward rays from the largest overlap in a group. "
            "Each clear ray travels one metre without hitting opaque geometry in the tested library "
            "or compatible shared footprint. This local heuristic cannot prove screen visibility or flicker. "
            "Opposed opaque faces are often legitimate joints. Summed pair areas can count a patch repeatedly.",
            "",
            "Motion nodes use the rest pose. Mutually exclusive heads are separated. "
            "Cross-library checks cover static faces meeting the campus box of ±37.5 m × ±25.5 m, "
            "from −1 to 33 m high, when the libraries are used on the same map. "
            "Runtime substitutions and procedural placements are outside this scope.",
            "",
            "## Largest candidates for visual review",
            "",
            "| Source groups | Pairs | Largest patch, cm² | Gap, mm | Clear rays | Blender example, m |",
            "|---|---:|---:|---:|---:|---|",
        ]
    )
    review = [r for r in doc["overlaps"] if r["priority"] == "review"]
    for row in review[:25]:
        a = (row["asset_a"] + " / " + row["mesh_a"]).replace("|", "/")
        b = (row["asset_b"] + " / " + row["mesh_b"]).replace("|", "/")
        loc = ", ".join(f"{n:.4f}" for n in row["example"]["blender_m"])
        lines.append(
            f"| {a} and {b} | {row['pairs']} | {row['largest_cm2']:.3f} | "
            f"{row['gap_min_mm']:.5f} | {row.get('exposure', {}).get('clear_rays', '—')} | {loc} |"
        )
    if not review:
        lines.append("| No review candidates | 0 | – | – | – | – |")
    if doc["problems"]:
        lines.extend(["", "## Integrity problems", ""])
        for problem in doc["problems"]:
            lines.append(
                f"- {problem['asset']} / {problem['location']} — {problem['problem']}"
            )
    return "\n".join(lines) + "\n"


def save(doc, directory):
    directory = Path(directory)
    directory.mkdir(exist_ok=True, parents=True)
    (directory / "report.json").write_text(
        json.dumps(doc, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )
    (directory / "summary.md").write_text(summary(doc), encoding="utf-8")
    names = (
        "priority",
        "signal",
        "asset_a",
        "mesh_a",
        "asset_b",
        "mesh_b",
        "kind_a",
        "kind_b",
        "match",
        "layer",
        "winding",
        "appearance",
        "pairs",
        "summed_cm2",
        "largest_cm2",
        "gap_min_mm",
        "gap_max_mm",
        "clear_rays",
        "blender_m",
        "a_triangle",
        "b_triangle",
    )
    with (directory / "overlaps.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as file:
        csvout = csv.DictWriter(file, fieldnames=names, extrasaction="ignore")
        csvout.writeheader()
        for row in doc["overlaps"]:
            sample = row["example"]
            csvout.writerow(
                dict(
                    row,
                    clear_rays=row.get("exposure", {}).get("clear_rays", ""),
                    blender_m=sample["blender_m"],
                    a_triangle=sample["a"]["triangle"],
                    b_triangle=sample["b"]["triangle"],
                )
            )


def console(text):
    """Keep full UTF-8 reports even where a Windows pipe only accepts the local code page."""
    codec = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(codec, "backslashreplace").decode(codec), flush=True)


def main(argv=None):
    cli = argparse.ArgumentParser(
        description="Read-only audit of Canopy CNY7 triangle geometry."
    )
    cli.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="CNY files or directories, default Saved/Scene",
    )
    cli.add_argument(
        "--out", type=Path, help="Write summary.md, overlaps.csv and report.json here"
    )
    cli.add_argument(
        "--area-cm2",
        type=float,
        default=25.0,
        help="Partial area floor, default 25 cm²",
    )
    cli.add_argument(
        "--gap-mm", type=float, default=1.0, help="Maximum separation in mm"
    )
    cli.add_argument(
        "--coplanar-mm", type=float, default=0.02, help="Coplanarity threshold in mm"
    )
    cli.add_argument(
        "--separate", action="store_true", help="Skip shared campus footprint checks"
    )
    cli.add_argument(
        "--no-probe", action="store_true", help="Skip the local occlusion heuristic"
    )
    args = cli.parse_args(argv)
    inputs = args.paths or [Path(__file__).resolve().parents[1] / "Saved" / "Scene"]
    paths = [
        item
        for path in inputs
        for item in (sorted(path.glob("*.cny")) if path.is_dir() else [path])
    ]
    if not paths:
        cli.error("No CNY files found")
    try:
        options = Options(args.area_cm2, args.gap_mm, args.coplanar_mm)
        result = audit(
            paths,
            options,
            joined=not args.separate,
            probe=not args.no_probe,
            progress=True,
        )
        doc = report(result)
        if args.out:
            save(doc, args.out)
        console(summary(doc))
        return 1 if result.errors else 0
    except (OSError, ValueError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
