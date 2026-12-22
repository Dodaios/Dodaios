"""Town plan and shared setbacks for paths, trees, pavilions and bridge works."""

from collections import defaultdict
from dataclasses import dataclass
from math import cos, floor, hypot, pi, sin, tau

from redwood_survey import QUARTER, STATIONS, rail_gap, rail_point


@dataclass(frozen=True)
class Lot:
    x: float
    y: float
    width: float
    depth: float
    floors: int
    style: str
    yaw: float = 0

    def local(self, x, y):
        c, s = cos(self.yaw), sin(self.yaw)
        return (x - self.x) * c + (y - self.y) * s, (y - self.y) * c - (x - self.x) * s

    def distance(self, x, y):
        u, t = self.local(x, y)
        return max(abs(u) - 0.5 * self.width, abs(t) - 0.5 * self.depth)

    def door(self, step=0.0):
        d = self.depth * 0.5 + step
        return self.x + sin(self.yaw) * d, self.y - cos(self.yaw) * d


# The front of a building faces local -Y. Dimensions include roof overhangs.
LOTS = (
    Lot(-83, 91, 16, 12, 3, "gable", 0.43),
    Lot(-59, 98, 21, 13, 5, "terrace", 0.15),
    Lot(-34, 99.5, 17, 15, 6, "lantern"),
    Lot(-9, 98, 21, 12, 3, "gable"),
    Lot(16, 101, 17, 16, 7, "lantern"),
    Lot(43, 99, 23, 14, 4, "terrace", -0.07),
    Lot(70, 96, 17, 12, 5, "gable", -0.36),
    Lot(94, 81, 19, 13, 3, "terrace", -0.84),
    Lot(-34, 69.6, 18, 8, 2, "gable"),
    Lot(36, 69.5, 21, 8, 3, "terrace"),
    Lot(-40, 51, 17, 9, 3, "terrace", pi),
    Lot(16.5, 42.4, 16, 10, 1, "glasshouse", pi),
    Lot(39, 53.8, 14, 8, 2, "gable", pi),
    Lot(-62, 25.2, 14, 11, 3, "lantern", pi / 2),
    Lot(-64, -22, 14, 11, 3, "terrace", -pi / 2),
    Lot(-58, -38, 11, 9, 2, "gable", -0.73),
    Lot(-86, 36, 16, 7, 3, "terrace", 1.43),
    Lot(85, 36, 16, 7, 2, "gable", -1.42),
    Lot(65, -29, 14, 11, 4, "lantern", 2.01),
    Lot(55, 46, 15, 9, 2, "glasshouse", 2.61),
    Lot(-35, -59.6, 18, 8, 2, "terrace", pi),
    Lot(34, -59.6, 17, 8, 1, "glasshouse", pi),
    Lot(-27, -45.5, 17, 5, 1, "market"),
    Lot(-11, -45.4, 9, 5, 1, "market"),
    Lot(15, -45.5, 12, 5, 1, "market"),
    Lot(33, -45.3, 14, 5, 1, "market"),
)
PAVILIONS = (
    Lot(-61, 10.5, 9.3, 15.0, 1, "studio"),
    Lot(59, -8.5, 9, 13.0, 1, "pergola"),
    Lot(-18, 49, 14.4, 8.5, 1, "lodge"),
)
# A deck starts where the shore walk ends, flush with it, never across it.
# Each outer end widens into a viewing deck supported by the slope.
BRIDGES = (
    ((35.8, -79.1), (35.8, -192.7), 3.58),
    ((106.6, 28.5), (176.8, 28.5), 2.88),
)
LANDINGS = ((35.8, -199.9), (184, 28.5))


def avenue(index, outer):
    s = index * QUARTER / 80
    x, y = rail_point(s)
    a, b = rail_point(s - 0.08)
    u, t = rail_point(s + 0.08)
    dx, dy = u - a, t - b
    angle = tau * index / 320
    distance = (
        (9.16 + 1.29 * sin(4 * angle + 0.3) + 0.728 * cos(9 * angle)) if outer else -15
    )
    return x + dy * distance / hypot(dx, dy), y - dx * distance / hypot(dx, dy)


def links():
    """Branch from the existing south woodland path and close its northern half."""
    yield (
        (-51.316, 10.512),
        (-50.8, 24),
        (-45, 34),
        (-33, 40),
        (-18, 40.5),
        (-8, 44.5),
        (0, 50),
        (20, 51.4),
        (36, 46.6),
        (47, 40.6),
        (58, 35.6),
        (68, 27),
        (70, 12),
        (69, -5),
        (65, -17),
        (52.5, -19.75),
    )
    yield ((0, -39.47), (0, -52.7))
    yield ((-54.7, -9.75), (-61, -9), (-73, -7), (-79, -3))
    yield ((-49, 29.3), (-53, 34.4), (-66, 35.4), (-78.4, 36))
    yield ((0, 50), (0, 62))
    yield ((68.7, -6.5), (75, -5.7), (79, -2))
    yield ((66, 30), (74, 33.6), (79, 35))
    for j in range(4):
        for side in (-10, 10):
            i = j * 80 + side
            yield avenue(i, False), avenue(i, True)


class Setbacks:
    """Small spatial index, used for both planting and placement assertions."""

    def __init__(self):
        self.cells = defaultdict(list)

    def reserve(self, x, y, radius):
        k, row = floor(x / 8), floor(y / 8)
        self.cells[k, row].append((x, y, radius))

    def gap(self, x, y):
        k, row = floor(x / 8), floor(y / 8)
        return min(
            (
                hypot(a - x, b - y) - q
                for i in range(k - 1, k + 2)
                for j in range(row - 1, row + 2)
                for a, b, q in self.cells.get((i, j), ())
            ),
            default=8.0,
        )

    def clear(self, x, y, radius, *, low=False):
        if abs(x) > 224 or abs(y) > 228:
            return True
        if not low and abs(rail_gap(x, y)) < 1.8 + radius:
            return False
        for i, (a, b) in enumerate(STATIONS):
            u, t = (x - a, y - b) if i % 2 == 0 else (y - b, a - x)
            if i >= 2:
                u, t = -u, -t
            if abs(u) < 13.8 + radius and -1.0 - radius < t < 14.0 + radius:
                return False
        if any(hypot(a - x, b - y) < 8.6 + radius for a, b in LANDINGS):
            return False
        if any(lot.distance(x, y) < radius for lot in LOTS + PAVILIONS):
            return False
        return self.gap(x, y) > radius
