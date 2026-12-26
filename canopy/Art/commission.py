"""Redwood Editions. Three independent mesh studies and a Cycles still life.

Run in a fresh Blender 5 background process with --factory-startup.
Arguments after -- are --out <new folder> [--save] [--render | --preview].
No station delivery, external assets or changes to the studio masters.
"""

from __future__ import annotations

import argparse
import sys
from math import cos, pi, radians, sin, sqrt, tau
from pathlib import Path

import bpy
from mathutils import Vector

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "Art"), str(ROOT / "Tools" / "BlenderLink")]

from blender_delivery import model_glb  # noqa: E402
from render_device import BACKENDS, configure_device  # noqa: E402
from stations_kit import RX, RY, Parts, circle, corners, palette, xf  # noqa: E402


def finish_table():
    finishes = palette()
    # Surface swatches in linear light. Metallic edge details are real geometry.
    colors = {
        "lacquer": ((0.014, 0.044, 0.044), 0.27, 0.22),
        "flame": ((0.98, 0.165, 0.012), 0.22, 0.28),
        "nectar": ((1.0, 0.335, 0.015), 0.26, 0.23),
        "butter": ((0.99, 0.575, 0.070), 0.34, 0.26),
        "saffron": ((0.98, 0.25, 0.016), 0.21, 0.26),
        "anodized": ((0.755, 0.227, 0.088), 0.82, 0.235),
        "opal": ((1.0, 0.715, 0.289), 0.04, 0.339),
        "fjord": ((0.008, 0.170, 0.145), 0.30, 0.267),
        "pine": ((0.014, 0.273, 0.183), 0.24, 0.27),
        "jade": ((0.028, 0.405, 0.206), 0.23, 0.32),
        "lime": ((0.315, 0.544, 0.055), 0.07, 0.35),
        "moss_light": ((0.450, 0.701, 0.076), 0.02, 0.462),
        "balsam": ((0.011, 0.052, 0.042), 0.0, 0.832),
        "lagoon": ((0.019, 0.192, 0.254), 0.0, 0.798),
        "surf": ((0.069, 0.477, 0.485), 0.12, 0.196),
        "pool": ((0.009, 0.202, 0.291), 0.28, 0.163),
        "deep": ((0.006, 0.044, 0.118), 0.45, 0.184),
        "jet": ((0.018, 0.064, 0.109), 0.67, 0.115),
        "carmine": ((0.857, 0.017, 0.009), 0.16, 0.215),
        "cream": ((0.910, 0.823, 0.657), 0.053, 0.246),
        "porcelain": ((0.824, 0.746, 0.628), 0.034, 0.445),
        "paper": ((0.55, 0.429, 0.319), 0.0, 0.727),
        "clay_light": ((0.477, 0.162, 0.094), 0.015, 0.42),
    }
    for key, (rgb, metallic, roughness) in colors.items():
        mat = bpy.data.materials.new("Editions | " + key.replace("_", " ").title())
        mat.diffuse_color = (*rgb, 1)
        if not mat.node_tree:
            mat.use_nodes = True
        mat.metallic, mat.roughness = metallic, roughness
        inputs = mat.node_tree.nodes.get("Principled BSDF").inputs
        inputs["Base Color"].default_value = (*rgb, 1)
        inputs["Metallic"].default_value = metallic
        inputs["Roughness"].default_value = roughness
        if roughness < 0.33:
            inputs["Coat Weight"].default_value = 0.245
            inputs["Coat Roughness"].default_value = 0.15
        if key == "opal":
            inputs["Emission Color"].default_value = (*rgb, 1)
            inputs["Emission Strength"].default_value = 3.2
        finishes[key] = mat
    return finishes


def polar(r, a, z):
    return r * cos(a), r * sin(a), z


def loft(b, rings, mat, *, paint=None):
    """Sweep a closed section, preserving smooth normals across finish changes."""
    rings = [[Vector(p) for p in ring] for ring in rings]
    n = len(rings[0])
    normals = []
    for i, ring in enumerate(rings):
        before, after = rings[max(i - 1, 0)], rings[min(i + 1, len(rings) - 1)]
        normals.append(
            [
                (ring[(j + 1) % n] - ring[j - 1])
                .cross(after[j] - before[j])
                .normalized()
                for j in range(n)
            ]
        )
    start = len(b.ids)
    b.stack(rings, mat, normals)
    if paint:
        for i in range(len(rings) - 1):
            for j in range(n):
                b.ids[start + i * n + j] = b.slot.setdefault(paint(i, j), len(b.slot))


def hoop(b, points, radius, mat, n=8):
    """A closed bead on a continuous, approximately horizontal perimeter."""
    p = list(map(Vector, points))
    length = len(p)
    verts, normals, faces = [], [], []
    for j, v in enumerate(p):
        t = (p[(j + 1) % length] - p[j - 1]).normalized()
        a = t.cross(Vector((0, 0, 1))).normalized()
        d = t.cross(a)
        for i, (x, y) in enumerate(circle(n)):
            normal = a * x + d * y
            verts.append(v + normal * radius)
            normals.append(normal)
            lo, hi = j * n, (j + 1) % length * n
            k = (i + 1) % n
            faces.append((lo + i, lo + k, hi + k, hi + i))
    b.add(verts, faces, mat, normals)


def rim(b, r, z, thickness, mat, n=112):
    hoop(b, [(r * x, r * y, z) for x, y in circle(n)], thickness, mat)


