"""Diffuse contact shading from the actual furniture, plant and architectural meshes.

Run after a clean weave pass. The Cycles masters already use path tracing.
Only the runtime floor meshes are refined here. The renderer interpolates
per-vertex pigment, with no lightmap texture and no baked sun direction.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import struct
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools.meshcheck import VERTEX, decode_header, matrix  # noqa: E402

FLOOR = {
    "campus": ("CP Raft - Pearl", "CP Raft - Shell", "CP Raft - Chalk"),
    "loft": tuple("CP Engine hall paving - Honed " + str(i) for i in range(4)),
}


def read(path):
    doc, offset, _ = decode_header(path)
    with path.open("rb") as stream:
        stream.seek(offset)
        groups = []
        for g in doc["groups"]:
            verts = np.fromfile(stream, VERTEX, count=g["vertices"])
            faces = np.fromfile(stream, "<u4", count=g["indices"]).reshape(-1, 3)
            groups.append((g, verts, faces))
    return doc, groups


def save(path, doc, groups):
    for g, verts, faces in groups:
        g["vertices"] = len(verts)
        g["indices"] = int(faces.size)
    text = json.dumps(
        doc, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode()
    staging = path.with_suffix(".sunroom")
    with staging.open("wb") as stream:
        stream.write(struct.pack("<4sI", b"CNY7", len(text)))
        stream.write(text)
        for _, verts, faces in groups:
            verts.tofile(stream)
            faces.astype("<u4", copy=False).tofile(stream)
    decode_header(staging)
    staging.replace(path)


def basis(n):
    """Barycentric weights and triangle indices for n subdivisions per edge."""
    pairs = [(r, s) for r in range(n + 1) for s in range(n + 1 - r)]
    table = {p: i for i, p in enumerate(pairs)}
    weights = np.array([(n - r - s, r, s) for r, s in pairs], np.float64) / n
    faces = []
    for r, s in pairs:
        if r + s >= n:
            continue
        a, b = table[r + 1, s], table[r, s + 1]
        faces.append((table[r, s], a, b))
        if r + s + 1 < n:
            faces.append((b, a, table[r + 1, s + 1]))
    return weights, np.asarray(faces, np.uint32)


def tessellate(verts, faces, n):
    """Keep the original tile solids. Replace their top faces with matching grids."""
    corners = verts["xyz"][faces]
    plane = np.max(np.abs(corners[:, :, 2]), axis=1) < 0.0001
    if not plane.any():
        raise ValueError("The polished face of the slab is missing")
    base = corners[plane].astype(np.float64)
    mat = verts[faces[plane, 0]]
    if np.any(mat["kind"] != 2) or np.any(mat["normal"][:, 2] < 32500):
        raise ValueError("Unexpected floor material or normal")
    weights, template = basis(n)
    xyz = (weights @ base).reshape(-1, 3)
    # Share vertices on tile diagonals. The cut edges of neighbouring slabs
    # are deliberately separated by real grout joints.
    rounded = np.rint(xyz[:, :2] * 1000).astype(np.int32)
    _, picks, back = np.unique(rounded, axis=0, return_index=True, return_inverse=True)
    top = mat[picks // len(weights)].copy()
    top["xyz"] = xyz[picks]
    lookup = back.reshape(len(base), len(weights))
    new_faces = lookup[:, template].reshape(-1, 3)
    a, b, c = top["xyz"][new_faces].transpose(1, 0, 2)
    good = (
        np.abs(
            (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1])
            - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
        )
        > 1e-6
    )
    new_faces = new_faces[good].astype(np.uint32)
    keep, old_faces = np.unique(faces[~plane], return_inverse=True)
    return top, new_faces, verts[keep], old_faces.reshape(-1, 3).astype(np.uint32)


def triangles(groups):
    """Trace the static, opaque silhouettes that are large enough to shade the floor."""
    for g, verts, faces in groups:
        # Guide parts and cargo use node -1 as templates. Their positions
        # are assigned at runtime, so their export poses never shade the floor.
        if g["glass"] or g["name"].startswith("Guide_"):
            continue
        pos = np.asarray(verts["xyz"], dtype=np.float32)
        row = pos[faces]
        area = np.cross(row[:, 1] - row[:, 0], row[:, 2] - row[:, 0])
        eligible = faces[(area * area).sum(axis=1) > 400]
        if not len(eligible):
            continue
        for item in g["instances"]:
            if item.get("node", -1) != -1:
                continue
            xf = matrix(item["t"]).astype(np.float32)
            world = pos @ xf[:3, :3].T + xf[:3, 3]
            height = world[:, 2][eligible]
            take = (height.max(axis=1) > 1.8) & (height.min(axis=1) < 750.0)
            if take.any():
                yield world[eligible[take]]


def trace_tree(scene):
    from mathutils.bvhtree import BVHTree

    blocks = list(triangles(scene))
    tri = np.concatenate(blocks).reshape(-1, 3)
    points, back = np.unique(tri.view("V12").reshape(-1), return_inverse=True)
    points = points.view(np.float32).reshape(-1, 3)
    print(
        f"Tracing {len(points):,} vertices and {len(tri) // 3:,} opaque triangles",
        flush=True,
    )
    return BVHTree.FromPolygons(
        points.tolist(), back.reshape(-1, 3).tolist(), all_triangles=True
    )


def occlusion(tree, samples, rays):
    from mathutils import Vector

    # Stratify projected solid angle. Distances are in Unreal centimetres.
    directions = []
    for i in range(rays):
        u = (i + 0.5) / rays
        r = math.sqrt(u)
        a = i * 2.399963229728653
        directions.append(Vector((r * math.cos(a), r * math.sin(a), math.sqrt(1 - u))))
    cast = tree.ray_cast
    out = np.empty(len(samples), dtype=np.float32)
    inv = 1.0 / rays
    for i, (x, y, _) in enumerate(samples.tolist()):
        at = Vector((x, y, 0.381))
        total = 0.0
        for d in directions:
            t = cast(at, d, 742.0)[3]
            if t is not None:
                total += (1.0 - t / 742.0) / (1.0 + t * 0.00385)
        out[i] = total * inv
    return out


def shade_floor(slab, tree, n, rays):
    g, v, t = slab
    start = time.perf_counter()
    top, faces, side, walls = tessellate(v, t, n)
    occluded = occlusion(tree, top["xyz"], rays)
    # Denoise only within each slab. Keep the thin, high-contrast chair feet.
    neighbors = np.concatenate((faces, faces[:, ::-1])).reshape(-1, 3)
    left = neighbors.ravel()
    right = np.roll(neighbors, 1, axis=1).ravel()
    counts = np.maximum(1, np.bincount(left, minlength=len(top)))
    mean = np.bincount(left, weights=occluded[right], minlength=len(top)) / counts
    influence = (0.78 * occluded + 0.22 * mean).clip(0, 1)
    tint = np.exp(-1.28 * influence[:, None] * np.array([[0.96, 1.0, 1.028]]))
    top["rgb"] = np.rint(top["rgb"] * tint).astype(np.uint8)
    print(
        f"{g['name']}  {len(top):,} probes  {time.perf_counter() - start:.1f} s  "
        f"occlusion p50 {np.median(influence):.3f}, p95 {np.quantile(influence, 0.95):.3f}",
        flush=True,
    )
    return g, np.concatenate((side, top)), np.concatenate((walls, faces + len(side)))


def bake(directory, name, rays):
    architecture = directory / (name + ".cny")
    doc, solid = read(architecture)
    if "contact" in doc:
        raise ValueError(
            f"{name} already contains contact shading. Export that library again before baking."
        )
    subjects = list(solid)
    for dep in ["stations", "archive", "review", "instruments"] + (
        ["garden"] if name == "campus" else []
    ):
        subjects.extend(read(directory / (dep + ".cny"))[1])
    tree = trace_tree(subjects)
    targets = set(FLOOR[name])
    n = 18 if name == "campus" else 12
    for i, group in enumerate(solid):
        key = group[0]["name"]
        if key in targets:
            solid[i] = shade_floor(group, tree, n, rays)
            targets.remove(key)
    if targets:
        raise ValueError(f"Unmatched floor groups {targets}")
    doc["contact"] = {"rays": rays, "segments": n}
    save(architecture, doc, solid)


def main(argv):
    args = argparse.ArgumentParser()
    args.add_argument("--scene", type=Path, default=ROOT / "Saved" / "Scene")
    args.add_argument("--rays", type=int, default=128)
    args.add_argument("--only", choices=tuple(FLOOR))
    options = args.parse_args(argv)
    if not 8 <= options.rays <= 2048:
        args.error("Choose between 8 and 2048 hemispherical samples")
    for name in [options.only] if options.only else FLOOR:
        bake(options.scene, name, options.rays)


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])
