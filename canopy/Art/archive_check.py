"""Verify the archive against the two furnished sites, independently of live data.

In a factory-startup Blender process, invoke Art/archive_check.py with
--out <temporary directory> and optionally --preview.
"""

from __future__ import annotations

import argparse
import importlib
import json
import struct
import sys
import time
from itertools import combinations
from math import atan, degrees, hypot
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import archive  # noqa: E402
import weave  # noqa: E402
from stations_kit import xf  # noqa: E402

FRAME = xf(archive.CENTER, archive.YAW)
LOCAL = FRAME.inverted()
TOL = 0.00015  # Preserve real contact with the shelf and the floor.


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = False


def coords(obj):
    mesh = obj.data
    xyz = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    mesh.vertices.foreach_get("co", xyz.ravel())
    matrix = np.asarray(LOCAL @ obj.matrix_world)
    return xyz @ matrix[:3, :3].T + matrix[:3, 3]


def triangles(obj, xyz):
    mesh = obj.data
    mesh.calc_loop_triangles()
    faces = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", faces.ravel())
    return xyz[faces]


def hits(tris, lo, hi):
    """Triangle versus local box, using all thirteen separating-axis tests."""
    mask = ((tris.max(axis=1) > lo + TOL) & (tris.min(axis=1) < hi - TOL)).all(axis=1)
    if not mask.any():
        return False
    points = tris[mask] - 0.5 * (lo + hi)
    extent = (hi - lo) * 0.5
    edges = [points[:, i] - points[:, i - 1] for i in range(3)]
    live = np.ones(len(points), dtype=bool)
    axes = [np.cross(edges[0], edges[1])]
    axes.extend(np.cross(edge, axis) for edge in edges for axis in np.eye(3))
    for axis in axes:
        dist = np.einsum("bij,bj->bi", points, axis)
        length = abs(axis) @ extent
        live &= (dist.min(axis=1) <= length) & (dist.max(axis=1) >= -length)
    return bool(live.any())


