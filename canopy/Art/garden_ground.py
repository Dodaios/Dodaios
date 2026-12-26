"""Uneven duff, stone, moss cushions and understory species for the atria."""

from __future__ import annotations

from math import atan2, cos, exp, pi, radians, sin, sqrt, tau
from random import Random

from garden_mesh import Mesh, Z, curve, p, radial, sample

GROVE = p(-13, 2)
SALON = p(12, 1)


def pack(q, center=GROVE):
    """Elevation of the planted mound, meeting the planter soil at its outer edge."""
    x, y = q.x - center.x, q.y - center.y
    r = 5.81 if center == GROVE else 1.53
    u = max(0.0, 1 - (x * x + y * y) / (r * r))
    z = 0.223 + u * (
        0.129
        + 0.036 * sin(x * 2.7 + 0.3 * y)
        + 0.046 * cos(y * 1.7 + x * 0.572)
        + 0.019 * sin(x * 3.13 - 2.67 * y)
        + 0.012 * sin(x * 6.4 + y * 4.25)
    )
    return p(q.x, q.y, z)


def terrain(mesh, rng, center, radius, steps, count):
    moss = mesh.tones("Feather moss")
    soil = mesh.tones("Duff")
    idx = mesh.push([pack(center, center)])
    for i in range(1, steps + 1):
        radius_i = radius * i / steps
        for j in range(count):
            q = center + radial(tau * j / count) * radius_i
            mesh.push([pack(q, center)])
        for j in range(count):
            a = idx + 1 + (i - 1) * count + j
            b = idx + 1 + (i - 1) * count + (j + 1) % count
            t = tau * j / count
            haze = (
                0.52 * sin(t * 7)
                + cos(radius_i * 2.14 + t * 5)
                + 0.46 * cos(radius_i * 4.62 - t * 8)
            )
            color = soil[rng.randrange(2)] if haze < -0.49 else moss[rng.randrange(3)]
            if i == 1:
                mesh.face((idx, a, b), color, True)
            else:
                mesh.face((a - count, a, b, b - count), color, True)


