"""Hand-built scale model exhibition with barrel-vaulted station and rolling stock."""

from __future__ import annotations

from math import cos, pi, sin
from random import Random

from campus_geom import (
    UP,
    X,
    Y,
    arc,
    bez,
    chain,
    flat_right,
    p,
    rounded,
    samples,
)

ORIGIN = p(0, -10.51, 1.292)


def trestles(s):
    s.group = "Rail display table"
    for k in range(7):
        x = (k - 3) * 2.831
        for sign in (-1, 1):
            q = p(x, ORIGIN.y + 1.288 * sign)
            s.box(q + UP * 0.064, 0.246, 0.253, 0.128, "Mill", bevel=0.014)
            s.box(q + UP * 0.584, 0.147, 0.147, 1.17, "Soot", bevel=0.011)
            if k != 6:
                s.beam(q + UP * 0.878, q + X * 2.83 + UP * 0.878, 0.086, 0.117, "Soot")
            if k in (0, 6):
                s.beam(
                    q + UP * 0.153,
                    q - Y * 1.824 * sign + UP * 1.141,
                    0.089,
                    0.073,
                    "Mill",
                )
        if k == 6:
            continue
        center = p(x + 1.411, ORIGIN.y)
        if k % 3 != 1:
            s.box(center + UP * 0.437, 2.472, 2.397, 0.798, "Walnut", bevel=0.034)
            for door in (-1, 1):
                a = center + X * door * 0.608 - Y * 1.212
                s.box(a + UP * 0.444, 1.193, 0.046, 0.733, "Honey", bevel=0.014)
                s.box(
                    a + UP * 0.691 - Y * 0.043, 0.32, 0.053, 0.029, "Brass", bevel=0.008
                )
        else:
            for z in (0.131, 0.439, 0.778):
                s.box(center + UP * z, 2.675, 2.446, 0.057, "Rift oak")
                for i in range(4):
                    q = center + p((i - 1.5) * 0.618, -0.834, z + 0.128)
                    s.box(q, 0.529, 0.675, 0.198, "Pewter", bevel=0.016)
                    s.box(q - Y * 0.352, 0.278, 0.029, 0.068, "Porcelain")
    s.box(
        ORIGIN - UP * 0.119,
        18.534,
        3.407,
        0.227,
        "Walnut",
        r=0.182,
        bevel=0.024,
        steps=6,
    )
    s.box(ORIGIN - UP * 0.035, 18.361, 3.236, 0.071, "Peat", r=0.114, bevel=0.012)
    lip = [ORIGIN + p(x, y) for x, y in rounded(18.451, 3.31, 0.154, 6)]
    s.band(lip, 0.117, 0.121, "Mill", dz=-0.024, loop=True, bevel=0.013)
    s.band(lip, 0.027, 0.029, "Guide light", dx=0.041, dz=-0.094, loop=True)
    s.band(lip, 0.029, 0.081, "Brass", dz=0.063, loop=True, bevel=0.008)
    s.film(lip, 0.092, 0.369, "Station glass", loop=True)
    s.band(lip, 0.028, 0.021, "Mill", dz=0.377, loop=True)
    for i in range(-5, 6):
        for sign in (-1, 1):
            q = ORIGIN + p(i * 1.782, sign * 1.655)
            s.rod(q, q + UP * 0.383, 0.012, "Brass", 6)


def track(s, line, loop=False, sleepers=0):
    s.band(line, 0.269, 0.034, "Basalt", dz=0.016, loop=loop)
    for dx in (-0.071, 0.071):
        s.band(line, 0.016, 0.034, "Nickel", dx=dx, dz=0.052, loop=loop)
    if sleepers:
        pts = samples([*line, line[0]] if loop else line, sleepers)
        for q, b in zip(pts, pts[1:]):
            side = flat_right(b - q)
            at = q + UP * 0.034
            s.beam(at - side * 0.125, at + side * 0.125, 0.039, 0.023, "Walnut")


