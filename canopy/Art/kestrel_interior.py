"""Cabin trim, flight consoles and side sticks in local airframe metres."""

from math import copysign, cos, pi, sin, tau

import bpy
from campus_geom import p, ringskin, rounded


def panel(s, x, y, z, width, height, depth, finish, r=0.024):
    loop = rounded(width, height, r, 5)
    s.solid(*[[p(u, y + a, z + b) for a, b in loop] for u in (x - depth, x)], finish)


def trace(s, points, r, mat):
    for a, b in zip(points, points[1:], strict=False):
        s.rod(a, b, r, mat, 6)


def palette(s):
    s.finish("Slate", (0.062, 0.088, 0.118), "paint", 0.48, 0.16, glow=0.11)
    s.finish("Screen black", (0.003, 0.012, 0.024), "paint", 0.28, 0.05, glow=0.32)
    s.finish("Indigo", (0.014, 0.123, 0.219), "glow", glow=0.87)
    s.finish("Cyan", (0.10, 0.65, 0.88), "glow", glow=1.35)
    s.finish("Mint", (0.21, 0.9, 0.66), "glow", glow=1.35)
    s.finish("Porcelain", (0.85, 0.726, 0.55), "cloth", 0.53, glow=0.118)
    s.finish("Cashmere", (0.72, 0.536, 0.345), "cloth", 0.58, glow=0.13)
    s.finish("Parchment", (0.48, 0.31, 0.182), "cloth", 0.58, glow=0.12)
    s.finish("Saddle", (0.32, 0.115, 0.045), "cloth", 0.51, glow=0.08)
    s.finish("Walnut", (0.124, 0.043, 0.024), "wood", 0.29, glow=0.12)
    s.finish("Champagne", (0.695, 0.427, 0.196), "metal", 0.228, 0.76, glow=0.14)
    s.finish("Linen", (0.72, 0.67, 0.58), "cloth", 0.76, glow=0.16)
    s.finish("Silk", (1.0, 0.645, 0.322), "glow", glow=2.1)
    s.finish("Ink", (0.018, 0.029, 0.043), "cloth", 0.58, glow=0.13)
    s.finish("Sky", (0.023, 0.116, 0.226), "glow", glow=0.64)
    s.finish("Dial", (0.49, 0.77, 0.85), "glow", glow=1.5)


def bolster(s, origin, stations, finish):
    """Loft horizontal upholstery sections from the base to the crown."""
    rings = []
    for z, dx, dy, depth, width in stations:
        ring = []
        for i in range(24):
            a = tau * i / 24
            u, v = cos(a), sin(a)
            ring.append(
                origin
                + p(
                    dx + depth * 0.5 * copysign(abs(u) ** 0.56, u),
                    dy + width * 0.5 * copysign(abs(v) ** 0.56, v),
                    z,
                )
            )
        rings.append(ring)
    ringskin(s.mesh(finish), rings, reverse=True, smooth=True)


def crest(s, at, size, material):
    for sign in (-1, 1):
        for level in (0, 0.21):
            pts = [
                at + p(0, sign * y * size, (z - level) * size)
                for y, z in ((0.04, -0.05), (0.54, 0.18), (0.32, -0.02), (0.04, -0.16))
            ]
            s.solid([v - p(0.002, 0) for v in pts], pts, material)


