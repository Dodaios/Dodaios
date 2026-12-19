"""An accessible tidal landing, boat racks and sheltered street furniture."""

from math import cos, pi, sin, tau
from random import Random

from redwood_blocks import avenue
from redwood_land import SOIL, UP, heading, v
from redwood_survey import PIER, TIDE, elevation, gangway_level
from redwood_transit import handrail
from stations_kit import xf

DECK = TIDE + 0.56


def canoe(b, key):
    """Two sheer lines rise at the narrow ends of a timber rowing skiff."""

    def rim(x, y, z):
        ring = []
        for i in range(20):
            a = tau * i / 20
            ring.append(v(x * cos(a), y * sin(a), z + 0.21 * sin(a) ** 4))
        return ring

    b.stack(
        [rim(0.147, 1.763, -0.19), rim(0.425, 2.184, 0.149), rim(0.497, 2.336, 0.306)],
        key,
        caps=False,
    )
    b.stack(
        [rim(0.497, 2.336, 0.306), rim(0.431, 2.291, 0.289), rim(0.158, 1.72, -0.161)],
        "beam",
        caps=False,
    )
    for y in (-0.883, 0.175, 0.912):
        b.box((0, y, 0.217), (0.811, 0.284, 0.064), "wood", 0.032, n=2)
    b.rod((-0.319, -1.47, 0.343), (0.294, 1.31, 0.378), 0.024, "wood", n=6)
    b.box((0.278, 1.274, 0.376), (0.149, 0.512, 0.041), "persimmon", 0.065, n=4)


def pier(b):
    # A flush approach continues from the shore promenade over the high-water line.
    b.box((PIER, -82.11, -0.547), (3.748, 16.046, 0.271), "wood", 0.123, n=2)
    for j in range(71):
        y = -90.1 - (j + 0.5) * 18.9 / 71
        b.box(
            (PIER, y, gangway_level(y) - 0.091),
            (3.719, 0.264, 0.182),
            "beam" if j % 4 else "wood",
            rot=(0.1174, 0, 0),
        )
    for s in (-1, 1):
        x = PIER + s * 1.739
        handrail(b, (x, -80, -0.411), (x, -90.1, -0.411), 5)
        handrail(b, (x, -90.17, -0.418), (x, -109, DECK), 12)
        b.rod((x, -90.1, -0.621), (x, -109.4, DECK - 0.217), 0.181, "slate", n=7)
        for y in (-87.65, -92.64, -97.63, -102.62, -107.61):
            h = gangway_level(y)
            floor = elevation(x, y)
            b.cyl(
                (x, y, (h + floor) / 2 - 0.134), 0.197, h - floor + 0.346, "slat", n=8
            )
    b.box((PIER, -111.15, DECK - 0.243), (20.36, 4.52, 0.484), "wood", 0.291, n=3)
    for s in (-1, 1):
        x = PIER + 8.49 * s
        b.box((x, -106.569, DECK - 0.191), (1.426, 5.082, 0.395), "beam", 0.139, n=2)
        b.cyl((x, -105.13, DECK + 0.047), 0.111, 0.167, "bronze", n=8)
        for off in (-1, 1):
            with b.at((x + 1.338 * off, -106.577, TIDE)):
                canoe(b, "saffron" if s == off else "persimmon")
            b.rod(
                (x, -105.13, DECK + 0.071),
                (x + 1.338 * off, -104.62, TIDE + 0.389),
                0.018,
                "dune",
                n=5,
            )
        for y in (-104.38, -108.46, -112.86):
            x0 = x + s * 0.403
            floor = elevation(x0, y)
            b.cyl(
                (x0, y, (floor + DECK) / 2 + 0.369),
                0.191,
                DECK - floor + 1.278,
                "slat",
                n=8,
            )
            b.cyl((x0, y, DECK + 1.024), 0.209, 0.101, "gold", n=8)
            b.cyl((x0, y, DECK + 1.129), 0.152, 0.136, "waylight", n=8)
    # Open-sided canopy supported on the rear edge so the gangway stays clear.
    for i in (-5.71, -2.62, 2.62, 5.71):
        x = PIER + i
        b.cyl((x, -109.321, DECK + 1.383), 0.123, 2.91, "wood", n=8)
        b.rod(
            (x, -109.312, DECK + 1.623), (x, -111.941, DECK + 3.023), 0.11, "beam", n=6
        )
        b.rod(
            (x, -109.321, DECK + 2.759), (x, -112.156, DECK + 3.107), 0.115, "beam", n=6
        )
    b.box(
        (PIER, -110.654, DECK + 3.087),
        (13.967, 3.349, 0.168),
        "ivory",
        0.264,
        rot=(-0.121, 0, 0),
        n=3,
    )
    for k in range(10):
        b.box(
            (PIER + (k - 4.5) * 1.276, -110.633, DECK + 3.206),
            (1.236, 2.902, 0.108),
            "smoke",
            rot=(-0.121, 0, 0),
        )
    for x in (-5.8, -2.9, 0, 2.9, 5.8):
        b.cyl((PIER + x, -113.387, DECK - 0.244), 0.144, 0.542, "ink", n=9)


