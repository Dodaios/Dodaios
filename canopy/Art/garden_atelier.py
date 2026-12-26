"""Mid-canopy planting for the timber hall and its window reveals."""

from __future__ import annotations

from math import atan2, cos, pi, sin, tau
from random import Random

import bpy

from campus_shell import survey
from garden_mesh import Mesh, X, Y, Z, curve, p, radial, sample

ANGLE = 2.39996323


def instance(mesh, name, layout):
    """Reuse the actual geometry, varying aspect, orientation and mature height."""
    prototype = mesh.emit("Atelier | " + name)
    for i, (at, yaw, width, height) in enumerate(layout):
        plant = prototype.copy() if i else prototype
        if i:
            bpy.context.collection.objects.link(plant)
        plant.location = at
        plant.rotation_euler.z = yaw
        plant.scale = (width, width, height)


def lathe(mesh, profile, n, mat):
    rings = [
        [p(r * cos(tau * i / n), r * sin(tau * i / n), z) for i in range(n)]
        for z, r in profile
    ]
    mesh.loft(rings, mat, smooth=True)


def ceramic(mesh, rng, tone):
    clay = mesh.tones("Slipware")
    copper = mesh.tones("Planter bronze")
    earth = mesh.tones("Duff")
    rock = mesh.tones("Fieldstone")
    lathe(mesh, ((0, 0.215), (0.016, 0.229), (0.052, 0.227)), 18, copper[0])
    profile = (
        (0.045, 0.216),
        (0.081, 0.261),
        (0.242, 0.333),
        (0.364, 0.346),
        (0.521, 0.307),
        (0.556, 0.315),
        (0.576, 0.296),
        (0.576, 0.261),
        (0.526, 0.254),
    )
    lathe(mesh, profile, 18, clay[tone])
    lathe(mesh, ((0.498, 0.307), (0.511, 0.315), (0.52, 0.31)), 24, copper[1])
    lathe(mesh, ((0.528, 0.256), (0.542, 0.255)), 18, earth[1])
    for i in range(7):
        at = radial(ANGLE * i) * rng.uniform(0.126, 0.229) + Z * 0.541
        extent = rng.uniform(0.012, 0.029)
        mesh.tube(
            [at - Z * 0.004, at + Z * extent * 0.434, at + Z * extent * 0.741],
            [extent, extent * 0.856, extent * 0.367],
            rock[rng.randrange(1, 6)],
            4,
        )
    return Z * 0.535


def rosette(mesh, rng, q, size, scheme):
    for i in range(9):
        u = radial(i * ANGLE)
        side = Z.cross(u)
        t = i / 9.0
        foot = q + u * 0.026
        end = foot + (u * (0.29 - 0.137 * t) + Z * (0.064 + 0.316 * t)) * size
        hinge = foot.lerp(end, 0.544) + Z * (0.115 - 0.043 * t) * size
        across = side * rng.uniform(0.035, 0.076) * size
        high = hinge + Z * 0.018 * size
        base = mesh.push((foot, hinge - across, high, hinge + across, end))
        h = rng.randrange(1, len(scheme) - 2)
        mesh.face((base, base + 1, base + 2), scheme[h])
        mesh.face((base + 1, base + 4, base + 2), scheme[h])
        mesh.face((base, base + 2, base + 3), scheme[h + 1])
        mesh.face((base + 2, base + 4, base + 3), scheme[h + 1])


