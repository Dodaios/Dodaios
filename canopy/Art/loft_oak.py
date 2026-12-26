"""Californian valley oak with a broad, open scaffold and a riparian woodland bed."""

from __future__ import annotations

from math import cos, exp, sin, tau
from random import Random

import bpy

from campus_gardens import ring
from campus_geom import UP, arc, circle, rounded
from garden_ground import grove_floor
from garden_mesh import Mesh, Swatches, Z, curve, p, radial, right, sample
from garden_olive import limb
from garden_tropical import assembly

CENTER = p(-1.6, 0.85)
GOLDEN = 2.39996323


def leafy_spray(mesh, rng, base, axis, length, tint):
    wood = mesh.tones("Oak fissures")
    foliage = mesh.tones("Summer oak")
    up = right(axis)
    out = axis.cross(up)
    end = base + axis * length
    mid = base.lerp(end, 0.53) + up * rng.uniform(-0.135, 0.121) + Z * 0.057
    mesh.tube([base, mid, end], [0.016, 0.011, 0.003], wood[2], 4, caps=False)
    phase = rng.random() * tau
    for j in range(13):
        t = 0.123 + 0.862 * j / 13
        q = sample([base, mid, end], t)
        phase += GOLDEN
        u = up * cos(phase) + out * sin(phase)
        direction = (
            u + Z * rng.uniform(-0.321, 0.481) + axis * rng.uniform(0.34, 1.26)
        ).normalized()
        length = rng.uniform(0.181, 0.363)
        minor = right(direction)
        tilt = rng.uniform(-0.68, 0.64)
        wide = (
            (minor * cos(tilt) + direction.cross(minor) * sin(tilt))
            * length
            * rng.uniform(0.214, 0.349)
        )
        color = max(0, min(7, tint + rng.choice((-1, 0, 0, 0, 1, 1))))
        mesh.leaf(
            q,
            direction * length,
            wide,
            Z * length * 0.111,
            foliage[color],
            foliage[min(7, color + 1)],
        )


def canopy(mesh, rng, base, axis, scale, hue):
    wood = mesh.tones("Oak fissures")
    for j in range(6):
        a = j * GOLDEN + rng.uniform(-0.54, 0.48)
        v = radial(a)
        end = base + scale * (
            v * rng.uniform(0.53, 1.19) + axis * 0.444 + Z * rng.uniform(-0.191, 0.872)
        )
        line = curve(base, base + axis * 0.42, end - v * 0.272 - Z * 0.224, end, 4)
        mesh.tube(
            line, [0.046, 0.038, 0.028, 0.021, 0.011], wood[rng.randrange(1, 4)], 5
        )
        for k in range(7):
            q = sample(line, 0.266 + k * 0.116)
            d = (
                v * 0.371
                + radial(a + GOLDEN * k) * 0.733
                + Z * rng.uniform(-0.636, 0.866)
            ).normalized()
            leafy_spray(
                mesh,
                rng,
                q,
                d,
                scale * rng.uniform(0.473, 0.841),
                hue + rng.choice((-1, 0, 0, 1)),
            )


