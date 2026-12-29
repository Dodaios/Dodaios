"""Canyon-map additions. A physical section model, ceramics and native agave."""

from math import cos, pi, sin
from random import Random

from campus_geom import UP, X, p
from campus_library import lathe
from campus_variant import PLINTH, exhibit, plinth, studio
from mesa_base import AXIS, LOW, SPAN, rope_height
from mesa_canyon import cross_section


def model(s):
    # The exhibit is cut from actual cross-sections of the surrounding canyon.
    layers = ("Sand", "Bluff", "Clay", "Buff")
    tones = {
        "baked": 2,
        "sand": 0,
        "buff": 3,
        "shale": 1,
        "bluff": 1,
        "silt": 2,
        "apricot": 0,
    }
    sections = []
    for j in range(31):
        d = (j - 15) * 3.392
        samples = []
        for point, key in cross_section(d):
            u = (point - LOW).dot(AXIS)
            if -2.01 <= u <= 164.0:
                samples.append((u, point.z, key))
        if not samples:
            raise RuntimeError("No canyon sections available")
        sections.append(samples)
    # Trim the top lips uniformly so the section has a continuous outer bound.
    n = min(len(row) for row in sections)
    grid = []
    for j, row in enumerate(sections):
        current = []
        for i, (u, z, _) in enumerate(row[:n]):
            current.append(
                PLINTH + p((u - 80) * 0.0168, (j - 15) * 0.055, 0.306 + z * 0.00792)
            )
        grid.append(current)
    for j in range(30):
        for i in range(n - 1):
            paint = layers[tones.get(sections[j][i][2], i % 4)]
            s.polygon(
                [grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i]], paint
            )
    for edge in (grid[0], grid[-1], [r[0] for r in grid], [r[-1] for r in grid]):
        for a, b in zip(edge, edge[1:]):
            s.polygon([a, p(a.x, a.y, PLINTH.z), p(b.x, b.y, PLINTH.z), b], "Clay")
    for sign in (-1, 1):

        def cable(t):
            return PLINTH + p(
                (SPAN * t - 80) * 0.0168, sign * 0.066, 0.413 + rope_height(t) * 0.00792
            )

        wire = [cable(i / 20) for i in range(21)]
        for a, b in zip(wire, wire[1:]):
            s.rod(a, b, 0.004, "Alloy", 5)
        for q in (wire[0], wire[-1]):
            s.box(q - UP * 0.074, 0.034, 0.027, 0.169, "Frame")
        q = cable(0.277 if sign < 0 else 0.671)
        s.box(q - UP * 0.067, 0.111, 0.077, 0.101, "Teal", r=0.019, bevel=0.009)
        s.box(q - UP * 0.046, 0.113, 0.079, 0.042, "Frame", r=0.019, bevel=0.006)


def agave(s, q, size):
    lathe(
        s,
        q,
        [
            (z * size, r * size)
            for z, r in (
                (0, 0.251),
                (0.043, 0.277),
                (0.224, 0.358),
                (0.448, 0.389),
                (0.491, 0.421),
                (0.547, 0.418),
            )
        ],
        "Clay",
        21,
    )
    s.disc(q + UP * 0.546 * size, 0.377 * size, 0.021 * size, "Bluff", 19)
    for i in range(24):
        t = i / 24
        u = p(cos(i * 2.399963), sin(i * 2.399963))
        v = UP.cross(u)
        foot = q + UP * 0.544 * size
        hinge = foot + size * (u * (0.21 - 0.122 * t) + UP * (0.183 + 0.325 * t))
        tip = foot + size * (u * (0.547 - 0.391 * t) + UP * (0.292 + 0.681 * t))
        width = (0.114 - 0.063 * t) * size
        a, b = hinge - v * width, hinge + v * width
        rib = hinge + UP * 0.059 * size
        # Explicit half-blades preserve the fold regardless of the quad diagonal.
        s.polygon([foot, a, rib], "Agave")
        s.polygon([a, tip, rib], "Agave")
        s.polygon([foot, rib, b], "Teal")
        s.polygon([rib, tip, b], "Teal")


def build():
    s = studio()
    s.finish("Sand", (0.667, 0.398, 0.194), "sand", 0.83)
    s.finish("Bluff", (0.372, 0.131, 0.069), "stone", 0.726)
    s.finish("Clay", (0.548, 0.188, 0.087), "stone", 0.921)
    s.finish("Buff", (0.775, 0.495, 0.279), "stone", 0.681)
    s.finish("Terracotta", (0.681, 0.244, 0.124), "paint", 0.491)
    s.finish("Teal", (0.087, 0.24, 0.221), "paint", 0.313)
    s.finish("Agave", (0.177, 0.311, 0.209), "leaf", 0.77)
    plinth(s, "MESA   /   02", "Sand", "Bluff")
    model(s)
    q = exhibit(s, "STRATA", "Bluff")
    rng = Random(471)
    for i in range(7):
        a = q + X * ((i - 3) * 0.463)
        h = rng.uniform(0.39, 0.958)
        palette = ("Terracotta", "Buff", "Teal", "Clay")
        lathe(
            s,
            a,
            [
                (z * h, r)
                for z, r in (
                    (0, 0.097),
                    (0.043, 0.129),
                    (0.217, 0.176),
                    (0.47, 0.181),
                    (0.685, 0.139),
                    (0.781, 0.062),
                    (0.941, 0.059),
                    (1.0, 0.077),
                )
            ],
            palette[i % 4],
            14,
        )
        s.disc(a + UP * 0.471 * h, 0.185, 0.049, "Bluff" if i % 2 else "Sand", 16)
    for x, y, scale in (
        (-19.748, -10.984, 1.191),
        (21.012, -10.974, 0.968),
        (-10.18, 13.257, 1.071),
        (11.842, 20.914, 0.903),
    ):
        agave(s, p(x, y), scale)
    for sign in (-1, 1):
        for j in range(11):
            q = p(sign * (22.277 + j * 0.506), -11.59, 0.001)
            s.box(q, 0.316, 0.316, 0.007, "Clay" if j % 2 else "Teal", pi * 0.25)
            s.box(q + UP * 0.004, 0.163, 0.163, 0.009, "Buff", pi * 0.25)
    s.emit()
