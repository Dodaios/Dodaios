"""Elevated forest railway, switchback platforms and the estuary launch."""

from math import atan2, pi

from redwood_land import WALK, UP, frames, heading, shade, strip, v
from redwood_survey import (
    PITCH,
    QUARTER,
    RAIL,
    SAMPLES,
    SOUNDINGS,
    STATIONS,
    TIDE,
    ferry_point,
    rail_point,
)
from stations_kit import xf
from redwood_riders import passenger, saloon

PALETTE = {
    "ivory": ((0.802, 0.769, 0.653), "paint", 0.273, 0.22),
    "persimmon": ((0.912, 0.179, 0.037), "paint", 0.259, 0.32),
    "lagoon": ((0.016, 0.246, 0.253), "paint", 0.349, 0.31),
    "smoke": ((0.017, 0.041, 0.046), "metal", 0.165, 0.28),
    "copper": ((0.458, 0.194, 0.074), "metal", 0.32, 0.71),
    "guide": ((0.307, 0.311, 0.279), "stone", 0.74),
    "silver": ((0.446, 0.496, 0.473), "metal", 0.26, 0.79),
    "headlight": ((0.785, 0.882, 1.0), "glow", 0.32, 0.0, 4.7),
    "waylight": ((1.0, 0.52, 0.118), "glow", 0.49, 0.0, 2.11),
    "reed": ((0.337, 0.398, 0.103), "leaf", 0.481),
}
BOARD = RAIL + 0.678
PLAZA = WALK + 0.006


def handrail(b, a, end, steps, height=1.09):
    """Continuous brass edge above a fine stainless cable infill."""
    a, end = v(*a), v(*end)
    for i in range(steps + 1):
        p = a.lerp(end, i / steps)
        b.rod(p - UP * 0.054, p + UP * height, 0.034, "bronze", n=5)
    for dz, r, key in (
        (height, 0.054, "beam"),
        (0.72 * height, 0.013, "silver"),
        (0.36 * height, 0.013, "silver"),
    ):
        b.rod(a + UP * dz, end + UP * dz, r, key, n=6)


def flight(b):
    h = (BOARD - PLAZA) / 44
    for j in range(2):
        x, y = (-1.63, 10.99) if j == 0 else (-8.23, 8.48)
        s = 2 * j - 1
        z = PLAZA + h * 22 * j
        for i in range(22):
            p = x + s * (i + 0.5) * 0.30
            q = z + h * (i + 1)
            b.box((p, y, q - 0.128), (0.298, 2.38, 0.256), "dune")
            b.box((p - 0.127 * s, y, q + 0.003), (0.031, 2.363, 0.012), "beam")
        for side in (-1, 1):
            a, c = y + side * 1.092, y + side * 0.842
            handrail(b, (x, a, z + h), (x + 6.6 * s, a, z + 22 * h), 6)
            b.rod(
                (x, c, z - 0.211),
                (x + s * 6.6, c, z + 22 * h - 0.223),
                0.164,
                "bronze",
                n=6,
            )
    mid = PLAZA + 22 * h
    b.box((-9.31, 9.712, mid - 0.166), (2.18, 4.954, 0.316), "cloud")
    handrail(b, (-10.31, 7.36, mid), (-10.31, 12.08, mid), 4)
    for y in (7.36, 12.08):
        handrail(b, (-10.32, y, mid), (-8.26, y, mid), 2)
        b.cyl((-9.21, y, mid / 2), 0.192, mid + 1.01, "wood", n=8)
    b.box((-0.69, 7.836, BOARD - 0.187), (1.916, 3.717, 0.358), "chalk")
    handrail(b, (-1.61, 9.585, BOARD), (0.201, 9.585, BOARD), 2)
    handrail(b, (0.205, 9.53, BOARD), (0.205, 5.977, BOARD), 3)
    b.cyl((-0.64, 8.6, BOARD / 2), 0.211, BOARD + 0.987, "beam", n=8)


