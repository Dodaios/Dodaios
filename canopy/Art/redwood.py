"""The Arroyo campus exterior, from glass line to coastal foothills."""

from math import ceil, cos, sin, pi, tau, atan2
from random import Random

from stations_kit import xf, bezier
from redwood_land import (
    Site,
    SOIL,
    WALK,
    UP,
    v,
    heading,
    frames,
    strip,
    terrain_at,
    resample,
)
from pavement import joint
from redwood_blocks import links
from redwood_detail import rock, planted, bench, lantern, small_tree, carpet, thicket

HALF_X = 35.48
HALF_Y = 23.54
CHANNEL = -0.452
DECK = 6.98
CROSSES = (
    (v(0, -HALF_Y), v(0, -1), 6.70),
    (v(HALF_X, -8.5), v(1, 0), 3.18),
    (v(-HALF_X, 10.5), v(-1, 0), 3.18),
    (v(-18.0, HALF_Y), v(0, 1), 3.18),
)


def outline():
    radius = 8.05
    x = HALF_X - radius
    y = HALF_Y - radius
    a = []
    for index, (cx, cy) in enumerate(((x, -y), (x, y), (-x, y), (-x, -y))):
        for j in range(22):
            angle = (index - 1 + j / 22) * pi / 2
            a.append(v(cx + radius * cos(angle), cy + radius * sin(angle)))
        angle = index * pi / 2
        origin = v(cx + radius * cos(angle), cy + radius * sin(angle))
        d = v(-sin(angle), cos(angle))
        distance = 2 * (x if index % 2 else y)
        steps = ceil(distance / 0.82)
        a.extend(origin + d * (distance * k / steps) for k in range(steps))
    return frames(a)


def extent(p):
    """Width of the planted rill varies along the north and east banks."""
    return (
        8.53
        + 0.671 * sin(p.x * 0.174 + p.y * 0.121)
        + 0.455 * cos(p.x * 0.137 - p.y * 0.208)
    )


def in_crossing(p, margin=0.0):
    for center, normal, w in CROSSES:
        delta = p - center
        if (
            -0.5 < delta.dot(normal) < 13.7
            and abs(delta.dot(UP.cross(normal))) < w * 0.5 + margin
        ):
            return True
    return False


def stone_plate(b, corners, z, mat, *, bevel=True):
    center = sum(corners, v(0, 0)) * 0.25
    cut = [p + (center - p).normalized() * 0.008 for p in corners]
    if bevel:
        inner = [p + (center - p).normalized() * 0.012 for p in cut]
        rings = [
            [q + UP * level for q in ring]
            for ring, level in ((cut, z - 0.046), (cut, z - 0.008), (inner, z))
        ]
    else:
        rings = [[q + UP * level for q in cut] for level in (z - 0.038, z)]
    b.stack(rings, mat)


