"""An unbroken tidal valley from the studio terrace to the Pacific shelf."""

from collections import defaultdict
from math import cos, hypot, sin, tau
from random import Random

from redwood_land import UP, shade, v
from redwood_survey import (
    AXIS,
    HEIGHT_GRID,
    SOUNDINGS,
    TIDE,
    camera_grid,
    elevation,
    ferry_point,
    grade,
)
from stations_kit import xf

PALETTE = {
    "estuary": ((0.027, 0.102, 0.110), "water", 0.116, 0.34),
    "wrack": ((0.196, 0.160, 0.099), "sand", 0.846),
    "salt grass": ((0.152, 0.174, 0.069), "turf", 0.861),
    "moss": ((0.091, 0.135, 0.047), "turf", 0.821),
    "woodland": ((0.070, 0.115, 0.052), "turf", 0.849),
    "hemlock": ((0.062, 0.114, 0.083), "turf", 0.912),
    "far slope": ((0.091, 0.158, 0.137), "turf", 0.891),
    "far spine": ((0.122, 0.178, 0.172), "turf", 0.902),
    "blue ridge": ((0.166, 0.223, 0.242), "turf", 0.902),
    "coastal sage": ((0.169, 0.227, 0.110), "leaf", 0.654),
    "wet shale": ((0.081, 0.072, 0.058), "stone", 0.469),
    "sandstone": ((0.238, 0.178, 0.115), "stone", 0.727),
    "siltstone": ((0.157, 0.142, 0.104), "stone", 0.684),
}


def cover(x, y, z):
    if z < TIDE + 0.68:
        return "wrack"
    if z < TIDE + 2.19:
        return "salt grass"
    relief = (
        0.44 * sin(x * 0.071 + y * 0.056)
        + 0.28 * cos(y * 0.13 - x * 0.041)
        + 0.31 * sin(0.02 * x + 0.051 * y)
    )
    radius = hypot(x, y) * (1 + 0.19 * relief)
    if radius < 115:
        return "turf" if relief < 0.34 else "moss"
    for limit, key in (
        (161, "moss"),
        (214, "woodland"),
        (369, "hemlock"),
        (587, "far slope"),
        (905, "far spine"),
    ):
        if radius < limit:
            return key
    return "blue ridge"


def land(b):
    # Shared samples and slope normals on both sides of each material change.
    n = len(AXIS)
    rows = []
    normals = []
    grouped = defaultdict(list)
    for j, y in enumerate(AXIS):
        c, d = AXIS[max(0, j - 1)], AXIS[min(n - 1, j + 1)]
        for i, x in enumerate(AXIS):
            a, e = AXIS[max(0, i - 1)], AXIS[min(n - 1, i + 1)]
            z = grade(x, y)
            rows.append((x, y, z))
            normals.append(
                (
                    (grade(a, y) - grade(e, y)) / (e - a),
                    (grade(x, c) - grade(x, d)) / (d - c),
                    1.0,
                )
            )
            if i + 1 < n and j + 1 < n:
                k = j * n + i
                h = 0.25 * (z + grade(e, y) + grade(e, d) + grade(x, d))
                grouped[cover((x + e) * 0.5, (y + d) * 0.5, h)].extend(
                    ((k, k + 1, k + n), (k + 1, k + n + 1, k + n))
                )
    for key, faces in grouped.items():
        ids = dict.fromkeys(i for f in faces for i in f)
        index = {k: i for i, k in enumerate(ids)}
        b.add(
            [rows[k] for k in ids],
            [tuple(index[k] for k in f) for f in faces],
            key,
            [normals[k] for k in ids],
        )


