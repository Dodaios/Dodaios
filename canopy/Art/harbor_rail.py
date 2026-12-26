"""Masonry approach arches, electrified deck and vermilion tied-arch crossing."""

from __future__ import annotations

from math import cos, pi, sin

from campus_geom import UP, X, Y, p
from harbor_mesh import PORTAL, SEA, TRACK_X, put

START, END = 30.0, 126.0
DECK = 9.316


def span(s):
    # A twelve-metre dressed stone arch, repeated at the two approaches.
    spring = 2.686
    radius = 5.117
    half = 2.741

    def q(t, r):
        return p(0, r * cos(t), spring + r * sin(t))

    def body(shape, width, finish):
        s.solid([v - X * width for v in shape], [v + X * width for v in shape], finish)

    for i in range(28):
        t = i * pi / 28
        u = (i + 1) * pi / 28
        a, b = q(t, radius), q(u, radius)
        body([a, p(0, a.y, DECK), p(0, b.y, DECK), b], half, "Ashlar")
        t += 0.0014
        u -= 0.0014
        outer = radius + (0.534 if i not in (13, 14) else 0.677)
        body(
            [q(t, radius - 0.026), q(t, outer), q(u, outer), q(u, radius - 0.026)],
            half + 0.138,
            ("Buff", "Ashlar", "Lime", "Buff")[i % 4],
        )
    for sign in (-1, 1):
        delta = 6 - radius
        s.box(
            p(0, sign * (6 - delta * 0.5), (spring + DECK) * 0.5),
            half * 2,
            delta,
            DECK - spring,
            "Ashlar",
        )
        s.box(p(sign * (half + 0.041), 0, 8.844), 0.101, 11.971, 0.068, "Granite")
        s.box(p(sign * half, 0, 9.233), 0.338, 11.992, 0.214, "Buff", bevel=0.012)
    s.box(
        p(0, -6, (spring + SEA - 1.6) * 0.5),
        5.622,
        1.797,
        spring - SEA + 1.6,
        "Granite",
    )
    for i in range(11):
        z = spring - 0.328 - i * 0.585
        s.box(
            p(0, -6, z),
            5.811,
            1.941,
            0.561,
            "Ashlar" if i < 6 else "Spall",
            bevel=0.018,
        )
    s.box(p(0, -6, 2.658), 6.046, 2.146, 0.248, "Buff", bevel=0.036)
    s.box(p(0, -6, SEA + 0.225), 6.492, 2.772, 0.767, "Charcoal", bevel=0.058)
    for sign in (-1, 1):
        q0 = p(sign * 2.821, -6, DECK - 0.282)
        s.box(q0, 0.491, 0.672, 0.632, "Granite", bevel=0.044)
        s.box(q0 - X * sign * 0.229 - UP * 1.034, 0.254, 0.513, 1.782, "Buff")
        s.box(
            q0 + X * sign * 0.241 - UP * 1.462, 0.151, 0.343, 0.468, "Iron", bevel=0.026
        )
        s.box(
            q0 + X * sign * 0.312 - UP * 1.468,
            0.105,
            0.238,
            0.319,
            "Lantern",
            bevel=0.016,
        )


def track_module(s):
    s.box(p(0, 0, DECK + 0.162), 6.031, 11.993, 0.324, "Granite")
    s.box(p(0, 0, 9.743), 4.013, 11.988, 0.218, "Charcoal")
    for i in range(18):
        at = p(0, (i - 8.5) * 12 / 18, 9.919)
        s.box(at, 2.862, 0.231, 0.16, "Buff", bevel=0.016)
        for side in (-1, 1):
            s.box(at + X * (side * 0.755) + UP * 0.081, 0.231, 0.139, 0.063, "Iron")
    for side in (-1, 1):
        s.box(p(side * 0.755, 0, 10.049), 0.156, 12.0, 0.059, "Iron")
        s.box(p(side * 0.755, 0, 10.115), 0.046, 12.0, 0.174, "Steel")
        s.box(p(side * 0.755, 0, 10.207), 0.098, 12.0, 0.086, "Bright", bevel=0.013)
        edge = side * 2.884
        s.box(p(edge, 0, 9.647), 0.382, 11.925, 0.132, "Iron")
        s.box(p(edge, 0, 9.752), 0.333, 11.937, 0.068, "Safety")
        for k in range(6):
            q = p(edge, -6 + k * 2, 9.734)
            s.box(q + UP * 0.551, 0.057, 0.063, 1.131, "Iron")
            s.box(q + UP * 0.103, 0.103, 0.119, 0.237, "Steel")
        for h in (10.149, 10.526, 10.871):
            s.rod(p(edge, -6, h), p(edge, 6, h), 0.027, "Steel", 8)
        s.box(p(side * 3.017, 0, 9.459), 0.046, 11.929, 0.091, "Blue steel")
        s.box(p(side * 3.042, 0, 9.472), 0.021, 3.126, 0.034, "Lantern")
        s.box(p(side * 2.352, 0, 9.672), 0.719, 11.936, 0.071, "Steel")


