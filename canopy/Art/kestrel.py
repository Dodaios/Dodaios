"""Kestrel 06 tilt-jet and the rooftop interchange. Metres, nose towards -X."""

from math import cos, pi, sin, tau

import bpy
from campus_geom import UP, Studio, circle, p, ringskin, rounded


def finishes(s):
    s.finish("Ceramic", (0.85, 0.82, 0.77), "paint", 0.24, 0.26)
    s.finish("Mist", (0.52, 0.56, 0.58), "paint", 0.31, 0.3)
    s.finish("Tangerine", (0.98, 0.178, 0.018), "paint", 0.26, 0.32)
    s.finish("Titanium", (0.47, 0.50, 0.53), "metal", 0.29, 0.81)
    s.finish("Carbon", (0.023, 0.031, 0.044), "metal", 0.36, 0.55)
    s.finish("Tyre", (0.012, 0.016, 0.02), "rubber", 0.65)
    s.finish("Canopy", (0.012, 0.034, 0.064), "metal", 0.13, 0.55)
    s.finish("Hide", (0.48, 0.231, 0.086), "cloth")
    s.finish("Apron", (0.085, 0.119, 0.146), "stone", 0.67)
    s.finish("Platinum", (0.82, 0.91, 1), "glow", glow=3)
    s.finish("Guide", (1, 0.285, 0.032), "glow", glow=4)
    s.finish("Port", (1, 0.01, 0.004), "glow", glow=5)
    s.finish("Starboard", (0.006, 1, 0.41), "glow", glow=5)


def pivot(name, at, parent=None):
    item = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(item)
    item.parent = parent
    item.location = at
    item["cp_move"] = name
    return item


def batch(s, parent):
    old = set(bpy.context.scene.objects)
    s.emit()
    for obj in set(bpy.context.scene.objects) - old:
        obj.parent = parent


def lettering(word, at, size, mat, parent, angle=0):
    font = bpy.data.curves.new(word, "FONT")
    font.body = word
    font.align_x = "CENTER"
    font.align_y = "CENTER"
    font.size = size
    font.shear = 0.18
    font.materials.append(mat)
    obj = bpy.data.objects.new(word, font)
    bpy.context.collection.objects.link(obj)
    obj.parent = parent
    obj.location = at
    obj.rotation_euler.x = angle


def skin(s, stations, mat, low=0, high=tau, count=48):
    # Shell strips share boundary rings without internal end caps.
    rings = [
        [
            p(x, w * cos(a), z + h * sin(a))
            for a in (low + (high - low) * i / count for i in range(count + 1))
        ]
        for x, w, h, z in stations
    ]
    ringskin(s.mesh(mat), rings, smooth=True, reverse=True, open_profile=True)


def foil(s, stations, side):
    outline = [
        (0, 0),
        (0.05, -0.65),
        (0.21, -1),
        (0.58, -0.65),
        (1, 0),
        (0.62, 0.68),
        (0.29, 1.15),
        (0.07, 0.88),
    ]
    for i, (start, end) in enumerate(zip(stations, stations[1:], strict=False)):
        rings = [
            [p(x + u * length, side * y, z + v * height) for u, v in outline]
            for x, y, z, length, height in (start, end)
        ]
        ringskin(
            s.mesh("Tangerine" if i == len(stations) - 2 else "Ceramic"), rings, reverse=side < 0
        )