def fan(mesh, rng, foot, size):
    palm = mesh.tones("Lime tips")
    bark = mesh.tones("Olive bark")
    for j in range(11):
        angle = ANGLE * j + rng.uniform(-0.179, 0.197)
        u = radial(angle)
        v = Z.cross(u)
        t = j / 11.0
        height = size * (0.855 + 0.584 * t) * rng.uniform(0.861, 1.173)
        reach = size * (0.742 - 0.371 * t) * rng.uniform(0.746, 1.121)
        base = foot + u * rng.uniform(0.012, 0.137)
        shoulder = base + u * reach * 0.162 + Z * height * 0.653
        line = curve(
            shoulder,
            base + u * reach * 0.254 + Z * height * 1.065,
            base + u * reach * 0.817 + Z * height * 1.041,
            base + u * reach + Z * height * (0.484 + 0.551 * t),
            6,
        )
        mesh.tube(
            [base, *line],
            [0.018, 0.012, 0.011, 0.010, 0.009, 0.008, 0.005, 0.002],
            bark[4] if j % 3 == 0 else palm[2],
            4,
            caps=False,
        )
        shade = rng.choice((1, 2, 2, 3, 4))
        for k in range(11):
            a = 0.036 + 0.081 * k
            along = (sample(line, a + 0.034) - sample(line, a - 0.027)).normalized()
            width = size * (0.083 + 0.098 * sin(pi * a)) * (1.269 - a * 0.66)
            for sign in (-1, 1):
                q = sample(line, a + 0.011 * sign)
                axis = (
                    v * sign
                    + along * (0.369 + 0.579 * a)
                    - Z * rng.uniform(0.338, 0.656)
                ).normalized()
                leaf = axis * width * rng.uniform(0.838, 1.221)
                rib = along * 0.107 * width
                mesh.leaf(q, leaf, rib, Z * width * 0.057, palm[shade], palm[shade + 1])
        blade = (line[-1] - line[-2]).normalized() * size * 0.119
        mesh.leaf(line[-2], blade, v * size * 0.014, Z * size * 0.014, palm[shade + 1])


def spray(mesh, rng, q, axis, length, tones, hue):
    base = q
    elbow = q + axis * length * 0.591 + Z * 0.071
    tip = q + axis * length
    mesh.tube([base, elbow, tip], [0.009, 0.006, 0.003], tones[2], 3, caps=False)
    for k in range(7):
        t = 0.133 + 0.132 * k
        u = radial(ANGLE * k + rng.uniform(-0.631, 0.645))
        v = Z.cross(u)
        origin = sample([base, elbow, tip], t)
        d = (u + axis * 0.522 + Z * rng.uniform(-0.69, 0.374)).normalized()
        size = rng.uniform(0.093, 0.209)
        w = size * rng.uniform(0.204, 0.369)
        color = max(0, min(5, hue + rng.choice((-1, 0, 0, 0, 1))))
        mesh.leaf(
            origin, d * size, v * w, Z * size * 0.137, tones[color], tones[color + 1]
        )


def laceleaf(mesh, rng, foot, silver):
    foliage = mesh.tones("Tea olive" if silver else "Lime tips")
    bark = mesh.tones("Olive bark")
    for i in range(3):
        a = ANGLE * i + 0.159
        out = radial(a)
        side = Z.cross(out)
        h = (2.264, 1.641, 1.199)[i]
        end = foot + out * (0.264 + 0.058 * i) + Z * h
        line = curve(
            foot + out * 0.059,
            foot + side * 0.237 + Z * h * 0.446,
            end - out * 0.097 - side * 0.133 - Z * h * 0.29,
            end,
            7,
        )
        mesh.tube(
            line,
            [0.046, 0.043, 0.039, 0.037, 0.033, 0.024, 0.016, 0.009],
            bark[i + 2],
            6,
        )
        for j in range(5):
            angle = ANGLE * j + a
            branch = radial(angle)
            start = sample(line, 0.44 + 0.129 * j)
            delta = branch * rng.uniform(0.199, 0.501) + Z * rng.uniform(0.119, 0.449)
            reach = start + delta
            arm = [start, start.lerp(reach, 0.533) + out * 0.076 - Z * 0.058, reach]
            mesh.tube(arm, [0.021, 0.014, 0.006], bark[3], 4, caps=False)
            tint = rng.randrange(1, 4) + int(j > 2)
            for k in range(3):
                q = sample(arm, 0.465 + k * 0.264)
                aim = (
                    branch
                    + radial(angle + k * 2.35) * 0.861
                    + Z * rng.uniform(-0.344, 0.781)
                ).normalized()
                spray(mesh, rng, q, aim, rng.uniform(0.209, 0.448), foliage, tint)
        spray(mesh, rng, line[-1], (out + Z).normalized(), 0.324, foliage, 4)
    for j in range(3):
        rosette(
            mesh,
            rng,
            foot + radial(ANGLE * j) * 0.143,
            rng.uniform(0.64, 0.871),
            foliage,
        )


