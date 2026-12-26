"""Windward headlands, coast cypress and layered pine woodland for the wet circuit."""

from functools import lru_cache
from math import sin, cos, pi, tau, hypot, exp
from random import Random

import numpy as np

from pavement import joint
from redwood_land import SOIL, UP, v, ramp, terrain_at, frames, strip, heading, resample
from stations_kit import xf, bezier
from redwood_detail import rock


WATER = -5.79
COAST = {
    "Pacific": ((0.023, 0.098, 0.132), "water", 0.239, 0.228),
    "Nearshore": ((0.026, 0.146, 0.143), "water", 0.184, 0.176),
    "Wash glass": ((0.258, 0.431, 0.409), "water", 0.357, 0.141),
    "Surf": ((0.681, 0.742, 0.693), "paint", 0.468),
    "Sea mist": ((0.217, 0.334, 0.386), "stone", 0.88),
    "Sea cliff": ((0.26, 0.224, 0.183), "stone", 0.744),
    "Marin": ((0.077, 0.116, 0.097), "turf", 0.836),
    "Dune grass": ((0.342, 0.359, 0.127), "turf", 0.716),
    "Pitch": ((0.063, 0.037, 0.018), "bark", 0.775),
    "Cypress": ((0.021, 0.067, 0.039), "leaf", 0.561),
    "Cypress tip": ((0.046, 0.117, 0.051), "leaf", 0.533),
    "Pine": ((0.052, 0.128, 0.097), "leaf", 0.556),
    "Pine tip": ((0.119, 0.229, 0.146), "leaf", 0.476),
    "Thicket": ((0.079, 0.144, 0.048), "leaf", 0.648),
    "Laurel": ((0.109, 0.199, 0.073), "leaf", 0.526),
    "Oak tip": ((0.262, 0.316, 0.098), "leaf", 0.618),
    "Flax": ((0.486, 0.361, 0.129), "leaf", 0.652),
    "Windflower": ((0.804, 0.459, 0.067), "leaf", 0.523),
    "Ice plant": ((0.524, 0.092, 0.183), "leaf", 0.467),
    "Trunk": ((0.176, 0.097, 0.051), "bark", 0.781),
    "Kelp": ((0.041, 0.087, 0.071), "leaf", 0.684),
    "Marine blue": ((0.055, 0.231, 0.356), "paint", 0.299),
    "Mist blue": ((0.246, 0.427, 0.534), "paint", 0.312),
    "Seafoam": ((0.414, 0.689, 0.583), "paint", 0.347),
    "Marigold": ((1.0, 0.452, 0.028), "paint", 0.366),
    "Tomato": ((0.763, 0.092, 0.043), "paint", 0.397),
    "Wine": ((0.376, 0.057, 0.046), "paint", 0.381),
    "Canvas": ((0.848, 0.774, 0.614), "cloth", 0.669),
    "Overcast": ((0.392, 0.437, 0.461), "paint", 0.394),
    "Sail": ((0.898, 0.866, 0.773), "cloth", 0.658),
    "Lighthouse": ((0.826, 0.787, 0.707), "stone", 0.483),
    "Timber": ((0.436, 0.231, 0.128), "wood", 0.413),
    "Retaining": ((0.424, 0.367, 0.284), "stone", 0.686),
    "Limestone path": ((0.674, 0.612, 0.478), "stone", 0.688),
    "Collective": ((0.016, 0.031, 0.042), "paint", 0.338),
    "Wire": ((0.294, 0.317, 0.307), "metal", 0.37, 0.712),
    "Ivory": ((0.873, 0.806, 0.634), "paint", 0.261, 0.187),
    "Bright": ((0.934, 0.884, 0.717), "glow", 0.316, 0.009, 0.43),
}


def shore(x):
    return (
        -72.21
        + 9.168 * cos(0.073 * x + 0.614)
        + 4.173 * sin(0.106 * x - 0.69)
        - 12.392 * exp(-(((x - 62.417) / 12.527) ** 2))
        + 2.12 * sin(0.209 * x)
    )


@lru_cache(maxsize=1)
def track_knots():
    from circuit import controls

    line = [q for c in controls() for q in bezier(*(v(*k) for k in c), 16)[:-1]]
    return np.array([(q.x, q.y) for q in line])


@lru_cache(maxsize=None)
def roadside(x, y):
    """Zero under the track and its service road, one on the open hillside."""
    if abs(x) > 112 or not -80 < y < 102:
        return 1.0
    knots = track_knots()
    return ramp(21.8, 32.0, float(np.hypot(knots[:, 0] - x, knots[:, 1] - y).min()))


