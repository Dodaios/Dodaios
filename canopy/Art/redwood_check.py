"""Blender background audit for the assembled dry landscape, with no file writes."""

import sys
from math import hypot
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def positions(obj):
    m = np.asarray(obj.matrix_world)
    points = np.empty(len(obj.data.vertices) * 3, dtype="f4")
    obj.data.vertices.foreach_get("co", points)
    return points.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]


def support(tree, x, y, z, band):
    """First upward-facing support immediately beneath a surveyed point."""
    point, _, _, _ = tree.ray_cast((x, y, z + band), (0, 0, -1), 2 * band)
    if point is None:
        raise AssertionError(f"No support near {(x, y, z)}")
    return point.z


def verify_ferry(boat, pivot, deps):
    if boat.parent != pivot:
        raise AssertionError("Ferry must follow the inlet rig")
    width, length, _ = boat.dimensions
    if abs(width - 3.6) > 0.001 or abs(length - 8.4) > 0.001:
        raise AssertionError(f"Unexpected ferry envelope: {width} x {length}")
    mesh = BVHTree.FromObject(boat, deps)
    for x in (-1.043, 1.043):
        for y in (-2.72, 0, 2.72):
            hit = mesh.ray_cast((x, y, -1), (0, 0, 1), 1)[0]
            if hit is None:
                raise AssertionError(f"Missing submerged hull at {(x, y)}")
    if mesh.ray_cast((0, 0, -1), (0, 0, 1), 1)[0] is not None:
        raise AssertionError("The water channel between the hulls must be clear")
    # Verify both lounge arms, a clear aisle and headroom under the roof.
    for x, y, low, high in (
        (0, 3.53, 1.04, 1.08),
        (-0.85, 2.65, 1.04, 1.08),
        (0.85, 2.65, 1.04, 1.08),
        (0, 2.5, 0.63, 0.65),
    ):
        hit = mesh.ray_cast((x, y, 3), (0, 0, -1), 3)[0]
        if hit is None or not low < hit.z < high:
            raise AssertionError(f"Unexpected boarding deck at {(x, y)}")
    for x in (-0.16, 0, 0.16):
        for i in range(32):
            if mesh.ray_cast((x, -1 + i * 0.1, 0.66), (0, 0, 1), 1.32)[0] is not None:
                raise AssertionError("Obstructed cabin aisle")
    if mesh.ray_cast((-0.47, -0.77, 1.72), (0, -1, 0), 0.95)[0] is not None:
        raise AssertionError("Blocked helm sightline")


def verify_wheel(joint):
    """Check legroom and the bottom of the speed readout across the full steering range."""
    mesh = joint.children[0]
    faces = [poly.vertices[:] for poly in mesh.data.polygons]
    eye = Vector((-0.47, -0.77, 1.72))
    for angle in np.linspace(-1.98, 1.98, 21):
        pose = joint.matrix_local @ Matrix.Rotation(angle, 4, "Y") @ mesh.matrix_local
        points = [pose @ vertex.co for vertex in mesh.data.vertices]
        if min(point.z for point in points) - 0.642 < 0.53:
            raise AssertionError("Wheel enters the knee space above the deck")
        wheel = BVHTree.FromPolygons(points, faces)
        for x in (-0.58, -0.48, -0.38):
            sight = Vector((x, -1.783, 1.488)) - eye
            if wheel.ray_cast(eye, sight.normalized(), sight.length)[0] is not None:
                raise AssertionError("Wheel obscures the instrument cluster")


def verify_landing(landing):
    from redwood_quay import DECK
    from redwood_survey import PIER

    # Check the walking surface and the drain below each joint. A single
    # solid top underneath the planks would cover all the open seams.
    for i in range(100):
        x = PIER + (i - 49.5) * 0.2036
        top = support(landing, x, -111.15, DECK, 0.012)
        if abs(top - (DECK - 0.001)) > 0.0005:
            raise AssertionError(f"Bad landing height at board {i}")
        if i:
            drain = support(landing, x - 0.1018, -111.15, DECK, 0.09)
            if not 0.05 < top - drain < 0.06:
                raise AssertionError(f"Closed joint at board {i}")