def slab(mesh, q, w, d, h, material):
    pts = [q + p(u * w / 2, v * d / 2) for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    mesh.loft([pts, [v + Z * h for v in pts]], material, smooth=False)


def windowbox(mesh, rng, shelf=False):
    metal = mesh.tones("Planter bronze")
    leaf = mesh.tones("Lime tips")
    gray = mesh.tones("Tea olive")
    soil = mesh.tones("Duff")
    clay = mesh.tones("Slipware")
    slab(mesh, p(), 1.434, 0.262, 0.197, clay[2] if shelf else metal[0])
    slab(mesh, Z * 0.188, 1.466, 0.295, 0.042, metal[1])
    slab(mesh, Z * 0.228, 1.413, 0.246, 0.013, soil[1])
    for i in range(8):
        q = p((i - 3.5) * 0.163, rng.uniform(-0.04, 0.046), 0.234)
        scheme = leaf if i % 4 else gray
        size = rng.uniform(0.656, 1.27)
        rosette(mesh, rng, q, size, scheme)
        stem = q + Z * size * (0.279 if shelf else 0.243)
        mesh.tube([q, stem], [0.007, 0.004], scheme[1], 3, caps=False)
        spray(
            mesh,
            rng,
            stem,
            (radial(i * ANGLE) * 0.589 + Z * 0.63).normalized(),
            0.18 * size,
            scheme,
            rng.randrange(2, 5),
        )
        if i in (0, 3, 7):
            c = q + Y * 0.212 - Z * 0.098
            path = curve(q, q + Z * 0.215 + Y * 0.221, c + Y * 0.098 + Z * 0.102, c, 5)
            mesh.tube(path, [0.005] * 6, leaf[2], 3, caps=False)
            for j in range(5):
                origin = sample(path, 0.248 + j * 0.179)
                mesh.leaf(
                    origin,
                    Y * 0.079 + X * 0.041 * (-1) ** j - Z * 0.048,
                    X * 0.034,
                    Z * 0.017,
                    leaf[j + 1],
                )
    # Thin the stems towards the back of the sill without moving the bracket.
    for i, (x, y, z) in enumerate(mesh.v):
        if y < -0.129 and z > 0.23:
            mesh.v[i] = (x, -0.129 + (y + 0.129) * 0.384, z)
    if not shelf:
        # The two saddles engage the dark horizontal sill on the glazing line.
        for x in (-0.493, 0.493):
            slab(mesh, p(x, -0.116, -0.037), 0.059, 0.489, 0.048, metal[0])
            slab(mesh, p(x, -0.285, -0.226), 0.083, 0.062, 0.234, metal[0])
            mesh.tube(
                [p(x, -0.281, -0.18), p(x, 0.066, -0.017)], [0.017, 0.017], metal[1], 6
            )


def windows(swatches):
    path, bents = survey()

    def placement(segment, fraction):
        start, end = bents[segment], bents[segment + 1]
        idx = min(end - 1, start + round((end - start - 1) * fraction))
        a, b = path[idx], path[idx + 1]
        axis = p(b.x - a.x, b.y - a.y).normalized()
        center = p((a.x + b.x) * 0.5, (a.y + b.y) * 0.5, 0.341) + Z.cross(axis) * 0.445
        return center, atan2(axis.y, axis.x), 1.0, 1.0

    mesh = Mesh(swatches)
    windowbox(mesh, Random(329))
    instance(
        mesh,
        "Sill garden",
        [
            placement(k, f)
            for k, f in (
                (0, 0.361),
                (1, 0.264),
                (1, 0.712),
                (2, 0.291),
                (3, 0.52),
                (4, 0.6),
                (5, 0.273),
                (6, 0.583),
                (7, 0.682),
                (8, 0.344),
                (9, 0.666),
                (11, 0.319),
                (16, 0.291),
                (17, 0.719),
                (18, 0.291),
                (19, 0.426),
                (20, 0.4),
                (21, 0.6),
                (22, 1.0),
                (23, 0.673),
                (24, 0.273),
                (25, 0.458),
            )
        ],
    )
    mesh = Mesh(swatches)
    windowbox(mesh, Random(1024), True)
    instance(
        mesh,
        "Coffee herb ledge",
        [
            (p(x, 20.821, 3.6515), pi, 0.978, 0.837)
            for x in (14.982, 16.961, 20.131, 22.128)
        ],
    )


def build(swatches):
    swatches.add(
        "Slipware",
        "stone",
        (
            (0.527, 0.411, 0.297),
            (0.261, 0.166, 0.081),
            (0.193, 0.242, 0.172),
            (0.638, 0.608, 0.489),
        ),
        0.573,
    )
    swatches.add(
        "Lime tips",
        "leaf",
        (
            (0.017, 0.046, 0.006),
            (0.031, 0.079, 0.011),
            (0.059, 0.134, 0.019),
            (0.096, 0.191, 0.026),
            (0.175, 0.261, 0.046),
            (0.247, 0.326, 0.081),
            (0.342, 0.389, 0.136),
        ),
        0.719,
    )
    swatches.add(
        "Tea olive",
        "leaf",
        (
            (0.036, 0.058, 0.022),
            (0.056, 0.102, 0.056),
            (0.084, 0.152, 0.066),
            (0.122, 0.196, 0.091),
            (0.174, 0.235, 0.133),
            (0.249, 0.317, 0.183),
            (0.355, 0.394, 0.232),
        ),
        0.728,
    )
    windows(swatches)
    plans = (
        (
            "Laceleaf",
            412,
            3,
            (
                (-30.347, -6.754, 0.977, 1.013, 1.357),
                (-21.694, 1.042, 0.849, 0.881, -1.27),
                (-30.564, 10.223, 0.876, 1.19, 0.682),
                (29.921, 3.613, 1.016, 1.104, 0.884),
                (21.684, 7.166, 0.831, 0.981, 1.237),
                (8.684, 16.703, 1.0, 1.184, 2.88),
                (-8.626, 16.117, 0.872, 1.011, 0.638),
                (-29.411, -12.493, 0.881, 1.028, 0.116),
            ),
        ),
        (
            "Sweet olive",
            893,
            0,
            (
                (29.579, -8.17, 0.943, 1.037, 1.71),
                (-30.114, -1.193, 0.861, 0.872, -1.968),
                (-21.843, 9.456, 0.938, 1.08, -0.697),
                (21.613, 1.438, 1.0, 1.108, 0.848),
                (5.766, 5.288, 0.88, 0.973, -0.17),
                (-15.829, -10.944, 0.918, 1.102, 0.942),
                (16.337, -11.474, 0.921, 1.156, 0.747),
            ),
        ),
        (
            "Parlor palm",
            703,
            2,
            (
                (-29.953, 6.656, 0.944, 1.206, 1.64),
                (30.62, 10.814, 1.091, 1.337, 2.813),
                (-21.953, -6.078, 1.0, 0.992, 1.504),
                (22.593, -3.93, 0.849, 1.225, -1.205),
                (-7.342, 6.527, 1.068, 1.271, 1.418),
                (5.97, -3.396, 0.827, 1.104, 0.429),
                (-2.711, -10.804, 0.935, 1.033, 0.341),
                (16.84, 14.427, 0.909, 1.115, -1.22),
                (1.441, 3.456, 1.0, 1.117, 2.464),
            ),
        ),
    )
    for name, seed, tone, sites in plans:
        mesh = Mesh(swatches)
        rng = Random(seed)
        root = ceramic(mesh, rng, tone)
        if name == "Parlor palm":
            fan(mesh, rng, root, 1.192)
        else:
            laceleaf(mesh, rng, root, name == "Sweet olive")
        instance(mesh, name, [(p(x, y), angle, w, h) for x, y, w, h, angle in sites])
