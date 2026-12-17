"""Dual-format presentation island. Blender metres, +Z up and display front -Y."""

from __future__ import annotations

from math import atan2, cos, pi, sin

import bpy
from mathutils import Vector

from stations_kit import RX, Shop, xf

CENTER = (17.541, -4.491, 0.0)
YAW = 1.055
MAIN = (-0.255, -0.041, 1.722)
MOBILE = (1.209, -0.369, 1.572)
PHONE_ANGLE = -0.191
MAIN_SIZE = (2.304, 1.296)
PHONE_SIZE = (0.405, 0.720)
EYE = (0.861, -3.645, 1.897)
AIM = (0.069, -0.161, 1.654)
FOV = 52.5
GUESTS = ((-1.538, -1.271, 0.0), (2.193, -1.074, 0.0))


def finishes(shop):
    values = {
        "eucalyptus": ((0.032, 0.073, 0.064), 0.056, 0.651, "cloth", 0.0),
        "satin": ((0.393, 0.315, 0.212), 0.734, 0.293, "metal", 0.0),
        "edge_led": ((0.963, 0.674, 0.335), 0.126, 0.314, "glow", 1.479),
        "off_screen": ((0.014, 0.016, 0.018), 0.049, 0.276, "paint", 0.0),
        "muted": ((0.058, 0.061, 0.061), 0.056, 0.421, "rubber", 0.0),
    }
    for key, (rgb, metal, rough, kind, glow) in values.items():
        m = bpy.data.materials.new("Review | " + key)
        m.use_nodes = True
        m.diffuse_color = (*rgb, 1.0)
        m.metallic, m.roughness = metal, rough
        m["cp_kind"] = kind
        m["cp_glow"] = glow
        shader = m.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Base Color"].default_value = m.diffuse_color
        shader.inputs["Metallic"].default_value = metal
        shader.inputs["Roughness"].default_value = rough
        if glow:
            shader.inputs["Emission Color"].default_value = m.diffuse_color
            shader.inputs["Emission Strength"].default_value = glow
        shop.palette[key] = m


def millwork(b):
    # Recessed plinth with six load-bearing leveling feet.
    for x in (-1.382, 0.113, 1.368):
        for y in (-0.287, 0.181):
            b.cyl((x, y, 0.034), 0.061, 0.068, "rubber", n=12, b=0.005)
            b.cyl((x, y, 0.073), 0.047, 0.039, "satin", n=12, b=0.004)
    b.box((0, -0.041, 0.133), (3.321, 0.652, 0.153), "bronze", 0.167, 0.013, n=5)
    b.box((0, -0.041, 0.192), (3.342, 0.671, 0.023), "brass", 0.168, 0.004, n=5)
    b.box((0, -0.057, 0.51), (3.411, 0.728, 0.624), "walnut", 0.172, 0.019, n=6)
    # Continuous red-oak tambour. Ribs follow the returns onto the short ends.
    for side in (-1, 1):
        for j in range(22):
            x = side * (0.402 + j * 0.0528)
            b.box(
                (x, -0.423, 0.51),
                (0.047, 0.032, 0.583),
                "honey" if j % 5 else "oak",
                0.006,
                0.004,
                n=1,
            )
        for j in range(5):
            a = (j + 0.37) * pi / 10
            x = side * (1.5335 + 0.173 * sin(a))
            y = -0.249 - 0.173 * cos(a)
            b.box(
                (x, y, 0.51),
                (0.047, 0.031, 0.583),
                "honey",
                0.006,
                0.004,
                n=1,
                rot=side * a,
            )
        for j in range(6):
            b.box(
                (side * 1.704, -0.204 + j * 0.064, 0.503),
                (0.029, 0.053, 0.577),
                "oak",
                0.005,
                0.003,
                n=1,
            )
        # Flush pulls behind the lip of the stone ledge.
        b.panel(
            (side * 0.451, -0.449, 0.507),
            (0.017, 0.029, 0.251),
            "brass",
            0.006,
            0.003,
            n=3,
        )
    b.panel((0, -0.423, 0.526), (0.739, 0.038, 0.503), "eucalyptus", 0.041, 0.006, n=4)
    for i in range(-9, 10):
        b.panel(
            (i * 0.032, -0.445, 0.543),
            (0.011, 0.013, 0.246),
            "bronze",
            0.005,
            0.002,
            n=2,
        )
    b.box((0, -0.069, 0.831), (3.488, 0.803, 0.066), "bronze", 0.17, 0.008, n=6)
    b.box((0, -0.069, 0.886), (3.552, 0.846, 0.067), "pots", 0.191, 0.011, n=7, roll=2)
    b.panel((0, -0.472, 0.827), (3.162, 0.014, 0.017), "edge_led", 0.006, 0.002, n=3)
    b.panel((0, 0.186, 1.729), (3.424, 0.215, 1.643), "oak", 0.146, 0.025, n=7, roll=2)
    b.panel((0, 0.098, 1.736), (3.363, 0.062, 1.579), "satin", 0.111, 0.012, n=6)
    b.panel((0, 0.062, 1.731), (3.316, 0.043, 1.523), "eucalyptus", 0.104, 0.011, n=6)
    for j in range(8):
        x = 0.983 + j * 0.083
        b.panel(
            (x, 0.035, 1.582),
            (0.023, 0.037, 1.116),
            "honey" if j % 2 else "walnut",
            0.011,
            0.004,
            n=2,
        )
    # Service side is visible from the atrium and during orbit shots.
    for side in (-1, 1):
        at = side * 1.265
        b.panel((at, 0.303, 1.736), (0.587, 0.027, 1.256), "honey", 0.064, 0.009, n=3)
        for j in range(10):
            b.panel(
                (at + (j - 4.5) * 0.045, 0.326, 1.736),
                (0.019, 0.023, 1.098),
                "walnut",
                0.008,
                0.003,
                n=2,
            )
    b.panel((0, 0.301, 1.686), (1.777, 0.041, 1.152), "walnut", 0.087, 0.012, n=4)
    b.panel((0, 0.324, 1.686), (1.661, 0.021, 1.032), "eucalyptus", 0.074, 0.006, n=5)


