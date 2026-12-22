"""Blender-independent regression checks for the dry outdoor environment."""

from math import cos, dist, hypot, sin
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Art"))
try:
    from redwood_blocks import BRIDGES, LANDINGS, LOTS, PAVILIONS, avenue
    from redwood_survey import (
        AXIS,
        HEIGHT_GRID,
        PIER,
        PITCH,
        QUARTER,
        QUAY,
        RAIL,
        SAMPLES,
        SOIL,
        SOUNDINGS,
        STATIONS,
        TIDE,
        WALK,
        bridge_level,
        camera_grid,
        elevation,
        ferry_point,
        gangway_level,
        grade,
        rail_gap,
        rail_point,
    )
finally:
    sys.path.pop(0)


def camera_height(table, x, y):
    # The native coordinate system reverses Y before looking up these indices.
    a, b = (min(504, k // 24 * 24) for k in (x, y))
    u, t = (x - a) / 24, (y - b) / 24
    return ((1 - u) * table[a, b] + u * table[a + 24, b]) * (1 - t) + (
        (1 - u) * table[a, b + 24] + u * table[a + 24, b + 24]
    ) * t


def corners(lot):
    for x in (-lot.width * 0.5, lot.width * 0.5):
        for y in (-lot.depth * 0.5, lot.depth * 0.5):
            yield (
                lot.x + x * cos(lot.yaw) - y * sin(lot.yaw),
                lot.y + x * sin(lot.yaw) + y * cos(lot.yaw),
            )


class RedwoodSurveyTests(unittest.TestCase):
    def test_coarse_camera_lookup_clears_actual_land_including_the_four_limits(self):
        caps = camera_grid()
        self.assertEqual(len(caps), 45 * 45)
        self.assertTrue(set(HEIGHT_GRID).issubset(AXIS))
        self.assertLess(camera_height(caps, 0, 0), SOIL + 0.003)
        # Include every mesh vertex and both sides of each 24 m grid boundary.
        coords = sorted(
            {x for x in AXIS if abs(x) <= 528}
            | {x + d for x in HEIGHT_GRID for d in (-0.413, 0.591) if abs(x + d) <= 528}
        )
        lowest = min(
            (camera_height(caps, x, y) - elevation(x, y), x, y)
            for x in coords
            for y in coords
        )
        self.assertGreater(lowest[0], 0.001, lowest)

    def test_every_outside_edge_is_submerged(self):
        for x in AXIS:
            for y in (AXIS[0], AXIS[-1]):
                self.assertLess(max(grade(x, y), grade(y, x)), TIDE - 1.0)

    def test_cars_are_centered_on_closed_rails_at_all_four_stations(self):
        knots = [rail_point(i * 4 * QUARTER / SAMPLES) for i in range(SAMPLES)]
        self.assertEqual(len(knots), 640)
        self.assertEqual(len(set(knots)), len(knots))
        for i, p in enumerate(knots):
            self.assertAlmostEqual(
                dist(p, knots[i - 1]), 4 * QUARTER / SAMPLES, delta=0.00004
            )
            self.assertLess(abs(rail_gap(*p)), 1.0e-6)
            self.assertGreater(RAIL - elevation(*p), 7.0)
        for k, station in enumerate(STATIONS):
            self.assertLess(dist(station, knots[k * 160]), 1.0e-6)
            for offset in (-PITCH, PITCH):
                self.assertAlmostEqual(
                    dist(station, rail_point(k * QUARTER + offset)), PITCH
                )
        for lot in LOTS + PAVILIONS:
            for p in corners(lot):
                self.assertGreater(abs(rail_gap(*p)), 2.0, (lot, p))

    def test_boat_envelope_passes_the_landing_and_bridge(self):
        (x0, y0), (_, y1), height = BRIDGES[0]
        self.assertEqual(SOUNDINGS, 320)
        self.assertLess(dist(ferry_point(0), ferry_point(SOUNDINGS)), 1.0e-6)
        crosses = set()
        clearance = 99.0
        for i in range(SOUNDINGS * 5):
            # Sweep a box larger than both hulls, including diagonal corner travel.
            u = i / 5
            x, y = ferry_point(u)
            a, b = ferry_point(u - 0.1)
            c, d = ferry_point(u + 0.1)
            length = hypot(c - a, d - b)
            dx, dy = (c - a) / length, (d - b) / length
            for bow in (-4.0, 0.0, 4.0):
                for side in (-1.61, 1.61):
                    px, py = x + dx * bow - dy * side, y + dy * bow + dx * side
                    self.assertGreater(TIDE - elevation(px, py), 2.0, (px, py))
                    if abs(px - PIER) < 10.61:
                        clearance = min(clearance, -113.61 - py)
                    if abs(px - x0) < 2.57:
                        f = (py - y0) / (y1 - y0)
                        crosses.add(f > 0.5)
                        self.assertGreater(
                            bridge_level(y0 - y1, height, f) - 0.53 - TIDE - 2.95, 2.0
                        )
                        self.assertGreater(
                            min(abs(f - 0.165), abs(f - 0.835)) * (y0 - y1), 6.0
                        )
        self.assertEqual(crosses, {False, True})
        self.assertGreater(clearance, 1.1)

    def test_walks_reach_land_and_never_cut_through_it(self):
        for side in (-1, 1):
            self.assertAlmostEqual(gangway_level(QUAY), WALK)
            for i in range(129):
                y = QUAY - 0.25 * i
                self.assertGreater(gangway_level(y), elevation(PIER + side * 1.86, y))
        for (start, end, height), center in zip(BRIDGES, LANDINGS):
            # A deck begins beside the shore walk and level with it, never on top.
            gap = min(dist(avenue(i, True), start) for i in range(320)) - 1.64
            self.assertGreater(gap, 0.5)
            self.assertLess(gap, 1.5)
            self.assertAlmostEqual(bridge_level(dist(start, end), height, 0), WALK)
            self.assertLess(dist(center, end), 7.51)
            for i in range(301):
                f = i / 300
                x, y = ((1 - f) * a + f * b for a, b in zip(start, end))
                self.assertGreater(
                    bridge_level(dist(start, end), height, f), elevation(x, y)
                )
        for lot in LOTS:
            for p in corners(lot):
                self.assertAlmostEqual(elevation(*p), SOIL, delta=0.02)
                for other in LOTS + PAVILIONS:
                    if lot is not other:
                        self.assertGreater(other.distance(*p), 0.0, (lot, other))


if __name__ == "__main__":
    unittest.main()