def lamp(b):
    b.cyl((0, 0, 0.197), 0.191, 0.481, "guide", n=8)
    b.lathe((0, 0, 0), ((0.319, 0.113), (3.19, 0.084), (3.36, 0.157)), "bronze", n=8)
    b.rod((0, 0, 3.264), (0, -0.572, 3.447), 0.071, "copper", n=7)
    b.cyl((0, -0.572, 3.368), 0.283, 0.122, "bronze", n=10)
    b.cyl((0, -0.572, 3.286), 0.218, 0.069, "waylight", n=10)


def planter(b):
    r = Random(513)
    b.box((0, 0, 0.171), (2.421, 0.888, 0.403), "guide", 0.287, n=3)
    b.box((0, 0, 0.372), (2.31, 0.81, 0.068), "earth", 0.269, n=3)
    for s in (-1, 1):
        b.box((s * 0.832, -0.553, 0.17), (0.112, 0.228, 0.416), "bronze")
    b.box((0, -0.541, 0.402), (2.227, 0.373, 0.118), "beam", 0.075, n=2)
    for i in range(13):
        p = v(r.uniform(-0.993, 0.993), r.uniform(-0.196, 0.197), 0.39)
        for j in range(10):
            a = 2.4 * j + i
            d = v(cos(a), sin(a))
            s = UP.cross(d) * r.uniform(0.034, 0.091)
            q = p + UP * r.uniform(0.213, 0.419) + d * 0.127
            b.add(
                (p, q + s, q + d * 0.171 + UP * 0.11, q - s),
                [(0, 1, 2), (0, 2, 3)],
                r.choice(("leaf1", "leaf2", "reed", "willow")),
            )


def bikes(b):
    for i in range(3):
        x = (i - 1) * 0.753
        key = ("lagoon", "persimmon", "ivory")[i]
        with b.at((x, 0, 0), 0.074 * (i - 1)):
            for y in (-0.561, 0.561):
                ring = [
                    v(
                        0,
                        y + 0.326 * cos(tau * j / 17),
                        0.342 + 0.326 * sin(tau * j / 17),
                    )
                    for j in range(18)
                ]
                b.tube(ring, 0.027, "ink", n=5)
                for j in range(0, 17, 3):
                    b.rod((0, y, 0.342), ring[j], 0.009, "silver", n=3)
            for a, c in (
                ((-0.561, 0.342), (-0.39, 0.864)),
                ((-0.39, 0.864), (0.271, 0.72)),
                ((0.271, 0.72), (0.561, 0.342)),
                ((0.271, 0.72), (-0.006, 0.348)),
                ((-0.006, 0.348), (-0.561, 0.342)),
                ((-0.006, 0.348), (0.561, 0.342)),
                ((-0.006, 0.348), (0.251, 0.938)),
            ):
                b.rod((0, *a), (0, *c), 0.034, key, n=6)
            b.box((0, 0.241, 0.947), (0.212, 0.281, 0.077), "slat", 0.066, n=2)
            b.rod((0, -0.385, 0.811), (0, -0.322, 1.082), 0.025, "bronze", n=5)
            b.rod((-0.297, -0.323, 1.081), (0.297, -0.323, 1.081), 0.026, "bronze", n=5)
        for y in (0.22, 0.73):
            b.cyl((x - 0.149, y, 0.311), 0.035, 0.689, "silver", n=6)
        b.rod(
            (x - 0.149, 0.218, 0.647), (x - 0.149, 0.739, 0.647), 0.037, "silver", n=6
        )


def streets(site, plan):
    site.section("Water taxi landing")
    site.instance("Marsh landing", xf(), pier)
    for j in range(39):
        plan.reserve(PIER, -74 - j, 2.06)
    for i in range(-10, 11, 2):
        plan.reserve(PIER + i, -108, 5.51)
    site.section("Street furniture")
    for outer in (False, True):
        for j in range(0, 320, 3):
            p = v(*avenue(j, outer))
            t = (v(*avenue(j + 0.5, outer)) - v(*avenue(j - 0.5, outer))).normalized()
            n = UP.cross(t) * (1 if outer else -1)
            key, fn, radius = (
                ("Way light", lamp, 0.389)
                if j % 9 == 0
                else (
                    ("Cycle parking", bikes, 1.314)
                    if j % 21 == 0
                    else ("Sage seating", planter, 1.267)
                )
            )
            p += n * ((1.64 if outer else 2.12) + radius + 0.271)
            if plan.clear(p.x, p.y, radius) and abs(elevation(p.x, p.y) - SOIL) < 0.014:
                site.instance(
                    key, xf(p + UP * SOIL, heading(t) + (0 if outer else pi)), fn
                )
                plan.reserve(p.x, p.y, radius)
