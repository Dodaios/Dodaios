"""Apex, a single-seater. Metres, X lateral, Y aft, Z up."""

import bpy
import bmesh
import numpy as np
import math
from math import sin, cos, pi, tau
from mathutils import Vector

sc = bpy.context.scene
sc.unit_settings.system = "METRIC"
sc.unit_settings.scale_length = 1.0


def new_collection(name):
    c = bpy.data.collections.new(name)
    sc.collection.children.link(c)
    return c


col = new_collection("01 • Painted shell")


def lin(u):
    return u / 12.92 if u < 0.04045 else ((u + 0.055) / 1.055) ** 2.4


def color(hexcode):
    return tuple(lin(int(hexcode[i : i + 2], 16) / 255) for i in [0, 2, 4]) + (1.0,)


def mat(name, hx, rough, metal=0, coat=0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    p = m.node_tree.nodes.get("Principled BSDF")
    m.diffuse_color = color(hx)
    m.metallic = metal
    m.roughness = rough
    m["cp_kind"] = (
        "metal"
        if metal > 0.55
        else "rubber"
        if "ubber" in name
        else "cloth"
        if "Twill" in name
        else "paint"
    )
    if "light" in name:
        m["cp_glow"] = 2.4
    p.inputs["Base Color"].default_value = color(hx)
    p.inputs["Metallic"].default_value = metal
    p.inputs["Roughness"].default_value = rough
    if coat:
        p.inputs["Coat Weight"].default_value = coat
        p.inputs["Coat Roughness"].default_value = 0.125
    return m


papaya = mat("01 | Papaya enamel", "FF7500", 0.165, 0.39, 0.45)
edge = mat("02 | Anodised tangerine", "ED6D13", 0.25, 0.68, 0.2)
carbon = mat("03 | Twill carbon", "252631", 0.37, 0.25, 0.109)
satin = mat("04 | Baked carbon", "16191F", 0.33, 0.29, 0.12)
graphite = mat("05 | Graphite", "282932", 0.315, 0.7, 0.21)
rubber = mat("06 | Slick rubber", "212124", 0.63)
mold = mat("07 | Rubber relief", "29292C", 0.72)
steel = mat("08 | Satin titanium", "91939B", 0.227, 0.88)
gun = mat("09 | Gunmetal", "55545B", 0.235, 0.84)
dark = mat("10 | Recess", "08090C", 0.65)
gold = mat("11 | Bronze centre lock", "C6732F", 0.24, 0.76)
foam = mat("12 | Seat padding", "292A30", 0.78)
glass = mat("13 | Mirror", "B5CBD1", 0.102, 0.925, 0.3)
red = mat("14 | Rain light", "DE2817", 0.18, 0.26, 0.4)
green = mat("15 | Status light", "6BE6AC", 0.18, 0.16, 0.28)
lcd = mat("16 | Display glass", "0F2026", 0.13, 0.08, 0.28)


def panel_mesh(label, V, F, m, smooth=True, bevel=0, closed=True, weld=False):
    me = bpy.data.meshes.new(label)
    me.from_pydata(V, [], F)
    me.update()
    bm = bmesh.new()
    bm.from_mesh(me)
    if weld:
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.000004)
    if closed:
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(me)
    bm.free()
    me.update()
    ob = bpy.data.objects.new(label, me)
    col.objects.link(ob)
    me.materials.append(m)
    for face in me.polygons:
        face.use_smooth = smooth
    if bevel:
        bv = ob.modifiers.new("Machined edges", "BEVEL")
        bv.width = bevel
        bv.segments = 3 if bevel > 0.0045 else 2
        bv.limit_method = "ANGLE"
        bv.angle_limit = 0.43
        bv.harden_normals = True
        if not smooth:
            w = ob.modifiers.new("Surface normals", "WEIGHTED_NORMAL")
            w.keep_sharp = True
    return ob


def panels(n, m, around=True, loop=False):
    return [
        (
            i * m + j,
            i * m + (j + 1) % m,
            ((i + 1) % n) * m + (j + 1) % m,
            ((i + 1) % n) * m + j,
        )
        for i in range(n if loop else n - 1)
        for j in range(m if around else m - 1)
    ]


def loft(
    label, rows, m, around=True, loop=False, caps=True, smooth=True, bevel=0, weld=False
):
    n = len(rows)
    k = len(rows[0])
    faces = panels(n, k, around, loop)
    if caps and not loop:
        faces += [tuple(reversed(range(k))), tuple(range((n - 1) * k, n * k))]
    return panel_mesh(
        label, [p for row in rows for p in row], faces, m, smooth, bevel, weld=weld
    )


def slab(label, pts, offset, m, b=0):
    return loft(
        label,
        [pts, [tuple(Vector(p) + Vector(offset)) for p in pts]],
        m,
        smooth=False,
        bevel=b,
    )


def box(label, p, d, m, b=0):
    x, y, z = p
    a, h, c = [q / 2 for q in d]
    return slab(
        label,
        [
            (x + i * a, y + j * h, z - c)
            for i, j in [(-1, -1), (1, -1), (1, 1), (-1, 1)]
        ],
        (0, 0, d[2]),
        m,
        b,
    )


def tube(label, pts, r, m, n=10, loop=False, ratio=1.0, hint=(0, 0, 1), bevel=0):
    pts = [Vector(p) for p in pts]
    rows = []
    for j, p in enumerate(pts):
        tangent = (
            pts[(j + 1) % len(pts) if loop else min(len(pts) - 1, j + 1)]
            - pts[j - 1 if loop else max(j - 1, 0)]
        ).normalized()
        up = Vector(hint)
        if abs(tangent.dot(up)) > 0.97:
            up = Vector((0, 1, 0))
        up = (up - tangent * tangent.dot(up)).normalized()
        side = tangent.cross(up).normalized()
        rad = r[j] if type(r) in (tuple, list) else r
        rows.append(
            [
                tuple(
                    p
                    + side * (rad * cos(q * tau / n))
                    + up * (rad * ratio * sin(q * tau / n))
                )
                for q in range(n)
            ]
        )
    return loft(label, rows, m, loop=loop, bevel=bevel)


