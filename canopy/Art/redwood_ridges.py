"""Layered Douglas fir stands on the coast range. All silhouettes are opaque meshes."""

from __future__ import annotations

from collections import defaultdict
from math import cos, floor, hypot, sin, sqrt, tau
from random import Random

from redwood_land import shade, terrain_at, v
from redwood_survey import TIDE, smooth, rail_gap
from redwood_detail import planted, rock
from redwood_canopy import NEEDLES, cedar, fir, maple
from redwood_margin import fern, rosette
from stations_kit import xf


def grove(site, plan):
    """Mix detailed coast redwoods with progressively lighter wooded ridges."""
    for i, rgb in enumerate(NEEDLES):
        site.palette[f"Foliage {i}"] = shade(f"Coast fir {i}", rgb, "leaf", 0.781)
    site.palette["fir bark"] = shade(
        "Hemlock trunk", (0.099, 0.045, 0.021), "bark", 0.914
    )
    r = Random(83019)
    grid = defaultdict(list)

    def occupy(x, y, d):
        ix, iy = floor(x / 10), floor(y / 10)
        for k in range(ix - 1, ix + 2):
            for row in range(iy - 1, iy + 2):
                for a, b, q in grid.get((k, row), ()):
                    if (x - a) ** 2 + (y - b) ** 2 < (d + q) ** 2:
                        return False
        grid[ix, iy].append((x, y, d))
        return True

    def available(x, y, size):
        if abs(x) < 45.74 + size and -42.1 < y < 33.98:
            return False
        if ((x - 55.94) / 12.6) ** 2 + ((y - 15.43) / 17.81) ** 2 < 1:
            return False
        if abs(rail_gap(x, y)) < 2.1 + size * 2.78:
            return False
        return plan.clear(x, y, 1.99 * size)

    # Stand back from the glass so neither the roof nor the couriers disappear.
    site.section("Coastal forest")
    for x, y, size in (
        (-34.6, 33.65, 1.31),
        (-25.5, 35.8, 1.53),
        (-11.4, 35.1, 1.08),
        (-5.3, 35.9, 1.43),
        (1.1, 34.7, 1.64),
        (7.2, 35.5, 1.16),
        (15.5, 34.9, 1.52),
        (22.2, 36.3, 1.12),
        (26.4, 34.3, 1.42),
        (36.2, 32.4, 1.23),
        (41.1, 29.5, 1.58),
    ):
        if plan.clear(x, y, 1.45 * size) and occupy(x, y, 1.99 * size):
            site.tree(x, y, size)
    for count, x0, x1, y0, y1 in (
        (22, 46.6, 66.0, -18.9, 39.1),
        (18, 0.0, 54.0, 35.6, 63.0),
        (59, 0.0, 109.0, -64.0, 110.0),
    ):
        left = count
        for _ in range(count * 41):
            if not left:
                break
            x = r.uniform(x0, x1) * r.choice((-1, 1))
            y = r.uniform(y0, y1)
            size = r.uniform(0.621, 1.546)
            if y < -19 and abs(x) < 52:
                continue
            if available(x, y, size) and occupy(x, y, 2.1 * size + 0.23):
                site.tree(x, y, size)
                left -= 1
    site.section("Forest understory")
    for k, (x, y, scale) in enumerate(site.trees):
        for j in range(4 if k < 38 else 2):
            a = r.random() * tau
            d = scale * r.uniform(1.019, 1.811)
            px, py = x + d * cos(a), y + d * sin(a)
            if not plan.clear(px, py, 1.22):
                continue
            loc = v(px, py, terrain_at(px, py))
            if j == 0:
                rock(site, loc, r.uniform(0.526, 1.04))
            else:
                kind = r.choice(("Manzanita", "Sedge", "Fern"))
                size = r.uniform(1.137, 2.06)
                if hypot(px, py) > 74 and kind != "Sedge":
                    # Retain the fine leaflets at the creek. The outer understory
                    # reads as broader fans, sharing the tidal planting geometry.
                    seed = site.rng.randrange(3)
                    plant = fern if kind == "Fern" else rosette
                    site.instance(
                        f"Forest {kind} {seed}",
                        xf(loc, site.rng.random() * tau, size),
                        lambda b: plant(b, Random(seed + 8361), v(0, 0, -0.027), 0.826),
                    )
                else:
                    planted(site, loc, kind, size)
    full_detail = []
    # Clusters vary in age and size. Open grassland follows the exposed shoulders.
    for band, (lo, hi, limit) in enumerate(
        (
            (45, 137, 360),
            (103, 183, 673),
            (141, 256, 1408),
            (211, 424, 2700),
            (325, 873, 4800),
        )
    ):
        site.section(
            (
                "Woodland paths",
                "Foothills",
                "Wooded banks",
                "Coast range",
                "High forest",
            )[band]
        )
        placed = 0
        for seed in range(limit):
            if placed >= limit:
                break
            theta = r.random() * tau
            radius = r.uniform(lo, hi)
            a, b = cos(theta) * radius, sin(theta) * radius
            if band == 4 and r.random() < smooth(548, 881, radius):
                continue
            count = int(r.uniform(7, 20) + 7 * cos(0.071 * a + 0.079 * b))
            for i in range(count):
                if placed >= limit:
                    break
                turn = 2.399963 * i + r.uniform(-0.61, 0.61)
                gap = (4.51 + band * 0.78) * sqrt(i) * r.uniform(0.82, 1.31)
                x, y = a + gap * cos(turn), b + gap * sin(turn)
                radius = hypot(x, y)
                if radius < lo * 0.878:
                    continue
                z = terrain_at(x, y)
                if z < TIDE + 1.71:
                    continue
                height = r.uniform(0.617, 1.49) * (
                    1.08 + 0.189 * cos(x * 0.106 + y * 0.01)
                )
                breadth = height * r.uniform(0.949, 1.35)
                if y < -19 and abs(x) < 54:
                    height = min(height, (-y - 33.8) * 0.036)
                    if height < 0.486:
                        continue
                if not available(x, y, breadth) or not occupy(x, y, 1.76 * breadth):
                    continue
                # Grade down to shore saplings in the station's seaward sightline.
                if abs(x) < 11.3 and -87 < y < -68:
                    height = min(height, 0.479 + 0.019 * (-y - 68))
                    breadth = min(breadth, height * 1.08)
                # Wind stunts the crowns on the exposed outer lip of the viaduct.
                if 10 < rail_gap(x, y) < 20 and z < 1:
                    height = min(1.113, height)
                    breadth = min(breadth, height * 1.193)
                variant = r.randrange(8)
                at = xf((x, y, z), r.uniform(0, tau), (breadth, breadth, height))
                if band == 0 and r.random() < 0.54:
                    # Keep the new root rotations independent of all older trees.
                    gap = abs(rail_gap(x, y))
                    scale = min(1.17, height * 0.949, (gap - 1.91) / 4.89)
                    if gap < 14.7 and scale > 0.57 and z > -0.68:
                        full_detail.append((x, y, scale))
                    else:
                        site.instance(
                            f"Douglas fir {variant}", at, lambda b: fir(b, variant)
                        )
                elif band < 2 and r.random() < 0.29:
                    close = abs(rail_gap(x, y)) < 32
                    cultivar = variant if close else variant % 4
                    site.instance(
                        f"Bay maple {'walk' if close else 'slope'} {cultivar}",
                        at,
                        lambda b: maple(b, cultivar, close),
                    )
                elif radius < 119 and all(
                    abs(terrain_at(x + dx, y + dy) - z) < 0.27
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
                ):
                    # The street and shore see the same full-resolution redwoods
                    # as the studio. Reserve the simplified crowns for the hills.
                    site.tree(x, y, min(1.34, 0.93 * height))
                else:
                    tier = max(0, band - 1)
                    site.instance(
                        f"Ridge cedar {tier} {variant}",
                        at,
                        lambda b: cedar(b, variant, tier),
                    )
                placed += 1

    site.section("Station redwoods")
    for tree in full_detail:
        site.tree(*tree)
