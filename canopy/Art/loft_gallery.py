"""Curving split stairs and a riveted elevated public gallery around the oak."""

from __future__ import annotations

from math import cos, pi, sin

from campus_bridge import rail, tangent_arc, walking_route
from campus_geom import (
    UP,
    X,
    Y,
    bez,
    chain,
    circle,
    flat_right,
    offset_path,
    p,
    samples,
)
from campus_library import lettering

H = 4.8
HALF = 1.264
NORTH = 6.18
WEST = -19.66
SIDE = -17.516
BEND = 0.53
HEAD = -6.22 - 5.03 + 7.64 * (1 - cos(BEND))
SOUTH = -6.95 + 5.03 + 7.64 * sin(BEND)
MID = (SOUTH + NORTH) / 2


def steel_pier(s, q, h):
    at = p(q.x, q.y)
    s.box(at + UP * 0.12, 0.481, 0.481, 0.24, "Mill", bevel=0.024)
    s.box(at + UP * 0.276, 0.406, 0.406, 0.093, "Soot", bevel=0.012)
    s.box(at + UP * (h / 2), 0.097, 0.261, h, "Mill")
    for sign in (-1, 1):
        s.box(
            at + UP * (h / 2) + Y * sign * 0.146, 0.342, 0.047, h, "Soot", bevel=0.009
        )
        for t in (X, -X):
            q = at + Y * sign * 0.164 + t * 0.11
            s.rod(
                q + UP * 0.39 - Y * 0.036, q + UP * 0.39 + Y * 0.036, 0.034, "Pewter", 7
            )
        if h > 2.45:
            s.beam(
                at + UP * (h - 1.11),
                at + X * sign * 1.014 + UP * (h - 0.192),
                0.164,
                0.17,
                "Soot",
                bevel=0.013,
            )
    s.box(at + UP * (h - 0.12), 0.746, 0.617, 0.232, "Mill", bevel=0.014)


def flight(s, path, count, solid=False):
    """Build uphill from an arbitrary planar curve with a broad halfway landing."""
    # Use an extra three modules in the turning landing.
    line = samples(path, count + 3)
    a0 = path[1] - path[0]
    a1 = path[-1] - path[-2]
    line[1] = line[0] + a0.normalized() * (line[1] - line[0]).length
    line[-2] = line[-1] - a1.normalized() * (line[-2] - line[-1]).length
    sides = [offset_path(line, HALF * sign) for sign in (1, -1)]
    riser = H / count
    fwd = (line[1] - line[0]).normalized()
    route = [line[0] - fwd * 0.322, line[0] - fwd * 0.138]
    z = []
    for i in range(len(line)):
        level = i + 1 if i < count // 2 else max(count // 2, i - 2)
        z.append(min(H, level * riser))
    # Continuously curved side panels, separate tread caps and glowing nosings.
    for i in range(len(line) - 1):
        height = z[i]
        start, end = line[i], line[i + 1]
        a, b = sides[0][i], sides[0][i + 1]
        c, d = sides[1][i + 1], sides[1][i]
        normal = (end - start).normalized()
        step = [a, b, c, d]
        # Stop steel pans short of the oak nosing and inset both cheeks.
        pan = [
            a.lerp(d, 0.008) + normal * 0.011,
            b.lerp(c, 0.008) - normal * 0.009,
            c.lerp(b, 0.008) - normal * 0.009,
            d.lerp(a, 0.008) + normal * 0.011,
        ]
        s.prism(
            [v + UP * (height - riser - 0.139) for v in pan], riser + 0.095, "Slate"
        )
        s.prism([v + UP * (height - 0.047) for v in step], 0.047, "Rift oak")
        if not i or abs(z[i] - z[i - 1]) > 0.001:
            bar = [
                v + UP * (height - 0.067) - normal * 0.012
                for v in (a.lerp(d, 0.047), d.lerp(a, 0.047))
            ]
            s.beam(*bar, 0.024, 0.038, "Rail light", bevel=0.004)
            s.beam(
                a + UP * (height - 0.008),
                d + UP * (height - 0.008),
                0.024,
                0.012,
                "Brass",
            )
        route.append(start.lerp(end, 0.5) + UP * height)
    for side, points in zip((1, -1), sides):
        guide = [v + UP * h for v, h in zip(points, z)]
        s.band(guide, 0.124, 0.466, "Travertine", dz=-0.238, bevel=0.022)
        s.band(guide, 0.064, 0.039, "Guide light", dx=0.046 * side, dz=-0.467)
        if solid:
            s.band(guide, 0.108, 1.003, "Travertine", dz=0.487, bevel=0.021)
            s.band(guide, 0.102, 0.049, "Brass", dz=0.992, bevel=0.013)
            handrail = offset_path(guide, -0.115 * side, 0.836)
            s.sweep(handrail, circle(0.027, 10), "Champagne", smooth=True)
            for k in range(1, len(handrail) - 1, 4):
                s.rod(handrail[k], guide[k] + UP * 0.832, 0.018, "Brass", 8)
        else:
            rail(s, offset_path(guide, -0.046 * side))
    mid = count // 2 + 1
    steel_pier(s, line[mid], z[mid] - 0.261)
    return route


