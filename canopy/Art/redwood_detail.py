"""Granite, understory and outdoor joinery, in metres."""

from math import sin, cos, tau, pi
from random import Random

from redwood_land import v, UP
from stations_kit import xf, bezier


def boulder(b, seed, *, compact=False):
    """Eroded blocks with a tilted fracture plane and uneven shoulders."""
    r = Random(seed + 368)
    n = 18 if compact else 21
    phase = r.random() * tau
    tilt = r.uniform(-0.255, 0.256)
    x_shift = r.uniform(-0.18, 0.18)
    profile = (
        (-0.41, 0.63),
        (-0.21, 0.888),
        (0.022, 0.974),
        (0.213, 0.964),
        (0.417, 0.881),
        (0.576, 0.746),
        (0.713, 0.536),
        (0.795, 0.308),
        (0.808, 0.109),
    )
    if compact:
        # The lower shoulder is embedded in the dry creek bed.
        profile = (profile[0], *profile[2:])
    rows = []
    for i, (z, radius) in enumerate(profile):
        ring = []
        for j in range(n):
            angle = tau * j / n
            warp = (
                1
                + 0.101 * sin(3 * angle + phase)
                + 0.055 * cos(5 * angle - phase)
                + 0.063 * sin(9 * angle + z * 2 + phase)
            )
            rad = radius * warp * (1 + r.uniform(-0.046, 0.048))
            a = cos(angle)
            d = sin(angle)
            x = rad * (1 if a > 0 else -1) * abs(a) ** 0.705
            y = rad * (1 if d > 0 else -1) * abs(d) ** 0.887
            h = (
                z
                + tilt * x
                + 0.046 * y
                + sin(angle * 5 + phase) * 0.034 * radius
                + r.uniform(-0.016, 0.016)
            )
            ring.append(v(x + x_shift * z, y + 0.066 * z, h))
        rows.append(ring)
    norms = []
    for i, ring in enumerate(rows):
        normal = []
        for j, p in enumerate(ring):
            around = ring[(j + 1) % n] - ring[j - 1]
            up = rows[min(i + 1, len(rows) - 1)][j] - rows[max(0, i - 1)][j]
            face = (ring[(j + 1) % n] - p).cross(rows[min(i + 1, len(rows) - 1)][j] - p)
            normal.append(
                (around.cross(up).normalized() + face.normalized() * 0.338).normalized()
            )
        norms.append(normal)
    b.stack(rows, "stone" + str(seed % 6), normals=norms)


def pebble_mat(b, seed):
    rand = Random(seed * 78)
    for i in range(19):
        x = rand.uniform(-0.78, 0.78)
        y = rand.uniform(-0.35, 0.35)
        size = rand.uniform(0.032, 0.119)
        with b.at(
            (x, y, -0.009), rand.random() * tau, (size * 1.35, size, size * 0.84)
        ):
            n = 5
            rows = []
            for z, radius in ((-0.28, 0.78), (0.19, 1), (0.438, 0.53)):
                rows.append(
                    [
                        (
                            radius * cos(tau * j / n),
                            radius * sin(tau * j / n),
                            z + rand.random() * 0.097,
                        )
                        for j in range(n)
                    ]
                )
            b.stack(rows, "stone" + str(rand.randrange(6)))


