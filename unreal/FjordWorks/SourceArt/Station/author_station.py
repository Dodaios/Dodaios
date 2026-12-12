"""Rebuild the Fjord Works transfer station in Blender 5 (units are metres).

blender -b -P author_station.py -- --textures <scan-directory> [--preview <png>]
See SOURCES.md for input scans. The authored asset contains no stage or lights.
"""

import argparse
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector, noise

ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--textures", required=True, type=Path)
parser.add_argument("--preview", type=Path)
args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"
batches = {}
materials = {}
repeat = {}


def material(name, color, roughness, metallic=0, scan=None, scale=3.0, luminous=0):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1)
    mat.use_nodes = True
    tree = mat.node_tree
    bs = tree.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = (*color, 1)
    bs.inputs["Roughness"].default_value = roughness
    bs.inputs["Metallic"].default_value = metallic
    if luminous:
        bs.inputs["Emission Color"].default_value = (*color, 1)
        bs.inputs["Emission Strength"].default_value = luminous
    if scan:

        def image(channel, data):
            tex = tree.nodes.new("ShaderNodeTexImage")
            tex.image = bpy.data.images.load(
                str(args.textures / f"{scan}-{channel}.jpg"), check_existing=True
            )
            if data:
                tex.image.colorspace_settings.name = "Non-Color"
            return tex

        tree.links.new(image("Diffuse", False).outputs["Color"], bs.inputs["Base Color"])
        normal = tree.nodes.new("ShaderNodeNormalMap")
        tree.links.new(image("nor_gl", True).outputs["Color"], normal.inputs["Color"])
        tree.links.new(normal.outputs["Normal"], bs.inputs["Normal"])
        packed = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(image("arm", True).outputs["Color"], packed.inputs["Color"])
        tree.links.new(packed.outputs["Green"], bs.inputs["Roughness"])
        tree.links.new(packed.outputs["Blue"], bs.inputs["Metallic"])
    batches[name] = ([], [])
    materials[name] = mat
    repeat[name] = scale
    return name


stone = material("Cast concrete", (0.28, 0.29, 0.26), 0.89, scan="concrete_wall_006", scale=2.6)
ribs = material(
    "Galvanized corrugations", (0.32, 0.35, 0.32), 0.5, scan="corrugated_iron_02", scale=2.1
)
old = material(
    "Weathered machine skin", (0.34, 0.17, 0.09), 0.6, scan="rusty_painted_metal", scale=2.4
)
frame = material("Petrol blue enamel", (0.035, 0.079, 0.095), 0.39, 0.62)
steel = material("Dark drawn steel", (0.091, 0.105, 0.109), 0.40, 0.78)
zinc = material("Brushed zinc edges", (0.43, 0.47, 0.47), 0.37, 0.82)
paint = material("Safety ochre", (0.81, 0.33, 0.041), 0.46, 0.22)
dark = material("Graphite rubber", (0.014, 0.019, 0.018), 0.83)
glass = material("Glacier glazing", (0.062, 0.15, 0.19), 0.18, 0.56)
light = material("Maintenance lamps", (1.0, 0.62, 0.25), 0.31, 0.12, luminous=1.5)
snow = material("Wind crust", (0.77, 0.83, 0.86), 0.83, scan="snow_02", scale=2.0)
ink = material("Porcelain lettering", (0.84, 0.86, 0.82), 0.51, 0.12)


def mesh(mat, vertices, faces):
    verts, polys = batches[mat]
    first = len(verts)
    verts.extend(tuple(p) for p in vertices)
    polys.extend(tuple(first + i for i in face) for face in faces)


BOX_FACES = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]


def box(mat, at, size, rotation=None):
    hx, hy, hz = (s / 2 for s in size)
    points = [
        (-hx, -hy, -hz),
        (hx, -hy, -hz),
        (hx, hy, -hz),
        (-hx, hy, -hz),
        (-hx, -hy, hz),
        (hx, -hy, hz),
        (hx, hy, hz),
        (-hx, hy, hz),
    ]
    origin = Vector(at)
    mesh(
        mat, [origin + (rotation @ Vector(v) if rotation else Vector(v)) for v in points], BOX_FACES
    )


