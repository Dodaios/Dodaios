"""Brick barrel arches, industrial sash windows and riveted sawtooth roofs."""

from __future__ import annotations

from math import atan2, ceil, cos, pi, sin, sqrt
from random import Random

from campus_geom import UP, X, Y, p


def floor(s):
    rng = Random(471)
    s.group = "Engine hall paving"
    s.box(p(0, 0, -0.218), 71.98, 47.98, 0.424, "Grout", bevel=0.034)
    for i in range(-18, 18):
        for j in range(-12, 12):
            q = p(i * 2 + 1, j * 2 + 1, -0.011)
            s.box(q, 1.991, 1.991, 0.022, f"Honed {rng.randrange(4)}")
    # Brass movement joints and the original embedded tram track.
    for sign in (-1, 1):
        for base in (18.765, 32.684):
            s.box(p(sign * base, 0, 0.001), 0.025, 46.6, 0.007, "Pewter")
        if sign < 0:
            continue
        for n in range(3):
            s.box(
                p(0, -24.222 - n * 0.369, -0.08 - n * 0.147),
                8.09 + n * 0.45,
                0.456,
                0.16,
                "Slate",
                bevel=0.013,
            )
            s.box(
                p(0, -24.24 - n * 0.369, 0.003 - n * 0.147),
                7.92 + n * 0.39,
                0.039,
                0.013,
                "Brass",
            )
    for shift in (-0.667, 0.667):
        s.box(p(0, -21.62 + shift, 0.001), 67.88, 0.085, 0.008, "Cool steel")
        s.box(p(0, -21.62 + shift - 0.057, 0.001), 67.88, 0.029, 0.006, "Soot")
    for x in range(-31, 32, 4):
        for y in (-22.287, -20.953):
            for d in (-0.071, 0.071):
                s.box(p(x + d, y, 0.005), 0.025, 0.123, 0.009, "Brass")


def arch_bay(s, rng, center, t, w, h, top=False):
    """The room is to the right of each clockwise tangent."""
    inward = t.cross(UP)
    yaw = atan2(t.y, t.x)
    sill = 0.451 if h >= 4.5 else 0.304
    half = w * 0.5
    rx = half - 0.566
    ry = min(rx * 0.897, h * 0.273)
    spring = h - ry - (0.773 if h > 4.5 else 0.369)

    def pt(x, y, z):
        return center + t * x + inward * y + UP * z

    def box(x, y, z, a, b, c, finish, bevel=0):
        s.box(pt(x, y, z), a, b, c, finish, yaw, bevel=bevel)

    def radial(a, dr=0.0, dy=0.0):
        return pt((rx + dr) * cos(a), dy, spring + (ry + dr) * sin(a))

    def brick():
        return f"Kiln {rng.randrange(6)}"

    n = 26 if h > 4.5 else 20
    # Solid masonry piers, springing blocks, sill and header.
    box(0, 0, sill * 0.5, w - 0.002, 0.413, sill, "Lime")
    box(0, 0, h - 0.107, w - 0.002, 0.508, 0.214, "Oxide", 0.018)
    box(0, 0, h - 0.042, w - 0.016, 0.587, 0.094, "Slate", 0.014)
    box(0, 0, sill + 0.016, w - 0.006, 0.521, 0.096, "Porphyry", 0.013)
    width = half - rx
    for side in (-1, 1):
        x = side * (rx + width * 0.5)
        box(
            x, 0, (h + sill - 0.19) * 0.5, width - 0.008, 0.409, h - sill - 0.19, "Lime"
        )
        box(
            side * (rx - 0.012),
            0,
            (spring + sill) / 2,
            0.117,
            0.269,
            spring - sill + 0.122,
            "Soot",
            0.008,
        )
        # Exposed returns use full and half headers, alternating course lengths.
        count = max(1, int((h - sill - 0.205) / 0.141))
        course = (h - sill - 0.205) / count
        for row in range(count):
            z = sill + course * (row + 0.5)
            if row % 2:
                box(x, 0, z, width - 0.013, 0.454, course - 0.012, brick())
            else:
                for offset in (-1, 1):
                    box(
                        x + offset * width * 0.251,
                        0,
                        z,
                        width * 0.49 - 0.007,
                        0.464,
                        course - 0.012,
                        brick(),
                    )
    # Voussoirs fill the entire arch. The inner and outer skins share a reveal.
    points = [pt(-rx, 0.024, sill), pt(rx, 0.024, sill)]
    for k in range(n + 1):
        points.append(radial(pi * k / n, 0, 0.024))
    s.polygon(points, "Station glass")
    for j in range(n):
        low = pi * j / n
        high = pi * (j + 1) / n
        a, b = radial(low), radial(high)
        head, tail = pt(rx * cos(low), 0, h - 0.181), pt(rx * cos(high), 0, h - 0.181)
        for side in (-1, 1):
            delta = inward * side * 0.201
            quad = [a + delta, head + delta, tail + delta, b + delta]
            s.polygon(quad if side > 0 else list(reversed(quad)), "Kiln 2")
        s.beam(a, b, 0.203, 0.108, "Soot")
        if j % 2 == 0:
            s.beam(a - inward * 0.119, b - inward * 0.119, 0.021, 0.051, "Oxide")
        a1, a2 = low + 0.003, high - 0.003
        rise = 0.287 if h > 4.5 else 0.144
        if j == n // 2:
            rise += 0.034
        # The arched stone ring is radial in the window plane.
        shape = [radial(a1), radial(a1, rise), radial(a2, rise), radial(a2)]
        s.solid(
            [v - inward * 0.242 for v in shape],
            [v + inward * 0.242 for v in shape],
            brick(),
        )
    # Radial fan and multi-light industrial glazing.
    divisions = max(4, round(w / 0.664))
    for j in range(1, divisions):
        x = rx * (2 * j / divisions - 1)
        high = spring + ry * sqrt(max(0, 1 - (x / rx) ** 2))
        box(
            x,
            0,
            (sill + high) / 2,
            0.033 if j % 3 else 0.061,
            0.085,
            high - sill,
            "Soot",
        )
    for j in range(1, max(1, ceil((spring - sill) / 1.066)) + 1):
        count = ceil((spring - sill) / 1.066)
        z = sill + (spring - sill) * j / count
        box(
            0,
            0,
            z,
            2 * rx,
            0.141 if j == count else 0.071,
            0.071 if j == count else 0.038,
            "Soot",
        )
    if h > 4.5:
        for j in range(1, 6):
            a = pi * j / 6
            s.beam(pt(0, 0.053, spring), radial(a, 0, 0.053), 0.053, 0.038, "Mill")
        box(0, 0, spring - 0.076, 2 * rx + 0.41, 0.214, 0.081, "Oxide")
    for row in range(max(1, round(sill / 0.14))):
        course = sill / max(1, round(sill / 0.14))
        pieces = round(w / 0.471)
        for i in range(pieces):
            box(
                -half + w * (i + 0.5) / pieces,
                0,
                course * (row + 0.5),
                w / pieces - 0.014,
                0.442,
                course - 0.009,
                brick(),
            )