def cabin(s, root):
    nose = [
        (-6.48, 0.008, 0.01, 1.23),
        (-6.27, 0.28, 0.21, 1.25),
        (-5.83, 0.475, 0.39, 1.32),
        (-5.14, 0.706, 0.625, 1.46),
        (-4.3, 0.915, 0.885, 1.59),
        (-3.43, 1.055, 1.09, 1.7),
        (-2.72, 1.13, 1.19, 1.75),
        (-2.01, 1.16, 1.245, 1.77),
        (-1.32, 1.16, 1.25, 1.77),
    ]
    skin(s, nose[:3], "Ceramic")
    for i in range(2, len(nose) - 1):
        a, b = nose[i : i + 2]
        lo, hi = 0.12, pi - 0.12
        skin(s, [a, b], "Canopy" if i < 6 else "Ceramic", lo, hi, 32)
        skin(s, [a, b], "Ceramic", hi, tau + lo, 36)
    for angle in (pi / 2, 0.14, pi - 0.14):
        line = [p(x, w * cos(angle), z + h * sin(angle)) for x, w, h, z in nose[2:7]]
        for a, b in zip(line, line[1:], strict=False):
            s.rod(a, b, 0.027, "Titanium")
    tail = [
        (0.02, 1.16, 1.25, 1.77),
        (1.72, 1.16, 1.245, 1.77),
        (2.65, 1.111, 1.18, 1.78),
        (3.01, 1.04, 1.105, 1.8),
        (3.45, 0.935, 0.976, 1.84),
        (4.13, 0.718, 0.728, 1.93),
        (5.38, 0.42, 0.414, 2.1),
        (6.46, 0.18, 0.174, 2.29),
        (6.92, 0.012, 0.014, 2.36),
    ]
    skin(s, tail[:4], "Ceramic")
    skin(s, tail[3:5], "Tangerine")
    skin(s, tail[4:], "Ceramic")
    opening = [nose[-1], tail[0]]
    skin(s, opening, "Ceramic", pi + 0.88, tau + pi - 0.98, 54)
    for side in (-1, 1):
        foil(
            s,
            [
                (-3.24, 0.81, 1.46, 1.7, 0.18),
                (-3, 1.38, 1.5, 1.16, 0.124),
                (-2.83, 3.05, 1.69, 0.75, 0.095),
                (-2.81, 3.33, 1.72, 0.69, 0.08),
            ],
            side,
        )
        foil(
            s,
            [
                (0.22, 0.84, 1.34, 3.13, 0.265),
                (0.81, 1.52, 1.42, 2.33, 0.183),
                (1.8, 4.76, 1.74, 1.03, 0.095),
                (1.88, 5.22, 1.78, 0.93, 0.081),
            ],
            side,
        )
        foil(
            s,
            [
                (4.7, 0.2, 2.19, 1.69, 0.146),
                (6.52, 1.78, 3.82, 0.83, 0.079),
                (6.96, 2.12, 4.19, 0.47, 0.045),
            ],
            side,
        )
        for x in (0.69, 1.97):
            for depth, w, h, mat in [
                (1.164, 1.02, 0.68, "Titanium"),
                (1.178, 0.934, 0.602, "Carbon"),
                (1.19, 0.85, 0.53, "Canopy"),
            ]:
                profile = rounded(w, h, 0.18, 6)
                s.solid(
                    *[
                        [p(x + u, side * (d - 0.185 * v), 2.08 + v) for u, v in profile[::(-side)]]
                        for d in (depth - 0.24, depth)
                    ],
                    mat,
                )
        for x in (-2.35, 0.72, 1.97):
            y = side * 0.48
            m = "Hide" if x > 0 else "Carbon"
            s.box(p(x, y, 1.15), 0.75, 0.69, 0.22, m, r=0.11, bevel=0.047)
            s.box(p(x + 0.31, y, 1.61), 0.22, 0.71, 1.06, m, r=0.09, bevel=0.067)
            s.box(p(x + 0.27, y, 2.18), 0.27, 0.57, 0.29, m, r=0.11, bevel=0.061)
            for k in (-1, 1):
                s.box(p(x, y + k * 0.34, 1.38), 0.62, 0.066, 0.094, "Titanium", bevel=0.018)
    s.box(p(0, 0, 0.756), 5.86, 1.39, 0.085, "Carbon", r=0.17)
    for x in (-1.32, 0.02):
        pts = [
            p(x, 1.16 * cos(a), 1.77 + 1.25 * sin(a))
            for a in (pi - 0.98 + i * 1.86 / 18 for i in range(19))
        ]
        for a, b in zip(pts, pts[1:], strict=False):
            s.rod(a, b, 0.025, "Titanium")
    s.box(p(-0.65, -0.676, 2.78), 1.31, 0.065, 0.044, "Guide")
    s.box(p(-0.65, -0.696, 0.794), 1.31, 0.07, 0.026, "Guide")
    for x, y in [(-3.84, 0), (1.78, -1.04), (1.78, 1.04)]:
        s.rod(p(x, y * 0.7, 1.22), p(x, y, 0.23), 0.079, "Titanium")
        for r, d, m in [
            (0.229, 0.092, "Tyre"),
            (0.144, 0.102, "Titanium"),
            (0.085, 0.108, "Carbon"),
        ]:
            s.rod(p(x, y - d, 0.23), p(x, y + d, 0.23), r, m, 24)
    s.disc(p(-5.16, 0, 0.844), 0.105, 0.056, "Platinum")
    batch(s, root)
    door = pivot("Hatch", p(0, 0), root)
    skin(s, opening, "Ceramic", pi - 0.98, pi + 0.88, 20)
    s.box(p(-0.66, -1.16, 1.78), 1.24, 0.026, 0.32, "Ceramic", r=0.012)
    lettering("KESTREL 06", p(-0.65, -1.177, 1.78), 0.174, s.palette["Carbon"], door, pi / 2)
    batch(s, door)
    ramp = pivot("Ramp", p(-0.65, -0.72, 0.8), root)
    s.beam(p(0, 0, -0.045), p(0, -2.44, -0.827), 1.22, 0.082, "Titanium")
    for i in range(12):
        s.box(p(0, -0.12 - 0.2 * i, -0.039 - 0.064 * i), 1.1, 0.1, 0.036, "Carbon")
    for side in (-1, 1):
        s.rod(p(side * 0.59, 0, 0), p(side * 0.59, -2.44, -0.782), 0.023, "Guide")
    batch(s, ramp)


