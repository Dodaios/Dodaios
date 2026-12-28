"""Pedestrian circulation, tidal crossings and cliffside viewing rooms."""

from math import ceil, cos, hypot, pi, sin, tau

from pavement import Network, joint
from redwood_blocks import BRIDGES, LANDINGS, LOTS, Setbacks, avenue, links
from redwood_land import UP, frames, heading, resample, strip, v
from redwood_survey import PIER, QUAY, STATIONS, WALK, bridge_level, elevation
from redwood_transit import FORECOURT
from stations_kit import xf

# Pale cedar outside, then a dark drain, on both sides of every walk.
KERB = ((0.056, "beam"), (0.087, "slate"))
SIDES = ("South", "East", "North", "West")
COURTS = ("South court", "East court", "West court", "North court")


def curve(controls):
    """Interpolate path junctions and suppress bulges on short connecting spurs."""
    knots = [v(*p) for p in controls]
    if len(knots) == 2:
        return resample(knots, ceil((knots[1] - knots[0]).length))
    out = [knots[0]]
    for i, (p, q) in enumerate(zip(knots, knots[1:])):
        a = knots[max(i - 1, 0)]
        d = knots[min(i + 2, len(knots) - 1)]
        m = (q - a).normalized() * (q - p).length
        n = (d - p).normalized() * (q - p).length
        for j in range(1, 13):
            t = j / 12
            out.append(
                p
                + (q - p) * (t * t * (3 - 2 * t))
                + m * (t * (1 - t) ** 2)
                - n * (t * t * (1 - t))
            )
    return resample(out, ceil(sum((q - p).length for p, q in zip(out, out[1:]))))


def crossing(a, b, end):
    start, finish = v(*a), v(*b)
    d = finish - start
    count = ceil(d.length / 0.41)
    return [
        start + d * f + UP * bridge_level(d.length, end, f)
        for i in range(count + 1)
        for f in (i / count,)
    ]


def bridge(b, pts, suspension):
    path = frames(pts, False)
    length = len(path) - 1
    w = 2.04 if suspension else 1.79
    for section, key, reverse in (
        (((-w, 0), (w, 0)), "beam", False),
        (
            ((-w, 0), (-w, -0.29), (-1.22, -0.48), (1.22, -0.48), (w, -0.29), (w, 0)),
            "bronze",
            True,
        ),
    ):
        strip(
            b,
            [[p + n * x + UP * z for x, z in section] for p, _, n in path],
            key,
            open_loop=True,
            reverse=reverse,
        )
    for i in range(2, length, 3):
        p, t, n = path[i]
        b.box(p + UP * 0.002, (0.031, 2 * w - 0.071, 0.016), "wood", rot=heading(t))
    for k in (0, length):
        p, t, n = path[k]
        b.add(
            [
                p + n * x + UP * z
                for x, z in (
                    (-w, 0),
                    (w, 0),
                    (w, -0.292),
                    (1.22, -0.48),
                    (-1.22, -0.48),
                    (-w, -0.292),
                )
            ],
            [(0, 1, 2, 3, 4, 5)],
            "bronze",
        )
    for s in (-1, 1):
        for z, r, key in (
            (1.142, 0.059, "wood"),
            (0.743, 0.013, "silver"),
            (0.372, 0.014, "silver"),
            (-0.082, 0.041, "waylight"),
        ):
            points = [
                p + n * s * (w - 0.094 if z > 0 else w) + UP * z for p, _, n in path
            ]
            b.tube(points, r, key, n=6)
        for i in range(1, length, 5):
            p, _, n = path[i]
            root = p + n * s * (w - 0.094)
            b.rod(root - UP * 0.198, root + UP * 1.153, 0.038, "bronze", n=5)
        lo = round(length * 0.165)
        hi = length - lo
        points = []
        for i, (p, t, n) in enumerate(path):
            h = (i - lo) / (hi - lo)
            if suspension:
                if h < 0 or h > 1:
                    f = min(i, length - i) / lo
                    height = 14 * f + 0.29
                else:
                    height = 1.94 + 12.35 * (2 * h - 1) ** 2
            else:
                height = 0.29 + 7.82 * sin(i * pi / length)
            q = p + n * s * (w + 0.252) + UP * height
            points.append(q)
            if i % 12 == 6:
                b.rod(q, p + n * s * (w - 0.036) - UP * 0.179, 0.047, "copper", n=6)
                if s > 0:
                    b.rod(
                        p - n * (w + 0.334) - UP * 0.19,
                        p + n * (w + 0.334) - UP * 0.19,
                        0.102,
                        "beam",
                        n=6,
                    )
        b.tube(
            points,
            0.128 if suspension else 0.284,
            "ivory" if suspension else "wood",
            n=8,
        )
        if suspension:
            for i in (0, length):
                p = points[i]
                floor = elevation(p.x, p.y)
                b.cyl(
                    (p.x, p.y, (floor + p.z) * 0.5),
                    0.418,
                    p.z - floor + 0.513,
                    "slate",
                    n=8,
                )
        for i in (lo, hi) if suspension else (0, length):
            p, t, n = path[i]
            top = points[i] + UP * (1.231 if suspension else 0.08)
            base = p + n * s * (w + 0.25)
            floor = elevation(base.x, base.y)
            b.cyl(
                (base.x, base.y, (p.z + floor) * 0.5 - 0.409),
                0.86,
                p.z - floor + 0.63,
                "guide",
                n=10,
            )
            b.rod(
                base - UP * 0.514,
                top,
                0.294 if suspension else 0.32,
                "ivory" if suspension else "wood",
                n=8,
            )
            b.rod(base - UP * 0.274, p - UP * 0.272, 0.283, "wood", n=8)
            if suspension:
                b.rod(top - UP * 0.1, top + UP * 0.309, 0.217, "waylight", n=8)
                if s > 0:
                    b.rod(
                        points[i] + UP * 0.657,
                        p - n * (w + 0.254) + UP * 14.947,
                        0.257,
                        "ivory",
                        n=8,
                    )
    for i in (0, length):
        p, t, n = path[i]
        z = elevation(p.x, p.y)
        # Stop well below the walk that ends above the inner half.
        b.box(
            p - UP * ((p.z - z) * 0.5 + 0.371),
            (1.217, 2 * w - 0.18, p.z - z + 0.621),
            "guide",
            rot=heading(t),
        )