def chair(s, x, side):
    guest = x > 0
    base = p(x, side * (0.512 if guest else 0.48), 0)
    leather, insert, welt = (
        ("Porcelain", "Cashmere", "Parchment") if guest else ("Slate", "Ink", "Saddle")
    )
    s.box(base + p(0.04, 0, 0.936), 0.49, 0.438, 0.263, "Carbon", r=0.086, bevel=0.033)
    s.box(base + p(0.0, 0, 1.04), 0.611, 0.57, 0.053, "Champagne", r=0.105, bevel=0.012)
    bolster(
        s,
        base,
        [
            (1.051, 0, 0, 0.56, 0.536),
            (1.067, -0.02, 0, 0.64, 0.596),
            (1.132, -0.038, 0, 0.689, 0.624),
            (1.201, -0.04, 0, 0.674, 0.616),
            (1.235, -0.034, 0, 0.619, 0.59),
            (1.245, -0.038, 0, 0.552, 0.522),
        ],
        leather,
    )
    # A raked clamshell wraps the lumbar pad. The shoulder flare narrows at the headrest.
    bolster(
        s,
        base,
        [
            (1.113, 0.18, 0, 0.2, 0.495),
            (1.183, 0.206, 0, 0.244, 0.598),
            (1.32, 0.216, 0, 0.212, 0.628),
            (1.55, 0.252, 0, 0.174, 0.581),
            (1.854, 0.316, 0, 0.178, 0.608),
            (1.988, 0.338, 0, 0.157, 0.566),
            (2.062, 0.341, 0, 0.123, 0.448),
            (2.078, 0.34, 0, 0.085, 0.346),
        ],
        welt,
    )
    # Single continuous cushion. Shallow pressed seams flow over the bend
    # between the seat pan and the raked back without gaps at their ends.
    rows = []
    for dx, z, w, nx, nz in [
        (-0.333, 1.215, 0.174, 0, 0),
        (-0.315, 1.242, 0.2, 0, 0.45),
        (-0.28, 1.256, 0.206, 0, 1),
        (-0.2, 1.266, 0.21, 0, 1),
        (-0.113, 1.26, 0.213, 0, 1),
        (-0.026, 1.257, 0.218, 0, 1),
        (0.013, 1.267, 0.218, -0.65, 0.65),
        (0.019, 1.304, 0.226, -1, 0),
        (0.002, 1.406, 0.229, -1, 0),
        (0.034, 1.509, 0.222, -1, 0),
        (0.108, 1.716, 0.22, -1, 0),
        (0.169, 1.914, 0.23, -1, 0),
        (0.191, 1.978, 0.206, -1, 0),
        (0.249, 2.0, 0.172, 0, 0),
    ]:
        row = []
        for i in range(41):
            u = (i - 20) / 20
            offset = 0.019 * u * u - 0.0065 * abs(sin(pi * i / 10)) ** 6
            row.append(base + p(dx + nx * offset, u * w, z + nz * offset))
        rows.append(row)
    ringskin(s.mesh(insert), rows, smooth=True, open_profile=True)
    for i in (5, 15, 25, 35):
        trace(s, [row[i] for row in rows], 0.0016, welt)
    for sign in (-1, 1):
        q = base + p(0, 0.236 * sign)
        bolster(
            s,
            q,
            [
                (1.18, 0.106, 0, 0.213, 0.106),
                (1.289, 0.072, 0, 0.346, 0.155),
                (1.45, 0.086, 0, 0.304, 0.158),
                (1.65, 0.154, 0, 0.237, 0.133),
                (1.85, 0.225, 0, 0.248, 0.148),
                (1.975, 0.277, -sign * 0.014, 0.181, 0.133),
                (2.037, 0.303, -sign * 0.047, 0.12, 0.081),
            ],
            leather,
        )
        trace(
            s,
            [
                q + p(u, sign * v, z)
                for u, v, z in [
                    (-0.097, 0.026, 1.297),
                    (-0.064, 0.026, 1.45),
                    (0.035, 0.018, 1.65),
                    (0.099, 0.013, 1.85),
                    (0.186, -0.008, 1.975),
                ]
            ],
            0.003,
            welt,
        )
        # Recessed belt guides keep the aisle and cushions clear.
        s.rod(q + p(0.322, 0, 1.986), q + p(0.324, 0, 2.127), 0.014, "Titanium", 12)
        arm = base + p(0, sign * 0.311)
        s.box(
            arm + p(-0.051, 0, 1.285),
            0.524,
            0.087,
            0.298,
            "Walnut" if guest else "Carbon",
            r=0.041,
            bevel=0.027,
        )
        s.box(arm + p(-0.061, 0, 1.435), 0.545, 0.094, 0.023, "Champagne", r=0.044, bevel=0.008)
        s.box(arm + p(-0.061, 0, 1.469), 0.538, 0.092, 0.063, leather, r=0.04, bevel=0.021)
        s.box(arm + p(-0.33, 0, 1.347), 0.009, 0.049, 0.063, "Steel", bevel=0.003)
        s.rod(arm + p(-0.332, 0, 1.353), arm + p(-0.341, 0, 1.353), 0.014, "Champagne", 12)
        s.beam(
            base + p(-0.226, sign * 0.251, 1.254),
            base + p(-0.093, sign * 0.143, 1.293),
            0.045,
            0.012,
            "Ink",
        )
        s.box(base + p(-0.093, sign * 0.143, 1.296), 0.058, 0.054, 0.017, "Titanium", r=0.008)
    bolster(
        s,
        base,
        [
            (1.954, 0.24, 0, 0.095, 0.278),
            (1.976, 0.237, 0, 0.169, 0.419),
            (2.037, 0.231, 0, 0.22, 0.49),
            (2.158, 0.238, 0, 0.216, 0.46),
            (2.201, 0.248, 0, 0.168, 0.38),
            (2.217, 0.249, 0, 0.121, 0.309),
        ],
        leather,
    )
    for sign in (-1, 1):
        trace(
            s,
            [
                base + p(u, sign * 0.137, z)
                for u, z in [(0.157, 1.98), (0.127, 2.04), (0.138, 2.157), (0.179, 2.204)]
            ],
            0.003,
            welt,
        )
    crest(s, base + p(0.113, 0, 2.102), 0.099, "Champagne")