def street(b, path):
    rng = Random(383)
    # Continuous bedding and kerb beneath the split-stone walk.
    strip(
        b,
        [
            [
                p + n * d + UP * z
                for d, z in (
                    (-0.36, -0.504),
                    (0.39, -0.446),
                    (1.71, -0.446),
                    (1.829, -0.482),
                    (4.159, -0.482),
                    (4.255, -0.42),
                    (4.721, -0.427),
                    (4.783, -0.491),
                )
            ]
            for p, t, n in path
        ],
        "earth",
    )
    strip(
        b,
        [
            [
                p + n * d + UP * z
                for d, z in (
                    (1.774, -0.465),
                    (1.791, -0.418),
                    (1.839, -0.418),
                    (1.857, -0.457),
                    (4.114, -0.457),
                    (4.129, -0.418),
                    (4.177, -0.418),
                    (4.195, -0.467),
                )
            ]
            for p, t, n in path
        ],
        "slate",
    )
    for i, (p, t, n) in enumerate(path):
        q, _, m = path[(i + 1) % len(path)]
        left, right = 1.838, 4.138
        for j in range(3):
            a = left + (right - left) * j / 3
            c = left + (right - left) * (j + 1) / 3
            color = rng.choice(("chalk", "dune", "cloud", "cloud", "chalk", "cloud"))
            stone_plate(b, (p + n * a, p + n * c, q + m * c, q + m * a), WALK, color)
        for a, c in ((4.463, 4.722),):
            stone_plate(
                b, (p + n * a, p + n * c, q + m * c, q + m * a), -0.410, "chalk"
            )
        if p.y < -23.0 and abs((p.x + q.x) * 0.5) < 5.2:
            for j in range(3):
                a = 0.155 + j * 0.561
                c = a + 0.561
                stone_plate(
                    b,
                    (p + n * a, p + n * c, q + m * c, q + m * a),
                    WALK + 0.001,
                    "cloud",
                )
        else:
            strip(
                b,
                [
                    [
                        a + o * d + UP * z
                        for d, z in (
                            (0.172, -0.462),
                            (0.617, -0.336),
                            (1.061, -0.341),
                            (1.566, -0.407),
                            (1.742, -0.438),
                        )
                    ]
                    for a, o in ((p, n), (q, m))
                ],
                "earth",
                open_loop=True,
            )
    strip(
        b,
        [
            [
                p + n * d + UP * z
                for d, z in (
                    (4.712, -0.481),
                    (4.719, -0.438),
                    (4.728, -0.438),
                    (4.729, -0.511),
                )
            ]
            for p, t, n in path
        ],
        "bronze",
    )
    strip(
        b,
        [
            [
                p + n * (extent(p) + d) + UP * z
                for d, z in (
                    (-0.29, -0.514),
                    (-0.21, -0.423),
                    (0.13, -0.356),
                    (0.341, -0.354),
                    (0.646, -0.413),
                    (1.471, -0.519),
                )
            ]
            for p, t, n in path
        ],
        "earth",
    )


def surface(point, z, key):
    x, y = point.x, point.y
    amp = 0.001 if key == "pond" else 0.00286
    a = 9.4 * x + 3.46 * y
    b = 3.186 * x - 11.71 * y
    dz = amp * (sin(a) + 0.577 * sin(b) + 0.129 * sin(a - b))
    nx = -amp * (9.4 * cos(a) + 1.838 * cos(b) + 0.802 * cos(a - b))
    ny = -amp * (3.46 * cos(a) - 6.756 * cos(b) + 1.957 * cos(a - b))
    return v(x, y, z + dz), v(nx, ny, 1).normalized()


def creek(b, path):
    rows = []
    normals = []
    for i, (p, t, n) in enumerate(path):
        q, u, m = path[(i + 1) % len(path)]
        for step in range(4):
            k = 0.25 * step
            pos = p.lerp(q, k)
            direction = n.lerp(m, k)
            outer = extent(p) * (1 - k) + extent(q) * k
            r = []
            h = []
            for j in range(15):
                f = j / 14
                pt = pos + direction * (4.718 + (outer - 4.718) * f)
                vertex, normal = surface(pt, CHANNEL, "water")
                r.append(vertex)
                h.append(normal)
            rows.append(r)
            normals.append(h)
    strip(b, rows, "water", normals=normals)


def deck_z(y):
    f = y / DECK
    return 0.286 * (4 * f * (1 - f))