def park_grade(x, y):
    # The developed core, including race-control foundations, remains at a constant datum.
    edge = y - shore(x)
    slope = ramp(91.0, 144.0, max(abs(x), y))
    rise = ramp(92.0, 234.0, hypot(x * 0.949, y))
    shoulder = ramp(62.0, 92.0, abs(x)) * (1 - ramp(-9.0, 13.0, y))
    hill = (
        27.4
        + 6.11 * cos(0.044 * x + 0.059 * y)
        + 5.16 * sin(0.081 * x - 0.037 * y)
        + 3.891 * sin(0.177 * x + 0.067 * y)
        + 1.751 * cos(0.094 * x + 0.133 * y)
        + 0.901 * sin(0.381 * y - 0.214 * x)
        + 1.07 * cos(0.351 * x - 0.164 * y)
    )
    ridge = (
        4.21
        + 5.23 * sin(0.041 * x - 0.083 * y) ** 2
        + 1.81 * cos(0.228 * x + 0.157 * y)
        + 0.474 * cos(0.43 * x + 0.25 * y)
    )
    east_cap = 8.741 * exp(-(((x - 63.28) / 15.7) ** 2) - ((y + 64.1) / 11.751) ** 2)
    west_cap = 5.371 * exp(-(((x + 74.1) / 21.68) ** 2) - ((y + 57.5) / 13.729) ** 2)
    swales = ramp(52.0, 65.0, -y) * (
        1.26 + 0.689 * sin(0.193 * x - 0.364 * y) + 0.446 * sin(0.478 * x + 0.318 * y)
    ) + ramp(56.0, 84.0, abs(x)) * 1.68 * (1 - ramp(-20.0, 8.0, y)) * (
        0.5 + 0.5 * cos(0.188 * x - 0.136 * y)
    )
    # The banks start beyond the service road instead of burying its outer lane.
    grade = SOIL + rise * hill + slope * ridge
    grade += (shoulder * 2.917 + swales) * roadside(x, y)
    grade += ramp(49.0, 57.0, -y) * (east_cap + west_cap)
    # Continuous sand shelf below the Pacific avoids a terrain horizon at the coast.
    return (WATER - 9.0) * (1 - ramp(-8.0, 4.0, edge)) + grade * ramp(-8.0, 4.0, edge)


def ocean(b):
    # Irregular swells, long sightlines and glancing tide pools at the mainland.
    rows = []
    ns = []
    xs = (*range(-574, -180, 17), *range(-180, 182, 2), *range(182, 579, 17))
    shoreline = (
        -56.0,
        -58.0,
        -60.0,
        -62.0,
        -64.0,
        -66.0,
        -68.0,
        -70.0,
        -72.0,
        -74.0,
        -76.0,
        -78.0,
        -80.0,
        -82.0,
        -84.0,
        -87.0,
        -91.0,
        -96.0,
        -101.0,
        -109.0,
        -118.0,
        -132.0,
        -148.0,
        -178.0,
        -210.0,
        -260.0,
        -327.0,
        -413.0,
        -512.0,
        -641.0,
    )
    for x in xs:
        line = []
        norm = []
        for y in shoreline:
            a = 0.319 * x + 0.807 * y
            c = 0.983 * x - 0.184 * y
            h = 0.096 * sin(a) + 0.056 * sin(c) + 0.033 * sin(0.672 * x + 1.342 * y)
            line.append(v(x, y, WATER + h))
            norm.append(
                v(
                    -0.031 * cos(a) - 0.055 * cos(c),
                    -0.078 * cos(a) + 0.010 * cos(c),
                    1.0,
                )
            )
        rows.append(line)
        ns.append(norm)
    strip(b, rows, "Pacific", open_loop=True, normals=ns)
    for k in range(4):
        surf = []
        for j in range(297):
            x = -148.0 + j
            y = shore(x) - 0.871 - 2.441 * k + 0.46 * sin(0.423 * x + 0.732 * k)
            z = WATER + 0.167 + 0.071 * sin(0.33 * x - 1.6 * k)
            w = 0.166 + 0.238 * (1.0 + cos(0.847 * x + 2.271 * k))
            surf.append([v(x, y, z), v(x, y - w, z - 0.0412)])
        for j in range(0, len(surf) - 21, 13):
            m = (7 * j + k * 11) % 10
            if (j + k) % 4:
                strip(
                    b,
                    surf[j : j + 4 + m],
                    "Surf" if m > 6 else "Wash glass",
                    open_loop=True,
                )


def headlands(b):
    # The far promontories frame a marine opening to the south.
    for i, angle in enumerate((-0.256, pi + 0.36, -0.853, pi + 0.933)):
        length = 76.4 if i < 2 else 61.0
        base = (
            v(cos(angle), sin(angle)) * (222.0 + 31.0 * i)
            if i < 2
            else v(241.0 if i == 2 else -232.0, -193.2, 0.0)
        )
        path = []
        for j in range(97):
            a = tau * j / 96
            r = 1.0 + 0.117 * sin(5 * a + 2.67 * i) + 0.055 * cos(13 * a)
            elevation = (17.0 + 2.71 * i) * (
                1.0 + 0.21 * sin(5 * a) + 0.173 * cos(3 * a) - 0.286 * sin(a)
            )
            u = v(cos(a) * length, sin(a) * (37.0 + 3.81 * i))
            path.append(
                [
                    base + u * mult * r + UP * z
                    for mult, z in (
                        (1.24, WATER - 11),
                        (1.06, WATER + 1.0),
                        (0.879, elevation * 0.52),
                        (0.516, elevation * 0.873),
                        (0.131, elevation),
                    )
                ]
            )
        strip(b, path, "Sea mist" if i > 1 else "Marin", open_loop=True, reverse=True)
        b.add([row[-1] for row in path[:-1]], [tuple(range(96))], "Marin")