def girder(mat, a, b, w, d=None):
    start, end = Vector(a), Vector(b)
    v = end - start
    box(mat, (start + end) * 0.5, (w, d or w, v.length), v.to_track_quat("Z", "Y"))


def tube(mat, a, b, r, sides=12, inner=0):
    a, b = Vector(a), Vector(b)
    aim = (b - a).to_track_quat("Z", "Y")
    circle = [
        aim @ Vector((math.cos(i * math.tau / sides), math.sin(i * math.tau / sides), 0))
        for i in range(sides)
    ]
    vertices = [
        point + radius * direction
        for radius in ([r, inner] if inner else [r])
        for point in (a, b)
        for direction in circle
    ]
    faces = []
    for i in range(sides):
        j = (i + 1) % sides
        faces.append((i, j, sides + j, sides + i))
        if inner:
            faces.extend(
                [
                    (sides + i, sides + j, 3 * sides + j, 3 * sides + i),
                    (2 * sides + j, 2 * sides + i, 3 * sides + i, 3 * sides + j),
                    (j, i, 2 * sides + i, 2 * sides + j),
                ]
            )
    if not inner:
        faces.extend([tuple(reversed(range(sides))), tuple(range(sides, 2 * sides))])
    mesh(mat, vertices, faces)


def pipe(mat, points, radius, sides=12):
    for a, b in zip(points, points[1:], strict=False):
        tube(mat, a, b, radius, sides)


def rail(a, b):
    a, b = Vector(a), Vector(b)
    for h in (0.53, 1.05):
        offset = Vector((0, 0, h))
        tube(paint, a + offset, b + offset, 0.039)
    count = max(1, math.ceil((a - b).length / 1.45))
    for i in range(count + 1):
        p = a.lerp(b, i / count)
        tube(paint, p, p + Vector((0, 0, 1.05)), 0.049)


def pedestal(x, y):
    box(stone, (x, y, 0.42), (1.2, 1.12, 0.84))
    box(steel, (x, y, 0.88), (0.85, 0.78, 0.09))
    for dx in (-0.32, 0.32):
        for dy in (-0.29, 0.29):
            tube(zinc, (x + dx, y + dy, 0.94), (x + dx, y + dy, 1.015), 0.052, 6)


def roof_height(y):
    return 8.0 + (y + 3.1) * 0.19


def roof_drift():
    # A thin, uneven wind deposit builds up against the back eave.
    nx, ny = 37, 15
    verts, faces = [], []
    for j in range(ny):
        for i in range(nx):
            x = -8.7 + 12 * i / (nx - 1)
            t = j / (ny - 1)
            front = -1.86 + 0.44 * math.sin(x * 0.91) + 0.22 * math.sin(x * 2.9)
            y = front + (4.2 - front) * t
            edge = min(1.0, t * 7.0, (1 - t) * 12.0, i * 0.52, (nx - 1 - i) * 0.52)
            drift = edge * (
                0.08
                + 0.18 * t
                + 0.11 * math.sin(x * 0.93 + 1.4 * t) ** 2
                + 0.055 * noise.noise_vector(Vector((x * 0.56, y * 0.38, 1))).z
            )
            verts.append((x, y, roof_height(y) + 0.016 + drift))
    for j in range(ny - 1):
        for i in range(nx - 1):
            k = j * nx + i
            faces.append((k, k + 1, k + 1 + nx, k + nx))
    mesh(snow, verts, faces)