def solstice_base(b):
    # A machined base, dimmer drum with a radial scale and a turned brass bearing.
    for z, r, h, metal, lip in (
        (0.023, 0.377, 0.046, "lacquer", 0.012),
        (0.051, 0.400, 0.026, "brass", 0.006),
        (0.123, 0.406, 0.132, "lacquer", 0.015),
        (0.185, 0.399, 0.012, "anodized", 0.003),
        (0.202, 0.382, 0.033, "walnut", 0.008),
        (0.219, 0.349, 0.018, "brass", 0.005),
        (0.231, 0.323, 0.015, "lacquer", 0.005),
        (0.252, 0.214, 0.037, "anodized", 0.009),
        (0.272, 0.241, 0.025, "brass", 0.005),
        (0.293, 0.230, 0.032, "lacquer", 0.005),
    ):
        b.cyl((0, 0, z), r, h, metal, n=112, b=lip)
    for k in range(90):
        a = k * tau / 90
        b.box(
            polar(0.295, a, 0.239),
            (0.030 if k % 5 == 0 else 0.013, 0.0045, 0.003),
            "brass",
            0.0015,
            0.0007,
            rot=a,
            n=1,
        )
    for k in range(9):
        b.socket(polar(0.366, tau * k / 9, 0.218), 0.008, "brass")
    with b.at((0, -0.398, 0.121), RX):
        for z, r, h, metal in (
            (0.002, 0.054, 0.017, "anodized"),
            (0.015, 0.046, 0.019, "ink"),
            (0.036, 0.044, 0.030, "brass"),
            (0.052, 0.036, 0.006, "lacquer"),
        ):
            b.cyl((0, 0, z), r, h, metal, n=48, b=0.002)
        for i in range(32):
            a = tau * i / 32
            b.cyl(polar(0.044, a, 0.036), 0.00165, 0.023, "anodized", n=8)
        b.box((0.006, 0.018, 0.055), (0.004, 0.026, 0.002), "opal", 0.001, rot=-0.31)


def solstice_core(b):
    # The two collars hold the ends of the rolling fins against the diffuser.
    b.lathe(
        (0, 0, 0),
        [
            (0.290, 0.115),
            (0.318, 0.133),
            (0.408, 0.144),
            (0.658, 0.151),
            (0.815, 0.138),
            (1.121, 0.089),
            (1.335, 0.090),
            (1.592, 0.118),
            (1.695, 0.117),
            (1.728, 0.101),
        ],
        "opal",
        n=80,
    )
    for z, radius, height, finish in (
        (0.312, 0.177, 0.028, "brass"),
        (0.332, 0.149, 0.022, "anodized"),
        (1.705, 0.149, 0.022, "anodized"),
        (1.728, 0.213, 0.041, "lacquer"),
        (1.750, 0.222, 0.016, "brass"),
        (1.765, 0.201, 0.016, "walnut"),
        (1.779, 0.151, 0.021, "lacquer"),
        (1.795, 0.093, 0.019, "anodized"),
        (1.812, 0.073, 0.024, "brass"),
    ):
        b.cyl((0, 0, z), radius, height, finish, n=88, b=0.005)
    for k in range(36):
        a = tau * k / 36
        b.box(
            polar(0.121, a, 1.790),
            (0.039, 0.009, 0.005),
            "ink",
            0.004,
            0.001,
            rot=a,
            n=2,
        )
    rim(b, 0.051, 1.823, 0.002, "lacquer")


def solstice_fins(b):
    # Each separate rolled vane has a convex face, a copper return and a gold bead.
    count = 19
    for i in range(count):
        color = ("nectar", "saffron", "flame", "saffron", "butter")[i % 5]
        rings, lip = [], []
        for j in range(81):
            u = j / 80
            radius = (
                0.191 - 0.014 * u + sin(pi * u) * (0.306 + 0.139 * sin(tau * u + 0.56))
            )
            twist = tau * (i / count + 0.455 * u) - 0.175 * sin(tau * u)
            z = 0.289 + 1.439 * u
            width = radius * (0.084 + 0.025 * sin(pi * u))

            def vertex(x, y, radius=radius, twist=twist, z=z):
                return polar(radius + x + 0.425 * y - 1.9 * y**2, twist + y / radius, z)

            rings.append(
                [
                    vertex(sx * 0.004 + x * 0.0045, sy * (width - 0.0045) + y * 0.0045)
                    for sx, sy, x, y in corners(2)
                ]
            )
            lip.append(vertex(0.0065, width - 0.004))
        loft(b, rings, color, paint=lambda _, k, shade=color: "anodized" if 3 <= k <= 7 else shade)
        b.tube(lip, 0.0042, "brass", n=7)
        b.socket(polar(0.18, tau * i / count, 1.772), 0.0068, "brass")
    rim(b, 0.217, 0.307, 0.0052, "brass")
    rim(b, 0.200, 1.710, 0.0052, "brass")