def sword_fern(b, seed, *, compact=False):
    """Paired tapered pinnae on arching, gravity-deflected rachises."""
    rand = Random(seed * 901 + 676)
    for frond in range(11):
        a = frond * 2.39997 + rand.uniform(-0.24, 0.24)
        d = v(cos(a), sin(a))
        side = v(-sin(a), cos(a))
        radius = rand.uniform(0.39, 0.73)
        height = rand.uniform(0.352, 0.673) * (1.12 - 0.039 * frond)
        spine = bezier(
            (0, 0, -0.045),
            UP * (height * 0.836),
            d * (radius * 0.47) + UP * (height * 1.273),
            d * radius + UP * (height * 0.413),
            11,
        )
        color = rand.choice(("leaf1", "leaf2", "leaf2", "leaf3"))
        if compact:
            # A curved rachis follows the frond, retaining all paired pinnae.
            # The terminal leaflet itself continues the spine to its tip.
            rib = [p + side * dx for p in spine[:-1] for dx in (-0.005, 0.005)]
            b.add(
                rib,
                [(i, i + 2, i + 3, i + 1) for i in range(0, len(rib) - 2, 2)],
                color,
            )
        else:
            b.tube(spine, 0.0041, color, n=4)
        for i in range(2, 11):
            t = i / 11.0
            width = (0.02 + 0.103 * sin(t * pi) ** 0.87) * (1.06 - 0.22 * t)
            for s in (-1, 1):
                u = spine[i]
                f = (spine[i + 1] - u).normalized()
                ridge = (
                    u
                    + side * (width * s * 0.54)
                    + f * (width * 0.246)
                    + UP * (0.018 * (1.0 - t))
                )
                tip = u + side * (width * s) + f * (width * 0.77) - UP * (0.011 * t)
                pts = (u, ridge - f * 0.023, ridge + UP * 0.003, ridge + f * 0.023, tip)
                faces = ((0, 1, 2), (0, 2, 3), (1, 4, 2), (2, 4, 3))
                if compact and i > 7:
                    pts = (pts[0], pts[1], pts[4], pts[3])
                    faces = ((0, 1, 2), (0, 2, 3))
                b.add(pts, [q[::-1] if s < 0 else q for q in faces], color)
        b.add(
            (
                spine[-2],
                spine[-1] + side * 0.023,
                spine[-1] + d * 0.067,
                spine[-1] - side * 0.023,
            ),
            [(0, 3, 2, 1)],
            "leaf3",
        )


def sedge(b, seed, *, compact=False):
    rand = Random(139 * seed + 9)
    for k in range(63):
        a = k * 2.39996
        d = v(cos(a), sin(a))
        side = v(-sin(a), cos(a))
        length = rand.uniform(0.236, 0.573)
        lean = rand.random()
        start = d * rand.uniform(0.018, 0.114)
        width = rand.uniform(0.006, 0.019)
        verts = []
        steps = (0.0, 0.542, 1.0) if compact else (0.0, 0.25, 0.5, 0.75, 1.0)
        for t in steps:
            base = (
                start
                + d * (length * lean * t**1.65)
                + UP * (length * t * (1.12 - lean * t * t * 0.634) - 0.015)
            )
            edge = (side * cos(0.95 * t) + d * sin(0.95 * t)) * (width * (1 - 0.98 * t))
            verts.extend([base - edge, base + edge])
        b.add(
            verts[:-1] if compact else verts,
            [(0, 1, 3, 2), (2, 3, 4)]
            if compact
            else [(i, i + 1, i + 3, i + 2) for i in (0, 2, 4, 6)],
            rand.choice(("leaf1", "leaf2", "grass", "grass1" if seed % 2 else "leaf3")),
        )
        if k % 12 == 1:
            tip = UP * (length * 1.291) + d * 0.233
            b.rod(start, tip, 0.002, "grass", n=3 if compact else 4)
            b.rod(
                tip,
                tip + UP * 0.087 + d * 0.043,
                0.008,
                "flower",
                n=3 if compact else 5,
            )


def manzanita(b, seed, *, compact=False):
    rand = Random(1241 + seed * 3)
    for j in range(10):
        a = 2.399965 * j + rand.random() * 0.476
        f = v(cos(a), sin(a))
        side = v(-sin(a), cos(a))
        h = rand.uniform(0.362, 0.994)
        length = rand.uniform(0.212, 0.708)
        stem = bezier(
            f * 0.087 - UP * 0.012,
            f * 0.137 + UP * (h * 0.55),
            f * length + UP * (h * 0.54),
            f * length + UP * h,
            6,
        )
        b.tube(stem, 0.010, "heart", n=3 if compact else 5)
        for t in range(3, 7):
            d = (side * (1 if t % 2 else -1) + f * 0.324).normalized()
            end = stem[t] + d * 0.149 + UP * 0.167
            if compact:
                # The taper dies inside a terminal leaf.
                base = stem[t]
                b.add(
                    [
                        base + f * 0.007,
                        base - f * 0.005 + side * 0.006,
                        base - f * 0.005 - side * 0.006,
                        end,
                    ],
                    [(0, 1, 3), (1, 2, 3), (2, 0, 3)],
                    "heart",
                )
            else:
                b.rod(stem[t], end, 0.005, "heart", n=4)
            for k in range(7):
                angle = 2.399965 * k + rand.random() * 0.394
                direct = v(cos(angle), sin(angle))
                across = UP.cross(direct)
                orig = end.lerp(stem[t], k * 0.129)
                tip = (
                    orig
                    + direct * rand.uniform(0.124, 0.212)
                    + UP * rand.uniform(0.011, 0.089)
                )
                center = (orig + tip) * 0.5
                off = across * rand.uniform(0.028, 0.062)
                points = [orig, center - off, center + UP * 0.016, center + off, tip]
                tint = rand.choice(
                    ("leaf", "leaf1", "leaf1", "leaf2" if t > 4 else "leaf")
                )
                if compact and k % 2:
                    b.add(
                        [orig, center - off, tip + UP * 0.016, center + off],
                        [(0, 1, 2), (0, 2, 3)],
                        tint,
                    )
                else:
                    b.add(points, [(0, 1, 2), (0, 2, 3), (1, 4, 2), (2, 4, 3)], tint)