def fir(b, key):
    """Lean, broken whorls leave light between branches on the Pacific-facing side."""
    rng = Random(275 + key * 638)
    height = rng.uniform(9.3, 18.3)
    lean = rng.uniform(0.324, 1.42)
    b.rod((0, 0, -1.296), (lean * 0.841, 0, height * 0.861), 0.173, "Pitch", n=6)
    for j in range(9):
        z = height * (0.189 + j * 0.085 + rng.uniform(-0.027, 0.023))
        radius = height * (0.187 - 0.0148 * j) * rng.uniform(0.82, 1.214)
        x = z / height * lean
        lower = []
        shoulder = []
        for k in range(8):
            a = (k + 0.467 * j) * tau / 8.0
            u = v(cos(a), sin(a))
            tip = (
                v(x, 0, z)
                + u * radius * rng.uniform(0.47, 1.185)
                - UP * height * rng.uniform(0.007, 0.071)
            )
            lower.append(tip)
            shoulder.append(tip.lerp(v(x + 0.081, 0.0, z + height * 0.126), 0.626))
        tint = rng.choice(
            ("Pine", "Cypress", "Cypress tip", "Pine tip" if j > 6 else "Pine")
        )
        b.stack((lower, shoulder), tint, caps=False)
        b.add(
            [
                *shoulder,
                v(x + 0.166, 0, z + height * 0.144),
                v(x, 0.0, z - 0.116),
                *lower,
            ],
            [(k, (k + 1) % 8, 8) for k in range(8)]
            + [(10 + k, 9, 10 + (k + 1) % 8) for k in range(8)],
            tint,
        )


def crown(b, origin, radius, h, tone, rng, n=11):
    phase = rng.random() * tau
    rings = []
    for i, (z, r) in enumerate(
        ((-0.41, 0.481), (-0.21, 0.913), (0.073, 1.0), (0.366, 0.668), (0.496, 0.31))
    ):
        ring = []
        for k in range(n):
            angle = tau * k / n
            a = (
                r
                * radius
                * (
                    1
                    + 0.147 * sin(3 * angle + phase)
                    + 0.081 * cos(7 * angle + i * 0.793)
                )
            )
            ring.append(
                origin
                + v(
                    cos(angle) * a,
                    sin(angle) * a * 0.817,
                    h * (z + rng.uniform(-0.067, 0.067)),
                )
            )
        rings.append(ring)
    norms = []
    for i, row in enumerate(rings):
        norm = []
        for j, q in enumerate(row):
            side = row[(j + 1) % n] - row[j - 1]
            lift = rings[min(i + 1, 4)][j] - rings[max(i - 1, 0)][j]
            norm.append((side.cross(lift).normalized() + UP * 0.147).normalized())
        norms.append(norm)
    b.stack(rings, tone, norms)


def cypress(b, key):
    """Open crooked stems under interlocking, wind-sculpted canopy pillows."""
    rand = Random(53958 + key * 107)
    large = key % 2 == 0
    z = rand.uniform(4.41, 6.19) if large else rand.uniform(3.138, 4.379)
    top = v(0.76, 0.177, z)
    origin = v(0.0, 0.0, -0.592)
    b.tube(
        bezier(origin, (0.017, -0.163, 1.627), (0.341, 0.194, 2.25), top, 7),
        0.274 if large else 0.195,
        "Pitch",
        n=8,
    )
    for i in range(8):
        a = i * 2.39997 + key
        d = v(cos(a), sin(a))
        start = origin.lerp(top, 0.392 + 0.064 * i)
        end = (
            top
            + d * rand.uniform(1.47, 3.319)
            + v(1.076, 0.276, rand.uniform(-0.487, 1.894))
        )
        base = start + d * 1.345
        b.tube(
            bezier(start, base + UP * 0.863, end - UP * 1.558, end, 5),
            0.111,
            "Trunk",
            n=6,
        )
        for k in (-1, 0, 1):
            other = end + UP.cross(d) * k * 1.036 + v(0.413, 0.087, 0.287 * abs(k))
            hue = (
                rand.choice(("Cypress", "Cypress tip", "Kelp", "Pine"))
                if large
                else rand.choice(("Thicket", "Laurel", "Cypress tip", "Oak tip"))
            )
            spread = rand.uniform(0.964, 1.934)
            crown(b, other, spread, rand.uniform(0.817, 1.447), hue, rand, n=9)
            # Uneven sprays extend beyond the silhouette of the sheltered core.
            for j in range(11):
                a = j * 2.39997
                f = v(cos(a), sin(a))
                side = UP.cross(f)
                start = other + f * spread * 0.74 + UP * rand.uniform(-0.191, 0.248)
                for branch in (-1, 1):
                    tip = (
                        start
                        + f * rand.uniform(0.434, 0.741)
                        + side * branch * 0.244
                        + UP * rand.uniform(0.013, 0.271)
                    )
                    edge = (tip - start).cross(UP).normalized() * 0.169
                    mid = (start + tip) * 0.5
                    key2 = rand.choice((hue, hue, "Pine tip" if large else "Laurel"))
                    b.add(
                        (start, mid - edge, mid + UP * 0.104, mid + edge, tip),
                        [(0, 2, 1), (0, 3, 2), (1, 2, 4), (2, 3, 4)],
                        key2,
                    )