def build(stage):
    # Embedded footings, an open framed mill floor and separate service block.
    box(stone, (-3, 1, 0.45), (12.3, 7.8, 0.9))
    for x in (-8.25, -4.55, -0.85, 2.85):
        for y in (-2.65, 3.65):
            pedestal(x, y)
    head_footings = [(8.55, -1.68), (10.56, -1.68), (8.55, 2.75), (10.56, 2.75)]
    for x, y in head_footings:
        pedestal(x, y)
    if stage == "Foundations":
        return
    box(stone, (-6.9, -1.1, 2.1), (3.75, 3.55, 3.0))
    box(steel, (-6.9, -1.1, 3.69), (4.1, 3.82, 0.16))
    for x in (-8.25, -4.55, -0.85, 2.85):
        for y in (-2.65, 3.65):
            box(frame, (x, y, 4.35), (0.22, 0.37, 7.0))
            for dx in (-0.14, 0.14):
                box(frame, (x + dx, y, 4.35), (0.058, 0.54, 7.0))
            box(zinc, (x, y, 7.82), (0.56, 0.62, 0.10))
        girder(frame, (x, -3.15, 7.79), (x, 4.4, 9.23), 0.24, 0.39)
    for y in (-2.65, 3.65):
        for z in (3.85, 7.57):
            box(frame, (-2.7, y, z), (11.8, 0.27, 0.39))
        for x in (-8.25, -4.55, -0.85):
            if y > 0 or x < 0:
                girder(steel, (x, y, 0.98), (x + 3.7, y, 3.62), 0.105)
                girder(steel, (x, y, 3.62), (x + 3.7, y, 0.98), 0.105)
    for x, y in head_footings:
        girder(frame, (x, y, 0.91), (9.46, y, 7.63), 0.28, 0.32)
    if stage == "Frame":
        return
    # Continuous clipped-corner glazing, mullions and ten clerestory bays.
    for i in range(10):
        x = -8.03 + i * 1.12
        box(glass, (x, -2.81, 5.83), (1.085, 0.10, 1.7))
        box(zinc, (x - 0.55, -2.89, 5.83), (0.046, 0.065, 1.82))
    for z in (4.95, 5.72, 6.70):
        box(frame, (-2.98, -2.90, z), (11.32, 0.085, 0.075))
    for x in (-6.89, -3.15, 0.62):
        box(ribs, (x, -2.68, 7.20), (3.69, 0.13, 0.95))
        box(ribs, (x, 3.72, 5.67), (3.69, 0.15, 3.47))
    box(ribs, (-8.43, 0.5, 5.71), (0.17, 6.27, 3.43))
    roof = Matrix.Rotation(math.atan(0.19), 3, "X")
    box(frame, (-2.7, 0.58, roof_height(0.58) - 0.12), (12.28, 7.76, 0.24), roof)
    for x in [i * 0.53 - 8.67 for i in range(23)]:
        girder(
            zinc,
            (x, -3.15, roof_height(-3.15) + 0.018),
            (x, 4.28, roof_height(4.28) + 0.018),
            0.056,
            0.058,
        )
    roof_drift()
    for y in (-3.19, 4.33):
        tube(zinc, (-8.83, y, roof_height(y) - 0.15), (3.43, y, roof_height(y) - 0.15), 0.11)
    pipe(
        zinc,
        [(-8.76, -3.19, 7.81), (-8.88, -3.11, 7.61), (-8.88, -3.11, 0.77), (-8.88, -3.48, 0.5)],
        0.091,
    )
    # Roll-up shutter, cast lintel, service door and warning jambs.
    box(dark, (-7.12, -2.91, 2.04), (2.21, 0.11, 2.41))
    for i in range(15):
        box(zinc, (-7.12, -3.0, 0.99 + i * 0.152), (2.12, 0.045, 0.112))
    for x in (-8.32, -5.93):
        box(paint, (x, -3.02, 2.0), (0.13, 0.14, 2.5))
    box(frame, (-4.76, -2.88, 2.15), (0.8, 0.13, 2.3))
    # External grated service gallery, landings, stringers and guardrails.
    box(steel, (-2.0, -3.34, 3.95), (12.0, 1.42, 0.16))
    for x in [-7.87 + i * 0.24 for i in range(50)]:
        box(zinc, (x, -3.38, 4.057), (0.051, 1.22, 0.058))
    rail((-7.96, -4.08, 4.03), (3.88, -4.08, 4.03))
    for x in (-7.92, -4.4, -0.92, 2.64):
        girder(frame, (x, -2.64, 2.73), (x, -3.94, 3.91), 0.125)
    for i in range(19):
        x = -8.0 + i * 0.305
        z = 3.95 - i * 0.194
        box(zinc, (x, -4.85, z), (0.32, 1.08, 0.085))
        box(paint, (x + 0.155, -4.85, z + 0.037), (0.032, 1.08, 0.04))
    for y in (-5.42, -4.28):
        girder(steel, (-8.15, y, 3.79), (-2.42, y, 0.20), 0.105, 0.18)
        rail((-8.15, y, 3.97), (-2.42, y, 0.32))
    box(stone, (-2.38, -4.85, 0.13), (0.65, 1.42, 0.26))
    # Conical ore hopper built of flat welded plate, supported from the mill frame.
    for center, radius in [((-0.1, 0.95, 6.40), 1.85)]:
        x, y, z = center
        levels = [(z, radius), (z - 0.78, radius), (z - 3.42, 0.42)]
        n = 8
        loops = [
            [
                (x + r * math.cos(math.tau * i / n), y + r * math.sin(math.tau * i / n), h)
                for i in range(n)
            ]
            for h, r in levels
        ]
        for j in range(2):
            for i in range(n):
                b = (i + 1) % n
                mesh(
                    old,
                    [loops[j][i], loops[j][b], loops[j + 1][b], loops[j + 1][i]],
                    [(3, 2, 1, 0)],
                )
                girder(frame, loops[j][i], loops[j + 1][i], 0.058)
                girder(zinc, loops[j][i], loops[j][b], 0.077)
        tube(dark, (x, y, z - 0.11), (x, y, z - 0.09), radius * 0.93, 8)
        box(paint, (x, y, 2.84), (1.15, 1.03, 0.22))
    # Inclined transfer conveyor: deep belt, rollers and open Warren trusses.
    c0 = Vector((0.12, 0.95, 2.15))
    c1 = Vector((9.6, 0.95, 7.05))
    girder(dark, c0, c1, 1.23, 0.16)
    for y in (0.22, 1.68):
        lo = Vector((0, y, -0.55))
        hi = Vector((0, y, 0.10))
        a = c0.copy()
        b = c1.copy()
        a.y = 0
        b.y = 0
        girder(frame, a + lo, b + lo, 0.12)
        girder(paint, a + hi, b + hi, 0.095)
        for i in range(9):
            p = a.lerp(b, i / 9)
            q = a.lerp(b, (i + 1) / 9)
            girder(zinc, p + (hi if i % 2 else lo), q + (lo if i % 2 else hi), 0.083)
    for i in range(12):
        c = c0.lerp(c1, i / 11)
        tube(steel, (c.x, 0.29, c.z - 0.12), (c.x, 1.61, c.z - 0.12), 0.12)
    # Drive head, paired sheaves, machined hub and spokes visible from the valley.
    tube(steel, (9.52, -2.13, 7.68), (9.52, 2.92, 7.68), 0.34, 32)
    for y in (-1.88, -1.60, 2.5, 2.78):
        tube(paint, (9.52, y - 0.07, 7.68), (9.52, y + 0.07, 7.68), 2.02, 64, 1.78)
        tube(steel, (9.52, y - 0.09, 7.68), (9.52, y + 0.09, 7.68), 0.53, 32, 0.31)
        for i in range(10):
            angle = math.tau * i / 10 + 0.16
            ux, uz = math.cos(angle), math.sin(angle)
            girder(
                frame,
                (9.52 + 0.47 * ux, y, 7.68 + 0.47 * uz),
                (9.52 + 1.83 * ux, y, 7.68 + 1.83 * uz),
                0.12,
                0.12,
            )
    box(old, (7.97, 2.36, 6.18), (2.68, 1.97, 1.59))
    for i in range(14):
        box(zinc, (6.78 + i * 0.18, 1.35, 6.21), (0.063, 0.08, 1.15))
    # Rigid drop chute below drive head, bin guides and shackle.
    box(old, (9.36, 0.98, 5.69), (1.62, 1.43, 1.32))
    for x in (8.61, 10.11):
        girder(frame, (x, 0.3, 5.94), (x, 0.3, 3.54), 0.10)
    tube(steel, (8.51, 0.10, 3.62), (10.22, 0.10, 3.62), 0.11)
    # Utility risers, valve handwheels, exterior conduit and platform luminaires.
    for y in (2.43, 3.0):
        pipe(zinc, [(-8.59, y, 0.51), (-8.71, y, 1.03), (-8.71, y, 5.52), (-8.5, y, 5.75)], 0.12)
        tube(paint, (-8.97, y, 1.68), (-9.01, y, 1.68), 0.24, 24, 0.20)
    for x in (-7.56, -3.74, 0.44):
        girder(frame, (x, -2.73, 6.93), (x, -3.13, 6.84), 0.073)
        box(dark, (x, -3.17, 6.78), (0.45, 0.32, 0.16))
        box(light, (x, -3.20, 6.68), (0.35, 0.235, 0.045))
    box(frame, (-5.47, -2.96, 7.33), (4.52, 0.12, 0.87))
    # Headframe and suspended ore tub. The track and return ropes converge
    # on the fairlead beams, then meet the level's long-distance cable span.
    for y in (-1.74, 2.64):
        cx, cz = 9.52, 7.68
        loop = [
            (cx + 1.918 * math.cos(math.radians(a)), y, cz + 1.918 * math.sin(math.radians(a)))
            for a in range(90, 271, 6)
        ]
        pipe(dark, [(15.7, y, 9.42), *loop, (15.7, y, 5.51)], 0.07)
        girder(frame, (10.54, y, 0.95), (14.6, y, 5.29), 0.16, 0.22)
        girder(frame, (10.2, y, 7.55), (14.6, y, 5.29), 0.16, 0.22)
        tube(zinc, (14.58, y - 0.15, 5.37), (14.58, y + 0.15, 5.37), 0.24, 24)
    girder(frame, (14.54, -2.07, 5.25), (14.54, 2.94, 5.25), 0.29)
    # Welded skip body with folded seams and wear liners.
    xx, yy = 12.52, -1.74
    tube(steel, (xx - 0.32, yy, 5.58), (xx + 0.32, yy, 5.58), 0.12)
    tube(paint, (xx, yy, 5.52), (xx, yy, 4.59), 0.078)
    for dx in (-0.90, 0.90):
        girder(zinc, (xx, yy, 4.65), (xx + dx, yy, 4.01), 0.070)
    shape = [
        (-1.06, -0.72),
        (0.98, -0.72),
        (1.15, -0.55),
        (1.15, 0.62),
        (0.98, 0.74),
        (-1.06, 0.74),
        (-1.15, 0.58),
        (-1.15, -0.56),
    ]
    high = [(xx + x, yy + y, 4.01) for x, y in shape]
    low = [(xx + x * 0.72, yy + y * 0.71, 2.96) for x, y in shape]
    for i in range(len(shape)):
        j = (i + 1) % len(shape)
        mesh(old, [high[i], low[i], low[j], high[j]], [(0, 1, 2, 3)])
        girder(paint, high[i], high[j], 0.085)
        girder(frame, low[i], low[j], 0.084)
    mesh(dark, low, [tuple(reversed(range(len(low))))])
    # Two outdoor switchgear cabinets. Hinge straps, latch and ventilated faces
    # place familiar, human-scale features against the machine.
    for x in (-5.14, -4.21):
        box(frame, (x, -2.93, 2.28), (0.86, 0.43, 1.79))
        box(old, (x, -3.158, 2.30), (0.78, 0.038, 1.68))
        for z in (1.58, 2.89):
            box(zinc, (x - 0.32, -3.19, z), (0.11, 0.039, 0.079))
        box(zinc, (x + 0.24, -3.21, 2.31), (0.045, 0.07, 0.19))
        for k in range(6):
            box(dark, (x, -3.185, 1.73 + 0.06 * k), (0.5, 0.018, 0.024))
    for x in (-6.2, -4.6, -2.0, 0.41, 2.0):
        box(zinc, (x, 3.8, 5.60), (0.03, 0.065, 3.2))
    # Curved stainless-steel vent cowls and air intake screens rise above the roof.
    for x in (-6.32, -5.34):
        z = roof_height(2.12)
        tube(steel, (x, 2.12, z - 0.13), (x, 2.12, z + 0.33), 0.33, 24)
        tube(zinc, (x, 2.12, z + 0.31), (x, 2.12, z + 0.85), 0.18, 20)
        tube(steel, (x, 2.12, z + 0.85), (x, 2.12, z + 0.90), 0.30, 24)
        tube(snow, (x, 2.12, z + 0.90), (x, 2.12, z + 0.93), 0.27, 24)