def stone(mesh, rng, q, sx, sy, sz, tone=4, n=12):
    palette = mesh.tones("Fieldstone")
    tilt = radial(rng.uniform(0, tau)) * rng.uniform(0.09, 0.236)
    phase = rng.uniform(0, tau)
    variation = [rng.uniform(-0.088, 0.089) for _ in range(n)]
    points = []
    for r, z in (
        (0.687, -0.296),
        (0.994, 0.013),
        (0.969, 0.282),
        (0.832, 0.621),
        (0.629, 0.829),
        (0.351, 0.958),
    ):
        ring = []
        for i in range(n):
            angle = tau * i / n + phase + z * 0.157
            amt = r * (
                1
                + variation[i]
                + 0.031 * sin(angle * 4 + z)
                + rng.uniform(-0.026, 0.028)
            )
            d = radial(angle) * amt + tilt * z
            dz = (
                z
                + amt * (0.072 * cos(3 * angle + z) + 0.042 * sin(5 * angle + 0.3))
                + d.dot(tilt) * 0.31
            )
            ring.append(q + p(d.x * sx, d.y * sy, dz * sz))
        points.append(ring)

    def shade(i, j):
        return palette[
            max(
                0,
                min(7, tone - (1 if i < 2 else 0) + rng.choice((0, 0, 0, 0, 0, -1, 1))),
            )
        ]

    mesh.loft(points, shade, smooth=n > 11)
    if n >= 12:
        moss = mesh.tones("Feather moss")
        start = rng.randrange(n)

        # The moss follows the local ellipsoid normal. A vertical lift would
        # leave the veneer coplanar with nearly vertical faces at the edge.
        def coated(v):
            d = v - q
            normal = p(d.x / (sx * sx), d.y / (sy * sy), d.z / (sz * sz)).normalized()
            return v + normal * 0.008

        for i in range(start, start + n // 3):
            strip = [coated(layer[i % n]) for layer in points[1:4]]
            line = [coated(layer[(i + 1) % n]) for layer in points[1:4]]
            a = mesh.push([*strip, *line])
            mesh.face((a, a + 3, a + 4, a + 1), moss[rng.randrange(1, 4)], True)
            if i % 3:
                mesh.face((a + 1, a + 4, a + 5, a + 2), moss[rng.randrange(2, 5)], True)


def cushion(mesh, rng, q, sx, sy, h, tone):
    moss = mesh.tones("Feather moss")
    phase = rng.uniform(0, tau)
    n = 10
    outline = [rng.uniform(0.861, 1.18) for _ in range(n)]
    layers = []
    for r, z in ((0.8, -0.4), (1, 0.14), (0.871, 0.545), (0.536, 0.9), (0.174, 0.993)):
        row = []
        for i in range(n):
            theta = tau * i / n + phase
            u = radial(theta) * r * outline[i]
            row.append(q + p(sx * u.x, sy * u.y, h * (z + 0.082 * sin(theta * 3))))
        layers.append(row)

    def shade(i, j):
        level = tone + (i - 2) + rng.choice((-1, 0, 0, 0, 1))
        return moss[max(0, min(7, level))]

    mesh.loft(layers, shade, smooth=True)
    # Minute point clusters break up the silhouette of the raised moss cushions.
    variation = Random(int(12004 * q.x + 17161 * q.y))
    for _ in range(round(527 * sx * sy)):
        j = variation.randrange(n)
        k = variation.choice((1, 2, 2, 3))
        t = variation.random()
        left = layers[k][j].lerp(layers[k + 1][j], t)
        right = layers[k][(j + 1) % n].lerp(layers[k + 1][(j + 1) % n], t)
        root = left.lerp(right, variation.random()) - Z * 0.006
        tilt = radial(variation.uniform(0, tau))
        corner = root + tilt * variation.uniform(0.004, 0.021)
        tip = (root + corner) * 0.5 + Z * variation.uniform(0.017, 0.041)
        a = mesh.push((root, corner, tip))
        mesh.face((a, a + 1, a + 2), moss[min(7, tone + variation.randint(0, 2))])


def fern(mesh, rng, q, size, hero=False):
    colors = mesh.tones("Sword fern")
    n = 13 if hero else 9
    for i in range(n):
        angle = i * 2.39996323 + rng.uniform(-0.344, 0.337)
        u = radial(angle)
        v = Z.cross(u)
        maturity = i / n
        spread = size * (0.944 - 0.716 * maturity) * rng.uniform(0.773, 1.16)
        lift = size * (0.421 + 0.514 * maturity) * rng.uniform(0.704, 1.13)
        end = (
            q
            + u * spread
            + Z * lift * (0.397 + maturity * 0.74)
            + v * rng.uniform(-0.081, 0.089)
        )
        line = curve(
            q,
            q + Z * (lift * 0.845) + u * spread * 0.176,
            q + Z * lift + u * spread * 0.647 + v * 0.097,
            end,
            7,
        )
        hue = rng.randrange(1, 5) + int(maturity > 0.66)
        mesh.tube(
            line,
            [size * (0.0098 - j * 0.00096) for j in range(8)],
            colors[min(7, hue + 2)],
            3,
            caps=False,
        )
        pairs = 13 if hero else 8
        for j in range(pairs):
            t = 0.177 + 0.76 * (j + 0.16) / pairs
            anchor = sample(line, t)
            axis = (sample(line, t + 0.041) - sample(line, t - 0.041)).normalized()
            broad = size * (0.069 + 0.085 * sin(pi * t)) * max(0.417, 1.289 - t * 0.911)
            for sign in (-1, 1):
                leaf = (
                    (axis * (0.262 + 0.43 * t) + v * sign - Z * 0.23).normalized()
                    * broad
                    * rng.uniform(0.813, 1.096)
                )
                across = (axis - v * sign * 0.129) * broad * (0.144 if hero else 0.209)
                if leaf.cross(across).z < 0:
                    across = -across
                tint = min(7, hue + rng.choice((0, 0, 0, 1)) + int(t > 0.758))
                mesh.leaf(
                    anchor + axis * size * 0.007 * sign,
                    leaf,
                    across,
                    Z * broad * 0.107,
                    colors[tint],
                    colors[min(7, tint + 1)],
                )
        mesh.leaf(
            line[-2],
            (line[-1] - line[-2]) * 1.34,
            v * size * 0.026,
            Z * size * 0.011,
            colors[min(7, hue + 2)],
        )


def tuft(mesh, rng, q, size, warm=False):
    colors = mesh.tones("Sedge")
    count = rng.randrange(19, 31)
    for i in range(count):
        u = radial(rng.uniform(0, tau))
        v = Z.cross(u)
        h = size * rng.uniform(0.431, 1.149)
        reach = size * rng.uniform(0.18, 0.811)
        origin = q + u * size * rng.uniform(0.021, 0.162)
        mid1 = origin + Z * h * 0.474 + u * (reach * 0.17)
        mid2 = origin + Z * h * 0.783 + u * (reach * 0.529)
        tip = (
            origin
            + Z * h * rng.uniform(0.563, 1.17)
            + u * reach
            + v * rng.uniform(-0.043, 0.044)
        )
        w = size * rng.uniform(0.012, 0.036)
        twist = (v + u * rng.uniform(-0.78, 0.78)).normalized() * w
        shade = rng.randrange(1, 5) + (2 if warm else 0)
        a = mesh.push(
            (
                origin - v * w,
                origin + v * w,
                mid1 - v * w,
                mid1 + v * w,
                mid2 - twist * 0.634,
                mid2 + twist * 0.634,
                tip,
            )
        )
        mesh.face((a, a + 1, a + 3, a + 2), colors[max(0, shade - 1)])
        mesh.face((a + 2, a + 3, a + 5, a + 4), colors[shade])
        mesh.face((a + 4, a + 5, a + 6), colors[min(7, shade + 1)])


def sorrel(mesh, rng, q, size):
    leaf = mesh.tones("Sword fern")
    for _ in range(13):
        t = rng.uniform(0, tau)
        start = q + radial(t) * rng.uniform(0.021, 0.281) * size
        end = start + Z * size * rng.uniform(0.143, 0.283) + radial(t) * size * 0.087
        mesh.tube([start, end], [0.0042, 0.0027], leaf[1], 3, caps=False)
        hue = rng.randrange(2, 6)
        for j in range(3):
            u = radial(t + j * tau / 3)
            v = Z.cross(u)
            extent = size * rng.uniform(0.056, 0.097)
            a = mesh.push(
                [
                    end,
                    end + extent * (u * 0.627 - v * 0.399 + Z * 0.193),
                    end + extent * (u - v * 0.266 + Z * 0.037),
                    end + extent * (u * 0.812 + Z * 0.119),
                    end + extent * (u + v * 0.266 + Z * 0.044),
                    end + extent * (u * 0.627 + v * 0.399 + Z * 0.183),
                ]
            )
            mesh.face((a, a + 1, a + 2, a + 3), leaf[hue])
            mesh.face((a, a + 3, a + 4, a + 5), leaf[hue + 1])


def shrub(mesh, rng, q, size):
    green = mesh.tones("Sword fern")
    wood = mesh.tones("Redwood bark")
    for k in range(7):
        a = k * 2.39996323
        u = radial(a)
        end = q + (u * rng.uniform(0.127, 0.461) + Z * rng.uniform(0.362, 0.871)) * size
        line = [q, q.lerp(end, 0.416) + Z * 0.043, end]
        mesh.tube(line, [0.011, 0.008, 0.003], wood[2], 4, caps=False)
        hue = rng.randrange(1, 4)
        for j in range(10):
            t = 0.149 + 0.082 * j
            v = radial(a + j * 2.399963)
            start = sample(line, t)
            length = size * rng.uniform(0.118, 0.237)
            d = v * length + Z * length * rng.uniform(-0.165, 0.884)
            wide = Z.cross(v) * length * 0.361
            shade = hue + int(j > 6)
            mesh.leaf(
                start, d, wide, Z * length * 0.136, green[shade], green[shade + 1]
            )


def spire(mesh, rng, q, size):
    colors = mesh.tones("Wildflower")
    leaves = mesh.tones("Sedge")
    for stem in range(4):
        a = rng.uniform(0, tau)
        end = (
            q
            + Z * size * rng.uniform(0.696, 1.031)
            + radial(a) * size * rng.uniform(0.063, 0.371)
        )
        line = [q, (q + end) * 0.5 + Z * 0.148, end]
        mesh.tube(line, [0.0053, 0.004, 0.002], leaves[4], 3, caps=False)
        for j in range(6):
            axis = radial(a + j * 2.399963)
            tip = sample(line, 0.609 + 0.071 * j) + axis * 0.023
            for k in range(4):
                d = radial(k * pi * 0.5 + a)
                mesh.leaf(
                    tip,
                    (d + Z * 0.67) * 0.024,
                    Z.cross(d) * 0.013,
                    Z * 0.007,
                    colors[3 if stem % 3 == 0 else 4],
                )
            mesh.tube([tip, tip + Z * 0.022], [0.007, 0.005], colors[1], 4, caps=False)


def bed_edges(mesh, start, center, outer, inner=0.0, angles=None):
    """Turn blades inward near a solid edge with a continuously varying bend."""

    def bound(u, maximum, soft):
        edge = maximum - soft
        return u if u < edge else maximum - soft * exp((edge - u) / soft)

    for i in range(start, len(mesh.v)):
        x, y, z = mesh.v[i]
        dx, dy = x - center.x, y - center.y
        r = sqrt(dx * dx + dy * dy)
        a = atan2(dy, dx)
        if angles:
            lo, hi = angles
            lo, hi = radians(lo) + 0.019, radians(hi) - 0.019
            if a < lo - pi:
                a += tau
            if a > hi + pi:
                a -= tau
            a = -bound(-a, -lo, 0.035)
            a = bound(a, hi, 0.035)
        high = outer
        if angles:
            high += min(0.111, max(0.0, z - 0.379) * 0.381)
        radius = bound(r, high, 0.176)
        if inner:
            radius = -bound(-radius, -inner, 0.144)
        mesh.v[i] = (center.x + radius * cos(a), center.y + radius * sin(a), z)


def grove_floor(swatches):
    rng = Random(9678)
    mesh = Mesh(swatches)
    terrain(mesh, rng, GROVE, 5.739, 17, 107)
    stones = [
        (2.116, -3.636, 1.031, 0.733, 0.649, 5),
        (1.176, -3.814, 0.515, 0.491, 0.361, 3),
        (3.932, -1.882, 0.643, 0.554, 0.471, 3),
        (-1.017, -0.731, 0.588, 0.549, 0.421, 4),
        (-3.811, 1.742, 0.784, 0.559, 0.547, 4),
        (-2.741, 2.139, 0.591, 0.405, 0.261, 3),
        (0.647, 4.027, 0.952, 0.687, 0.612, 3),
        (3.345, 2.161, 0.584, 0.643, 0.48, 4),
        (-1.763, -4.213, 0.657, 0.397, 0.321, 4),
        (-4.632, -0.381, 0.478, 0.562, 0.41, 3),
    ]
    for x, y, w, d, h, tone in stones:
        base = pack(GROVE + p(x, y))
        stone(mesh, rng, base, w, d, h, tone, n=17)
        for _ in range(rng.randrange(3, 8)):
            point = base + radial(rng.uniform(0, tau)) * max(w, d) * rng.uniform(
                0.866, 1.263
            )
            if (point - GROVE).length > 5.52:
                continue
            r = rng.uniform(0.11, 0.329)
            stone(
                mesh,
                rng,
                pack(point),
                r,
                r * rng.uniform(0.56, 1),
                r * 0.684,
                rng.randrange(2, 6),
                n=8,
            )
    for _ in range(258):
        at = GROVE + radial(rng.uniform(0, tau)) * sqrt(rng.random()) * 5.413
        size = rng.uniform(0.192, 0.542)
        cushion(
            mesh,
            rng,
            pack(at) - Z * 0.026,
            size,
            size * rng.uniform(0.734, 1.1),
            size * rng.uniform(0.219, 0.476),
            rng.randrange(2, 6),
        )

    trunks = (
        (-3.244, -1.407, 0.918),
        (-1.273, 2.234, 0.756),
        (2.77, -0.48, 0.669),
        (0.552, 1.018, 0.254),
    )

    def planting(limit):
        for _ in range(27):
            offset = radial(rng.uniform(0, tau)) * sqrt(rng.random()) * limit
            if any((offset - p(x, y)).length < r for x, y, r in trunks):
                continue
            if any(
                ((offset.x - x) / w) ** 2 + ((offset.y - y) / d) ** 2 < 1.17
                for x, y, w, d, _, _ in stones
            ):
                continue
            return pack(GROVE + offset) - Z * 0.023
        return None

    for size, x, y in (
        (1.137, -3.46, -2.729),
        (0.925, -1.4, -3.393),
        (0.961, 0.042, -4.481),
        (0.866, 3.407, -2.293),
        (0.989, 4.548, 0.661),
        (0.922, -4.69, 0.872),
        (0.977, 2.133, 3.738),
        (0.942, -3.278, 3.032),
        (0.95, 0.12, -0.83),
    ):
        fern(mesh, rng, pack(GROVE + p(x, y)) - Z * 0.031, size, True)
    for _ in range(29):
        q = planting(4.966)
        if q is not None:
            fern(mesh, rng, q, rng.uniform(0.486, 0.936))
    for _ in range(92):
        q = planting(5.382)
        if q is not None:
            tuft(mesh, rng, q, rng.uniform(0.278, 0.733), rng.random() < 0.117)
    for _ in range(42):
        q = planting(5.354)
        if q is not None:
            sorrel(mesh, rng, q, rng.uniform(0.649, 1.19))
    for _ in range(38):
        q = planting(5.198)
        if q is not None:
            shrub(mesh, rng, q, rng.uniform(0.328, 0.858))
    # Arching fronds in front of the stones and the two main buttresses.
    for x, y, size in (
        (-3.718, -2.116, 1.26),
        (-1.809, -3.459, 1.212),
        (0.171, -2.967, 1.048),
        (3.861, -1.052, 1.066),
        (-2.885, 0.027, 1.014),
        (1.913, 1.265, 0.954),
    ):
        fern(mesh, rng, pack(GROVE + p(x, y)) - Z * 0.019, size, True)
    bed_edges(mesh, 0, GROVE, 5.746)
    return mesh


def olive_floor(swatches):
    rng = Random(811)
    mesh = Mesh(swatches)
    terrain(mesh, rng, SALON, 1.529, 9, 47)
    for _ in range(47):
        q = SALON + radial(rng.uniform(0, tau)) * rng.uniform(0.365, 1.273)
        w = rng.uniform(0.124, 0.364)
        if rng.random() < 0.231:
            stone(
                mesh,
                rng,
                pack(q, SALON),
                w,
                w * 0.872,
                w * 0.721,
                rng.randrange(2, 6),
                n=8,
            )
        else:
            cushion(
                mesh, rng, pack(q, SALON), w, w * 0.937, w * 0.574, rng.randrange(2, 5)
            )
    for i in range(21):
        a = i * tau / 21
        q = SALON + radial(a) * rng.uniform(0.942, 1.304)
        shrub(mesh, rng, pack(q, SALON) - Z * 0.073, rng.uniform(0.356, 0.633))
        if i % 3 == 1:
            spire(mesh, rng, pack(q, SALON), rng.uniform(0.362, 0.516))
    bed_edges(mesh, 0, SALON, 1.561)
    # Restrict the perimeter planting to the actual angular beds, preserving all exits.
    for low, high in ((-57, 53), (66, 163), (176, 226)):
        first = len(mesh.v)
        steps = round(radians(high - low) * 4.91 / 0.233)
        for i in range(1, steps):
            angle = radians(low + (high - low) * i / steps)
            q = SALON + radial(angle) * rng.uniform(4.799, 5.102) + Z * 0.211
            w = rng.uniform(0.134, 0.383)
            cushion(mesh, rng, q, w * 0.872, w, w * 0.552, rng.randrange(2, 6))
            if i % 5 == 1:
                stone(mesh, rng, q, 0.193, 0.196, 0.183, 5, 8)
            if i % 7 in (0, 1, 2):
                shrub(mesh, rng, q, rng.uniform(0.488, 0.928))
            else:
                tuft(mesh, rng, q, rng.uniform(0.453, 0.826), rng.random() < 0.218)
            if i % 4 == 0:
                spire(mesh, rng, q, rng.uniform(0.524, 0.942))
        bed_edges(mesh, first, SALON, 5.189, 4.622, (low, high))
    return mesh
