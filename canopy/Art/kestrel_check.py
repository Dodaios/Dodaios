"""Blender geometry regression checks for Kestrel's tilting pods and sliding hatch.

Run blender -b --factory-startup --python-exit-code 1 --python Art/kestrel_check.py
"""

import sys
from math import hypot
from pathlib import Path

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kestrel  # noqa: E402


def parts(parent):
    return [obj for obj in parent.children if obj.type == "MESH"]


def check_pod(pod, body):
    x, y, z = pod.location
    side = 1 if y > 0 else -1
    pieces = parts(pod)
    lights = [obj for obj in pieces if obj.data.materials[0]["cp_kind"] == "glow"]
    if len(lights) != 1 or min(v.co.y * side for v in lights[0].data.vertices) < 0.72:
        raise ValueError(f"{pod.name}: navigation light must face outboard")
    (fan,) = [obj for obj in pod.children if obj.get("cp_move") == "Fan"]
    moving = [v.co for obj in pieces + parts(fan) for v in obj.data.vertices]
    sweep = max(hypot(q.x, q.z) for q in moving)
    inner = abs(y) + min(q.y * side for q in moving)
    # Rotation about the span axis preserves Y and radial distance. Only the
    # drive spindle may enter the moving side of the joint at any tilt angle.
    fixed = max(
        v.co.y * side
        for obj in body
        for v in obj.data.vertices
        if 0.21 < hypot(v.co.x - x, v.co.z - z) < sweep + 0.01
    )
    clearance = inner - fixed
    if clearance < 0.015:
        raise ValueError(f"{pod.name}: wing clearance {clearance:.4f} m")
    print(f"{pod.name}: full tilt clearance {clearance * 1000:.1f} mm")


def check_hatch(body, door):
    windows = [obj for obj in body if obj.data.materials[0].name.endswith("Canopy")]
    fixed = [BVHTree.FromObject(obj, bpy.context.evaluated_depsgraph_get()) for obj in windows]
    if not fixed:
        raise ValueError("Missing aircraft glazing")
    for step in range(21):
        slide = Vector((1.41 * step / 20, -0.128, 0.0))
        for obj in parts(door):
            mesh = obj.data
            moving = BVHTree.FromPolygons(
                [v.co + slide for v in mesh.vertices], [face.vertices[:] for face in mesh.polygons]
            )
            if any(window.overlap(moving) for window in fixed):
                raise ValueError(f"Hatch crosses glazing at step {step}")
    print("Hatch: 21 slide positions clear of glazing")


if __name__ == "__main__":
    bpy.ops.wm.read_factory_settings(use_empty=True)
    kestrel.build()
    bpy.context.view_layer.update()
    body = parts(bpy.data.objects["Kestrel"])
    for i in range(4):
        check_pod(bpy.data.objects[f"Jet{i}"], body)
    check_hatch(parts(bpy.data.objects["Visor"]), bpy.data.objects["Hatch"])
