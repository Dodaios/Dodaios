"""The west-window work archive, in Blender metres and Z-up.

build() adds the cabinet and 72 independent book roots, facing world +X.
Volume_00..Volume_71 run left to right, then down a shelf. Local origins
are at the bottom centre of each binding. Set visibility per move node.
The optional reveal starts 0.10 m out along local -Y and settles to rest.
No book carries a project name, file path, date, personal text or receipt.
"""

from __future__ import annotations

from math import pi

import bpy
from mathutils import Vector

from stations_kit import RX, RY, Shop, xf

CENTER = (-32.20, -10.00, 0)
YAW = pi / 2
EYE = (-27.30, -11.12, 1.56)
LOOK = (-31.94, -9.96, 1.20)
LENS = 33.0
VOLUMES = 72
BAYS = (-0.873, 0.0, 0.873)
SHELVES = (1.598, 1.176, 0.7545)
PITCH = 0.098
BINDINGS = (
    "petrol",
    "petrol",
    "umber",
    "claret",
    "claret",
    "vellum",
    "indigo",
    "indigo",
    "fern",
    "petrol",
    "honeycloth",
    "umber",
    "umber",
    "peacock",
    "indigo",
    "indigo",
    "claret",
    "rosewood",
    "vellum",
    "peacock",
    "peacock",
    "fern",
    "honeycloth",
    "umber",
)


def finishes(shop):
    tones = {
        "petrol": (0.012, 0.112, 0.106),
        "peacock": (0.027, 0.236, 0.225),
        "claret": (0.304, 0.034, 0.023),
        "rosewood": (0.471, 0.081, 0.036),
        "umber": (0.352, 0.125, 0.026),
        "vellum": (0.736, 0.598, 0.362),
        "honeycloth": (0.735, 0.342, 0.042),
        "indigo": (0.035, 0.072, 0.123),
    }
    for key, rgb in tones.items():
        mat = bpy.data.materials.new("Archive | " + key.title() + " bookcloth")
        mat.use_nodes = True
        mat.diffuse_color = (*rgb, 1)
        mat.roughness = 0.61
        mat["cp_kind"] = "cloth"
        tree = mat.node_tree
        core = tree.nodes.get("Principled BSDF")
        core.inputs["Base Color"].default_value = mat.diffuse_color
        core.inputs["Roughness"].default_value = mat.roughness
        core.inputs["Sheen Weight"].default_value = 0.146
        grain = tree.nodes.new("ShaderNodeTexNoise")
        grain.location = (-580, 80)
        grain.inputs["Scale"].default_value = 117
        grain.inputs["Detail"].default_value = 2
        bump = tree.nodes.new("ShaderNodeBump")
        bump.location = (-266, 42)
        bump.inputs["Strength"].default_value = 0.155
        bump.inputs["Distance"].default_value = 0.00028
        tree.links.new(grain.outputs["Fac"], bump.inputs["Height"])
        tree.links.new(bump.outputs["Normal"], core.inputs["Normal"])
        shop.palette[key] = mat
    foil = bpy.data.materials.new("Archive | Burnished lettering")
    foil.use_nodes = True
    foil.diffuse_color = (0.936, 0.651, 0.258, 1)
    foil.metallic = 0.62
    foil.roughness = 0.245
    foil["cp_kind"] = "metal"
    foil["cp_glow"] = 0.19
    core = foil.node_tree.nodes.get("Principled BSDF").inputs
    for name, value in (
        ("Base Color", foil.diffuse_color),
        ("Metallic", foil.metallic),
        ("Roughness", foil.roughness),
        ("Emission Color", foil.diffuse_color),
        ("Emission Strength", 0.19),
    ):
        core[name].default_value = value
    shop.palette["foil"] = foil


def lettering(b, center, text, size, material, depth=0.0013):
    """Extrude built-in letter outlines into the same mesh as the nameplate."""
    curve = bpy.data.curves.new("Archive | Type", "FONT")
    curve.body, curve.align_x, curve.align_y = text, "CENTER", "CENTER"
    curve.size, curve.resolution_u, curve.extrude = size, 3, depth
    curve.space_character = 1.165
    curve.fill_mode = "BOTH"
    obj = bpy.data.objects.new("Archive | Glyph outlines", curve)
    try:
        mesh = obj.to_mesh()
        mesh.calc_loop_triangles()
        points = [(p.co.x, -p.co.z, p.co.y) for p in mesh.vertices]
        faces = [tuple(f.vertices) for f in mesh.loop_triangles if f.area > 1e-14]
        with b.at(center):
            b.add(points, faces, material)
    finally:
        obj.to_mesh_clear()
        bpy.data.objects.remove(obj)
        bpy.data.curves.remove(curve)


