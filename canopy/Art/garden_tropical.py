"""Freestanding ceramic planters and architectural foliage for the side aisles."""

from __future__ import annotations

from math import cos, pi, sin, tau
from random import Random

import bpy

from garden_mesh import Mesh, Z, curve, p, radial, sample

ANGLE = 2.39996323


def vessel(mesh, rng, foot, r, h, finish):
    ware = mesh.tones("Earthenware")
    metal = mesh.tones("Planter bronze")
    earth = mesh.tones("Duff")
    n = 36
    rings = []
    for z, amount in (
        (0.0, 0.716),
        (0.087, 0.738),
        (0.126, 0.816),
        (0.162, 0.843),
        (0.885, 0.982),
        (0.959, 1.0),
        (1.0, 0.992),
        (1.0, 0.909),
        (0.90, 0.896),
    ):
        rings.append(
            [foot + Z * (h * z) + radial(tau * k / n) * r * amount for k in range(n)]
        )

    def glaze(i, j):
        if i == 0:
            return metal[0]
        if i == 1:
            return metal[1]
        if i == 3 and j % 4 == 1:
            return ware[finish + 1]
        return ware[finish]

    mesh.loft(rings, glaze, smooth=True, caps=False)
    mesh.tube(
        [foot + Z * (0.879 * h), foot + Z * (0.919 * h)],
        [0.902 * r, 0.909 * r],
        earth[1],
        n,
    )
    soil = foot + Z * (0.919 * h)
    pebble = mesh.tones("Fieldstone")
    for j in range(24):
        q = soil + radial(j * ANGLE) * r * rng.uniform(0.22, 0.823)
        size = r * rng.uniform(0.039, 0.093)
        mesh.tube(
            [q - Z * 0.007, q + Z * (size * 0.51), q + Z * (size * 0.753)],
            [size, size * 0.688, size * 0.227],
            pebble[rng.randrange(2, 7)],
            6,
        )
    return soil


def blade(mesh, rng, origin, u, reach, rise, width, tone, slots=False):
    """Fold a tapering blade around its midvein and open selected margins."""
    colors = mesh.tones("Broadleaf")
    v = Z.cross(u).normalized()
    sag = reach * rng.uniform(0.325, 0.683)
    side = rng.uniform(-0.272, 0.269) * reach
    endpoint = origin + u * reach + Z * rise + v * side
    line = curve(
        origin,
        origin + u * reach * 0.174 + Z * (sag + max(rise, 0.0) * 0.63),
        origin + u * reach * 0.785 + Z * (sag + rise) + v * side * 0.769,
        endpoint,
        12 if slots else 7,
    )
    n = len(line) - 1
    roll = rng.uniform(-0.551, 0.55)
    start = len(mesh.v)
    for i, point in enumerate(line):
        t = i / n
        lateral = v * cos(roll + t * 0.26) + Z * sin(roll + t * 0.26)
        w = width * (0.033 + sin(pi * t) ** 0.63) * (1.163 - t * 0.298)
        a = 0.221 if slots and i in (3, 6, 9) else 1.0
        b = 0.297 if slots and i in (4, 7, 10) else 1.0
        left = point - lateral * w * a - Z * w * 0.224 + u * w * 0.16
        right = point + lateral * w * b - Z * w * 0.204 + u * w * 0.16
        mesh.push((left, point, right))
    for j in range(n):
        i = start + 3 * j
        mesh.face((i, i + 3, i + 4, i + 1), colors[tone], True)
        mesh.face((i + 1, i + 4, i + 5, i + 2), colors[min(7, tone + 1)], True)
    if reach > 0.31:
        mesh.tube(
            [v + Z * 0.003 for v in line[::2]],
            [0.006 * (1 - j / (n + 1)) + 0.0015 for j in range(0, n + 1, 2)],
            colors[min(7, tone + 2)],
            3,
            caps=False,
        )


def fan(mesh, rng, q, size, split=False):
    colors = mesh.tones("Broadleaf")
    for i in range(13 if not split else 10):
        u = radial(i * ANGLE + rng.uniform(-0.134, 0.183))
        v = Z.cross(u)
        t = (i + 1) / 13
        length = size * (0.257 + 0.978 * t) * rng.uniform(0.816, 1.173)
        d = size * (0.344 - 0.245 * t)
        foot = q + v * size * rng.uniform(-0.082, 0.083)
        joint = q + u * d + Z * length + v * size * rng.uniform(-0.073, 0.081)
        line = curve(
            foot,
            foot + Z * length * 0.472,
            joint - u * d * 0.123 - Z * length * 0.368,
            joint,
            5,
        )
        mesh.tube(line, [size * (0.0181 - 0.0017 * k) for k in range(6)], colors[3], 5)
        reach = size * (0.512 - 0.229 * t) * rng.uniform(0.861, 1.279)
        rise = size * (-0.275 + 0.941 * t) * rng.uniform(0.712, 1.171)
        blade(
            mesh,
            rng,
            joint,
            u,
            reach,
            rise,
            size * rng.uniform(0.104, 0.211),
            rng.choice((1, 2, 2, 3, 4)),
            split,
        )
    # A single vertical leaf still uncurling above the older fan.
    q0 = q + Z * size * 1.36
    mesh.tube([q, q0], [0.016 * size, 0.009 * size], colors[5], 5)
    blade(mesh, rng, q0, radial(0.672), size * 0.178, size * 0.591, size * 0.039, 5)


