"""Solid, interchangeable 3D badges. All silhouettes are built from curves and solids."""

from math import cos, sin, pi, sqrt
from mathutils import Vector
from mathutils.geometry import tessellate_polygon

from robots_mesh import Parts, joint, curve, material, Y, Z


def ccw(points):
    vs = list(map(Vector, points))
    if sum(vs[i - 1].cross(pt) for i, pt in enumerate(vs)) < 0:
        vs.reverse()
    return vs


def inset(path, dist):
    """Parallel offset of a closed counterclockwise contour."""
    for i, v in enumerate(path):
        a = (v - path[i - 1]).normalized()
        b = (path[(i + 1) % len(path)] - v).normalized()
        yield v + Vector((-a.y - b.y, a.x + b.x)) * (dist / max(0.15, 1 + a.dot(b)))


def lift(path, y):
    return [Vector((x, y, z)) for x, z in path]


def slab(p, mat, path, *, depth=118, bevel=5, y=0, inlays=(), side=None):
    """Filleted solid with a front and back recess cut into the planar faces.

    Inlays consist of planar paths, bevel material, well material and luminous
    floor material. The openings share cap vertices with the surrounding plate.
    """
    path = ccw(path)
    h, f = depth / 2, bevel
    profiles = (
        (h, f),
        (h - 0.29 * f, 0.29 * f),
        (h - f, 0),
        (f - h, 0),
        (0.29 * f - h, 0.29 * f),
        (-h, f),
    )
    rings = [p.add(lift(inset(path, d), y + dy)) for dy, d in profiles]
    for i in range(1, len(rings)):
        p.bridge(side if side and i == 3 else mat, rings[i - 1], rings[i])

    for sign, border in ((1, rings[0]), (-1, rings[-1])):
        contours = [list(inset(path, f))]
        indices = border[:]
        for points, rim, well, floor in inlays:
            edge = ccw([(-sign * pt[0], pt[1]) for pt in points])
            contours.append(edge[::-1])
            lip = p.add(lift(edge, y + sign * h))
            indices.extend(lip[::-1])
            for d, amount, finish in (
                (1.3, 1.3, rim),
                (5.8, 1.3, well),
                (6.6, 2.0, well),
            ):
                ring = p.add(lift(inset(edge, amount), y + sign * (h - d)))
                p.bridge(
                    finish, lip if sign == -1 else ring, ring if sign == -1 else lip
                )
                lip = ring
            p.face(floor, lip if sign == -1 else lip[::-1], False)
        path2 = sum(contours, [])
        for i, j, k in tessellate_polygon(contours):
            if (path2[j] - path2[i]).cross(path2[k] - path2[i]) * sign > 0:
                j, k = k, j
            p.face(mat, (indices[i], indices[j], indices[k]), False)


def cloud(p):
    lilac = material(
        "Lilac glass enamel", (0.378, 0.274, 0.665), 0.265, 0.17, coat=0.43
    )
    rim = material("Violet chamfer", (0.243, 0.153, 0.465), 0.19, 0.23, coat=0.31)
    well = material("Lavender recess", (0.117, 0.067, 0.224), 0.37, 0.1)
    white = material(
        "Porcelain terminal", (0.914, 0.946, 1.0), 0.25, 0.085, "glow", 0.82
    )
    contour = []
    for a, b, c, d, length in (
        ((-139, 5), (-198, 5), (-243, 50), (-243, 109), 12),
        ((-243, 109), (-243, 171), (-193, 221), (-131, 215), 12),
        ((-131, 215), (-113, 281), (-64, 319), (1, 319), 13),
        ((1, 319), (67, 319), (119, 278), (131, 214), 13),
        ((131, 214), (191, 220), (243, 173), (243, 110), 12),
        ((243, 110), (243, 51), (196, 5), (136, 5), 12),
    ):
        contour.extend(curve(a, b, c, d, length)[:-1])
    contour.append((136, 5))
    chevron = (
        (-83, 90),
        (-83, 115),
        (-15, 153),
        (-83, 192),
        (-83, 217),
        (13, 162),
        (13, 144),
    )
    line = ((15, 87), (106, 87), (106, 109), (15, 109))
    slab(
        p,
        lilac,
        contour,
        depth=152,
        bevel=8.5,
        inlays=[(glyph, rim, well, white) for glyph in (chevron, line)],
    )


