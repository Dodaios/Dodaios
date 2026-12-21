"""Kestrel 06 tilt-jet and the rooftop interchange. Metres, nose towards -X."""

from math import cos, pi, sin, tau

import bpy
import kestrel_interior
from campus_geom import UP, Studio, circle, p, ringskin


def finishes(s):
    s.finish("Ceramic", (0.76, 0.755, 0.715), "paint", 0.168, 0.235)
    s.finish("Mist", (0.52, 0.56, 0.58), "paint", 0.31, 0.3)
    s.finish("Tangerine", (0.98, 0.178, 0.018), "paint", 0.154, 0.39)
    s.finish("Titanium", (0.47, 0.50, 0.53), "metal", 0.145, 0.89)
    s.finish("Carbon", (0.023, 0.031, 0.044), "metal", 0.36, 0.55)
    s.finish("Tyre", (0.012, 0.016, 0.02), "rubber", 0.65)
    s.finish("Canopy", (0.012, 0.034, 0.064), "metal", 0.073, 0.72)
    s.finish("Steel", (0.187, 0.202, 0.215), "metal", 0.214, 0.87)
    s.finish("Vanadium", (0.29, 0.267, 0.25), "metal", 0.198, 0.91)
    s.finish("Seal", (0.009, 0.013, 0.017), "rubber", 0.55)
    s.finish("Joint", (0.126, 0.138, 0.146), "metal", 0.32, 0.62)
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


def registration(s, stations):
    # Project each glyph onto the curved nose in local metres before batching.
    font = bpy.data.curves.new("Registration", "FONT")
    font.body = "06"
    font.align_x = "CENTER"
    font.align_y = "CENTER"
    font.size = 0.253
    font.shear = 0.18
    label = bpy.data.objects.new("Registration", font)
    bpy.context.collection.objects.link(label)
    bpy.context.view_layer.update()
    mesh = label.to_mesh()
    verts, faces, _ = s.mesh("Carbon")
    first = len(verts)
    for vertex in mesh.vertices:
        x = vertex.co.x - 3.82
        z = vertex.co.y + 1.605
        i = next(i for i, st in enumerate(stations) if st[0] > x)
        a, b = stations[i - 1 : i + 1]
        t = (x - a[0]) / (b[0] - a[0])
        w, h, c = (a[k] + t * (b[k] - a[k]) for k in (1, 2, 3))
        verts.append((x, -w * (1 - ((z - c) / h) ** 2) ** 0.5 - 0.004, z))
    faces.extend(tuple(first + i for i in poly.vertices) for poly in mesh.polygons)
    label.to_mesh_clear()
    bpy.data.objects.remove(label, do_unlink=True)
    bpy.data.curves.remove(font)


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