def bloom(b, seed, *, compact=False):
    rand = Random(81 + seed * 123)
    for i in range(15 if compact else 18):
        x = rand.uniform(-0.280, 0.280)
        y = rand.uniform(-0.189, 0.189)
        c = v(x, y, rand.uniform(0.224, 0.409))
        b.rod(v(x * 0.57, y * 0.57, -0.016), c, 0.0022, "leaf2", n=3 if compact else 4)
        b.cyl(c, 0.015, 0.013, "grass1", n=4 if compact else 6)
        for k in range(5):
            d = v(cos(k * tau / 5.0), sin(k * tau / 5.0))
            across = UP.cross(d) * 0.016
            q = c + d * 0.025 + UP * 0.009
            b.add(
                (c, q - across, q + d * 0.015 + UP * 0.006, q + across),
                [(0, 1, 2, 3)],
                "poppy" if seed % 3 == 0 else "flower",
            )


def rock(site, p, size, seed=None):
    rng = site.rng
    seed = rng.randrange(9) if seed is None else seed
    dimensions = (
        size,
        size * rng.uniform(0.634, 0.968),
        size * rng.uniform(0.681, 1.284),
    )
    site.instance(
        f"Creek boulder {seed}",
        xf(p, rng.random() * tau, dimensions),
        lambda b: boulder(b, seed, compact=not site.wet),
    )


def planted(site, p, kind, size=1.0, seed=None):
    rng = site.rng
    seed = rng.randrange(3) if seed is None else seed
    fn = {
        "Sedge": sedge,
        "Fern": sword_fern,
        "Manzanita": manzanita,
        "Bloom": bloom,
        "Shingle": pebble_mat,
    }[kind]

    def grow(b):
        if kind == "Shingle" or site.wet:
            fn(b, seed)
        else:
            fn(b, seed, compact=True)

    site.instance(f"{kind} {seed}", xf(p, rng.random() * tau, size), grow)


def bench(b):
    for x in (-1.040, 1.040):
        b.box((x, 0, 0.189), (0.161, 0.476, 0.378), "slate", 0.019, 0.005, n=2)
        b.box((x, 0, 0.371), (0.192, 0.569, 0.041), "bronze", 0.017, 0.005, n=2)
        for y in (-0.148, 0.148):
            b.cyl((x, y, 0.387), 0.036, 0.038, "gold", n=10, b=0.004)
    b.box((0, 0, 0.369), (2.856, 0.424, 0.064), "heart", 0.022, 0.013, n=3)
    for j in range(5):
        y = (j - 2) * 0.126
        b.box(
            (0, y, 0.442),
            (2.97, 0.115, 0.086),
            "wood" if j % 2 else "beam",
            0.019,
            0.010,
            n=3,
        )
        for x in (-1.034, 1.034):
            b.socket((x, y, 0.485), 0.008, mat="bronze", n=8)


def lantern(b):
    b.cyl((0, 0, 0.033), 0.104, 0.065, "slate", n=12, b=0.005)
    b.cyl((0, 0, 0.258), 0.065, 0.461, "bronze", n=12, b=0.005)
    b.cyl((0, 0, 0.483), 0.077, 0.042, "gold", n=12, b=0.004)
    b.cyl((0, 0, 0.543), 0.059, 0.089, "glow", n=12, b=0.006)
    b.cyl((0, 0, 0.612), 0.093, 0.052, "bronze", n=12, b=0.007)