def code_mark(b):
    # A dimensional pair of brackets identifies the web table without text decals.
    for side in (-1, 1):
        for dz in (-1, 1):
            b.rod(
                (side * 0.142, 0, 0), (side * 0.067, 0, dz * 0.061), 0.009, "brass", n=9
            )
    b.rod((-0.027, 0, -0.088), (0.027, 0, 0.088), 0.009, "edge_led", n=9)


def lighting(b):
    # Rolled edge, overhead task bar and two bent supports.
    for x in (-1.29, 0.784):
        b.tube(
            [
                (x, 0.061, 2.426),
                (x, 0.011, 2.473),
                (x, -0.032, 2.498),
                (x, -0.181, 2.498),
                (x, -0.206, 2.472),
            ],
            0.013,
            "satin",
            n=9,
        )
    b.panel((-0.255, -0.212, 2.467), (2.418, 0.062, 0.047), "bronze", 0.021, 0.009, n=5)
    b.panel(
        (-0.255, -0.229, 2.443), (2.305, 0.025, 0.009), "edge_led", 0.004, 0.002, n=2
    )
    with b.at((1.218, 0.014, 2.285)):
        code_mark(b)
    with b.at((0, 0.347, 1.715), pi, 1.752):
        code_mark(b)


def landscape(b):
    w, h = MAIN_SIZE
    # The visible blank is exactly three millimetres behind the projected web plane.
    b.panel((0, 0.056, 0), (w - 0.098, 0.063, h - 0.084), "dark", 0.049, 0.013, n=5)
    b.panel((0, 0.032, 0), (w + 0.082, 0.042, h + 0.083), "satin", 0.039, 0.006, n=6)
    b.panel((0, 0.019, 0), (w + 0.062, 0.024, h + 0.061), "black", 0.024, 0.004, n=6)
    b.panel(
        (0, 0.007, 0), (w + 0.013, 0.008, h + 0.013), "off_screen", 0.006, 0.002, n=4
    )
    b.panel(
        (0, 0.009, h * 0.5 + 0.018), (0.167, 0.016, 0.016), "ink", 0.007, 0.002, n=4
    )
    b.cyl((0, -0.0007, h * 0.5 + 0.018), 0.0056, 0.005, "ocean", rot=RX, n=12)
    b.panel(
        (w * 0.452, 0.003, -h * 0.5 - 0.017),
        (0.036, 0.011, 0.004),
        "teal",
        0.001,
        0.0006,
        n=2,
    )
    for x in (-0.989, 0.982):
        for k in range(8):
            b.panel(
                (x + 0.013 * k, 0.005, -h * 0.5 - 0.017),
                (0.005, 0.007, 0.004),
                "ink",
                0.001,
                n=2,
            )


def phone(b):
    w, h = PHONE_SIZE
    b.panel(
        (0, 0.031, 0), (w + 0.048, 0.049, h + 0.072), "satin", 0.039, 0.006, n=7, roll=2
    )
    b.panel((0, 0.019, 0), (w + 0.032, 0.026, h + 0.061), "black", 0.027, 0.004, n=6)
    b.panel(
        (0, 0.006, 0), (w + 0.009, 0.006, h + 0.008), "off_screen", 0.004, 0.001, n=4
    )
    b.panel(
        (0, 0.0036, h * 0.5 + 0.017), (0.076, 0.012, 0.008), "ink", 0.003, 0.001, n=4
    )
    b.cyl((0.059, -0.002, h * 0.5 + 0.017), 0.006, 0.007, "ocean", rot=RX, n=12)
    b.panel(
        (0, 0.002, -h * 0.5 - 0.018),
        (0.071, 0.011, 0.004),
        "steel",
        0.00134,
        0.0006,
        n=2,
    )
    for dz in (0.153, 0.079):
        b.box((-0.228, 0.027, dz), (0.009, 0.011, 0.052), "alloy", 0.002, 0.001, n=2)
    # Machined pivot with a cantilevered cable sleeve and two physical stops.
    b.cyl((0, 0.072, -0.061), 0.084, 0.053, "bronze", rot=RX, n=24, b=0.005)
    b.cyl((0, 0.112, -0.061), 0.057, 0.039, "satin", rot=RX, n=20, b=0.003)
    b.beam(
        (0, 0.112, -0.064),
        (0, 0.156, -0.623),
        0.104,
        0.053,
        "bronze",
        r=0.015,
        bv=0.006,
        n=3,
    )
    b.box((0, 0.117, -0.635), (0.454, 0.239, 0.035), "satin", 0.071, 0.006, n=5)
    b.box((0, 0.117, -0.615), (0.409, 0.199, 0.013), "dark", 0.064, 0.003, n=4)
    for x in (-0.134, 0.134):
        b.tube(
            [
                (x, 0.06, -0.316),
                (x, 0.049, -0.376),
                (x, 0.04, -0.398),
                (x, -0.006, -0.398),
                (x, -0.011, -0.381),
            ],
            0.008,
            "satin",
            n=7,
        )