def lounge(s):
    for side in (-1, 1):
        for x in (-2.35, 0.71, 1.94):
            chair(s, x, side)
    s.box(p(0, 0, 0.756), 5.66, 1.43, 0.085, "Ink", r=0.17)
    s.box(p(0.26, 0, 0.801), 4.98, 0.33, 0.008, "Walnut", r=0.04)
    for side in (-1, 1):
        for offset, m in [(0.126, "Champagne"), (0.154, "Silk")]:
            s.box(p(1.34, side * offset, 0.808), 2.72, 0.007, 0.004, m)
        # Continuous kick panels close the recess below the window ledge.
        rows = [
            [
                p(x, side * y, z)
                for y, z in [(0.662, 0.783), (0.738, 0.83), (0.79, 1.031), (0.818, 1.23)]
            ]
            for x in (0.024, 2.657)
        ]
        ringskin(s.mesh("Ink"), rows, open_profile=True, reverse=side < 0)
        s.box(p(1.34, side * 0.742, 0.899), 2.595, 0.014, 0.012, "Silk")
        # Swept window consoles and reading controls.
        s.box(p(1.369, side * 0.931, 1.28), 2.60, 0.254, 0.373, "Ink", r=0.088, bevel=0.048)
        s.box(p(1.365, side * 0.935, 1.471), 2.619, 0.281, 0.072, "Walnut", r=0.092, bevel=0.018)
        s.box(p(1.366, side * 0.803, 1.483), 2.47, 0.009, 0.011, "Champagne")
        s.box(p(1.366, side * 0.81, 1.425), 2.41, 0.014, 0.01, "Silk")
        for a in (0.31, 1.57):
            q = p(a, side * 0.93, 1.507)
            s.disc(q, 0.063, 0.012, "Champagne", 32)
            s.disc(q + p(0, 0, 0.007), 0.051, 0.009, "Ink", 32)
            for i in range(3):
                s.disc(
                    q + p(0.105 + 0.036 * i, 0, 0.003),
                    0.011,
                    0.009,
                    "Silk" if i == 0 else "Titanium",
                    12,
                )
        for x in (0.69, 1.97):
            q = p(x, side * 0.791, 2.492)
            s.box(q, 0.414, 0.058, 0.068, "Walnut", bevel=0.022)
            s.box(q - p(0, side * 0.033, 0.01), 0.306, 0.012, 0.015, "Silk")
    # Upholstered headliner and a continuous indirect light reveal.
    for a, b, mat in [
        (0.51, 1.345, "Linen"),
        (1.345, pi - 1.345, "Ink"),
        (pi - 1.345, pi - 0.51, "Linen"),
    ]:
        vault = []
        for x in (0.02 if a > pi / 2 else -1.25, 1.35, 2.56, 2.78):
            r = 1.076 - max(x - 1.4, 0) * 0.063
            vault.append(
                [
                    p(x, r * cos(t), 1.77 + (r + 0.061) * sin(t))
                    for t in (a + (b - a) * i / 28 for i in range(29))
                ]
            )
        ringskin(s.mesh(mat), vault, open_profile=True, smooth=True)
    for side in (-1, 1):
        for y, z, r, m in [
            (0.246, 2.861, 0.019, "Champagne"),
            (0.276, 2.852, 0.012, "Silk"),
            (0.698, 2.605, 0.013, "Silk"),
        ]:
            trace(
                s, [p(x, side * y, z - max(0, x - 1.4) * 0.075) for x in (-1.23, 1.4, 2.67)], r, m
            )
        for x in (-0.62, 0.62, 1.88):
            z = 2.889 - max(0, x - 1.4) * 0.082
            s.box(p(x, side * 0.105, z), 0.683, 0.095, 0.032, "Steel", r=0.046, bevel=0.011)
            s.box(p(x, side * 0.105, z - 0.016), 0.619, 0.065, 0.009, "Silk", r=0.031)
    # Sliding bulkhead with recessed perimeter and central inlay.
    for x, w, h, m in [
        (2.86, 1.545, 1.762, "Ink"),
        (2.814, 1.351, 1.634, "Champagne"),
        (2.799, 1.321, 1.61, "Walnut"),
        (2.776, 0.83, 1.478, "Saddle"),
    ]:
        panel(s, x, 0, 1.747, w, h, 0.038, m, 0.291)
    crest(s, p(2.727, 0, 2.101), 0.274, "Silk")
    s.box(p(2.731, 0, 1.568), 0.016, 0.01, 0.664, "Champagne")


