"""Low planted shelves along the south creek, in metres above the waterline."""

from math import cos, sin, tau
from random import Random

from redwood_land import UP, heading, v
from stations_kit import xf


def stone(b, rng, x, y, rx, ry, height, material):
    """Fractured shoulders over a darker wet foot. Both share the waterline rim."""
    count = 9 if rx > 0.32 else 6
    phase = rng.uniform(-0.4, 0.4)
    tilt = rng.uniform(-0.26, 0.23)
    points = []
    for i in range(count):
        a = phase + tau * (i + rng.uniform(-0.16, 0.16)) / count
        points.append(v(rx * cos(a), ry * sin(a)) * rng.uniform(0.86, 1.08))

    def ring(scale, z, slope):
        return [
            v(
                x + p.x * scale + z * tilt * 0.26,
                y + p.y * scale,
                z + slope * (p.x * tilt + p.y * 0.14 + rng.uniform(-0.024, 0.024)),
            )
            for p in points
        ]

    # Bury neighbouring blocks at different depths to keep their soles distinct.
    foot = ring(0.84, -0.125 - 0.14 * height, 0.0)
    rim = ring(1.0, min(height * 0.22, 0.063), 0.055)
    shoulder = ring(0.93, height * 0.65, 0.42)
    crest = ring(0.61, height, 0.68)
    faces = [
        (j, (j + 1) % count, (j + 1) % count + count, j + count) for j in range(count)
    ]
    b.add(foot + rim, faces + [tuple(reversed(range(count)))], "stone4")
    b.add(rim + shoulder, faces, material)
    b.add(shoulder + crest, faces, material)
    # A shallow, asymmetric crown catches the strip of light along the creek.
    b.add(
        crest + [v(x + height * tilt * 0.26, y, height * 1.08)],
        [(i, (i + 1) % count, count) for i in range(count)],
        material,
    )


def fern(b, rng, root, size):
    """Cut each sloping frond into paired, forward-swept pinnae."""
    for i in range(9):
        a = 2.4 * i + rng.uniform(-0.3, 0.3)
        out = v(cos(a), sin(a))
        side = UP.cross(out)
        rise = size * (1.14 - i * 0.069) * rng.uniform(0.86, 1.09)
        reach = size * (0.32 + i * 0.069)
        color = rng.choice(("leaf1", "leaf2", "leaf3")) if i < 6 else "leaf1"
        spine = [
            root + out * (reach * t**1.54) + UP * (rise * t * (2.31 - 1.89 * t))
            for t in (j / 9 for j in range(10))
        ]
        sections = [[p - side * 0.009, p + side * 0.009] for p in spine]
        b.add(
            [p for pair in sections for p in pair],
            [(i, i + 2, i + 3, i + 1) for i in range(0, 18, 2)],
            color,
        )
        for j in range(1, 9):
            step = spine[j + 1] - spine[j]
            width = size * (0.031 + 0.137 * sin(j * 0.324))
            for sign in (-1, 1):
                edge = side * (sign * width)
                a = spine[j] + step * 0.08
                mid = a + edge * 0.55 + step * 0.42 + UP * (0.019 * size)
                tip = a + edge + step * 0.79 - UP * (0.016 * size)
                faces = [(0, 1, 2), (0, 2, 3), (3, 2, 4)]
                b.add(
                    [a, a + step * 0.66, mid + step * 0.31, mid - step * 0.31, tip],
                    faces if sign > 0 else [f[::-1] for f in faces],
                    color,
                )