def rod(label, a, b, r, m, n=10, **kw):
    return tube(label, [a, b], r, m, n, **kw)


def sp(x, p=0.75):
    return math.copysign(abs(x) ** p, x)


def bead(label, p, rad, m, n=16, s=8, power=1):
    x, y, z = p
    rx, ry, rz = rad
    return loft(
        label,
        [
            [
                (
                    x + rx * sp(cos(q * tau / n), power) * sp(sin(j * pi / s), power),
                    y + ry * sp(sin(q * tau / n), power) * sp(sin(j * pi / s), power),
                    z + rz * sp(cos(j * pi / s), power),
                )
                for q in range(n)
            ]
            for j in range(s + 1)
        ],
        m,
        caps=False,
        weld=True,
    )


def spline(points, res=4, loop=False):
    points = np.array(points, dtype=float)
    n = len(points)
    out = []
    for j in range(n if loop else n - 1):
        a, b, c, d = [
            points[k % n if loop else min(max(0, k), n - 1)]
            for k in (j - 1, j, j + 1, j + 2)
        ]
        for t in np.arange(res) / res:
            out.append(
                tuple(
                    0.5
                    * (
                        2 * b
                        + (c - a) * t
                        + (2 * a - 5 * b + 4 * c - d) * t * t
                        + (3 * b - a - 3 * c + d) * t * t * t
                    )
                )
            )
    if not loop:
        out.append(tuple(points[-1]))
    return out


def path(label, points, r, m, res=4, loop=False, **kw):
    return tube(label, spline(points, res, loop), r, m, loop=loop, **kw)


# Monocoque loft, crown and a continuous elliptical opening around the driver.
spine = [
    (-2.620, 0.054, 0.099, 0.063),
    (-2.568, 0.068, 0.126, 0.069),
    (-2.38, 0.098, 0.203, 0.098),
    (-2.0, 0.142, 0.337, 0.157),
    (-1.705, 0.164, 0.432, 0.205),
    (-1.42, 0.185, 0.516, 0.193),
    (-1.10, 0.237, 0.575, 0.144),
    (-0.78, 0.292, 0.599, 0.112),
    (-0.515, 0.322, 0.612, 0.088),
    (-0.29, 0.349, 0.616, 0.077),
    (-0.17, 0.360, 0.613, 0.075),
    (0.08, 0.38, 0.631, 0.074),
    (0.29, 0.391, 0.675, 0.075),
    (0.535, 0.387, 0.756, 0.075),
    (0.7, 0.369, 0.794, 0.075),
    (0.85, 0.344, 0.770, 0.08),
    (1.13, 0.301, 0.67, 0.085),
    (1.435, 0.257, 0.541, 0.102),
    (1.81, 0.195, 0.417, 0.14),
    (2.035, 0.13, 0.338, 0.15),
    (2.13, 0.105, 0.292, 0.159),
]


def station(y):
    i = next((k for k in range(len(spine) - 1) if spine[k + 1][0] > y), len(spine) - 2)
    a, b, c, d = [
        np.array(spine[k])
        for k in (max(0, i - 1), i, i + 1, min(i + 2, len(spine) - 1))
    ]
    t = (y - b[0]) / (c[0] - b[0])
    value = (
        (1 - 3 * t * t + 2 * t**3) * b
        + (3 * t * t - 2 * t**3) * c
        + (c[0] - b[0])
        * (
            (t - 2 * t * t + t**3) * (c - a) / (c[0] - a[0])
            + (t**3 - t * t) * (d - b) / (d[0] - b[0])
        )
    )
    return value[1:]


def surface(w, h, low, t):
    slope = cos(t)
    return (
        w * sp(sin(t), 0.82),
        low + (h - low) * (0.537 + (0.463 if slope > 0 else 0.537) * sp(slope, 0.735)),
    )


ys = (
    [y for y in np.linspace(-2.62, -0.303, 33)]
    + [0.237 - 0.54 * cos(q * pi / 36) for q in range(1, 37)]
    + list(np.linspace(0.82, 2.13, 23))
)
hull = []
rim = []
for y in ys:
    w, h, low = station(y)
    v = (y - 0.237) / 0.54
    gap = (
        0.268 * (1 - 0.09 * v) * max(0, 1 - v * v) ** 0.424 if abs(v) < 0.999999 else 0
    )
    t0 = math.asin((gap / w) ** (1 / 0.82))
    side = [surface(w, h, low, t) for t in np.linspace(t0, pi, 21)]
    row = [(x, y, z) for x, z in side] + [(-x, y, z) for x, z in side[-2::-1]]
    hull.append(row)
    if -0.30301 <= y <= 0.77701:
        rim.append(row[0])
loft("Monocoque • tapered centre spine", hull, papaya, around=False, weld=True)
rim = rim + [(-x, y, z) for x, y, z in rim[-2:0:-1]]
tube("Cockpit • rolled surround", rim, 0.0135, papaya, 12, loop=True)


def rim_in(scale, dz):
    return [(scale * x, 0.237 + scale * (y - 0.237), z + dz) for x, y, z in rim]


loft(
    "Cockpit • reveal",
    [
        rim,
        rim_in(0.984, -0.01),
        rim_in(0.951, -0.041),
        rim_in(0.90, -0.23),
        [(x * 0.73, y, 0.184) for x, y, z in rim],
    ],
    satin,
    caps=False,
)
tube("Cockpit • coaming", rim_in(0.947, -0.018), 0.012, graphite, 8, loop=True)
loft(
    "Cockpit • well",
    [
        [(x * 0.82, y, 0.194) for x, y, z in rim],
        [(x * 0.81, y, 0.16) for x, y, z in rim],
    ],
    dark,
)
# Nose cap, inspection seams and flush fasteners.
for y in (-2.365, -1.767):
    w, h, low = station(y)
    seam = []
    for t in np.linspace(-1.505, 1.505, 37):
        x, z = surface(w, h, low, abs(t))
        seam.append((math.copysign(x, t), y + 0.010 * t * t, z + 0.0017))
    tube("Nose • flush seam", seam, 0.00145, edge, 6, hint=(0, 1, 0))