def ficus(mesh, rng, q, size):
    wood = mesh.tones("Olive bark")
    trunk = [
        q,
        q + p(-0.052, 0.063, 0.389) * size,
        q + p(0.036, 0.104, 0.931) * size,
        q + p(0.078, 0.063, 1.27) * size,
        q + p(0.068, -0.079, 1.729) * size,
    ]
    mesh.tube(trunk, [0.061, 0.052, 0.044, 0.033, 0.019], wood[3], 10)
    for i in range(7):
        a = i * ANGLE
        axis = radial(a)
        origin = sample(trunk, 0.316 + 0.095 * i)
        end = q + size * (Z * (1.421 + 0.125 * i) + axis * rng.uniform(0.262, 0.648))
        line = curve(
            origin,
            origin + Z * size * 0.227 + axis * 0.322,
            end - Z * size * 0.426,
            end,
            5,
        )
        mesh.tube(line, [0.031, 0.026, 0.022, 0.017, 0.011, 0.006], wood[3], 6)
        for j in range(3):
            start = sample(line, 0.449 + j * 0.237)
            tangent = radial(a + (j - 1) * 1.13)
            tip = (
                start
                + (tangent * rng.uniform(0.148, 0.334) + Z * rng.uniform(0.144, 0.349))
                * size
            )
            twig = [start, start.lerp(tip, 0.42) + axis * 0.026, tip]
            mesh.tube(twig, [0.012, 0.009, 0.004], wood[2], 4)
            for k in range(8):
                leaf = radial(a + ANGLE * k + j)
                base = sample(twig, (k + 0.49) / 8)
                reach = size * rng.uniform(0.143, 0.271)
                blade(
                    mesh,
                    rng,
                    base,
                    leaf,
                    reach,
                    size * rng.uniform(-0.105, 0.126),
                    reach * rng.uniform(0.326, 0.552),
                    rng.choice((1, 1, 2, 2, 2, 3, 4)),
                )
    for i in range(16):
        u = radial(i * ANGLE)
        blade(mesh, rng, q + u * 0.099, u, 0.233, 0.123, 0.062, rng.randrange(1, 6))


def assembly(swatches, style, index):
    mesh = Mesh(swatches)
    rng = Random(index * 193 + 71)
    tree = style.startswith("Fig")
    foot = vessel(mesh, rng, p(), 0.42, 0.679, index % 2 * 2)
    if tree:
        ficus(mesh, rng, foot, 1.253)
    else:
        fan(mesh, rng, foot, 1.289, style == "Philodendron")
    if style.endswith("pair"):
        q = vessel(mesh, rng, p(0.625, -0.347), 0.258, 0.393, 2)
        fan(mesh, rng, q, 0.617, True)
    return mesh.emit("Garden | " + style)


def planters(swatches):
    swatches.add(
        "Earthenware",
        "stone",
        (
            (0.689, 0.587, 0.476),
            (0.721, 0.623, 0.514),
            (0.362, 0.329, 0.261),
            (0.398, 0.365, 0.294),
        ),
        0.44,
    )
    swatches.add(
        "Planter bronze", "metal", ((0.081, 0.058, 0.032), (0.469, 0.269, 0.094)), 0.33
    )
    for material in swatches.items["Planter bronze"]:
        material.metallic = 0.67
        material.node_tree.nodes["Principled BSDF"].inputs[
            "Metallic"
        ].default_value = 0.67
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
    # Each placement shares one of five reusable meshes. Leave the approaches to
    # desks, production equipment, stair landings and all five sliding doors open.
    sites = {
        "Fig pair": (
            (-32.49, -7.16, 1.12, 0.54),
            (-32.68, 6.1, 0.917, 1.62),
            (32.37, -3.406, 1.063, 2.38),
            (32.29, 10.719, 1.036, -1.7),
            (-10.37, 18.653, 1.019, -0.92),
            (11.07, 18.36, 1.033, 1.37),
        ),
        "Fig": (
            (-20.59, -4.839, 0.943, 0.77),
            (19.837, 0.179, 0.924, 1.59),
            (-17.04, 17.26, 1.014, -0.851),
            (24.32, 16.09, 0.807, -2.613),
            (3.712, 3.713, 0.921, 2.77),
            (-4.085, 1.3, 0.904, -1.049),
            (4.11, -3.231, 1.03, -0.577),
            (-6.919, -10.709, 0.957, -0.412),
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
            (-20.492, 4.104, 0.856, 3.141),
            (20.3, 10.406, 0.865, -1.16),
            (-7.664, 14.104, 0.921, 1.52),
            (8.092, 14.594, 0.894, -0.84),
        ),
        "Philodendron": (
            (2.816, -3.252, 0.861, -1.581),
            (-4.343, -3.01, 0.863, 1.321),
            (-12.95, 11.538, 0.769, 2.1),
            (14.936, 10.864, 0.79, 1.17),
        ),
    }
    for index, (style, placements) in enumerate(sites.items()):
        prototype = assembly(swatches, style, index)
        for k, (x, y, scale, yaw) in enumerate(placements):
            obj = prototype.copy() if k else prototype
            if k:
                bpy.context.collection.objects.link(obj)
            obj.location = p(x, y)
            obj.rotation_euler.z = yaw
            obj.scale = (scale, scale, scale)
