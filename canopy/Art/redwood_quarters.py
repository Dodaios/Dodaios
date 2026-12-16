"""A small timber town. Occupied facades, roof gardens, halls and trading stalls."""

from math import atan2, cos, pi, sin, tau
from random import Random

from redwood_blocks import LOTS, avenue
from redwood_land import WALK, UP, heading, shade, v
from stations_kit import xf

CIVIC = {
    "kelp": ((0.019, 0.088, 0.081), "metal", 0.35, 0.49),
    "patina": ((0.066, 0.185, 0.164), "metal", 0.43, 0.41),
    "oxide": ((0.379, 0.102, 0.049), "metal", 0.45, 0.42),
    "porcelain": ((0.644, 0.617, 0.516), "stone", 0.68),
    "transom": ((0.056, 0.124, 0.139), "paint", 0.176, 0.37),
    "sky pane": ((0.101, 0.193, 0.196), "paint", 0.169, 0.43),
    "amber pane": ((0.432, 0.263, 0.128), "paint", 0.31, 0.13, 0.34),
    "lit pane": ((0.709, 0.422, 0.182), "glow", 0.32, 0.08, 0.92),
    "twilight": ((0.12, 0.183, 0.209), "paint", 0.237, 0.4),
    "slat": ((0.255, 0.122, 0.054), "wood", 0.44),
    "sedum": ((0.125, 0.214, 0.058), "turf", 0.74),
    "willow": ((0.309, 0.342, 0.085), "leaf", 0.57),
    "saffron": ((0.885, 0.379, 0.033), "cloth", 0.697),
    "muslin": ((0.89, 0.801, 0.548), "cloth", 0.671),
    "clay": ((0.601, 0.183, 0.064), "cloth", 0.69),
    "cedar cloth": ((0.052, 0.286, 0.232), "cloth", 0.61),
}
ROOM = 3.32


def crown(b, r, p, size):
    """Forked bay trees rooted in built-in planters, with uneven leaf clusters."""
    trunk = p + UP * (size * 0.78)
    b.rod(p - UP * 0.047, trunk, 0.07 * size, "slat", n=5)
    for k in range(5):
        d = v(cos(k * 2.4), sin(k * 2.4))
        top = trunk + (UP * r.uniform(-0.041, 0.41) + d * r.uniform(0.09, 0.47)) * size
        b.rod(trunk - UP * (size * 0.44), top, 0.036 * size, "slat", n=4)
        width = r.uniform(0.31, 0.52) * size
        for j in range(8):
            axis = v(cos(j * 2.4 + k), sin(j * 2.4 + k))
            p = top.lerp(trunk - UP * (size * 0.44), 0.037 * j)
            tip = (
                p
                + axis * (r.uniform(0.58, 1.09) * width)
                + UP * (r.uniform(0.219, 0.989) * width)
            )
            mid = p.lerp(tip, 0.545)
            wing = UP.cross(axis) * width * r.uniform(0.23, 0.438)
            b.add(
                (p, mid - wing, mid + UP * width * 0.205, mid + wing, tip),
                [(0, 1, 2), (0, 2, 3), (1, 4, 2), (2, 4, 3)],
                r.choice(("leaf1", "leaf2", "reed", "leaf1")),
            )


def lobby(b, y):
    # A recessed entry, continuous lintel and two book-matched cedar leaves.
    b.box((0, y + 0.031, 1.327), (2.846, 0.229, 2.668), "bronze")
    for s in (-1, 1):
        b.box((s * 0.621, y - 0.104, 1.223), (1.222, 0.088, 2.471), "wood")
        b.box((s * 0.617, y - 0.16, 1.61), (0.89, 0.034, 1.38), "transom")
        b.rod(
            (s * 0.129, y - 0.207, 0.688),
            (s * 0.129, y - 0.207, 1.419),
            0.032,
            "gold",
            n=6,
        )
    b.box((0, y - 0.312, 2.728), (3.673, 0.929, 0.164), "beam", 0.103, n=2)
    b.box((0, y - 0.714, 2.631), (3.544, 0.073, 0.054), "waylight")


