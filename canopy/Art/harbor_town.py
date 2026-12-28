"""Layered waterfront streets, former factories, apartments and a distant skyline."""

from __future__ import annotations

from math import cos, pi, sin, tau
from random import Random

import numpy as np

from campus_geom import UP, p
from harbor_mesh import DOCK, LAND, put
from harbor_ridge import bay_tree, compact_crown
from harbor_skyline import blocks, finishes, mill
from pavement import Network


def foliage_mass(s, rng, center, r, h, n, paint):
    rings = []
    profile = (
        (0.28, -0.928),
        (0.786, -0.618),
        (0.997, -0.091),
        (0.829, 0.426),
        (0.499, 0.787),
        (0.195, 0.967),
    )
    phase = rng.random() * tau
    for radius, z in profile:
        ring = []
        for i in range(n):
            angle = phase + i * tau / n
            extent = radius * r * rng.uniform(0.803, 1.211)
            ring.append(
                center
                + p(
                    cos(angle) * extent,
                    sin(angle) * extent,
                    (z + rng.uniform(-0.083, 0.076)) * h,
                )
            )
        rings.append(ring)
    compact_crown(s, rings, paint)


def street_tree(s):
    rng = Random(1127)
    s.rod(p(0, 0), p(0.092, 0.083, 2.411), 0.214, "Pitch", 9, 0.126)
    s.rod(
        p(0.092, 0.083, 2.386), p(0.012, -0.11, 4.369), 0.129, "Coastal oak", 8, 0.061
    )
    for i in range(12):
        angle = i * 2.39996323
        radial = p(cos(angle), sin(angle))
        width = rng.uniform(0.946, 1.972) * (1 - i * 0.044)
        origin = p(0.071, 0.064, 1.479 + i * 0.195)
        elbow = origin + radial * width * 0.551 + UP * 0.713
        tip = elbow + radial * width * 0.379 + UP * rng.uniform(0.953, 1.566)
        s.rod(origin, elbow, 0.092, "Coastal oak", 6, 0.062)
        s.rod(elbow, tip, 0.065, "Coastal oak", 6, 0.025)
        for j in range(4):
            a = angle + j * 2.39996323
            direction = p(cos(a), sin(a))
            base = elbow.lerp(tip, j * 0.273 + 0.147)
            q = (
                base
                + direction * rng.uniform(0.342, 0.749)
                + UP * rng.uniform(0.317, 0.831)
            )
            s.rod(base, q, 0.032, "Pitch", 4, 0.012)
            foliage_mass(s, rng, q, 0.364, 0.417, 6, rng.choice(("Bay", "Cypress")))
            for k in range(17):
                theta = a + k * 2.39996323
                u = p(cos(theta), sin(theta))
                v = UP.cross(u)
                at = q + u * rng.uniform(0.157, 0.426) + UP * rng.uniform(-0.292, 0.382)
                end = (
                    at + u * rng.uniform(0.162, 0.431) + UP * rng.uniform(-0.151, 0.197)
                )
                edge = (end + at) * 0.5
                color = rng.choice(("Bay", "Aspen", "Cypress", "Aspen", "Bay"))
                s.polygon([at, edge - v * 0.104, end, edge + v * 0.108], color)
    s.box(p(0, 0, 0.139), 1.924, 1.926, 0.278, "Granite", r=0.227, bevel=0.019)
    s.disc(p(0, 0, 0.285), 0.827, 0.041, "Pitch", 18)


# Center x and y, length and width, whether the road runs north, its name.
ROADS = (
    (-222, 0, 438, 9.64, True, "West road"),
    (*DOCK, True, "Dock road"),
    (27.23, -241, 212, 7.31, True, "South street"),
    (26.511, 245, 215, 7.31, True, "North street"),
    (157, 30.384, 149.767, 9.37, True, "East quay road"),
    # Both end at the last cross street, short of the viaduct piers.
    (-95.917, 162, 252.166, 7.931, False, "North avenue"),
    (-95.557, -214, 252.885, 10.31, False, "South avenue"),
    (251, 101, 188, 8.535, False, "East avenue"),
    (-136, 0, 172, 7.165, False, "Harbor road"),
)