def lookout(b, center, z, tall):
    x, y = center
    b.cyl((x, y, z - 0.291), 7.511, 0.576, "wood", n=56)
    b.cyl((x, y, z - 0.578), 7.61, 0.153, "bronze", n=56)
    b.cyl((x, y, z - 0.019), 6.53, 0.038, "dune", n=56)
    for i in range(16):
        a = tau * i / 16
        p = v(x + 6.01 * cos(a), y + 6.01 * sin(a), z)
        floor = elevation(p.x, p.y)
        b.cyl(
            (p.x, p.y, (floor + z) / 2 - 0.348), 0.32, z - floor + 0.343, "slate", n=8
        )
    gate = pi if tall else pi / 2
    rim = [
        v(x + 7.32 * cos(a), y + 7.32 * sin(a), z)
        for i in range(33)
        for a in (gate + 0.317 + (tau - 0.634) * i / 32,)
    ]
    for p, q in zip(rim, rim[1:]):
        b.rod(p - UP * 0.084, p + UP * 1.067, 0.048, "bronze", n=5)
        for dz, r in ((1.048, 0.077), (0.606, 0.016), (0.25, 0.016)):
            b.rod(p + UP * dz, q + UP * dz, r, "beam" if dz > 1 else "silver", n=6)
    b.rod(rim[-1] - UP * 0.084, rim[-1] + UP * 1.067, 0.048, "bronze", n=5)
    b.cyl((x, y, z + 0.237), 2.591, 0.466, "slate", n=28)
    b.cyl((x, y, z + 0.466), 2.786, 0.106, "beam", n=36)
    # Alternating meridians hold a translucent lantern above the east lookout.
    for i in range(18):
        a = tau * i / 18
        d = v(cos(a), sin(a))
        c = v(x, y, z)
        if tall:
            b.rod(
                c + d * 2.35 + UP * 0.321,
                c + d * 1.089 + UP * 13.612,
                0.102,
                "wood",
                n=7,
            )
            b.rod(
                c + d * 1.084 + UP * 13.493,
                c + d * 1.546 + UP * 16.194,
                0.091,
                "copper",
                n=7,
            )
        else:
            b.rod(
                c + d * 2.29 + UP * 0.228,
                c + d * 1.545 + UP * 4.238,
                0.146,
                "wood",
                n=7,
            )
            b.rod(
                c + d * 1.539 + UP * 4.11, c + d * 5.45 + UP * 3.431, 0.115, "beam", n=7
            )
    if tall:
        b.lathe((x, y, z), ((0.47, 1.66), (12.47, 0.72), (13.28, 0.9)), "lagoon", n=18)
        b.cyl((x, y, z + 14.76), 0.981, 2.77, "waylight", n=18)
        b.lathe(
            (x, y, z), ((16.04, 1.882), (16.314, 1.906), (17.16, 0.386)), "copper", n=20
        )
        b.cyl((x, y, z + 17.85), 0.089, 1.568, "silver", n=8)
    else:
        b.lathe((x, y, z), ((3.404, 5.61), (3.56, 5.72), (4.28, 1.541)), "lagoon", n=36)
        b.cyl((x, y, z + 4.41), 1.346, 0.335, "glass", n=24)
        b.cyl((x, y, z + 4.61), 1.63, 0.127, "beam", n=24)


