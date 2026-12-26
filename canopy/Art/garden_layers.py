"""Trailing library plants, spindle-hung baskets and a planted threshold."""

from __future__ import annotations

from math import pi, sin
from random import Random

import bpy

import garden_atelier
from campus_geom import offset_path
from campus_shell import survey
from garden_mesh import Mesh, Z, curve, p, radial, sample

ANGLE = 2.39996323


def repeat(obj, placements):
    for i, (q, yaw, scale) in enumerate(placements):
        plant = obj if not i else obj.copy()
        if i:
            bpy.context.collection.objects.link(plant)
        plant.location = q
        plant.rotation_euler.z = yaw
        plant.scale = (scale, scale, scale)


def trailing(mesh, rng, center, r=0.215, h=0.291, sideways=False):
    ware = mesh.tones("Earthenware")
    brass = mesh.tones("Planter bronze")
    leaf = mesh.tones("Broadleaf")
    earth = mesh.tones("Duff")
    mesh.tube(
        [center + Z * z for z in (0, 0.056, h - 0.026, h)],
        [r * 0.695, r * 0.801, r, r * 0.936],
        ware[0],
        14,
    )
    mesh.tube(
        [center + Z * (h - 0.059), center + Z * (h - 0.032)],
        [r, r * 1.012],
        brass[1],
        14,
    )
    mesh.tube(
        [center + Z * (h - 0.009), center + Z * (h + 0.006)],
        [r * 0.89, r * 0.89],
        earth[1],
        14,
    )
    for k in range(10):
        theta = -pi / 2 + rng.uniform(-0.476, 0.476) if not sideways else ANGLE * k
        aim = radial(theta)
        root = center + Z * h + aim * rng.uniform(0.016, 0.117)
        width = 0.588 if not sideways else 0.371
        drop = rng.uniform(0.34, 1.219)
        q = center + Z * (h - drop) + aim * width
        line = curve(root, root + Z * 0.418 + aim * 0.593, q + Z * (drop * 0.773), q, 8)
        mesh.tube(
            line, [0.009 * (1 - j / 12) for j in range(9)], leaf[3], 3, caps=False
        )
        for i in range(11):
            a = ANGLE * i + k * 0.633
            origin = sample(line, 0.069 + i * 0.089)
            d = radial(a)
            extent = rng.uniform(0.109, 0.192)
            blade = (d + Z * (0.82 - i * 0.139)) * extent
            u = Z.cross(d) * extent * 0.437
            hue = rng.randrange(1, 6)
            mesh.leaf(origin, blade, u, Z * extent * 0.257, leaf[hue], leaf[hue + 1])


def trough(mesh):
    rng = Random(471)
    oak = mesh.tones("Redwood bark")
    brass = mesh.tones("Planter bronze")
    leaf = mesh.tones("Broadleaf")
    soil = mesh.tones("Duff")

    def slab(z0, z1, a, b, m):
        corners = (p(-a, -b), p(a, -b), p(a, b), p(-a, b))
        mesh.loft([[q + Z * z for q in corners] for z in (z0, z1)], m, smooth=False)

    slab(0, 0.067, 1.177, 0.128, brass[0])
    slab(0.067, 0.37, 1.248, 0.196, oak[5])
    slab(0.37, 0.398, 1.256, 0.203, brass[1])
    slab(0.398, 0.409, 1.229, 0.177, soil[1])
    for i in range(11):
        q = p((i - 5) * 0.216, rng.uniform(-0.067, 0.067), 0.396)
        size = rng.uniform(0.192, 0.442)
        for j in range(14):
            angle = ANGLE * j
            extent = rng.uniform(0.112, 0.177)
            origin = q + Z * rng.uniform(0.001, 0.043)
            span = radial(angle) * extent + Z * size * rng.uniform(0.236, 1.173)
            cross = Z.cross(radial(angle)) * 0.049
            hue = rng.randrange(1, 6)
            mesh.leaf(origin, span, cross, Z * 0.063, leaf[hue], leaf[hue + 1])


def build(swatches):
    garden_atelier.build(swatches)
    mesh = Mesh(swatches)
    trailing(mesh, Random(682), p())
    repeat(
        mesh.emit("Extensions | Trailing plants"),
        [(p(x, 20.139, 3.855), 0, 1.0) for x in (-4.65, -1.55, 1.55, 4.65)]
        + [
            (p(-14.942, 19.914, 1.735), 0, 0.821),
            (p(-12.359, 19.914, 1.735), 0, 0.768),
            (p(-32.789, -2.698, 0.705), pi / 2, 0.648),
            (p(-32.777, 8.439, 0.704), pi / 2, 0.673),
            (p(32.693, 1.643, 0.706), -pi / 2, 0.668),
        ],
    )

    # Work with the real surveyed eave line so the metal hangers land in the joists.
    path, bents = survey()
    rights = [a - b for a, b in zip(offset_path(path, 1.0), path)]

    baskets = Mesh(swatches)
    bronze = baskets.tones("Planter bronze")
    rng = Random(63)
    for bent in (5, 6, 7, 19, 20, 21):
        step = 1 if bent < 10 else -1
        i = bents[bent] + step
        v = path[i]
        d = max(0.56, min(4.0, (v.z - 1.6) * 0.41))
        n = abs(bents[bent + step] - bents[bent])
        anchor = 0.508 if bent in (5, 21) else 2.181 - 0.44 * sin(pi / n)
        top = v + rights[i] * (d - 0.35) - Z * anchor
        q = p(top.x, top.y, 3.963 if v.z > 7.5 else 3.617)
        trailing(baskets, rng, q, 0.269, 0.367, True)
        knot = q + Z * 0.983
        for sign in (-1, 1):
            baskets.tube(
                [q + p(0, 0.253 * sign, 0.293), knot], [0.009, 0.008], bronze[1], 4
            )
        baskets.tube([knot, top], [0.011, 0.011], bronze[0], 5)
    baskets.emit("Extensions | Skylight baskets")

    mesh = Mesh(swatches)
    trough(mesh)
    repeat(
        mesh.emit("Extensions | Narrow planter"),
        [
            (p(sign * x, -22.844), 0, 1.0)
            for sign in (-1, 1)
            for x in (8.881, 19.799, 27.792)
        ]
        + [
            (p(-4.178, -11.528), -0.032, 1.061),
            (p(6.411, -10.984), 0, 0.946),
            (p(-20.614, -8.182), 1.217, 0.934),
            (p(20.116, -7.746), -1.182, 0.884),
            (p(-33.636, -15.253), 1.557, 1.212),
            (p(33.554, -15.376), 1.597, 1.16),
            (p(-14.329, 13.242), 0.064, 1.132),
            (p(12.642, 14.517), -0.541, 0.952),
        ],
    )