def bridge(b, width):
    # Local +Y runs out over the reflecting channel.
    for side in (-1, 1):
        x = side * (width * 0.5 - 0.105)
        beam = []
        cap = []
        low = []
        for i in range(26):
            y = DECK * i / 25
            z = deck_z(y)
            beam.append((x, y, z - 0.164))
            cap.append((x, y, z + 0.864))
            low.append((x, y, z + 0.144))
        b.tube(beam, 0.093, "bronze", n=10)
        b.tube(cap, 0.041, "wood", n=12)
        b.tube(low, 0.017, "gold", n=8)
        for j in range(6):
            y = DECK * j / 5
            z = deck_z(y)
            b.box((x, y, z + 0.422), (0.056, 0.067, 0.865), "bronze", 0.013, 0.003, n=2)
            b.box((x, y, z + 0.105), (0.093, 0.096, 0.212), "wood", 0.013, 0.004, n=2)
            b.box((x, y, z + 0.205), (0.101, 0.104, 0.034), "glow", 0.009, 0.003, n=2)
            if j < 5:
                ny = DECK * (j + 1) / 5
                q = deck_z(ny)
                b.add(
                    (
                        (x, y + 0.035, z + 0.151),
                        (x, ny - 0.035, q + 0.151),
                        (x, ny - 0.035, q + 0.811),
                        (x, y + 0.035, z + 0.811),
                    ),
                    [(0, 1, 2, 3) if side > 0 else (3, 2, 1, 0)],
                    "glass",
                )
    for i in range(41):
        y = (i + 0.5) * DECK / 41
        tilt = atan2(deck_z(y + 0.012) - deck_z(y - 0.012), 0.024)
        with b.at((0, y, deck_z(y)), (tilt, 0, 0)):
            b.box(
                (0, 0, -0.041),
                (width, DECK / 41 - 0.004, 0.082),
                "wood" if i % 4 else "beam",
                0.006,
                0.003,
                n=1,
            )
            for x in (-width * 0.5 + 0.191, width * 0.5 - 0.191):
                b.socket((x, 0, 0), 0.010, mat="bronze", n=8)
    for k in range(2 if width < 5 else 4):
        x = (k + 0.5) * width / (2 if width < 5 else 4) - width * 0.5
        b.tube(
            [(x, i * DECK / 20, deck_z(i * DECK / 20) - 0.141) for i in range(21)],
            0.090,
            "heart",
            n=6,
        )


def plant_edges(site, path):
    rng = site.rng
    for i, (p, t, n) in enumerate(path):
        face = p + n * 1.03
        crossing = in_crossing(face, 0.18) and p.y < -23.3
        bare_front = p.y < -21.8 and abs(p.x) < 5.31
        seat = any((face - q).length < 1.977 for q in SEATING)
        if not crossing and not bare_front and not seat:
            loc = p + n * rng.uniform(1.061, 1.153)
            loc.z = -0.367
            size = rng.uniform(0.525, 0.922)
            if i % 7 in (0, 3) or rng.random() < 0.111:
                if i % 11 == 1:
                    loc = p + n * 0.831 - UP * 0.372
                rock(
                    site,
                    loc,
                    min(rng.uniform(0.349, 0.521), 0.395 if i % 11 == 1 else 0.521),
                )
            else:
                planted(
                    site, loc, rng.choice(("Fern", "Sedge", "Sedge", "Manzanita")), size
                )
            if i % 3 == 0:
                planted(
                    site,
                    loc + t * 0.291 + n * 0.183,
                    "Bloom",
                    rng.uniform(0.623, 1.096),
                )
            if i % 11 == 1:
                site.instance("Path lantern", xf(p + n * 1.589 - UP * 0.426), lantern)
            if i % 8 == 4 and not (abs(p.x) < 10 and p.y < 0):
                kind = i % 3
                site.instance(
                    f"Bay sapling {kind}",
                    xf(
                        p + n * 1.164 - UP * 0.363,
                        rng.random() * tau,
                        rng.uniform(0.569, 0.763),
                    ),
                    lambda b: small_tree(b, kind),
                )
        lip = p + n * extent(p)
        if not in_crossing(lip, 1.408):
            size = rng.uniform(0.227, 0.702)
            scatter = (
                0.44 + 0.216 * sin(0.384 * p.x + 0.079 * p.y) + 0.176 * cos(0.396 * p.y)
            )
            if rng.random() < scatter:
                rock(site, lip + n * rng.uniform(-0.234, 0.163) - UP * 0.463, size)
            q = lip + n * rng.uniform(0.364, 0.954) - UP * 0.426
            planted(
                site,
                q,
                rng.choice(("Fern", "Sedge", "Manzanita", "Sedge")),
                rng.uniform(0.701, 1.27),
            )
            if i % 3 == 1:
                planted(
                    site,
                    lip - n * 0.163 - UP * 0.449,
                    "Shingle",
                    rng.uniform(0.647, 1.064),
                )
            if i % 4 == 2:
                planted(site, q + t * 0.283, "Bloom", rng.uniform(0.812, 1.48))
            if i % 5 == 1 and scatter > 0.41:
                rock(site, q + n * 0.926 - UP * 0.083, rng.uniform(0.326, 0.883))
        if i % 3 == 1 and not in_crossing(p + n * 4.273, 1.061):
            planted(site, p + n * 4.309 - UP * 0.422, "Sedge", 0.421)


