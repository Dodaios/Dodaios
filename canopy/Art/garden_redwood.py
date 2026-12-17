"""Coast redwoods with fluted boles, buttress roots and alternating foliage sprays."""

from __future__ import annotations

from math import cos, exp, pi, sin, sqrt, tau
from random import Random

from garden_mesh import Mesh, Z, curve, flakes, p, radial, sample

GOLDEN_ANGLE = 2.39996323


def trunk(mesh, rng, centerline, height, radius, compact):
    bark = mesh.tones("Redwood bark")
    n = 32 if compact else 88
    flutes = [rng.uniform(-0.041, 0.056) for _ in range(n)]
    tone = [rng.choice((1, 2, 2, 3, 3, 3, 4, 4, 5)) for _ in range(n)]
    phase = rng.uniform(0, tau)
    roots = [phase + i * tau / 8 + rng.uniform(-0.168, 0.168) for i in range(8)]
    levels = [0, 0.18, 0.47, 0.86, 1.35, 2.01]
    steps = 16 if compact else 43
    levels.extend(
        2.01 + (height - 2.01) * (i / steps) ** 1.27 for i in range(1, steps + 1)
    )

    def width(z):
        return radius * (max(0.0, 1 - z / height) ** 0.663) + 0.010

    rings = []
    for k, z in enumerate(levels):
        q = centerline(z)
        ring = []
        for i in range(n):
            angle = (
                tau * i / n
                + 0.029 * sin(0.331 * z + i * 0.049)
                + 0.011 * sin(z * 1.77 + i)
            )
            # Root flares extend upward in long raised ribs, gradually disappearing.
            root = max(max(0.0, cos(angle - g)) ** 42 for g in roots)
            buttress = (0.24 + root * 0.89) * exp(-z / max(0.49, radius * 1.42))
            f = (
                flutes[i]
                + 0.032 * sin(angle * 11 + z * 0.44)
                + 0.019 * sin(angle * 7 - z * 0.703)
            )
            raised = 0.052 if i % 3 == 1 else -0.083 if i % 3 == 0 else 0.015
            amount = width(z) * (1 + buttress + f + raised)
            if z >= height - 0.00001:
                angle = tau * i / n
                amount = 0.022
            stagger = 0.0
            if not compact and k > 0 and k < len(levels) - 1:
                stagger = (
                    0.28
                    * min(z - levels[k - 1], levels[k + 1] - z)
                    * sin(i * 1.94 + 0.72 * k)
                )
            ring.append(q + radial(angle) * amount + Z * stagger)
        rings.append(ring)

    def stripes(i, j):
        t = tone[j]
        if j % 3 == 0:
            t = max(0, t - 2)
        elif j % 3 == 1:
            t = min(6, t + 1)
        if i < 2 + round(0.96 * cos(j * 0.744)):
            t = max(0, t - 1)
        return bark[max(0, min(6, t + rng.choice((0, 0, 0, 0, 0, 1, -1))))]

    mesh.loft(rings, stripes, smooth=not compact)
    if not compact:
        flakes(mesh, Random(round(height * 755)), rings[:26], bark, radius * 0.017, 2)
        # Split outer plates cast real side shadows in grazing light.
        for j in range(1, n, 3):
            lower = rng.choice((0, 1, 2, 5))
            while lower < len(levels) - 5:
                upper = min(len(levels) - 2, lower + rng.randint(3, 10))
                start = len(mesh.v)
                for k in range(lower, upper + 1):
                    q = rings[k][j]
                    outward = (q - centerline(levels[k])).normalized()
                    side = Z.cross(outward)
                    u = (k - lower) / (upper - lower)
                    scale = width(levels[k]) * (0.009 + 0.046 * sin(pi * u))
                    q = q + outward * (scale * 0.291)
                    mesh.push(
                        (
                            q - side * scale - outward * scale * 0.9,
                            q + outward * scale * 0.36,
                            q + side * scale - outward * scale * 0.83,
                        )
                    )
                for i in range(upper - lower):
                    a = start + 3 * i
                    mesh.face((a, a + 1, a + 4, a + 3), bark[max(1, tone[j] - 2)], True)
                    mesh.face((a + 1, a + 2, a + 5, a + 4), bark[tone[j]], True)
                lower = upper + rng.randint(1, 3)
    # Anchor the root fan within the planting bed.
    for a in roots:
        u = radial(a)
        v = Z.cross(u) * rng.uniform(-0.42, 0.42)
        foot = centerline(0)
        reach = radius * rng.uniform(2.23, 3.04)
        if not compact:
            delta = foot - p(-13, 2, foot.z)
            if delta.length < 5.63:
                dot = delta.dot(u)
                limit = sqrt(5.63**2 - delta.length_squared + dot**2) - dot
                reach = min(reach, limit)
        start = foot + u * radius * 0.75 + Z * (radius * rng.uniform(1.38, 1.93))
        end = foot + u * reach + v * 0.49 - Z * 0.087
        root = curve(
            start,
            foot + u * radius * 1.14 + Z * radius * 0.44 + v * 0.14,
            foot + u * reach * 0.82 + Z * 0.193 + v,
            end,
            6,
        )
        sizes = [radius * q for q in (0.235, 0.301, 0.348, 0.318, 0.24, 0.159, 0.059)]
        mesh.tube(
            root,
            sizes,
            lambda i, j: bark[(1, 2, 3, 4, 3, 2, 1, 2)[j]],
            n=5 if compact else 8,
        )
        if not compact:
            side = Z.cross(u) * rng.uniform(-0.62, 0.62)
            spur = [
                root[3],
                root[4] + side * 0.5,
                root[5] + side,
                root[6] + side * 0.93,
            ]
            mesh.tube(
                spur, [radius * r for r in (0.135, 0.117, 0.086, 0.029)], bark[2], 5
            )
    return width