def marking(s, text, y, z, size, material="Dial"):
    # Vector lettering is baked into the same mesh as the instrument face.
    font = bpy.data.curves.new("Instrument", "FONT")
    font.body = text
    font.size = size
    font.align_x = "CENTER"
    font.align_y = "CENTER"
    font.resolution_u = 3
    label = bpy.data.objects.new("Legend", font)
    bpy.context.collection.objects.link(label)
    bpy.context.view_layer.update()
    mesh = label.to_mesh()
    verts, faces, _ = s.mesh(material)
    n = len(verts)
    verts.extend((-3.151, y + v.co.x, z + v.co.y) for v in mesh.vertices)
    faces.extend(tuple(n + i for i in poly.vertices) for poly in mesh.polygons)
    label.to_mesh_clear()
    bpy.data.objects.remove(label, do_unlink=True)
    bpy.data.curves.remove(font)


def instruments(s):
    # The animated flight director sits at X=-3.150 m, just above the glass.
    for sign in (-1, 1):
        cy = sign * 0.385
        for x, w, h, r, mat in [
            (-3.191, 0.77, 0.349, 0.063, "Slate"),
            (-3.183, 0.747, 0.32, 0.046, "Champagne"),
            (-3.176, 0.74, 0.313, 0.043, "Ink"),
            (-3.166, 0.722, 0.294, 0.034, "Screen black"),
        ]:
            panel(s, x, cy, 1.726, w, h, 0.066, mat, r)
        for y, w in ((0.15, 0.224), (0.37, 0.19), (0.601, 0.25)):
            panel(s, -3.162, sign * y, 1.728, w, 0.256, 0.012, "Indigo", 0.021)
            panel(s, -3.159, sign * y, 1.728, w - 0.005, 0.251, 0.009, "Screen black", 0.018)
        for j in range(10):
            y = sign * (0.076 + j * 0.068)
            panel(s, -3.136, y, 1.524, 0.052, 0.037, 0.092, "Steel", 0.008)
            panel(s, -3.131, y, 1.524, 0.047, 0.032, 0.008, "Ink", 0.006)
            panel(s, -3.129, y, 1.53, 0.019, 0.003, 0.004, "Silk" if j in (0, 5) else "Cyan", 0.001)
        for y in (0.079, 0.25, 0.495, 0.703):
            q = p(-3.224, sign * y, 1.454)
            for x, r, mat in [
                (0.081, 0.037, "Steel"),
                (0.092, 0.032, "Champagne"),
                (0.123, 0.028, "Ink"),
                (0.125, 0.021, "Slate"),
            ]:
                s.rod(q, q + p(x, 0), r, mat, 24)
            for j in range(16):
                offset = p(0, 0.028 * cos(tau * j / 16), 0.028 * sin(tau * j / 16))
                s.rod(q + offset + p(0.094, 0), q + offset + p(0.121, 0), 0.0018, "Steel", 6)
            s.box(q + p(0.126, 0, 0.014), 0.003, 0.003, 0.012, "Dial")
        # Angled side panels finish the bright inner skin up to the window sill.
        for z, h, m in [(1.533, 0.37, "Ink"), (1.727, 0.031, "Champagne"), (1.755, 0.032, "Slate")]:
            s.beam(p(-3.486, sign * 0.89, z), p(-1.41, sign * 1.029, z), 0.221, h, m, 0.015)
        for j in range(7):
            y = sign * (0.122 + j * 0.072)
            s.box(p(-3.191, y, 1.894), 0.012, 0.031, 0.005, "Mint" if j < 4 else "Indigo")
    for x, z, label in [
        (-0.603, 1.837, "KM/H"),
        (-0.34, 1.837, "ATT"),
        (-0.15, 1.837, "ALT  M"),
        (0.121, 1.666, "N1"),
        (0.18, 1.666, "T"),
        (0.24, 1.666, "F"),
        (0.366, 1.837, "K  0  6"),
        (0.602, 1.837, "NAV"),
    ]:
        marking(s, label, x, z, 0.021)
    for i in range(4):
        y = -0.64 + i * 0.044
        panel(s, -3.154, y, 1.68, 0.022, 0.116, 0.009, "Sky", 0.005)
    for z in (1.63, 1.67):
        panel(s, -3.154, -0.15, z, 0.151, 0.018, 0.008, "Sky", 0.005)
    # Attitude dial, propulsion gauges and track plot.
    for y in (-0.34, 0.34):
        q = p(-3.159, y, 1.74)
        s.rod(q, q + p(0.004, 0), 0.061, "Sky", 48)
        s.rod(q, q + p(0.005, 0), 0.044, "Screen black", 48)
        for j in (-2, -1, 1, 2):
            s.box(
                q + p(0.006, 0, 0.014 * j), 0.002, 0.034 if abs(j) == 2 else 0.021, 0.0016, "Indigo"
            )
    for y in (0.12, 0.18, 0.24):
        trace(
            s,
            [
                p(-3.153, y + 0.026 * cos(a), 1.74 + 0.026 * sin(a))
                for a in (pi * (0.1 + 0.8 * i / 18) for i in range(19))
            ],
            0.0015,
            "Cyan",
        )
    for r in (0.034, 0.066, 0.097):
        trace(
            s,
            [
                p(-3.154, 0.602 + r * cos(a), 1.717 + r * sin(a))
                for a in (tau * i / 48 for i in range(49))
            ],
            0.0013,
            "Indigo",
        )
    nodes = [
        p(-3.153, y, z) for y, z in [(0.545, 1.62), (0.591, 1.69), (0.57, 1.745), (0.643, 1.79)]
    ]
    trace(s, nodes, 0.0025, "Mint")
    for v in nodes[1:]:
        s.rod(v, v + p(0.001, 0), 0.006, "Silk", 10)
    for j in range(8):
        s.box(p(-3.153, 0.307 + j * 0.016, 1.63), 0.002, 0.008, 0.02, "Indigo" if j % 2 else "Cyan")