def base(b):
    # Stepped skirting, six machined feet, and shadow gaps under the counter.
    for x in (-1.169, 0, 1.169):
        for y in (-0.218, 0.218):
            b.cyl((x, y, 0.008), 0.047, 0.016, "rubber", n=18, b=0.003)
            b.lathe(
                (x, y, 0),
                [
                    (0.016, 0.046),
                    (0.019, 0.052),
                    (0.035, 0.052),
                    (0.039, 0.046),
                    (0.048, 0.042),
                    (0.102, 0.059),
                ],
                "brass",
                n=18,
            )
    b.box((0, 0, 0.102), (2.646, 0.587, 0.038), "bronze", 0.065, 0.008)
    b.box((0, 0, 0.15), (2.754, 0.642, 0.063), "walnut", 0.066, 0.012, n=5)
    b.box((0, 0, 0.186), (2.721, 0.621, 0.009), "brass", 0.052, 0.002)
    b.box((0, 0.016, 0.427), (2.676, 0.58, 0.477), "walnut", 0.026, 0.007)
    b.panel((0, -0.281, 0.428), (2.586, 0.012, 0.478), "bronze", 0.012)
    for side in (-1, 1):
        b.box((side * 1.323, 0, 0.433), (0.081, 0.646, 0.483), "walnut", 0.017, 0.006)
        for i in range(-2, 3):
            b.rod(
                (side * 1.323 + 0.011 * i, -0.323, 0.218),
                (side * 1.323 + 0.011 * i, -0.323, 0.644),
                0.0032,
                "honey",
                n=6,
            )
    b.box((0, 0, 0.679), (2.696, 0.620, 0.044), "bronze", 0.042, 0.005)
    b.box((0, 0, 0.701), (2.749, 0.657, 0.009), "brass", 0.057, 0.002)
    b.box(
        (0, -0.007, 0.730), (2.821, 0.708, 0.048), "walnut", 0.073, 0.009, n=6, roll=3
    )
    b.box((0, -0.007, 0.754), (2.750, 0.623, 0.001), "honey", 0.053, n=4)


def drawer(b, number):
    # Dovetailed face, two fixing screws and an oval brass return pull.
    b.panel((0, -0.306, 0), (0.415, 0.046, 0.146), "walnut", 0.011, 0.004, n=3)
    b.panel((0, -0.331, 0), (0.393, 0.008, 0.123), "honey", 0.007, 0.002, n=2)
    b.panel((0, -0.336, 0), (0.382, 0.008, 0.111), "walnut", 0.006, 0.002, n=2)
    b.panel((0, -0.343, 0.014), (0.152, 0.009, 0.065), "brass", 0.011, 0.002, n=2)
    b.panel((0, -0.348, 0.016), (0.108, 0.004, 0.041), "bronze", 0.006, 0.001, n=2)
    b.panel((0, -0.351, 0.016), (0.098, 0.003, 0.033), "sheet", 0.003, n=1)
    lettering(b, (0, -0.3526, 0.016), f"{number:02}", 0.032, "ink", 0.00035)
    for sign in (-1, 1):
        x = 0.063 * sign
        b.socket((x, -0.349, 0.025), 0.0054, "brass", rot=RX, n=9)
        b.cyl((x, -0.352, -0.015), 0.0105, 0.018, "brass", rot=RX, n=12, b=0.002)
    b.tube(
        [
            (-0.063, -0.357, -0.015),
            (-0.063, -0.371, -0.022),
            (-0.059, -0.377, -0.026),
            (-0.049, -0.381, -0.028),
            (0.049, -0.381, -0.028),
            (0.059, -0.377, -0.026),
            (0.063, -0.371, -0.022),
            (0.063, -0.357, -0.015),
        ],
        0.0056,
        "foil",
        n=9,
    )
    b.cyl((0, -0.381, -0.028), 0.007, 0.071, "brass", n=10, b=0.001, rot=RY)