def pavement(routes, streets, lanes, steps):
    """Every walk of the town in one plane, main routes before their branches."""
    town = Network()
    edge = sum(w for w, _ in KERB)
    for court, (pts, w) in zip(COURTS, routes, strict=False):
        # The four courts keep their split stone. Only the kerb runs round them.
        start, end = pts[0], pts[-1]
        t = (end - start).normalized()
        town.path((start - t * edge, end + t * edge), w + edge + 0.012, None, court)
        for p, side, name in (
            (start, -1, f"Creek bridge at {court}"),
            (end, 1, f"Pavilion at {court}"),
        ):
            if side < 0 or p.y > -40:
                q = p + t * side * edge
                town.void(q.x, q.y, 2 * edge, 2 * w + 1, name, (t.x, t.y), 2 * w)
    for pts, w, key, name in streets:
        town.path(pts, w, key, name, loop=True)
    town.path(*routes[4], "dune", "Woodland loop")
    for j, (pts, w) in enumerate(lanes):
        town.path(pts, w, "chalk", f"Walkway {j}")
    away, length, width, corner = FORECOURT
    for j, (x, y) in enumerate(STATIONS):
        c, s = ((1, 0), (0, 1), (-1, 0), (0, -1))[j]
        place = (x - s * away, y + c * away, length, width)
        name = f"{SIDES[j]} station"
        town.slab(*place, "dune", name, corner, (c, s))
    for j, (pts, lot) in enumerate(zip(steps, LOTS, strict=True)):
        name = f"{lot.style.capitalize()} {j}"
        town.path(pts, 1.21, "dune", name)
        # Lap 4 cm over the bevelled rim of the building base.
        x, y = lot.door(-1.04)
        out = (sin(lot.yaw), -cos(lot.yaw))
        town.void(x, y, 2, 3.4, f"Door of {name}", out, 2.42)
    # Each deck continues a short spur, so it opens into the walk without a lip.
    decks = ("Marsh landing", "South bridge", "Tern bridge")
    for name, (x, y, u, t, half) in zip(
        decks,
        (
            (PIER, QUAY, 0, -1, 1.874),
            *(
                (a, b, x - a, y - b, 1.79 if j else 2.04)
                for j, ((a, b), (x, y), _) in enumerate(BRIDGES)
            ),
        ),
        strict=True,
    ):
        n = hypot(u, t)
        u, t = u / n, t / n
        town.path(
            ((x - u * 4, y - t * 4), (x + u, y + t)), half, "dune", f"{name} spur"
        )
        town.void(x + u, y + t, 2, 2 * half + 1, f"{name} deck", (u, t), 2 * half)
    return town


def promenades(site, routes):
    reserve = Setbacks()
    site.section("Pedestrian streets")
    for pts, w in routes:
        for p in pts:
            reserve.reserve(p.x, p.y, w + 0.15)
    paths, streets = [], []
    for outer in (False, True):
        pts = [v(*avenue(i, outer)) for i in range(320)]
        w = 1.64 if outer else 2.12
        route = "Shore" if outer else "Civic"
        for index, pt in enumerate(pts):
            site.anchor(f"{route}_{index:03}", xf((pt.x, pt.y, WALK)))
        name = "Shore walk" if outer else "Civic avenue"
        streets.append((pts, w, "dune" if outer else "cloud", name))
        paths.append((resample(pts, 640, True), w))
    for j, knots in enumerate(links()):
        paths.append((curve(knots), 1.52 if j else 1.344))
    for pts, w in paths:
        for p in pts:
            reserve.reserve(p.x, p.y, w + 0.14)
    # Reach the nearest public walk from the actual door of every building.
    steps = []
    for lot in LOTS:
        p = v(*lot.door())
        q = min(
            (q for pts, w in paths for q in pts), key=lambda q: (q - p).length_squared
        )
        pts = resample([v(*lot.door(-0.914)), q], max(3, ceil((q - p).length) + 1))
        steps.append(pts)
        for pt in pts:
            reserve.reserve(pt.x, pt.y, 1.38)
    town = pavement(routes, streets, paths[2:], steps)
    site.instance(
        "Town pavement",
        xf(),
        lambda b: town.build(b, WALK, KERB, (0.206, 0.32, "dune")),
    )
    site.section("Estuary footbridges")
    for j, (a, b, z) in enumerate(BRIDGES):
        pts = crossing(a, b, z)
        for pt in pts:
            reserve.reserve(pt.x, pt.y, 3.319)
        site.instance(
            "Tern footbridge" if j else "South suspension bridge",
            xf(),
            lambda mesh: bridge(mesh, pts, j == 0),
        )
        site.instance(
            "Signal tower" if j else "Heron point",
            xf(),
            lambda mesh: lookout(mesh, LANDINGS[j], z, j == 1),
        )
        name = "Signal tower" if j else "Heron point"
        joint(f"Bridge end at {name}", *b, z, (b[0] - a[0], b[1] - a[1]), 3.6)
    return reserve
