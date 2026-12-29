"""Continuously glazed curtain wall, exposed timber roof cut and terrazzo raft."""

from __future__ import annotations

from math import atan2, ceil, pi, sin
from random import Random

from campus_geom import UP, bez, circle, flat_right, offset_path, p, samples

# Surveyed primary bents, clockwise from the western entrance jamb.
BENTS = [
    (-4.2, -23.48, 2.38),
    (-14.6, -23.25, 1.58),
    (-24.3, -23.59, 1.84),
    (-31.5, -22.54, 2.52),
    (-35.05, -17.42, 3.54),
    (-35.5, -9.6, 6.12),
    (-35.14, -1.0, 8.48),
    (-35.56, 8.5, 9.20),
    (-34.02, 16.75, 10.43),
    (-30.14, 21.16, 11.46),
    (-24, 22.86, 11.85),
    (-16.2, 23.12, 11.19),
    (-8.4, 22.96, 10.62),
    (0, 23.34, 11.74),
    (8.4, 23.47, 12.68),
    (16.6, 22.98, 12.42),
    (24.4, 22.85, 11.25),
    (30.62, 21.17, 10.53),
    (34.06, 16.6, 9.56),
    (35.49, 8.50, 9.27),
    (35.13, -1, 8.52),
    (35.48, -9.6, 6.43),
    (35.11, -17.45, 3.75),
    (31.46, -22.48, 2.52),
    (24.42, -23.56, 1.78),
    (14.63, -23.26, 1.65),
    (4.2, -23.48, 2.38),
]


def survey():
    ctrl = [p(*pt) for pt in BENTS]
    extended = [ctrl[0] * 2 - ctrl[1], *ctrl, ctrl[-1] * 2 - ctrl[-2]]
    stations, bents = [], [0]
    for a, b, c, d in zip(extended, extended[1:], extended[2:], extended[3:]):
        curve = bez(b, b + (c - a) / 6, c - (d - b) / 6, c, 30)
        stations.extend(samples(curve, ceil((c - b).length / 1.53))[:-1])
        bents.append(len(stations))
    stations.append(ctrl[-1])
    return stations, bents


def clipped(poly, axis, low, high):
    for bound, sign in ((low, 1), (high, -1)):
        if not poly:
            return []
        result = []
        prev = poly[-1]
        for cur in poly:
            a = (prev[axis] - bound) * sign
            b = (cur[axis] - bound) * sign
            if (a < 0) != (b < 0):
                result.append(prev.lerp(cur, a / (a - b)))
            if b >= 0:
                result.append(cur)
            prev = cur
        poly = result
    return poly


def floor(s, path):
    s.group = "Raft"
    rng = Random(31)
    outline = [p(q.x, q.y) for q in reversed(offset_path(path, -0.36))]
    # Recess the supporting slab behind the polished exposed tile edge.
    bed = [p(q.x, q.y, -0.43) for q in reversed(offset_path(path, -0.343))]
    s.prism(bed, 0.426, "Bed mortar")
    # Actual cut tiles let light find their joints at every viewing distance.
    for i in range(-12, 12):
        strip = clipped(outline, 0, 3 * i + 0.044, 3 * (i + 1) + 0.024)
        for j in range(-8, 8):
            if (-3 <= i < 3 and 4 <= j < 7) or (-6 <= i < -3 and 5 <= j < 7):
                continue
            tile = clipped(strip, 1, 3 * j + 0.012, 3 * (j + 1) - 0.012)
            if len(tile) >= 3:
                s.prism(
                    [v - UP * 0.016 for v in tile],
                    0.016,
                    rng.choice(("Pearl", "Shell", "Chalk")),
                )
    s.band([p(v.x, v.y) for v in path], 0.10, 0.012, "Brass", dx=0.23, dz=-0.001)
    # Three replaceable, low-profile textile inserts in a satin sill. Each
    # band covers several pixels in the elevated camera. Slender polished
    # rails here would alternate between zero and one pixel across TSR taps.
    s.box(
        p(0, -22.92, 0.001),
        7.72,
        1.35,
        0.010,
        "Threshold edge",
        r=0.075,
        bevel=0.002,
        steps=5,
    )
    for x in (-2.545, 0, 2.545):
        for j in range(5):
            s.box(
                p(x, -22.92 + (j - 2) * 0.241, 0.008),
                2.478,
                0.229,
                0.009,
                "Twill" if j % 2 else "Flax",
                r=0.018,
                bevel=0.002,
            )
    # External limestone entry treads leave the sight line into the hall open.
    for j in range(3):
        s.box(
            p(0, -24.12 - j * 0.41, -0.09 - 0.144 * j),
            8.95 + 0.32 * j,
            0.46,
            0.18,
            "Shell",
            r=0.08,
            bevel=0.014,
        )
        s.box(
            p(0, -24.27 - j * 0.41, -0.005 - 0.144 * j),
            8.72 + 0.32 * j,
            0.032,
            0.02,
            "Brass",
        )


