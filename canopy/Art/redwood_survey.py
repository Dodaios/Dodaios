"""Blender-independent survey of the Arroyo estuary. All dimensions in metres."""

from bisect import bisect_right
from functools import lru_cache
from math import cos, hypot, pi, sin, tau

SOIL = -0.517
WALK = -0.432
PIER = -37.5
QUAY = -77.0
TIDE = -3.2
RAIL = 6.60
STATIONS = ((0, -67), (94, 5), (0, 77), (-94, 5))
RADIUS = 45
QUARTER = 94 + 72 - 2 * RADIUS + pi * RADIUS / 2
PITCH = 7.6
SAMPLES = 640
SOUNDINGS = 320
# Development, forest, headlands and the outer mountains share every edge.
# Multiples of 24 through 528 are the coarse camera grid's exact boundaries.
_POSITIVE = (
    *range(2, 193, 2),
    *range(196, 289, 4),
    *range(296, 433, 8),
    *range(444, 601, 12),
    *range(624, 1057, 24),
    *range(1104, 1633, 48),
    *range(1712, 2273, 80),
)
AXIS = tuple(-x for x in reversed(_POSITIVE)) + (0,) + _POSITIVE
HEIGHT_GRID = tuple(range(-528, 529, 24))


def smooth(a, b, x):
    t = min(1.0, max(0.0, (x - a) / (b - a)))
    return t * t * (3 - 2 * t)


def reach(x):
    """The main channel opens into the eastern sound."""
    bends = smooth(76, 195, abs(x))
    return (
        -137
        + 4.0 * sin(x * 0.047)
        + 1.73 * cos(x * 0.123)
        + bends * (21 * sin(x * 0.028) + 12 * cos(x * 0.067))
    )


def marsh(x, y):
    """Signed shore distance, positive on dry land. Banks join below the tide."""
    width = (
        45.2
        + 2.71 * sin(x * 0.066 - 0.2)
        + 28 * smooth(82, 212, x)
        - 74 * smooth(-128, -408, x)
    )
    s = abs(y - reach(x)) - width
    channel = 139 + 8.5 * sin(y * 0.038 + 0.33) + 3.8 * cos(y * 0.093)
    inlet = abs(x - channel) - 20 - 3.1 * sin(y * 0.06)
    inlet += 63 * (smooth(146, 360, y) + smooth(-128, -241, y))
    headland = (
        322
        - x
        + 43 * sin(0.018 * y - 0.4)
        + 17 * sin(0.067 * y)
        + 0.64 * max(0, abs(y) - 298)
    )
    # A refuge in the middle of the tidal reach, with two unequal spits.
    refuge = 13.6 - hypot((x + 31) * 0.30, y - reach(x) - 2.4 * cos(x * 0.132))
    bank = min(max(s, refuge), inlet, headland)
    if x > 235:
        for px, py, w, h in (
            (397, -97, 52, 124),
            (526, -33, 69, 43),
            (638, 180, 95, 183),
            (891, -157, 145, 322),
            (1230, 260, 135, 480),
            (1602, -285, 242, 491),
        ):
            island = (1 - hypot((x - px) / w, (y - py) / h)) * min(w, h)
            bank = max(bank, island + 9 * cos(x * 0.063 - y * 0.026))
    return bank


@lru_cache(maxsize=180000)
def grade(x, y):
    """Mesh vertex elevation. The town sits on a low alluvial terrace."""
    bank = marsh(x, y)
    if bank < -8:
        return TIDE - 5.3
    radial = hypot(x, y)
    bay = smooth(1890, 2210, radial)
    upland = max(abs(x) - 112, y - 112, -y - 168)
    shoulder = smooth(0, 91, upland)
    crag = (
        0.39 * sin(x * 0.031 + y * 0.037)
        + 0.25 * sin(y * 0.093 - x * 0.014)
        + 0.18 * cos(x * 0.128 + y * 0.062)
        + 0.115 * sin(y * 0.21 - x * 0.191)
        + 0.07 * cos(x * 0.344 + y * 0.21)
    )
    coast_range = (
        0.37 * sin(0.012 * x + 0.014 * y + 0.8)
        + 0.32 * sin(0.019 * y - 0.005 * x)
        + 0.24 * cos(0.022 * x + 0.011 * y)
    )
    crag *= 1.0 - 0.78 * smooth(262, 775, radial)
    coast_range *= 1.0 - 0.38 * smooth(576, 1520, radial)
    height = (
        shoulder * (18.7 + 15.8 * crag + 11.6 * coast_range)
        + smooth(228, 490, radial) * (37 + 35 * coast_range + 12 * crag)
        + smooth(326, 1150, radial) * (122 + 149 * coast_range + 38 * crag)
        + smooth(930, 1840, radial) * (136 + 63 * sin(0.009 * y - x * 0.004))
    )
    if -158 < y < -116 and -80 < x < 20:
        height += 2.6 * (0.8 + crag)
    # The observatories stand on low, abraded outcrops above the tide.
    for a, b, h in ((35.8, -199.9, 2.93), (184, 28.5, 2.34)):
        lip = smooth(16, 8, hypot(x - a, y - b))
        height -= lip * max(0.0, height - h + SOIL)
    shore = (SOIL - TIDE) * smooth(0, 8, bank) - 5.3 * smooth(0, -8, bank)
    extent = 39 + smooth(240, 805, radial) * 55 + 0.17 * max(0, height - 39)
    return TIDE + (shore + height * smooth(1, extent, bank)) * (1 - bay) - 9 * bay