def foliage_clump(b, key):
    rng = Random(1622 * key + 1371)
    for i in range(6):
        a = i * 2.396
        q = v(cos(a), sin(a)) * (0.124 * i) + UP * rng.uniform(0.247, 0.417)
        crown(
            b,
            q,
            rng.uniform(0.38, 0.756),
            rng.uniform(0.641, 1.072),
            rng.choice(("Thicket", "Cypress tip", "Laurel", "Kelp")),
            rng,
            n=7,
        )
    for i in range(19):
        root = v(rng.uniform(-0.697, 0.677), rng.uniform(-0.54, 0.56), 0.0)
        f = v(cos(i), sin(i))
        w = UP.cross(f)
        q = root + f * 0.42 + UP * rng.uniform(0.221, 0.672)
        b.add(
            (root, root + w * 0.091, q, root + f * 0.293 + UP * 0.299),
            [(0, 1, 2), (0, 2, 3)],
            "Oak tip",
        )
        if i % 3 == 0:
            b.cyl(q, 0.04, 0.049, "Ice plant" if key % 2 else "Windflower", n=5)


def hill_trees(site):
    site.section("Pacific ridge forest")
    rng = Random(3317)
    points = []

    # Uneven tree line, in clumps split by grassy swales. Nothing inside the race apron.
    def place(x, y, size):
        if y < shore(x) + 5 or max(abs(x), y) < 94.0:
            return False
        if abs(x) > 235.0 or y > 235.0:
            return False
        if any(
            (x - px) ** 2 + (y - py) ** 2 < (0.99 * (size + s) + 0.37) ** 2
            for px, py, s in points[-45:]
        ):
            return False
        key = rng.randrange(9)
        z = terrain_at(x, y, True)
        site.instance(
            f"Coast pine {key}",
            xf(
                (x, y, z),
                rng.random() * tau,
                (size, size, size * rng.uniform(0.78, 1.13)),
            ),
            lambda b: fir(b, key),
        )
        points.append((x, y, size))
        return True

    for _ in range(137):
        angle = rng.uniform(-0.35, pi + 0.35)
        r = rng.uniform(102.0, 222.0)
        cx = r * cos(angle)
        cy = r * sin(angle)
        if max(abs(cx), cy) < 104.0:
            continue
        for j in range(rng.randrange(13, 27)):
            x = cx + rng.gauss(0.0, 9.15)
            y = cy + rng.gauss(0.0, 7.14)
            place(x, y, rng.uniform(0.589, 1.284))
    for k in range(65):
        sign = rng.choice((-1, 1))
        x = sign * rng.uniform(93.7, 117.518)
        y = rng.uniform(-51.11, 89.41)
        if y < shore(x) + 6.0:
            continue
        key = rng.randrange(5)
        site.instance(
            f"Windward cypress {key}",
            xf(
                (x, y, terrain_at(x, y, True)),
                rng.uniform(-0.431, 0.563),
                rng.uniform(0.915, 1.711),
            ),
            lambda b: cypress(b, key),
        )


def tide_gardens(site):
    site.section("Shoreline garden")
    rng = Random(9113)
    # Frame the front straight with groups of Monterey cypress. Keep the two
    # campus cameras' sight cones clear across the centre of the raceway.
    tree_sites = (
        (-75.33, -39.55),
        (-68.74, -32.25),
        (-66.71, -42.14),
        (-83.33, -17.5),
        (-59.39, -48.11),
        (-56.73, -49.59),
        (-35.6, -53.13),
        (-31.17, -54.52),
        (36.21, -55.72),
        (44.42, -56.41),
        (47.163, -49.24),
        (77.13, -38.81),
        (79.47, -34.42),
        (86.13, -33.16),
        (68.132, -26.91),
        (71.22, -31.2),
        (47.16, 71.5),
        (-57.43, 79.8),
        (63.42, 73.14),
        (-82.42, 54.15),
        (-86.2, 58.4),
        (-92.3, 61.17),
        (74.2, 57.802),
        (76.34, 61.41),
    )
    for i, (x, y) in enumerate(tree_sites):
        if -57.5 < x < 52.6 and abs(y - walk_y(x)) < 1.947:
            y += 3.441
        key = i % 5
        site.instance(
            f"Windward cypress {key}",
            xf(
                (x, y, terrain_at(x, y, True)),
                rng.uniform(-0.48, 0.61),
                rng.uniform(0.881, 1.455),
            ),
            lambda b: cypress(b, key),
        )
    for i in range(285):
        x = rng.uniform(-99.0, 102.41)
        y = shore(x) + rng.uniform(1.211, 14.4)
        if y > -48.6 and abs(x) < 55.0:
            continue
        if -57.1 < x < 53.1 and abs(y - walk_y(x)) < 3.96:
            continue
        if hypot(x - 63.28, y + 64.1) < 5.71:
            continue
        z = terrain_at(x, y, True)
        if z < WATER - 0.119:
            continue
        key = rng.randrange(4)
        pos = v(x, y, z)
        if i % 4 == 0:
            site.instance(
                f"Dune brush {key}",
                xf(pos, rng.random() * tau, rng.uniform(1.124, 2.72)),
                lambda b: foliage_clump(b, key),
            )
        else:
            rock(site, pos, rng.uniform(0.47, 2.251))
    for k in range(95):
        x = rng.uniform(-116.0, 119.0)
        y = shore(x) - rng.uniform(1.081, 17.4)
        pos = v(x, y, WATER - 0.167)
        rock(site, pos, rng.uniform(0.447, 2.241))


