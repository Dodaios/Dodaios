"""CPU-only comparison of both exported worker libraries in background Blender.

Run blender -b --factory-startup --python-exit-code 1 --python Art/robot_lod_check.py
with -- --out <temporary directory>. Writes two test CNYs and a JSON report.
The unchanged full-size badges are excluded from both sets of visibility rays.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "Tools"))
import meshcheck  # noqa: E402
import robots  # noqa: E402
import robots_far  # noqa: E402
import weave  # noqa: E402

# Test at the proposed transition, with four subpixel samples per pixel.
PIXELS_PER_METRE = 130 / 1.94
SAMPLES = 2
POSES = (
    ("Stand", 0.0, 48),
    ("Type", 3.19, 0),
    ("Review", 2.45, 22),
    ("Walk", 0.16, 42),
    ("Walk", 0.41, 42),
    ("Inspect", 4.12, 38),
    ("Print", 5.25, 40),
    ("Match", 2.56, 50),
    ("Compare", 8.44, 51),
)
VIEWS = {
    "front": (0, -1, 0),
    "side": (1, 0, 0),
    "back": (0, 1, 0),
    "three_quarter": (-1, -1, 0.38),
    "home": (0.01, -1, 0.85),
    "overhead": (0.11, 0.12, 1),
}


def read(path):
    """Keep local coordinates and packed material data from the actual CNY."""
    doc, offset, _ = meshcheck.decode_header(path)
    parts = {}
    with path.open("rb") as stream:
        stream.seek(offset)
        for group in doc["groups"]:
            raw = np.fromfile(stream, meshcheck.VERTEX, group["vertices"])
            faces = np.fromfile(stream, "<u4", group["indices"]).reshape(-1, 3)
            name = group["name"]
            if name.startswith("Badge | "):
                continue
            assert name.startswith("Worker | ") and name.endswith(" | surfaces")
            assert name not in parts
            xyz = raw["xyz"] * [0.01, -0.01, 0.01]
            finish = raw.view("u1").reshape(len(raw), -1)[:, -10:].copy().view("V10")
            parts[name] = (xyz, faces, finish.ravel()[faces[:, 0]])
    return doc, parts


def bounds(points):
    return np.concatenate([points.min(axis=0), points.max(axis=0)])


def check_exports(folder):
    full, source = read(folder / "robots.cny")
    far, reduced = read(folder / "robots_far.cny")
    assert full["nodes"] == far["nodes"]
    assert len(source) == len(reduced) == len(far["groups"]) == 36
    assert source.keys() == reduced.keys()
    instances = {g["name"]: g["instances"] for g in full["groups"]}
    for group in far["groups"]:
        name = group["name"]
        assert group["instances"] == instances[name], name
        x, _, colors = source[name]
        y, _, low_colors = reduced[name]
        assert np.array_equal(bounds(x), bounds(y)), name
        assert np.array_equal(np.unique(colors), np.unique(low_colors)), name
    return source, reduced


def shape(parts, matrices):
    points, indices, finishes = [], [], []
    start = 0
    for name, (xyz, faces, colors) in parts.items():
        frame = matrices[name]
        points.append(xyz @ frame[:3, :3].T + frame[:3, 3])
        indices.append(faces + start)
        finishes.append(colors)
        start += len(xyz)
    cloud = np.vstack(points)
    tree = BVHTree.FromPolygons(
        cloud.tolist(), np.vstack(indices).tolist(), all_triangles=True
    )
    return cloud, tree, np.concatenate(finishes)


def compare(full, far, direction):
    """Cast identical orthographic rays. Distances are in threshold-screen pixels."""
    toward_eye = Vector(direction).normalized()
    right = Vector((0, 0, 1)).cross(toward_eye).normalized()
    up = toward_eye.cross(right)
    basis = np.column_stack((right, up))
    a = bounds(full[0] @ basis) * PIXELS_PER_METRE
    b = bounds(far[0] @ basis) * PIXELS_PER_METRE
    x0, y0 = np.floor(np.minimum(a[:2], b[:2]) * SAMPLES).astype(int)
    x1, y1 = np.ceil(np.maximum(a[2:], b[2:]) * SAMPLES).astype(int)
    step = 1 / (PIXELS_PER_METRE * SAMPLES)
    u = [right * ((x + 0.5) * step) for x in range(x0, x1)]
    v = [up * ((y + 0.5) * step) + toward_eye * 4 for y in range(y0, y1)]
    rays = [base + dx for base in v for dx in u]
    forward = -toward_eye

    def hit_ids(tree):
        hits = (tree.ray_cast(ray, forward, 8.0)[2] for ray in rays)
        return np.fromiter(
            (i if i is not None else -1 for i in hits), np.int32, count=len(rays)
        )

    i, j = hit_ids(full[1]), hit_ids(far[1])
    common = (i >= 0) & (j >= 0)
    union = (i >= 0) | (j >= 0)
    return dict(
        rays=len(rays),
        silhouette_iou=round(float(common.sum() / union.sum()), 6),
        area_change_pct=round(float(100 * ((j >= 0).sum() / (i >= 0).sum() - 1)), 4),
        bounds_error_px=round(float(np.max(abs(a - b))), 4),
        same_finish=round(float(np.mean(full[2][i[common]] == far[2][j[common]])), 6),
    )


def run(folder):
    if not bpy.app.background or folder.resolve() == weave.BIN.resolve():
        raise ValueError("Use background Blender with a separate temporary directory")
    weave.BIN = folder
    for module in (robots, robots_far):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.preferences.edit.use_global_undo = False
        root = module.build()
        weave.compile_scene(module.__name__)
    full, far = check_exports(folder)
    meshes = [obj for obj in root.children_recursive if obj.type == "MESH"]
    rows = []
    for mode, seconds, number in POSES:
        robots.pose(root, mode, seconds, number * 1.0199)
        bpy.context.view_layer.update()
        transforms = {obj.data.name: np.array(obj.matrix_world) for obj in meshes}
        original, reduced = shape(full, transforms), shape(far, transforms)
        for view, direction in VIEWS.items():
            rows.append(
                dict(
                    mode=mode,
                    seconds=seconds,
                    view=view,
                    **compare(original, reduced, direction),
                )
            )
    result = dict(
        groups=len(far),
        full_triangles=sum(len(part[1]) for part in full.values()),
        far_triangles=sum(len(part[1]) for part in far.values()),
        pixels_per_metre=round(PIXELS_PER_METRE, 6),
        samples_per_pixel=SAMPLES**2,
        rays_per_library=sum(row["rays"] for row in rows),
        views=len(rows),
        min_iou=min(row["silhouette_iou"] for row in rows),
        mean_iou=round(float(np.mean([row["silhouette_iou"] for row in rows])), 6),
        min_same_finish=min(row["same_finish"] for row in rows),
        max_bounds_error_px=max(row["bounds_error_px"] for row in rows),
        max_area_change_pct=max(abs(row["area_change_pct"]) for row in rows),
    )
    print(json.dumps(result, indent=2), flush=True)
    (folder / "silhouette.json").write_text(
        json.dumps(dict(result, samples=rows), indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    assert 8000 <= result["far_triangles"] <= 14000
    assert result["min_iou"] >= 0.95 and result["max_bounds_error_px"] < 1.0
    assert result["min_same_finish"] >= 0.9


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(
        sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    )
    run(args.out.absolute())