def elevation(x, y):
    """Interpolate the same diagonal used by every rendered terrain cell."""
    i, j = bisect_right(AXIS, x), bisect_right(AXIS, y)
    if not (0 < i < len(AXIS) and 0 < j < len(AXIS)):
        raise ValueError(f"Outside the coast survey at {x}, {y}")
    a, b = AXIS[i - 1 : i + 1]
    c, d = AXIS[j - 1 : j + 1]
    u, t = (x - a) / (b - a), (y - c) / (d - c)
    if u + t > 1:
        return (u + t - 1) * grade(b, d) + (1 - u) * grade(a, d) + (1 - t) * grade(b, c)
    return (1 - u - t) * grade(a, c) + u * grade(b, c) + t * grade(a, d)


def camera_grid():
    """Conservative bilinear elevation field for a free lens over the mountains.

    For a survey triangle, its linear interpolant of the coarse bilinear
    polynomial can exceed that polynomial by at most one quarter of the
    cell's mixed difference scaled by the triangle's relative width and depth.
    Add that bound and the largest sampled residual to all four corners.
    """
    base = {(x, y): max(SOIL, grade(x, y)) for x in HEIGHT_GRID for y in HEIGHT_GRID}
    caps = base.copy()
    spans = {a: tuple(p for p in AXIS if a <= p <= a + 24) for a in HEIGHT_GRID[:-1]}
    for x, xs in spans.items():
        for y, ys in spans.items():
            vertices = ((x, y), (x + 24, y), (x, y + 24), (x + 24, y + 24))
            a, b, c, d = (base[key] for key in vertices)
            slope = (a - b - c + d) / (24 * 24)
            offset = max(
                grade(u, v)
                - a
                - (b - a) * (u - x) / 24
                - (c - a) * (v - y) / 24
                - slope * (u - x) * (v - y)
                for u in xs
                for v in ys
            )
            dx, dy = (max(b - a for a, b in zip(s, s[1:])) for s in (xs, ys))
            bias = max(0.0, offset) + abs(slope) * dx * dy * 0.25 + 0.002
            for key in vertices:
                caps[key] = max(caps[key], base[key] + bias)
    return caps


def rail_point(distance):
    """Circular fillets tangent to four straight boarding platforms."""
    d = distance % (4 * QUARTER)
    quarter = int(d // QUARTER)
    u = d - quarter * QUARTER
    if quarter % 2:
        u = QUARTER - u
    a, b = 94 - RADIUS, 72 - RADIUS
    if u <= a:
        x, y = u, -72
    elif u >= QUARTER - b:
        x, y = 94, u - QUARTER
    else:
        theta = (u - a) / RADIUS
        x, y = a + RADIUS * sin(theta), -b - RADIUS * cos(theta)
    return (x if quarter < 2 else -x, 5 + (y if quarter in (0, 3) else -y))


def rail_gap(x, y):
    """Signed distance to the center line, positive outside the railway."""
    dx, dy = abs(x) - 94 + RADIUS, abs(y - 5) - 72 + RADIUS
    return hypot(max(dx, 0), max(dy, 0)) + min(max(dx, dy), 0) - RADIUS


def ferry_point(index):
    a = tau * index / SOUNDINGS
    x = -23 + 85 * cos(a)
    y = reach(x) + 26 * sin(a)
    # Align parallel to the north landing through the complete boarding reach.
    berth = smooth(39, 15, abs(x - PIER)) * smooth(0.34, 0.79, sin(a))
    return x, y + berth * (-116.43 - y)


def bridge_level(distance, end, fraction):
    """Walking surface from promenade level to the lookout balcony."""
    rise = 2.06 if distance > 90 else 1.01
    return WALK + (end - WALK) * fraction + rise * sin(pi * fraction)


def gangway_level(y):
    f = max(0, min(1, (-y - 90.1) / 18.9))
    return WALK + (TIDE + 0.56 - WALK) * f