def text_plate(word, at, height):
    curve = bpy.data.curves.new("Raised station lettering", "FONT")
    curve.body = word
    curve.size = height
    curve.extrude = 0.010
    curve.align_y = "CENTER"
    obj = bpy.data.objects.new("Identification plate", curve)
    scene.collection.objects.link(obj)
    obj.location = at
    obj.rotation_euler = (math.pi / 2, 0, 0)
    curve.materials.append(materials[ink])
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.convert(target="MESH")
    obj.select_set(False)


def carrier():
    # A battery-powered yard carrier with a folded ore bin. Ground is z=0.
    for y in (-1.36, 1.31):
        tube(steel, (-0.92, y, 0.49), (0.92, y, 0.49), 0.135, 16)
        for side in (-1, 1):
            x = side * 1.04
            tube(dark, (x - 0.17, y, 0.49), (x + 0.17, y, 0.49), 0.49, 28)
            hub = side * 1.225
            tube(zinc, (hub - side * 0.08, y, 0.49), (hub, y, 0.49), 0.285, 24)
            tube(paint, (hub, y, 0.49), (hub + side * 0.04, y, 0.49), 0.118, 12)
            for i in range(6):
                aa = math.tau * i / 6
                yy = y + math.cos(aa) * 0.19
                zz = 0.49 + math.sin(aa) * 0.19
                tube(steel, (hub, yy, zz), (hub + side * 0.024, yy, zz), 0.027, 6)
            box(frame, (x, y, 1.015), (0.42, 1.13, 0.09))
    box(frame, (0, 0, 0.81), (1.83, 3.98, 0.37))
    box(paint, (0, 2.01, 0.71), (2.21, 0.17, 0.22))
    box(steel, (0, -2.03, 0.71), (2.09, 0.17, 0.22))
    box(old, (0, -0.55, 1.14), (1.6, 2.42, 0.34))
    high = [(-1.04, -1.92, 1.92), (1.04, -1.92, 1.92), (1.04, 0.47, 1.92), (-1.04, 0.47, 1.92)]
    low = [(-0.78, -1.74, 1.18), (0.78, -1.74, 1.18), (0.78, 0.28, 1.18), (-0.78, 0.28, 1.18)]
    for i in range(4):
        j = (i + 1) % 4
        mesh(old, [high[i], low[i], low[j], high[j]], [(0, 1, 2, 3)])
        girder(paint, high[i], high[j], 0.095)
        girder(frame, high[i], low[i], 0.105)
    for x in (-0.98, 0.98):
        for y in (-1.30, -0.70, -0.10):
            girder(frame, (x * 0.82, y, 1.19), (x * 1.045, y, 1.9), 0.064)
    box(paint, (0, 1.35, 1.34), (1.62, 1.14, 0.65))
    box(glass, (0, 1.37, 2.04), (1.48, 0.99, 0.84))
    for x in (-0.78, 0.78):
        for y in (0.84, 1.90):
            girder(frame, (x, y, 1.61), (x, y, 2.52), 0.08)
    box(frame, (0, 1.34, 2.54), (1.86, 1.35, 0.13))
    for x in (-0.56, 0.56):
        box(dark, (x, 1.94, 1.32), (0.31, 0.09, 0.19))
        box(light, (x, 2.0, 1.32), (0.24, 0.02, 0.13))
    tube(paint, (0.52, 1.25, 2.6), (0.52, 1.25, 2.79), 0.106, 16)