def roads(s):
    """Lay the port streets as one surface, so every junction stays open."""
    town = Network(fillet=4.5, cell=0.25)
    for x, y, length, width, north, name in ROADS:
        half = length / 2
        ends = (
            ((x, y - half), (x, y + half)) if north else ((x - half, y), (x + half, y))
        )
        town.path(ends, width / 2, "Cinder", name)
    town.build(
        s, LAND + 0.024, ((0.32, "Cinder"), (0.112, "Lime")), (0.012, 0.03, "Cinder")
    )
    for k, (x, y, length, _, north, _) in enumerate(ROADS):
        rest = np.minimum.reduce([f for i, f in enumerate(town.fields) if i != k])
        for i in range(int(length / 7.8)):
            d = i * 7.8 - length * 0.5 + 3.9
            q = p(x, y + d, LAND + 0.024) if north else p(x + d, y, LAND + 0.024)
            # The center line stops before a side street and the zebra.
            if abs(q.x - DOCK[0]) < 1 and q.y < -26:
                continue
            if float(town.sample(rest, np.array(q.x), np.array(q.y))) > 4.0:
                s.box(q, 3.088, 0.155, 0.018, "Safety", pi / 2 if north else 0)
    return town


def city(s):
    rng = Random(1955)
    factories = []
    for i in range(3):
        mill(s, rng)
        factories.append(s.asset(f"Saw shop {i + 1}"))
    offices = []
    towers = []
    for i in range(8):
        blocks(
            s,
            rng,
            (3, 6, 9, 7, 4, 5, 8, 7)[i],
            rng.uniform(14.03, 20.36),
            rng.uniform(15.16, 19.86),
            rng.choice(("Ashlar", "Spall", "Stack 3", "Stack 4")),
        )
        offices.append(s.asset(f"Old town {i + 1}"))
    for i in range(6):
        blocks(
            s,
            rng,
            (12, 16, 19, 23, 14, 17)[i],
            rng.uniform(18.34, 25.439),
            rng.uniform(18.011, 22.941),
            rng.choice(("Blue steel", "Steel", "Ashlar", "Granite")),
            True,
        )
        towers.append(s.asset(f"High line {i + 1}"))
    # Build several neighborhoods with deliberate gaps for the main streets.
    for i in range(7):
        put(
            rng.choice(factories),
            p(-169.842 + i * 29.84, 146.632, LAND),
            0.0,
            rng.uniform(0.86, 1.079),
        )
    for k in (-1, 1):
        for j in range(4):
            put(
                rng.choice(factories),
                p(-133.4 - j * 28.62, 13.269 * k, LAND),
                pi if k < 0 else 0,
                0.952,
            )
    for x0, y0, nx, ny, w, d, kind in (
        (-178.0, 179.0, 7, 2, 31.0, 29.0, 0),
        (-178.0, -166.0, 7, 2, 31.0, -29.0, 0),
        (-245.0, -211.0, 2, 15, -32.8, 32.96, 0),
        (193.0, -115.0, 3, 7, 32.0, 29.0, 0),
        (174.0, 26.0, 3, 3, 31.0, 34.0, 0),
        (162.0, 198.0, 6, 3, 33.0, 35.0, 0),
        (-154.0, 235.0, 5, 3, 41.0, 41.0, 1),
        (-174.0, -247.0, 6, 2, 38.0, -38.0, 1),
        (-326.0, -172.0, 2, 11, -38.0, 37.0, 1),
        (284.0, -258.0, 3, 13, 39.0, 41.0, 1),
    ):
        for u in range(nx):
            for v in range(ny):
                x = x0 + w * u + rng.uniform(-2.12, 2.249)
                y = y0 + d * v + rng.uniform(-2.119, 2.127)
                if 153 < x < 252 and -96 < y < 96 and x0 == 193.0:
                    continue
                if rng.random() < 0.111:
                    continue
                mesh = rng.choice(towers if kind else offices)
                zscale = rng.uniform(0.836, 1.171)
                yaw = rng.choice((0.0, pi * 0.5, pi))
                if x0 == 162.0 and x > 275 and y < 250:
                    continue
                put(mesh, p(x, y, LAND), yaw, zscale)
    # Height-limited buildings frame the train tunnel approaches.
    for y in (-329.0, 347.0):
        put(rng.choice(offices), p(5.041, y, LAND), 0.0, rng.uniform(0.831, 0.985))
    for x in (-116.0, -83.0, -51.0, -18.0, 17.0):
        put(rng.choice(factories), p(x, -141.57, LAND), 0.0, 0.77)