def nacelle(s, root, side, x, y, z, number):
    pod = pivot(f"Jet{number}", p(x, side * y, z), root)
    for a, b, r, t, m in [
        (-1.55, -1.472, 0.581, 0.636, "Titanium"),
        (-1.472, -1.21, 0.636, 0.657, "Titanium"),
        (-1.21, -1.076, 0.657, 0.66, "Tangerine"),
        (-1.076, -0.26, 0.66, 0.667, "Ceramic"),
        (-0.26, -0.23, 0.667, 0.667, "Titanium"),
        (-0.23, 0.83, 0.667, 0.601, "Ceramic"),
        (0.83, 0.94, 0.601, 0.583, "Titanium"),
        (0.94, 1.09, 0.583, 0.55, "Carbon"),
        (1.09, 1.65, 0.55, 0.412, "Titanium"),
        (1.65, 1.68, 0.412, 0.398, "Carbon"),
        (-1.47, -1.55, 0.477, 0.581, "Titanium"),
        (-1.24, -1.47, 0.461, 0.477, "Carbon"),
    ]:
        skin(s, [(a, r, r, 0), (b, t, t, 0)], m, count=32)
    s.rod(p(-1.268, 0), p(-1.24, 0), 0.49, "Tyre", 32)
    for i in range(16):
        a = tau * i / 16
        b = a + 0.26
        s.polygon(
            [
                p(-1.38, 0.082 * cos(a), 0.082 * sin(a)),
                p(-1.33, 0.46 * cos(b), 0.46 * sin(b)),
                p(-1.404, 0.46 * cos(b + 0.234), 0.46 * sin(b + 0.234)),
                p(-1.42, 0.09 * cos(a + 0.35), 0.09 * sin(a + 0.35)),
            ],
            "Titanium",
        )
        s.rod(
            p(1.08, 0.54 * cos(a), 0.54 * sin(a)),
            p(1.64, 0.405 * cos(a), 0.405 * sin(a)),
            0.019,
            "Carbon",
            6,
        )
    s.rod(p(-1.59, 0), p(-1.32, 0), 0.017, "Titanium", 24, 0.143)
    for j in (-1, 1):
        s.rod(p(0, j * 0.57), p(0, j * 0.714), 0.308, "Carbon", 24)
        s.rod(p(0, j * 0.708), p(0, j * 0.749), 0.216, "Titanium", 24)
        s.rod(p(0, j * 0.741), p(0, j * 0.767), 0.115, "Port" if side < 0 else "Starboard", 18)
    batch(s, pod)