def spray(mesh, rng, base, direction, span, tone, compact):
    green = mesh.tones("Redwood sprays")
    span = (
        min(2.117, max(0.572, span * 1.418))
        if compact
        else min(1.678, max(0.472, span * 1.137))
    )
    axis = direction.normalized()
    lateral = Z.cross(axis).normalized()
    lit = axis.cross(lateral)
    droop = rng.uniform(-0.337, 0.302)
    end = base + axis * span + Z * droop * span
    middle = (base + end) * 0.5 - Z * span * 0.10
    mesh.tube(
        [base, middle, end],
        [0.016 * span, 0.011 * span, 0.004 * span],
        green[max(0, tone - 1)],
        3,
        caps=False,
    )
    n = 4 if compact else rng.randint(6, 9)
    # The long, flattened side shoots alternate on either side of the twig.
    for k in range(n):
        t = 0.073 + 0.81 * (k + 0.3) / n
        origin = (
            base.lerp(middle, t * 2) if t < 0.5 else middle.lerp(end, (t - 0.5) * 2)
        )
        w = span * (0.233 + 0.211 * sin(pi * t)) * (1.17 - 0.42 * t)
        for side in (-1, 1):
            d = (
                axis * (0.39 + 0.623 * t)
                + lateral * side
                + lit * rng.uniform(-0.89, 0.81)
            ).normalized()
            blade = d * w * rng.uniform(0.813, 1.293)
            across = Z.cross(d).normalized() * w * (0.382 if compact else 0.189)
            across += lit * (0.137 * w * side)
            shade = max(0, min(6, tone + rng.choice((0, 0, 0, 0, 1, -1))))
            bright = min(6, shade + (1 if rng.random() < 0.30 else 0))
            mesh.leaf(
                origin + axis * side * span * 0.012,
                blade,
                across,
                lit * w * 0.169,
                green[shade],
                green[bright],
            )
    mesh.leaf(
        end - axis * span * 0.19,
        axis * span * 0.573,
        lateral * span * 0.115,
        Z * span * 0.058,
        green[min(6, tone + 1)],
    )


def bough(mesh, rng, start, angle, length, weight, shade, compact, sapling):
    bark = mesh.tones("Redwood bark")
    u = radial(angle)
    v = Z.cross(u)
    sag = rng.uniform(0.056, 0.196)
    sweep = rng.uniform(-0.31, 0.31)
    aim = rng.uniform(0.028, 0.222)
    end = start + (u + v * sweep + Z * aim) * length
    mid1 = start + length * (u * 0.32 - v * sweep * 0.21 + Z * 0.036)
    mid2 = start + length * (u * 0.77 + v * sweep * 0.51 - Z * sag)
    line = curve(start, mid1, mid2, end, 5)
    mesh.tube(
        line,
        [weight * r for r in (1, 0.82, 0.59, 0.395, 0.213, 0.071)],
        bark[2],
        5 if compact else 7,
    )
    count = 9 if compact else rng.randint(12, 18)
    if sapling:
        count = 9
    for i in range(count):
        side = 1 if i % 2 else -1
        t = 0.201 + 0.774 * (i + rng.uniform(-0.216, 0.216)) / count
        base = sample(line, t)
        share = sin(pi * t) ** 0.68
        span = max(0.217, length * (0.119 + 0.226 * share) * rng.uniform(0.76, 1.23))
        shoot = (
            v * side * rng.uniform(0.76, 1.14)
            + u * (0.24 + 0.824 * t)
            + Z * rng.uniform(-0.36, 0.51)
        )
        tone = max(0, min(5, shade + rng.choice((-1, 0, 0, 0, 1))))
        spray(mesh, rng, base, shoot, span, tone, compact)
        if not compact and i % 3 == 1:
            angle = shoot.normalized() + u * 0.38 + Z * rng.uniform(0.55, 1.16)
            spray(mesh, rng, base, angle, span * 0.811, min(5, tone + 1), False)
    spray(
        mesh,
        rng,
        sample(line, 0.863),
        u + v * sweep + Z * 0.489,
        length * 0.293,
        min(5, shade + 1),
        compact,
    )


