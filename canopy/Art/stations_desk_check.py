"""CPU-only clearance checks for the 38 Canopy desks.

blender -b --factory-startup --python-exit-code 1 --python Art/stations_desk_check.py -- --out <temporary directory> [--baseline <original stations.cny>]
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import importlib
import json
import struct
import sys
from collections import Counter
from math import ceil
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stations  # noqa: E402
import desk_displays  # noqa: E402
import weave  # noqa: E402

CHANGED = (
    "Desk tools ",
    "Acoustic spine | ",
    "Upholstered return | ",
    "Myrtle ",
    "Ficus ",
)
FURNITURE = ("Oak lift desk", "Swivel | ", "Triptych | Carriage")
# Offsets in station metres, adapted from the camera presets in Film.cpp.
SHOTS = {
    "code": ((0, 0.53, 0.031), (0, 0, 0)),
    "hands": ((0.46, 0.71, 0.31), (-0.12, 0.48, -0.33)),
    "face": ((0.75, 0.08, 0.59), (0, 0.85, 0.23)),
    "seat": ((0.93, 1.53, 0.77), (0, 0.39, -0.03)),
    "wide": ((0.09, 1.32, 1.66), (0.01, 0.11, -0.04)),
}


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = False
    gc.collect()


def unpack(path):
    with path.open("rb") as stream:
        magic, n = struct.unpack("<4sI", stream.read(8))
        doc = json.loads(stream.read(n))
        assert magic == b"CNY7" and doc["tag"] == "stations"
        immutable = {}
        for group in doc["groups"]:
            size = 28 * group["vertices"] + 4 * group["indices"]
            data = stream.read(size)
            assert len(data) == size
            if not group["name"].startswith(CHANGED):
                immutable[group["name"]] = (
                    hashlib.sha256(data).digest(),
                    group["instances"],
                )
        assert not stream.read(1)
    triangles = sum(
        len(group["instances"]) * group["indices"] // 3 for group in doc["groups"]
    )
    return (doc["anchors"], doc["nodes"], immutable), triangles


def geometry(ob):
    data = ob.data
    points = np.empty((len(data.vertices), 3), dtype=np.float32)
    data.vertices.foreach_get("co", points.ravel())
    matrix = np.asarray(ob.matrix_world)
    points = points @ matrix[:3, :3].T + matrix[:3, 3]
    assert np.isfinite(points).all()
    data.calc_loop_triangles()
    faces = np.empty((len(data.loop_triangles), 3), dtype=np.int32)
    data.loop_triangles.foreach_get("vertices", faces.ravel())
    return points, faces


def surface(objects):
    vertices, triangles, labels = [], [], []
    for ob in objects:
        pts, faces = geometry(ob)
        if ob.name.startswith("Oak lift desk"):
            # The clamp, cup and paper rests intentionally touch the oak.
            faces = faces[pts[faces, 2].min(axis=1) > 0.801]
        triangles.extend((faces + len(vertices)).tolist())
        labels.extend([ob.name] * len(faces))
        vertices.extend(pts.tolist())
    return BVHTree.FromPolygons(vertices, triangles, all_triangles=True), labels


def world(screen, offset):
    x, y, z = offset
    # In Unreal the screen's local +Y faces its user. In Blender this is -Y.
    return screen @ Vector((x, -y, z))


def pixels(mark):
    for x in np.linspace(-mark["cp_width"] * 0.499, mark["cp_width"] * 0.499, 13):
        for z in np.linspace(-mark["cp_height"] * 0.499, mark["cp_height"] * 0.499, 9):
            yield world(mark.matrix_world, (x, 0.0001, z))


def camera_samples():
    for index in range(38):
        display = bpy.data.objects[f"Screen_{index:02}"]
        side = bpy.data.objects[f"SideScreen_{index:02}"]
        task = bpy.data.objects[f"TaskScreen_{index:02}"]
        screen = display.matrix_world
        for kind, (offset, aim) in SHOTS.items():
            targets = [world(screen, aim)]
            if kind in ("code", "seat", "wide"):
                targets.extend(pixels(display))
                if kind in ("seat", "wide"):
                    targets.extend(pixels(side))
                    targets.extend(pixels(task))
            if kind in ("hands", "seat"):
                targets.extend(
                    world(screen, (x, y, -0.328))
                    for x in np.linspace(-0.212, 0.335, 11)
                    for y in np.linspace(0.356, 0.51, 5)
                )
            if kind in ("face", "seat"):
                targets.extend(
                    world(screen, (x, 0.85, z))
                    for x in np.linspace(-0.232, 0.232, 9)
                    for z in np.linspace(0.035, 0.49, 9)
                )
            yield index, kind, world(screen, offset), targets
        for mark in (side, task):
            yield (
                index,
                "portrait",
                world(mark.matrix_world, (0, 0.49, 0.021)),
                list(pixels(mark)),
            )


def check_desks(out, baseline):
    if not bpy.app.background or out.resolve() == weave.BIN.resolve():
        raise ValueError(
            "Run in background Blender with a separate temporary directory"
        )
    fresh()
    stations.build()
    bpy.context.view_layer.update()
    weave.BIN = out
    weave.compile_scene("stations")
    new, triangles = unpack(out / "stations.cny")
    if baseline:
        old, faces = unpack(baseline)
        assert old == new, "Fixed meshes, anchors or moving pivots changed"
        assert triangles <= faces * 1.05, "Placed mesh budget exceeded"
        print(
            "UNCHANGED",
            len(old[0]),
            "anchors",
            len(old[1]),
            "pivots",
            len(old[2]),
            "fixed meshes",
        )
        print("BUDGET", faces, triangles, round(100 * (triangles / faces - 1), 3), "%")
    objects = bpy.context.scene.objects[:]
    desks = [o for o in objects if o.type == "MESH" and o.name.startswith(CHANGED)]
    fixed = [o for o in objects if o.type == "MESH" and o.name.startswith(FURNITURE)]
    fittings, labels = surface(desks)
    protected, parts = surface(fixed)
    screens, _ = surface([o for o in fixed if o.name.startswith("Triptych |")])
    cubicles, _ = surface(
        [
            o
            for o in objects
            if o.type == "MESH"
            and o.name.startswith(
                ("Book caddy", "Reference books", "Slatted planter", "Swivel | ")
            )
        ]
    )
    assert not screens.overlap(cubicles), (
        "Display housing intersects a chair or cabinet"
    )
    contacts = Counter((labels[a], parts[b]) for a, b in fittings.overlap(protected))
    print("PROTECTED", len(fixed), "contacts", contacts.most_common(12), flush=True)
    assert not contacts, "A chair or display intersects a furnishing"
    for role, _, _, width in desk_displays.PANELS:
        marks = [o for o in objects if o.name.startswith(role + "_")]
        assert len(marks) == 38
        for mark in marks:
            seat = bpy.data.objects["Seat_" + mark.name[-2:]]
            face = world(seat.matrix_world, (0, 0, 1.36))
            normal = mark.matrix_world.to_3x3() @ Vector((0, -1, 0))
            delta = (face - mark.matrix_world.translation).normalized()
            assert normal.dot(delta) > 0.9, mark.name
            assert abs(mark["cp_width"] - width) < 1e-5
            assert abs(mark["cp_height"] - desk_displays.HEIGHT) < 1e-5
    cloth, _ = surface(
        [
            o
            for o in desks
            if o.name.startswith(("Acoustic spine", "Upholstered return"))
        ]
    )
    plants, _ = surface([o for o in desks if o.name.startswith(("Ficus ", "Myrtle "))])
    assert not cloth.overlap(plants), "A plant intersects an acoustic panel"
    shots = list(camera_samples())
    tested, blocked = Counter(), Counter()
    clearance = 999
    for index, kind, eye, targets in shots:
        clearance = min(clearance, fittings.find_nearest(eye)[3])
        for point in targets:
            delta = point - eye
            hit = fittings.ray_cast(eye, delta.normalized(), delta.length - 0.001)
            tested[kind] += 1
            if hit[0] is not None:
                blocked[(index, kind, labels[hit[2]])] += 1
            if (
                screens.ray_cast(eye, delta.normalized(), delta.length - 0.001)[0]
                is not None
            ):
                blocked[(index, kind, "display housing")] += 1
    print(
        "SIGHT",
        dict(tested),
        "nearest m",
        round(clearance, 4),
        "blocked",
        blocked.most_common(18),
        flush=True,
    )
    assert clearance > 0.075 and not blocked
    boxes = []
    for group in bpy.data.collections:
        if group.name.startswith("Workshop | Design island"):
            points = np.vstack(
                [
                    geometry(o)[0]
                    for o in group.objects
                    if o.type == "MESH" and o.name.startswith(CHANGED)
                ]
            )
            boxes.append((points.min(axis=0), points.max(axis=0)))
    assert len(boxes) == 11 and all(
        0.25 < low[2] and high[2] < 2.5 for low, high in boxes
    )
    return fittings, labels, boxes, shots


def check_operator():
    """The same linked carriage serves both orientations and all desk badges."""
    import robots
    from stations_kit import IDENTITY, Shop

    fresh()
    shop = Shop()
    shop.section("Camera checks")
    desk_displays.mount(shop, IDENTITY, 0)
    root = robots.build()
    bpy.context.view_layer.update()
    meshes = [o for o in root.children_recursive if o.type == "MESH"]
    # Include every head in every pose, even hidden alternatives. The union is
    # a conservative obstruction test, independent of the selected runner.
    panels = [bpy.data.objects[key + "_00"] for key, *_ in desk_displays.PANELS]
    center = panels[0].matrix_world
    targets = [p for mark in panels for p in pixels(mark)]
    shots = [(world(center, SHOTS["wide"][0]), targets)]
    for i, mark in enumerate(panels):
        offset = SHOTS["code"][0] if not i else (0, 0.49, 0.021)
        shots.append((world(mark.matrix_world, offset), list(pixels(mark))))
    rig, _ = surface(
        [o for o in bpy.context.scene.objects if o.name.startswith("Triptych |")]
    )
    tested = 0
    for mode in ("Type", "Review", "Glance", "Wait"):
        for moment in (0.0, 0.69, 1.25, 2.4, 3.8):
            robots.pose(root, mode, moment)
            bpy.context.view_layer.update()
            body, _ = surface(meshes)
            assert not body.overlap(rig), (mode, moment, "operator and mount")
            for eye, points in shots:
                for point in points:
                    d = point - eye
                    hit = body.ray_cast(eye, d.normalized(), d.length)
                    assert hit[0] is None, (
                        mode,
                        moment,
                        "operator in view",
                        eye,
                        point,
                    )
                    tested += 1
    print("OPERATOR", tested, "rays clear", flush=True)


def check_world(key, fittings, labels, boxes, shots):
    fresh()
    names = ["loft"] if key == "harbor" else ["campus", "garden"]
    names.extend((key, "archive", "review", "tug", "instruments"))
    if key in ("mesa", "circuit"):
        names.append("sandstone" if key == "mesa" else "pitlane")
    for name in names:
        importlib.import_module(name).build()
    bpy.context.view_layer.update()
    scene = bpy.context.scene
    contacts = Counter()
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        bounds = np.array([obj.matrix_world @ Vector(p) for p in obj.bound_box])
        low, high = bounds.min(axis=0), bounds.max(axis=0)
        if not any((high > a).all() and (low < b).all() for a, b in boxes):
            continue
        exterior, _ = surface([obj])
        for a, _ in fittings.overlap(exterior):
            contacts[(labels[a], obj.name)] += 1
    current = bpy.context.evaluated_depsgraph_get()
    for index, kind, eye, targets in shots:
        point = targets[0]
        delta = point - eye
        hit = scene.ray_cast(
            current, eye, delta.normalized(), distance=delta.length - 0.001
        )
        if hit[0]:
            contacts[(index, kind, hit[4].name)] += 1
    routes = {}
    for prefix in ("WalkA_", "WalkB_", "Van_", "Track_", "TramA_", "TramB_"):
        route = sorted(
            (o for o in scene.objects if o.name.startswith(prefix)),
            key=lambda o: o.name,
        )
        if not route:
            continue
        distance = 999
        for a, b in zip(route, route[1:]):
            p, q = a.matrix_world.translation, b.matrix_world.translation
            steps = max(1, ceil((q - p).length / 0.20))
            for step in range(steps + 1):
                center = p.lerp(q, step / steps) + Vector((0, 0, 0.91))
                distance = min(distance, fittings.find_nearest(center)[3])
        routes[prefix] = round(distance, 3)
    print(
        "MAP", key, "contacts", contacts.most_common(10), "routes m", routes, flush=True
    )
    assert not contacts
    assert min(routes.values()) > 1.5


def run(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--desks-only", action="store_true")
    args = parser.parse_args(argv)
    data = check_desks(args.out.absolute(), args.baseline)
    check_operator()
    if not args.desks_only:
        for district in ("redwood", "circuit", "harbor", "mesa"):
            check_world(district, *data)


if __name__ == "__main__":
    run(sys.argv[sys.argv.index("--") + 1 :])
