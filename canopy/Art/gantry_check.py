"""Blender CPU-only geometry audit, with an optional isolated CNY export.

blender --background --factory-startup --threads 2 --python-exit-code 1 \
    --python Art/gantry_check.py [-- --out <new temporary directory>]
"""

import argparse
from itertools import product
from pathlib import Path
import sys

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import gantry  # noqa: E402
from stations_kit import Shop  # noqa: E402
from stations_model import CELL_X, CELL_Y, modeling  # noqa: E402


def tree(mesh, location):
    return BVHTree.FromPolygons(
        [point.co + location for point in mesh.vertices],
        [tuple(face.vertices) for face in mesh.polygons],
    )


def inspect(shop):
    parts = shop.prototypes
    move = {
        obj["cp_move"]: obj for obj in bpy.context.scene.objects if "cp_move" in obj
    }
    assert len(move) == 9
    for i, x in enumerate(CELL_X):
        origin = Vector((x, CELL_Y, 0))
        bed = bpy.data.objects[f"PrintBed_{i:02}"]
        assert (bed.location - origin - Vector((0, 0, gantry.BED))).length < 0.00001
        assert bed["cp_width"] == gantry.WIDTH and bed["cp_height"] == gantry.DEPTH
        assert (
            move[f"Nozzle{i}"].location - origin - Vector(gantry.PARK)
        ).length < 0.00001
        assert bpy.data.objects[f"Output_{i:02}"]["cp_width"] == 1.42
    outlet = parts["Deposition head"]
    assert abs(min(p.co.z for p in outlet.vertices)) < 0.000001
    assert min(p.co.z for p in parts["Cross slide"].vertices) > 0.2
    assert min(p.co.z for p in parts["Lift rails"].vertices) > 0.19
    shell = tree(parts["Forming cell"], Vector())
    glass = tree(parts["Forming cell | glazing"], Vector())
    edges = [0, -0.5, 0.5]
    checks = 0
    for a, b, height in product(edges, edges, (0.001, 0.82, 1.60)):
        pos = Vector((a * gantry.WIDTH, b * gantry.DEPTH, gantry.BED + height))
        carriage = tree(outlet, pos)
        cross = tree(parts["Cross slide"], Vector((0, pos.y, pos.z)))
        lift = tree(parts["Lift rails"], Vector((0, 0, pos.z)))
        for first, second, names in (
            (carriage, shell, "nozzle / frame"),
            (carriage, glass, "nozzle / glass"),
            (carriage, lift, "nozzle / Z rails"),
            (cross, shell, "bridge / frame"),
            (cross, glass, "bridge / glass"),
            (lift, glass, "Z rails / glass"),
        ):
            hits = first.overlap(second)
            assert not hits, (names, pos, len(hits), hits[:5])
            checks += 1
    print(f"Clearance passed at {checks} axis combinations.", flush=True)
    # Cast against the actual opaque shop geometry, including the console,
    # parked carriages and equipment. Glazing intentionally transmits sight.
    obstacles = []
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH" or obj.data.name.endswith("glazing"):
            continue
        obstacles.append(
            (
                obj.name,
                BVHTree.FromPolygons(
                    [obj.matrix_world @ p.co for p in obj.data.vertices],
                    [tuple(face.vertices) for face in obj.data.polygons],
                ),
            )
        )

    def clear(eye, target):
        delta = target - eye
        for name, obstacle in obstacles:
            hit = obstacle.ray_cast(eye, delta.normalized(), delta.length)
            assert hit[0] is None, (eye, target, name, hit[0])

    for i in range(3):
        eye = bpy.data.objects[f"PrintEye_{i:02}"].location
        target = bpy.data.objects[f"PrintAim_{i:02}"].location
        for dx in (-1.30, 0, 1.30):
            clear(eye, target + Vector((dx, 0, 0)))
        output = bpy.data.objects[f"Output_{i:02}"].location + Vector((0, 0, 0.19))
        clear(Vector((-4.9, -22.73, 3.68)), output)
        clear(Vector((output.x, -18.4, 1.27)), output)
        clear(Vector((output.x, -15.75, 4.12)), output)
    print("Printer and display sight lines passed.", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(
        sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    )
    bpy.ops.wm.read_factory_settings(use_empty=True)
    shop = Shop()
    modeling(shop)
    bpy.context.view_layer.update()
    if args.out:
        args.out.mkdir(exist_ok=False, parents=True)
        import weave

        weave.BIN = args.out
        weave.compile_scene("gantry")
    inspect(shop)


if __name__ == "__main__":
    main()