def deck(s):
    s.disc(p(0, 0, -0.31), 8.36, 0.54, "Carbon", 96, 8.72)
    s.disc(p(0, 0, -0.064), 8.65, 0.128, "Apron", 96)
    s.box(p(0, -8.84, -0.275), 5.55, 4.03, 0.526, "Apron", r=0.57, bevel=0.064)
    for r, width, mat in [
        (8.41, 0.054, "Guide"),
        (7.41, 0.14, "Ceramic"),
        (7.14, 0.064, "Tangerine"),
    ]:
        s.band([p(x, y, 0.016) for x, y in circle(r, 128)], width, 0.014, mat, loop=True)
    for i in range(48):
        a = tau * i / 48
        pos = p(cos(a), sin(a))
        s.box(
            pos * 7.86 + UP * 0.019,
            0.38 if i % 3 == 0 else 0.18,
            0.109,
            0.012,
            "Platinum" if i % 3 == 0 else "Mist",
            yaw=a,
        )
    for sign in (-1, 1):
        s.box(p(1.29 * sign, 0, 0.007), 0.51, 4.63, 0.011, "Ceramic")
        for i in range(9):
            s.box(p(-0.65 + sign * 0.94, -3.39 - i * 0.49, 0.027), 0.072, 0.28, 0.012, "Tangerine")
        for y in (-2, 3):
            lower = p(sign * 3, y, -18.5)
            s.rod(lower, p(sign * 3, y, -0.55), 0.3, "Titanium", 16)
            s.rod(p(sign * 3, y, -5), p(sign * 6, y, -0.5), 0.18, "Carbon")
    s.box(p(0, 0, 0.007), 2.08, 0.53, 0.011, "Ceramic")
    lettering("06", p(4.79, 0, 0.029), 1.65, s.palette["Ceramic"], None)
    s.box(p(-0.65, -9.41, -9.28), 3.54, 2.55, 18.48, "Titanium", r=0.33, bevel=0.08)
    s.box(p(-0.65, -10.51, 1.48), 3.46, 0.35, 3.04, "Carbon", r=0.14, bevel=0.04)
    for sign in (-1, 1):
        s.box(p(-0.65 + sign * 1.49, -9.31, 1.48), 0.56, 2.45, 3.04, "Titanium", r=0.14, bevel=0.04)
    s.box(p(-0.65, -9.41, 2.97), 3.61, 2.61, 0.18, "Carbon", r=0.24)
    s.box(p(-0.65, -9.41, 0.006), 2.56, 2.48, 0.038, "Apron")
    batch(s, None)
    for sign in (-1, 1):
        gate = pivot("LiftLeft" if sign < 0 else "LiftRight", p(-0.65 + sign * 0.596, -8.19, 1.32))
        s.box(p(0, 0), 1.186, 0.088, 2.62, "Carbon", r=0.023)
        s.box(p(0, 0.045), 1.11, 0.018, 2.53, "Mist", r=0.007)
        s.box(p(-sign * 0.51, 0.056), 0.028, 0.012, 2.41, "Platinum")
        batch(s, gate)
    for sign in (-1, 1):
        s.box(p(-0.65 + sign * 1.22, -8.055, 1.34), 0.049, 0.04, 2.58, "Guide")
    s.box(p(-0.65, -8.13, 2.79), 2.55, 0.16, 0.37, "Carbon")
    lettering("C A M P U S", p(-0.65, -8.038, 2.794), 0.185, s.palette["Platinum"], None, pi / 2)
    s.box(p(-0.65, -8.055, 2.63), 2.47, 0.04, 0.055, "Guide")
    s.box(p(-0.65, -8.2, 3.03), 3.97, 1.65, 0.155, "Ceramic", r=0.29, bevel=0.037)
    batch(s, None)


def build():
    s = Studio()
    finishes(s)
    deck(s)
    root = pivot("Kestrel", p(0, 0, 0.028))
    cabin(s, root)
    for i, side in enumerate((-1, 1)):
        nacelle(s, root, side, -2.57, 3.64, 1.748, i)
        nacelle(s, root, side, 2.36, 5.57, 1.788, i + 2)