def entry(s):
    # Slatted partition faces the open ramp. Short slats follow the hull.
    s.box(p(-0.65, 0.922, 1.736), 1.231, 0.082, 1.372, "Ink", r=0.039, bevel=0.026)
    for i in range(19):
        x = -0.65 + (i - 9) * 0.058
        s.box(
            p(x, 0.866, 1.74),
            0.049,
            0.061,
            1.311,
            "Walnut" if i % 3 else "Saddle",
            r=0.015,
            bevel=0.009,
        )
    for side in (-1, 1):
        x = -0.65 + side * 0.577
        s.rod(p(x, 0.811, 1.108), p(x, 0.811, 2.388), 0.009, "Silk", 12)
        for z in (1.55, 2.156):
            s.rod(p(x, 0.736, z), p(x, 0.89, z), 0.019, "Champagne", 14)
        s.rod(p(x, 0.729, 1.537), p(x, 0.729, 2.169), 0.017, "Champagne", 16)
    q = p(-0.65, 0.817, 1.844)
    s.rod(q, q - p(0, 0.018), 0.195, "Champagne", 64)
    s.rod(q, q - p(0, 0.023), 0.184, "Ink", 64)
    for sign in (-1, 1):
        for j in range(2):
            trace(
                s,
                [
                    q + p(0.014 * sign, -0.028, -0.004 - 0.044 * j),
                    q + p(0.124 * sign, -0.028, 0.06 - 0.044 * j),
                ],
                0.009,
                "Silk",
            )
    s.box(p(-0.65, 0.839, 2.428), 1.124, 0.042, 0.012, "Silk")