def foil(s, stations, side, *, hub=None, fin=False):
    # Cosine spacing keeps a rolled leading edge and a sharp trailing edge.
    coords = [0.5 - 0.5 * cos(pi * i / 40) for i in range(41)]

    def section(t):
        return 10 * (0.2969 * t**0.5 - 0.126 * t - 0.3516 * t * t + 0.2843 * t**3 - 0.1036 * t**4)

    outline = [(u, -0.83 * section(u)) for u in coords] + [
        (u, 1.08 * section(u)) for u in coords[-2:0:-1]
    ]

    def pt(st, u, v):
        x, y, z, chord, h = st
        return p(x + u * chord, side * y, z + v * h)

    rings = [[pt(st, u, v) for u, v in outline] for st in stations]
    # Open span at the inboard end: it terminates inside the fairing.
    n = len(outline)
    for i, (a, b) in enumerate(zip(rings, rings[1:], strict=False)):
        finish = "Tangerine" if fin and i == len(rings) - 2 else "Ceramic"
        ringskin(
            s.mesh(finish),
            [a + [a[0]], b + [b[0]]],
            smooth=True,
            reverse=side < 0,
            open_profile=True,
        )
        for u in (0.067, 0.785):
            start, end = [pt(st, u, section(u) * 1.08) for st in stations[i : i + 2]]
            s.rod(start, end, 0.005, "Joint", 6)
    if hub is None:
        s.polygon(rings[-1][::-side], "Tangerine")
    else:
        # Loft directly from the final airfoil, matching its spanwise tangent
        # at the root and the axial tangent at the circular bearing.
        reach = abs(hub.y) - 0.84 - stations[-1][1]
        span = stations[-1][1] - stations[-2][1]
        rim = []
        for i in range(n):
            angle = pi + tau * i / n
            rim.append(hub + p(0.289 * cos(angle), -side * 0.84, 0.289 * sin(angle)))
        loft = []
        for j in range(21):
            t = j / 20
            strip = []
            for a, b, c in zip(rings[-2], rings[-1], rim, strict=True):
                tangent = (b - a) * (reach / span)
                end = p(0, side * reach, 0)
                strip.append(
                    b
                    + (c - b) * (t * t * (3 - 2 * t))
                    + t * (1 - t) * ((1 - t) * tangent - t * end)
                )
            loft.append(strip)
        ringskin(s.mesh("Ceramic"), loft, smooth=True, reverse=side < 0)
        for i in range(4, n, 8):
            pos = loft[-2][i]
            normal = pos - hub
            normal.y = 0
            normal.normalize()
            s.rod(pos - normal * 0.006, pos + normal * 0.002, 0.007, "Titanium", 10)
        for i in (n // 2 + 6, n - 7):
            seam = [row[i] for row in loft]
            for a, b in zip(seam, seam[1:], strict=False):
                s.rod(a, b, 0.003, "Joint", 6)
    for st in stations[1:-1]:
        pts = [pt(st, u, v) for u, v in outline[n // 2 :]]
        for a, b in zip(pts, pts[1:], strict=False):
            s.rod(a, b, 0.004, "Joint", 6)
        for u in (0.12, 0.21, 0.30, 0.39, 0.48, 0.57, 0.66, 0.75):
            q = pt(st, u, 1.08 * section(u))
            s.disc(q + p(0, side * 0.038), 0.009, 0.022, "Titanium", 8)


def wings(s, side):
    for x, y, z, chord, root in [
        (
            -2.57,
            3.64,
            1.748,
            0.54,
            [(-3.24, 0.81, 1.46, 1.7, 0.18), (-3.02, 1.36, 1.51, 1.13, 0.124)],
        ),
        (
            2.36,
            5.57,
            1.788,
            0.55,
            [
                (1.56, 0.81, 1.36, 2.14, 0.239),
                (1.59, 1.55, 1.44, 1.71, 0.178),
                (1.81, 3.55, 1.67, 1.09, 0.113),
            ],
        ),
    ]:
        tip = y - 1.59
        foil(
            s,
            root
            + [
                (x - 0.72 * chord, tip - 0.23, z - 0.059, chord * 1.39, 0.123),
                (x - 0.67 * chord, tip, z - 0.044, chord * 1.30, 0.115),
            ],
            side,
            hub=p(x, side * y, z),
        )
        mount(s, p(x, side * y, z), side)
    foil(
        s,
        [
            (4.7, 0.2, 2.19, 1.69, 0.146),
            (5.07, 0.54, 2.57, 1.37, 0.112),
            (6.52, 1.78, 3.82, 0.83, 0.079),
            (6.96, 2.12, 4.19, 0.47, 0.045),
        ],
        side,
        fin=True,
    )


def fair(points):
    """Cubic sections with horizontal tangents at constant-width cabin joins."""
    result = []
    for i, (a, b) in enumerate(zip(points, points[1:], strict=False)):
        start = points[max(0, i - 1)]
        end = points[min(len(points) - 1, i + 2)]
        for j in range(5):
            u = j / 5
            values = [a[0] + u * (b[0] - a[0])]
            for k in (1, 2, 3):
                d = b[k] - a[k]
                left = (b[k] - start[k]) / (b[0] - start[0]) * (b[0] - a[0])
                right = (end[k] - a[k]) / (end[0] - a[0]) * (b[0] - a[0])
                if i and start[k] == a[k]:
                    left = 0
                if i + 2 < len(points) and end[k] == b[k]:
                    right = 0
                values.append(
                    a[k] + u * u * (3 - 2 * u) * d + u * (1 - u) * ((1 - u) * left - u * right)
                )
            result.append(tuple(values))
    return result + [points[-1]]


def ring(s, st, lo, hi, radius, m):
    x, w, h, z = st
    rings = []
    for i in range(81):
        a = lo + (hi - lo) * i / 80
        center = p(x, w * cos(a), z + h * sin(a))
        normal = p(0, h * cos(a), w * sin(a)).normalized()
        rings.append([center + p(u, 0) + v * normal for u, v in circle(radius, 8)])
    ringskin(s.mesh(m), rings, smooth=True)


def nose_shell(s, stations):
    sections = fair(stations)
    registration(s, sections)
    skin(s, sections[:11], "Ceramic", count=80)
    for low, high, material in [(0.15, pi - 0.15, "Canopy"), (pi - 0.15, tau + 0.15, "Ceramic")]:
        skin(s, sections[10:31], material, low, high, 48)
    skin(s, sections[30:], "Ceramic", count=80)
    for angle in (pi / 2, 0.15, pi - 0.15):
        line = [p(x, w * cos(angle), z + h * sin(angle)) for x, w, h, z in sections[10:31]]
        for a, b in zip(line, line[1:], strict=False):
            s.rod(a, b, 0.026, "Steel", 10)
    for i in (10, 21, 30):
        ring(s, sections[i], 0.15, pi - 0.15, 0.021, "Steel")
    for i in (6, 21, 30):
        ring(s, sections[i], pi - 0.15, tau + 0.15, 0.006, "Joint")
    for side in (-1, 1):
        for x, w, h, z in sections[11:31]:
            a = 0.102
            q = p(x, side * w * cos(a), z + h * sin(a))
            s.rod(q - p(0, side * 0.012), q + p(0, side * 0.004), 0.010, "Titanium", 8)


def hatch(s, opening, root):
    door = pivot("Hatch", p(0, 0), root)
    for offset, mat in [(0, "Seal"), (0.016, "Ceramic")]:
        skin(
            s,
            [(x, w + offset, h + offset, z) for x, w, h, z in opening],
            mat,
            pi - 0.98,
            pi + 0.88,
            48,
        )
    for x in (-1.30, 0):
        ring(s, (x, 1.179, 1.269, 1.77), pi - 0.98, pi + 0.88, 0.016, "Titanium")
        for i in range(11):
            a = pi - 0.9 + i * 0.17
            q = p(x + (0.045 if x < -0.5 else -0.045), 1.177 * cos(a), 1.266 * sin(a) + 1.77)
            s.rod(q, q + p(0, cos(a), sin(a)) * 0.006, 0.012, "Steel", 8)
    for a in (pi - 0.96, pi + 0.86):
        point = p(0, 1.176 * cos(a), 1.77 + 1.266 * sin(a))
        s.rod(point - p(1.31, 0), point, 0.015, "Titanium")
    s.box(p(-0.86, -1.147, 1.467), 0.286, 0.035, 0.109, "Steel", r=0.015, bevel=0.012)
    s.box(p(-0.86, -1.17, 1.473), 0.219, 0.018, 0.046, "Titanium", r=0.008, bevel=0.008)
    lettering("KESTREL 06", p(-0.65, -1.182, 1.79), 0.178, s.palette["Carbon"], door, pi / 2)
    batch(s, door)


def gear(s, x, y):
    # Axles, forked oleo and radiused rubber shoulders.
    axle = p(x, y, 0.228)
    start = p(x + 0.14, y * 0.69, 1.18)
    s.rod(start, axle, 0.047, "Titanium", 16)
    s.rod(start, start.lerp(axle, 0.59), 0.078, "Steel", 20)
    s.rod(start.lerp(axle, 0.54), start.lerp(axle, 0.63), 0.092, "Titanium", 20)
    rings = [
        [axle + p(r * cos(a), offset, r * sin(a)) for a in (i * tau / 40 for i in range(40))]
        for offset, r in [
            (-0.096, 0.125),
            (-0.097, 0.164),
            (-0.084, 0.204),
            (-0.057, 0.225),
            (-0.029, 0.23),
            (0.029, 0.23),
            (0.057, 0.225),
            (0.084, 0.204),
            (0.097, 0.164),
            (0.096, 0.125),
        ]
    ]
    ringskin(s.mesh("Tyre"), rings, smooth=True, loop=True)
    for sign in (-1, 1):
        axis = p(0, sign)
        s.rod(axle, axle + axis * 0.099, 0.136, "Titanium", 32)
        s.rod(axle + axis * 0.099, axle + axis * 0.103, 0.104, "Carbon", 32)
        s.rod(axle + axis * 0.103, axle + axis * 0.121, 0.054, "Titanium", 20)
        s.rod(axle + axis * 0.119, start.lerp(axle, 0.78), 0.029, "Steel", 12)
        for i in range(8):
            a = tau * i / 8
            offset = p(0.076 * cos(a), 0, 0.076 * sin(a))
            s.rod(axle + offset + axis * 0.101, axle + offset + axis * 0.11, 0.013, "Titanium", 6)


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
    nose_shell(s, nose)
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
    aft = fair(tail)
    kestrel_interior.side_shell(s, aft[:11], skin)
    skin(s, aft[10:16], "Ceramic", count=80)
    skin(s, aft[15:21], "Tangerine", count=80)
    skin(s, aft[20:], "Ceramic", count=80)
    for i in (6, 12, 15, 20, 25, 30):
        ring(s, aft[i], 0, tau, 0.007, "Joint")
    opening = [nose[-1], tail[0]]
    skin(s, opening, "Ceramic", pi + 0.88, tau + pi - 0.98, 54)
    for side in (-1, 1):
        wings(s, side)
        for x in (-2.35, 0.72, 1.97):
            y = side * 0.48
            m = "Hide" if x > 0 else "Carbon"
            s.box(p(x, y, 1.15), 0.75, 0.69, 0.22, m, r=0.11, bevel=0.047)
            s.box(p(x + 0.31, y, 1.61), 0.22, 0.71, 1.06, m, r=0.09, bevel=0.067)
            s.box(p(x + 0.27, y, 2.18), 0.27, 0.57, 0.29, m, r=0.11, bevel=0.061)
            for k in (-1, 1):
                s.box(p(x, y + k * 0.34, 1.38), 0.62, 0.066, 0.094, "Titanium", bevel=0.018)
    s.box(p(0, 0, 0.756), 5.66, 1.43, 0.085, "Carbon", r=0.17)
    for x in (0.12, 1.37, 2.61):
        ring(s, (x, 1.052, 1.13, 1.77), 0.08, pi - 0.08, 0.032, "Steel")
    for side in (-1, 1):
        s.box(p(1.33, side * 0.56, 2.69), 2.42, 0.046, 0.048, "Guide", bevel=0.012)
        for x in (0.12, 1.37, 2.45):
            s.box(p(x, side * 0.7, 1.11), 0.19, 0.084, 0.056, "Guide", bevel=0.009)
    for side in (-1, 1):
        s.box(p(-1.21, side * 0.857, 1.716), 0.086, 0.16, 1.53, "Steel", r=0.032, bevel=0.024)
    kestrel_interior.consoles(s)
    s.rod(p(0.02, -0.642, 2.812), p(1.48, -0.642, 2.812), 0.035, "Steel", 24)
    for x in (-1.32, 0.02):
        ring(s, (x, 1.16, 1.25, 1.77), pi - 0.98, pi + 0.88, 0.025, "Steel")
    s.box(p(-0.65, -0.676, 2.78), 1.31, 0.065, 0.044, "Guide")
    s.box(p(-0.65, -0.696, 0.794), 1.31, 0.07, 0.026, "Guide")
    for x, y in [(-3.84, 0), (1.78, -1.04), (1.78, 1.04)]:
        gear(s, x, y)
    for sign in (-1, 1):
        q = p(-5.08, sign * 0.205, 0.845)
        s.disc(q, 0.103, 0.057, "Steel", 32)
        s.disc(q - UP * 0.033, 0.078, 0.016, "Platinum", 32)
        for i in range(6):
            a = 0.57
            x = 2.05 + 0.075 * i
            w = 1.15 - (x - 2.05) * 0.061
            q = p(x, sign * w * cos(a), 1.77 + 1.215 * sin(a))
            s.beam(
                q - p(0.026, -sign * 0.04, 0.073),
                q + p(0.026, -sign * 0.04, 0.073),
                0.034,
                0.036,
                "Carbon",
                bevel=0.009,
            )
    batch(s, root)
    visor = pivot("Visor", p(0, 0), root)
    for obj in list(root.children):
        if obj.type == "MESH" and obj.data.materials[0] == s.palette["Canopy"]:
            obj.parent = visor
    stick = pivot("Stick", p(-2.772, -0.803, 1.535), root)
    kestrel_interior.stick(s)
    batch(s, stick)
    hatch(s, opening, root)
    ramp = pivot("Ramp", p(-0.65, -0.72, 0.8), root)
    s.beam(p(0, 0, -0.045), p(0, -2.44, -0.827), 1.22, 0.082, "Titanium")
    for i in range(12):
        s.box(p(0, -0.12 - 0.2 * i, -0.039 - 0.064 * i), 1.1, 0.1, 0.036, "Carbon")
    for side in (-1, 1):
        s.rod(p(side * 0.59, 0, 0), p(side * 0.59, -2.44, -0.782), 0.023, "Guide")
    batch(s, ramp)


def mount(s, center, side):
    # The fixed wing stops behind the bearing. Only the axle spans the rotor gap.
    axis = p(0, -side)
    for a, b, r, t, m in [
        (0.70, 0.88, 0.205, 0.205, "Steel"),
        (0.78, 0.802, 0.275, 0.293, "Titanium"),
        (0.802, 0.826, 0.293, 0.293, "Seal"),
        (0.826, 0.842, 0.293, 0.289, "Titanium"),
    ]:
        s.rod(center + axis * a, center + axis * b, r, m, 80, t)


def spindle(s, profile, mat, n=80):
    skin(s, [(x, r, r, 0) for x, r in profile], mat, count=n)


def turbine(s, pod):
    fan = pivot("Fan", p(0, 0), pod)
    for i in range(22):
        blade = []
        for j in range(9):
            u = j / 8
            radius = 0.107 + 0.37 * u
            angle = tau * i / 22 + 0.12 * u + 0.17 * u * u
            blade.append(
                [
                    p(
                        -1.36 + v * (0.064 + 0.052 * u) + 0.03 * u * u - 0.016 * sin(pi * v),
                        radius * cos(angle + v * 0.268),
                        radius * sin(angle + v * 0.268),
                    )
                    for v in (0, 0.16, 0.4, 0.7, 1)
                ]
            )
        ringskin(s.mesh("Vanadium"), blade, smooth=True, open_profile=True)
        for a, b in zip(blade, blade[1:], strict=False):
            s.rod(a[0], b[0], 0.0032, "Titanium", 5)
    spindle(
        s,
        [
            (-1.555, 0.003),
            (-1.54, 0.038),
            (-1.491, 0.073),
            (-1.423, 0.104),
            (-1.36, 0.119),
            (-1.28, 0.122),
        ],
        "Titanium",
        48,
    )
    spindle(s, [(-1.388, 0.115), (-1.377, 0.119)], "Steel", 48)
    batch(s, fan)


def nacelle(s, root, side, x, y, z, number):
    pod = pivot(f"Jet{number}", p(x, side * y, z), root)
    # Continuous rolled inlet, recessed compressor and a double-wall exhaust.
    spindle(s, [(-1.261, 0.492), (-1.432, 0.495), (-1.49, 0.506)], "Carbon")
    spindle(
        s,
        [
            (-1.49, 0.506),
            (-1.534, 0.525),
            (-1.556, 0.552),
            (-1.559, 0.575),
            (-1.543, 0.603),
            (-1.485, 0.628),
            (-1.364, 0.647),
            (-1.246, 0.654),
        ],
        "Titanium",
    )
    spindle(s, [(-1.246, 0.654), (-1.232, 0.654)], "Seal")
    spindle(s, [(-1.232, 0.654), (-1.108, 0.659)], "Tangerine")
    spindle(s, [(-1.108, 0.659), (-0.83, 0.665), (-0.28, 0.668)], "Ceramic")
    spindle(s, [(-0.28, 0.668), (-0.268, 0.668)], "Joint")
    spindle(s, [(-0.268, 0.668), (0.16, 0.664), (0.53, 0.639), (0.839, 0.591)], "Ceramic")
    spindle(s, [(0.839, 0.591), (0.862, 0.586)], "Seal")
    spindle(s, [(0.862, 0.586), (0.929, 0.568)], "Titanium")
    spindle(
        s,
        [
            (0.929, 0.568),
            (0.951, 0.539),
            (1.2, 0.497),
            (1.604, 0.39),
            (1.612, 0.363),
            (1.11, 0.283),
        ],
        "Carbon",
    )
    spindle(s, [(1.295, 0.284), (1.58, 0.346), (1.60, 0.32), (1.29, 0.21)], "Steel")
    s.rod(p(1.1, 0), p(1.57, 0), 0.24, "Vanadium", 40, 0.045)
    s.rod(p(-1.223, 0), p(-1.204, 0), 0.498, "Tyre", 64)
    for i in range(24):
        angle = tau * i / 24
        rings = [
            [
                p(px, rad * cos(angle + a), rad * sin(angle + a))
                for a in (0, 0.02, 0.12, 0.224, 0.244)
            ]
            for px, rad in [
                (1.025, 0.535),
                (1.106, 0.544),
                (1.51, 0.449),
                (1.626, 0.408),
                (1.615, 0.383),
            ]
        ]
        ringskin(
            s.mesh("Steel" if i % 2 else "Vanadium"),
            rings,
            smooth=True,
            reverse=True,
            open_profile=True,
        )
        direction = p(0, cos(angle), sin(angle))
        for px, rad in [(-1.064, 0.66), (-0.313, 0.668), (0.798, 0.601)]:
            center = p(px, 0) + direction * rad
            s.rod(center - direction * 0.006, center + direction * 0.002, 0.011, "Steel", 8)
        if i % 6 == 0:
            for a, b, ra, rb in [
                (-1.1, -0.28, 0.66, 0.668),
                (-0.268, 0.16, 0.668, 0.665),
                (0.16, 0.53, 0.665, 0.64),
                (0.53, 0.839, 0.64, 0.592),
            ]:
                s.rod(p(a, 0) + direction * ra, p(b, 0) + direction * rb, 0.0038, "Joint", 6)
    # Inboard pivot and outboard navigation lens have distinct clearances.
    axis = p(0, side)
    s.rod(-axis * 0.57, -axis * 0.735, 0.308, "Carbon", 64, 0.285)
    s.rod(-axis * 0.734, -axis * 0.762, 0.284, "Titanium", 64, 0.278)
    for a, b, r, t, m in [
        (0.57, 0.685, 0.297, 0.287, "Steel"),
        (0.685, 0.702, 0.287, 0.266, "Titanium"),
        (0.702, 0.712, 0.264, 0.216, "Carbon"),
        (0.712, 0.727, 0.203, 0.182, "Steel"),
        (0.727, 0.731, 0.164, 0.152, "Seal"),
        (0.731, 0.75, 0.106, 0.09, "Port" if side < 0 else "Starboard"),
    ]:
        s.rod(axis * a, axis * b, r, m, 56, t)
    for i in range(10):
        a = tau * i / 10
        q = p(0.239 * cos(a), 0, 0.239 * sin(a))
        s.rod(q + axis * 0.699, q + axis * 0.714, 0.013, "Titanium", 6)
    batch(s, pod)
    turbine(s, pod)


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
    s.group = "Airframe"
    cabin(s, root)
    for i, side in enumerate((-1, 1)):
        nacelle(s, root, side, -2.57, 3.64, 1.748, i)
        nacelle(s, root, side, 2.36, 5.57, 1.788, i + 2)