def check_archive(out):
    fresh()
    archive.build()
    bpy.context.view_layer.update()
    scene = bpy.context.scene
    fixed = []
    slots = []
    bounds = []
    image = []
    forward = (Vector(archive.LOOK) - Vector(archive.EYE)).normalized()
    right = forward.cross(Vector((0, 0, 1))).normalized()
    basis = np.array([right, right.cross(forward), forward]).T
    matrix = np.asarray(FRAME)
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        xyz = coords(obj)
        assert np.isfinite(xyz).all() and not obj.hide_render
        screen = (xyz @ matrix[:3, :3].T + matrix[:3, 3] - archive.EYE) @ basis
        assert screen[:, 2].min() > 0
        uv = 0.5 + screen[:, :2] * archive.LENS / (screen[:, 2:3] * [36, 20.25])
        image.extend((uv.min(axis=0), uv.max(axis=0)))
        low, high = xyz.min(axis=0), xyz.max(axis=0)
        bounds.extend((low, high))
        if "cp_move" in obj:
            assert obj.parent is None and obj["cp_move"] == obj.name
            slots.append((obj.name, low, high))
        else:
            fixed.append((obj.name, triangles(obj, xyz)))
    slots.sort(key=lambda slot: slot[0])
    names = [f"Volume_{n:02}" for n in range(archive.VOLUMES)]
    assert [name for name, _, _ in slots] == names
    print("FRAME", np.min(image, axis=0), np.max(image, axis=0), flush=True)
    assert np.min(image) > 0.04 and np.max(image) < 0.96
    gaps = []
    for (a, low, high), (b, other, top) in combinations(slots, 2):
        separation = np.maximum(other - high, low - top).max()
        assert separation > 0.003, (a, b, separation)
        gaps.append(float(separation))
    for i, (name, low, high) in enumerate(slots):
        assert abs(low[2] - archive.SHELVES[i // 24]) < TOL, name
        swept = low - np.array([0, 0.10, 0])
        for fixed_name, mesh in fixed:
            assert not hits(mesh, swept, high), (name, fixed_name)
    weave.BIN = out
    weave.compile_scene("archive")
    with (out / "archive.cny").open("rb") as stream:
        magic, length = struct.unpack("<4sI", stream.read(8))
        doc = json.loads(stream.read(length))
    assert magic == b"CNY7" and doc["tag"] == "archive"
    assert [item["name"] for item in doc["nodes"]] == names
    assert all(item["role"] == "move" and item["parent"] == -1 for item in doc["nodes"])
    placed = [
        item["node"]
        for group in doc["groups"]
        for item in group["instances"]
        if item["node"] >= 0
    ]
    assert sorted(placed) == list(range(archive.VOLUMES))
    for name in ("ArchiveCamera", "ArchiveTarget"):
        assert name in doc["anchors"]
    print(
        "SLOTS",
        len(slots),
        "minimum gap mm",
        round(min(gaps) * 1000, 3),
        "reveal mm",
        100,
        flush=True,
    )
    return np.min(bounds, axis=0), np.max(bounds, axis=0)


def route_clearance(scene):
    center = Vector(archive.CENTER[:2])
    distances = []
    for prefix in ("WalkA_", "WalkB_"):
        route = [
            ob.matrix_world.translation.xy.copy()
            for ob in sorted(
                (ob for ob in scene.objects if ob.name.startswith(prefix)),
                key=lambda ob: ob.name,
            )
        ]
        assert len(route) > 2
        for a, b in zip(route, route[1:], strict=False):
            d = b - a
            t = max(0.0, min(1.0, (center - a).dot(d) / max(d.length_squared, 1e-12)))
            distances.append((center - a - d * t).length)
    seats = [
        (center - ob.matrix_world.translation.xy).length
        for ob in scene.objects
        if ob.name.startswith("Seat_")
    ]
    assert len(seats) == 38
    assert min(distances) > 4 and min(seats) > 3.5
    return min(distances), min(seats)


def check_site(modules, bounds):
    fresh()
    for module in modules:
        importlib.import_module(module).build()
    bpy.context.view_layer.update()
    scene = bpy.context.scene
    graph = bpy.context.evaluated_depsgraph_get()
    lo, hi = bounds
    lo = lo - np.array([0.08, 1.10, 0.0])
    hi = hi + np.array([0.08, 0.08, 0.08])
    lo[2] = 0.012
    camera = np.array(LOCAL @ Vector(archive.EYE))
    boxes = [(lo, hi), (camera - 0.18, camera + 0.18)]
    tested = 0
    for ob in scene.objects:
        if ob.type != "MESH":
            continue
        m = LOCAL @ ob.matrix_world
        b = np.array([m @ Vector(v) for v in ob.bound_box])
        nearby = [
            (a, z)
            for a, z in boxes
            if (b.max(axis=0) > a).all() and (b.min(axis=0) < z).all()
        ]
        if not nearby:
            continue
        tris = triangles(ob, coords(ob))
        tested += len(tris)
        for a, z in nearby:
            assert not hits(tris, a, z), (modules, ob.name)
    # Verify a load-bearing contact under every adjustable foot.
    for x in (-1.169, 0.014, 1.169):
        for y in (-0.218, 0.218):
            point = FRAME @ Vector((x, y, 0.07))
            ok, pos, *_ = scene.ray_cast(graph, point, (0, 0, -1), distance=0.1)
            assert ok and abs(pos.z) < 0.002, (x, y, pos.z)
    # The view cone is tested against the existing furnishings before adding
    # the archive. Every tested endpoint is on the future front elevation.
    eye = Vector(archive.EYE)
    for x in np.linspace(-1.407, 1.407, 13):
        for z in np.linspace(0.043, 2.393, 10):
            delta = FRAME @ Vector((x, -0.24, z)) - eye
            hit = scene.ray_cast(
                graph, eye, delta.normalized(), distance=delta.length - 0.01
            )
            assert not hit[0], (modules, hit[4].name, x, z)
    paths, seats = route_clearance(scene)
    print(
        "SITE",
        modules,
        "nearby tris",
        tested,
        "paths m",
        round(paths, 3),
        "seat m",
        round(seats, 3),
        "cabinet radius m",
        round(hypot(hi[0], hi[1]), 3),
        "clear approach m",
        1.10,
        "clear rays",
        130,
        flush=True,
    )


def preview(out):
    """Use the master scene's own afternoon sun, sky and linked redwoods."""
    import master
    import redwood

    redwood.build()
    grove, _ = master.build_layer("forest", "Archive proof | Redwood grove")
    master.forest_at_anchors(grove)
    archive.build()
    scene = bpy.context.scene
    master.photograph(scene)
    master.configure(scene, True)
    from render_device import configure_device

    configure_device([scene])
    camera = bpy.data.cameras.new("Archive detail")
    camera.lens = archive.LENS
    camera.sensor_width = 36
    camera.sensor_fit = "HORIZONTAL"
    camera.clip_start = 0.03
    camera.clip_end = 1200
    camera.dof.use_dof = True
    camera.dof.focus_distance = (Vector(archive.LOOK) - Vector(archive.EYE)).length
    camera.dof.aperture_fstop = 6.3
    camera.dof.aperture_blades = 8
    obj = bpy.data.objects.new("Archive detail", camera)
    scene.collection.objects.link(obj)
    obj.location = archive.EYE
    obj.rotation_euler = (
        (Vector(archive.LOOK) - Vector(archive.EYE)).to_track_quat("-Z", "Y").to_euler()
    )
    scene.camera = obj
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.cycles.samples = 36
    scene.render.filepath = str(out / "Archive-preview.png")
    print(
        "CAMERA",
        archive.EYE,
        archive.LOOK,
        archive.LENS,
        "horizontal angle",
        degrees(2 * atan(18 / archive.LENS)),
        flush=True,
    )
    start = time.monotonic()
    bpy.ops.render.render(write_still=True)
    print("PREVIEW", round(time.monotonic() - start, 2), "seconds", flush=True)


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    out = args.out.absolute()
    out.mkdir(parents=True, exist_ok=True)
    bounds = check_archive(out)
    print("BOUNDS", bounds, flush=True)
    check_site(("stations", "loft"), bounds)
    check_site(("stations", "campus", "garden"), bounds)
    if args.preview:
        preview(out)


if __name__ == "__main__":
    run()