def shed(s):
    s.group = "Rail display glass shed"
    q = ORIGIN + p(4.102, 0.484)
    half = 2.533
    s.box(q + UP * 0.056, 5.569, 0.216, 0.108, "Porphyry", bevel=0.014)
    for side in (-1, 1):
        s.box(q + Y * side * 0.093 + UP * 0.115, 5.39, 0.022, 0.021, "Ochre")
    # The model station's skylight is a true rolled glazing section.
    profile = [
        (0.647 * cos(a), 0.585 + 0.649 * sin(a))
        for a in (i * pi / 22 for i in range(23))
    ]
    s.sweep([q - X * half, q + X * half], profile, "Rooflight", open_profile=True)
    for i in range(13):
        x = (i / 6 - 1) * half
        for side in (-1, 1):
            foot = q + p(x, side * 0.648)
            s.rod(foot, foot + UP * 0.603, 0.024, "Soot", 6)
            s.disc(foot + UP * 0.057, 0.039, 0.093, "Oxide", 8)
        line = [q + p(x, -u, z) for u, z in profile]
        for a, b in zip(line, line[1:]):
            s.beam(a, b, 0.022, 0.024, "Oxide" if i % 3 else "Soot")
    for span in range(0, 23, 4):
        u, z = profile[span]
        s.beam(q + p(-half, -u, z), q + p(half, -u, z), 0.023, 0.024, "Soot")
    s.beam(q + p(-half, 0, 1.237), q + p(half, 0, 1.237), 0.074, 0.042, "Oxide")
    for side in (-1, 1):
        s.beam(
            q + p(-half, side * 0.647, 0.588),
            q + p(half, side * 0.647, 0.588),
            0.045,
            0.049,
            "Soot",
        )
        s.beam(
            q + p(-half, side * 0.646, 0.548),
            q + p(half, side * 0.646, 0.548),
            0.021,
            0.02,
            "Rail light",
        )
    for i in range(8):
        s.disc(q + p((i - 3.5) * 0.597, 0, 0.689), 0.051, 0.061, "Opal", 8)
        s.rod(
            q + p((i - 3.5) * 0.597, 0, 0.704),
            q + p((i - 3.5) * 0.597, 0, 1.228),
            0.009,
            "Soot",
            5,
        )


def train(s, at, length, paint, lead):
    s.box(at + UP * 0.179, length, 0.253, 0.092, "Soot", r=0.043, bevel=0.008)
    s.box(at + UP * 0.318, length + 0.017, 0.286, 0.253, paint, r=0.047, bevel=0.016)
    s.box(at + UP * 0.458, length - 0.026, 0.271, 0.071, "Nickel", r=0.058, bevel=0.016)
    for side in (-1, 1):
        s.box(
            at + Y * side * 0.143 + UP * 0.262,
            length - 0.052,
            0.008,
            0.024,
            "Porcelain",
        )
        for k in range(7):
            x = (k - 3) * length * 0.126
            q = at + p(x, side * 0.144, 0.369)
            s.box(q, 0.099, 0.009, 0.093, "Rail light" if k % 3 else "Opal", r=0.004)
        for offset in (-0.391, -0.284, 0.284, 0.391):
            q = at + p(length * offset, side * 0.087, 0.129)
            s.rod(q - Y * 0.034, q + Y * 0.034, 0.059, "Iron", 10)
            s.rod(q - Y * 0.038, q + Y * 0.038, 0.026, "Nickel", 8)
    if lead:
        q = at - X * length * 0.501
        s.box(q + UP * 0.342, 0.021, 0.201, 0.117, "Ink", r=0.009)
        for side in (-1, 1):
            q1 = q + p(-0.017, 0.082 * side, 0.235)
            s.rod(q1, q1 - X * 0.016, 0.026, "Opal", 8)
        s.box(at + UP * 0.507, 0.351, 0.198, 0.051, "Mill", bevel=0.008)
        for sign in (-1, 1):
            q = at + p(sign * 0.148, 0, 0.529)
            s.beam(q, q + p(-sign * 0.112, 0, 0.091), 0.016, 0.009, "Oxide")
        s.box(at + UP * 0.623, 0.142, 0.112, 0.009, "Pewter")
    s.box(at + X * (length * 0.5) + UP * 0.176, 0.083, 0.086, 0.041, "Mill")