def joinery(b):
    # Slatted backs remain visible in bays that have not filled up yet.
    for x in BAYS:
        b.box((x, 0.222, 1.379), (0.86, 0.043, 1.25), "walnut", 0.006)
        for i in range(10):
            offset = x + (i - 4.5) * 0.082
            b.box(
                (offset, 0.195, 1.379),
                (0.079, 0.016, 1.244),
                "honey" if i % 4 == 0 else "walnut",
                0.004,
                0.002,
                n=1,
            )
    for side in (-1, 1):
        for x, w in ((side * 1.312, 0.081), (side * 0.4365, 0.046)):
            b.box((x, 0.014, 1.388), (w, 0.494, 1.268), "walnut", 0.01, 0.004, n=3)
            b.box(
                (x, -0.233, 1.388), (w * 0.7, 0.023, 1.267), "honey", 0.005, 0.002, n=2
            )
            b.box((x, -0.246, 1.388), (0.006, 0.004, 1.253), "foil")
            for z in (0.797, 1.979):
                b.box((x, -0.234, z), (w * 0.85, 0.032, 0.058), "brass", 0.007, 0.003)
        for i in range(8):
            b.box(
                (side * 1.353, 0.025 + (i - 3.5) * 0.05, 1.387),
                (0.011, 0.033, 1.201),
                "honey",
                0.004,
                0.003,
                n=2,
            )
    for level in (*SHELVES[:2], 2.02):
        b.box(
            (0, 0.008, level - 0.017), (2.69, 0.466, 0.034), "walnut", 0.01, 0.003, n=3
        )
        b.box((0, -0.227, level - 0.013), (2.698, 0.011, 0.007), "brass", 0.002)
        for x in BAYS:
            b.box((x, -0.192, level - 0.037), (0.778, 0.036, 0.008), "bronze", 0.003)
            b.box((x, -0.194, level - 0.042), (0.752, 0.019, 0.004), "warm", 0.001)


def crest(b):
    # A recessed dark enamel cartouche flanked by quiet brass pinstripes.
    b.box((0, 0.008, 2.117), (2.701, 0.459, 0.205), "walnut", 0.021, 0.005, n=4)
    for side in (-1, 1):
        for i in range(12):
            b.box(
                (side * (0.814 + i * 0.044), -0.223, 2.117),
                (0.023, 0.021, 0.189),
                "honey",
                0.005,
                0.002,
                n=2,
            )
        b.panel((side * 1.053, -0.239, 2.117), (0.426, 0.009, 0.006), "foil", 0.002)
        b.box(
            (side * 0.863, -0.242, 2.117),
            (0.032, 0.012, 0.032),
            "brass",
            0.004,
            0.002,
            rot=(0, pi * 0.25, 0),
        )
    b.panel((0, -0.219, 2.117), (1.591, 0.034, 0.199), "bronze", 0.066, 0.005, n=7)
    b.panel((0, -0.237, 2.117), (1.547, 0.013, 0.178), "brass", 0.061, 0.003, n=7)
    b.panel((0, -0.244, 2.117), (1.519, 0.007, 0.155), "petrol", 0.053, 0.002, n=6)
    for sign in (-1, 1):
        b.rod(
            (-0.691, -0.251, 2.117 + sign * 0.082),
            (0.691, -0.251, 2.117 + sign * 0.082),
            0.004,
            "foil",
            n=8,
        )
        b.socket((sign * 0.696, -0.250, 2.117), 0.0105, "foil", rot=RX, n=12)
    lettering(b, (0, -0.250, 2.117), "WORK ARCHIVE", 0.137, "foil", 0.00155)
    b.box((0, 0.007, 2.232), (2.751, 0.509, 0.018), "brass", 0.027, 0.003)
    b.box((0, 0.015, 2.266), (2.819, 0.554, 0.053), "walnut", 0.057, 0.009, n=5, roll=3)
    b.box((0, 0.014, 2.296), (2.714, 0.463, 0.011), "honey", 0.039, 0.003)
    # Continuous picture light, with two swan-neck arms and ceramic diffuser.
    for sign in (-1, 1):
        x = sign * 0.848
        b.cyl((x, -0.063, 2.308), 0.047, 0.018, "bronze", n=18, b=0.004)
        b.cyl((x, -0.063, 2.323), 0.033, 0.015, "brass", n=16, b=0.002)
        b.tube(
            [
                (x, -0.063, 2.328),
                (x, -0.063, 2.365),
                (x, -0.071, 2.384),
                (x, -0.094, 2.397),
                (x, -0.328, 2.397),
                (x, -0.351, 2.389),
                (x, -0.364, 2.368),
                (x, -0.364, 2.338),
            ],
            0.011,
            "brass",
            n=10,
        )
        b.cyl((x, -0.364, 2.331), 0.039, 0.046, "bronze", rot=RY, n=16, b=0.002)
        b.cyl(
            (sign * 1.125, -0.364, 2.331), 0.039, 0.031, "foil", rot=RY, n=16, b=0.003
        )
    b.cyl((0, -0.364, 2.331), 0.032, 2.234, "brass", rot=RY, n=24, b=0.002)
    b.box((0, -0.355, 2.301), (2.187, 0.034, 0.009), "warm", 0.003, 0.001)


