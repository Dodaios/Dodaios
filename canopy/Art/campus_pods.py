"""Curved glazed meeting rooms, sliding entrances and acoustic linings."""

from __future__ import annotations

from math import atan2, ceil, cos, pi, sin, tau

from campus_gardens import ring, round_table
from campus_geom import UP, arc, circle, offset_path, p, rounded, samples
from campus_library import shelving, stacked_book, vase


def teacup(s, q, color="Porcelain", handle=True):
    s.disc(q + UP * 0.006, 0.091, 0.012, color, 16)
    s.disc(q + UP * 0.061, 0.043, 0.097, color, 14, 0.061)
    s.disc(q + UP * 0.111, 0.050, 0.003, "Espresso", 14)
    if handle:
        s.rod(q + p(0.051, 0, 0.088), q + p(0.091, 0, 0.088), 0.009, color, 6)
        s.rod(q + p(0.091, 0, 0.088), q + p(0.077, 0, 0.043), 0.009, color, 6)
        s.rod(q + p(0.077, 0, 0.043), q + p(0.042, 0, 0.047), 0.009, color, 6)


def chair(s, at, angle, finish):
    """The back of the chair faces away from the table centre."""
    u = p(cos(angle), sin(angle))
    v = p(-sin(angle), cos(angle))
    for side in (-1, 1):
        for end in (-1, 1):
            t = u * side + v * end
            a = at + t * 0.234
            b = at + t * 0.182 + UP * 0.405
            s.rod(a, b, 0.021, "Honey", 8, 0.036)
            s.rod(a, a.lerp(b, 0.121), 0.023, "Brass", 8, 0.025)
    s.box(at + UP * 0.386, 0.52, 0.52, 0.075, "Walnut", angle, r=0.12, bevel=0.019)
    s.box(
        at + UP * 0.461, 0.60, 0.609, 0.129, finish, angle, r=0.18, bevel=0.038, steps=4
    )
    back = arc(at, 0.290, angle - 1.42, angle + 1.42, 12)
    s.sweep(back, rounded(0.097, 0.419, 0.038, 3), finish, dz=0.674, smooth=True)
    s.sweep(back, circle(0.009, 6), "Honey", dx=0.046, dz=0.826, smooth=True)
    for base in (back[0], back[-1]):
        s.disc(base + UP * 0.675, 0.049, 0.394, finish, 10)


def pendant(s, center, ceiling, height=2.28, r=0.46):
    s.disc(center + UP * (ceiling - 0.023), 0.11, 0.056, "Bronze", 16)
    for a in range(3):
        vec = p(cos(tau * a / 3), sin(tau * a / 3))
        s.rod(
            center + vec * 0.079 + UP * (ceiling - 0.032),
            center + vec * r + UP * height,
            0.007,
            "Bronze",
            6,
        )
    loop = ring(center, r, 36)
    s.band(loop, 0.066, 0.051, "Brass", dz=height + 0.023, bevel=0.009, loop=True)
    s.band(loop, 0.052, 0.025, "Opal", dz=height - 0.012, bevel=0.008, loop=True)


def glass_run(s, path, height, pitch=1.19, framed=False):
    s.film(path, 0.054, height - 0.088, "Pod glass")
    s.band(path, 0.091, 0.082, "Bronze", dz=0.041)
    s.band(path, 0.042, 0.016, "Brass", dz=0.084)
    length = sum((b - a).length for a, b in zip(path, path[1:]))
    supports = samples(path, max(1, ceil(length / pitch)))
    for q in supports[1:-1] if framed else supports:
        s.rod(q + UP * 0.066, q + UP * (height - 0.079), 0.031, "Bronze", 8)