def catenary(s):
    # Contact wire stays level, the supporting cable sags between the masts.
    q = p(2.619, 0, 9.675)
    s.box(q + UP * 3.366, 0.169, 0.164, 6.732, "Blue steel", bevel=0.012)
    s.box(q + UP * 0.204, 0.378, 0.359, 0.414, "Iron")
    s.beam(q + UP * 5.928, q - X * 3.037 + UP * 5.928, 0.157, 0.109, "Steel")
    s.beam(q + UP * 4.471, q - X * 2.465 + UP * 5.902, 0.074, 0.089, "Iron")
    s.beam(q + UP * 6.556, q - X * 2.943 + UP * 5.953, 0.043, 0.039, "Iron")
    for k in range(4):
        s.disc(p(0, 0, 15.567 - 0.089 * k), 0.095, 0.048, "Glacier", 10)
    path = [p(0, i * 3, 14.965 + 0.338 * ((i - 4) / 4) ** 2) for i in range(9)]
    for a, b in zip(path, path[1:]):
        s.rod(a, b, 0.012, "Cable", 5)
        s.rod(a, p(0, a.y, 14.751), 0.008, "Steel", 5)
    s.rod(p(0, 0, 14.751), p(0, 24, 14.751), 0.012, "Cable", 6)


def red_span(s):
    # Independent arch planes flank the track. Only the upper, clear portion
    # carries crossed transverse wind braces.
    n = 48

    def point(side, index, top=True):
        u = index / n
        height = 4 * u * (1 - u)
        elevation = 9.774 + height * (22.93 if top else 19.713)
        return p(
            TRACK_X + side * (3.429 - 0.381 * height),
            START + (END - START) * u,
            elevation,
        )

    for sign in (-1, 1):
        x = TRACK_X + sign * 3.409
        s.box(p(x, 78, 8.911), 0.589, 96.0, 1.001, "Vermilion")
        for h in (8.466, 9.356):
            s.box(p(x, 78, h), 0.751, 95.938, 0.144, "Signal red")
        for i in range(n):
            a = point(sign, i)
            b = point(sign, i + 1)
            lo = point(sign, i, False)
            hi = point(sign, i + 1, False)
            s.beam(a, b, 0.684, 0.798, "Vermilion", bevel=0.039)
            s.beam(lo, hi, 0.457, 0.488, "Red oxide", bevel=0.025)
            s.beam(
                a + X * sign * 0.298 + UP * 0.327,
                b + X * sign * 0.298 + UP * 0.327,
                0.117,
                0.178,
                "Signal red",
            )
            s.beam(
                lo + X * sign * 0.217,
                hi + X * sign * 0.217,
                0.059,
                0.434,
                "Vermilion",
                endcut=0.014,
            )
            if 1 < i < n - 2:
                s.beam(
                    lo if i % 2 else a,
                    b if i % 2 else hi,
                    0.203,
                    0.214,
                    "Signal red",
                    bevel=0.014,
                )
                s.beam(lo, a, 0.17, 0.156, "Vermilion")
            if i % 2 == 0 and 1 < i < n - 1:
                anchor = p(x, a.y, 9.33)
                s.rod(anchor, lo, 0.068, "Iron", 8)
                s.rod(anchor, anchor.lerp(lo, 0.097), 0.118, "Signal red", 8)
                s.box(
                    anchor + UP * 0.142, 0.624, 0.531, 0.644, "Red oxide", bevel=0.038
                )
                s.box(
                    anchor + X * sign * 0.318 + UP * 0.156,
                    0.031,
                    0.141,
                    0.182,
                    "Lantern",
                )
                for j in (-1, 1):
                    s.rod(
                        lo - X * 0.243 + UP * j * 0.112,
                        lo + X * 0.243 + UP * j * 0.112,
                        0.055,
                        "Bright",
                        6,
                        smooth=False,
                    )
        for k in range(4):
            q = point(sign, 0 if k < 2 else n)
            s.box(
                q + UP * 0.213 + Y * (0.423 if k % 2 else -0.423),
                1.011,
                0.722,
                1.369,
                "Red oxide",
                bevel=0.046,
            )
            s.box(
                q + UP * 0.818 + Y * (0.423 if k % 2 else -0.423),
                1.038,
                0.763,
                0.112,
                "Signal red",
            )
    for k in range(6, n - 5, 3):
        a, b = point(-1, k, False), point(1, k, False)
        s.beam(a, b, 0.38, 0.471, "Vermilion", bevel=0.022)
        s.beam(a - UP * 0.21, b - UP * 0.21, 0.464, 0.092, "Signal red")
        if k + 3 <= n - 6:
            c, d = point(-1, k + 3, False), point(1, k + 3, False)
            s.beam(a, d, 0.145, 0.153, "Signal red")
            s.beam(b, c, 0.145, 0.153, "Vermilion")
    for i in range(25):
        at = p(TRACK_X, START + i * 4, 8.799)
        s.box(at, 7.383, 0.333, 0.789, "Red oxide", bevel=0.021)
        s.box(at - UP * 0.373, 7.541, 0.431, 0.091, "Signal red")
    for y in (START, END):
        q = p(TRACK_X, y)
        s.box(q + UP * 2.117, 8.291, 3.613, 12.41, "Granite", bevel=0.181)
        s.box(q + UP * 8.351, 8.923, 4.217, 0.759, "Buff", bevel=0.081)
        s.box(q + UP * (SEA + 0.334), 9.581, 4.877, 1.04, "Charcoal", bevel=0.067)
        for side in (-1, 1):
            s.box(
                q + X * side * 3.458 + UP * 9.101,
                1.293,
                2.754,
                0.814,
                "Iron",
                bevel=0.06,
            )
    s.place("Vermilion bowstring bridge")