def water(b):
    # Continue the water past the submerged terrain rim and below the far horizon.
    # Share the bank grid and the cell diagonal with the solid terrain.
    pos = tuple(x for x in AXIS if x > 0) + (
        2640,
        3280,
        4200,
        5900,
        9000,
        15000,
    )
    axis = tuple(-x for x in reversed(pos)) + (0,) + pos
    # Resolve the hull track without subdividing the whole ocean. Stitch
    # adjoining coarse cells to precisely the same edge samples.
    fine = set()
    for i in range(SOUNDINGS):
        x, y = ferry_point(i)
        for j in range(int(y // 2) - 5, int(y // 2) + 6):
            for k in range(int(x // 2) - 5, int(x // 2) + 6):
                if (2 * k + 1 - x) ** 2 + (2 * j + 1 - y) ** 2 <= 90:
                    fine.add((2 * k, 2 * j))

    verts, normals, faces = [], [], []
    indices = {}

    def point(x, y):
        key = round(x, 5), round(y, 5)
        if key not in indices:
            indices[key] = len(verts)
            drop = max(0, hypot(x, y) - 2400) ** 2 * 0.000001
            verts.append((x, y, TIDE - drop))
            normals.append((0, 0, 1))
        return indices[key]

    def quad(x, y, u, t):
        a, b, c, d = point(x, y), point(u, y), point(x, t), point(u, t)
        faces.extend(((a, b, c), (b, d, c)))

    for j, y in enumerate(axis[:-1]):
        for i, x in enumerate(axis[:-1]):
            u, t = axis[i + 1], axis[j + 1]
            if (
                hypot(x, y) < 1970
                and min(grade(x, y), grade(u, y), grade(x, t), grade(u, t)) > TIDE + 1.15
            ):
                continue
            if (x, y) in fine:
                for a in range(3):
                    for c in range(3):
                        quad(x + 2 * a / 3, y + 2 * c / 3, x + 2 * (a + 1) / 3, y + 2 * (c + 1) / 3)
                continue
            corners = [(x, y), (u, y), (u, t), (x, t)]
            neighbors = [(x, y - 2), (u, y), (x, t), (x - 2, y)]
            if fine.isdisjoint(neighbors):
                quad(x, y, u, t)
                continue
            rim = []
            for side, (a, c) in enumerate(corners):
                rim.append(point(a, c))
                if neighbors[side] in fine:
                    d, f = corners[(side + 1) % 4]
                    rim.extend(point(a + (d - a) * k / 3, c + (f - c) * k / 3) for k in (1, 2))
            center = point((x + u) / 2, (y + t) / 2)
            faces.extend((center, rim[k - 1], v) for k, v in enumerate(rim))
    b.add(verts, faces, "estuary", normals)


def banks():
    """Trace the mesh waterline on the same triangles as the contour survey."""
    axis = [x for x in AXIS if abs(x) <= 288]
    for x, u in zip(axis, axis[1:]):
        for y, t in zip(axis, axis[1:]):
            if x * x + y * y > 294**2:
                continue
            for a, c, h, d in ((x, y, u, y), (x, y, x, t)):
                z, q = grade(a, c), grade(h, d)
                if (q - TIDE) * (z - TIDE) < 0:
                    f = (TIDE - z) / (q - z)
                    yield a + (h - a) * f, c + (d - c) * f


def outcrop(b, seed):
    """Truncated, weathered siltstone ledges with a common bedding plane."""
    r = Random(1583 + seed * 79)
    for index in range(3):
        x, y = r.uniform(-0.51, 0.59), r.uniform(-0.38, 0.33)
        extent = 1.12 - 0.285 * index
        rim = [
            v(cos(i * tau / 8), 0.54 * sin(i * tau / 8)) * r.uniform(0.82, 1.14) for i in range(8)
        ]
        rings = [
            [
                v(x, y, z) + p * (extent * radius) + UP * (p.x * 0.14 + r.uniform(-0.054, 0.058))
                for p in rim
            ]
            for z, radius in ((-0.96, 0.68), (0.07, 1), (0.42 - 0.065 * index, 0.72))
        ]
        b.stack(
            rings,
            ("siltstone", "wet shale", "sandstone", "stone1")[(seed + index // 2) % 4],
        )


def rushes(b, seed):
    r = Random(905 + seed * 52)
    for _ in range(29):
        d = r.random() * tau
        tip = v(cos(d), sin(d))
        root = tip * r.uniform(0.02, 0.42) - UP * 0.39
        edge = UP.cross(tip) * r.uniform(0.027, 0.051)
        h = r.uniform(0.49, 0.98)
        mid = root + tip * 0.18 + UP * (h * 0.89)
        b.add(
            [
                root - edge,
                root + edge,
                mid + edge,
                mid - edge,
                mid + tip * 0.21 + UP * (h * 0.16),
            ],
            [(0, 1, 2, 3), (3, 2, 4)],
            r.choice(("coastal sage", "grass", "grass1", "leaf2")),
        )


def shoreline(site, clear):
    site.section("Tide pools")
    r = Random(90171)
    for x, y in banks():
        exposure = 0.56 + 0.28 * sin(0.074 * x + 0.157 * y) + 0.19 * cos(0.304 * x - 0.095 * y)
        if r.random() > exposure or not clear(x, y, 2.4):
            continue
        a = r.random() * tau
        if exposure > 0.55 or r.random() < 0.38:
            k = r.randrange(6)
            s = r.uniform(0.76, 2.57)
            site.instance(
                f"Estuary shale {k}",
                xf((x, y, TIDE - 0.02), a, (s, s * 0.86, s * 0.91)),
                lambda b: outcrop(b, k),
            )
        for _ in range(r.randrange(2, 6)):
            u, t = x + r.uniform(-2.44, 2.44), y + r.uniform(-2.56, 2.56)
            z = elevation(u, t)
            if TIDE - 0.24 < z < TIDE + 1.83 and clear(u, t, 0.95):
                k = r.randrange(3)
                site.instance(
                    f"Saltmarsh rush {k}",
                    xf((u, t, z), r.random() * tau, r.uniform(0.79, 1.72)),
                    lambda b: rushes(b, k),
                )


def valley(site):
    site.section("Pacific watershed")
    for key, spec in PALETTE.items():
        site.palette[key] = shade(key, *spec)
    soil = site.instance("Arroyo watershed", xf(), land).data
    river = site.instance("Tidal reach", xf(), water).data
    # A non-emitting material can use the second auxiliary coordinate as
    # a surveyed scalar. Keep distinct ranges for dry land and moving water.
    bed = soil.attributes.new("cp_sounding", "FLOAT", "POINT")
    bed.data.foreach_set(
        "value",
        [-10.0 + min(6.0, max(-6.0, point.co.z - TIDE)) for point in soil.vertices],
    )
    layer = river.attributes.new("cp_sounding", "FLOAT", "POINT")
    levels = []
    for point in river.vertices:
        x, y, z = point.co
        depth = z - grade(x, y) if abs(x) <= 2272 and abs(y) <= 2272 else 5.3
        levels.append(8.0 + max(-6.0, min(6.0, depth)))
    layer.data.foreach_set("value", levels)
    caps = camera_grid()
    site.section("Camera height survey")
    for i, x in enumerate(HEIGHT_GRID):
        for j, y in enumerate(HEIGHT_GRID):
            site.anchor(f"GroveHill_{i:02}_{j:02}", xf((x, y, caps[x, y])))