def dimensions(style):
    return (
        (0.081, 0.090, 0.074, 0.085, 0.087, 0.092, 0.084)[style % 7],
        (0.289, 0.277, 0.294, 0.282, 0.273)[style % 5],
        (0.313, 0.334, 0.301, 0.336, 0.345, 0.316, 0.338, 0.342, 0.292)[style % 9],
    )


def binding(b, style):
    """Raised bands, cloth boards, page block and three variants of gold tooling."""
    w, d, h = dimensions(style)
    cover = BINDINGS[style]
    front = -d * 0.5
    b.box(
        (0, 0.003, h * 0.5),
        (w - 0.012, d - 0.024, h - 0.014),
        "sheet",
        0.003,
        0.001,
        n=2,
    )
    for sign in (-1, 1):
        b.box(
            (sign * (w / 2 - 0.0027), 0, h / 2),
            (0.0054, d, h),
            cover,
            0.0023,
            0.001,
            n=1,
        )
    # The spine is an oval section with the ends tucked into the boards.
    r = w * 0.498
    spine = front + 0.009
    face = spine - r * 0.44
    b.cyl((0, spine, h / 2), r, h, cover, n=16, b=0.0021, oval=0.44)
    for f in (0.085, 0.12, 0.839, 0.873):
        b.cyl((0, spine, h * f), r + 0.0007, 0.0032, "foil", n=16, oval=0.464)
    b.panel((0, face, 0.654 * h), (w * 0.74, 0.0039, 0.076), "bronze", 0.006, n=2)
    b.panel(
        (0, face - 0.002, 0.654 * h),
        (w * 0.67, 0.0018, 0.069),
        "indigo" if style % 3 else "claret",
        0.005,
        n=2,
    )
    for sign in (-1, 1):
        b.panel(
            (0, face - 0.0033, h * 0.654 + sign * 0.028),
            (w * 0.55, 0.0013, 0.0023),
            "foil",
        )
    mark = style % 3
    if mark == 0:
        b.box(
            (0, face - 0.004, 0.654 * h),
            (0.020, 0.002, 0.020),
            "foil",
            rot=(0, pi / 4, 0),
        )
    elif mark == 1:
        b.cyl((0, face - 0.004, 0.654 * h), 0.012, 0.002, "foil", rot=RX, n=14)
        b.cyl((0, face - 0.005, 0.654 * h), 0.0077, 0.002, "indigo", rot=RX, n=12)
    else:
        for i in (-1, 0, 1):
            b.panel(
                (0.010 * i, face - 0.004, h * 0.654),
                (0.004, 0.002, 0.022 - 0.009 * abs(i)),
                "foil",
            )
    for j in range(1 + style % 3):
        b.panel(
            (0, face - 0.0006, h * 0.248 + j * 0.007), (w * 0.34, 0.002, 0.002), "foil"
        )
    b.box(
        (0, front + 0.047, h - 0.0054),
        (0.009, 0.082, 0.0022),
        "claret" if style % 2 else "petrol",
    )


def build():
    """Add the static case and its ordered, individually addressable bindings."""
    shop = Shop()
    finishes(shop)
    frame = xf(CENTER, YAW)
    shop.section("Archive | Joinery")
    for name, builder in (
        ("Archive | Apron", base),
        ("Archive | Shelves", joinery),
        ("Archive | Nameplate", crest),
    ):
        shop.instance(name, frame, builder)
    shop.section("Archive | Card index")
    for n in range(18):
        matrix = frame @ xf(((n % 6 - 2.5) * 0.424, 0, 0.586 - 0.158 * (n // 6)))
        shop.instance(f"Index drawer {n + 1:02}", matrix, lambda b: drawer(b, n + 1))
    shop.section("Archive | Work volumes")
    for n in range(VOLUMES):
        tier, column = divmod(n, 24)
        bay, slot = divmod(column, 8)
        style = (column + 7 * tier) % len(BINDINGS)
        _, depth, _ = dimensions(style)
        x = BAYS[bay] + (slot - 3.5) * PITCH
        y = -0.145 + depth / 2 + ((7 * n) % 5 - 2) * 0.0034
        local = xf((x, y, SHELVES[tier]))
        name = f"Volume_{n:02}"
        book = shop.instance(
            name,
            frame @ local,
            lambda b: binding(b, style),
            key=f"Bookcloth {style:02}",
        )
        book["cp_move"] = name
    shop.section("Archive | Framing")
    shop.anchor("ArchiveTarget", xf(LOOK))
    shop.anchor(
        "ArchiveCamera",
        xf(EYE, (Vector(LOOK) - Vector(EYE)).to_track_quat("-Z", "Y").to_matrix()),
    )