def column(s, q, t, h):
    side = t.cross(UP)
    yaw = atan2(t.y, t.x)
    for z, b, d, th, material in (
        (0.092, 0.644, 0.743, 0.184, "Slate"),
        (0.229, 0.563, 0.627, 0.114, "Soot"),
        (h - 0.28, 0.581, 0.629, 0.247, "Mill"),
    ):
        s.box(q + UP * z, b, d, th, material, yaw, bevel=0.019)
    for sign in (-1, 1):
        offset = side * sign * 0.181
        s.box(q + offset + UP * h * 0.5, 0.383, 0.061, h, "Soot", yaw, bevel=0.009)
    s.box(q + UP * h * 0.5, 0.062, 0.36, h - 0.066, "Mill", yaw)
    for z in (0.38, 0.635, h - 0.481):
        for sign in (-1, 1):
            for direction in (-1, 1):
                at = q + UP * z + side * direction * 0.216 + t * sign * 0.113
                s.rod(at - side * 0.032, at + side * 0.032, 0.038, "Pewter", 7)
    if h > 5:
        for sign in (-1, 1):
            knee = [
                q + t * sign * (1.561 * (1 - cos(a))) + UP * (h - 2.161 + 1.79 * sin(a))
                for a in (i * pi / 16 for i in range(9))
            ]
            for a, b in zip(knee, knee[1:]):
                s.beam(a, b, 0.161, 0.163, "Soot")
            for j in (3, 5):
                s.beam(
                    knee[j],
                    q + t * sign * (knee[j] - q).dot(t) * sign + UP * (h - 0.29),
                    0.052,
                    0.083,
                    "Oxide",
                )


def truss(s, a, b, depth=1.025, units=6):
    t = (b - a).normalized()
    normal = t.cross(UP).normalized()
    for z in (0, -depth):
        s.beam(a + UP * z, b + UP * z, 0.239, 0.193, "Soot", bevel=0.012)
        s.beam(
            a + UP * (z + 0.096),
            b + UP * (z + 0.096),
            0.316,
            0.043,
            "Mill",
            endcut=0.013,
        )
    for i in range(units):
        q = a.lerp(b, i / units)
        v = a.lerp(b, (i + 1) / units)
        low = q - UP * depth
        high = v - UP * depth
        s.beam(low, q, 0.128, 0.139, "Mill")
        s.beam(
            q if i % 2 else low, high if i % 2 else v, 0.106, 0.102, "Soot", bevel=0.008
        )
        for z in (0.0, -depth):
            c = q + UP * z
            s.rod(
                c - normal * 0.129, c + normal * 0.129, 0.151, "Mill", 8, smooth=False
            )
            s.rod(
                c - normal * 0.151, c + normal * 0.151, 0.044, "Pewter", 6, smooth=False
            )


