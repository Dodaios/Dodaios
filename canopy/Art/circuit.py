"""Rain circuit for the campus. All road distances are in metres."""

from math import sin, pi, tau
from random import Random

from stations_kit import xf, bezier
from pavement import joint
from redwood_land import (
    UP,
    SOIL,
    Site,
    v,
    frames,
    resample,
    heading,
    strip,
    terrain_mesh,
    terrain_at,
    ramp,
)
from redwood_detail import planted, thicket, lantern, rock

COUNT = 512
CROWN = -0.374
BACK = 53.58
FRONT = -31.41
PALETTE = {
    "wearing course": ((0.041, 0.046, 0.054), "asphalt", 0.209, 0.151),
    "rubber deposit": ((0.019, 0.022, 0.028), "asphalt", 0.292, 0.123),
    "rubber edge": ((0.029, 0.033, 0.040), "asphalt", 0.271, 0.148),
    "pit macadam": ((0.075, 0.079, 0.086), "asphalt", 0.249, 0.097),
    "runoff": ((0.086, 0.096, 0.103), "asphalt", 0.262, 0.113),
    "puddle": ((0.040, 0.054, 0.072), "water", 0.073, 0.407),
    "white": ((0.835, 0.828, 0.759), "paint", 0.39),
    "stripe": ((0.821, 0.042, 0.016), "paint", 0.39),
    "red": ((0.661, 0.024, 0.016), "paint", 0.41),
    "oxide": ((0.388, 0.023, 0.012), "paint", 0.402),
    "black": ((0.016, 0.018, 0.024), "paint", 0.31),
    "navy": ((0.026, 0.041, 0.070), "paint", 0.37),
    "aqua": ((0.017, 0.257, 0.206), "paint", 0.37),
    "yellow": ((1.0, 0.583, 0.032), "paint", 0.37),
    "rail": ((0.451, 0.495, 0.536), "metal", 0.376, 0.864),
    "alloy": ((0.692, 0.701, 0.718), "metal", 0.321, 0.735),
    "gunmetal": ((0.113, 0.122, 0.138), "metal", 0.359, 0.679),
    "frame": ((0.038, 0.046, 0.058), "metal", 0.294, 0.714),
    "barrier": ((0.301, 0.315, 0.326), "stone", 0.547),
    "roof": ((0.586, 0.627, 0.681), "metal", 0.471, 0.354),
    "solar": ((0.025, 0.053, 0.081), "metal", 0.194, 0.519),
    "ice": ((0.671, 0.841, 1.0), "glow", 0.38, 0.0, 4.6),
    "signal": ((1.0, 0.036, 0.01), "glow", 0.31, 0.0, 4.1),
    "green": ((0.031, 1.0, 0.327), "glow", 0.34, 0.0, 3.8),
    "amber": ((1.0, 0.37, 0.012), "glow", 0.34, 0.0, 4.8),
}


def controls():
    """Smooth centreline, east on the home straight and west through the pits."""
    return [
        ((-27.00, FRONT), (-9.0, FRONT), (9.0, FRONT), (27.00, FRONT)),
        ((27.00, FRONT), (37.204, FRONT), (45.476, -23.138), (45.476, -12.934)),
        ((45.476, -12.934), (45.476, -1.47), (46.10, 3.994), (53.54, 10.631)),
        ((53.54, 10.631), (60.134, 16.513), (63.84, 20.763), (63.84, 30.23)),
        ((63.84, 30.23), (63.84, 43.127), (53.387, BACK), (40.49, BACK)),
        ((40.49, BACK), (13.2, BACK), (-13.2, BACK), (-40.49, BACK)),
        ((-40.49, BACK), (-53.387, BACK), (-63.84, 43.127), (-63.84, 30.23)),
        ((-63.84, 30.23), (-63.84, 20.763), (-60.134, 16.513), (-53.54, 10.631)),
        ((-53.54, 10.631), (-46.10, 3.994), (-45.476, -1.47), (-45.476, -12.934)),
        ((-45.476, -12.934), (-45.476, -23.138), (-37.204, FRONT), (-27.00, FRONT)),
    ]