def lighthouse(b):
    # Tapered limewash shaft and lantern-room gallery on a rough stone plinth.
    b.cyl((0, 0, -1.641), 4.371, 3.588, "Sea cliff", n=24, b=0.132)
    b.cyl((0, 0, 0.224), 4.237, 0.219, "Retaining", n=32, b=0.057)
    b.lathe(
        (0, 0, 0),
        [
            (0.296, 2.489),
            (0.44, 2.616),
            (0.926, 2.536),
            (1.043, 2.415),
            (13.706, 1.614),
            (13.914, 1.687),
        ],
        "Lighthouse",
        n=32,
    )
    for z in (4.144, 10.367):
        r = 2.415 - (z - 1.043) * 0.06326
        b.lathe(
            (0, 0, z),
            [
                (0, r + 0.011),
                (0.047, r + 0.013),
                (1.121, r - 0.055),
                (1.169, r - 0.059),
            ],
            "Tomato",
            n=32,
        )
    for i in range(10):
        with b.at((0, 0, 0), i * 1.572):
            z = 1.99 + 1.132 * i
            r = 2.414 - (z - 1.043) * 0.06326
            with b.at((0, -r, z), (-0.064, 0, 0)):
                b.panel(
                    (0, 0, 0), (0.483, 0.181, 0.924), "Retaining", 0.093, 0.011, n=2
                )
                b.panel(
                    (0, -0.099, 0),
                    (0.379, 0.071, 0.811),
                    "Collective",
                    0.079,
                    0.012,
                    n=2,
                )
                b.panel((0, -0.137, 0), (0.258, 0.009, 0.649), "Mist blue", 0.054, n=2)
                b.panel((0, -0.145, 0), (0.024, 0.014, 0.707), "Ivory")
    b.lathe(
        (0, 0, 0),
        [
            (13.732, 1.613),
            (13.838, 1.762),
            (14.296, 2.082),
            (14.301, 2.244),
            (14.522, 2.243),
        ],
        "Collective",
        n=32,
    )
    b.cyl((0, 0, 15.768), 1.338, 2.518, "glass", n=16)
    b.cyl((0, 0, 15.761), 0.579, 1.407, "glow", n=16, b=0.141)
    for i in range(16):
        with b.at(rot=i * tau / 16):
            b.cyl((0, 1.323, 15.777), 0.047, 2.56, "frame", n=7)
            b.cyl((0, 2.117, 15.047), 0.031, 1.062, "frame", n=6)
    for h in (15.069, 15.565):
        b.tube(
            [
                v(2.121 * cos(tau * i / 32), 2.121 * sin(tau * i / 32), h)
                for i in range(33)
            ],
            0.031,
            "frame",
            n=6,
        )
    b.lathe(
        (0, 0, 0),
        [
            (16.966, 1.446),
            (17.007, 1.638),
            (17.192, 1.638),
            (17.784, 0.639),
            (17.971, 0.137),
        ],
        "Tomato",
        n=24,
    )
    b.cyl((0, 0, 18.547), 0.047, 1.342, "rail", n=8)
    b.cyl((0, 0, 19.231), 0.087, 0.173, "signal", n=10, b=0.017)
    with b.at((0, -2.433, 1.625)):
        b.panel((0, 0, 0), (1.267, 0.257, 2.629), "Retaining", 0.161, 0.043, n=3)
        b.panel((0, -0.143, 0), (1.063, 0.083, 2.472), "navy", 0.141, 0.053, n=3)
        b.panel((0, -0.187, 0.491), (0.537, 0.033, 0.782), "glow", 0.071, 0.009, n=2)
    for i in range(4):
        b.box(
            (0, -3.041 - i * 0.297, 0.199 - i * 0.056),
            (1.714, 0.371, 0.176),
            "cloud",
            0.017,
            0.006,
            n=2,
        )