SEATING = (v(-14.53, -24.531), v(14.53, -24.531), v(-36.46, -5.852), v(36.46, 6.314))


def crossing_work(site):
    site.section("Pedestrian bridges")
    for center, normal, width in CROSSES:
        enter = center + normal * 4.104 + UP * WALK
        orient = heading(normal) - pi / 2
        site.instance(
            "Entrance footbridge" if width > 5 else "Creek footbridge",
            xf(enter, orient),
            lambda b: bridge(b, width),
        )
        name = {0: "South", 1: "East", 2: "West", 3: "North"}[
            [c for c, _, _ in CROSSES].index(center)
        ]
        joint(f"Creek bridge at hall, {name}", *enter, normal, width, reach=(2.0, 2.4))
    joint("Main entrance", 0, -25.16, WALK, (0, 1), 7, steps=True, reach=(2.4, 0.5))
    for p in SEATING:
        angle = pi / 2 if abs(p.x) > 35 else 0
        site.instance("Red cedar bench", xf(p - UP * 0.341, angle), bench)


def lake_shape(angle):
    u = 1 + 0.101 * sin(3 * angle) + 0.071 * cos(4 * angle) + 0.038 * sin(7 * angle)
    return v(55.94 + 9.34 * u * cos(angle), 15.43 + 14.76 * u * sin(angle))


def reflecting_pool(b):
    perimeter = [lake_shape(i * tau / 180) for i in range(180)]
    path = frames(perimeter)
    rings = []
    normals = []
    center = v(55.94, 15.43)
    for p, t, n in path:
        row = []
        ns = []
        for j in range(28):
            q = center.lerp(p, (j + 0.16) / 27.16)
            vertex, norm = surface(q, -0.451, "pond")
            row.append(vertex)
            ns.append(norm)
        rings.append(row)
        normals.append(ns)
    strip(b, rings, "pond", normals=normals)
    b.add([row[0] for row in rings], [tuple(range(len(rings)))], "pond")
    strip(
        b,
        [
            [
                p + n * d + UP * z
                for d, z in (
                    (-0.167, -0.516),
                    (-0.143, -0.429),
                    (0.291, -0.344),
                    (0.852, -0.422),
                    (1.569, -0.531),
                )
            ]
            for p, t, n in path
        ],
        "earth",
    )


def lake_bank(site):
    site.section("Heron pool")
    site.instance("Reflecting pool", xf(), reflecting_pool)
    rng = site.rng
    for i in range(104):
        a = tau * i / 104
        p = lake_shape(a)
        toward = v(cos(a), sin(a))
        if i % 17 in (1, 2, 3) or rng.random() < 0.54:
            rock(
                site,
                p + toward * rng.uniform(-0.234, 0.163) - UP * 0.423,
                rng.uniform(0.379, 0.973),
            )
        q = p + toward * rng.uniform(0.364, 0.954) - UP * 0.426
        planted(
            site,
            q,
            rng.choice(("Fern", "Sedge", "Manzanita", "Sedge")),
            rng.uniform(0.801, 1.37),
        )
        if i % 4 == 0:
            planted(
                site,
                p - toward * 0.163 - UP * 0.449,
                "Shingle",
                rng.uniform(0.747, 1.201),
            )
    for pos in ((59.21, 21.671), (49.92, 12.371), (56.711, 3.994)):
        for i in range(3):
            loc = v(*pos) + v(
                rng.uniform(-0.761, 0.761), rng.uniform(-1.29, 1.29), -0.578
            )
            rock(site, loc, rng.uniform(0.61, 1.462))