def consoles(s):
    palette(s)
    lounge(s)
    entry(s)
    instruments(s)
    s.box(p(-3.48, 0, 1.492), 0.53, 1.76, 0.81, "Slate", r=0.11, bevel=0.06)
    s.box(p(-3.397, 0, 1.899), 0.532, 1.81, 0.06, "Carbon", r=0.11, bevel=0.022)
    s.box(p(-3.136, 0, 1.872), 0.012, 1.576, 0.004, "Cyan")
    for sign in (-1, 1):
        # Inboard throttle rails and guarded levers.
        s.box(p(-2.798, 0.076 * sign, 1.31), 0.83, 0.133, 0.294, "Slate", r=0.03, bevel=0.022)
        s.box(p(-2.774, 0.076 * sign, 1.459), 0.414, 0.052, 0.01, "Carbon", r=0.02)
        for j in range(10):
            s.box(p(-2.96 + 0.041 * j, 0.116 * sign, 1.462), 0.004, 0.012, 0.003, "Cyan")
        s.beam(
            p(-2.76, 0.076 * sign, 1.46),
            p(-2.831, 0.076 * sign, 1.61),
            0.032,
            0.036,
            "Titanium",
            0.004,
        )
        s.box(p(-2.831, 0.076 * sign, 1.621), 0.092, 0.127, 0.067, "Tyre", r=0.02, bevel=0.014)
        s.box(p(-2.787, 0.076 * sign, 1.628), 0.007, 0.106, 0.007, "Tangerine")
        for j in range(5):
            s.box(
                p(-2.52 + j * 0.041, 0.076 * sign, 1.463), 0.028, 0.067, 0.018, "Steel", bevel=0.006
            )
        for y in (0.76, 0.835):
            s.beam(p(-3.11, y * sign, 1.5), p(-2.12, y * sign, 1.48), 0.06, 0.105, "Carbon", 0.012)
        s.beam(p(-3.2, 0.789 * sign, 1.706), p(-1.48, 0.907 * sign, 1.706), 0.022, 0.007, "Cyan")
        s.box(p(-3.224, sign * 0.81, 1.63), 0.147, 0.151, 0.46, "Slate", r=0.045, bevel=0.026)
        for i in range(6):
            panel(s, -3.144, sign * 0.811, 1.648 + i * 0.026, 0.08, 0.012, 0.024, "Ink", 0.005)
    # Anti-glare cowl, slotted demister and combiner supports.
    for sign in (-1, 1):
        for j in range(13):
            y = (0.176 + j * 0.047) * sign
            s.box(p(-3.336, y, 1.932), 0.115, 0.027, 0.009, "Tyre", r=0.012, bevel=0.003)
        s.box(p(-3.225, sign * 0.388, 1.943), 0.145, 0.268, 0.031, "Steel", r=0.032, bevel=0.011)
        s.box(
            p(-3.225, sign * 0.388, 1.959),
            0.109,
            0.233,
            0.014,
            "Screen black",
            r=0.022,
            bevel=0.006,
        )
        s.box(p(-3.221, sign * 0.388, 1.968), 0.004, 0.149, 0.003, "Mint")
        for y in (0.072, 0.707):
            s.rod(p(-3.214, y * sign, 1.833), p(-3.256, y * sign, 1.944), 0.014, "Steel", 16)
    hood = []
    for x, w, z in [
        (-5.83, 0.444, 1.372),
        (-5.1, 0.664, 1.606),
        (-4.3, 0.871, 1.802),
        (-3.55, 0.91, 1.873),
    ]:
        hood.append(
            [p(x, w * (i - 12) / 12, z + 0.063 * (1 - ((i - 12) / 12) ** 2)) for i in range(25)]
        )
    ringskin(s.mesh("Slate"), hood, smooth=True, open_profile=True)
    # Roof console.
    s.box(p(-2.54, 0, 2.868), 0.86, 0.24, 0.135, "Slate", bevel=0.03, r=0.04)
    for i in range(8):
        for j in (-1, 1):
            s.box(p(-2.86 + i * 0.081, j * 0.047, 2.799), 0.06, 0.067, 0.012, "Steel", bevel=0.004)
            s.box(
                p(-2.85 + i * 0.081, j * 0.047, 2.79),
                0.027,
                0.007,
                0.006,
                "Cyan" if i % 3 else "Guide",
            )
    s.box(p(-2.98, 0, 1.326), 0.39, 1.63, 0.213, "Carbon", r=0.077, bevel=0.039)