bead(
    "Nose • rolled toe", (0, -2.613, 0.083), (0.053, 0.020, 0.019), papaya, 20, 10, 0.64
)
for s in [-1, 1]:
    for y in [-2.49, -1.835, -0.768]:
        w, h, low = station(y)
        x, z = surface(w, h, low, 0.51)
        bead(
            "Body • flush titanium fastener",
            (x * s, y, z),
            (0.0045, 0.0045, 0.0029),
            gun,
            8,
            4,
        )


col = new_collection("02 • Intake and cooling")
# A pinched diving intake with a concave lower edge and an overhanging top lip.
lip_points = [
    (0.296, 0.21, 0.115),
    (0.295, 0.427, 0.044),
    (0.313, 0.553, -0.008),
    (0.397, 0.593, -0.013),
    (0.63, 0.583, -0.012),
    (0.745, 0.558, 0.003),
    (0.785, 0.531, 0.012),
    (0.773, 0.467, 0.039),
    (0.655, 0.302, 0.109),
    (0.566, 0.199, 0.155),
    (0.473, 0.169, 0.158),
    (0.355, 0.176, 0.149),
]
lip_section = spline(lip_points, 4, True)
for s in (-1, 1):

    def section(y, width, mid, de, top, depth=1, fac=1):
        return [
            (
                s * (mid + (x - 0.535) * width * fac),
                y + rake * depth,
                de + (top - de) * (0.50 + (z - 0.38) / 0.43 * fac),
            )
            for x, z, rake in lip_section
        ]

    ring = []
    for args in [
        (0.013, 0.968, 0.539, 0.170, 0.587, 0.93, 0.752),
        (-0.035, 0.986, 0.538, 0.170, 0.587, 0.97, 0.802),
        (-0.085, 0.99, 0.536, 0.169, 0.592, 1, 0.843),
        (-0.113, 1, 0.536, 0.169, 0.592, 1, 0.88),
        (-0.119, 1, 0.536, 0.169, 0.592, 1, 0.93),
        (-0.108, 1, 0.536, 0.169, 0.592, 1, 0.978),
        (-0.082, 1, 0.536, 0.169, 0.592, 1, 1),
    ]:
        ring.append(section(*args))
    for args in spline(
        [
            (-0.025, 1.012, 0.539, 0.166, 0.596, 0.97),
            (0.155, 1.048, 0.542, 0.15, 0.607, 0.79),
            (0.434, 1.052, 0.541, 0.134, 0.599, 0.42),
            (0.776, 0.943, 0.51, 0.133, 0.547, 0.33),
            (1.094, 0.701, 0.44, 0.144, 0.461, 0.21),
            (1.376, 0.428, 0.351, 0.161, 0.405, 0.16),
            (1.667, 0.254, 0.245, 0.178, 0.365, 0.13),
            (1.804, 0.121, 0.189, 0.191, 0.317, 0.08),
        ],
        4,
    ):
        ring.append(section(*args))
    pod = loft("Sidepod • swept inlet and tail", ring, papaya)
    pod.data.materials.append(carbon)
    pod.data.materials.append(dark)
    for f in pod.data.polygons:
        if f.index < len(lip_section) * 2:
            f.material_index = 1
        if f.index >= len(lip_section) * (len(ring) - 1):
            f.material_index = 2

    # Inset heat exchanger with slender transverse cooling vanes.
    def duct_inner(z):
        return 0.406 + 0.063 * (1 - (z - 0.221) / 0.314) ** 3

    duct = [
        (s * duct_inner(z), -0.038 + 0.284 * (0.52 - z), z)
        for z in np.linspace(0.212, 0.552, 15)
    ]
    tube("Intake • inboard return", duct, 0.013, satin, 10, hint=(1, 0, 0))
    slab("Intake • internal baffle", duct, (0, 0.10, 0), satin, 0.002)
    for j in range(13):
        z = 0.240 + j * 0.0222
        a = duct_inner(z)
        b = 0.518 + min(0.168, (z - 0.24) * 0.73)
        y = -0.032 + 0.284 * (0.52 - z)
        rod(
            "Intake • heat exchanger fin",
            (s * a, y, z),
            (s * b, y, z),
            0.0042,
            graphite,
            6,
            ratio=0.67,
        )
    # Five slotted heat outlets recessed into the upper surface.
    for slot in range(5):
        row = ring[13 + slot]
        pts = []
        for j in range(14, 20):
            x, y, z = row[j]
            pts.append((x, y + 0.026 * (j - 14) / 5, z + 0.0022))
        tube(
            "Cooling outlet • recessed slot",
            pts,
            [0.004, 0.012, 0.013, 0.013, 0.012, 0.004],
            satin,
            8,
            ratio=0.28,
        )
        tube(
            "Cooling outlet • rolled trailing edge",
            [(x, y + 0.011, z + 0.0025) for x, y, z in pts],
            0.0042,
            papaya,
            6,
        )
    # Sidepod undercut black sill.
    path(
        "Floor • leading return",
        [
            (s * 0.344, -0.283, 0.126),
            (s * 0.436, -0.134, 0.124),
            (s * 0.572, 0.078, 0.115),
            (s * 0.682, 0.348, 0.112),
            (s * 0.692, 0.665, 0.103),
            (s * 0.645, 1.012, 0.095),
            (s * 0.522, 1.331, 0.094),
        ],
        0.018,
        satin,
        ratio=1.28,
    )
# Dorsal fairing, deliberately kept lower than the open roll hoop.
fin = []
for y, w, h, low in spline(
    [
        (0.613, 0.141, 0.771, 0.672),
        (0.687, 0.151, 0.835, 0.638),
        (0.797, 0.148, 0.844, 0.597),
        (1.023, 0.119, 0.772, 0.563),
        (1.363, 0.083, 0.614, 0.42),
        (1.572, 0.048, 0.501, 0.375),
        (1.84, 0.016, 0.396, 0.324),
    ],
    4,
):
    fin.append(
        [
            (
                w * sp(cos(q * tau / 24), 0.83),
                y,
                low + (h - low) * (0.5 + 0.5 * sp(sin(q * tau / 24), 0.76)),
            )
            for q in range(24)
        ]
    )