def compile_meshes():
    for name, (verts, faces) in batches.items():
        if not faces:
            continue
        data = bpy.data.meshes.new(name)
        data.from_pydata(verts, [], faces)
        data.update()
        obj = bpy.data.objects.new(name, data)
        scene.collection.objects.link(obj)
        obj.data.materials.append(materials[name])
        uv = data.uv_layers.new(name="UVMap")
        scale = repeat[name]
        for poly in data.polygons:
            n = poly.normal
            axis = max(range(3), key=lambda j: abs(n[j]))
            for corner in poly.loop_indices:
                p = data.vertices[data.loops[corner].vertex_index].co
                u, v = [(p.y, p.z), (p.x, p.z), (p.x, p.y)][axis]
                uv.data[corner].uv = (u / scale, v / scale)
        if name != snow:
            bevel = obj.modifiers.new("Machined radii", "BEVEL")
            bevel.width = 0.018 if name != stone else 0.038
            bevel.segments = 2
            bevel.affect = "EDGES"
            bevel.harden_normals = True
            obj.modifiers.new("Face normals", "WEIGHTED_NORMAL")


def export(stem):
    objects = [o for o in scene.objects if o.type == "MESH"]
    for obj in objects:
        obj.select_set(True)
    ctx = bpy.context
    for obj in objects:
        ctx.view_layer.objects.active = obj
        for modifier in list(obj.modifiers):
            bpy.ops.object.modifier_apply(modifier=modifier.name)
    ctx.view_layer.objects.active = objects[0]
    bpy.ops.object.join()
    station = ctx.object
    # Letter mesh may be active depending on creation order. Keep the footing datum.
    world = station.matrix_world.copy()
    station.data.transform(world)
    station.matrix_world = Matrix.Identity(4)
    station.name = stem
    station.data.name = stem
    bpy.ops.export_scene.gltf(
        filepath=str(ROOT / (stem + ".gltf")),
        export_format="GLTF_SEPARATE",
        export_texture_dir="Textures",
        use_selection=True,
        export_yup=True,
        export_extras=False,
        export_lights=False,
    )