def loop(s):
    # Tangent-continuous turns lead to the descending eastern flight.
    bend = tangent_arc(p(HEAD + 2.48, NORTH, H), 2.48, pi, pi / 2, 20)
    turn = tangent_arc(p(5.07, 1.37, H), 7.29, pi / 2, 0, 38)
    dip = p(-1.445, 7.14, H)
    west = bez(bend[-1], bend[-1] + X * 2.356, dip - X * 2.821, dip, 24)
    east = bez(dip, dip + X * 2.851, turn[0] - X * 2.56, turn[0], 24)
    west[1].y = bend[-1].y
    east[-2].y = turn[0].y
    axis = chain(bend, west, east, turn)
    # A shallow camber preserves the views to the desks beyond the gallery.
    distance = [0.0]
    for a, b in zip(axis, axis[1:]):
        distance.append(distance[-1] + (b - a).length)
    for q, d in zip(axis, distance):
        u = min(1.0, d / 10.8, (distance[-1] - d) / 10.8)
        q.z = H - 0.893 * u * u * (3 - 2 * u)
    s.band(axis, 2 * HALF, 0.393, "Travertine", dz=-0.224, bevel=0.029)
    edge = HALF - 0.0215
    surface = [(edge, -0.041), (edge, 0.0), (0.0, 0.0), (-edge, 0.0), (-edge, -0.041)]
    s.sweep(axis, surface, "Porphyry", open_profile=True)
    for sign in (-1, 1):
        edge = offset_path(axis, sign * (HALF - 0.059))
        rail(s, edge, spacing=1.43)
        s.band(
            edge, 0.058, 0.056, "Rail light", dx=sign * 0.033, dz=-0.418, bevel=0.007
        )
        s.band(edge, 0.089, 0.147, "Soot", dx=-sign * 0.286, dz=-0.472)
        s.band(edge, 0.032, 0.011, "Brass", dx=-sign * 0.133, dz=-0.002)
    for i in (15, 37, 57, 79, 98):
        q = axis[i]
        steel_pier(s, q, q.z - 0.386)
        rt = flat_right(axis[i + 1] - axis[i - 1])
        s.beam(
            q - rt * 1.13 - UP * 0.491, q + rt * 1.13 - UP * 0.491, 0.254, 0.178, "Mill"
        )
    return samples(axis, 23)