def tunnel(s):
    shape = [
        (4.972 * cos(i * pi / 29), 12.321 + 4.972 * sin(i * pi / 29)) for i in range(30)
    ]
    shape.extend(
        (3.667 * cos(i * pi / 29), 12.321 + 3.667 * sin(i * pi / 29))
        for i in range(29, -1, -1)
    )
    s.sweep([p(0, 0), p(0, 123)], shape, "Granite")
    for sign in (-1, 1):
        s.box(p(4.321 * sign, 61.5, 4.095), 1.306, 123.0, 16.467, "Granite")
        s.box(p(5.362 * sign, 0.237, 5.641), 1.736, 1.67, 19.53, "Ashlar", bevel=0.083)
        s.box(p(5.362 * sign, 0.234, 15.591), 1.971, 1.893, 0.448, "Buff")
        s.box(p(4.812 * sign, -0.697, 12.843), 0.214, 0.157, 0.628, "Lantern")
    for i in range(29):
        low, high = pi * i / 29 + 0.002, pi * (i + 1) / 29 - 0.002

        def v(a, r):
            return p(r * cos(a), 0, 12.321 + r * sin(a))

        profile = [v(low, 3.649), v(low, 5.287), v(high, 5.287), v(high, 3.649)]
        s.solid(
            [q + Y * 0.399 for q in profile],
            [q - Y * 0.431 for q in profile],
            "Buff" if i % 2 else "Ashlar",
        )
    s.box(p(0, 122.87, 10.612), 8.431, 0.631, 13.021, "Black")


def build(s):
    span(s)
    module = s.asset("Stone approach")
    track_module(s)
    deck = s.asset("Deck and running rails")
    for y in range(-300, 301, 12):
        if not START < y < END:
            put(module, p(TRACK_X, y))
        put(deck, p(TRACK_X, y))
    catenary(s)
    mast = s.asset("Overhead contact line")
    for y in range(-300, 300, 24):
        put(mast, p(TRACK_X, y))
    red_span(s)
    tunnel(s)
    portal = s.asset("Tunnel approach")
    put(portal, p(TRACK_X, PORTAL))
    put(portal, p(TRACK_X, -PORTAL), pi)