def slider(s, q, height):
    for side in (-1, 1):
        s.box(
            q + p(0.601 * side, 0, height * 0.5),
            0.084,
            0.134,
            height,
            "Bronze",
            bevel=0.007,
        )
    s.box(q + UP * 2.52, 1.19, 0.126, 0.092, "Bronze", bevel=0.008)
    s.box(q + UP * 0.003, 1.11, 0.187, 0.008, "Brass")
    s.film([q - p(0.578, 0), q + p(0.578, 0)], 2.547, height - 0.064, "Pod glass")
    # The sliding leaf is parked to the left on the inside track.
    a, b = q + p(-1.688, 0.091), q + p(-0.542, 0.091)
    s.film([a, b], 0.067, 2.489, "Pod glass")
    for v in (a, b):
        s.box(v + UP * 1.277, 0.043, 0.059, 2.393, "Pewter")
    for z in (0.077, 2.453):
        s.band([a, b], 0.059, 0.063, "Bronze", dz=z)
    s.rod(
        b + p(-0.099, -0.079, 0.803),
        b + p(-0.099, -0.079, 1.465),
        0.019,
        "Champagne",
        10,
    )
    for z in (0.821, 1.445):
        s.rod(b + p(-0.099, -0.089, z), b + p(-0.099, 0.044, z), 0.014, "Champagne", 8)


def drape(s, left, right, y, height, tone):
    folds = int((right - left) / 0.214)
    path = []
    for i in range(folds * 6 + 1):
        t = i / (folds * 6)
        path.append(
            p(
                left + (right - left) * t,
                y + 0.063 * sin(t * tau * folds) + 0.016 * sin(t * tau * 3),
            )
        )
    s.film(path, 0.035, height - 0.179, tone)
    s.band(path, 0.016, 0.047, tone, dz=0.078)
    s.beam(
        p(left, y, height - 0.161),
        p(right, y, height - 0.161),
        0.169,
        0.065,
        "Brass",
        bevel=0.012,
    )


def meeting(s, q, height, number, wide):
    radius = 0.848 if wide else 0.709
    finish = ("Sage", "Chestnut", "Amber", "Olive", "Clementine")[number % 5]
    round_table(s, q, radius, 0.769, "Pine" if number % 2 == 0 else "Birch")
    pendant(s, q, height, r=0.423 if wide else 0.36)
    for angle in (-0.23, 1.24, 2.31, 3.54) if wide else (0.09, 1.573, 3.09):
        chair(s, q + p(cos(angle), sin(angle)) * (radius + 0.372), angle, finish)
    for angle in (0.04, 1.52, 2.98):
        teacup(s, q + p(cos(angle), sin(angle)) * (radius - 0.199) + UP * 0.769)
    stacked_book(s, q + p(0.11, -0.225, 0.769), 0.294, 0.211, 0.024, "Ocean", 0.24)
    s.rod(q + p(-0.062, -0.346, 0.781), q + p(-0.202, -0.30, 0.781), 0.007, "Brass", 6)
    vase(s, q + p(-0.123, 0.042, 0.77), 0.242, "Porcelain", number)