def raceway():
    dense = []
    for controls4 in controls():
        dense.extend(bezier(*(v(x, y) for x, y in controls4), 128)[:-1])
    path = frames(resample(dense, COUNT, True))
    # Shift the elevation seam and first sample to the start/finish line.
    i = min(range(COUNT), key=lambda j: (path[j][0] - v(17.92, BACK)).length)
    return path[i:] + path[:i]


def level(d):
    return CROWN - 0.012 * max(0.0, abs(d) - 1.75)


def at(pt, d=0.0, dz=0.0):
    return pt[0] + pt[2] * d + UP * (level(d) + dz)


def under_pit(q):
    """Inside the paving of the pit lane, including its two end ramps."""
    from redwood_racing import PIT_END, PIT_FALL

    return q.y > BACK - 2 and abs(q.x) < PIT_END + PIT_FALL


def lanes(b, path):
    distances = (
        -7.481,
        -5.51,
        -4.18,
        -2.712,
        -1.75,
        0.0,
        1.75,
        2.712,
        4.18,
        5.51,
        7.00,
        9.875,
    )
    for inner, outer in zip(distances, distances[1:]):
        key = "wearing course" if inner >= -5.51 and outer <= 5.51 else "runoff"
        rows = []
        for pt in path:
            p = pt[0]
            cut = (1 - ramp(24.4, 32.4, abs(p.x))) * (
                1 - ramp(FRONT, FRONT + 11.1, p.y)
            )
            rows.append(
                [at(pt, inner + 1.452 * cut if inner < -7.0 else inner), at(pt, outer)]
            )
        if inner < 7.0:
            strip(b, rows, key)
            continue
        # The pit lane replaces the outer shoulder. Never pave it twice.
        for i, row in enumerate(rows):
            nxt = rows[(i + 1) % COUNT]
            if not all(under_pit(q) for q in (*row, *nxt)):
                strip(b, [row, nxt], key, open_loop=True)
    for sign in (-1, 1):
        for inner, outer, material, lift in (
            (5.09, 5.266, "white", 0.0036),
            (5.295, 5.338, "black", 0.0038),
            (5.389, 5.446, "white", 0.004),
        ):
            strip(
                b,
                [[at(pt, d * sign, lift) for d in (inner, outer)] for pt in path],
                material,
                reverse=sign < 0,
            )
    # The rear merge has a dashed entry on the external shoulder.
    for i, pt in enumerate(path):
        nxt = path[(i + 1) % COUNT]
        p, t, n = pt
        if p.y > BACK - 0.05 and abs(p.x) < 39.7:
            if i % 4 in (0, 1):
                strip(
                    b,
                    [[at(row, d, 0.0052) for d in (5.56, 5.732)] for row in (pt, nxt)],
                    "yellow",
                    open_loop=True,
                )
        for side in (-1, 1):
            # Keep the inside drainage verge walkable on the front straight.
            if side < 0 and p.y < FRONT + 0.09 and abs(p.x) < 24.0:
                continue
            if side > 0 and p.y > BACK - 1.11 and abs(p.x) < 42.10:
                continue
            turning = abs(path[(i + 4) % COUNT][1].dot(n)) > 0.047
            if not turning and side < 0:
                strip(
                    b,
                    [
                        [at(row, d * side, 0.0049) for d in (5.46, 5.621)]
                        for row in (pt, nxt)
                    ],
                    "white",
                    open_loop=True,
                    reverse=True,
                )
                continue
            color = "stripe" if (i // 2) % 2 == 0 else "white"
            curb = (
                (5.45, 0.002),
                (5.571, 0.036),
                (6.162, 0.078),
                (6.292, 0.056),
                (6.311, -0.012),
            )
            rows = [[at(row, d * side, dz) for d, dz in curb] for row in (pt, nxt)]
            strip(b, rows, color, open_loop=True, reverse=side < 0)
            if turning:
                strip(
                    b,
                    [
                        [at(row, d * side, 0.0028) for d in (6.315, 6.759)]
                        for row in (pt, nxt)
                    ],
                    "aqua",
                    open_loop=True,
                    reverse=side < 0,
                )
                strip(
                    b,
                    [
                        [at(row, d * side, 0.0032) for d in (6.769, 6.852)]
                        for row in (pt, nxt)
                    ],
                    "white",
                    open_loop=True,
                    reverse=side < 0,
                )


def marbles(b, path):
    # Fine rubber stripes follow the natural outside-inside-outside steering line.
    rand = Random(6205)
    offsets = []
    for i, (p, t, n) in enumerate(path):
        k = path[(i + 8) % COUNT][1].dot(n)
        offsets.append(
            max(-1.728, min(1.728, k * 5.822)) + 0.337 * sin(i * tau * 9.0 / COUNT)
        )
    for k in range(2):
        direction = -1.0 if not k else 1.0
        for start, end, shade, lift in (
            (-0.297, -0.149, "rubber edge", 0.0021),
            (-0.143, 0.127, "rubber deposit", 0.0024),
            (0.139, 0.311, "rubber edge", 0.0021),
        ):
            rows = []
            for i, pt in enumerate(path):
                d = offsets[i] + direction * 0.918
                width = rand.uniform(0.773, 1.176)
                rows.append([at(pt, d + f * width, lift) for f in (start, end)])
            strip(b, rows, shade)
    for _ in range(57):
        start = rand.randrange(COUNT)
        length = rand.randrange(5, 34)
        lateral = rand.uniform(-2.87, 2.87)
        bend = rand.uniform(-1.33, 1.33)
        w = rand.uniform(0.014, 0.103)
        rows = []
        for j in range(length + 1):
            pt = path[(start + j) % COUNT]
            t = j / length
            width = 0.009 + w * sin(t * pi)
            d = lateral + bend * (t * t * (3 - 2 * t))
            rows.append([at(pt, d + f, 0.0033) for f in (-width, width)])
        strip(b, rows, "rubber edge", open_loop=True)
    for _ in range(74):
        start = rand.randrange(COUNT)
        side = rand.choice((-1, 1))
        d = rand.uniform(3.802, 4.986) * side
        length = rand.randrange(3, 10)
        width = rand.uniform(0.081, 0.334)
        rows = []
        for j in range(length + 1):
            pt = path[(start + j) % COUNT]
            h = 0.014 + width * sin(pi * j / length) * rand.uniform(0.61, 1.25)
            rows.append(
                [at(pt, d + f + rand.uniform(-0.011, 0.011), 0.002) for f in (-h, h)]
            )
        strip(b, rows, "puddle", open_loop=True)


def marking(b, axis, x, y, w, d, tint):
    """Thin thermoplastic patch split across the carriageway crown."""
    low, high = y - 0.5 * d, y + 0.5 * d
    steps = [low] + [h for h in (-1.75, 1.75) if low < h < high] + [high]
    strip(
        b,
        [
            [(x + dx, axis + s, level(s) + 0.00665) for dx in (-0.5 * w, 0.5 * w)]
            for s in steps
        ],
        tint,
        open_loop=True,
    )


def starting_grid(b):
    for axis, center, cols, row_count, pitch, w in (
        (BACK, 17.92, 3, 22, 0.454, 0.321),
        (FRONT, 0.0, 2, 25, 0.407, 0.374),
    ):
        for i in range(row_count):
            y = (i - 0.5 * (row_count - 1)) * pitch
            for k in range(cols):
                x = center + (k - 0.5 * (cols - 1)) * w
                marking(
                    b,
                    axis,
                    x,
                    y,
                    w - 0.001,
                    pitch - 0.001,
                    "white" if (i + k) % 2 else "black",
                )
        for s in (-1, 1):
            marking(
                b,
                axis,
                center + s * (cols * w * 0.5 + 0.113),
                0.0,
                0.094,
                10.122,
                "white",
            )
    for i in range(11):
        x = -36.48 + i * 6.897
        y = (1 if i % 2 else -1) * 2.28
        if abs(x - 17.92) < 2.510:
            continue
        marking(b, BACK, x - 1.031, y, 0.087, 2.426, "white")
        for s in (-1, 1):
            marking(b, BACK, x + 0.059, y + s * 1.168, 2.061, 0.094, "white")


def perimeter_fence(b, path):
    # Progressive steel road restraints, concrete profile and outward mesh stays.
    for sign in (-1, 1):
        for i, pt in enumerate(path):
            nxt = path[(i + 1) % COUNT]
            p, t, n = pt
            is_rear = p.y > BACK - 2.31 and abs(p.x) < 45.337
            if sign > 0 and is_rear:
                continue
            d = 8.67
            if sign < 0:
                near = 1 - ramp(24.4, 32.4, abs(p.x))
                approach = 1 - ramp(FRONT, FRONT + 11.1, p.y)
                d = -6.91 + 1.33 * near * approach
                q = nxt[0]
                near = 1 - ramp(24.4, 32.4, abs(q.x))
                approach = 1 - ramp(FRONT, FRONT + 11.1, q.y)
                dn = -6.91 + 1.33 * near * approach
            else:
                dn = d
            shoulder = -0.48

            def span(profile, mat):
                ring = []
                for (u, _, out), base in ((pt, d), (nxt, dn)):
                    ring.append(
                        [
                            u + out * (base + side * sign) + UP * (z + shoulder)
                            for side, z in profile
                        ]
                    )
                strip(b, ring, mat, open_loop=True, reverse=sign < 0)

            guard = (
                (-0.116, 0.0),
                (-0.116, 0.245),
                (-0.077, 0.357),
                (-0.076, 0.64),
                (0.161, 0.64),
                (0.174, 0.0),
            )
            span(guard, "barrier")
            # Contrasting impact blocks beside the apexes.
            if abs(path[(i + 3) % COUNT][1].dot(n)) > 0.066:
                span(
                    (
                        (-0.139, 0.162),
                        (-0.126, 0.641),
                        (-0.082, 0.681),
                        (0.159, 0.679),
                        (0.183, 0.412),
                    ),
                    "red" if (i // 4) % 2 == 0 else "white",
                )
            else:
                span(
                    (
                        (-0.116, 0.334),
                        (-0.177, 0.412),
                        (-0.121, 0.531),
                        (-0.172, 0.625),
                        (-0.131, 0.724),
                        (-0.174, 0.836),
                        (-0.091, 0.867),
                        (0.066, 0.866),
                    ),
                    "rail",
                )
            if i % 3 == 0:
                center = p + n * (d + sign * 0.116)
                b.box(
                    center + UP * (shoulder + 0.486),
                    (0.131, 0.137, 0.824),
                    "gunmetal",
                    rot=heading(t),
                )
                b.box(
                    center + UP * (shoulder + 0.869),
                    (0.125, 0.124, 0.068),
                    "white" if i % 9 else "amber",
                    rot=heading(t),
                )
            if sign > 0 and (p.y > -16.8 or abs(p.x) > 40.0) and not is_rear:
                for h in (
                    0.965,
                    1.217,
                    1.512,
                    1.818,
                    2.124,
                    2.393,
                    2.664,
                    2.967,
                    3.284,
                ):
                    span(((0.204, h), (0.202, h + 0.013)), "frame")
                if i % 4 == 0:
                    base = p + n * (d + 0.203) + UP * shoulder
                    b.rod(base + UP * 0.507, base + UP * 3.292, 0.034, "frame", n=7)
                    b.rod(
                        base + UP * 3.262,
                        base + UP * 3.869 - n * 0.554,
                        0.034,
                        "frame",
                        n=7,
                    )
                span(((0.204, 3.298), (-0.349, 3.871)), "glass")
                span(((-0.366, 3.858), (-0.346, 3.892)), "frame")


def braking_board(b, num):
    from redwood_racing import digits

    for side in (-1, 1):
        b.cyl((side * 0.579, 0, 0.543), 0.034, 1.086, "rail", n=8, b=0.002)
    b.panel((0, 0, 1.364), (1.838, 0.095, 0.898), "white", 0.034, 0.009, n=2)
    with b.at((0, -0.061, 1.367)):
        digits(b, str(num), 0.648, "black", 0.154)


def stacks(b, tint):
    for j in range(3):
        x = (j - 1) * 0.706
        for k in range(4):
            z = 0.144 + k * 0.283
            b.cyl((x, 0, z), 0.354, 0.282, tint, n=14, b=0.036)
            b.cyl(
                (x, 0, z + 0.023),
                0.356,
                0.041,
                "oxide" if tint == "red" else "barrier",
                n=14,
            )
        b.cyl((x, 0, 1.132), 0.211, 0.008, "black", n=14)
        b.cyl((x, 0, 1.137), 0.146, 0.006, "ink", n=12)


def around_track(site, path):
    site.section("Outer restraint")
    for i, pt in enumerate(path):
        p, t, n = pt
        if abs(p.x) > 57.61 and p.y < 47.01 and i % 3 == 0:
            loc = p + n * 10.183 + UP * SOIL
            tint = "red" if i % 12 < 6 else "white"
            site.instance(
                "Tire stack | " + tint, xf(loc, heading(t)), lambda b: stacks(b, tint)
            )
    for sign in (-1, 1):
        for j in range(3):
            # Put brake boards on the approach, with sufficient lateral clearance.
            target = v(sign * (52.91 - 4.215 * j), 8.43 - j * 9.08)
            pt = min(path, key=lambda f: (target - f[0]).length)
            p, t, n = pt
            number = (j + 1) * 25 if sign < 0 else (3 - j) * 25
            site.instance(
                f"Marker {number}",
                xf(p + n * 9.807 + UP * SOIL, heading(t) + pi * 0.5),
                lambda b: braking_board(b, number),
            )


def court(b):
    b.box((0, -24.648, -0.489), (47.893, 1.981, 0.104), "barrier", 0.213, 0.018, n=3)
    for i in range(-19, 20):
        x = i * 1.253
        b.box((x, -24.652, -0.442), (1.237, 1.877, 0.026), "cloud", 0.012, 0.003, n=1)
    for sign in (-1, 1):
        for i in range(23):
            y = (i - 11) * 1.292
            b.box(
                (sign * 36.427, y, -0.481),
                (1.946, 1.283, 0.093),
                "cloud",
                0.016,
                0.005,
                n=1,
            )
        b.box((sign * 36.41, 0, -0.509), (1.971, 29.744, 0.099), "barrier")
    b.box((0, 27.15, -0.465), (54.993, 7.646, 0.091), "barrier", 0.436, 0.029, n=4)
    for x in (-19.5, -6.5, 6.5, 19.5):
        b.box((x, 27.91, -0.406), (12.611, 3.911, 0.047), "turf", 0.737, 0.015, n=5)
        for y in (25.993, 29.842):
            b.box((x, y, -0.379), (11.335, 0.089, 0.057), "rail", 0.027, 0.007, n=2)


def rain_garden(site):
    site.section("Wet paddock gardens")
    site.instance("Visitor apron", xf(), court)
    rand = site.rng
    for x in (-19.5, -6.5, 6.5, 19.5):
        for i in range(11):
            a = x + i - 5
            y = 27.91 + rand.uniform(-0.661, 0.661)
            if i % 5 == 1:
                rock(site, v(a, y, -0.391), rand.uniform(0.626, 1.016))
            planted(
                site,
                v(a + 0.312, y + 0.641, -0.389),
                "Manzanita" if i % 2 else "Sedge",
                rand.uniform(0.773, 1.613),
            )
        for s in (-1, 1):
            site.instance("Courtyard lights", xf((x + 4.4 * s, 25.32, -0.416)), lantern)
    site.section("Coastal weather line")
    for s in (-1, 1):
        for x, y, size in (
            (40.407, 22.344, 0.691),
            (44.218, 25.987, 0.792),
            (39.099, 27.122, 0.563),
            (31.035, 39.272, 0.646),
            (27.614, 35.865, 0.588),
        ):
            site.tree(s * x, y, size)
            for i in range(3):
                a = tau * i / 3 + 0.26
                planted(
                    site,
                    v(s * x + 1.013 * sin(a), y + 1.012 * sin(a + pi * 0.5), SOIL),
                    "Manzanita",
                    1.31,
                )

    def available(x, y, size):
        if abs(x) < 96.1 and y < 91.7:
            return False
        return not any(
            (tx - x) ** 2 + (ty - y) ** 2 < (2.751 * (s + size)) ** 2
            for tx, ty, s in site.trees
        )

    for _ in range(20000):
        if len(site.trees) >= 168:
            break
        x = rand.uniform(-169.0, 169.0)
        y = rand.uniform(-19.1, 172.6)
        size = rand.uniform(0.647, 1.597)
        if available(x, y, size):
            site.tree(x, y, size)
    for j in range(216):
        x = rand.uniform(-142, 142)
        y = rand.uniform(-31, 115)
        if abs(x) < 94 and y < 91.1:
            continue
        key = rand.randrange(3)
        site.instance(
            f"Shrub bank {key}",
            xf(
                (x, y, terrain_at(x, y, True)),
                rand.random() * tau,
                rand.uniform(1.476, 3.74),
            ),
            lambda b: thicket(b, key),
        )


def build():
    """Add the wet track, the racing line and spectator landscape only."""
    from redwood_racing import paddock, stands, refreshment

    from redwood_park import COAST, ocean, headlands, tide_gardens, hill_trees

    site = Site(wet=True, extra={**PALETTE, **COAST})
    site.section("Raceway terrain")
    site.instance("Laguna foothills", xf(), lambda b: terrain_mesh(b, True))
    site.instance("Windward sea", xf(), ocean)
    site.instance("Headlands", xf(), headlands)
    path = raceway()
    site.section("Wet circuit")
    site.instance("Running surface", xf(), lambda b: lanes(b, path))
    site.instance("Rain and tire marks", xf(), lambda b: marbles(b, path))
    site.instance("Paddock restraint", xf(), lambda b: perimeter_fence(b, path))
    site.instance("Grid", xf(), starting_grid)
    for k, (p, t, n) in enumerate(path):
        site.anchor(
            f"Track_{k:03}",
            xf(p + UP * (CROWN + 0.015), heading(t) + pi * 0.5),
            11.0,
            0.0,
        )
    around_track(site, path)
    paddock(site, path)
    stands(site)
    rain_garden(site)
    refreshment(site)
    periphery(site, path)
    hill_trees(site)
    tide_gardens(site)
    from redwood_park import bay

    bay(site)
    from redwood_event import banners, terraces, poles

    banners(site, path)
    terraces(site)
    poles(site)
    from redwood_revival import vintage

    vintage(site)
    from redwood_park import waterfront

    waterfront(site)


def perimeter_lane(b, path):
    # Low-speed loop around the outside of the catch fence and past both stands.
    for i, pt in enumerate(path):
        nxt = path[(i + 1) % len(path)]
        if all(under_pit(p + n * 12.5) for p, _, n in (pt, nxt)):
            continue

        def piece(lo, hi, z, mat):
            strip(
                b,
                [[p + n * d + UP * z for d in (lo, hi)] for p, _, n in (pt, nxt)],
                mat,
                open_loop=True,
            )

        piece(10.731, 14.234, -0.483, "pit macadam")
        piece(10.742, 10.834, -0.479, "yellow")
        piece(14.077, 14.173, -0.479, "white")
        if i % 5 < 2:
            piece(12.405, 12.489, -0.478, "white")
        if abs(pt[0].y - 25.342) < 17.5 and abs(pt[0].x) > 55:
            # Pave the sliver between the road and the grandstand forecourt.
            rows = []
            for p, _, n in (pt, nxt):
                q = p + n * 14.234
                edge = max(77.985, abs(q.x)) * (1 if q.x > 0 else -1)
                rows.append([v(q.x, q.y, -0.483), v(edge, q.y, -0.4705)])
            if all(abs(row[1].x - row[0].x) > 0.004 for row in rows):
                strip(b, rows, "barrier", open_loop=True)
        if max(-pt[0].y, -nxt[0].y) > 12.6:
            # The footway widens from the road edge instead of starting square.
            ends = [14.245 + 1.566 * ramp(12.6, 21.0, -row[0].y) for row in (pt, nxt)]
            for inner, outer, z, key in (
                (None, 0.0, -0.489, "barrier"),
                (-0.098, -0.03, -0.481, "white"),
            ):
                rows = []
                for (p, _, n), end in zip((pt, nxt), ends, strict=True):
                    low = 14.245 if inner is None else max(14.18, end + inner)
                    rows.append([p + n * d + UP * z for d in (low, end + outer)])
                strip(b, rows, key, open_loop=True)


def footways(path):
    """The footway beside the service road starts at both corners."""
    for s in (-1, 1):
        p, _, n = min(
            (row for row in path if row[0].x * s > 0),
            key=lambda row: abs(row[0].y + 21),
        )
        q = p + n * 14.245
        side = "East" if s > 0 else "West"
        joint(
            f"Footway at service road, {side}", q.x, q.y, -0.483, n, 3, reach=(2.4, 1.3)
        )


def direction_panel(b):
    for x in (-1.171, 1.171):
        b.box((x, 0, 0.528), (0.114, 0.112, 1.053), "rail", 0.009, n=1)
    b.panel((0, -0.074, 0.96), (3.147, 0.098, 1.011), "frame", 0.034, 0.009, n=2)
    for k in range(5):
        cx = (k - 2) * 0.582
        b.add(
            [
                (cx - x, -0.128, 0.96 + z)
                for x, z in (
                    (-0.17, -0.354),
                    (0.018, -0.354),
                    (0.224, 0.0),
                    (0.018, 0.354),
                    (-0.17, 0.354),
                    (0.032, 0.0),
                )
            ],
            [(5, 2, 1, 0), (4, 3, 2, 5)],
            "white" if k % 2 else "red",
        )
    b.panel((0, -0.129, 0.501), (3.039, 0.012, 0.042), "ice")


def periphery(site, path):
    site.section("Service road")
    site.instance("Perimeter road", xf(), lambda b: perimeter_lane(b, path))
    footways(path)
    joint("Main entrance", 0, -25.16, -0.43, (0, 1), 7, steps=True, reach=(0.4, 0.5))
    for side in (-1, 1):
        for y in (-29.17, -25.241, -21.722):
            pt = min(
                (p for p in path if p[0].x * side > 20.0), key=lambda q: abs(q[0].y - y)
            )
            p, t, n = pt
            site.instance(
                "Chevron panel",
                xf(p + n * 9.952 + UP * SOIL, heading(t) + pi),
                direction_panel,
            )
    rng = site.rng
    for i, (p, t, n) in enumerate(path):
        if i % 4 or p.y > -8.3:
            continue
        q = p + n * rng.uniform(17.942, 21.146)
        if abs(q.x) < 6.13:
            continue
        key = i % 3
        site.instance(
            f"Shrub bank {key}",
            xf(q + UP * SOIL, rng.random() * tau, rng.uniform(0.718, 1.414)),
            lambda b: thicket(b, key),
        )