def curtain(b, r, w, d, h, mat, level):
    # Opaque interiors beyond these reflecting panes avoid stacks of blended glass.
    b.box((0, 0, h * 0.5), (w - 0.072, d - 0.072, h - 0.041), "smoke", 0.13, n=2)
    for side in range(4):
        span, depth = (d, w) if side % 2 else (w, d)
        bays = max(3, round(span / 1.82))
        pitch = (span - 0.139) / bays
        with b.at(rot=side * pi / 2):
            for i in range(bays):
                x = (i + 0.5 - bays * 0.5) * pitch
                material = r.choice(
                    (
                        "transom",
                        "transom",
                        "sky pane",
                        "twilight",
                        "smoke",
                        "amber pane",
                        "lit pane",
                    )
                )
                b.box(
                    (x, -depth / 2, h * 0.506),
                    (pitch - 0.079, 0.094, h - 0.423),
                    material,
                )
                b.box(
                    (x - pitch * 0.5, -depth / 2 - 0.014, h * 0.502),
                    (0.112, 0.227, h - 0.052),
                    mat,
                )
                if (level + side * 2 + i) % 4 == 1:
                    b.box(
                        (x, -depth / 2 - 0.094, h * 0.741),
                        (pitch - 0.112, 0.121, 0.416),
                        "beam",
                    )
            b.box((0, -depth / 2 - 0.052, 0.308), (span - 0.31, 0.151, 0.428), mat)
            b.box(
                (0, -depth / 2 - 0.033, h - 0.194),
                (span - 0.254, 0.134, 0.267),
                "bronze",
            )


def solar(b, w, d, z):
    for j in range(2):
        with b.at((0, (j - 0.5) * d * 0.43, z + 0.29), (0.173, 0, 0)):
            b.box((0, 0, 0), (w, 0.401 * d, 0.081), "silver")
            for k in range(6):
                b.box(
                    ((k - 2.5) * w / 6.1, 0, 0.054),
                    (w / 6.25, d * 0.378, 0.049),
                    "smoke",
                )
        for s in (-1, 1):
            b.box(
                (w * s * 0.36, (j - 0.5) * d * 0.43, z + 0.122),
                (0.066, 0.291 * d, 0.287),
                "bronze",
            )