def keeper(b):
    b.box((0, 0, -1.126), (6.314, 4.478, 2.556), "Sea cliff", 0.137, 0.023, n=2)
    b.box((0, 0, 1.497), (5.993, 4.111, 2.818), "Lighthouse", 0.061, 0.014, n=3)
    for s in (-1, 1):
        with b.at((0, 0, 4.057), (-0.491 * s, 0, 0)):
            b.box((0, s * 1.343, 0), (6.611, 2.713, 0.137), "Wine", 0.021, 0.009, n=2)
            for i in range(13):
                b.box(
                    ((i - 6) * 0.511, 1.34 * s, 0.077), (0.038, 2.719, 0.042), "Tomato"
                )
        b.add(
            ((s * 2.99, -2.046, 2.877), (s * 2.99, 2.046, 2.877), (s * 2.99, 0, 4.044)),
            [(0, 1, 2) if s > 0 else (2, 1, 0)],
            "Lighthouse",
        )
        for x in (-1.899, 1.899):
            b.panel(
                (x, s * 2.064, 1.781), (1.083, 0.097, 1.319), "frame", 0.047, 0.013, n=2
            )
            b.panel(
                (x, s * 2.123, 1.781), (0.932, 0.023, 1.162), "Mist blue", 0.024, n=1
            )
    b.panel((0, -2.104, 1.264), (1.029, 0.121, 2.251), "Marine blue", 0.041, n=2)
    b.box((2.037, 0.732, 3.931), (0.512, 0.653, 2.162), "Sea cliff", 0.029, 0.009, n=2)


def sailboat(b, key):
    # Compound curved sails, tensioned along the forestay.
    n = 21
    rings = []
    for i in range(n):
        k = 2.0 * i / (n - 1) - 1
        radius = 0.075 + 1.322 * (1.0 - k * k) ** 0.625 * (1.0 - 0.255 * k)
        rings.append(
            [
                (k * 4.876, radius * sin(a), 0.017 - 0.807 * cos(a) + 0.371 * k * k)
                for a in (j * tau / 12 for j in range(12))
            ]
        )
    b.stack(rings, "Sail")
    b.box((-0.271, 0, 0.884), (4.417, 1.421, 0.611), "Ivory", 0.286, 0.051, n=3)
    b.box((-0.312, 0, 1.201), (3.616, 1.443, 0.249), "Marine blue", 0.116, 0.034, n=3)
    b.cyl((0.022, 0, 6.171), 0.038, 10.713, "rail", n=8)
    b.rod((-3.93, 0, 1.697), (0.16, 0, 1.697), 0.044, "frame", n=8)
    b.rod((4.553, 0, 0.863), (0.135, 0, 11.21), 0.021, "rail", n=6)
    for s in (-1, 1):
        start = -0.073 if s < 0 else 0.196
        far = -3.831 if s < 0 else 4.141
        for row in range(12):
            bands = []
            for j in range(9):
                f = 0.125 * j
                duo = []
                for k in (row, row + 1):
                    t = 0.995 * k / 12
                    x = start + f * (1.0 - t) * (far - start)
                    bulge = sin(pi * f) * 0.817 * (1.0 - t)
                    height = (1.714 if s < 0 else 1.444) + 9.372 * t
                    duo.append((x, bulge, height))
                bands.append(duo)
            strip(
                b,
                bands,
                ("Tomato", "aqua", "Marine blue")[key]
                if row in (3, 4) and s < 0
                else "Sail",
                open_loop=True,
                reverse=s > 0,
            )


def bay(site):
    site.section("Beacon headland")
    beacon = v(63.28, -64.1, terrain_at(63.28, -64.1, True))
    site.instance("South point light", xf(beacon, 0.723), lighthouse)
    site.instance(
        "Lightkeeper cottage",
        xf((53.88, -59.647, terrain_at(53.88, -59.647, True)), 0.47),
        keeper,
    )
    site.anchor("Beacon", xf(beacon + UP * 15.78))
    rng = Random(7412)
    for i in range(42):
        a = rng.uniform(-2.39, 0.2)
        radius = rng.uniform(5.36, 9.33)
        x = 63.28 + radius * cos(a)
        y = -64.1 + radius * sin(a)
        rock(site, v(x, y, terrain_at(x, y, True)), rng.uniform(0.734, 2.341))
    for k, (x, y, yaw, scale) in enumerate(
        (
            (-16.0, -92.0, 0.426, 0.92),
            (74.0, -125.0, 0.62, 1.21),
            (39.0, -99.0, -0.374, 0.81),
            (-89.0, -128.0, 0.21, 1.61),
            (-53.0, -155.0, 0.67, 0.831),
            (125.0, -161.0, 0.33, 1.113),
        )
    ):
        site.instance(
            f"Regatta sloop {k % 3}",
            xf((x, y, WATER), (0.111, 0.036, yaw), scale),
            lambda b: sailboat(b, k % 3),
        )
    # A thin boardwalk follows the cliff lip, supported in short sections on the land side.
    path = []
    # It ends short of the cottage, with room for the steps.
    for i in range(79):
        x = i * 1.291 - 54.5
        y = walk_y(x)
        # Both ends run down to the grass, so the deck can be walked onto.
        lift = 0.554 * ramp(0.0, 6.0, min(i, 78 - i) * 1.291) + 0.03
        slope = 0.5 * abs(terrain_at(x, y + 1.1, True) - terrain_at(x, y - 1.1, True))
        path.append(v(x, y, terrain_at(x, y, True) + max(lift, slope + 0.03)))
    site.instance("Cliff walk", xf(), lambda b: boardwalk(b, path))
    for name, p, q in (("west", path[0], path[1]), ("east", path[-1], path[-2])):
        way = v(q.x - p.x, q.y - p.y).normalized()
        site.instance(f"Cliff steps, {name}", xf(), lambda b: deck_steps(b, p, way))
        joint(f"Cliff walk, {name} end", *p, -way, 1.9, steps=True)