def depot(s):
    s.group = "Rail display depot"
    rng = Random(803)
    for i in range(7):
        x = -6.688 + i * 1.126
        q = ORIGIN + p(x, 0.207)
        w = rng.uniform(0.593, 0.958)
        h = rng.uniform(0.291, 0.609)
        s.box(q + UP * h * 0.5, w, 0.493, h, f"Kiln {i % 6}", bevel=0.007)
        for j in range(4):
            s.box(
                q + p((j - 1.5) * w * 0.222, -0.248, h * 0.574),
                0.084,
                0.019,
                h * 0.314,
                "Opal",
            )
        for sign in (-1, 1):
            s.beam(
                q + p(0, 0.271 * sign, h),
                q + p(0, 0, h + 0.153),
                w + 0.072,
                0.034,
                "Slate",
            )
        if i % 3 == 0:
            s.box(q + p(0.161, 0.035, h + 0.165), 0.074, 0.096, 0.264, "Brick red")
    # Tiny signal lights, concrete cuttings and vegetation at the trackside.
    for i in range(12):
        at = ORIGIN + p(-7.448 + i * 1.319, -0.968)
        s.rod(at, at + UP * 0.519, 0.013, "Soot", 5)
        s.beam(at + UP * 0.503, at + UP * 0.503 - Y * 0.238, 0.021, 0.017, "Mill")
        s.disc(at + UP * 0.494 - Y * 0.223, 0.026, 0.037, "Opal", 8)
    for _ in range(91):
        q = ORIGIN + p(rng.uniform(-7.322, 7.355), rng.choice((-0.967, 1.101)))
        h = rng.uniform(0.144, 0.332)
        s.rod(q, q + UP * (h * 0.71), 0.017, "Chestnut", 5)
        s.disc(
            q + UP * (h * 0.739),
            0.094,
            h * 0.74,
            rng.choice(("Olive", "Bottle", "Sage")),
            7,
            0.013,
        )


def build(s):
    s.finish("Signal blue", (0.026, 0.11, 0.214), "paint", 0.284, 0.268)
    s.finish("Brick red", (0.442, 0.048, 0.019), "paint", 0.312, 0.239)
    trestles(s)
    s.group = "Rail display lines"
    for r in (1.358, 0.778):
        east = arc(ORIGIN + X * 7.52, r, -pi / 2, pi / 2, 34)
        west = arc(ORIGIN - X * 7.52, r, pi / 2, pi * 1.5, 34)
        track(s, [*east, *west], True, 233)
    track(
        s,
        chain(
            bez(
                ORIGIN + p(-7.371, -0.778),
                ORIGIN + p(-3.833, -0.778),
                ORIGIN + p(-2.486, -0.364),
                ORIGIN + p(-0.216, -0.364),
                29,
            ),
            bez(
                ORIGIN + p(-0.216, -0.364),
                ORIGIN + p(0.874, -0.364),
                ORIGIN + p(1.218, 0.174),
                ORIGIN + p(2.327, 0.174),
                16,
            ),
            [ORIGIN + p(2.327, 0.174), ORIGIN + p(6.775, 0.174)],
        ),
        sleepers=73,
    )
    shed(s)
    depot(s)
    s.group = "Rail display carriages"
    for start, y, paint in (
        (-2.807, -1.358, "Signal blue"),
        (-5.227, 0.778, "Brick red"),
    ):
        for i in range(4):
            train(s, ORIGIN + p(start + 1.32 * i, y), 1.248, paint, i == 0)
