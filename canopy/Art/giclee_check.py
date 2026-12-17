"""CPU-only clearance test for the live plotter and its articulated assemblies.

blender -b --factory-startup --threads 2 --python-exit-code 1 --python Art/giclee_check.py
"""

from math import cos, sin, tau
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
from stations_kit import Shop  # noqa: E402
from stations_print import SLOT, printworks  # noqa: E402
from shot_check import SCANNER_X, View, film_shots, grid, press_visibility  # noqa: E402


def mesh(name, pose=Matrix.Identity(4)):
    obj = bpy.data.objects[name]
    matrix = obj.matrix_world @ pose
    return BVHTree.FromPolygons(
        [matrix @ vert.co for vert in obj.data.vertices],
        [tuple(face.vertices) for face in obj.data.polygons],
    )


def bounds(obj):
    p = [obj.matrix_world @ Vector(vertex) for vertex in obj.bound_box]
    return tuple((min(axis), max(axis)) for axis in zip(*p))


def cart_sweep():
    # Test the entire path, including the handle and stops, by sweeping the
    # cart's bounding box towards the outfeed and back to the proofing desk.
    cart = bpy.data.objects["Outbox carriage"]
    (x0, x1), y, z = bounds(cart)
    swept = ((x0, x1 + 1.80), y, z)
    clearance = 100.0
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH" or obj == cart:
            continue
        gap = max(max(a - d, c - b) for (a, b), (c, d) in zip(swept, bounds(obj)))
        assert gap > 0, (obj.name, gap)
        clearance = min(clearance, gap)
    return clearance


def leading_edge(frame, travel):
    # Duplicate the physical arc construction independently in metres.
    def smooth(a, b, x):
        u = min(1.0, max(0.0, (x - a) / (b - a)))
        return u * u * (3 - 2 * u)

    lip = min(travel * 0.35, 0.15)
    bend = smooth(0.18, 0.51, travel) * (0.44 - 0.39 * smooth(2.73, 3, travel))
    radius = lip / max(bend, 0.0001)
    points = []
    for i in range(11):
        angle = bend * i / 10
        s = travel - lip + (radius * sin(angle) if bend > 0.0001 else lip * i / 10)
        h = 0.0016 + radius * (1 - cos(angle))
        points.extend(frame @ Vector((x, -h, 1.5 - s)) for x in (-2, 2))
    return BVHTree.FromPolygons(
        points, [(i, i + 1, i + 3, i + 2) for i in range(0, 20, 2)]
    )


def camera_check(frame):
    view = View(film_shots()["plotter"])
    panel = np.array(
        [frame @ Vector((x, -0.0016, z)) for x in (-2, 2) for z in (-1.5, 1.5)]
    )
    strip = np.array(bpy.data.objects["Scanner"].location) + (0, -0.1455, 0.049)
    targets = {
        "plotter_page": grid(panel),
        "scanner_strip": np.array([strip + (x, 0, 0) for x in SCANNER_X]),
    }
    fixed = [
        mesh(obj.name)
        for obj in bpy.context.scene.objects
        if obj.type == "MESH" and obj.name not in ("Outbox carriage", "Scan carriage")
    ]
    report = press_visibility(
        view, targets, fixed, mesh("Scan carriage"), mesh("Outbox carriage")
    )
    assert all(v["clear"] == v["samples"] for v in report.values()), report
    page = report["plotter_page"]
    assert page["minimum_at_once"] >= page["samples"] * 0.985, page
    print("Print camera:", report)


def run():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    printworks(Shop())
    bpy.context.view_layer.update()
    marks = {ob["cp_move"]: ob for ob in bpy.context.scene.objects if "cp_move" in ob}
    assert set(marks) == {"scanner", "delivery", "feed_roller", "pressure_roller"}
    frame = bpy.data.objects["PlotterPage"].matrix_world
    mouth = frame @ Vector((0, 0, 1.5))
    assert (mouth - Vector(SLOT)).length < 0.00001
    axle = marks["feed_roller"]
    radius = axle["cp_width"] / 2
    contact = frame @ Vector((0, radius, 1.5))
    assert (contact - axle.location).length < 0.00001
    pinch = marks["pressure_roller"]
    small = pinch["cp_width"] / 2
    gap = (pinch.location - axle.location).length - radius - small
    assert abs(gap - 0.0016) < 0.00001
    # Even an uncurled sheet must clear the bed. The tip arcs away from
    # this surface beyond the head. All dimensions below are in metres.
    paper = BVHTree.FromPolygons(
        [
            frame @ Vector((x, -0.0016, z))
            for x, z in ((-2, 1.5), (2, 1.5), (2, -1.5), (-2, -1.5))
        ],
        [(0, 1, 2, 3)],
    )
    obstacles = {
        "platen": mesh("Outfeed table | media"),
        "press": mesh("Giclee press"),
        "paper": paper,
    }
    for name in ("platen", "press"):
        assert not obstacles[name].overlap(paper), name
    checks = 0
    for i in range(13):
        drum = mesh("Metering drum", Matrix.Rotation(i * tau / 13, 4, "X"))
        wheels = mesh(
            "Pressure wheels", Matrix.Rotation(-i * tau * radius / (13 * small), 4, "X")
        )
        assert not wheels.overlap(drum)
        checks += 1
        for name, fixed in obstacles.items():
            hits = drum.overlap(fixed)
            assert not hits, ("drum", i, name, len(hits), hits[:3])
            hits = wheels.overlap(fixed)
            assert not hits, ("wheels", i, name, len(hits), hits[:3])
            checks += 2
    obstacles["drum"] = drum
    obstacles["pressure"] = wheels
    clearance = 1.0
    for v in bpy.data.objects["Scan carriage"].data.vertices:
        p = frame.inverted() @ (marks["scanner"].matrix_world @ v.co)
        if 1.31 <= p.z <= 1.5:
            clearance = min(clearance, -p.y - 0.0016)
    assert 0.004 < clearance < 0.008, clearance
    for i in range(51):
        x = (i / 25 - 1) * 1.86
        carriage = mesh("Scan carriage", Matrix.Translation((x, 0, 0)))
        for name, fixed in obstacles.items():
            hits = carriage.overlap(fixed)
            assert not hits, ("head", x, name, len(hits), hits[:3])
            checks += 1
    obstacles.pop("paper")
    obstacles["head"] = mesh("Scan carriage")
    for i in range(1, 101):
        edge = leading_edge(frame, i * 0.03)
        for name, fixed in obstacles.items():
            hits = edge.overlap(fixed)
            assert not hits, ("curl", i, name, len(hits), hits[:3])
            checks += 1
    gap = cart_sweep()
    camera_check(frame)
    print(
        f"{checks} moving assembly checks passed. Head gap {1000 * clearance:.2f} mm. "
        f"Cart clearance at least {gap:.3f} m."
    )


if __name__ == "__main__":
    run()