def oak(swatches):
    rng = Random(3682)
    mesh = Mesh(swatches)
    base = CENTER + Z * 0.31
    stem = [
        base + p(*coords)
        for coords in (
            (0, 0, -0.183),
            (0.072, 0.01, 0.223),
            (0.166, -0.05, 0.453),
            (0.358, -0.094, 0.817),
            (0.473, -0.093, 1.106),
            (0.463, -0.054, 1.478),
            (0.579, -0.071, 1.736),
            (0.753, 0.118, 2.1),
            (1.046, 0.148, 2.539),
            (1.259, 0.096, 2.797),
            (1.355, 0.162, 3.126),
            (1.637, 0.169, 3.498),
            (1.875, 0.13, 3.832),
            (1.967, 0.107, 4.27),
            (1.891, 0.139, 4.617),
        )
    ]
    limb(
        mesh,
        rng,
        stem,
        [
            1.103,
            0.916,
            0.792,
            0.719,
            0.681,
            0.666,
            0.654,
            0.614,
            0.641,
            0.557,
            0.494,
            0.416,
            0.37,
            0.295,
            0.212,
        ],
        32,
        0.19,
        1.374,
    )
    for i in range(11):
        u = radial(i * GOLDEN)
        side = Z.cross(u) * rng.uniform(-0.479, 0.511)
        end = base + u * rng.uniform(1.758, 2.719) - Z * 0.117 + side * 0.517
        root = curve(
            stem[rng.randrange(3, 6)],
            base + u * 0.631 + Z * 0.422 + side,
            end - u * 0.652 + Z * 0.402,
            end,
            8,
        )
        limb(
            mesh,
            rng,
            root,
            [0.349, 0.313, 0.288, 0.261, 0.225, 0.173, 0.147, 0.106, 0.064],
            11,
            0.19,
        )
    arms = (
        (
            7,
            (-1.562, -0.052, 2.729),
            (-3.11, -0.343, 4.564),
            (-5.472, -0.668, 4.587),
            0.392,
        ),
        (
            8,
            (0.082, -1.156, 3.867),
            (-0.661, -2.116, 3.776),
            (-2.217, -3.237, 4.936),
            0.293,
        ),
        (
            8,
            (1.243, 1.418, 3.186),
            (-1.442, 1.593, 4.649),
            (-3.745, 3.18, 5.547),
            0.309,
        ),
        (
            9,
            (3.327, -0.568, 3.369),
            (3.677, -2.569, 4.746),
            (5.273, -2.243, 4.963),
            0.373,
        ),
        (
            10,
            (2.865, 1.721, 3.873),
            (4.618, 0.511, 4.415),
            (5.798, 1.242, 5.076),
            0.342,
        ),
        (11, (0.672, 1.481, 4.791), (1.107, 3.324, 5.527), (0.029, 4.406, 5.86), 0.256),
        (
            11,
            (1.25, -1.743, 4.127),
            (3.286, -2.962, 5.103),
            (2.103, -3.558, 5.873),
            0.236,
        ),
        (
            12,
            (-0.318, 0.779, 4.479),
            (-1.07, -0.413, 6.389),
            (-3.82, 0.182, 6.849),
            0.29,
        ),
        (13, (3.592, 0.429, 5.161), (2.414, 2.15, 6.541), (3.651, 2.86, 6.618), 0.237),
        (
            13,
            (2.385, -0.347, 5.323),
            (0.513, -0.886, 6.01),
            (0.558, -1.429, 7.279),
            0.243,
        ),
        (14, (1.957, 1.371, 5.651), (0.084, 1.541, 6.632), (-0.64, 1.56, 7.448), 0.18),
    )
    for k, (level, a, b, c, r) in enumerate(arms):
        path = curve(stem[level], base + p(*a), base + p(*b), base + p(*c), 12)
        for j in range(1, len(path) - 1):
            path[j] += radial(j * 1.127 + k) * rng.uniform(
                0.079, 0.193
            ) + Z * rng.uniform(-0.106, 0.151)
        limb(
            mesh,
            rng,
            path,
            [r * (1 - 0.847 * i / 12) for i in range(13)],
            17,
            0.146,
            0.792,
        )
        for i in range(5):
            q = sample(path, 0.308 + 0.171 * i)
            d = (path[-1] - q).normalized()
            side = radial(k * GOLDEN + i * 1.472)
            wide = rng.uniform(0.828, 1.455)
            tip = q + d * 0.873 + side * wide + Z * rng.uniform(0.651, 1.61)
            tip.x = max(CENTER.x - 5.256, min(CENTER.x + 6.909, tip.x))
            tip.y = max(CENTER.y - 4.569, min(CENTER.y + 4.523, tip.y))
            tip.z = max(5.147, tip.z)
            sub = curve(
                q, q + d * 0.569 + side * 0.397, tip - side * 0.374 - Z * 0.712, tip, 6
            )
            limb(
                mesh,
                rng,
                sub,
                [0.121, 0.108, 0.086, 0.073, 0.06, 0.044, 0.039],
                8,
                0.122,
            )
            canopy(
                mesh,
                rng,
                tip,
                (tip - sub[3]).normalized(),
                rng.uniform(0.842, 1.223),
                4 if i > 2 else 3,
            )
    # The adjacent mezzanine has an open headroom envelope.
    for i, (x, y, z) in enumerate(mesh.v):
        if z < 7.6 and x < -7.726:
            x = -7.726 + (x + 7.726) * 0.394
        if y > 4.45:
            y = 4.45 + 1.02 * (1 - exp((4.45 - y) / 1.02))
        mesh.v[i] = (x, y, z)
    return mesh


