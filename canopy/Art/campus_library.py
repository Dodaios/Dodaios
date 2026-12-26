"""Louvred oak backdrop, raised geometric lettering, books and ceramics."""

from __future__ import annotations

from math import cos, pi, sin, tau
from random import Random

from campus_geom import UP, arc, bez, chain, circle, offset_path, p, ringskin, rounded

COVERS = (
    "Ocean",
    "Merlot",
    "Canvas",
    "Ochre",
    "Olive",
    "Honey",
    "Sage",
    "Chestnut",
    "Porcelain",
    "Ink",
    "Walnut",
    "Paprika",
    "Canvas",
    "Pages",
    "Basalt",
)


def lathe(s, at, profile, finish, n=20):
    rings = [[at + p(x, y, z) for x, y in circle(r, n)] for z, r in profile]
    ringskin(s.mesh(finish), rings, reverse=True, smooth=True)


def vase(s, at, height=0.28, finish="Porcelain", variation=0):
    options = [
        (
            (0, 0.19),
            (0.03, 0.24),
            (0.22, 0.31),
            (0.49, 0.34),
            (0.68, 0.25),
            (0.79, 0.12),
            (0.98, 0.11),
            (1, 0.13),
        ),
        (
            (0, 0.22),
            (0.08, 0.27),
            (0.26, 0.26),
            (0.50, 0.21),
            (0.68, 0.22),
            (0.95, 0.26),
            (1, 0.25),
        ),
        (
            (0, 0.17),
            (0.08, 0.25),
            (0.29, 0.30),
            (0.49, 0.29),
            (0.58, 0.13),
            (0.96, 0.105),
            (1, 0.12),
        ),
    ]
    curve = options[variation % len(options)]
    lathe(s, at, [(z * height, r * height) for z, r in curve], finish, 16)
    s.disc(at + UP * (height + 0.001), height * curve[-1][1] * 0.77, 0.002, "Ink", 16)


def stacked_book(s, at, w, d, h, color, angle=0):
    s.box(at + UP * (h / 2), w - 0.012, d - 0.019, h - 0.010, "Pages", angle)
    for dz in (0.003, h - 0.003):
        s.box(at + UP * dz, w, d, 0.006, color, angle)
    s.box(
        at + p(sin(angle), -cos(angle)) * (d / 2 - 0.006) + UP * h * 0.5,
        w,
        0.012,
        h - 0.012,
        color,
        angle,
    )


def books(s, rng, at, available):
    x = 0.0
    while x + 0.066 < available:
        width = min(rng.uniform(0.028, 0.088), available - x - 0.004)
        h = rng.uniform(0.199, 0.388)
        d = rng.uniform(0.161, 0.258)
        q = at + p(x + width / 2, rng.uniform(-0.015, 0.057), 0)
        finish = rng.choice(COVERS)
        s.box(q + UP * h * 0.5, width, d, h, finish)
        s.polygon(
            [
                q + p(-width * 0.38, -d * 0.445, h + 0.001),
                q + p(width * 0.38, -d * 0.445, h + 0.001),
                q + p(width * 0.38, d * 0.463, h + 0.001),
                q + p(-width * 0.38, d * 0.463, h + 0.001),
            ],
            "Pages",
        )
        if rng.random() < 0.72:
            for z in (h * 0.21, h * 0.72):
                s.box(q + p(0, -d * 0.501, z), width * 0.71, 0.003, 0.012, "Champagne")
        x += width + 0.006
    return x


def shelving(s, left, count, bay_width, face_y, n=5, spacing=0.493, seed=111):
    """Populate shelves behind the front plane of the millwork."""
    rng = Random(seed)
    depth = 0.408
    height = 0.726 + n * spacing + 0.11
    s.box(
        p(left + count * bay_width / 2, face_y + 0.372, (height - 0.116) * 0.5),
        count * bay_width - 0.022,
        0.062,
        height - 0.116,
        "Walnut",
        bevel=0.014,
    )
    for col in range(count + 1):
        x = left + bay_width * col
        s.box(
            p(x, face_y + depth * 0.42, (height + 0.63 - 0.116) * 0.5),
            0.059,
            depth,
            height - 0.63 - 0.116,
            "Pine",
            bevel=0.007,
        )
        if col == count:
            continue
        mid = x + bay_width * 0.5
        s.box(
            p(mid, face_y + 0.20, 0.375),
            bay_width - 0.011,
            0.439,
            0.634,
            "Chestnut",
            bevel=0.009,
        )
        for side in (-1, 1):
            s.box(
                p(mid + side * bay_width * 0.247, face_y - 0.032, 0.371),
                bay_width * 0.493,
                0.049,
                0.563,
                "Honey",
                bevel=0.009,
            )
            s.box(
                p(mid + side * 0.087, face_y - 0.077, 0.49),
                0.021,
                0.036,
                0.153,
                "Brass",
                bevel=0.005,
            )
        s.box(
            p(mid, face_y + 0.16, 0.718), bay_width, 0.525, 0.079, "Birch", bevel=0.009
        )
        for j in range(n):
            z = 0.756 + j * spacing
            s.box(
                p(mid, face_y + 0.146, z + spacing - 0.029),
                bay_width - 0.043,
                depth,
                0.054,
                "Pine",
                bevel=0.007,
            )
            s.box(
                p(mid, face_y - 0.016, z + spacing - 0.058),
                bay_width - 0.105,
                0.023,
                0.014,
                "Lightstrip",
            )
            q = p(x + 0.056, face_y + 0.108, z)
            clear = bay_width - 0.115
            if (j * 7 + col * 13) % 9 in (0, 2):
                # Alternating object bays break the book rhythm.
                books(s, rng, q, clear * 0.40)
                vase(
                    s,
                    q + p(clear * 0.57, 0),
                    rng.uniform(0.24, 0.37),
                    rng.choice(COVERS),
                    j + col,
                )
                vase(
                    s,
                    q + p(clear * 0.79, 0.04),
                    rng.uniform(0.19, 0.32),
                    "Porcelain",
                    j + 1,
                )
            elif (j + col) % 3 == 0:
                stack = q + p(0.225, 0.012)
                for k in range(rng.randint(2, 5)):
                    h = rng.uniform(0.038, 0.063)
                    stacked_book(
                        s,
                        stack,
                        rng.uniform(0.285, 0.363),
                        0.246,
                        h,
                        rng.choice(COVERS),
                        rng.uniform(-0.11, 0.11),
                    )
                    stack += UP * h
                books(s, rng, q + p(0.49, 0), clear - 0.49)
            else:
                fraction = rng.uniform(0.37, 0.66)
                books(s, rng, q, clear * fraction)
                books(
                    s,
                    rng,
                    q + p(clear * fraction + 0.092, 0),
                    clear * (1 - fraction) - 0.092,
                )
    s.box(
        p(left + count * bay_width / 2, face_y + 0.180, height - 0.062),
        count * bay_width + 0.135,
        0.572,
        0.124,
        "Pine",
        bevel=0.015,
    )