def small_tree(b, seed):
    """Multi-stem courtyard shrub with airy fans of elliptical leaves."""
    rand = Random(131 * seed + 53)
    for i in range(5):
        a = i * 2.3996 + rand.uniform(-0.24, 0.24)
        d = v(cos(a), sin(a))
        height = rand.uniform(1.34, 2.38)
        length = rand.uniform(0.35, 0.871)
        spine = bezier(
            d * 0.078 - UP * 0.041,
            d * 0.181 + UP * 0.862,
            d * length + UP * (height * 0.651),
            d * length + UP * height,
            6,
        )
        b.tube(spine, 0.032, "heart", n=6)
        for j in range(2, 7):
            arr = UP.cross(d) * (1 if j % 2 else -1)
            offset = arr * rand.uniform(0.24, 0.57) + d * 0.171 + UP * 0.267
            root = spine[j]
            tip = root + offset
            b.rod(root, tip, 0.015, "heart", n=5)
            for t in range(3):
                sub = (
                    tip.lerp(root, 0.16 * t)
                    + UP * (0.147 * t)
                    + arr * (t * 0.126 - 0.13)
                )
                b.rod(tip.lerp(root, 0.33), sub, 0.006, "heart", n=4)
                for k in range(10):
                    ang = k * 2.3993 + rand.random() * 0.74
                    f = v(cos(ang), sin(ang))
                    across = UP.cross(f)
                    origin = tip.lerp(sub, 1 - k * 0.079)
                    finish = (
                        origin
                        + f * rand.uniform(0.138, 0.315)
                        + UP * rand.uniform(-0.065, 0.157)
                    )
                    mid = (origin + finish) * 0.5
                    width = rand.uniform(0.033, 0.080)
                    b.add(
                        (
                            origin,
                            mid - across * width,
                            mid + UP * 0.018,
                            mid + across * width,
                            finish,
                        ),
                        [(0, 1, 2), (0, 2, 3), (1, 4, 2), (2, 4, 3)],
                        rand.choice(("leaf", "leaf1", "leaf1", "leaf2", "leaf3")),
                    )


def carpet(b, seed):
    """Prostrate evergreen rosettes under the taller fern and sedge canopies."""
    rng = Random(1391 + seed * 3)
    for k in range(17):
        root = v(
            rng.uniform(-0.478, 0.479),
            rng.uniform(-0.345, 0.345),
            rng.uniform(-0.02, 0.024),
        )
        hue = rng.choice(
            ("leaf1", "leaf2", "grass", "leaf3", "grass1" if seed == 2 else "leaf2")
        )
        for leaf in range(8):
            angle = 2.4 * leaf + seed + k
            d = v(cos(angle), sin(angle))
            side = UP.cross(d)
            length = rng.uniform(0.093, 0.248)
            h = rng.uniform(0.042, 0.213)
            mid = root + d * (length * 0.521) + UP * (h * 0.863)
            tip = root + d * length + UP * h * 0.439
            width = 0.159 * length
            b.add(
                (root, mid - side * width, tip, mid + side * width),
                [(0, 1, 2), (0, 2, 3)],
                hue,
            )
    for k in range(14):
        origin = v(rng.uniform(-0.490, 0.490), rng.uniform(-0.361, 0.361), 0)
        d = UP * rng.uniform(0.074, 0.247) + v(
            rng.uniform(-0.062, 0.062), rng.uniform(-0.062, 0.062), 0
        )
        offset = v(0.027, -0.012, 0)
        b.add(
            (origin - offset, origin + offset, origin + d, origin + d * 0.488 + offset),
            [(0, 1, 3), (0, 3, 2)],
            "grass",
        )


def thicket(b, seed):
    """Sparse outer woodland undergrowth, silhouette first at grazing angles."""
    rng = Random(775 + seed)
    for j in range(14):
        angle = j * 2.3999
        d = v(cos(angle), sin(angle))
        q = d * rng.uniform(0.17, 1.176)
        h = rng.uniform(0.414, 1.124)
        top = q + UP * h
        b.rod(q * 0.67 - UP * 0.034, top, 0.013, "heart", n=4)
        for k in range(12):
            o = top - UP * (h * 0.039 * k)
            a = angle + k * 2.3998
            f = v(cos(a), sin(a))
            u = UP.cross(f)
            p = o + f * 0.251 + UP * 0.044
            b.add(
                (o, p - u * 0.134, p + f * 0.261 - UP * 0.071, p + u * 0.134),
                [(0, 1, 2), (0, 2, 3)],
                rng.choice(("leaf", "leaf1", "leaf1", "leaf2", "grass")),
            )