def inputs(b):
    # Compact keyboard, touchpad, sample swatches and tactile presentation control.
    with b.at((-0.37, -0.286, 0.9195)):
        b.box((0.058, 0, 0.004), (0.868, 0.303, 0.008), "saddle", 0.037, 0.003, n=5)
        b.box((-0.082, 0, 0.019), (0.513, 0.182, 0.023), "alloy", 0.021, 0.005, n=5)
        for j in range(5):
            for i in range(15):
                if not j and 4 <= i <= 10:
                    continue
                x = (i - 7) * 0.032
                b.box(
                    (-0.082 + x, (j - 2) * 0.0315, 0.034),
                    (0.028, 0.026, 0.011),
                    "ivory" if j else "pots",
                    0.003,
                    0.001,
                    n=1,
                )
        b.box(
            (-0.082, -0.063, 0.034), (0.214, 0.026, 0.011), "ivory", 0.004, 0.002, n=2
        )
        b.box((0.318, 0, 0.015), (0.197, 0.174, 0.017), "steel", 0.017, 0.003, n=3)
        b.box((0.318, 0, 0.025), (0.188, 0.164, 0.005), "ivory", 0.013, 0.002, n=3)
    q = (0.613, -0.259, 0.9195)
    with b.at(q):
        b.box((0, 0, 0.024), (0.324, 0.183, 0.048), "bronze", 0.041, 0.005, n=4)
        b.cyl((-0.067, 0, 0.059), 0.063, 0.032, "satin", n=32, b=0.003)
        b.cyl((-0.067, 0, 0.075), 0.051, 0.004, "black", n=24, b=0.001)
        for j in range(13):
            a = pi * 0.2 + pi * 0.6 * j / 12
            b.cyl(
                (-0.067 + cos(a) * 0.075, sin(a) * 0.075, 0.049),
                0.0025,
                0.002,
                "ivory",
                n=5,
            )
        for j in range(3):
            b.cyl(
                (0.077, (j - 1) * 0.042, 0.051),
                0.013,
                0.009,
                "teal" if j == 2 else "alloy",
                n=12,
                b=0.002,
            )
    with b.at((-1.117, -0.252, 0.9195), -0.11):
        b.box((0, 0, 0.016), (0.327, 0.251, 0.032), "ocean", 0.016, 0.005, n=4)
        b.box((0, 0, 0.033), (0.313, 0.237, 0.008), "sheet", 0.012, 0.003, n=3)
        for i, col in enumerate(("saddle", "yellow", "moss", "teal", "ocean")):
            b.box(
                ((i - 2) * 0.056, 0.053, 0.041),
                (0.048, 0.099, 0.009),
                col,
                0.003,
                0.001,
                n=2,
            )
        b.rod((-0.123, -0.071, 0.045), (0.092, -0.041, 0.045), 0.006, "brass", n=8)


def build():
    shop = Shop()
    finishes(shop)
    frame = xf(CENTER, YAW)
    shop.section("Presentation | Web review")
    for title, builder in (
        ("Joinery", millwork),
        ("Light rail", lighting),
        ("Controls", inputs),
    ):
        shop.instance("Review | " + title, frame, builder)
    for anchor, builder, at, yaw, size in (
        ("WebMain", landscape, MAIN, 0.0, MAIN_SIZE),
        ("WebPhone", phone, MOBILE, PHONE_ANGLE, PHONE_SIZE),
    ):
        pose = frame @ xf(at, yaw)
        shop.instance("Review | " + anchor, pose, builder)
        shop.anchor(anchor, pose, *size)
    shop.anchor("WebEye", frame @ xf(EYE))
    shop.anchor("WebAim", frame @ xf(AIM))
    for i, q in enumerate(GUESTS):
        target = MAIN if i == 0 else MOBILE
        direction = Vector(target) - Vector(q)
        yaw = atan2(direction.x, -direction.y)
        shop.anchor(f"ViewGuest_{i:02}", frame @ xf(q, yaw))