def inlays(s, path, bents):
    s.group = "Raft inlays"
    # Low-profile linear grilles follow the two glazed side walls.
    for a, b in ((4, 8), (18, 22)):
        axis = [p(q.x, q.y) for q in path[bents[a] : bents[b] + 1]]
        strip = offset_path(axis, 0.981)
        s.band(strip, 0.193, 0.008, "Pewter", dz=0.002)
        for dx in (-0.066, -0.033, 0, 0.033, 0.066):
            s.band(strip, 0.019, 0.008, "Bronze", dx=dx, dz=0.005)
        for v in samples(strip, 33):
            s.disc(v + UP * 0.010, 0.018, 0.006, "Brass", 8)
    # Amber enamel identifies the fabrication service aisle.
    y = -20.79
    start = -30.597
    for tip in (-23.902, -2.881, 15.870, 30.597):
        end = tip - 0.365
        s.box(p((start + end) / 2, y, 0.003), end - start, 0.103, 0.008, "Lane enamel")
        chevron = (
            (-0.552, -0.297),
            (-0.425, -0.297),
            (0.02, 0),
            (-0.425, 0.297),
            (-0.552, 0.297),
            (-0.115, 0),
        )
        s.prism([p(tip + x, y + dy, -0.001) for x, dy in chevron], 0.009, "Lane enamel")
        start = tip + 0.142


def curtain(s, path, bents):
    s.group = "Curtain wall"
    base = [p(v.x, v.y) for v in path]
    s.band(base, 0.36, 0.18, "Pewter", dz=0.09, bevel=0.016)
    s.band(base, 0.19, 0.07, "Bronze", dz=0.214)
    s.band(path, 0.21, 0.19, "Bronze", dz=-0.22)
    s.band(base, 0.118, 0.046, "Bronze", dz=0.96)
    for i, (q, v) in enumerate(zip(base, path)):
        tangent = path[min(i + 1, len(path) - 1)] - path[max(i - 1, 0)]
        j = i in bents
        yaw = atan2(tangent.y, tangent.x)
        s.box(
            q + UP * (v.z / 2),
            0.132 if j else 0.068,
            0.18 if j else 0.137,
            v.z - 0.16,
            "Bronze",
            yaw,
            bevel=0.008,
        )
        if i:
            a, b = path[i - 1], base[i - 1]
            s.polygon(
                [b + UP * 0.175, q + UP * 0.175, v - UP * 0.17, a - UP * 0.17],
                "Curtain glass",
            )
            for z in (4.6, 8.25):
                if min(a.z, v.z) > z + 0.23:
                    s.beam(b + UP * z, q + UP * z, 0.113, 0.082, "Bronze")
    # Sliding entry panels park outside the glass line, keeping the cart aisle clear.
    for sign in (-1, 1):
        a, b = p(sign * 4.08, -23.692), p(sign * 6.14, -23.611)
        s.film([a, b], 0.06, 2.03, "Curtain glass")
        s.band([a, b], 0.10, 0.13, "Bronze", dz=0.09)
        s.band([a, b], 0.10, 0.10, "Bronze", dz=2.04)
        for end in (a, b):
            s.box(end + UP * 1.04, 0.08, 0.10, 2.08, "Bronze")
        pull = a + p(sign * 0.118, 0.096)
        s.rod(pull + UP * 0.69, pull + UP * 1.54, 0.024, "Brass")
        for z in (0.721, 1.51):
            s.rod(pull + UP * z, pull + p(0, -0.106, z), 0.018, "Brass", 8)