def fernhouse_deck(b):
    # The terraced site is long along X. The export turns it onto the long print axis.
    for z, w, d, h, finish, r in (
        (0.024, 2.835, 1.662, 0.048, "lacquer", 0.245),
        (0.051, 2.881, 1.705, 0.021, "brass", 0.262),
        (0.092, 2.900, 1.717, 0.069, "walnut", 0.265),
        (0.137, 2.875, 1.696, 0.036, "porcelain", 0.263),
        (0.156, 2.748, 1.576, 0.008, "pool", 0.245),
    ):
        b.box((0, 0, z), (w, d, h), finish, r, min(h * 0.25, 0.009), n=14, roll=2)
    for z, r, h, finish in (
        (0.178, 1.117, 0.047, "bronze"),
        (0.214, 1.154, 0.038, "oak"),
        (0.245, 1.186, 0.031, "cream"),
        (0.267, 1.140, 0.017, "edge"),
    ):
        b.cyl((0, 0.086, z), r, h, finish, n=100, b=0.005, oval=0.536)
    # Three broad stone steps rise from the water to the public terrace.
    for k in range(3):
        h = 0.043 + 0.032 * k
        b.box(
            (0, -0.721 + 0.097 * k, 0.156 + h / 2),
            (0.756 - 0.037 * k, 0.093, h),
            "porcelain",
            0.019,
            0.006,
            n=4,
        )
    for sign in (-1, 1):
        for k in range(6):
            b.box(
                (sign * (0.471 + k * 0.136), -0.645 + 0.0085 * k**2, 0.170),
                (0.112, 0.156, 0.027),
                "cream",
                0.022,
                0.004,
                n=4,
                rot=sign * k * 0.113,
            )
        # Curving benches under the eaves and small bronze footing rings.
        for j in range(10):
            a = (j - 4.5) * 0.116
            with b.at((sign * 0.837 * cos(a), 0.074 + 0.420 * sin(a), 0.271), sign * a):
                b.box(
                    (0, 0, 0.038), (0.067, 0.030, 0.076), "lacquer", 0.004, 0.002, n=1
                )
                b.box((0, 0, 0.079), (0.120, 0.043, 0.021), "honey", 0.005, 0.002, n=2)
    # A continuous built-in planter in the circular lightwell.
    for r, z, h, finish in (
        (0.269, 0.287, 0.032, "lacquer"),
        (0.246, 0.322, 0.061, "jade"),
        (0.268, 0.357, 0.024, "brass"),
        (0.251, 0.370, 0.012, "earth"),
    ):
        b.cyl((0, 0, z), r, h, finish, n=72, b=0.005)
    for j in range(16):
        a = j * tau / 16
        b.lathe(
            polar(0.183, a, 0.369),
            [(0, 0.022), (0.022, 0.042), (0.055, 0.026), (0.071, 0.009)],
            ("fern", "lime", "moss")[j % 3],
            n=9,
            oval=1.55,
            rot=(0, 0.26, a),
        )


def shell(a, u, dz=0.0):
    """The oculus and the eave follow two different undulating rails."""
    x = (0.351 + u * 1.118) * cos(a)
    y = (0.269 + u * 0.625) * sin(a)
    inner = 1.154 + 0.055 * sin(2 * a + 0.75)
    edge = 0.964 + 0.243 * cos(2 * a + 0.67) + 0.183 * cos(3 * a - 0.72)
    return x, y, inner * (1 - u) + edge * u - 0.106 * sin(pi * u) + dz