def rays(p):
    tangerine = material(
        "Burnt tangerine", (0.95, 0.161, 0.018), 0.229, 0.12, coat=0.49
    )
    mandarin = material("Tangerine edge", (0.852, 0.106, 0.012), 0.259, 0.15, coat=0.36)
    points = []
    for i in range(8):
        t = i * pi / 4 + 0.27
        for x, z in ((69, -28.58), (210, -35), (210, 35)):
            points.append((x * cos(t) - z * sin(t), 212 + x * sin(t) + z * cos(t)))
    slab(p, tangerine, points, depth=105, bevel=4.8, side=mandarin)


def knot(p):
    ivory = material("Bone white silk", (0.893, 0.881, 0.842), 0.209, 0.134, coat=0.36)
    # Two linked tri-lobed curves. Each returns to its first crossing after
    # three 120-degree rotations, with alternating radial offsets at crossings.
    a, h = 57.0, 83.0
    b = a / sqrt(3)
    r = (2 * a + (h + b) * sqrt(3)) / 3
    segment = []
    for j in range(10):
        t = j / 10
        segment.append((-a, -b + 2 * b * t, 27.5 * cos(pi * t)))
    for j in range(8):
        t = j / 8
        segment.append((-a, b + (h - b) * t, -27.5 * cos(pi * t)))
    for j in range(56):
        t = pi - j * 4 * pi / (3 * 56)
        segment.append(
            (-a + r * (1 + cos(t)), h + r * sin(t), 27.5 * cos(3 * pi * j / 56))
        )
    ex, ez = -a + 1.5 * r, h - r * sqrt(3) * 0.5
    for j in range(8):
        t = j / 8
        segment.append((ex + (a - ex) * t, ez + (-b - ez) * t, -27.5 * cos(pi * t)))
    for start in range(2):
        rail = []
        for i in range(start, 6, 2):
            t = i * pi / 3
            rail.extend(
                (x * cos(t) - z * sin(t), y, 208 + x * sin(t) + z * cos(t))
                for x, z, y in segment
            )
        p.tube(ivory, rail, (12, 13.25), side=Y, power=0.51, n=10, closed=True)


def nova(p):
    blue = material("Cobalt glaze", (0.032, 0.173, 0.784), 0.182, 0.281, coat=0.62)
    blue2 = material("Azure facets", (0.064, 0.278, 0.982), 0.215, 0.265, coat=0.53)
    blue3 = material(
        "Ultramarine bevel", (0.019, 0.064, 0.392), 0.199, 0.305, coat=0.55
    )
    r = 214
    # Concave satin quadrants meet along crisp ridges at both apices.
    profile = curve((r, 0), (89, 29), (29, 89), (0, r), 12)[:-1]
    frame = [
        Vector((x * cos(t) - z * sin(t), 0, x * sin(t) + z * cos(t)))
        for t in (i * pi / 2 for i in range(4))
        for x, z in profile
    ]
    o = Z * 211
    rings = [
        p.add(o + v * s + Y * y for v in frame)
        for s, y in ((0.987, 8), (1, 0), (0.987, -8))
    ]
    p.bridge(blue3, rings[0], rings[1])
    p.bridge(blue2, rings[1], rings[2])
    for sign, ring in ((1, rings[0]), (-1, rings[2])):
        tip = p.add([o + Y * (94 * sign)])[0]
        for i in range(len(ring)):
            pt = (ring[i - 1], ring[i], tip)
            p.face(
                blue if (i - 1) // 12 % 2 else blue2,
                pt if sign == -1 else pt[::-1],
                False,
            )


def sprout(p):
    green = material("Malachite", (0.018, 0.432, 0.317), 0.19, 0.225, coat=0.57)
    light = material("Jade", (0.103, 0.755, 0.558), 0.23, 0.241, coat=0.37)
    for sign in (-1, 1):
        outline = curve((0, 94), (12, 208), (96, 263), (186, 273), 16)[:-1]
        outline += curve((186, 273), (176, 119), (122, 85), (0, 94), 16)[:-1]
        slab(
            p,
            light if sign == 1 else green,
            [(sign * x + sign * 7, z) for x, z in outline],
            depth=98,
            bevel=6,
        )
    p.spin(
        green, (0, 0, 0), ((4, 33), (9, 41), (32, 41), (77, 29), (137, 16), (259, 14))
    )
    p.ball(light, (0, 0, 295), (60, 59, 60), n=24, rows=12)


def heads(parent):
    from robots_badges import BADGES

    for name, sculpt in (
        ("codex-cli", cloud),
        ("claude-cli", rays),
        ("agy-cli", nova),
        ("api", knot),
        ("generic", sprout),
        *BADGES,
    ):
        p = Parts(joint(name, parent, (0, 0, 0), head=True))
        sculpt(p)
        p.emit()