def bracket(s, at, direction, normal, width=0.42):
    """Through-pins with blackened washers and exposed hexagonal bolt heads."""
    for face in (-1, 1):
        q = at + normal * (width / 2 + 0.011) * face
        s.rod(q - normal * 0.016, q + normal * 0.016, 0.068, "Iron", 12)
        s.rod(
            q + normal * face * 0.012,
            q + normal * face * 0.046,
            0.042,
            "Pewter",
            6,
            smooth=False,
        )


def post(s, center, inward, height, size=0.52):
    yaw = atan2(inward.y, inward.x) + 0.5 * pi
    h = height - 0.18
    s.box(center + UP * 0.122, size + 0.12, size + 0.16, 0.244, "Iron", yaw, bevel=0.02)
    s.box(
        center + UP * 0.255,
        size + 0.055,
        size + 0.08,
        0.055,
        "Pewter",
        yaw,
        bevel=0.009,
    )
    s.box(
        center + UP * (h * 0.5 + 0.27), size, size + 0.06, h, "Pine", yaw, bevel=0.026
    )
    # A recessed centre joint and exposed end-grain caps distinguish the bents.
    for side in (-1, 1):
        tangent = p(-inward.y, inward.x)
        s.box(
            center + inward * (size / 2 + 0.031) * side + UP * (h * 0.5 + 0.27),
            0.022,
            0.010,
            h - 0.04,
            "Honey",
            yaw,
        )
        s.box(
            center + tangent * side * (size / 2 + 0.014) + UP * 0.44,
            0.032,
            0.30,
            0.45,
            "Iron",
            yaw,
            bevel=0.008,
        )
    for dz in (0.36, 0.56):
        bracket(s, center + UP * dz, inward, p(-inward.y, inward.x), size + 0.048)