def fernhouse_shell(b):
    # A closed double-curved green shell with a warm soffit. The fascia edges
    # are rounded by continuous metal rails, including around the open oculus.
    sides, rows = 192, 12
    verts, faces, normals, colors = [], [], [], []
    width = 2 * (rows + 1)
    swatches = ("fjord", "pine", "pine", "jade", "jade", "pine", "pine", "fjord")
    for j in range(sides):
        a = tau * j / sides
        for k in range(width):
            top = k <= rows
            u = (k if top else width - 1 - k) / rows
            verts.append(shell(a, u, 0.0 if top else -0.049))
            du = Vector(shell(a, u + 0.001)) - Vector(shell(a, u - 0.001))
            da = Vector(shell(a + 0.001, u)) - Vector(shell(a - 0.001, u))
            normals.append((du.cross(da) if top else da.cross(du)).normalized())
            left, right = j * width, (j + 1) % sides * width
            next_k = (k + 1) % width
            faces.append((left + k, left + next_k, right + next_k, right + k))
            colors.append(
                swatches[(j // 4) % len(swatches)]
                if k < rows
                else "cream"
                if k in (rows, width - 1)
                else "honey"
            )
    start = len(b.ids)
    b.add(verts, faces, "jade", normals)
    b.ids[start:] = [b.slot.setdefault(c, len(b.slot)) for c in colors]
    for u in (0.0, 1.0):
        for z, r, finish in (
            (0.0, 0.0105, "brass"),
            (-0.023, 0.017, "cream"),
            (-0.048, 0.010, "anodized"),
        ):
            hoop(b, [shell(tau * j / sides, u, z) for j in range(sides)], r, finish)
    for j in range(48):
        a = tau * j / 48
        b.tube(
            [shell(a, k / 24, 0.003) for k in range(25)],
            0.0067,
            "brass" if j % 4 == 0 else "fjord",
            n=8,
        )
        b.tube([shell(a, k / 16, -0.057) for k in range(17)], 0.017, "edge", n=8)
    for u in (0.19, 0.72):
        hoop(
            b,
            [shell(tau * j / sides, u, -0.065) for j in range(sides)],
            0.023,
            "walnut",
        )
        hoop(
            b, [shell(tau * j / sides, u, -0.084) for j in range(sides)], 0.006, "opal"
        )


def fernhouse_frame(b):
    # Branching laminated timber frames pick up two continuous ring beams.
    for i in range(8):
        a = tau * (i + 0.5) / 8
        x, y = 0.929 * cos(a), 0.460 * sin(a) + 0.08
        b.cyl((x, y, 0.292), 0.051, 0.043, "brass", n=24, b=0.006)
        b.cyl((x, y, 0.325), 0.039, 0.054, "lacquer", n=16, b=0.003)
        fork = (x, y, 0.446)
        b.rod((x, y, 0.339), fork, 0.033, "walnut", n=14)
        for side in (-1, 1):
            target = shell(a + side * 0.148, 0.72, -0.067)
            b.rod((x, y, 0.424), target, 0.021, "oak", n=14)
        target = shell(a, 0.19, -0.063)
        b.rod((x, y, 0.409), target, 0.020, "oak", n=14)
        b.cyl((x, y, 0.422), 0.040, 0.045, "anodized", n=20, b=0.003)
    # Separate cedar sun blades cast light through the far wall.
    for i in range(39):
        a = 0.236 + i * (pi - 0.472) / 38
        pos = shell(a, 0.52, -0.047)
        h = pos[2] - 0.270
        b.box(
            (pos[0], pos[1], 0.270 + h / 2),
            (0.063, 0.022, h),
            "oak" if i % 3 else "honey",
            0.004,
            0.002,
            rot=a + 0.27,
            n=1,
        )


def fernhouse_tree(b):
    # A narrow crown clears the opening. The canopy spreads above the rim.
    b.tube(
        [
            (0, 0, 0.36),
            (0.031, 0.005, 0.642),
            (-0.014, -0.012, 0.920),
            (0.022, 0, 1.131),
            (0, 0, 1.358),
            (-0.021, 0.014, 1.6),
        ],
        0.030,
        "walnut",
        n=15,
    )
    for i in range(13):
        a = 2.39996 * i
        height = 1.285 + 0.029 * i
        reach = 0.284 - 0.0175 * i
        tip = polar(reach, a, height + 0.074)
        b.tube(
            [(0, 0, height - 0.109), polar(0.64 * reach, a, height), tip],
            0.012,
            "walnut",
            n=8,
        )
        for k in range(4):
            angle = a + k * tau * 0.25
            twig = Vector(tip) + Vector(polar(0.067, angle, 0.034 * sin(3.86 * i + k)))
            b.rod(tip, twig, 0.0061, "walnut", n=8)
            for j in range(7):
                heading = angle + j * 2.39996
                tilt = -0.22 + 0.43 * cos(2 * heading + k)
                stretch = 0.94 + 0.18 * cos(3 * heading + i)
                ink = ("lime", "leaf2", "moss_light", "lime", "leaf1")[(j + i + k) % 5]
                # Folded brass-model leaves branch from the terminal twig.
                with b.at(twig, (0.27 * sin(j), tilt, heading), stretch):
                    section = []
                    for x, w in (
                        (-0.003, 0.002),
                        (0.030, 0.021),
                        (0.061, 0.030),
                        (0.089, 0.023),
                        (0.120, 0.002),
                    ):
                        z = 0.024 * sin(x * pi / 0.12)
                        section.append(
                            [
                                (x, w * c, z + 0.004 * s + 0.35 * w * abs(c))
                                for c, s in circle(8)
                            ]
                        )
                    loft(b, section, ink)


def hull(b, stations, mat, paint, n=64):
    """Elliptical bulkheads along positive Y. Top dead center is index zero."""
    loft(
        b,
        [[(rx * s, y, z + rz * c) for c, s in circle(n)] for y, z, rx, rz in stations],
        mat,
        paint=paint,
    )


def skimmer_water(b):
    # A model-maker's waterline cut. Both pontoons penetrate the lacquered water.
    for z, r, h, finish in (
        (0.023, 0.806, 0.046, "deep"),
        (0.048, 0.834, 0.017, "brass"),
        (0.075, 0.846, 0.052, "pool"),
        (0.103, 0.835, 0.017, "surf"),
        (0.111, 0.798, 0.011, "pool"),
    ):
        b.cyl((0, -0.064, z), r, h, finish, n=128, b=0.004, oval=1.472)
    for s in (-1, 1):
        for i in range(5):
            r = 0.156 + i * 0.031
            u0 = 0.35 + i * 0.099
            u1 = 2.806 - i * 0.04
            points = [
                (s * (0.377 + r * sin(a)), -0.061 - (0.993 + i * 0.021) * cos(a), 0.116)
                for j in range(49)
                for a in (u0 + (u1 - u0) * j / 48,)
            ]
            b.tube(points, 0.005 if i % 2 else 0.008, "surf" if i else "cream", n=8)
        for j in range(3):
            y = -1.060 + 0.034 * j
            b.tube(
                [
                    (s * (0.345 - 0.022 * i), y + (i / 14) ** 2 * 0.113, 0.116)
                    for i in range(14)
                ],
                0.005,
                "surf" if j else "cream",
                n=7,
            )


def skimmer_floats(b):
    sections = [
        (-1.064, 0.214, 0.011, 0.017),
        (-1.036, 0.211, 0.057, 0.044),
        (-0.971, 0.203, 0.095, 0.078),
        (-0.849, 0.193, 0.115, 0.110),
        (-0.615, 0.193, 0.119, 0.120),
        (-0.224, 0.193, 0.119, 0.127),
        (0.163, 0.189, 0.118, 0.117),
        (0.537, 0.187, 0.104, 0.092),
        (0.739, 0.191, 0.086, 0.074),
        (0.857, 0.195, 0.065, 0.051),
        (0.939, 0.199, 0.017, 0.020),
    ]

    def stripe(i, j):
        if i < 2:
            return "carmine"
        a = min(j, 47 - j)
        return (
            "cream" if a < 8 else "brass" if a < 9 else "carmine" if a < 14 else "deep"
        )

    for s in (-1, 1):
        x = s * 0.377
        with b.at((x, 0, 0)):
            hull(b, sections, "carmine", stripe, 48)
            for sign in (-1, 1):
                b.tube(
                    [(sign * rx * 0.99, y, z) for y, z, rx, _ in sections[1:-1]],
                    0.005,
                    "cream",
                    n=7,
                )
            for y, z in ((-0.607, 0.312), (0.342, 0.293)):
                b.box((0, y, z), (0.121, 0.198, 0.031), "deep", 0.026, 0.007, n=4)
                for side in (-1, 1):
                    b.socket((side * 0.043, y, z + 0.015), 0.008, "brass")
        for y, z, anchor_y in ((-0.607, 0.315, -0.378), (0.342, 0.295, 0.187)):
            b.rod(
                (x, y, z), (s * 0.116, anchor_y, 0.671), 0.028, "deep", n=16, lip=0.003
            )
            b.rod((x, y, z), (s * 0.134, anchor_y + 0.182, 0.654), 0.014, "alloy", n=12)
        # Cantilever braces from the wing spar to the reinforced float saddles.
        b.rod((x, -0.561, 0.316), (s * 0.916, -0.061, 1.037), 0.016, "cream", n=14)
        b.rod((x, 0.288, 0.293), (s * 0.916, -0.061, 1.037), 0.012, "deep", n=12)
    for y, z in ((-0.463, 0.233), (0.222, 0.217)):
        b.rod((-0.32, y, z), (0.32, y, z), 0.017, "deep", n=12)


def skimmer_body(b):
    fuselage = [
        (-1.077, 0.748, 0.013, 0.016),
        (-1.066, 0.75, 0.064, 0.055),
        (-1.016, 0.744, 0.134, 0.112),
        (-0.937, 0.735, 0.187, 0.151),
        (-0.825, 0.737, 0.226, 0.186),
        (-0.686, 0.746, 0.240, 0.202),
        (-0.477, 0.757, 0.252, 0.211),
        (-0.256, 0.764, 0.250, 0.228),
        (-0.012, 0.765, 0.238, 0.216),
        (0.230, 0.759, 0.218, 0.187),
        (0.420, 0.753, 0.188, 0.153),
        (0.631, 0.760, 0.150, 0.123),
        (0.810, 0.774, 0.112, 0.105),
        (1.117, 0.797, 0.069, 0.082),
        (1.301, 0.816, 0.049, 0.058),
        (1.382, 0.822, 0.017, 0.018),
    ]

    def livery(i, j):
        a = min(j, 79 - j)
        if i < 3 or i > 12:
            return "carmine"
        if a < 20:
            return "cream"
        return "brass" if a == 20 else "deep" if a <= 23 else "carmine"

    hull(b, fuselage, "carmine", livery, n=80)
    cabin = [
        (-0.834, 0.841, 0.064, 0.059),
        (-0.777, 0.852, 0.140, 0.079),
        (-0.683, 0.871, 0.189, 0.109),
        (-0.511, 0.885, 0.216, 0.161),
        (-0.405, 0.892, 0.213, 0.177),
        (-0.265, 0.902, 0.193, 0.151),
        (-0.161, 0.907, 0.172, 0.103),
    ]
    hull(b, cabin, "jet", lambda i, j: "deep" if i == 0 else "jet")
    b.tube([(0, y, z + h) for y, z, _, h in cabin], 0.008, "cream", n=9)
    for j in (3, 5):
        y, z, rx, rz = cabin[j]
        b.tube(
            [
                (rx * sin(a), y, z + rz * cos(a))
                for a in [pi * (k / 42 - 0.5) for k in range(43)]
            ],
            0.009,
            "cream",
            n=10,
        )
    for side in (-1, 1):
        for y, x, r in (
            (-0.159, 0.237, 0.056),
            (-0.009, 0.229, 0.057),
            (0.139, 0.217, 0.054),
            (0.275, 0.202, 0.047),
        ):
            b.cyl(
                (side * (x - 0.010), y, 0.820), r, 0.048, "brass", rot=RY, n=36, b=0.004
            )
            b.cyl(
                (side * (x + 0.012), y, 0.820),
                r - 0.008,
                0.013,
                "jet",
                rot=RY,
                n=36,
                b=0.004,
            )
    # Sculpted dorsal fin from root to the swept, rounded cap.
    rings = []
    for z, y, chord, half in (
        (0.79, 0.996, 0.415, 0.052),
        (0.911, 1.052, 0.330, 0.042),
        (1.124, 1.177, 0.226, 0.034),
        (1.221, 1.227, 0.181, 0.028),
        (1.31, 1.258, 0.153, 0.023),
        (1.357, 1.259, 0.135, 0.018),
        (1.373, 1.268, 0.105, 0.014),
    ):
        rings.append(
            [
                (half * sin(a), y - chord * cos(a), z)
                for a in (tau * j / 40 for j in range(40))
            ]
        )
    loft(b, rings, "carmine", paint=lambda i, _: "cream" if i == 3 else "carmine")
    b.cyl((0, 1.271, 1.373), 0.017, 0.011, "opal", n=16, b=0.003, oval=2.1)


def wing(b, tail=False):
    """Closed airfoil, including the tapered tips and integrated enamel bands."""
    half_span = 0.608 if tail else 1.724
    span = [
        -1,
        -0.996,
        -0.98,
        -0.943,
        -0.878,
        -0.845,
        -0.792,
        -0.754,
        -0.68,
        -0.38,
        -0.2,
        0.0,
    ]
    span += [-v for v in reversed(span[:-1])]
    rings = []
    for u in span:
        q = abs(u)
        chord = (0.193 if tail else 0.333) * (1.0 - 0.405 * q + 0.048 * sin(pi * q))
        chord *= sqrt(max(0.005, 1 - max(0, (q - 0.93) / 0.071) ** 2))
        center_y = (1.054 if tail else 0.014) + (0.181 if tail else 0.191) * q**1.65
        center_z = (0.854 if tail else 1.019) + (0.048 if tail else 0.108) * q**2
        ring = []
        for j in range(52):
            a = tau * j / 52
            y = -cos(a)
            z = -sin(a) * (0.128 - 0.059 * y) + 0.026 * (1 - y * y)
            ring.append((u * half_span, center_y + y * chord, center_z + z * chord))
        rings.append(ring)

    def paint(i, j):
        q = abs(span[i] + span[i + 1]) / 2
        if q > 0.88 or 0.754 < q < 0.792:
            return "carmine"
        if 0.792 < q < 0.845:
            return "deep"
        return "brass" if j in (0, 51) else "cream"

    loft(b, rings, "carmine", paint=paint)
    if not tail:
        for sign in (-1, 1):
            b.cyl(
                (sign * 1.696, 0.187, 1.139),
                0.019,
                0.027,
                "opal" if sign > 0 else "surf",
                n=24,
                b=0.006,
                oval=1.97,
            )
            points = []
            for j in range(18):
                q = 0.412 + 0.478 * j / 17
                chord = 0.333 * (1.0 - 0.405 * q + 0.048 * sin(pi * q))
                points.append(
                    (
                        sign * 1.724 * q,
                        0.014 + 0.191 * q**1.65 + 0.57 * chord,
                        1.019 + 0.108 * q**2 + 0.093 * chord,
                    )
                )
            b.tube(points, 0.0037, "anodized", n=6)


def skimmer_wings(b):
    wing(b)
    wing(b, tail=True)


def skimmer_motors(b):
    for sign in (-1, 1):
        with b.at((sign * 0.538, -0.057, 1.029), RX):
            # Local Z is the propeller shaft, pointing forward in the assembled scene.
            b.lathe(
                (0, 0, 0),
                [
                    (-0.370, 0.027),
                    (-0.329, 0.056),
                    (-0.208, 0.092),
                    (-0.034, 0.125),
                    (0.142, 0.128),
                    (0.301, 0.106),
                    (0.359, 0.092),
                    (0.375, 0.078),
                ],
                "carmine",
                n=56,
            )
            for z, r, h, m in (
                (0.314, 0.107, 0.024, "cream"),
                (0.359, 0.097, 0.017, "brass"),
                (0.379, 0.087, 0.024, "deep"),
                (0.392, 0.078, 0.009, "alloy"),
                (0.404, 0.063, 0.021, "ink"),
                (0.433, 0.037, 0.058, "brass"),
            ):
                b.cyl((0, 0, z), r, h, m, n=48, b=0.003)
            # Flush intake grilles wrap the curved top of each motor nacelle.
            for j in range(7):
                a = pi / 2 + (j - 3) * 0.165
                b.box(
                    polar(0.127, a, 0.079),
                    (0.007, 0.012, 0.113),
                    "deep",
                    0.003,
                    0.0015,
                    rot=a,
                    n=2,
                )
            for j in range(14):
                a = tau * j / 14
                b.cyl(
                    polar(0.1275, a, 0.149),
                    0.0038,
                    0.0058,
                    "brass",
                    n=9,
                    rot=(0, pi / 2, a),
                )
            for k in range(18):
                b.box(
                    polar(0.072, tau * k / 18, 0.398),
                    (0.014, 0.007, 0.005),
                    "deep",
                    0.002,
                    0.001,
                    rot=tau * k / 18,
                    n=1,
                )
            for k in range(5):
                with b.at(rot=sign * (0.26 + k * tau / 5)):
                    blade = []
                    for r, w, sweep in (
                        (0.023, 0.012, 0),
                        (0.097, 0.024, -0.007),
                        (0.185, 0.034, -0.009),
                        (0.251, 0.037, 0.001),
                        (0.298, 0.028, 0.023),
                        (0.323, 0.019, 0.042),
                        (0.338, 0.006, 0.060),
                    ):
                        blade.append(
                            [
                                (
                                    r,
                                    sign * sweep + w * x,
                                    0.447 + sign * (0.63 - r) * w * x + 0.007 * y,
                                )
                                for x, y in circle(12)
                            ]
                        )
                    loft(
                        b,
                        blade,
                        "deep",
                        paint=lambda i, _: "butter" if i >= 4 else "deep",
                    )
            b.lathe(
                (0, 0, 0),
                [
                    (0.435, 0.052),
                    (0.458, 0.062),
                    (0.477, 0.060),
                    (0.509, 0.047),
                    (0.531, 0.026),
                    (0.539, 0.006),
                ],
                "cream",
                n=44,
            )
            rim(b, 0.0595, 0.463, 0.0045, "brass", n=56)


MODELS = {
    "Solstice": (solstice_base, solstice_core, solstice_fins),
    "Fernhouse": (fernhouse_deck, fernhouse_frame, fernhouse_shell, fernhouse_tree),
    "Skimmer": (
        skimmer_water,
        skimmer_floats,
        skimmer_body,
        skimmer_wings,
        skimmer_motors,
    ),
}


def exhibit(scene, label, meshes, xyz, yaw, scale):
    collection = bpy.data.collections.new(label)
    scene.collection.children.link(collection)
    objects = []
    for mesh in meshes:
        obj = bpy.data.objects.new(mesh.name, mesh)
        collection.objects.link(obj)
        obj.matrix_world = xf(xyz, radians(yaw), scale)
        objects.append(obj)
    return objects


def export_models(scene, palette, directory):
    models = {}
    for name, assemblies in MODELS.items():
        meshes = []
        for generator in assemblies:
            b = Parts()
            generator(b)
            label = generator.__name__.replace("_", " | ").title()
            mesh = b.mesh(label, palette)
            mesh.calc_loop_triangles()
            meshes.append(mesh)
        models[name] = meshes
        objects = exhibit(
            scene, "Print bed", meshes, (0, 0, 0), 0 if name == "Solstice" else 90, 1
        )
        data = model_glb(objects)
        target = directory / (name + ".glb")
        if target.exists():
            if target.is_symlink() or target.read_bytes() != data:
                raise FileExistsError(f"Choose a fresh output directory for {name}")
        else:
            with target.open("xb") as file:
                file.write(data)
        print(
            name,
            sum(len(mesh.loop_triangles) for mesh in meshes),
            "triangles",
            len(data),
            "bytes",
            flush=True,
        )
        collection = objects[0].users_collection[0]
        for obj in objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(collection)
    return models


def studio_floor(b, finish):
    profile = (
        [(-15, 0)]
        + [
            (2.3 + 3 * sin(a), 3 * (1 - cos(a)))
            for a in (pi * i / 80 for i in range(41))
        ]
        + [(5.3, 14)]
    )
    points = [(x, y, z) for y, z in profile for x in (-19, 19)]
    faces = [(j, j + 1, j + 3, j + 2) for j in range(0, len(points) - 2, 2)]
    normals = (
        [(0, 0, 1)] * 2
        + [
            (0, -sin(pi * i / 80), cos(pi * i / 80))
            for i in range(41)
            for _ in range(2)
        ]
        + [(0, -1, 0)] * 2
    )
    b.add(points, faces, finish, normals)


def pedestal(b, x, y, height, radius, oval, color):
    # Recessed bronze kick, softly rounded matte ceramic, turned rim and gold inlay.
    with b.at((x, y, 0)):
        b.cyl((0, 0, 0.045), radius - 0.045, 0.090, "bronze", n=120, b=0.008, oval=oval)
        b.cyl(
            (0, 0, (0.064 + height) / 2),
            radius,
            height - 0.064,
            color,
            n=160,
            b=0.022,
            oval=oval,
        )
        b.cyl(
            (0, 0, height - 0.045),
            radius + 0.002,
            0.007,
            "brass",
            n=160,
            b=0.0015,
            oval=oval,
        )


def point_at(obj, position, target):
    obj.location = position
    obj.rotation_euler = (
        (Vector(target) - Vector(position)).to_track_quat("-Z", "Y").to_euler()
    )


def configure(scene, position, aim, lens, palette, models, layout, floor):
    b = Parts()
    studio_floor(b, floor)
    for name, x, y, z, angle, scale, radius, oval, finish in layout:
        exhibit(scene, name, models[name], (x, y, z), angle, scale)
        pedestal(b, x, y, z, radius, oval, finish)
    scene.collection.objects.link(
        bpy.data.objects.new("Cyclorama and rostra", b.mesh("Plinths", palette))
    )
    scene.world = bpy.data.worlds.new("Soft silver")
    scene.world.color = (0.155, 0.169, 0.185)
    data = bpy.data.cameras.new(scene.name + " lens")
    data.lens = lens
    camera = bpy.data.objects.new(scene.name + " photograph", data)
    scene.collection.objects.link(camera)
    point_at(camera, position, aim)
    scene.camera = camera

    def softbox(name, xyz, target, power, size, height, color):
        lamp = bpy.data.lights.new(name, "AREA")
        lamp.shape = "RECTANGLE"
        lamp.size, lamp.size_y = size, height
        lamp.energy = power
        lamp.color = color
        obj = bpy.data.objects.new(name, lamp)
        scene.collection.objects.link(obj)
        point_at(obj, xyz, target)

    softbox(
        "Silk | west",
        (-4.2, -3.1, 6.2),
        (0, 0, 0.76),
        880,
        3.9,
        3.2,
        (1.0, 0.847, 0.705),
    )
    softbox(
        "Strip | east",
        (4.7, -1.6, 3.9),
        (0.93, 0, 0.87),
        510,
        1.4,
        4.5,
        (0.72, 0.867, 1.0),
    )
    softbox(
        "Daylight | ridge",
        (0.83, 3.44, 5.84),
        (0, 0, 1),
        1170,
        4.7,
        1.53,
        (1.0, 0.81, 0.59),
    )
    softbox(
        "Card | front", (0.5, -4.8, 2.4), (0, 0, 0.8), 144, 5.7, 1.6, (0.93, 0.96, 1.0)
    )
    softbox(
        "Edge | canopy",
        (-3.35, 1.28, 4.8),
        (0.1, 3.83, 1.3),
        280,
        1.2,
        2.1,
        (1.0, 0.758, 0.528),
    )

    scene.render.engine = "CYCLES"
    scene.render.resolution_x = 3840
    scene.render.resolution_y = 2160
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 85
    scene.render.film_transparent = False
    scene.render.use_stamp = False
    scene.render.use_overwrite = False
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = -0.53
    scene.cycles.device = "GPU"
    scene.cycles.samples = 160
    scene.cycles.seed = 713
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.0105
    scene.cycles.adaptive_min_samples = 24
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    scene.cycles.max_bounces = 8
    scene.cycles.diffuse_bounces = 4
    scene.cycles.glossy_bounces = 4
    scene.cycles.caustics_reflective = False
    scene.cycles.caustics_refractive = False
    scene.cycles.sample_clamp_indirect = 4.0


def compositions(scene, palette, models):
    scene.name = "Redwood"
    # Camera, target, focal length, self-contained product arrangements and backdrop.
    settings = {
        "Redwood": (
            (0.128, -14.33, 5.96),
            (0.128, 0.04, 1.044),
            62.5,
            (
                ("Solstice", -2.78, -0.12, 0.338, 21, 1.40, 0.907, 1.0, "porcelain"),
                (
                    "Fernhouse",
                    -0.345,
                    1.518,
                    0.693,
                    -11,
                    1.04,
                    1.766,
                    0.684,
                    "clay_light",
                ),
                ("Skimmer", 2.375, -0.86, 0.221, -53, 0.91, 1.23, 1.0, "porcelain"),
            ),
            "paper",
        ),
        "Solstice": (
            (0, -7.76, 3.03),
            (0, 0, 1.022),
            58.2,
            (("Solstice", 0, 0, 0.191, 23, 1.11, 0.738, 1, "porcelain"),),
            "balsam",
        ),
        "Fernhouse": (
            (0, -6.79, 3.12),
            (0, 0, 0.729),
            49.5,
            (("Fernhouse", 0, 0, 0.195, -26, 1, 1.713, 0.778, "clay_light"),),
            "paper",
        ),
        "Skimmer": (
            (0.213, -6.54, 3.23),
            (0.213, 0, 0.574),
            53.5,
            (("Skimmer", 0, 0, 0.161, -44, 1, 1.316, 1.0, "porcelain"),),
            "lagoon",
        ),
    }
    scenes = {}
    for name, (position, aim, lens, layout, floor) in settings.items():
        current = scene if name == "Redwood" else bpy.data.scenes.new(name)
        configure(current, position, aim, lens, palette, models, layout, floor)
        scenes[name] = current
    return scenes


def render(scenes, args):
    configure_device(scenes.values(), args.device)
    for name in scenes if args.shot == "all" else (args.shot,):
        scene = scenes[name]
        output = args.out / (name + ("-preview.png" if args.preview else ".png"))
        if output.exists():
            raise FileExistsError(f"Choose a fresh output directory for {output.name}")
        if args.preview:
            scene.render.resolution_x, scene.render.resolution_y = 1280, 720
            scene.cycles.samples = 24
            scene.cycles.adaptive_min_samples = 8
            scene.cycles.adaptive_threshold = 0.032
        scene.render.filepath = str(output)
        bpy.ops.render.render(write_still=True, scene=name)
        if not output.is_file() or not 0 < output.stat().st_size <= 24 * 1024 * 1024:
            raise RuntimeError("Check print size and output permissions")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", choices=("AUTO", *BACKENDS, "CPU"), default="AUTO")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--save", action="store_true")
    parser.add_argument(
        "--shot", choices=("all", "Redwood", *MODELS), default="Redwood"
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--preview", action="store_true")
    action.add_argument("--render", action="store_true")
    args = parser.parse_args(
        sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    )
    if (
        not bpy.app.background
        or bpy.data.filepath
        or "--factory-startup" not in sys.argv
    ):
        parser.error("Use a new --background --factory-startup Blender process")
    args.out = args.out.absolute()
    args.out.mkdir(exist_ok=True, parents=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    finishes = finish_table()
    models = export_models(scene, finishes, args.out)
    scenes = compositions(scene, finishes, models)
    bpy.context.view_layer.update()
    if args.save:
        path = args.out / "Redwood.blend"
        if path.exists():
            raise FileExistsError("Choose a fresh directory for Redwood.blend")
        for area in bpy.context.screen.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.region_3d.view_perspective = "CAMERA"
                area.spaces.active.shading.color_type = "MATERIAL"
        bpy.ops.wm.save_as_mainfile(
            filepath=str(path), compress=True, check_existing=True
        )
    if args.render or args.preview:
        render(scenes, args)


if __name__ == "__main__":
    main()