def trail_mesh(b, pts, width, level):
    path = frames(pts, False)
    r = width * 0.5
    strip(
        b,
        [
            [
                p + n * d + UP * (level + z)
                # The bed runs on below the kerb, so no soil shows at the edge.
                for d, z in (
                    (-r - 0.12, -0.121),
                    (-r - 0.12, -0.014),
                    (r + 0.12, -0.014),
                    (r + 0.12, -0.121),
                )
            ]
            for p, _, n in path
        ],
        "slate",
        open_loop=True,
    )
    rng = Random(311)
    count = round(width / 0.792)
    for (p, _, n), (q, _, m) in zip(path, path[1:]):
        for j in range(count):
            lo = width * (j / count - 0.5)
            hi = width * ((j + 1) / count - 0.5)
            stone_plate(
                b,
                (p + n * lo, p + n * hi, q + m * hi, q + m * lo),
                level + 0.008,
                rng.choice(("cloud", "chalk", "cloud", "dune")),
                bevel=True,
            )


def wayfinding(site):
    site.section("Garden trail")
    routes = []
    for i, (center, normal, w) in enumerate(CROSSES):
        p = center + normal * (4.104 + DECK - 0.023)
        # The south court fills its crossing with the woodland path completely.
        end = (v(0, -40.647), v(55.213, -8.5), v(-57.232, 10.5), v(-18.0, 45.369))[i]
        pts = resample([p, end], round((p - end).length / 0.787))
        site.instance(
            f"Landing {i}", xf(), lambda b: trail_mesh(b, pts, w, WALK - 0.008)
        )
        routes.append((pts, w * 0.5))
        for s in (-1, 1):
            # The woodland path runs through the far half of the south court.
            for f in (0.209, 0.791) if i else (0.209,):
                q = p.lerp(end, f) + UP.cross(normal) * s * (w * 0.5 + 0.317)
                site.instance("Path lantern", xf(q + UP * SOIL), lantern)
                planted(
                    site, q + UP * SOIL + UP.cross(normal) * s * 0.542, "Sedge", 1.14
                )
    # Continuous woodland bypass under the main south landing and two side courts.
    curves = (
        ((-51.316, 10.512), (-54.12, -6.21), (-58.71, -21.76), (-47.01, -32.112)),
        ((-47.01, -32.112), (-33.8, -43.1), (-14.11, -39.47), (0, -39.47)),
        ((0, -39.47), (19.144, -39.47), (39.45, -42.21), (49.87, -30.12)),
        ((49.87, -30.12), (56.72, -22.37), (50.66, -17.35), (50.91, -8.273)),
    )
    pts = []
    for controls in curves:
        q = bezier(*(v(*x) for x in controls), 22)
        pts += q[1:] if pts else q
    chain = resample(pts, 195)
    routes.append((chain, 1.319))
    from redwood_walks import curve

    branches = [q for knots in links() for q in curve(knots)]
    branches += [q for pts, _ in routes[:4] for q in pts]

    def verge(q):
        return min((q - p).length for p in branches) > 2.6

    for i, (p, t, n) in enumerate(frames(chain, False)):
        if i % 9 == 2 and abs(p.x) > 4 and verge(p + n * 1.553):
            site.instance("Path lantern", xf(p + n * 1.553 + UP * SOIL), lantern)
        if i % 7 == 3 and abs(p.x) > 4 and verge(p + n * 1.973):
            planted(site, p + n * 1.973 + UP * SOIL, "Fern", 1.318)
        if i % 6 == 1 and abs(p.x) > 44 and p.y < -22:
            rock(site, p + n * 2.71 + UP * SOIL, site.rng.uniform(0.346, 0.787))
    return routes