def streets(s):
    town = roads(s)
    s.place("Port streets")
    rng = Random(82)
    trees = []
    for i in range(5):
        bay_tree(s, rng, i in (0, 1))
        trees.append(s.asset(f"Bay tree {i + 1}"))
    street_tree(s)
    plane = s.asset("Riverside plane tree")
    for x0, y0, n, dx, dy in (
        (-193, 134.712, 34, 6.373, 0.0),
        (-162, -131.316, 29, 6.284, 0.0),
        (-199, 26.79, 23, 6.392, 0.0),
        (-197, -28.744, 23, 6.416, 0.0),
        (151.121, -29.0, 22, 0.0, 6.382),
        (139.0, -298.0, 28, 0.0, 6.386),
        (136.0, 183.0, 24, 0.0, 6.139),
        (-210.38, -124.0, 52, 0.0, 6.099),
        (33.4, 140.0, 22, 0.0, 6.92),
        (-24.527, 167.591, 16, -7.743, 0.0),
        (169.0, 174.74, 28, 5.596, 0.0),
        (-41.269, -21.673, 9, 0.0, 5.362),
    ):
        for i in range(n):
            x = x0 + i * dx + rng.uniform(-0.629, 0.66)
            y = y0 + i * dy + rng.uniform(-0.539, 0.57)
            if 106.0 < x < 146.0 and abs(y) < 169.0:
                continue
            if (x > 30 and x < 61 and y <= 157) or x > 58 and x < 145 and abs(y) > 163:
                continue
            prototype = plane if x0 == -41.269 else rng.choice(trees)
            turn, size = rng.random() * tau, rng.uniform(0.64, 1.093)
            if float(town.sample(town.inset, np.array(x), np.array(y))) < -0.6:
                put(prototype, p(x, y, LAND), turn, size)
    # Front trees stay below the cut line, preserving the view of the lab.
    for x in (-32.183, -24.373, -14.365, 15.126, 24.068, 32.057):
        put(plane, p(x, -29.956, LAND + 0.021), rng.random() * tau, 0.532)
    for x in (-32.15, -24.746, -15.58, -7.456, 5.237, 12.167, 22.617, 31.12):
        put(plane, p(x, 27.159, LAND), rng.random() * tau, 0.683)
    for i in range(4):
        for x, y0 in ((-98.0, 220.0), (-112.0, -222.0), (221.0, 175.0), (-294.0, 22.0)):
            for j in range(11):
                put(
                    rng.choice(trees),
                    p(x + j * 5.31, y0 + i * 3.331, LAND),
                    rng.uniform(0, tau),
                    rng.uniform(0.871, 1.442),
                )


def build(s):
    s.finish("Facade blue", (0.094, 0.166, 0.201), "metal", 0.174, 0.52)
    s.finish("Tower glass", (0.117, 0.173, 0.176), "metal", 0.206, 0.612)
    s.finish("Window amber", (0.923, 0.546, 0.194), "glow", glow=0.879)
    s.finish("Window cool", (0.462, 0.637, 0.749), "glow", glow=0.475)
    s.finish("Window paper", (0.817, 0.729, 0.492), "glow", glow=0.639)
    finishes(s)
    city(s)
    streets(s)