def rosette(b, rng, root, size):
    """Broad folded blades hold together as a mass in the distant cutaway view."""
    for i in range(15):
        a = i * 2.4 + rng.uniform(-0.26, 0.26)
        out = v(cos(a), sin(a))
        side = UP.cross(out)
        height = rng.uniform(0.87, 1.08) * (1.12 - 0.049 * i)
        distance = rng.uniform(0.28, 0.33) + 0.026 * i
        span = rng.uniform(0.098, 0.163)
        color = (
            rng.choice(("leaf", "leaf1", "leaf2"))
            if i > 5
            else rng.choice(("leaf2", "leaf3"))
        )
        row = []
        for t, width in ((0, 0.07), (0.39, 0.63), (0.73, 1.0), (1, 0.05)):
            mid = root + size * (
                out * (distance * t**1.65) + UP * (height * t * (1.73 - t * 0.94))
            )
            wing = side * (width * span * size)
            row.extend((mid - wing, mid + UP * (width * size * 0.057), mid + wing))
        b.add(row, [(k, k + 3, k + 4, k + 1) for k in (0, 1, 3, 4, 6, 7)], color)


def rushes(b, rng, root, size):
    """Blade fans and a few bronze seed spikes growing out of the shallows."""
    for i in range(23):
        a = i * 2.4
        out = v(cos(a), sin(a))
        side = UP.cross(out)
        height = size * rng.uniform(0.34, 0.87)
        start = root + out * (0.156 * rng.random())
        bend = out * (rng.uniform(0.11, 0.58) * size)
        edge = side * rng.uniform(0.011, 0.024)
        mid = start + bend * 0.236 + UP * (height * 0.71)
        tip = start + bend + UP * height
        b.add(
            [start - edge, start + edge, mid + edge, mid - edge, tip],
            [(0, 3, 2, 1), (3, 4, 2)],
            rng.choice(("grass", "leaf2", "leaf3", "grass1")),
        )
        if i < 3:
            end = start + bend * 0.59 + UP * (size * (1 + 0.12 * i))
            b.rod(start, end, 0.008, "grass", n=4)
            b.rod(end, end + UP * (size * 0.159) + bend * 0.09, 0.019, "grass1", n=5)


def shelf(b, index):
    """One low root bed, several outcrops and two different scales of foliage."""
    rng = Random(783 + index * 257)
    side = 1 if index % 2 else -1
    # The bed penetrates the creek bottom. The upper rim supports the crowns.
    rim = [
        v(1.48 * cos(i * tau / 15), 0.61 * sin(i * tau / 15)) * rng.uniform(0.91, 1.08)
        for i in range(15)
    ]
    b.stack(
        [
            [p * r + UP * z for p in rim]
            for r, z in ((0.87, -0.114), (1.0, 0.04), (0.78, 0.16))
        ],
        "earth",
    )
    stone(
        b,
        rng,
        -0.37 * side,
        0.066,
        0.717,
        0.531,
        (0.77, 0.54, 1.02, 0.68)[index],
        ("stone2", "stone0", "stone5", "stone1")[index],
    )
    stone(b, rng, 0.162 * side, -0.391, 0.458, 0.292, 0.382, "stone1")
    stone(b, rng, 1.192 * side, -0.102, 0.445, 0.433, 0.247, "stone2")
    stone(b, rng, -1.278 * side, -0.242, 0.375, 0.331, 0.312, "stone5")
    for j in range(6):
        x = -1.14 + j * 0.45 + rng.uniform(-0.081, 0.081)
        stone(
            b,
            rng,
            x,
            -rng.uniform(0.518, 0.697),
            0.185,
            0.162,
            rng.uniform(0.105, 0.238),
            rng.choice(("stone0", "stone1", "stone2")),
        )
    fern(b, rng, v(0.585 * side, -0.151, 0.105), 1.03 if index != 2 else 0.807)
    if index == 2:
        rushes(b, rng, v(0.7 * side, -0.21, 0.044), 0.94)
        rushes(b, rng, v(0.406 * side, 0.066, 0.112), 0.69)
    else:
        rosette(
            b, rng, v(0.424 * side, 0.135, 0.115), (1.126, 1.62, 1.014, 0.813)[index]
        )
    if index == 0:
        fern(b, rng, v(-0.974 * side, 0.152, 0.113), 0.842)
    else:
        rosette(b, rng, v(-1.003 * side, 0.116, 0.079), 0.711)
    rushes(b, rng, v(-0.764 * side, -0.429, -0.107), 0.932 if index % 2 else 0.684)
    stone(b, rng, -0.77 * side, 0.511, 0.383, 0.224, 0.303, "stone1")


