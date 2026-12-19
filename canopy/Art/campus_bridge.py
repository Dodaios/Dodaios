"""Elevated promenade with a continuous S-curve, two flights and a south stair."""

from __future__ import annotations

from math import asin, atan2, ceil, cos, pi, sin

import bpy

from campus_geom import UP, arc, bez, chain, circle, flat_right, offset_path, p, samples

HALF = 1.38
EDGE = HALF - 0.07
TOP = 4.8
JUNCTION = 6.93
CUT = 3.12
NECK = JUNCTION - CUT


def walking_route(branch, points):
    if len(points) > 100:
        raise ValueError("Keep ordered route names to two digits")
    for index, point in enumerate(points):
        node = bpy.data.objects.new(f"Walk{branch}_{index:02}", None)
        node.empty_display_type = "PLAIN_AXES"
        node.empty_display_size = 0.08
        node.location = point
        bpy.context.collection.objects.link(node)


def rail(s, path, spacing=1.58, skip_first=False):
    s.band(path, 0.079, 0.089, "Pewter", dz=0.069, bevel=0.008)
    s.film(path, 0.105, 1.108, "Bridge glass")
    s.band(path, 0.043, 0.043, "Bronze", dz=1.098)
    s.sweep(path, circle(0.031, 10), "Champagne", dz=1.138, smooth=True)
    total = sum((b - a).length for a, b in zip(path, path[1:]))
    for q in samples(path, max(1, ceil(total / spacing)))[int(skip_first) : -1]:
        s.rod(q + UP * 0.04, q + UP * 1.124, 0.024, "Bronze", 8)
        s.disc(q + UP * 0.079, 0.046, 0.138, "Pewter", 10)


def trim(s, line, side):
    s.band(line, 0.074, 0.29, "Ivory enamel", dz=-0.127, bevel=0.016)
    s.band(line, 0.037, 0.039, "Lightstrip", dx=0.021 * side, dz=-0.272, bevel=0.006)
    s.band(line, 0.03, 0.021, "Brass", dx=0.034 * side, dz=-0.043)


def pier(s, q, t):
    yaw = atan2(t.y, t.x)
    base = p(q.x, q.y)
    rt = flat_right(t)
    h = q.z - 0.31
    s.box(base + UP * 0.098, 0.52, 0.62, 0.196, "Pewter", yaw, bevel=0.032)
    s.box(base + UP * (h / 2 + 0.065), 0.36, 0.43, h - 0.13, "Honey", yaw, bevel=0.032)
    s.box(base + UP * (h - 0.059), 0.54, 2.46, 0.20, "Pine", yaw, bevel=0.02)
    s.box(base + UP * 0.268, 0.385, 0.455, 0.198, "Iron", yaw, bevel=0.012)
    for side in (-1, 1):
        a, b = base + UP * (h - 1.11), base + rt * side * 0.94 + UP * (h - 0.14)
        s.beam(a, b, 0.202, 0.24, "Pine", bevel=0.019)
        c = a.lerp(b, 0.78)
        s.rod(c - t * 0.119, c + t * 0.119, 0.045, "Iron", 8)
        s.rod(c - t * 0.13, c + t * 0.13, 0.025, "Brass", 6)


def deck(s, path, supports, wing=False):
    s.band(path, HALF * 2 - 0.026, 0.285, "Ivory enamel", dz=-0.18, bevel=0.022)
    # Resolve the changing crossfall on both sides of the walking line.
    surface = [(HALF - 0.035, -0.042)]
    surface.extend(((HALF - 0.035) * i / 4, 0.0) for i in range(4, -5, -1))
    surface.append((-HALF + 0.035, -0.042))
    s.sweep(path, surface, "Promenade", open_profile=True)
    for side in (-1, 1):
        rail(s, offset_path(path, side * EDGE), skip_first=wing and side < 0)
        trim(s, offset_path(path, side * HALF), side)
        s.band(path, 0.022, 0.006, "Brass", dx=side * (HALF - 0.25), dz=0.001)
        stringer = [
            path[0].lerp(path[1], 0.095),
            *path[1:-1],
            path[-1].lerp(path[-2], 0.095),
        ]
        s.band(stringer, 0.125, 0.11, "Birch", dx=side * 0.82, dz=-0.343, bevel=0.011)
    for i in range(3, len(path) - 2, 5):
        rt = flat_right(path[i + 1] - path[i - 1])
        q = path[i] + UP * 0.001
        s.beam(q - rt * (HALF - 0.27), q + rt * (HALF - 0.27), 0.017, 0.006, "Joint")
    for i in supports:
        t = path[min(i + 1, len(path) - 1)] - path[max(0, i - 1)]
        pier(s, path[i], p(t.x, t.y).normalized())