def strokes(ch):
    """Centre lines of a purpose-drawn geometric display alphabet."""
    if ch == "D":
        return 0.746, [
            ([p(0, 0), *arc(p(0.246, 0.50), 0.50, -pi / 2, pi / 2, 24), p(0, 1)], True)
        ]
    if ch == "O":
        return 1.0, [(arc(p(0.5, 0.5), 0.5, 0, tau, 44)[:-1], True)]
    if ch == "A":
        return 0.898, [
            ([p(0, 0), p(0.449, 1), p(0.898, 0)], False),
            ([p(0.154, 0.342), p(0.744, 0.342)], False),
        ]
    if ch == "I":
        return 0.03, [([p(0.015, 0), p(0.015, 1)], False)]
    if ch == "S":
        return 0.692, [
            (
                chain(
                    bez(
                        p(0.664, 0.859),
                        p(0.52, 1.08),
                        p(0.069, 1.045),
                        p(0.046, 0.792),
                        14,
                    ),
                    bez(
                        p(0.046, 0.792),
                        p(0.014, 0.494),
                        p(0.637, 0.562),
                        p(0.655, 0.267),
                        16,
                    ),
                    bez(
                        p(0.655, 0.267),
                        p(0.681, -0.057),
                        p(0.14, -0.080),
                        p(0, 0.134),
                        14,
                    ),
                ),
                False,
            )
        ]
    raise ValueError(ch)


def lettering(s):
    letters = [strokes(ch) for ch in "DODAIOS"]
    scale = 1.132
    tracking = 0.327
    x = (
        -(sum(width * scale for width, _ in letters) + tracking * (len(letters) - 1))
        * 0.5
    )
    for width, lines in letters:
        for index, (line, loop) in enumerate(lines):
            side = offset_path(line, 1, loop=loop)
            for finish, y, w, thick in (
                ("Brass", 20.449, 0.128, 0.126),
                ("Porcelain", 20.361, 0.105, 0.101),
            ):
                shape = rounded(w, thick, 0.009, 1)
                rings = []
                for a, b in zip(line, side):
                    base = a * scale
                    rings.append(
                        [
                            p(x + q.x, y - d + index * 0.007, 5.103 + q.y)
                            for u, d in shape
                            for q in (base + (b - a) * u,)
                        ]
                    )
                ringskin(s.mesh(finish), rings, loop=loop)
        x += width * scale + tracking


def wall(s):
    s.group = "Library oak lining"

    # A softly cambered crown follows the canopy while the sign stays level.
    def top(x):
        return 7.916 + 0.054 * x + 0.171 * sin(x * 0.436)

    rng = Random(21)
    n = 153
    pitch = 0.126
    x0 = -(n * pitch) / 2
    rail = []
    for i in range(n):
        x = x0 + pitch * (i + 0.5)
        z = top(x)
        h = z - 0.06
        tone = rng.choice(
            ("Honey", "Honey", "Honey", "Honey", "Pine", "Honey", "Honey")
        )
        s.box(p(x, 20.822, h / 2), pitch + 0.0001, 0.532, h, "Chestnut")
        s.box(p(x, 20.541, z / 2), pitch - 0.011, 0.069, z, tone, bevel=0.006)
        rail.append(p(x, 20.433, z))
    s.band(rail, 0.289, 0.099, "Birch", dz=-0.046, bevel=0.016)
    s.band(rail, 0.043, 0.039, "Lightstrip", dx=0.097, dz=-0.094)
    for sign in (-1, 1):
        s.box(
            p(sign * 9.67, 20.797, top(sign * 9.67) / 2),
            0.148,
            0.663,
            top(sign * 9.67),
            "Honey",
            bevel=0.021,
        )
    s.group = "Library wordmark"
    lettering(s)
    s.group = "Open stacks"
    shelving(s, -7.75, 10, 1.55, 20.064, n=6, spacing=0.503)
    for q in (p(-6.48, 20.194, 3.854), p(5.81, 20.204, 3.854)):
        vase(s, q, 0.389, "Sage", 1)
        vase(s, q + p(0.271, 0.002), 0.307, "Porcelain", 2)


def build(s):
    wall(s)
