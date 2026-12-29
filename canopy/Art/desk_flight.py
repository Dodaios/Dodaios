"""Audit the same-seat monitor approach against each posed Blender worker.

Run from Blender with --background --factory-startup --python-exit-code 1
--python Art/desk_flight.py -- --out <new json path>. The test uses the
actual mesh triangles, including the individual three-dimensional badges.
"""

from __future__ import annotations

import argparse
import json
from math import atan2, cos, exp, hypot, log, sin
from pathlib import Path
import sys

import bpy
from mathutils import Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from stations_desk_check import SHOTS, surface, world  # noqa: E402


def smooth(a, b, x):
    u = min(1.0, max(0.0, (x - a) / (b - a)))
    return u * u * (3 - 2 * u)


def position(frac, curved):
    # Work in the monitor basis, in metres, as in Film::SampleFlight.
    near, center = map(Vector, SHOTS["code"])
    far, focus = map(Vector, SHOTS["seat"])
    u = smooth(0, 1, frac)
    v = 1 - u
    if curved:
        out = far + Vector((0.06, -0.75, -0.27))
        incoming = near + Vector((0.45, -0.07, 0.13))
        return (
            far * (v**3)
            + out * (3 * u * v * v)
            + incoming * (3 * u * u * v)
            + near * (u**3)
        )
    a = far - focus
    b = near - center
    length = exp(v * log(a.length) + u * log(b.length))
    along = (length - a.length) / (b.length - a.length)
    gain = smooth(2, 9, a.length / b.length)
    aim = smooth(0.1, 0.9, u) * (1 - gain) + along * gain
    pitch = v * atan2(a.z, hypot(a.x, a.y)) + u * atan2(b.z, hypot(b.x, b.y))
    azimuth = v * atan2(a.y, a.x) + u * atan2(b.y, b.x)
    radius = length * cos(pitch)
    return focus.lerp(center, aim) + Vector(
        (radius * cos(azimuth), radius * sin(azimuth), length * sin(pitch))
    )


def audit(out):
    path = Path(__file__).resolve().parent / "Masters/Redwood.blend"
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    bpy.context.view_layer.update()
    assert bpy.context.scene["canopy_variant"] == "redwood"
    rows = []
    for index in range(38):
        camera = bpy.data.objects[f"Screen_{index:02}"].matrix_world
        worker = [
            ob
            for ob in bpy.data.objects[f"Seat_{index:02}"].children_recursive
            if ob.type == "MESH" and not ob.hide_render
        ]
        if not worker or not any("cp_head" in o.parent for o in worker if o.parent):
            raise ValueError(f"No rendered worker or badge at desk {index}")
        tree, _ = surface(worker)
        targets = [
            world(camera, (x, 0.0001, z))
            for x in (-0.17, 0, 0.17)
            for z in (-0.088, 0, 0.088)
        ]
        row = dict(seat=index)
        for curved, name in [(False, "orbit"), (True, "rail")]:
            gap = 1e6
            center_hits = total_hits = 0
            samples = 101
            for n in range(samples):
                eye = world(camera, position(n / (samples - 1), curved))
                gap = min(gap, tree.find_nearest(eye)[3])
                for i, target in enumerate(targets):
                    direction = target - eye
                    hit = tree.ray_cast(eye, direction.normalized(), direction.length)
                    if hit[0] is not None:
                        center_hits += int(i == 4)
                        total_hits += 1
            row[name] = dict(
                eye_clearance_mm=round(gap * 1000, 2),
                center_hits=center_hits,
                hits=total_hits,
                probes=samples * len(targets),
            )
        rows.append(row)
    summary = {}
    for method in ("orbit", "rail"):
        summary[method] = {
            "minimum_clearance_mm": min(
                row[method]["eye_clearance_mm"] for row in rows
            ),
            **{
                key: sum(row[method][key] for row in rows)
                for key in ("center_hits", "hits", "probes")
            },
        }
    with out.open("x", encoding="utf-8") as file:
        json.dump(dict(summary=summary, desks=rows), file, indent=2)
    print("CANOPY DESK FLIGHT", json.dumps(summary), flush=True)
    if summary["rail"]["center_hits"] or summary["rail"]["minimum_clearance_mm"] < 100:
        raise ValueError("Monitor approach intersects the subject")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    audit(parser.parse_args(sys.argv[sys.argv.index("--") + 1 :]).out)