def landing(s):
    east = HEAD + HALF
    center = p((WEST + east) / 2, MID, H)
    s.box(
        center - UP * 0.228,
        east - WEST,
        NORTH - SOUTH,
        0.381,
        "Travertine",
        bevel=0.023,
    )
    s.box(
        center - UP * 0.02,
        east - WEST - 0.012,
        NORTH - SOUTH - 0.002,
        0.04,
        "Porphyry",
        bevel=0.008,
    )
    for a, b in (
        ((WEST + 0.066, NORTH - 0.06), (WEST + 0.066, SOUTH + 0.06)),
        ((WEST + 0.066, SOUTH + 0.06), (HEAD - HALF + 0.043, SOUTH + 0.06)),
        ((HEAD + HALF - 0.058, SOUTH + 0.06), (HEAD + HALF - 0.058, NORTH - 0.06)),
        ((HEAD - HALF + 0.051, NORTH - 0.06), (SIDE + HALF - 0.048, NORTH - 0.06)),
        ((SIDE - HALF + 0.048, NORTH - 0.06), (WEST + 0.066, NORTH - 0.06)),
    ):
        rail(s, [p(*a, H), p(*b, H)])
    s.box(
        p((WEST + HEAD - HALF) / 2, SOUTH + 0.131, H - 0.762),
        HEAD - HALF - WEST,
        0.262,
        1.516,
        "Travertine",
        bevel=0.032,
    )
    s.box(
        p((WEST + HEAD - HALF) / 2, SOUTH + 0.136, H - 1.519),
        HEAD - HALF - WEST,
        0.257,
        0.061,
        "Guide light",
        bevel=0.01,
    )
    s.box(
        p((WEST + HEAD - HALF) / 2, SOUTH + 0.14, H - 0.118),
        HEAD - HALF - WEST - 0.037,
        0.296,
        0.057,
        "Brass",
        bevel=0.01,
    )
    for x in (WEST + 0.317, HEAD - HALF - 0.334):
        for y in (SOUTH + 0.412, NORTH - 0.396):
            steel_pier(s, p(x, y), H - 0.366)
    # Reuse the individually drawn glyphs, mounting the sign on the stair fascia.
    old = s.group
    s.group = "Foundry wordmark"
    lettering(s)
    for (family, finish), (vertices, _, _) in list(s.data.items()):
        if family != s.group:
            continue
        for i, (x, y, z) in enumerate(vertices):
            vertices[i] = (
                (WEST + HEAD - HALF) * 0.5 + x * 0.674,
                SOUTH - 0.141 + (y - 20.30) * 0.66,
                H - 1.184 + (z - 5.103) * 0.638,
            )
        updated = "Guide light" if finish == "Brass" else "Soot"
        s.data[(family, updated)] = s.data.pop((family, finish))
    s.group = old


def build(s):
    s.group = "Spiral west stair"
    c1 = p(-6.22, -6.95 + 5.03)
    c2 = c1 + p(-cos(BEND), sin(BEND)) * 7.64
    approach = chain(
        tangent_arc(c1, 5.03, -pi / 2, -pi - BEND, 129),
        tangent_arc(c2, 2.61, -BEND, 0, 42),
    )
    a = flight(s, approach, 30, True)
    s.group = "Reader mezzanine"
    landing(s)
    junction = p(HEAD, MID, H)
    axis = loop(s)
    s.group = "Orchard flight"
    eastern = tangent_arc(p(1.11, 1.37), 11.25, -0.848, 0, 119)
    c = flight(s, eastern, 28)
    s.group = "North service flight"
    north = flight(s, [p(SIDE, 15.872), p(SIDE, NORTH)], 28)
    route_a = [
        *a,
        p(HEAD, SOUTH + 0.537, H),
        junction,
        p(HEAD, NORTH - 0.517, H),
        *axis,
        *reversed(c),
    ]
    route_b = [
        junction,
        *samples([junction, p(SIDE, MID, H)], 7)[1:],
        p(SIDE, NORTH - 0.684, H),
        *reversed(north),
    ]
    walking_route("A", route_a)
    walking_route("B", route_b)