def pavilion(s, path, bents):
    s.group = "Eave"
    rights = [a - b for a, b in zip(offset_path(path, 1), path)]
    # Narrow the open roof cut continuously as the glass drops at the front.
    depth = [max(0.56, min(4.0, (v.z - 1.6) * 0.41)) for v in path]
    spine = [v + r * (d - 0.35) for v, r, d in zip(path, rights, depth)]
    outer = offset_path(path, -0.48)
    inner = [v + r * d for v, r, d in zip(path, rights, depth)]
    s.band(outer, 0.125, 0.244, "Ivory enamel", dz=-0.065, bevel=0.025)
    s.band(inner, 0.143, 0.24, "Ivory enamel", dz=-0.065, bevel=0.026)
    s.band(inner, 0.048, 0.038, "Brass", dx=0.07, dz=-0.124)
    s.band(inner, 0.030, 0.026, "Lightstrip", dx=0.052, dz=-0.188)
    s.band(path, 0.35, 0.29, "Honey", dz=-0.29, bevel=0.017)
    s.band(
        path[bents[4] : bents[22] + 1],
        0.384,
        0.451,
        "Pine",
        dx=0.50,
        dz=-0.584,
        bevel=0.021,
    )
    cut_spine = [
        spine[0].lerp(spine[1], 0.017),
        *spine[1:-1],
        spine[-1].lerp(spine[-2], 0.017),
    ]
    s.band(cut_spine, 0.41, 0.37, "Pine", dz=-0.34, bevel=0.025)
    cut = [v - r * min(0.90, 0.85 * d) for v, r, d in zip(inner, rights, depth)]
    s.band(cut, 0.080, 0.18, "Ivory enamel", dz=-0.078, bevel=0.013)
    for i in range(1, len(path)):
        a, b = outer[i - 1], outer[i]
        c, d = inner[i], inner[i - 1]
        e, f = cut[i - 1], cut[i]
        # A narrow standing seam roof over the cut and an exposed skylight behind.
        s.polygon([d, c, f, e], "Ivory enamel")
        s.polygon(
            [e - UP * 0.166, f - UP * 0.166, c - UP * 0.166, d - UP * 0.166], "Birch"
        )
        s.polygon(
            [e - UP * 0.055, f - UP * 0.055, b - UP * 0.055, a - UP * 0.055],
            "Curtain glass",
        )
        s.beam(a - UP * 0.104, e - UP * 0.104, 0.065, 0.114, "Pewter")
        if depth[i] > 1.25:
            s.beam(a - UP * 0.244, d - UP * 0.244, 0.126, 0.184, "Pine", bevel=0.012)
            if i % 2 == 0:
                s.beam(e + UP * 0.011, d + UP * 0.011, 0.034, 0.023, "Ivory enamel")

    s.group = "Glulam bents"
    axes = {}
    for i, station in enumerate(bents):
        v = path[station]
        inward = rights[station].normalized()
        tangent = p(-inward.y, inward.x)
        center = p(v.x, v.y) + inward * 0.50
        axes[i] = (center, inward, tangent)
        if i != 13:
            post(s, center, inward, v.z - 0.48, 0.48 if v.z > 3 else 0.25)
        if v.z < 3.15:
            continue
        s.beam(
            v - inward * 0.43 - UP * 0.4,
            spine[station] + inward * 0.28 - UP * 0.4,
            0.394,
            0.46,
            "Pine",
            bevel=0.023,
        )
        if i != 13 and depth[station] > 1.87:
            s.beam(
                center + UP * (v.z - 2.37),
                spine[station] - UP * 0.58,
                0.349,
                0.39,
                "Honey",
                bevel=0.017,
            )
            bracket(s, center + UP * (v.z - 2.29), inward, tangent, 0.502)
        # Exposed steel tie flitches on the room side of the main columns.
        if i != 13:
            yaw = atan2(tangent.y, tangent.x)
            s.box(
                center + UP * (v.z - 0.94) + inward * 0.283,
                0.35,
                0.028,
                0.68,
                "Iron",
                yaw,
                bevel=0.01,
            )
            for x in (-0.105, 0.105):
                for h in (0.725, 1.15):
                    at = center + tangent * x + inward * 0.294 + UP * (v.z - h)
                    s.rod(at, at + inward * 0.04, 0.039, "Pewter", 6, smooth=False)
        if v.z > 7.6 and i not in (12, 13, 14):
            for side in (-1, 1):
                c = center + UP * (v.z - 2.4)
                t = center + UP * (v.z - 0.62) + tangent * side * 1.88
                s.beam(c, t, 0.289, 0.31, "Pine", bevel=0.012)
                bracket(s, t.lerp(c, 0.13), tangent, inward, 0.292)
    # Room-side arcaded lower chord with a clear-span truss over the lettering.
    s.group = "Laminated truss"
    for i in range(6, 20):
        if i == 13:
            continue
        j = 14 if i == 12 else i + 1
        lo, hi = bents[i], bents[j]
        section = spine[lo : hi + 1]
        n = len(section) - 1
        chord = [
            v - UP * (2.06 - 0.44 * sin(pi * k / n)) for k, v in enumerate(section)
        ]
        s.band(chord, 0.276, 0.29, "Honey", bevel=0.019)
        s.band(chord, 0.117, 0.062, "Pine", dx=0.085, dz=-0.147)
        if j == 20:
            q = hi
            c = chord[-1]
            s.beam(
                path[q] + rights[q] * 0.4 - UP * 2.06,
                c,
                0.257,
                0.311,
                "Honey",
                bevel=0.018,
            )
        count = 10 if i == 12 else 4
        top = samples(section, count)
        bottom = samples(chord, count)
        zig = [
            a - UP * 0.46 if k % 2 else b for k, (a, b) in enumerate(zip(top, bottom))
        ]
        for k, (a, b) in enumerate(zip(zig, zig[1:])):
            s.beam(a, b, 0.197, 0.20, "Pine", bevel=0.013, endcut=0.02)
            normal = flat_right(b - a)
            bracket(s, a.lerp(b, 0.12), b - a, normal, 0.202)
            bracket(s, b.lerp(a, 0.12), b - a, normal, 0.202)
        for k in range(0, count + (1 if j == 20 else 0), 2):
            s.beam(bottom[k], top[k] - UP * 0.40, 0.219, 0.23, "Birch", bevel=0.016)
        if i != 12:
            c, inward, _ = axes[i]
            s.beam(
                c + UP * (path[lo].z - 2.06),
                chord[0],
                0.257,
                0.311,
                "Honey",
                bevel=0.018,
            )

    s.group = "Portal colonnade"
    for k in (12, 14):
        station = bents[k]
        head = spine[station] - UP * 0.34
        inward = rights[station].normalized()
        tangent = p(-inward.y, inward.x)
        foot = p(head.x, head.y)
        post(s, foot, inward, head.z, 0.568)
        for side in (-1, 1):
            t = spine[station + side * 2] - UP * 0.411
            low = head - UP * 3.13
            s.beam(low, t, 0.383, 0.45, "Pine", bevel=0.024)
            for f in (0.18, 0.83):
                bracket(s, low.lerp(t, f), tangent, inward, 0.39)