def roof(s):
    s.group = "Shed bays"
    rng = Random(999)
    for i in range(9):
        x = -36.0 + i * 8
        a, b, c = p(x, 18.64, 10.93), p(x + 3.74, 18.64, 13.417), p(x + 8, 18.64, 10.93)
        truss(s, a, c, 0.863, 6)
        for q, u in ((a, b), (b, c)):
            s.beam(q, u, 0.166, 0.197, "Soot", bevel=0.014)
            for k in range(5):
                front = q.lerp(u, k / 5)
                next_front = q.lerp(u, (k + 1) / 5)
                rear = front + Y * 5.36
                other = next_front + Y * 5.36
                s.polygon(
                    [front, next_front, other, rear],
                    rng.choice(("Rooflight", "Rooflight", "Slate")),
                )
                s.beam(front + UP * 0.039, rear + UP * 0.039, 0.071, 0.089, "Mill")
                s.beam(front - UP * 0.061, rear - UP * 0.061, 0.042, 0.093, "Soot")
            for dy in (1.34, 2.68, 4.02, 5.31):
                s.beam(q + Y * dy, u + Y * dy, 0.084, 0.105, "Mill")
        s.beam(b - Y * 0.021, b + Y * 5.392, 0.228, 0.201, "Oxide", bevel=0.025)
        s.beam(a, a + Y * 5.4, 0.267, 0.207, "Mill")
        for j in range(1, 6):
            q = a.lerp(c, j / 6)
            above = a.lerp(b, j / 3) if j <= 3 else b.lerp(c, (j - 3) / 3)
            s.beam(q, above, 0.099, 0.107, "Soot")
        s.beam(
            a + p(0.967, -0.063, -1.014),
            a + p(3.473, -0.063, -1.014),
            0.115,
            0.091,
            "Guide light",
        )
    s.group = "Terminal bents"
    for i in range(10):
        x = -36 + 8 * i
        at = p(x if i not in (0, 9) else (-35.02 if not i else 35.02), 19.71)
        column(s, at, X, 11.02)
        s.beam(at + UP * 10.91, p(x, 18.614, 10.91), 0.216, 0.201, "Soot")
        s.beam(at + UP * 9.84, p(x, 23.49, 9.84), 0.221, 0.219, "Mill")


def walls(s):
    rng = Random(3987)
    s.group = "North fanlights"
    for i in range(12):
        arch_bay(s, rng, p(-33 + i * 6, 23.717), X, 6, 10.922)
    s.group = "Canal arcades"
    for sign in (-1, 1):
        t = -sign * Y
        for i in range(8):
            y = -21 + i * 6
            h = (2.76, 4.47, 6.796, 8.739, 10.12, 10.922, 10.922, 10.922)[i]
            center = p(35.712 * sign, y)
            arch_bay(s, rng, center, t, 6, h)
            col = center - X * (sign * 0.526) - Y * 3
            column(s, col, t, h)
            top = center - X * sign * 0.356 + UP * (h - 0.319)
            s.beam(top - Y * 2.971, top + Y * 2.971, 1.285, 0.279, "Mill", bevel=0.02)
            s.beam(
                top - Y * 2.988 - X * sign * 0.604,
                top + Y * 2.988 - X * sign * 0.604,
                0.149,
                0.21,
                "Oxide",
                bevel=0.012,
            )
            if h > 5:
                truss(
                    s,
                    top - Y * 3 - X * sign * 0.341,
                    top + Y * 3 - X * sign * 0.341,
                    0.997,
                    5,
                )
    s.group = "Gatehouse"
    for sign in (-1, 1):
        for i in range(6):
            x = sign * (4 + (i + 0.5) * 32 / 6)
            arch_bay(s, rng, p(x, -23.719), -X, 32 / 6, 2.03 + 0.482 * (i / 5) ** 2)
        s.box(
            p(sign * 4.179, -23.642, 1.164), 0.511, 0.644, 2.328, "Kiln 2", bevel=0.021
        )
        s.box(p(sign * 4.179, -23.642, 2.311), 0.576, 0.676, 0.113, "Mill", bevel=0.019)
        s.box(
            p(sign * 4.179, -23.285, 1.66),
            0.307,
            0.072,
            0.135,
            "Rail light",
            bevel=0.018,
        )


def services(s):
    s.group = "Service pipes"
    for sign in (-1, 1):
        for i in range(3):
            center = p(sign * (36.043 + i * 0.054), 0, 0.682 + i * 0.461)
            radius = 0.146 if i == 0 else 0.094
            s.rod(center - Y * 23.56, center + Y * 23.56, radius, "Cool steel", 14)
            for j in range(-22, 24, 3):
                q = center + Y * j
                s.rod(q - Y * 0.057, q + Y * 0.057, radius + 0.026, "Oxide", 12)
                s.rod(q - Y * 0.017, q + Y * 0.017, radius + 0.038, "Mill", 12)
        for y in (-12, 0, 12):
            q = p(sign * 34.74, y, 2.98)
            s.box(q, 0.196, 0.183, 0.494, "Soot", bevel=0.029)
            s.disc(q - UP * 0.178, 0.196, 0.146, "Rail light", 12)
            s.disc(q - UP * 0.067, 0.248, 0.111, "Mill", 16, 0.164)


def build(s):
    floor(s)
    walls(s)
    roof(s)
    services(s)