def deck_steps(b, end, way):
    """Timber treads from the grass up to the end of the deck."""
    angle = heading(way)
    for k in range(1, 9):
        q = end - way * (0.17 + 0.34 * (k - 1))
        z = end.z - 0.15 * k
        side = UP.cross(way)
        ground = [terrain_at(*(q + side * d).to_2d(), True) for d in (-0.9, 0, 0.9)]
        b.box((q.x, q.y, z - 0.3), (0.35, 2.0, 0.6), "Timber", rot=angle)
        if z - 0.15 < min(ground):
            break


def boardwalk(b, points):
    path = frames(resample(points, 123), False)
    strip(
        b,
        [
            [
                p + n * d + UP * z
                for d, z in (
                    (-1.064, -0.096),
                    (-1.064, 0.0),
                    (1.064, 0.0),
                    (1.064, -0.096),
                )
            ]
            for p, _, n in path
        ],
        "Timber",
        open_loop=True,
    )
    for s in (-1, 1):
        rail = [p + n * (s * 0.989) + UP * 0.918 for p, _, n in path]
        b.tube(rail, 0.047, "bronze", n=6)
        for i, (p, t, n) in enumerate(path):
            q = p + n * (s * 0.987)
            if i % 2 == 0:
                b.cyl(q - UP * 0.267, 0.054, 2.367, "bronze", n=6)
            if i % 11 == 0:
                b.cyl(q + UP * 0.934, 0.089, 0.147, "glow", n=8, b=0.011)
            if s > 0:
                b.box(p + UP * 0.004, (0.017, 2.06, 0.009), "bronze", rot=heading(t))


def tide_bridge(b):
    # Twin inclined concrete pylons with one balanced cable fan per lane.
    b.box((0, 0, 9.418), (376.0, 12.112, 1.582), "Wire", 0.304, 0.141, n=3)
    b.box((0, 0, 10.209), (376.0, 11.331, 0.19), "gunmetal")
    for y in (-6.042, 6.042):
        b.box((0, y, 10.437), (376.11, 0.387, 0.693), "Lighthouse")
        b.box((0, y, 9.581), (376.03, 0.256, 0.913), "Marine blue")
    for s in (-1, 1):
        x = s * 68.97
        b.box((x, 0, -0.741), (6.451, 17.33, 21.834), "Retaining", 0.874, 0.137, n=3)
        for q in (-1, 1):
            b.beam(
                (x, 7.127 * q, 8.48),
                (x + 3.746 * s, 1.882 * q, 44.371),
                2.021,
                1.366,
                "Lighthouse",
                r=0.194,
                bv=0.083,
                n=2,
            )
            b.beam(
                (x + 3.731 * s, 1.881 * q, 43.561),
                (x + 4.18 * s, 1.455 * q, 46.122),
                2.081,
                1.401,
                "Tomato",
                r=0.191,
                bv=0.077,
                n=2,
            )
            for k in range(10):
                height = 44.198 - k * 1.118
                y = (1.887 + 0.162 * k) * q
                for way in (-1, 1):
                    b.rod(
                        (x + s * (3.401 - 0.147 * k), y, height),
                        (x + way * (58.47 - k * 4.77), 5.973 * q, 10.426),
                        0.085,
                        "Wire",
                        n=5,
                    )
        b.box(
            (x + s * 3.956, 0, 45.371),
            (1.802, 3.911, 1.521),
            "Lighthouse",
            0.137,
            0.053,
            n=2,
        )
        b.cyl((x + s * 3.96, 0, 46.316), 0.362, 0.476, "signal", n=8, b=0.044)
        for off in (119.0, 143.0, 167.0):
            for y in (-3.743, 3.743):
                b.cyl((off * s, y, -1.47), 1.142, 21.348, "Retaining", n=10, b=0.074)
            b.box(
                (off * s, 0, 8.292), (4.191, 11.693, 1.219), "Wire", 0.214, 0.074, n=2
            )
    for k in range(-19, 20):
        x = k * 9.472
        b.box((x, 5.91, 10.563), (0.489, 0.434, 0.534), "glow")
        if k % 2:
            b.cyl((x, 5.663, 12.34), 0.097, 4.071, "frame", n=6)
            b.rod((x, 5.663, 14.313), (x, 4.157, 14.641), 0.089, "frame", n=6)
            b.box((x, 3.9, 14.637), (0.306, 0.664, 0.191), "Bright")