def station(b):
    """The lift and upper landing both open onto the inward platform."""
    b.box((0, 7.551, PLAZA - 0.16), (27.305, 12.81, 0.32), "dune", 2, 0.032, n=5)
    b.box((0, 3.715, BOARD - 0.244), (25.91, 4.636, 0.488), "guide", 0.08, 0.021, n=2)
    b.box((0, 1.571, BOARD + 0.003), (25.81, 0.228, 0.018), "beam")
    b.box((0, 1.423, BOARD - 0.139), (25.79, 0.084, 0.093), "waylight")
    for x in (-11.55, -6.1, -0.77, 5.8, 11.55):
        b.cyl((x, 4.309, 3.23), 0.391, 7.27, "wood", n=10)
        b.cyl((x, 4.309, 0.067), 0.51, 0.999, "slate", n=10)
        for y in (2.171, 5.074):
            b.rod((x, 4.309, 4.89), (x, y, BOARD - 0.408), 0.237, "beam", n=8)
    for x in (-12.855, 12.855):
        handrail(b, (x, 1.62, BOARD), (x, 5.931, BOARD), 3)
    for lo, hi in ((-12.745, -1.822), (0.38, 2.81), (5.93, 12.71)):
        handrail(
            b, (lo, 5.925, BOARD), (hi, 5.925, BOARD), max(2, round((hi - lo) / 2))
        )
    flight(b)
    b.box((4.36, 7.42, 5.196), (2.92, 2.943, 11.418), "glass")
    b.box((4.36, 7.42, 10.93), (3.313, 3.27, 0.271), "wood", 0.185, n=2)
    for x in (2.894, 5.826):
        for y in (5.949, 8.883):
            b.box((x, y, 5.17), (0.217, 0.206, 11.252), "beam")
    for z, side in ((PLAZA, 1), (BOARD, -1)):
        for dx in (-0.556, 0.556):
            b.box(
                (4.36 + dx, 7.42 + side * 1.483, z + 1.239),
                (1.102, 0.089, 2.491),
                "lagoon",
            )
            b.box(
                (4.36 + dx, 7.42 + side * 1.537, z + 1.552),
                (0.828, 0.042, 1.137),
                "smoke",
            )
        b.box((4.36, 7.42 + side * 1.501, z + 2.613), (2.618, 0.122, 0.088), "waylight")
    # Cantilevered wings line up with the shelter columns without crossing the train.
    for x in (-11.27, -5.62, 0, 5.62, 11.27):
        b.cyl((x, 5.284, BOARD + 1.671), 0.125, 3.404, "wood", n=8)
        b.rod((x, 5.284, BOARD + 2.023), (x, 2.784, BOARD + 3.478), 0.103, "beam", n=7)
        b.rod((x, 5.667, BOARD + 3.32), (x, 1.53, BOARD + 3.739), 0.112, "wood", n=7)
    for j in range(16):
        y = 1.68 + j * 0.27
        z = BOARD + 3.827 - (y - 1.68) * 0.101
        b.box(
            (0, y, z),
            (25.752, 0.264, 0.098),
            "ivory" if j % 5 == 1 else "beam",
            rot=(-0.101, 0, 0),
        )
    for y in (1.477, 5.844):
        z = BOARD + 3.811 - (y - 1.68) * 0.101
        b.box((0, y, z), (25.834, 0.158, 0.234), "lagoon")
    b.box((0, 2.11, BOARD + 3.697), (25.1, 0.10, 0.079), "glow")
    for x in (-8.55, -2.83, 2.84, 8.58):
        for off in (-0.777, 0.777):
            b.box((x + off, 4.944, BOARD + 0.212), (0.13, 0.497, 0.43), "bronze")
        b.box((x, 4.937, BOARD + 0.445), (2.21, 0.57, 0.084), "wood", 0.079, n=2)


def viaduct(b, path):
    # The upper and return surfaces are modelled separately from the train wheels.
    for material, section in (
        (
            "guide",
            (
                (-1.37, -0.226),
                (-1.31, -0.59),
                (-0.7, -0.744),
                (-0.56, -1.284),
                (0.56, -1.284),
                (0.7, -0.744),
                (1.31, -0.59),
                (1.37, -0.226),
            ),
        ),
        ("slate", ((-1.37, -0.226), (1.37, -0.226))),
    ):
        strip(
            b,
            [[p + n * x + UP * z for x, z in section] for p, _, n in path],
            material,
            reverse=material == "guide",
        )
    for s in (-1, 1):
        for material, x, z, width, h in (
            ("silver", 0.725, 0, 0.113, 0.237),
            ("copper", 1.321, -0.162, 0.121, 0.241),
            ("waylight", 1.371, -0.316, 0.052, 0.059),
        ):
            row = [
                (s * x + dx, z + dz)
                for dx, dz in (
                    (-0.5 * width, 0),
                    (0.5 * width, 0),
                    (0.5 * width, -h),
                    (-0.5 * width, -h),
                    (-0.5 * width, 0),
                )
            ]
            strip(
                b,
                [[p + n * xx + UP * zz for xx, zz in row] for p, _, n in path],
                material,
            )


def pier(b):
    b.cyl((0, 0, 0.107), 0.713, 1.377, "slate", n=10)
    b.lathe(
        (0, 0, 0),
        ((0.52, 0.563), (2.75, 0.376), (4.65, 0.428), (5.348, 0.697)),
        "guide",
        n=10,
    )
    for s in (-1, 1):
        b.rod((0, 0, 3.399), (1.731 * s, 0, 5.534), 0.228, "wood", n=8)
    b.cyl((0, 0, 2.73), 0.406, 0.156, "copper", n=10)


def carriage(b, cab):
    # The local negative Y axis is forward.
    for y in (-2.43, 2.43):
        for x in (-0.725, 0.725):
            b.cyl((x, y, 0.261), 0.262, 0.193, "slate", rot=(0, pi / 2, 0), n=14)
        b.box((0, y, 0.395), (1.936, 1.302, 0.344), "bronze", 0.167, n=2)
    saloon(b, cab)
    if cab:
        for x in (-0.744, 0.744):
            b.panel((x, -3.551, 0.932), (0.426, 0.125, 0.129), "headlight", 0.058, n=4)
        b.box((0, -3.449, 2.453), (1.581, 0.117, 0.37), "smoke", 0.035, n=2)
        b.panel((0, -3.536, 2.282), (1.428, 0.094, 0.151), "waylight", 0.061, n=3)
    else:
        for y in (-3.576, 3.576):
            b.box((0, y, 1.649), (1.759, 0.473, 1.978), "ink", 0.084, n=2)