def stair(s, low, high, n, landing):
    """Build uphill. Every route point inside the flight is on a real tread."""
    axis = p(high.x - low.x, high.y - low.y)
    run = axis.length
    t = axis.normalized()
    rt = flat_right(t)
    yaw = atan2(t.y, t.x)
    rise = (high.z - low.z) / n
    step = (run - landing - 0.32) / (n - (2 if landing else 1))
    route = [low - t * 0.29, low - t * (step * 0.5)]
    state = low.copy()
    span = rt * (HALF - 0.042)
    previous = low - UP * 0.192
    rail_path = []
    for i in range(n):
        d = 0.32 if i == n - 1 else (landing if landing and i == n // 2 - 1 else step)
        start = state + UP * rise
        end = start + t * d
        # Partition each stringer at the risers, keeping long collinear
        # staircase outlines out of the triangulator.
        a, b = start - UP * 0.048, end - UP * 0.048
        c = end - UP * (0.355 - (rise if i < n - 1 else 0))
        heel = start - UP * 0.355
        s.polygon([a - span, b - span, c - span, heel - span], "Ivory enamel")
        s.polygon([a + span, heel + span, c + span, b + span], "Ivory enamel")
        s.polygon([a + span, b + span, b - span, a - span], "Ivory enamel")
        s.polygon([heel - span, c - span, c + span, heel + span], "Ivory enamel")
        v = previous if i else heel
        s.polygon([v - span, v + span, a + span, a - span], "Ivory enamel")
        previous = b
        s.box(
            start + t * (d * 0.5 - 0.013) - UP * 0.024,
            d + 0.024,
            HALF * 2 - 0.073,
            0.048,
            "Promenade",
            yaw,
            bevel=0.009,
        )
        s.box(
            start + t * 0.034 + UP * 0.001, 0.034, HALF * 2 - 0.252, 0.006, "Brass", yaw
        )
        s.box(
            start - t * 0.007 - UP * (rise * 0.5 + 0.026),
            0.019,
            HALF * 2 - 0.14,
            rise - 0.046,
            "Honey",
            yaw,
        )
        if i % 2 == 0:
            s.box(
                start - t * 0.02 - UP * 0.071,
                0.012,
                HALF * 2 - 0.33,
                0.015,
                "Lightstrip",
                yaw,
            )
        if landing and i == n // 2 - 1:
            route.extend(
                (start + t * (step / 2), start + t * (d / 2), end - t * (step / 2))
            )
        else:
            route.append(start + t * (d / 2))
        if i == 0 or i == n - 1 or (landing and i == n // 2 - 1):
            rail_path.append(start)
        if landing and i == n // 2 - 1:
            rail_path.append(end - t * step)
            pier(s, start + t * (d / 2), t)
        state = end
    rail_path.append(high)
    s.polygon([c + span, c - span, b - span, b + span], "Ivory enamel")
    for sign in (-1, 1):
        body = [v + rt * sign * HALF for v in rail_path]
        trim(s, [v - UP * 0.088 for v in body], sign)
        line = [v + rt * sign * EDGE for v in rail_path]
        rail(s, line)
        if landing:
            s.rod(line[-1], line[-1] + UP * 1.118, 0.023, "Bronze", 8)
        s.rod(line[0] - UP * rise, line[0] + UP * 0.08, 0.039, "Pewter", 8)
    return route


def neck(s):
    radius = CUT - HALF
    z = TOP
    center_r = p(CUT, NECK, z)
    center_l = p(-CUT, NECK, z)
    edge_r = arc(center_r, radius, pi, 0.5 * pi, 16)
    edge_l = arc(center_l, radius, 0.5 * pi, 0, 16)
    back = [p(CUT, JUNCTION + HALF, z), p(-CUT, JUNCTION + HALF, z)]
    outline = [*edge_r, *back, *edge_l]
    s.prism([v - UP * 0.32 for v in outline], 0.282, "Ivory enamel")
    s.prism([v - UP * 0.039 for v in outline], 0.039, "Promenade")
    for center, a, b, line in (
        (center_r, pi, 0.5 * pi, edge_r),
        (center_l, 0.5 * pi, 0, edge_l),
    ):
        rail(s, arc(center, CUT - EDGE, a, b, 16))
        trim(s, line, 1)
        s.band(arc(center, radius + 0.25, a, b, 16), 0.022, 0.006, "Brass", dz=0.001)
    rail(s, [v - p(0, 0.07) for v in back])
    trim(s, back, 1)
    s.band(back, 0.022, 0.006, "Brass", dx=-0.25, dz=0.001)


def deck_contacts(path, stride):
    # The inset bronze joints stand four millimetres above the stone finish.
    joints = range(3, len(path) - 2, 5)
    return [
        path[i] + UP * (0.004 if i in joints else 0.0)
        for i in range(0, len(path), stride)
    ]


def tangent_arc(center, radius, start, end, count):
    """Circumscribed polygon, exact tangent directions at both ends."""
    step = (end - start) / count

    def radial(a):
        return p(cos(a), sin(a))

    return [
        center + radius * radial(start),
        *(
            center + radial(start + step * (i + 0.5)) * (radius / cos(step / 2))
            for i in range(count)
        ),
        center + radius * radial(end),
    ]


def transition(stem, head, out, sign):
    # The inner edge must stay regular even at the fast S-turn onto a stair.
    r = 2.756
    angle = atan2(-out.y, abs(out.x))
    end = p(abs(head.x - stem.x), head.y - stem.y)
    c1 = p(0, r)
    c2 = end - p(r * sin(angle), r * cos(angle))
    delta = c2 - c1
    turn = atan2(delta.y, delta.x) + asin(2 * r / delta.length)
    a = tangent_arc(c1, r, -pi / 2, -pi / 2 + turn, 8)
    b = tangent_arc(c2, r, pi / 2 + turn, pi / 2 - angle, 12)
    tangent = samples([a[-1], b[0]], 10)
    path = [stem + p(v.x * sign, v.y) for v in chain(a, tangent, b)]
    path[0], path[-1] = stem, head
    return path


def build(s):
    s.group = "Entry stair"
    ramp_foot = p(0, -9.62, 2.16)
    entry = stair(s, p(0, -12.94), ramp_foot, 12, 0)
    s.group = "S promenade"
    # Arc-length grading avoids grade discontinuities at Bezier joins.
    approach = arc(p(-2.85, -9.62), 2.85, 0, pi / 2, 68)
    theta = 0.348
    bend = arc(p(-3.28, -3.91), 2.86, -pi / 2, -1.5 * pi + theta, 112)
    exit_tangent = p(cos(theta), sin(theta))
    axis = chain(
        approach,
        [approach[-1], bend[0]],
        bend,
        bez(bend[-1], bend[-1] + exit_tangent * 3.1, p(0, 1.22), p(0, NECK), 96),
    )
    axis = samples(axis, 96)
    axis[1].x = axis[-2].x = 0
    ramp = []
    for i, point in enumerate(axis):
        # Ease out over the last 12 percent to meet the flat belvedere.
        u = i / 96
        u = (u if u < 0.88 else 0.94 - (1 - u) ** 2 / 0.24) / 0.94
        ramp.append(point + UP * (ramp_foot.z + (TOP - ramp_foot.z) * u))
    deck(s, ramp, [38, 78])
    neck(s)
    center = p(0, JUNCTION, TOP)
    route = [*entry, *deck_contacts(ramp, 3), p(0, JUNCTION - 1.54, TOP), center]
    for label, sign, head, foot in (
        ("A", -1, p(-10.55, 11.35, TOP), p(-19.4, 7.95)),
        ("B", 1, p(10.75, 10.4, TOP), p(18.8, 5.45)),
    ):
        s.group = "West flight" if sign < 0 else "East flight"
        stem = p(sign * CUT, JUNCTION, TOP)
        out = p(foot.x - head.x, foot.y - head.y).normalized()
        wing = transition(stem, head, out, sign)
        deck(s, wing, [14, 32], wing=True)
        flight = stair(s, foot, head, 28, 1.4)
        walking_route(
            label,
            [
                *(route if label == "A" else [center]),
                center + p(sign * 1.55, 0),
                *deck_contacts(wing, 4),
                *reversed(flight),
            ],
        )