def room_set(s, name, split, south, north, height, index):
    s.group = name + " facade"
    west, east = split[0], split[-1]
    center = p((west + east) / 2, (south + north) / 2)
    width, depth = east - west, north - south
    radius = 0.884
    corners = [center + p(x, y) for x, y in rounded(width, depth, radius, 15)]
    perimeter = []
    for a, b in zip(corners, corners[1:] + corners[:1]):
        perimeter.extend(samples([a, b], ceil((b - a).length / 0.252))[:-1])
    # A fully modelled skylight and a deep fascia keep each meeting visible.
    s.band(perimeter, 0.118, 0.218, "Bronze", dz=height - 0.084, bevel=0.016, loop=True)
    s.band(
        perimeter,
        0.348,
        0.156,
        "Honey",
        dx=-0.109,
        dz=height + 0.057,
        bevel=0.017,
        loop=True,
    )
    s.band(perimeter, 0.024, 0.021, "Brass", dx=0.063, dz=height + 0.076, loop=True)
    s.band(
        perimeter, 0.042, 0.029, "Lightstrip", dx=-0.069, dz=height - 0.197, loop=True
    )
    aperture = offset_path(perimeter, -0.269, height + 0.054, loop=True)
    s.polygon(aperture, "Pod glass")
    s.band(aperture, 0.068, 0.151, "Pine", bevel=0.011, loop=True)
    for side, x in ((-1, west), (1, east)):
        a, b = south + radius, north - radius
        q = p(x - side * radius, a)
        low = (
            arc(q, radius, -pi / 2, 0, 14)
            if side > 0
            else arc(q, radius, -pi / 2, -pi, 14)
        )
        q = p(x - side * radius, b)
        high = (
            arc(q, radius, 0, pi / 2, 14)
            if side > 0
            else arc(q, radius, pi, pi / 2, 14)
        )
        glass_run(s, [*low, *high], height, 0.956)
        # Exterior timber sun fins follow the return radius.
        for u, v in zip(high, high[1:]):
            t = (v - u).normalized()
            a = atan2(t.y, t.x)
            s.box(
                (u + v) * 0.5 + UP * (height * 0.49),
                0.066,
                0.146,
                height * 0.98,
                "Honey",
                a,
                bevel=0.008,
            )
    s.box(
        p(center.x, north - 0.021, height * 0.5),
        width - 2 * radius,
        0.147,
        height,
        "Chestnut",
    )
    for x in split[1:-1]:
        s.box(
            p(x, center.y, height * 0.5),
            0.105,
            depth - 0.08,
            height,
            "Walnut",
            bevel=0.009,
        )
        for loc in (south, north):
            s.box(p(x, loc, height * 0.5), 0.135, 0.140, height, "Bronze", bevel=0.009)
    for j, (left, right) in enumerate(zip(split, split[1:])):
        midpoint = (left + right) * 0.5
        a = left + (radius if left == west else 0.031)
        b = right - (radius if right == east else 0.031)
        door = max(a + 1.774, min(midpoint, b - 1.17))
        slider(s, p(door, south), height)
        glass_run(
            s, samples([p(a, south), p(door - 0.646, south)], 5), height, framed=True
        )
        glass_run(
            s, samples([p(door + 0.646, south), p(b, south)], 5), height, framed=True
        )
        for x in (midpoint, left if left != west else right - 0.486):
            s.beam(
                p(x, south + 0.185, height + 0.009),
                p(x, north - 0.181, height + 0.009),
                0.089,
                0.087,
                "Honey",
                bevel=0.011,
            )
        inner = index + j
        s.group = name + " salon"
        q = p(midpoint, center.y + 0.037)
        meeting(s, q, height, inner, right - left > 4.59)
        tone = ("Honey", "Merlot", "Clementine", "Paprika", "Merlot")[inner % 5]
        start, end = a + 0.062, b - 0.062
        if inner in (0, 3):
            start += 1.54
            shelving(
                s,
                a + 0.066,
                1,
                1.375,
                north - 0.611,
                n=4,
                spacing=0.471,
                seed=inner + 230,
            )
        drape(s, start, end, north - 0.271, height, tone)
        s.group = name + " facade"
        # Narrow slatted roof returns cast a trail of light into each room.
        for x in (a + 0.051, a + 0.178, a + 0.305, a + 0.432):
            s.beam(
                p(x, south + 0.242, height + 0.092),
                p(x, north - 0.259, height + 0.092),
                0.066,
                0.063,
                "Honey",
                bevel=0.008,
            )
        for k in range(j + 1):
            s.rod(
                p(door - 0.51 + 0.079 * k, south - 0.072, 2.52),
                p(door - 0.51 + 0.079 * k, south - 0.088, 2.52),
                0.021,
                "Opal",
                8,
            )
    # A coved south frontage. Apply the same survey offset to glass, framing
    # and skylight edges, tapering to zero at the fixed back wall.
    depth_of_cove = 0.794 if index == 0 else 0.449
    for (family, _), (verts, _, _) in s.data.items():
        if family != name + " facade":
            continue
        for i, (x, y, z) in enumerate(verts):
            inset = sin(pi * (x - west) / width) ** 2
            verts[i] = (x, y + depth_of_cove * inset * (north - y) / depth, z)


def build(s):
    room_set(s, "South studios", (2.07, 7.19, 11.19, 15.77), -9.857, -5.43, 3.48, 0)
    room_set(s, "North studios", (-29.21, -23.93, -18.48), 15.976, 21.103, 3.83, 3)