def island(b, key):
    rings = []
    for i, (r, h) in enumerate(
        (
            (1.239, -21.0),
            (1.11, -5.7),
            (0.823, 1.34),
            (0.609, 9.874),
            (0.527, 10.262),
            (0.412, 10.272),
            (0.196, 10.282),
        )
    ):
        # The top is level with the bridge deck, so the road can run onto it.
        # Its shoulder lies below the deck and must not rise through it.
        relief = 0.0 if i > 2 else min(1.0, i * 0.62)
        ring = []
        for j in range(37):
            t = tau * j / 37
            a = t + 0.711 * key
            x = cos(t) * r * (41.0 + 4.1 * sin(6 * a) + 3.6 * cos(a * 3.151))
            y = sin(t) * r * (47.0 + 7.8 * cos(4 * a) + 5.71 * sin(5 * a))
            z = h + relief * (0.76 * sin(5 * a) + 0.46 * cos(9 * a))
            ring.append(v(x, y, z))
        rings.append(ring)
    for i, col in enumerate(
        ("Sea cliff", "Sea cliff", "Sea cliff", "Marin", "Marin", "Cypress tip")
    ):
        b.stack(rings[i : i + 2], col, caps=False)
    b.add(rings[-1], [tuple(range(len(rings[-1])))], "Marin")
    b.cyl((0, 0, 10.15), 10.4, 0.3, "gunmetal", n=48)


def terrace_house(b, key):
    rng = Random(2262 + key * 918)
    width = rng.uniform(8.13, 13.43)
    depth = rng.uniform(6.11, 9.14)
    stories = (1, 2, 2, 3, 4, 5)[key]
    height = stories * 2.821
    facade = (
        "Retaining",
        "Lighthouse",
        "Ivory",
        "Overcast",
        "Mist blue",
        "Lighthouse",
    )[key]
    b.box((0, 0, height * 0.5 - 1.76), (width, depth, height + 3.52), facade)
    for j in range(stories):
        z = 0.53 + j * 2.821
        b.panel(
            (0, -depth * 0.5 - 0.064, z + 1.172), (width - 0.537, 0.164, 1.726), "solar"
        )
        for k in range(5):
            x = (k - 2) * (width - 0.991) / 4.3
            b.panel((x, -depth * 0.5 - 0.151, z + 1.16), (0.141, 0.116, 1.739), "Ivory")
        if key % 2:
            b.box(
                (0, -depth * 0.5 - 0.347, z - 0.031),
                (width + 0.654, 1.497, 0.193),
                "Retaining",
            )
            b.panel(
                (0, -depth * 0.5 - 1.116, z + 0.481),
                (width + 0.641, 0.139, 0.82),
                "Mist blue",
            )
    if key <= 2:
        for s in (-1, 1):
            with b.at((0, 0, height + 1.366), (-0.301 * s, 0, 0)):
                b.box(
                    (0, s * depth * 0.267, 0.0),
                    (width + 0.743 + 0.008 * s, depth * 0.536, 0.319),
                    "Wine" if key == 2 else "Tomato",
                )
    else:
        b.box(
            (0, 0, height + 0.143), (width + 0.739, depth + 0.719, 0.294), "Retaining"
        )
        b.box((0.842, 0.711, height + 0.829), (2.324, 3.142, 1.239), "Wire")


def waterfront(site):
    site.section("Outer Bay")
    bridge = xf((-6.0, -187.0, 0.0), -0.109)
    site.instance("Channel crossing", bridge, tide_bridge)
    rng = Random(671)
    for k in (-1, 1):
        end = bridge @ v(k * 188.0, 0, 10.304)
        name = "East" if k > 0 else "West"
        way = bridge.col[0].to_2d() * k
        # The deck lies over the shoulder of the island for 27 metres.
        joint(f"Channel crossing at {name} island", *end, way, 9, reach=(30, 2.4))
        site.instance(
            "Bridge approach " + str(k),
            bridge @ xf((k * 192.0, 0, 0)),
            lambda b: island(b, k),
        )
        for j in range(17):
            x = (-185.0 - rng.uniform(1.0, 17.0)) * k
            y = rng.uniform(-7.0, 7.0)
            if abs(y) < 5.0:
                continue
            site.instance(
                f"Coast pine {j % 9}",
                bridge @ xf((x, 2.4 * y, 10.2), rng.random() * tau, 0.641),
                lambda b: fir(b, j % 9),
            )
    site.section("Hillside terraces")
    for x0, y0, angle in (
        (-169.0, -9.0, 1.43),
        (-133.0, 58.71, 1.253),
        (83.0, 137.0, -0.33),
        (141.0, -39.14, -1.13),
    ):
        for i in range(7):
            x = x0 + 13.218 * (i - 3) * cos(angle) + rng.uniform(-1.04, 1.73)
            y = y0 + 13.218 * (i - 3) * sin(angle) + rng.uniform(-1.937, 1.47)
            key = rng.randrange(6)
            if y < shore(x) + 8.0:
                continue
            site.instance(
                f"Hillside house {key}",
                xf((x, y, terrain_at(x, y, True)), angle),
                lambda b: terrace_house(b, key),
            )


def walk_y(x):
    return max(shore(x) + 7.139, -57.74) + 1.971 * sin(x * 0.103 + 0.86)