loft("Spine • engine fairing", fin, papaya)

col = new_collection("03 • Driver cell")
# Open titanium rollover structure, double arched fore and aft.
for j, (y, span, d) in enumerate([(0.512, 0.177, 0.088), (0.748, 0.163, -0.071)]):
    path(
        "Rollover • main tube" if j == 0 else "Rollover • backstay",
        [
            (a * span, y + d * f, z)
            for a, f, z in [
                (-1, 0, 0.685),
                (-0.896, 0.29, 0.82),
                (-0.631, 0.84, 0.973),
                (-0.417, 0.98, 1.015),
                (0, 1, 1.025),
                (0.417, 0.98, 1.015),
                (0.631, 0.84, 0.973),
                (0.896, 0.29, 0.82),
                (1, 0, 0.685),
            ]
        ],
        0.0225 if not j else 0.0185,
        satin,
        4,
        n=12,
        hint=(0, 1, 0),
    )
for s in [-1, 1]:
    rod(
        "Roll hoop • collar",
        (s * 0.169, 0.524, 0.696),
        (s * 0.152, 0.539, 0.797),
        0.0255,
        graphite,
        12,
        hint=(0, 1, 0),
    )
    rod(
        "Roll hoop • bridge",
        (s * 0.078, 0.598, 1.011),
        (s * 0.078, 0.681, 1.011),
        0.0175,
        graphite,
        10,
    )
# Bolstered reclined tub, with head restraint and harness.
seat = []
for z, y, xw, thick in spline(
    [
        (0.225, 0.179, 0.143, 0.075),
        (0.32, 0.259, 0.175, 0.057),
        (0.45, 0.347, 0.195, 0.055),
        (0.572, 0.421, 0.178, 0.044),
        (0.627, 0.449, 0.152, 0.04),
        (0.735, 0.503, 0.135, 0.043),
        (0.775, 0.54, 0.128, 0.045),
        (0.787, 0.55, 0.090, 0.037),
    ],
    3,
):
    seat.append(
        [
            (
                xw * sp(sin(q * tau / 24), 0.68),
                y
                + thick * sp(cos(q * tau / 24), 0.62)
                - 0.042 * sin(q * tau / 24) ** 4,
                z,
            )
            for q in range(24)
        ]
    )
loft("Seat • moulded back", seat, foam)
bead(
    "Seat • padded head support",
    (0, 0.496, 0.709),
    (0.122, 0.063, 0.101),
    satin,
    24,
    12,
    0.54,
)
for s in (-1, 1):
    bead(
        "Seat • neck bolster",
        (s * 0.148, 0.425, 0.606),
        (0.045, 0.127, 0.072),
        foam,
        16,
        8,
        0.61,
    )
    path(
        "Harness • webbing",
        [
            (s * 0.084, 0.445, 0.658),
            (s * 0.081, 0.367, 0.604),
            (s * 0.082, 0.28, 0.481),
            (s * 0.052, 0.207, 0.381),
        ],
        0.024,
        satin,
        3,
        n=8,
        hint=(0, 1, 0),
        ratio=0.175,
    )
    box(
        "Harness • adjuster",
        (s * 0.079, 0.303, 0.526),
        (0.048, 0.014, 0.026),
        gun,
        0.003,
    )
rod("Steering • column", (0, -0.344, 0.377), (0, -0.039, 0.481), 0.022, graphite, 12)
box("Steering • wheel", (0, -0.043, 0.487), (0.247, 0.036, 0.129), carbon, 0.015)
box("Steering • panel", (0, -0.022, 0.5), (0.112, 0.009, 0.071), gun, 0.003)
box("Steering • LCD", (0, -0.016, 0.501), (0.101, 0.004, 0.061), lcd, 0.001)
for i in [-1, 1]:
    path(
        "Steering • grip",
        [
            (i * 0.102, -0.043, 0.547),
            (i * 0.146, -0.034, 0.558),
            (i * 0.157, -0.027, 0.511),
            (i * 0.147, -0.026, 0.452),
            (i * 0.128, -0.032, 0.429),
            (i * 0.091, -0.04, 0.423),
        ],
        0.0155,
        rubber,
        3,
        n=8,
        hint=(0, 1, 0),
    )
    for n in range(3):
        rod(
            "Steering • pushbutton",
            (i * 0.092, -0.032, 0.537 - n * 0.026),
            (i * 0.092, -0.016, 0.537 - n * 0.026),
            0.008,
            [edge, steel, red][n],
            10,
        )
    rod(
        "Steering • dial",
        (i * 0.068, -0.031, 0.454),
        (i * 0.068, -0.012, 0.454),
        0.013,
        steel,
        12,
    )
    path(
        "Mirror • swept stalk",
        [
            (i * 0.268, -0.321, 0.491),
            (i * 0.292, -0.320, 0.553),
            (i * 0.342, -0.314, 0.603),
            (i * 0.416, -0.288, 0.632),
        ],
        0.0095,
        satin,
        4,
        n=8,
    )
    bead(
        "Mirror • mount", (i * 0.283, -0.32, 0.542), (0.015, 0.024, 0.016), satin, 12, 8
    )
    bead(
        "Mirror • housing",
        (i * 0.431, -0.281, 0.642),
        (0.066, 0.044, 0.024),
        graphite,
        16,
        8,
        0.62,
    )
    bead(
        "Mirror • glass",
        (i * 0.431, -0.241, 0.643),
        (0.056, 0.008, 0.017),
        glass,
        16,
        8,
        0.58,
    )