def preview(destination):
    # Neutral turntable floor and three area lights are preview fixtures only.
    bpy.ops.mesh.primitive_plane_add(size=200, location=(0, 0, -0.013))
    m = bpy.data.materials.new("Studio floor")
    m.diffuse_color = (0.21, 0.25, 0.27, 1)
    bpy.context.object.data.materials.append(m)
    scene.world.color = (0.24, 0.28, 0.32)

    def aim(obj, target):
        obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()

    for at, power, size, color in [
        ((-8, -14, 24), 7400, 14, (1, 0.86, 0.66)),
        ((18, 3, 16), 6200, 12, (0.63, 0.8, 1)),
        ((-14, 8, 8), 3300, 8, (0.75, 0.86, 1)),
    ]:
        bpy.ops.object.light_add(type="AREA", location=at)
        o = bpy.context.object
        o.data.energy = power
        o.data.shape = "DISK"
        o.data.size = size
        o.data.color = color
        aim(o, (0, 0, 4))
    bpy.ops.object.camera_add(location=(21, -36, 19))
    camera = bpy.context.object
    aim(camera, (2.3, -0.4, 4.3))
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 30
    scene.camera = camera
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 16
    scene.cycles.use_denoising = True
    scene.render.resolution_x = 1100
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(destination)
    bpy.ops.render.render(write_still=True)


for stage in ("Foundations", "Frame", "Carrier", "Transfer"):
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for vertices, faces in batches.values():
        vertices.clear()
        faces.clear()
    if stage == "Carrier":
        carrier()
    else:
        build(stage)
    compile_meshes()
    if stage == "Transfer":
        text_plate("FJORD  /  TRANSFER", (-7.48, -3.04, 7.34), 0.355)
    export("SM_Fjord" + stage)
if args.preview:
    preview(args.preview)