def build():
    """Place only the surrounding landscape. Tree meshes are instanced by the host."""
    from redwood_margin import plant
    from redwood_pavilions import buildings
    from redwood_ridges import grove
    from redwood_estuary import valley, shoreline
    from redwood_transit import transit
    from redwood_quarters import town
    from redwood_walks import promenades
    from redwood_quay import streets
    from redwood_understory import planting

    site = Site(
        extra={
            "stone0": ((0.181, 0.144, 0.103), "stone", 0.739),
            "stone1": ((0.082, 0.089, 0.057), "stone", 0.711),
            "stone2": ((0.161, 0.126, 0.091), "stone", 0.751),
            "stone3": ((0.287, 0.218, 0.153), "stone", 0.618),
            "stone4": ((0.048, 0.053, 0.041), "stone", 0.576),
            "stone5": ((0.218, 0.17, 0.112), "stone", 0.688),
        }
    )
    valley(site)
    path = outline()
    site.section("Creekside walk")
    site.instance("Split-stone path", xf(), lambda b: street(b, path))
    site.instance("Arroyo", xf(), lambda b: creek(b, path))
    crossing_work(site)
    site.section("Creek garden")
    plant_edges(site, path)
    lake_bank(site)
    buildings(site)
    routes = wayfinding(site)
    transit(site)
    plan = promenades(site, routes)
    town(site)
    streets(site, plan)
    grove(site, plan)
    shoreline(site, plan.clear)
    fringes(site, path, plan)
    plant(site, path, CHANNEL)
    planting(site, plan)


def fringes(site, path, plan):
    site.section("Understory margins")
    rand = Random(32178)
    for i, (p, t, n) in enumerate(path):
        occupied = abs(p.x) < 5.39 and p.y < -22.0
        face = p + n * 1.03
        seat = any((face - q).length < 1.713 for q in SEATING)
        if not occupied and not seat:
            for j in range(2):
                k = rand.randrange(4)
                start = (
                    p
                    + n * (0.805 + j * 0.482)
                    + t * rand.uniform(-0.126, 0.234)
                    - UP * (0.356 + j * 0.032)
                )
                site.instance(
                    f"Groundcover {k}",
                    xf(
                        start,
                        heading(t) + rand.uniform(-0.172, 0.142),
                        (1.21, 0.813, 1.08),
                    ),
                    lambda b: carpet(b, k),
                )
        base = p + n * (extent(p) + 0.732)
        if not in_crossing(base, 0.327):
            key = rand.randrange(4)
            site.instance(
                f"Groundcover {key}",
                xf(base - UP * 0.411, heading(t), (1.387, 1.547, 1.589)),
                lambda b: carpet(b, key),
            )
    for k in range(323):
        x = rand.uniform(-82, 82)
        y = rand.uniform(-58, 83)
        if abs(x) < 47 and -34.51 < y < 36.7:
            continue
        if abs(x) > 42 and abs(x) < 68 and -19.0 < y < 34.0:
            continue
        if -29 < x < -8 and 38.0 < y < 56.0:
            continue
        if abs(x) < 3.86 and y < -29.0:
            continue
        size = rand.uniform(0.815, 2.573)
        if not plan.clear(x, y, 1.53 * size):
            continue
        seed = rand.randrange(4)
        loc = v(x, y, terrain_at(x, y))
        site.instance(
            f"Wild bramble {seed}",
            xf(loc, rand.random() * tau, size),
            lambda b: thicket(b, seed),
        )
    for j in range(117):
        sign = rand.choice((-1, 1))
        x = rand.uniform(4.611, 32.11) * sign
        y = -rand.uniform(34.56, 36.16)
        scale = rand.uniform(0.613, 1.061)
        seed = rand.randrange(4)
        site.instance(
            f"Wild bramble {seed}",
            xf((x, y, SOIL), rand.random() * tau, scale),
            lambda b: thicket(b, seed),
        )