def redwood(swatches, base, height, radius, spread, seed, compact=False, sapling=False):
    rng = Random(seed)
    mesh = Mesh(swatches)
    bark = mesh.tones("Redwood bark")
    phase = rng.uniform(0, tau)
    drift = radial(phase) * height * (0.008 if compact else 0.016)

    def centerline(z):
        u = z / height
        return (
            base
            + Z * z
            + drift * u
            + p(
                (sin(z * 0.42 + phase) - sin(phase)) * 0.048 + sin(z * 0.147) * 0.133,
                (cos(z * 0.34 + phase) - cos(phase)) * 0.062 + 0.056 * sin(z * 0.49),
            )
        )

    width = trunk(mesh, rng, centerline, height, radius, compact)
    # Old snapped boughs, below the living crown.
    for i in range(7 if compact else 17):
        z = height * rng.uniform(0.079, 0.423)
        u = radial(phase + i * GOLDEN_ANGLE)
        q = centerline(z) + u * width(z) * 0.69
        v = Z.cross(u)
        length = radius * rng.uniform(0.59, 1.58)
        line = [
            q,
            q + u * length * 0.45 + Z * length * 0.276,
            q
            + (u + v * rng.uniform(-0.31, 0.32) + Z * rng.uniform(0.16, 0.76)) * length,
        ]
        r = radius * rng.uniform(0.071, 0.159)
        mesh.tube(line, [r, r * 0.771, r * 0.49], bark[2], 5)
        if not compact and radius > 0.25:
            # Torn side splinter and exposed heart at a former attachment.
            end = line[-1]
            axis = (end - line[-2]).normalized()
            mesh.tube(
                [end - axis * 0.024, end + axis * 0.003],
                [r * 0.452, r * 0.39],
                bark[4],
                7,
            )
            if i % 2 == 0:
                t = line[1].lerp(end, 0.386)
                mesh.tube(
                    [
                        t,
                        t + v * r * 0.821 + Z * r * 1.42,
                        t + v * r * 0.89 + Z * r * 2.83,
                    ],
                    [r * 0.37, r * 0.231, r * 0.118],
                    bark[1],
                    5,
                )
    count = 41 if compact else 26 if sapling else 40
    bottom = 0.205 if sapling else 0.247 if compact else 0.595 if base.x < -15 else 0.49
    for i in range(count):
        f = (i + rng.uniform(0.032, 0.933)) / count
        z = height * (bottom + (0.986 - bottom) * f)
        a = phase + GOLDEN_ANGLE * i + rng.uniform(-0.368, 0.33)
        length = spread * rng.uniform(0.706, 1.13) * (0.166 + 0.895 * (1 - f**1.373))
        if i < 4:
            length *= 0.642 + i * 0.066
        if not compact and not sapling:
            # Keep the separate work areas and the library wordmark legible.
            x = centerline(z).x
            length = min(
                length, (x + 20.1 if cos(a) < 0 else -6.63 - x) / max(0.76, abs(cos(a)))
            )
        if not compact and not sapling:
            if cos(a) < -0.3 and base.x < -15:
                length *= 0.714
            if f < 0.32:
                length *= 0.726 + f * 0.737
        at = centerline(z) + radial(a) * width(z) * 0.712
        tone = min(5, rng.choice((1, 2, 2, 2, 3, 3, 4)) + int(f > 0.73))
        bough(
            mesh,
            rng,
            at,
            a,
            length,
            max(0.019, width(z) * 0.166),
            tone,
            compact,
            sapling,
        )
    if not compact and not sapling:
        for i in range(4):
            a = phase + i * GOLDEN_ANGLE
            z = height * (0.237 + i * 0.051)
            at = centerline(z) + radial(a) * width(z) * 0.677
            bough(mesh, rng, at, a, rng.uniform(0.813, 1.61), 0.051, 2, False, True)
    return mesh