def terrace(b, lot, r, trim):
    """Mass timber housing steps back from the corner by alternating garden bays."""
    w, d = lot.width, lot.depth
    for level in range(lot.floors):
        z = level * ROOM
        cut = 1.27 * (level // 2)
        depth = d - 2.31 - 0.38 * (level % 2)
        side = 1 if level % 2 else -1
        with b.at((side * cut * 0.22, side * 0.12, z)):
            b.box(
                (0, 0, 0.071), (w - 0.34 - cut, d - 0.31, 0.254), "porcelain", 0.45, n=3
            )
            curtain(
                b,
                r,
                w - 2.01 - cut,
                depth,
                ROOM,
                "wood" if level % 2 else "slat",
                level,
            )
            for s in (-1, 1):
                y = s * (d * 0.5 - 0.461)
                span = w - cut - 1.42
                if level == 0 and s < 0:
                    continue
                b.box((0, y, 0.344), (span, 0.371, 0.401), trim, 0.119, n=2)
                for k in range(5):
                    b.box(
                        ((k - 2) * span / 5, y, 0.559),
                        (span * 0.184, 0.314, 0.219 + r.uniform(0.014, 0.22)),
                        r.choice(("leaf1", "sedum", "reed")),
                        0.123,
                        n=2,
                    )
                b.rod(
                    (-0.5 * span, y, 1.181),
                    (0.5 * span, y, 1.181),
                    0.037,
                    "bronze",
                    n=5,
                )
                for i in range(7):
                    x = (i / 6 - 0.5) * span
                    b.rod((x, y, 0.384), (x, y, 1.18), 0.026, "bronze", n=5)
        if level == 0:
            lobby(b, -d * 0.5 + 1.018)
    z = lot.floors * ROOM
    b.box((0, 0, z + 0.079), (w - 0.531, d - 0.413, 0.356), trim, 0.43, n=3)
    b.box((0, 0, z + 0.237), (w - 1.03, d - 0.86, 0.224), "sedum", 0.42, n=3)
    solar(b, w * 0.49, d * 0.63, z + 0.313)
    for side in (-1, 1):
        for j in range(2):
            crown(
                b,
                r,
                v(side * (w * 0.5 - 1.89), (j - 0.5) * d * 0.39, z + 0.339),
                r.uniform(0.82, 1.45),
            )


def sawtooth(b, lot, r, trim):
    """Paired lantern roofs carried on a rhythm of exposed timber bents."""
    w, d = lot.width, lot.depth
    for j in range(lot.floors):
        with b.at((0, 0, j * ROOM)):
            curtain(b, r, w - 1.512, d - 1.89, ROOM, "wood", j)
            b.box((0, 0, 0.055), (w - 0.851, d - 0.791, 0.228), trim)
    for i in range(6):
        x = (i - 2.5) * (w - 1.722) / 5
        b.box(
            (x, -0.5 * d + 0.656, ROOM * 0.5 * lot.floors),
            (0.191, 0.29, ROOM * lot.floors + 0.139),
            "beam",
        )
    lobby(b, -0.5 * d + 0.85)
    z = ROOM * lot.floors
    b.box((0, 0, z + 0.048), (w - 0.347, d - 0.326, 0.35), "wood")
    n = 2 if w < 16 else 3
    span = (w - 0.42) / n
    for i in range(n):
        with b.at(((i + 0.5 - n * 0.5) * span, 0, z + 0.142)):
            rise = span * 0.296
            for y in (d * 0.5 - 0.443, -d * 0.5 + 0.443):
                b.add(
                    [(-span * 0.5, y, 0), (span * 0.5, y, 0), (0.173 * span, y, rise)],
                    [(0, 1, 2)],
                    "sky pane",
                )
            for a, c, h, t, key in (
                (-0.5, 0.173, 0, rise, trim),
                (0.173, 0.5, rise, 0, "sky pane"),
            ):
                angle = -atan2(t - h, (c - a) * span)
                length = ((span * (c - a)) ** 2 + (t - h) ** 2) ** 0.5
                with b.at(((a + c) * span * 0.5, 0, (t + h) * 0.5), rot=(0, angle, 0)):
                    b.box((0, 0, 0), (length - 0.017, d - 0.171, 0.141), key)
                    for j in range(7):
                        b.box(
                            (0, (j - 3) * (d - 0.363) / 6, 0.069),
                            (length - 0.152, 0.042, 0.065),
                            "copper",
                        )


def lantern(b, lot, r, trim):
    """Oval floor plates with an external screen following the crown profile."""
    w, d = lot.width * 0.5, lot.depth * 0.5
    n = 24
    for j in range(lot.floors):
        z = j * ROOM
        a, breadth = w - 1.35, d - 1.33
        b.cyl(
            (0, 0, z + 0.061),
            w - 0.142,
            0.292,
            "porcelain",
            n=32,
            oval=(d - 0.141) / (w - 0.142),
        )
        b.cyl(
            (0, 0, z + 0.245),
            w - 0.171,
            0.113,
            trim,
            n=32,
            oval=(d - 0.16) / (w - 0.171),
        )
        base = [
            v(cos(tau * i / n) * a, sin(tau * i / n) * breadth, z + 0.177)
            for i in range(n)
        ]
        for i, p in enumerate(base):
            q = base[(i + 1) % n]
            b.add(
                (p, q, q + UP * 3.061, p + UP * 3.061),
                [(0, 1, 2, 3)],
                r.choice(("transom", "sky pane", "sky pane", "lit pane", "twilight")),
            )
            b.rod(p - UP * 0.075, p + UP * 3.173, 0.094, "wood", n=6)
            f = (i + 0.48 * j) * tau / n
            if j or abs(f - pi * 1.5) > 0.49:
                u = v((w - 0.533) * cos(f), (d - 0.479) * sin(f), z + 0.235)
                t = v(
                    (w - 0.533) * cos(f + 0.074),
                    (d - 0.479) * sin(f + 0.074),
                    z + ROOM + 0.022,
                )
                b.rod(u, t, 0.118, "beam" if i % 4 else trim, n=6)
            if j and (i + 3 * j) % 7 == 1:
                b.cyl((p.x, p.y, z + 0.469), 0.46, 0.356, "wood", n=8)
                crown(b, r, p + UP * 0.424, 0.85)
    lobby(b, -d + 1.079)
    z = lot.floors * ROOM
    b.cyl(
        (0, 0, z + 0.105), w - 0.137, 0.453, trim, n=36, oval=(d - 0.129) / (w - 0.137)
    )
    b.cyl(
        (0, 0, z + 0.336),
        w - 0.354,
        0.183,
        "sedum",
        n=36,
        oval=(d - 0.35) / (w - 0.354),
    )
    b.lathe(
        (0, 0, z + 0.25),
        ((0.105, w * 0.58), (1.07, w * 0.51), (1.503, w * 0.286)),
        "sky pane",
        n=24,
        oval=d / w,
    )
    for j in range(12):
        a = j * tau / 12
        b.rod(
            (w * 0.58 * cos(a), d * 0.58 * sin(a), z + 0.41),
            (w * 0.284 * cos(a), d * 0.284 * sin(a), z + 1.79),
            0.065,
            "copper",
            n=6,
        )
    b.cyl((0, 0, z + 1.76), w * 0.31, 0.162, "beam", n=24, oval=d / w)


def glasshouse(b, lot, r, trim):
    """A transparent barrel-vaulted nursery with individual planted tables."""
    w, d = lot.width, lot.depth
    n = round(w / 1.44)

    def hoop(x):
        return (
            [v(x, -d * 0.5 + 0.44, 0)]
            + [
                v(
                    x,
                    -(d * 0.5 - 0.44) * cos(i * pi / 14),
                    2.72 + sin(i * pi / 14) * 2.76,
                )
                for i in range(15)
            ]
            + [v(x, d * 0.5 - 0.44, 0)]
        )

    left, right = hoop(-0.5 * w + 0.412), hoop(0.5 * w - 0.412)
    b.add(
        left + right, [(j, j + 17, j + 18, j + 1) for j in range(16) if j != 0], "glass"
    )
    b.add(left, [tuple(range(17))], "glass")
    b.add(right, [tuple(reversed(range(17)))], "glass")
    for j in range(n + 1):
        b.tube(hoop((j / n - 0.5) * (w - 0.818)), 0.119, "beam", n=6)
    for j in (1, 5, 8, 11, 15):
        b.rod(left[j] + v(0.041, 0), right[j] - v(0.041, 0), 0.112, trim, n=7)
    for s in (-1, 1):
        y = s * d * 0.21
        b.box((0, y, 0.412), (w - 1.682, 1.271, 0.742), "wood", 0.177, n=2)
        b.box((0, y, 0.758), (w - 1.853, 1.168, 0.144), "earth", 0.133, n=2)
        for i in range(6):
            crown(
                b, r, v((i - 2.5) * (w - 3.22) / 5, y, 0.812), r.uniform(0.671, 1.249)
            )


def market(b, lot, r, trim):
    w = lot.width
    color = r.choice(("clay", "cedar cloth", "saffron"))
    n = round(w / 4.15)
    for k in range(n):
        width = (w - 0.35) / n
        x = (k + 0.5 - n * 0.5) * width
        with b.at((x, 0, 0)):
            for s in (-1, 1):
                for t in (-1, 1):
                    b.box(
                        ((width * 0.5 - 0.302) * s, 1.529 * t, 1.429),
                        (0.111, 0.122, 2.92),
                        "wood",
                    )
                b.rod(
                    (s * (width * 0.5 - 0.302), -1.61, 2.864),
                    (s * (width * 0.5 - 0.302), 1.552, 2.864),
                    0.117,
                    "beam",
                    n=6,
                )
            for i in range(8):
                x = (i - 3.5) * width / 8
                for s in (-1, 1):
                    b.box(
                        (x, 1.18 * s, 3.012),
                        (width / 8 - 0.005, 2.44, 0.079),
                        "muslin" if i % 2 else color,
                        rot=(-s * 0.241, 0, 0),
                    )
            b.box((0, 0.086, 0.51), (width - 0.489, 1.071, 0.956), trim, 0.131, n=2)
            b.box((0, 0.086, 0.997), (width - 0.391, 1.184, 0.086), "beam", 0.147, n=2)
            for j in range(4):
                x = (j - 1.5) * (width - 0.654) / 4
                b.box((x, -0.025, 1.131), ((width - 0.763) / 4, 0.836, 0.211), "wood")
                key = r.choice(("poppy", "reed", "saffron", "leaf2"))
                for a in range(5):
                    b.cyl(
                        (
                            x + 0.145 * cos(a * 2.4),
                            -0.021 + 0.222 * sin(a * 2.4),
                            1.255,
                        ),
                        0.122,
                        0.202,
                        key,
                        n=6,
                    )
            b.rod((0.0, 0.29, 2.62), (0, 0.29, 3.184), 0.023, "bronze", n=5)
            b.cyl((0, 0.29, 2.493), 0.194, 0.254, "waylight", n=8)


def worker(b, step):
    """A street-scale courier matching the enamel and graphite studio livery."""
    for s in (-1, 1):
        x = s * 0.127
        ankle = v(x, s * step, 0.149)
        knee = v(x, s * step * 0.51 - 0.096, 0.459)
        hip = v(x, 0, 0.784)
        b.box(ankle - v(0, 0.044, 0.061), (0.19, 0.331, 0.172), "smoke", 0.051, n=2)
        for q, p in ((ankle, knee), (knee, hip)):
            b.rod(q, p, 0.073, "smoke", n=6)
            b.rod(q.lerp(p, 0.079), p.lerp(q, 0.126), 0.091, "ivory", n=7)
        shoulder = v(s * 0.278, 0, 1.185)
        joint = v(0.326 * s, -s * step * 0.67, 0.933)
        hand = v(0.316 * s, -s * step - 0.067, 0.779)
        b.rod(shoulder, joint, 0.079, "ivory", n=7)
        b.rod(joint, hand, 0.067, "porcelain", n=7)
        b.cyl(hand, 0.069, 0.147, "smoke", n=6)
    b.cyl((0, 0, 0.763), 0.201, 0.182, "bronze", n=10)
    b.box((0, 0, 1.019), (0.448, 0.36, 0.472), "ivory", 0.113, 0.041, n=2)
    b.box((0, 0.187, 1.022), (0.327, 0.158, 0.381), "persimmon", 0.049, n=2)
    b.cyl((0, 0, 1.259), 0.114, 0.186, "bronze", n=8)
    b.box((0, -0.013, 1.512), (0.524, 0.467, 0.412), "ivory", 0.139, 0.072, n=3)
    b.panel((0, -0.218, 1.501), (0.432, 0.122, 0.242), "smoke", 0.098, n=3)
    for s in (-1, 1):
        b.panel(
            (s * 0.081, -0.281, 1.519), (0.047, 0.021, 0.081), "headlight", 0.021, n=2
        )


def townspeople(site):
    site.section("Station commuters")
    r = Random(23575)
    for j in range(4):
        with_x, with_y = avenue(j * 80, False)
        for k in range(6):
            a = (-1 if k % 2 else 1) * (1.71 + 3.99 * (k // 2) + r.uniform(-0.27, 0.53))
            turn = j * pi / 2
            x, y = with_x + cos(turn) * a, with_y + sin(turn) * a
            x, y = (
                x - sin(turn) * r.uniform(0.03, 1.07),
                y + cos(turn) * r.uniform(0.018, 1.047),
            )
            site.instance(
                "Civic courier",
                xf((x, y, -0.46), turn + r.uniform(-0.35, 0.36) + pi * (k % 2)),
                lambda b: worker(b, 0.146),
            )
    for j in (27, 52, 98, 133, 187, 209, 271, 293):
        p = v(*avenue(j, True))
        angle = heading(v(*avenue(j + 1, True)) - p) + pi / 2
        for k in range(1 + j % 2):
            q = (
                p
                + v(-sin(angle), cos(angle)) * k * 0.903
                + v(cos(angle), sin(angle)) * 0.511 * k
            )
            site.instance(
                "Civic courier", xf(q - UP * 0.457, angle), lambda b: worker(b, 0.146)
            )


def town(site):
    site.section("Timber city")
    for key, spec in CIVIC.items():
        site.palette[key] = shade(key, *spec)
    types = {
        "lantern": lantern,
        "terrace": terrace,
        "gable": sawtooth,
        "market": market,
        "glasshouse": glasshouse,
    }
    for i, lot in enumerate(LOTS):

        def build(b):
            b.box(
                (0, 0, -0.147),
                (lot.width, lot.depth, 0.283),
                "porcelain",
                0.421,
                0.032,
                n=3,
            )
            r = Random(1417 + 155 * i)
            types[lot.style](b, lot, r, r.choice(("patina", "oxide", "kelp", "copper")))

        site.instance(
            f"Arroyo {lot.style} {i}", xf((lot.x, lot.y, WALK), lot.yaw), build
        )
    townspeople(site)