for j in range(9):
    bead(
        "Steering • shift light",
        ((j - 4) * 0.0106, -0.021, 0.549),
        (0.0038, 0.0038, 0.0038),
        [green, green, edge, red][j // 3],
        8,
        4,
    )


col = new_collection("04 • Ground effect")
# Undertray swept around the rear tyres, with a herringbone diffuser.
floor_outline = [
    (0.139, -1.47),
    (0.19, -1.194),
    (0.284, -0.896),
    (0.353, -0.716),
    (0.518, -0.523),
    (0.732, -0.416),
    (0.808, -0.386),
    (0.821, -0.331),
    (0.821, 1.108),
    (0.796, 1.153),
    (0.582, 1.18),
    (0.546, 1.222),
    (0.538, 1.703),
    (0.485, 2.035),
]
slab(
    "Floor • carbon sandwich",
    [(x, y, 0.046) for x, y in floor_outline]
    + [(-x, y, 0.046) for x, y in floor_outline[::-1]],
    (0, 0, 0.033),
    carbon,
    0.008,
)
for s in [-1, 1]:
    path(
        "Floor • rolled skirt",
        [
            (s * 0.625, -0.462, 0.078),
            (s * 0.768, -0.406, 0.083),
            (s * 0.807, -0.364, 0.086),
            (s * 0.817, -0.099, 0.091),
            (s * 0.817, 0.672, 0.091),
            (s * 0.812, 1.123, 0.086),
        ],
        0.0065,
        graphite,
    )
    slab(
        "Floor • inlet fence",
        [
            (s * 0.797, -0.361, 0.07),
            (s * 0.797, -0.245, 0.133),
            (s * 0.797, -0.172, 0.148),
            (s * 0.797, 0.103, 0.119),
            (s * 0.797, 0.235, 0.073),
        ],
        (s * 0.006, 0, 0),
        carbon,
        0.002,
    )
    for y in [-0.297, 0.913]:
        rod(
            "Floor • stay",
            (s * 0.788, y, 0.083),
            (s * 0.367, y + 0.129, 0.364),
            0.0042,
            gun,
            8,
        )
        rod(
            "Floor • stay mount",
            (s * 0.788, y, 0.078),
            (s * 0.788, y, 0.102),
            0.011,
            steel,
            8,
        )
    for x in [0.12, 0.232, 0.375, 0.493]:
        slab(
            "Floor • diffuser vane",
            [
                (s * x, 1.335, 0.033),
                (s * x, 1.335, 0.083),
                (s * x, 2.127, 0.196),
                (s * x, 2.110, 0.071),
                (s * x, 1.938, 0.039),
            ],
            (s * 0.007, 0, 0),
            satin,
            0.002,
        )
    for j in range(3):
        y = 0.757 + 0.106 * j
        slab(
            "Floor • tyre squirt vane",
            [
                (s * 0.748, y, 0.073),
                (s * 0.761, y + 0.028, 0.098),
                (s * 0.817, y + 0.096, 0.097),
                (s * 0.817, y + 0.096, 0.077),
            ],
            (s * 0.006, 0, 0),
            satin,
            0.002,
        )
slab(
    "Floor • diffuser ramp",
    [
        (-0.525, 1.326, 0.066),
        (0.525, 1.326, 0.066),
        (0.496, 2.121, 0.184),
        (-0.496, 2.121, 0.184),
    ],
    (0, 0, 0.016),
    carbon,
    0.006,
)
box("Tail • transmission", (0, 1.864, 0.259), (0.226, 0.538, 0.214), graphite, 0.034)
rod(
    "Tail • centre exhaust",
    (0, 1.836, 0.393),
    (0, 2.192, 0.393),
    0.063,
    gun,
    28,
    bevel=0.004,
)
rod("Tail • exhaust lining", (0, 2.19, 0.393), (0, 2.196, 0.393), 0.057, dark, 28)
for s in [-1, 1]:
    rod(
        "Tail • wastegate",
        (s * 0.086, 1.894, 0.383),
        (s * 0.086, 2.170, 0.383),
        0.018,
        steel,
        14,
    )
    rod(
        "Tail • bore",
        (s * 0.086, 2.166, 0.383),
        (s * 0.086, 2.171, 0.383),
        0.015,
        dark,
        14,
    )
box("Tail • light bezel", (0, 2.141, 0.267), (0.093, 0.071, 0.133), satin, 0.008)
for j in range(5):
    box(
        "Tail • rain light",
        (0, 2.178, 0.226 + 0.021 * j),
        (0.066, 0.008, 0.012),
        red,
        0.003,
    )

col = new_collection("05 • Aerofoils")


# Curved, slotted, cambered wings. A semicircular leading edge runs out to a fine trailing edge.
def foil(label, stations, m=carbon, res=3):
    rows = []
    for x, y0, y1, z0, z1, camber, th in spline(stations, res):
        section = []
        for i in range(20):
            a = pi * i / 10
            t = (1 - cos(a)) / 2
            y = y0 + (y1 - y0) * t
            z = z0 + (z1 - z0) * t - 4 * t * (1 - t) * camber + th * sin(a) * (1.55 - t)
            section.append((x, y, z))
        rows.append(section)
    return loft(label, rows, m)


foil(
    "Front wing • main plane",
    [
        (-0.984, -2.548, -2.218, 0.060, 0.076, 0.011, 0.014),
        (-0.737, -2.572, -2.218, 0.052, 0.082, 0.009, 0.014),
        (-0.423, -2.592, -2.235, 0.051, 0.076, 0.007, 0.012),
        (-0.173, -2.611, -2.247, 0.054, 0.072, 0.005, 0.011),
        (0, -2.618, -2.248, 0.053, 0.072, 0.004, 0.012),
        (0.173, -2.611, -2.247, 0.054, 0.072, 0.005, 0.011),
        (0.423, -2.592, -2.235, 0.051, 0.076, 0.007, 0.012),
        (0.737, -2.572, -2.218, 0.052, 0.082, 0.009, 0.014),
        (0.984, -2.548, -2.218, 0.060, 0.076, 0.011, 0.014),
    ],
)
for s in [-1, 1]:
    foil(
        "Front wing • mid element",
        [
            (s * x, y1, y2, z1, z2, v, t)
            for x, y1, y2, z1, z2, v, t in [
                (0.072, -2.277, -2.114, 0.089, 0.111, 0.008, 0.007),
                (0.233, -2.276, -2.108, 0.088, 0.118, 0.008, 0.008),
                (0.378, -2.265, -2.103, 0.091, 0.143, 0.011, 0.009),
                (0.546, -2.261, -2.089, 0.101, 0.161, 0.011, 0.009),
                (0.837, -2.247, -2.081, 0.109, 0.177, 0.011, 0.009),
                (0.933, -2.238, -2.079, 0.115, 0.187, 0.011, 0.008),
            ]
        ],
    )
    foil(
        "Front wing • upper flap",
        [
            (s * x, y1, y2, z1, z2, v, t)
            for x, y1, y2, z1, z2, v, t in [
                (0.349, -2.159, -2.039, 0.154, 0.242, 0.010, 0.008),
                (0.451, -2.151, -2.031, 0.163, 0.239, 0.010, 0.009),
                (0.674, -2.145, -2.029, 0.173, 0.242, 0.009, 0.009),
                (0.812, -2.142, -2.023, 0.181, 0.247, 0.009, 0.009),
                (0.936, -2.136, -2.015, 0.190, 0.262, 0.011, 0.008),
            ]
        ],
    )
    for x, trim in [(0.354, 0.014), (0.933, 0)]:
        slab(
            "Front wing • outer endplate" if x > 0.5 else "Front wing • inboard fence",
            [
                (s * x, y, z - trim)
                for y, z in [
                    (-2.554, 0.05 + trim),
                    (-2.563, 0.079 + trim),
                    (-2.386, 0.205),
                    (-2.326, 0.232),
                    (-2.103, 0.264),
                    (-2.006, 0.275),
                    (-2.025, 0.086 + trim),
                    (-2.154, 0.06 + trim),
                ]
            ],
            (s * 0.009, 0, 0),
            carbon,
            0.003,
        )
    foil(
        "Front wing • outwash lip",
        [
            (s * 0.922, -2.457, -2.045, 0.056, 0.067, 0.006, 0.007),
            (s * 0.972, -2.440, -2.05, 0.058, 0.071, 0.006, 0.007),
            (s * 1.001, -2.410, -2.069, 0.061, 0.079, 0.006, 0.006),
        ],
        satin,
    )
    for x in [0.503, 0.802]:
        rod(
            "Front wing • slot bracket",
            (s * x, -2.219, 0.079),
            (s * x, -2.108, 0.178 if x > 0.7 else 0.186),
            0.005,
            gun,
            6,
        )
    for y, z in [(-2.368, 0.095), (-2.082, 0.222)]:
        rod(
            "Front wing • endplate bolt",
            (s * 0.937, y, z),
            (s * 0.944, y, z),
            0.005,
            steel,
            8,
        )
    slab(
        "Front wing • pylon",
        [
            (s * 0.075, -2.43, 0.059),
            (s * 0.075, -2.399, 0.143),
            (s * 0.075, -2.181, 0.194),
            (s * 0.075, -2.243, 0.066),
        ],
        (s * 0.015, 0, 0),
        satin,
        0.004,
    )
foil(
    "Rear wing • main plane",
    [
        (-0.627, 1.748, 2.121, 0.861, 0.914, 0.032, 0.019),
        (-0.475, 1.726, 2.118, 0.849, 0.902, 0.033, 0.019),
        (0, 1.715, 2.112, 0.841, 0.897, 0.033, 0.020),
        (0.475, 1.726, 2.118, 0.849, 0.902, 0.033, 0.019),
        (0.627, 1.748, 2.121, 0.861, 0.914, 0.032, 0.019),
    ],
)
foil(
    "Rear wing • flap",
    [
        (-0.627, 2.046, 2.225, 0.934, 1.062, 0.017, 0.012),
        (-0.364, 2.042, 2.222, 0.924, 1.049, 0.016, 0.012),
        (0, 2.038, 2.222, 0.916, 1.044, 0.016, 0.012),
        (0.364, 2.042, 2.222, 0.924, 1.049, 0.016, 0.012),
        (0.627, 2.046, 2.225, 0.934, 1.062, 0.017, 0.012),
    ],
)
foil(
    "Rear wing • beam wing",
    [
        (-0.53, 1.966, 2.161, 0.49, 0.539, 0.006, 0.013),
        (0, 1.941, 2.163, 0.474, 0.523, 0.012, 0.014),
        (0.53, 1.966, 2.161, 0.49, 0.539, 0.006, 0.013),
    ],
    satin,
)
for s in [-1, 1]:
    slab(
        "Rear wing • endplate",
        [
            (s * 0.623, y, z)
            for y, z in [
                (1.722, 0.831),
                (1.786, 0.918),
                (1.888, 1.063),
                (2.245, 1.078),
                (2.225, 0.866),
                (2.178, 0.697),
                (2.092, 0.649),
                (1.973, 0.665),
                (1.893, 0.708),
            ]
        ],
        (s * 0.012, 0, 0),
        carbon,
        0.005,
    )
    slab(
        "Rear wing • swan support",
        [
            (s * 0.108, y, z)
            for y, z in [
                (1.726, 0.352),
                (1.94, 0.37),
                (2.074, 0.877),
                (1.979, 0.844),
                (1.812, 0.529),
            ]
        ],
        (s * 0.03, 0, 0),
        satin,
        0.008,
    )
    rod(
        "Rear wing • link",
        (s * 0.117, 1.84, 0.379),
        (s * 0.117, 1.849, 0.834),
        0.009,
        gun,
        8,
    )
    for y, z in [(1.799, 0.849), (2.121, 0.907), (2.181, 1.022)]:
        rod(
            "Rear wing • endplate rivet",
            (s * 0.63, y, z),
            (s * 0.636, y, z),
            0.005,
            steel,
            8,
        )


# Wheels use a turned section through the tyre and rim. Wheel centre locks are inset.
for axle, y0, r, hub, b in [
    ("Front", -1.598, 0.342, 0.836, 0.147),
    ("Rear", 1.630, 0.354, 0.792, 0.19),
]:
    front = axle == "Front"
    axle_col = new_collection(("06" if front else "07") + " • " + axle + " axle")
    for s in [-1, 1]:
        col = new_collection("Rim " + axle + (" L" if s < 0 else " R"))

        def turned(name, xr, m, n=56):
            return loft(
                name,
                [
                    [
                        (
                            s * (hub + x),
                            y0 + rr * cos(a * tau / n),
                            r + rr * sin(a * tau / n),
                        )
                        for a in range(n)
                    ]
                    for x, rr in xr
                ],
                m,
                loop=True,
            )

        def spool(name, x1, x2, rad, m, n=20, bevel=0):
            rod(
                name,
                (s * (hub + x1), y0, r),
                (s * (hub + x2), y0, r),
                rad,
                m,
                n,
                bevel=bevel,
            )

        inner = 0.217
        tsec = [
            (b - 0.029, inner - 0.008),
            (b - 0.009, inner + 0.002),
            (b + 0.001, inner + 0.018),
            (b + 0.003, inner + 0.039),
            (b + 0.003, r - 0.048),
            (b - 0.001, r - 0.027),
            (b - 0.009, r - 0.013),
            (b - 0.022, r - 0.005),
            (b - 0.041, r - 0.0015),
            (b - 0.086, r),
        ]
        turned("Slick • carcass", tsec + [(-x, y) for x, y in tsec[::-1]], rubber, 72)
        for rr in [inner + 0.026, r - 0.042]:
            turned(
                "Slick • mould ring",
                [
                    (b + 0.0026, rr - 0.002),
                    (b + 0.00365, rr - 0.0011),
                    (b + 0.00365, rr + 0.0011),
                    (b + 0.0026, rr + 0.002),
                ],
                mold,
                56,
            )
        for j in range(8):
            a = tau * j / 8
            f = r - 0.042
            slab(
                "Slick • wear index",
                [
                    (s * (hub + b + 0.003), y0 + rr * cos(a + da), r + rr * sin(a + da))
                    for rr, da in [
                        (f + 0.003, 0),
                        (f - 0.009, -0.017),
                        (f - 0.009, 0.017),
                    ]
                ],
                (s * 0.00064, 0, 0),
                mold,
            )
        turned(
            "Wheel • forged barrel",
            [
                (b - 0.022, inner - 0.015),
                (b - 0.018, inner - 0.004),
                (b - 0.039, inner + 0.007),
                (-b + 0.021, inner + 0.007),
                (-b + 0.016, inner - 0.006),
                (-b + 0.021, inner - 0.014),
                (-0.012, inner - 0.021),
            ],
            graphite,
        )
        turned(
            "Wheel • turned rim",
            [
                (b - 0.027, inner - 0.025),
                (b - 0.018, inner - 0.022),
                (b - 0.011, inner - 0.016),
                (b - 0.009, inner - 0.007),
                (b - 0.017, inner + 0.003),
                (b - 0.024, inner + 0.004),
                (b - 0.032, inner - 0.006),
            ],
            gun,
        )
        turned(
            "Wheel • polished lip",
            [
                (b - 0.011, inner - 0.009),
                (b - 0.008, inner - 0.0075),
                (b - 0.009, inner - 0.004),
                (b - 0.014, inner - 0.003),
            ],
            steel,
        )
        turned(
            "Wheel • bead detail",
            [
                (b - 0.024, inner - 0.018),
                (b - 0.022, inner - 0.016),
                (b - 0.021, inner - 0.014),
                (b - 0.025, inner - 0.013),
            ],
            graphite,
        )
        # Forked spokes and machined centre cap.
        cap = b - 0.057
        for j in range(8):
            a = tau * (j + 0.5) / 8

            def spot(x, rr, dt):
                return (s * (hub + x), y0 + rr * cos(a + dt), r + rr * sin(a + dt))

            for fork in [-1, 1]:
                spoke = []
                for x, rr, theta, thick, width in [
                    (cap - 0.009, 0.041, 0.092, 0.012, 0.010),
                    (cap + 0.000, 0.081, 0.075, 0.014, 0.007),
                    (b - 0.039, 0.123, 0.119, 0.012, 0.0051),
                    (b - 0.029, 0.178, 0.169, 0.010, 0.0046),
                    (b - 0.035, 0.203, 0.191, 0.011, 0.0078),
                ]:
                    spoke.append(
                        [
                            spot(
                                x + thick * sp(cos(u * tau / 8), 0.54),
                                rr,
                                theta * fork + width * sp(sin(u * tau / 8), 0.54) / rr,
                            )
                            for u in range(8)
                        ]
                    )
                loft("Wheel • split spoke", spoke, gun)
        spool("Wheel • hub", cap - 0.047, cap, 0.063, graphite, 32, 0.004)
        spool("Wheel • lock ring", cap, cap + 0.008, 0.048, steel, 28, 0.0025)
        spool("Wheel • hex drive", cap + 0.006, cap + 0.029, 0.038, edge, 6, 0.002)
        spool("Wheel • locking cone", cap + 0.029, cap + 0.033, 0.026, gold, 20, 0.0015)
        spool("Wheel • lock recess", cap + 0.032, cap + 0.034, 0.018, dark, 16)
        spool("Wheel • locking pin", cap + 0.033, cap + 0.037, 0.0095, steel, 8)
        for j in range(6):
            a = tau * j / 6
            rod(
                "Wheel • lug",
                spot(cap - 0.001, 0.054, 0.04),
                spot(cap + 0.002, 0.054, 0.04),
                0.004,
                steel,
                8,
            )
        # Carbon ceramic disc and a compact six-piston caliper behind the rim.
        spool("Brake • disc", -0.044, -0.016, 0.158, gun, 48, 0.003)
        spool("Brake • hub bell", -0.021, 0.001, 0.083, graphite, 24, 0.002)
        for rr in [0.094, 0.149]:
            turned(
                "Brake • groove",
                [
                    (-0.0165, rr - 0.001),
                    (-0.015, rr - 0.001),
                    (-0.015, rr + 0.001),
                    (-0.0165, rr + 0.001),
                ],
                graphite,
                40,
            )
        for j in range(24):
            a = tau * j / 24
            rr = 0.133 if j % 2 else 0.119
            rod(
                "Brake • ventilation",
                spot(-0.016, rr, 0),
                spot(-0.0154, rr, 0),
                0.005,
                satin,
                6,
            )
        col = axle_col
        box(
            "Brake • caliper",
            (s * (hub - 0.034), y0 + 0.144, r),
            (0.092, 0.066, 0.148),
            edge,
            0.018,
        )
        box(
            "Brake • pad",
            (s * (hub + 0.013), y0 + 0.146, r),
            (0.009, 0.039, 0.096),
            graphite,
            0.004,
        )
        spool("Brake • upright carrier", -b - 0.025, -0.012, 0.077, graphite, 20)
        ix = hub - b
        path(
            "Suspension • upright",
            [
                (s * (ix + 0.016), y0, 0.162),
                (s * (ix - 0.014), y0, r - 0.037),
                (s * (ix - 0.013), y0, r + 0.11),
                (s * (ix + 0.013), y0, r + 0.162),
            ],
            0.028,
            gun,
            3,
            n=8,
            hint=(0, 1, 0),
        )
        bead(
            "Brake • cooling duct",
            (s * (ix - 0.017), y0 - 0.019, r),
            (0.055, 0.122, 0.115),
            satin,
            16,
            8,
            0.64,
        )
        bead(
            "Brake • intake",
            (s * (ix - 0.023), y0 - 0.128, r),
            (0.037, 0.022, 0.069),
            dark,
            12,
            8,
            0.71,
        )
        if front:
            pivots = [
                (0.132, -1.91, 0.307, 0.326),
                (0.222, -0.969, 0.358, 0.326),
                (0.133, -1.847, 0.211, 0.181),
                (0.223, -0.956, 0.157, 0.181),
                (0.191, -1.224, 0.249, 0.255),
            ]
            rocker = (s * 0.168, -1.362, 0.437)
        else:
            pivots = [
                (0.284, 1.203, 0.417, 0.439),
                (0.139, 1.965, 0.337, 0.439),
                (0.226, 1.161, 0.187, 0.178),
                (0.119, 1.995, 0.194, 0.178),
                (0.183, 1.865, 0.265, 0.29),
            ]
            rocker = (s * 0.185, 1.426, 0.485)
            spool("Drive • halfshaft", -hub + 0.117, -b - 0.009, 0.019, satin, 12)
            spool("Drive • joint", -hub + 0.193, -hub + 0.269, 0.041, gun, 12)
            for x in [0.2, 0.222, 0.244]:
                spool("Drive • boot", -hub + x, -hub + x + 0.014, 0.049, rubber, 12)
        for j, (x, yy, zz, uz) in enumerate(pivots):
            start = Vector((s * x, yy, zz))
            end = Vector(
                (
                    s * (ix + 0.015),
                    y0 + (0.082 if j == 4 else (-0.032 if j % 2 == 0 else 0.03)),
                    uz,
                )
            )
            rod(
                "Suspension • wishbone" if j < 4 else "Suspension • tie rod",
                start,
                end,
                [0.021, 0.014] if j < 4 else [0.012, 0.0085],
                carbon,
                10,
                ratio=0.51 if j < 4 else 0.79,
            )
            rod(
                "Suspension • inner ferrule",
                start,
                start.lerp(end, 0.13),
                0.017,
                gun,
                8,
                ratio=0.79,
            )
            rod(
                "Suspension • outer ferrule",
                end,
                end.lerp(start, 0.086),
                0.014,
                gun,
                8,
                ratio=0.75,
            )
            bead("Suspension • ball joint", end, (0.015, 0.014, 0.012), steel, 8, 4)
        foot = (s * (ix + 0.009), y0 - 0.021, 0.171)
        rod("Suspension • pushrod", rocker, foot, [0.015, 0.0105], satin, 10, ratio=0.8)
        rod(
            "Suspension • adjuster",
            rocker,
            Vector(rocker).lerp(Vector(foot), 0.139),
            0.015,
            steel,
            10,
        )
        rod(
            "Suspension • pushrod clevis",
            foot,
            Vector(foot).lerp(Vector(rocker), 0.117),
            0.0125,
            gold,
            8,
        )


def build():
    """Consolidate fixed bodywork, retaining separate rolling hubs."""
    groups = [
        c
        for c in sc.collection.children
        if c.name.startswith(("0", "Rim ")) and c.objects
    ]
    bpy.ops.object.select_all(action="DESELECT")
    for c in groups:
        for obj in c.objects:
            obj.select_set(True)
    bpy.context.view_layer.objects.active = bpy.context.selected_objects[0]
    bpy.ops.object.convert(target="MESH")
    for c in groups:
        bpy.ops.object.select_all(action="DESELECT")
        for obj in c.objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = c.objects[0]
        if len(c.objects) > 1:
            bpy.ops.object.join()
        ob = bpy.context.view_layer.objects.active
        ob.name = ob.data.name = c.name
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        for v in ob.data.vertices:
            v.co.y += 0.394
        if c.name.startswith("Rim "):
            front = "Front" in c.name
            ctr = Vector(
                (
                    (0.836 if front else 0.792) * (-1 if c.name.endswith("L") else 1),
                    (-1.598 if front else 1.630) + 0.394,
                    0.342 if front else 0.354,
                )
            )
            ob.location = ctr
            for v in ob.data.vertices:
                v.co -= ctr
            ob["cp_move"] = c.name.replace(" ", "")
        ob.data.update()
    bpy.context.view_layer.update()
    bounds = [
        ob.matrix_world @ Vector(p)
        for c in groups
        for ob in c.objects
        for p in ob.bound_box
    ]
    print(
        "Road car extrema",
        [(min(p[i] for p in bounds), max(p[i] for p in bounds)) for i in range(3)],
    )