def launch(b):
    for x in (-1.043, 1.043):
        # Slender double hulls descend through the moving water surface.
        b.lathe(
            (x, 0, 0),
            ((-0.56, 0.21), (-0.1, 0.43), (0.429, 0.477), (0.555, 0.373)),
            "lagoon",
            n=20,
            oval=8.33,
        )
    b.box((0, 0, 0.603), (3.19, 7.37, 0.218), "ivory", 0.802, 0.038, n=5)
    for i in range(21):
        b.box((0, (i - 10) * 0.308, 0.731), (2.996, 0.302, 0.058), "beam")
    b.box((0, -1.957, 1.154), (2.19, 1.209, 0.806), "ivory", 0.196, n=3)
    b.box((0, -1.957, 1.81), (2.111, 1.164, 0.632), "glass", 0.112, n=3)
    for s in (-1, 1):
        for y in (-2.53, -1.37, 2.431):
            b.rod((s * 1.093, y, 0.67), (s * 1.03, y, 2.343), 0.049, "bronze", n=7)
        handrail(b, (s * 1.489, -2.79, 0.713), (s * 1.489, 2.763, 0.713), 6, 0.74)
        for j in range(4):
            y = j * 0.891 - 0.69
            b.box((s * 0.832, y, 0.911), (0.421, 0.333, 0.314), "lagoon")
            b.box((s * 0.832, y, 1.081), (0.728, 0.493, 0.122), "ivory", 0.081, n=2)
            b.box(
                (s * 0.832, y + 0.21, 1.216),
                (0.712, 0.093, 0.37),
                "persimmon",
                0.036,
                n=2,
            )
            if (s, j) in ((-1, 0), (-1, 2), (-1, 3), (1, 1), (1, 3)):
                with b.at((s * 0.832, y, 1.142)):
                    glance = (-0.17 if j == 0 else 0.19 if j == 2 else 1.18) * s
                    passenger(b, glance, "persimmon" if j % 2 else "lagoon", j == 2)
    b.box((0, -0.071, 2.371), (2.798, 5.437, 0.132), "ivory", 0.417, 0.031, n=4)
    for j in range(5):
        b.box((0, -2.06 + j * 0.994, 2.462), (2.296, 0.935, 0.056), "smoke", 0.064, n=2)
    b.cyl((0.745, 0.742, 2.651), 0.043, 0.416, "silver", n=8)
    b.cyl((0.745, 0.742, 2.891), 0.071, 0.102, "headlight", n=8)


def moving(site, name, at, mesh, make, rot=0.0):
    pivot = site.anchor(name, at, move=name)
    item = site.instance(mesh, xf(rot=rot), make)
    item.parent = pivot


def transit(site):
    site.section("Arroyo line")
    for key, spec in PALETTE.items():
        site.palette[key] = shade(key, *spec)
    path = frames(
        [v(*rail_point(i * 4 * QUARTER / SAMPLES), RAIL) for i in range(SAMPLES)]
    )
    site.instance("Arroyo guideway", xf(), lambda b: viaduct(b, path))
    for i, (p, t, n) in enumerate(path):
        site.anchor(f"Grove_{i:03}", xf(p))
        if i % 10 == 5:
            site.instance("Forked railway pier", xf((p.x, p.y, 0), heading(t)), pier)
    for j, (x, y) in enumerate(STATIONS):
        site.instance("Forest line interchange", xf((x, y, 0), j * pi / 2), station)
    for j, c in enumerate("ABCDEF"):
        s = (1 - j % 3) * PITCH + (j // 3) * 2 * QUARTER
        dx, dy = (a - b for a, b in zip(rail_point(s + 0.1), rail_point(s - 0.1)))
        at = xf((*rail_point(s), RAIL), atan2(dy, dx) + pi / 2)
        cab = j % 3 != 1
        moving(
            site,
            "GroveCab" + c,
            at,
            "Arroyo cab" if cab else "Arroyo trailer",
            lambda b: carriage(b, cab),
            pi if j % 3 == 2 else 0,
        )
    site.section("Estuary ferry")
    # A single instanced spray bead, stretched along the launch velocity in play.
    site.instance(
        "Bow spray",
        xf((*ferry_point(0), TIDE)),
        lambda b: b.lathe((0, 0, 0), ((-0.011, 0.002), (0.0, 0.008), (0.011, 0.002)), "ivory", n=5),
    )
    for i in range(SOUNDINGS):
        site.anchor(f"Inlet_{i:03}", xf((*ferry_point(i), TIDE)))
    moving(site, "GroveFerry", xf((*ferry_point(0), TIDE), pi), "Solar launch", launch)