def verify():
    from redwood_blocks import BRIDGES, LOTS, avenue
    from redwood_survey import (
        HEIGHT_GRID,
        RAIL,
        SAMPLES,
        SOUNDINGS,
        TIDE,
        WALK,
        bridge_level,
        elevation,
    )

    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    members = bpy.context.scene.objects

    def tree(name):
        return BVHTree.FromObject(members[name], deps)

    verify_ferry(members["Horizon 01"], members["GroveFerry"], deps)
    for name in ("HelmWheel", "HelmThrottle"):
        if members[name].parent != members["GroveFerry"] or not members[name].children:
            raise AssertionError(f"Unattached ferry control: {name}")
    verify_wheel(members["HelmWheel"])
    verify_landing(tree("Marsh landing"))
    ground = tree("Arroyo watershed")
    pavement = tree("Town pavement")
    guideway = tree("Arroyo guideway")
    water = tree("Tidal reach")
    transit = 0
    roots = 0
    planted = 0
    beds = {}
    max_error = 0.0
    for obj in members:
        x, y, z = obj.matrix_world.translation
        label = obj.data.name if obj.type == "MESH" else obj.name
        if label.startswith("Ground flora "):
            if label not in beds:
                beds[label] = [p.co.copy() for p in obj.data.vertices if p.co.z < -0.22]
            if not beds[label]:
                raise AssertionError(f"Missing roots for {label}")
            for local in beds[label]:
                p = obj.matrix_world @ local
                if p.z > elevation(p.x, p.y) + 0.001:
                    raise AssertionError(
                        f"Floating plant root at {tuple(p)} in {obj.name}"
                    )
            if z < TIDE + 0.23:
                raise AssertionError(f"Submerged planting bed {obj.name}")
            planted += 1
        if label.startswith(("Tree_", "Douglas fir ", "Bay maple ", "Ridge cedar ")):
            actual = support(ground, x, y, z, 1)
            error = max(abs(z - actual), abs(z - elevation(x, y)))
            if error > 0.001:
                raise AssertionError(
                    f"Unrooted tree {obj.name} at {(x, y, z)} by {error:.5f} m"
                )
            max_error = max(max_error, error)
            roots += 1
        if obj.type != "MESH" or obj.parent is not None or label == "Arroyo guideway":
            continue
        if hypot(x, y) > 153 or label in ("Arroyo watershed", "Tidal reach"):
            continue
        if z + max(q[2] for q in obj.bound_box) * obj.scale.z < RAIL:
            continue
        pts = positions(obj)
        px, py, pz = pts.T
        dx, dy = abs(px) - 49.0, abs(py - 5) - 27.0
        gap = (
            np.hypot(np.maximum(dx, 0), np.maximum(dy, 0))
            + np.minimum(np.maximum(dx, dy), 0)
            - 45.0
        )
        # The outer front corner swings farther out than the side of a moving coach.
        hit = np.flatnonzero(
            (gap > -1.26) & (gap < 1.396) & (pz > RAIL + 0.025) & (pz < RAIL + 3.32)
        )
        if len(hit):
            raise AssertionError(
                f"{obj.name} enters the railway envelope at {pts[hit[0]]}"
            )
        transit += len(pts)
    if planted < 2000:
        raise AssertionError("Ground cover assembly is incomplete")
    if roots < 8000:
        raise AssertionError("Forest assembly is incomplete")
    for i in range(SAMPLES):
        p = members[f"Grove_{i:03}"].matrix_world.translation
        q = members[f"Grove_{(i + 1) % SAMPLES:03}"].matrix_world.translation
        mid = p.lerp(q, 0.5)
        for side in (-0.725, 0.725):
            at = mid + (q - p).normalized().cross((0.0, 0.0, 1.0)) * side
            if abs(support(guideway, *at, 0.081) - RAIL) > 0.001:
                raise AssertionError(f"Rail contact lost in segment {i}")
    for i in range(SOUNDINGS):
        p = members[f"Inlet_{i:03}"].matrix_world.translation
        support(water, *p, 0.072)
        if support(ground, *p, 10) > TIDE - 1:
            raise AssertionError(f"Shallow ferry channel at {i}")
    for i, (start, end, level) in enumerate(BRIDGES):
        deck = tree("Tern footbridge" if i else "South suspension bridge")
        length = hypot(start[0] - end[0], start[1] - end[1])
        for j in range(300):
            f = (j + 0.5) / 300
            x, y = (a + (b - a) * f for a, b in zip(start, end, strict=True))
            h = bridge_level(length, level, f)
            if abs(support(deck, x, y, h, 0.025) - h) > 0.012:
                raise AssertionError(f"Broken deck {i} at {(x, y, h)}")
        # Step from the walk onto the deck, on the center line and at both sides.
        dx, dy = ((b - a) / length for a, b in zip(start, end, strict=True))
        for side in (-1.5, 0, 1.5):
            x, y = start[0] - dy * side, start[1] + dx * side
            before = support(pavement, x - dx * 0.05, y - dy * 0.05, WALK, 0.02)
            after = support(deck, x + dx * 0.05, y + dy * 0.05, WALK, 0.02)
            if abs(before - after) > 0.008:
                raise AssertionError(f"Step onto deck {i} at {(x, y)}")
    walks = 0
    for outer in (False, True):
        for i in range(320):
            a, b = avenue(i, outer), avenue(i + 1, outer)
            n = hypot(b[0] - a[0], b[1] - a[1])
            for side in (-1.4, -0.7, 0, 0.7, 1.4):
                x = a[0] + (b[1] - a[1]) / n * side
                y = a[1] - (b[0] - a[0]) / n * side
                # One surface only: no second path, plaza or deck lies above it.
                support(pavement, x, y, WALK, 0.001)
                over = pavement.ray_cast((x, y, WALK + 0.002), (0, 0, 1), 2)[0]
                below = pavement.ray_cast((x, y, WALK - 0.002), (0, 0, -1), 0.05)[0]
                if over is not None or below is not None:
                    raise AssertionError(f"Stacked pavement at {(x, y)}")
                walks += 1
    for i, lot in enumerate(LOTS):
        x, y = lot.door(0.05)
        support(pavement, x, y, WALK, 0.004)
        if abs(support(ground, lot.x, lot.y, -0.517, 0.2) + 0.517) > 0.01:
            raise AssertionError(f"Building {i} is not on the town terrace")
    for i, x in enumerate(HEIGHT_GRID):
        for j, y in enumerate(HEIGHT_GRID):
            q = members[f"GroveHill_{i:02}_{j:02}"].matrix_world.translation
            if abs(q.x - x) + abs(q.y - y) > 0.0001 or q.z < elevation(x, y):
                raise AssertionError(f"Incomplete camera terrain at {(i, j)}")
    print(
        f"Checked {roots} tree roots, {planted} planting beds, {transit} trackside vertices, "
        f"{SAMPLES * 2} rail contacts, {SOUNDINGS} soundings, {len(LOTS)} thresholds, "
        f"{walks} walk points, 600 bridge points and {len(HEIGHT_GRID) ** 2} hill anchors. "
        f"Worst root error {max_error:.6f} m."
    )


if __name__ == "__main__":
    if not bpy.app.background:
        raise RuntimeError("Run only in an empty Blender background process")
    import redwood

    bpy.ops.wm.read_factory_settings(use_empty=True)
    redwood.build()
    verify()