def build(s):
    survey_path, bents = survey()
    floor(s, survey_path)
    inlays(s, survey_path, bents)
    curtain(s, survey_path, bents)
    pavilion(s, survey_path, bents)
    awning(s)


def sail(s, a, b, c, sag):
    """Catenary edge cuts and a pretensioned, double-sided fabric membrane."""
    if (b - a).cross(c - a).z < 0:
        b, c = c, b
    n = 30

    def surface(i, j):
        u, v = i / n, j / n
        w = 1 - u - v
        tension = (
            (a - (b + c) * 0.5) * u * v
            + (b - (a + c) * 0.5) * w * v
            + (c - (a + b) * 0.5) * w * u
        )
        return (
            a * w
            + b * u
            + c * v
            + tension * 0.257
            - UP * (sag * (u * v + w * v + w * u) * 3)
        )

    verts, faces, smooth = s.mesh("Sailcloth")
    for sign in (-1, 1):
        ids = {}
        for i in range(n + 1):
            for j in range(n - i + 1):
                ids[i, j] = len(verts)
                verts.append(tuple(surface(i, j) + UP * (sign * 0.011)))
        for i in range(n):
            for j in range(n - i):
                a0, b0, c0 = ids[i, j], ids[i + 1, j], ids[i, j + 1]
                smooth.append(len(faces))
                faces.append((a0, b0, c0) if sign > 0 else (a0, c0, b0))
                if i + j < n - 1:
                    d0 = ids[i + 1, j + 1]
                    smooth.append(len(faces))
                    faces.append((b0, d0, c0) if sign > 0 else (b0, c0, d0))
    edges = (
        [surface(i, 0) for i in range(n + 1)],
        [surface(0, i) for i in range(n + 1)],
        [surface(i, n - i) for i in range(n + 1)],
    )
    for path in edges:
        s.sweep(path, circle(0.039, 8), "Ivory enamel", smooth=True)
        s.sweep(path, circle(0.019, 8), "Pewter", dz=-0.043, smooth=True)
    for i in (6, 12, 18, 24):
        seam = [surface(i, j) for j in range(n - i + 1)]
        s.band(seam, 0.022, 0.006, "Ivory enamel", dz=0.013)


def awning(s):
    s.group = "Tension canopy"
    low_a, mid, low_b = p(*BENTS[16]), p(*BENTS[18]), p(*BENTS[19])
    pole_a, pole_b = p(31.62, 22.64, 13.314), p(35.62, 18.78, 12.112)
    for foot, head in ((p(*BENTS[17]), pole_a), (mid, pole_b)):
        s.rod(foot - UP * 0.28, head + UP * 0.072, 0.104, "Pewter", 14, 0.065)
        s.disc(head + UP * 0.048, 0.105, 0.124, "Champagne", 12)
        s.disc(head + UP * 0.121, 0.064, 0.023, "Ivory enamel", 12)
    sail(s, low_a + UP * 0.13, pole_a, mid + UP * 0.16, 0.46)
    sail(s, mid + UP * 0.20, pole_b, low_b + UP * 0.145, 0.29)
    for a, b in ((pole_a, pole_b), (pole_a, p(*BENTS[16])), (pole_b, p(*BENTS[19]))):
        s.rod(a, b, 0.015, "Nickel", 8)