def amphitheater(s):
    s.group = "Oak auditorium"
    s.disc(CENTER + UP * 0.105, 4.89, 0.21, "Loam", 128)
    circle_path = ring(CENTER, 4.913, 144)
    s.band(circle_path, 0.198, 0.381, "Travertine", dz=0.193, loop=True, bevel=0.021)
    s.band(circle_path, 0.091, 0.072, "Mill", dz=0.406, loop=True)
    s.band(circle_path, 0.054, 0.03, "Guide light", dx=0.097, dz=0.253, loop=True)
    s.film(circle_path, 0.422, 1.038, "Station glass", loop=True)
    s.sweep(circle_path, circle(0.024, 8), "Brass", dz=1.052, loop=True, smooth=True)
    for q in circle_path[::6]:
        s.rod(q + UP * 0.351, q + UP * 1.054, 0.021, "Soot", 8)
    for i in range(7):
        a = i * tau / 7 + 0.26
        at = CENTER + radial(a) * 4.429 + UP * 0.278
        target = at - radial(a) * 0.101 + UP * 0.107
        s.rod(at, target, 0.149, "Soot", 14, 0.157)
        s.rod(target, target + UP * 0.017, 0.115, "Rail light", 14)
    # Each tier has its own tread, oak facing, amber reveal and loose cushions.
    for i in range(4):
        radius = 6.538 + i * 0.991
        height = 0.444 * (i + 1)
        low, high = -0.887, 0.733
        path = arc(CENTER, radius, low, high, 68)
        s.band(path, 0.987, height, "Rift oak", dz=height * 0.5, bevel=0.019)
        cap = [
            path[0].lerp(path[1], 0.078),
            *path[1:-1],
            path[-1].lerp(path[-2], 0.078),
        ]
        s.band(cap, 0.978, 0.063, "Honey", dz=height, bevel=0.017)
        s.band(path, 0.039, 0.037, "Guide light", dx=-0.488, dz=height - 0.069)
        for j in range(11):
            a = low + 0.154 * j + 0.013
            b = a + 0.113
            if j in (0, 2, 8, 10) or (i + j) % 6 == 0:
                continue
            cushion = arc(CENTER, radius + 0.108, a, b, 5)
            tone = ("Bottle", "Sage", "Olive")[(i + 2 * j) % 3]
            s.sweep(
                cushion,
                rounded(0.671, 0.128, 0.054, 3),
                tone,
                dz=height + 0.094,
                smooth=True,
            )
            if i == 3 or (i + j) % 4 == 2:
                s.sweep(
                    cushion,
                    rounded(0.169, 0.362, 0.063, 3),
                    tone,
                    dx=0.271,
                    dz=height + 0.254,
                    smooth=True,
                )
    for angle in (-0.956, 0.797):
        for i in range(12):
            q = CENTER + radial(angle) * (6.205 + i * 0.33)
            height = (i + 1) * 0.148
            s.box(
                q + UP * height * 0.5, 0.328, 1.012, height, "Pine", angle, bevel=0.011
            )
            s.box(
                q - radial(angle) * 0.162 + UP * (height - 0.047),
                0.018,
                0.917,
                0.023,
                "Rail light",
                angle,
            )