def stick(s):
    s.disc(p(0, 0, 0.018), 0.076, 0.05, "Steel", 28)
    s.rod(p(0, 0, 0.022), p(0.021, 0, 0.149), 0.027, "Titanium", 18)
    s.beam(p(0.021, 0, 0.123), p(-0.025, 0.006, 0.275), 0.071, 0.058, "Carbon", 0.022)
    s.box(p(-0.024, 0.005, 0.268), 0.086, 0.092, 0.081, "Slate", r=0.028, bevel=0.02)
    s.disc(p(-0.021, 0.027, 0.311), 0.016, 0.014, "Tangerine", 14)
    s.disc(p(-0.021, -0.013, 0.314), 0.013, 0.022, "Steel", 14)
    s.box(p(0.02, 0.012, 0.254), 0.018, 0.044, 0.024, "Cyan", bevel=0.007)


def side_shell(s, sections, skin):
    # Curve the cabin windows with the pressure hull. A separate exterior glass
    # shell lets the interior camera see through these exact apertures.
    def at(x):
        i = next((k for k, q in enumerate(sections[1:]) if q[0] >= x), len(sections) - 2)
        a, b = sections[i : i + 2]
        t = (x - a[0]) / (b[0] - a[0])
        return (x, *(a[k] + t * (b[k] - a[k]) for k in range(1, 4)))

    for a, b, window in [
        (0.02, 0.23, False),
        (0.23, 1.15, True),
        (1.15, 1.51, False),
        (1.51, 2.43, True),
        (2.43, 2.65, False),
    ]:
        curve = [at(a), *[q for q in sections if a < q[0] < b], at(b)]
        if not window:
            skin(s, curve, "Ceramic", count=96)
            continue
        skin(s, curve, "Ceramic", 0.515, pi - 0.515, 32)
        skin(s, curve, "Ceramic", pi + 0.007, tau - 0.007, 48)
        for side in (-1, 1):
            low, high = (-0.007, 0.515) if side > 0 else (pi - 0.515, pi + 0.007)
            skin(s, curve, "Canopy", low, high, 14)
            loop = rounded(0.884, 0.56, 0.132, 6)
            for radius, material in ((0.043, "Steel"), (0.019, "Titanium")):
                edge = []
                for dx, dz in loop:
                    x, w, h, z = at((a + b) * 0.5 + dx)
                    a0 = 0.256 + dz / 1.2
                    edge.append(
                        p(
                            x,
                            side * (w * cos(a0) + (0.031 if radius < 0.02 else 0)),
                            z + h * sin(a0),
                        )
                    )
                trace(s, edge + edge[:1], radius, material)