def shoal(b):
    """A broken chain of low stones tapering into open water."""
    rng = Random(3563)
    for x, y, size, material in (
        (-0.78, 0.016, 0.138, "stone1"),
        (-0.448, -0.08, 0.271, "stone0"),
        (0.021, 0.094, 0.349, "stone2"),
        (0.426, -0.109, 0.178, "stone5"),
        (0.738, -0.016, 0.098, "stone2"),
    ):
        stone(b, rng, x, y, size * 1.12, size, size * 0.71, material)
    rushes(b, rng, v(0.208, -0.19, -0.117), 0.593)


def bank_frame(path, distance, offset):
    """Follow the actual south arc from the entrance centre out to either bend."""
    sign = 1 if distance > 0 else -1
    run = sorted(
        (p + n * offset for p, _, n in path if sign * p.x > 0 and p.y < 0),
        key=lambda p: abs(p.x) + p.y,
    )
    start = v(0, min(p.y for p in run))
    remaining = abs(distance)
    for end in run:
        step = end - start
        if remaining <= step.length:
            return start.lerp(end, remaining / step.length), heading(step * sign)
        remaining -= step.length
        start = end
    raise ValueError("Creek planting extends beyond the south bank")


def plant(site, path, level):
    """Five shared meshes. Leave the walking strip and bridge approaches clear."""
    site.section("Creek shallows")
    # Stagger the tall plants and leave longer clear reaches between colonies.
    # Each tuple is distance along the offset bank, prototype, length and height.
    for distance, index, length, height in (
        (-5.85, 0, 1.02, 1.09),
        (-9.29, 2, 0.86, 0.69),
        (-16.45, 1, 1.27, 1.24),
        (-20.67, 3, 0.97, 0.83),
        (-23.93, 2, 0.80, 1.04),
        (-29.17, 0, 1.02, 0.66),
        (-32.89, 3, 0.94, 0.92),
        (-37.36, 0, 1.26, 1.08),
        (-43.18, 2, 1.03, 1.16),
        (-47.25, 1, 1.13, 0.87),
        (-52.55, 3, 1.07, 0.93),
        (-58.83, 2, 0.90, 0.89),
        (5.98, 2, 1.13, 1.17),
        (9.94, 1, 1.075, 0.88),
        (13.43, 3, 0.81, 0.64),
        (22.52, 3, 0.80, 0.63),
        (26.33, 1, 1.19, 1.28),
        (31.22, 2, 1.09, 1.11),
        (36.67, 1, 1.14, 1.09),
        (40.41, 3, 0.85, 0.82),
        (45.62, 0, 1.23, 1.11),
        (49.88, 1, 0.91, 0.88),
    ):
        setback = 0.37 + 0.361 * sin(1.472 * distance)
        p, angle = bank_frame(path, distance, 5.57 + setback)
        site.instance(
            f"Fern shelf {index}",
            xf(
                p + UP * level,
                angle + setback * cos(distance) * 0.44,
                (length, 0.99, height),
            ),
            lambda b: shelf(b, index),
        )
    for distance in (
        -40.3,
        -34.96,
        -25.86,
        -13.49,
        -11.76,
        -7.57,
        7.82,
        15.92,
        17.68,
        20.48,
        24.36,
        33.95,
        42.93,
    ):
        p, angle = bank_frame(path, distance, 5.57)
        jig = cos(1.68 * distance)
        p += v(sin(angle), -cos(angle)) * (1.51 + 0.19 * jig)
        site.instance(
            "Shingle and rushes",
            xf(
                p + UP * level,
                angle + jig * 0.52,
                (0.92 + jig * 0.136, 1.0, 1.0 + 0.25 * jig),
            ),
            shoal,
        )