def islands(swatches):
    swatches.add(
        "Earthenware",
        "stone",
        (
            (0.49, 0.441, 0.362),
            (0.513, 0.471, 0.384),
            (0.287, 0.249, 0.192),
            (0.323, 0.284, 0.227),
        ),
        0.465,
    )
    swatches.add(
        "Planter bronze", "metal", ((0.068, 0.064, 0.053), (0.381, 0.191, 0.069)), 0.37
    )
    swatches.add(
        "Broadleaf",
        "leaf",
        (
            (0.012, 0.029, 0.007),
            (0.023, 0.055, 0.012),
            (0.036, 0.092, 0.019),
            (0.067, 0.141, 0.029),
            (0.107, 0.192, 0.036),
            (0.154, 0.242, 0.043),
            (0.268, 0.357, 0.066),
            (0.357, 0.411, 0.097),
        ),
        0.512,
    )
    sites = {
        "Fig pair": (
            (-32.49, -7.16, 1.06, 0.54),
            (-32.68, 6.1, 0.917, 1.62),
            (32.37, -3.406, 1.063, 2.38),
            (32.29, 10.719, 1.036, -1.7),
            (-9.53, 17.64, 1.075, -0.93),
            (9.691, 17.481, 1.067, 1.329),
        ),
        "Fig": (
            (-20.86, -4.839, 0.881, 0.77),
            (19.837, 0.179, 0.924, 1.59),
            (-15.632, 17.26, 0.889, -0.85),
            (14.738, 14.861, 0.954, 1.643),
            (14.837, -7.536, 1.074, -1.24),
            (-12.422, -9.116, 0.912, -0.311),
        ),
        "Paradise pair": (
            (-31.869, -13.216, 1.021, -1.09),
            (31.634, -12.883, 0.971, 1.329),
            (32.718, 3.514, 0.936, -0.45),
            (-32.654, -0.572, 0.911, 0.448),
            (18.407, -7.979, 1.029, 1.356),
            (-10.918, -7.612, 0.856, -0.29),
        ),
        "Paradise": (
            (-31.758, 13.69, 1.019, 0.13),
            (32.34, -8.742, 0.911, -0.193),
            (-20.854, 4.104, 0.811, 3.141),
            (20.3, 10.406, 0.865, -1.16),
            (-7.664, 14.104, 0.921, 1.52),
            (8.092, 14.594, 0.894, -0.84),
            (13.936, 3.46, 0.931, 0.97),
            (-12.297, 9.814, 1.09, 0.212),
        ),
        "Philodendron": (
            (-13.497, -11.136, 0.859, 1.377),
            (12.614, -10.984, 1.036, -1.24),
            (-12.95, 11.538, 0.769, 2.1),
            (14.936, 10.864, 0.79, 1.17),
        ),
    }
    for index, (style, placements) in enumerate(sites.items()):
        prototype = assembly(swatches, style, index)
        prototype.name = prototype.data.name = "Rail works | " + style
        for k, (x, y, scale, yaw) in enumerate(placements):
            obj = prototype.copy() if k else prototype
            if k:
                bpy.context.collection.objects.link(obj)
            obj.location = p(x, y)
            obj.rotation_euler.z = yaw
            obj.scale = (scale, scale, scale)


def build(s):
    swatches = Swatches().garden()
    bark = (
        (0.036, 0.022, 0.011),
        (0.066, 0.041, 0.019),
        (0.111, 0.072, 0.036),
        (0.166, 0.114, 0.061),
        (0.237, 0.162, 0.083),
        (0.30, 0.207, 0.132),
        (0.411, 0.312, 0.192),
    )
    swatches.add("Oak fissures", "bark", bark, 0.887)
    swatches.items["Olive bark"] = swatches.items["Oak fissures"]
    swatches.add(
        "Summer oak",
        "leaf",
        (
            (0.014, 0.028, 0.003),
            (0.031, 0.055, 0.007),
            (0.051, 0.086, 0.012),
            (0.091, 0.133, 0.019),
            (0.144, 0.191, 0.033),
            (0.204, 0.263, 0.052),
            (0.262, 0.312, 0.072),
            (0.346, 0.367, 0.109),
        ),
        0.681,
    )
    oak(swatches).emit("Rail works | Valley oak")
    bed = grove_floor(swatches).emit("Rail works | Woodland bed")
    bed.location = CENTER + p(13 * 0.832, -2 * 0.832, 0.018)
    bed.scale = (0.832, 0.832, 0.958)
    amphitheater(s)
    islands(swatches)
