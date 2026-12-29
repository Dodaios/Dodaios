"""Papaya electric logistics tug. Local +X is forward and the origin is on the floor."""

from math import cos, sin, pi, tau
from mathutils import Vector, Matrix
from stations_kit import Shop, corners, xf, bezier, RY, RYN, RX, RXN

LANE = -21.55
LENGTH = 54.0
STEPS = 128
RADIUS = 0.304
FRONT = 1.293
REAR = -1.263
OFFSET = 0.589
FLOOR = 0.394
SEAT = 0.264
DRIVER_Y = -0.105


def v(x, y, z):
    return Vector((x, y, z))


PIGMENTS = {
    "frame": ((0.041, 0.046, 0.048), "metal", 0.319, 0.583),
    "gold": ((0.817, 0.391, 0.052), "metal", 0.281, 0.735),
    "papaya": ((0.984, 0.218, 0.019), "paint", 0.209, 0.273),
    "flame": ((0.702, 0.069, 0.009), "paint", 0.246, 0.188),
    "custard": ((1.0, 0.559, 0.086), "paint", 0.259, 0.137),
    "charcoal": ((0.027, 0.031, 0.034), "paint", 0.297, 0.257),
    "alloy": ((0.564, 0.572, 0.564), "metal", 0.247, 0.83),
    "seal": ((0.016, 0.016, 0.018), "rubber", 0.393, 0.025),
    "carbon": ((0.011, 0.012, 0.014), "rubber", 0.579, 0.015),
    "stud": ((0.115, 0.137, 0.157), "metal", 0.255, 0.741),
    "saddle": ((0.127, 0.074, 0.044), "cloth", 0.526, 0.017),
    "bluecase": ((0.044, 0.149, 0.164), "paint", 0.331, 0.117),
    "lens": ((0.158, 0.261, 0.287), "glass", 0.096, 0.163),
    "beam": ((1.0, 0.824, 0.634), "glow", 0.261, 0.041, 3.8),
    "lava": ((1.0, 0.047, 0.012), "glow", 0.267, 0.012, 3.6),
    "marker": ((1.0, 0.372, 0.017), "glow", 0.244, 0.031, 3.16),
    "aqua": ((0.137, 0.714, 0.772), "glow", 0.277, 0.026, 1.836),
}


def paint(shop):
    import bpy

    for name, (color, kind, rough, metal, *emission) in PIGMENTS.items():
        key = "Fleet | " + name
        old = bpy.data.materials.get(key)
        if old is not None:
            shop.palette[name] = old
            continue
        m = bpy.data.materials.new(key)
        m.use_nodes = True
        m.diffuse_color = (*color, 0.218 if kind == "glass" else 1.0)
        m.roughness = rough
        m.metallic = metal
        m["cp_kind"] = kind
        m["cp_glow"] = emission[0] if emission else 0.0
        shader = m.node_tree.nodes.get("Principled BSDF")
        pins = shader.inputs
        pins["Base Color"].default_value = (*color, 1.0)
        pins["Metallic"].default_value = metal
        pins["Roughness"].default_value = rough
        if kind in ("paint", "glass"):
            pins["Coat Weight"].default_value = 0.514
            pins["Coat Roughness"].default_value = 0.142
        if kind == "glass":
            pins["Alpha"].default_value = 0.231
        if kind == "glow":
            pins["Emission Color"].default_value = (*color, 1.0)
            pins["Emission Strength"].default_value = emission[0]
        if kind in ("rubber", "cloth", "metal"):
            nodes = m.node_tree.nodes
            link = m.node_tree.links.new
            tex = nodes.new("ShaderNodeTexCoord")
            tex.location = (-801, 114)
            noise = nodes.new("ShaderNodeTexNoise")
            noise.location = (-566, 161)
            noise.inputs["Scale"].default_value = 336.0 if kind == "cloth" else 199.0
            noise.inputs["Detail"].default_value = 2.0
            link(tex.outputs["Object"], noise.inputs["Vector"])
            bump = nodes.new("ShaderNodeBump")
            bump.location = (-307, -114)
            bump.inputs["Strength"].default_value = 0.063 if kind == "metal" else 0.226
            bump.inputs["Distance"].default_value = (
                0.000047 if kind == "metal" else 0.000614
            )
            link(noise.outputs["Fac"], bump.inputs["Height"])
            link(bump.outputs[0], pins["Normal"])
        shop.palette[name] = m


def wordmark(b, length, color="ivory"):
    """Emboss the display alphabet used at the library reception desk."""
    from campus_library import strokes
    from campus_geom import offset_path

    glyphs = [strokes(c) for c in "DODAIOS"]
    scale = length / (sum(w for w, _ in glyphs) + 0.291 * (len(glyphs) - 1))
    start = -length * 0.5
    for width, parts in glyphs:
        for i, (path, loop) in enumerate(parts):
            offset = offset_path(path, 1.0, loop=loop)
            rings = []
            for a, c in zip(path, offset):
                base = a * scale
                rings.append(
                    [
                        (start + p.x, -y - i * 0.0004, p.y - scale * 0.5)
                        for dx, y in (
                            (-0.058 * scale, 0.0),
                            (0.058 * scale, 0.0),
                            (0.058 * scale, 0.004),
                            (-0.058 * scale, 0.004),
                        )
                        for p in (base + (c - a) * dx,)
                    ]
                )
            if loop:
                rings.append(rings[0])
            b.stack(rings, color, caps=not loop)
        start += (width + 0.291) * scale


def fairing(b, sections, key):
    rings = []
    normals = []
    profile = corners(7)
    for i, (z, x, w, d, r) in enumerate(sections):
        previous = sections[max(0, i - 1)]
        nxt = sections[min(i + 1, len(sections) - 1)]
        rise = nxt[0] - previous[0]
        grow_x = nxt[2] - previous[2]
        grow_y = nxt[3] - previous[3]
        drift = nxt[1] - previous[1]
        ring = []
        norm = []
        for q, s, u, a in profile:
            ring.append((x + q * (w * 0.5 - r) + u * r, s * (d * 0.5 - r) + a * r, z))
            if i == 0 or i == len(sections) - 1:
                norm.append((0, 0, -1 if i == 0 else 1))
            else:
                norm.append(
                    (
                        u * rise,
                        a * rise,
                        -u * drift - 0.5 * (abs(u) * grow_x + abs(a) * grow_y),
                    )
                )
        rings.append(ring)
        normals.append(norm)
    b.stack(rings, key, normals)


def tire(b, side):
    """Crowned pneumatic tread with chevron blocks, exposed lug nuts and spokes."""
    with b.at(rot=RXN if side > 0 else RX):
        b.lathe(
            (0, 0, 0),
            [
                (-0.103, 0.172),
                (-0.109, 0.206),
                (-0.109, 0.233),
                (-0.101, 0.261),
                (-0.084, 0.286),
                (-0.068, 0.296),
                (-0.041, 0.297),
                (-0.037, 0.292),
                (-0.031, 0.292),
                (-0.026, 0.298),
                (0.026, 0.298),
                (0.031, 0.292),
                (0.037, 0.292),
                (0.041, 0.297),
                (0.068, 0.296),
                (0.084, 0.286),
                (0.101, 0.261),
                (0.109, 0.233),
                (0.109, 0.206),
                (0.103, 0.172),
            ],
            "carbon",
            n=48,
        )
        for k in range(40):
            angle = tau * k / 40
            for sign in (-1, 1):
                # Radial lug height is capped at the surveyed rolling circle.
                width = 0.0148
                pts = []
                for radius in (0.289, RADIUS):
                    ring = []
                    for a, z in (
                        (-width, 0.006),
                        (-width, 0.070),
                        (width, 0.070),
                        (width, 0.006),
                    ):
                        theta = angle + a + z * 0.552 * sign
                        r = radius - (0.004 if z > 0.049 else 0.0)
                        ring.append((r * cos(theta), r * sin(theta), z * sign))
                    pts.append(ring if sign < 0 else ring[::-1])
                b.stack(pts, "rubber")
        for r in (0.216, 0.267):
            loop = [
                v(
                    r * cos(tau * k / 44),
                    r * sin(tau * k / 44),
                    0.108 if r < 0.24 else 0.097,
                )
                for k in range(45)
            ]
            b.tube(loop, 0.0021, "rubber", n=5)
        b.cyl((0, 0, 0.099), 0.183, 0.029, "stud", n=36, b=0.004)
        b.cyl((0, 0, 0.114), 0.169, 0.009, "ink", n=36, b=0.003)
        b.lathe(
            (0, 0, 0),
            [
                (0.092, 0.153),
                (0.101, 0.165),
                (0.109, 0.178),
                (0.117, 0.182),
                (0.122, 0.179),
                (0.124, 0.166),
                (0.119, 0.154),
                (0.103, 0.148),
                (0.101, 0.142),
            ],
            "alloy",
            n=32,
            caps=False,
        )
        b.cyl((0, 0, 0.114), 0.141, 0.014, "dark", n=32, b=0.004)
        for k in range(8):
            with b.at(rot=tau * k / 8):
                b.box(
                    (0.109, 0.003, 0.126),
                    (0.108, 0.029, 0.026),
                    "alloy",
                    0.012,
                    0.004,
                    n=2,
                    rot=0.193,
                )
                b.box(
                    (0.116, 0.007, 0.139),
                    (0.061, 0.007, 0.004),
                    "stud",
                    0.003,
                    n=1,
                    rot=0.193,
                )
                b.cyl((0.138, -0.036, 0.123), 0.008, 0.011, "ink", n=8)
        b.cyl((0, 0, 0.131), 0.077, 0.036, "stud", n=24, b=0.005)
        b.cyl((0, 0, 0.153), 0.041, 0.018, "papaya", n=20, b=0.005)
        b.cyl((0, 0, 0.163), 0.026, 0.009, "charcoal", n=20, b=0.002)
        for j in range(6):
            with b.at(rot=tau * j / 6):
                b.cyl((0.057, 0, 0.152), 0.011, 0.016, "alloy", n=6, b=0.002)
                b.cyl((0.057, 0, 0.1604), 0.004, 0.003, "ink", n=6)
        for j in range(4):
            with b.at(rot=tau * j / 4 + 0.37):
                b.box((0.245, 0, 0.106), (0.011, 0.046, 0.004), "gray", 0.002, n=1)


def arch(b, side):
    # A swept quarter-rolled moulding with a dark inward liner.
    for coat, r0, r1, edge, y, key in (
        (0, 0.323, 0.352, 0.014, 0.714, "charcoal"),
        (1, 0.351, 0.387, 0.011, 0.694, "papaya"),
    ):
        rows = []
        norms = []
        for j in range(29):
            a = (-0.097 + 1.194 * j / 28) * pi
            ring = []
            normal = []
            for sx, sy, u, w in corners(2):
                r = (r0 + r1) * 0.5 + sx * ((r1 - r0) * 0.5 - edge) + edge * u
                yy = (0.411 + y) * 0.5 + sy * ((y - 0.411) * 0.5 - edge) + edge * w
                ring.append((r * cos(a), yy * side, r * sin(a)))
                normal.append((u * cos(a), w * side, u * sin(a)))
            rows.append(ring if side > 0 else ring[::-1])
            norms.append(normal if side > 0 else normal[::-1])
        b.stack(rows, key, norms)
    for k in range(5):
        a = (0.064 + 0.214 * k) * pi
        b.socket(
            (0.34 * cos(a), 0.716 * side, 0.34 * sin(a)),
            0.009,
            rot=RXN if side > 0 else RX,
            n=8,
        )


def chassis(b):
    b.box((0, 0, 0.222), (3.638, 0.861, 0.223), "dark", 0.142, 0.022, n=5)
    b.box((0, 0, 0.126), (3.531, 0.769, 0.086), "steel", 0.078, 0.017, n=4)
    for axial in (FRONT, REAR):
        b.cyl((axial, 0, RADIUS), 0.049, 1.116, "stud", rot=RX, b=0.006)
        for side in (-1, 1):
            with b.at((axial, 0, RADIUS)):
                arch(b, side)
            b.box(
                (axial - 0.391, 0.581 * side, 0.214),
                (0.027, 0.237, 0.217),
                "carbon",
                0.011,
                0.004,
                n=2,
                rot=(0, -0.116, 0),
            )
    b.box((0.025, 0, 0.352), (3.412, 0.853, 0.076), "frame", 0.039, 0.009, n=4)
    b.box((0.016, 0, 0.336), (1.788, 1.308, 0.094), "papaya", 0.107, 0.018, n=5)
    b.box((0.023, 0, 0.382), (1.781, 1.271, 0.024), "carbon", 0.072, 0.008, n=4)
    # Forward toe pad butts against the carbon footwell with a 2 mm seam.
    b.box((1.032, 0, 0.346), (0.233, 0.712, 0.096), "rubber", 0.038, 0.009, n=4)
    for s in (-1, 1):
        with b.at((0, 0, 0), pi if s > 0 else 0.0):
            b.panel(
                (0, -0.654, 0.304), (1.713, 0.039, 0.126), "charcoal", 0.034, 0.009, n=4
            )
            b.panel(
                (0, -0.678, 0.311), (1.624, 0.017, 0.031), "gold", 0.011, 0.004, n=2
            )
            b.box((0, -0.673, 0.241), (1.518, 0.149, 0.053), "stud", 0.046, 0.009, n=4)
            for i in range(-10, 11):
                b.box(
                    (i * 0.065, -0.699, 0.269),
                    (0.036, 0.076, 0.008),
                    "carbon",
                    0.011,
                    0.002,
                    n=1,
                )
    for sign in (-1, 1):
        x = 1.797 * sign
        b.box(
            (x, 0, 0.319), (0.258, 1.328, 0.237), "charcoal", 0.094, 0.033, n=6, roll=3
        )
        b.box((x, 0, 0.228), (0.301, 1.252, 0.056), "stud", 0.079, 0.012, n=4)
        b.box((x, 0, 0.376), (0.278, 1.269, 0.032), "flame", 0.086, 0.009, n=4)
        for y in (-0.484, 0.484):
            b.box(
                (1.907 * sign, y, 0.292),
                (0.097, 0.154, 0.174),
                "carbon",
                0.023,
                0.008,
                n=3,
            )
            b.socket((1.956 * sign, y, 0.307), 0.016, rot=RY if sign > 0 else RYN, n=10)
        b.box(
            (1.935 * sign, 0, 0.309), (0.017, 0.441, 0.122), "alloy", 0.007, 0.003, n=2
        )
        b.box(
            (1.947 * sign, 0, 0.309), (0.012, 0.416, 0.101), "frame", 0.005, 0.002, n=2
        )
        with b.at((1.955 * sign, 0, 0.311), pi * 0.5 * sign):
            wordmark(b, 0.337, "ivory")


def nose(b):
    fairing(
        b,
        [
            (0.242, 1.418, 0.822, 0.671, 0.149),
            (0.311, 1.436, 0.917, 0.789, 0.186),
            (0.596, 1.466, 0.897, 0.838, 0.173),
            (0.737, 1.439, 0.904, 0.932, 0.204),
            (0.814, 1.412, 0.845, 0.885, 0.231),
            (0.817, 1.396, 0.699, 0.738, 0.171),
        ],
        "flame",
    )
    fairing(
        b,
        [
            (0.657, 1.427, 0.812, 1.123, 0.192),
            (0.682, 1.418, 0.871, 1.261, 0.219),
            (0.736, 1.411, 0.912, 1.328, 0.232),
            (0.823, 1.374, 0.893, 1.351, 0.222),
            (0.887, 1.331, 0.855, 1.327, 0.216),
            (0.918, 1.313, 0.829, 1.264, 0.232),
            (0.941, 1.298, 0.746, 1.156, 0.264),
            (0.944, 1.298, 0.701, 1.115, 0.253),
        ],
        "papaya",
    )
    b.box((1.28, 0, 0.941), (0.737, 0.821, 0.014), "flame", 0.128, 0.004, n=6)
    b.box((1.28, 0, 0.951), (0.697, 0.781, 0.019), "papaya", 0.117, 0.005, n=5)
    b.box((1.253, 0, 0.961), (0.294, 0.249, 0.011), "frame", 0.039, 0.004, n=4)
    for k in range(7):
        b.box(
            (1.253, (k - 3) * 0.031, 0.969), (0.264, 0.014, 0.006), "stud", 0.004, n=1
        )
    b.box((1.856, 0, 0.563), (0.132, 0.814, 0.279), "charcoal", 0.044, 0.018, n=4)
    with b.at((1.924, 0, 0.569), pi * 0.5):
        b.panel((0, 0, 0), (0.719, 0.029, 0.223), "ink", 0.037, 0.006, n=4)
        for k in range(16):
            b.panel(
                ((k - 7.5) * 0.041, -0.021, 0.001),
                (0.019, 0.011, 0.158),
                "stud",
                0.007,
                0.003,
                n=2,
            )
        b.panel((0, -0.024, 0), (0.214, 0.046, 0.051), "alloy", 0.024, 0.007, n=3)
    for sign in (-1, 1):
        with b.at((1.823, 0.453 * sign, 0.751), pi * 0.5 + 0.329 * sign):
            b.panel(
                (0, 0, 0), (0.326, 0.169, 0.175), "charcoal", 0.054, 0.024, n=5, roll=2
            )
            b.panel((0, -0.093, 0), (0.278, 0.033, 0.136), "ink", 0.044, 0.011, n=4)
            for x in (-0.077, 0.026):
                b.cyl((x, -0.114, 0.002), 0.046, 0.028, "alloy", rot=RX, n=20, b=0.006)
                b.cyl((x, -0.131, 0.002), 0.034, 0.009, "beam", rot=RX, n=16, b=0.003)
            b.panel(
                (0.106, -0.112, 0), (0.024, 0.022, 0.093), "marker", 0.009, 0.004, n=2
            )
        b.box(
            (1.337, sign * 0.669, 0.804),
            (0.403, 0.017, 0.041),
            "custard",
            0.007,
            0.003,
            n=2,
        )
        b.box(
            (1.441, sign * 0.684, 0.793),
            (0.104, 0.012, 0.018),
            "marker",
            0.005,
            0.002,
            n=2,
        )
        b.box(
            (1.746, sign * 0.432, 0.528),
            (0.166, 0.153, 0.177),
            "stud",
            0.063,
            0.017,
            n=4,
        )
        b.box(
            (1.709, 0.544 * sign, 0.443),
            (0.206, 0.146, 0.131),
            "flame",
            0.048,
            0.017,
            n=3,
        )
    # Instrument brow and compact front wind deflector.
    b.box(
        (0.988, 0, 0.933), (0.273, 1.092, 0.218), "charcoal", 0.069, 0.026, n=5, roll=2
    )
    with b.at((0.842, DRIVER_Y, 0.959), RYN):
        b.box((0, 0, 0), (0.153, 0.263, 0.041), "stud", 0.024, 0.006, n=3)
        b.box((0, 0, 0.021), (0.131, 0.231, 0.011), "ink", 0.014, 0.004, n=3)
        for k, col in enumerate(("aqua", "aqua", "aqua", "aqua", "gold", "marker")):
            b.box(
                (0.01, (k - 2.5) * 0.031, 0.029),
                (0.043 + 0.012 * k, 0.019, 0.004),
                col,
                0.004,
                n=1,
            )
    for y in (0.127, 0.214, 0.301):
        b.cyl((0.854, y, 0.983), 0.024, 0.041, "dark", n=12, rot=RY, b=0.003)
        b.cyl(
            (0.834, y, 0.983),
            0.016,
            0.008,
            "marker" if y > 0.28 else "teal",
            n=10,
            rot=RY,
        )
    for s in (-1, 1):
        y = s * 0.536
        b.beam(
            (1.133, y, 0.912),
            (1.007, y, 1.357),
            0.042,
            0.059,
            "stud",
            r=0.009,
            bv=0.003,
        )
        b.tube(
            bezier(
                (1.024, y, 1.249),
                (0.978, y, 1.269),
                (0.916, y * 1.214, 1.232),
                (0.873, y * 1.238, 1.291),
            ),
            0.013,
            "frame",
            n=8,
        )
        with b.at((0.875, y * 1.238, 1.332), (0.0, -0.154, 0.154 * s)):
            b.box((0, 0, 0), (0.056, 0.178, 0.124), "charcoal", 0.024, 0.019, n=3)
            b.box((-0.028, 0, 0), (0.014, 0.144, 0.097), "chrome", 0.006, 0.004, n=2)
        b.box((1.081, y, 0.953), (0.178, 0.088, 0.054), "alloy", 0.018, 0.007, n=3)
    b.box(
        (1.069, 0, 1.136),
        (0.019, 1.058, 0.464),
        "lens",
        0.008,
        0.005,
        n=3,
        rot=(0, -0.277, 0),
    )
    b.box((1.003, 0, 1.365), (0.044, 1.117, 0.029), "stud", 0.014, 0.006, n=3)


def cockpit(b):
    with b.at((SEAT, DRIVER_Y, FLOOR)):
        b.box((-0.009, 0, 0.176), (0.429, 0.536, 0.352), "frame", 0.058, 0.017, n=4)
        b.box((0.016, 0, 0.353), (0.454, 0.551, 0.069), "alloy", 0.071, 0.014, n=4)
        b.box(
            (0.014, 0, 0.407),
            (0.497, 0.554, 0.106),
            "carbon",
            0.103,
            0.041,
            n=6,
            roll=3,
        )
        b.box((0.053, 0, 0.431), (0.376, 0.414, 0.061), "saddle", 0.078, 0.024, n=4)
        for s in (-1, 1):
            b.box(
                (-0.208, s * 0.174, 0.583),
                (0.041, 0.046, 0.427),
                "stud",
                0.011,
                0.004,
                n=2,
                rot=(0, -0.18, 0),
            )
            b.box(
                (0.047, s * 0.243, 0.453),
                (0.383, 0.079, 0.084),
                "carbon",
                0.033,
                0.021,
                n=3,
            )
        with b.at((-0.208, 0, 0.684), (0, -0.159, 0)):
            b.box((0, 0, 0), (0.131, 0.55, 0.561), "charcoal", 0.057, 0.031, n=6)
            b.box((0.058, 0, 0.003), (0.096, 0.492, 0.516), "saddle", 0.044, 0.031, n=5)
            for sign in (-1, 1):
                b.box(
                    (0.091, 0.221 * sign, 0),
                    (0.093, 0.082, 0.459),
                    "carbon",
                    0.034,
                    0.024,
                    n=4,
                )
            for j in range(6):
                b.box((0.106, 0.0, 0.144 - j * 0.059), (0.003, 0.302, 0.006), "black")
        # A steep wheel permits full leg clearance in the short footwell.
        column = v(0.452, 0, 0.922)
        axis = v(-0.778, 0, 0.629).normalized()
        tangent = v(0.629, 0, 0.778).normalized()
        across = v(0.0, 1.0, 0.0)
        b.rod(column - axis * 0.339, column, 0.036, "stud", n=16, lip=0.006)
        b.rod(
            column - axis * 0.126,
            column - axis * 0.039,
            0.043,
            "alloy",
            n=16,
            lip=0.005,
        )
        wheel = [
            column + 0.198 * (across * cos(tau * j / 44) + tangent * sin(tau * j / 44))
            for j in range(45)
        ]
        b.tube(wheel, 0.0175, "carbon", n=10)
        for k in range(3):
            ang = pi * 0.137 + k * tau / 3.0
            direction = across * cos(ang) + tangent * sin(ang)
            b.rod(
                column - axis * 0.018, column + direction * 0.198, 0.016, "stud", n=10
            )
        b.rod(
            column - axis * 0.041,
            column + axis * 0.018,
            0.047,
            "charcoal",
            n=16,
            lip=0.007,
        )
        b.rod(column + axis * 0.018, column + axis * 0.022, 0.028, "papaya", n=16)
        for y in (-0.131, 0.131):
            b.box(
                (0.559, y, 0.033),
                (0.151, 0.106, 0.028),
                "rubber",
                0.014,
                0.004,
                n=3,
                rot=(0.0, -0.171, 0),
            )
    for sign in (-1, 1):
        s = 0.554 * sign
        b.box((0.506, s, 0.397), (0.689, 0.081, 0.033), "alloy", 0.023, 0.008, n=3)
        for i in range(12):
            b.box(
                (0.221 + 0.052 * i, s, 0.417),
                (0.013, 0.072, 0.011),
                "carbon",
                0.003,
                n=1,
            )
        with b.at((-0.121, s, 0.398)):
            b.cyl((0, 0, 0.531), 0.034, 1.064, "frame", n=12, b=0.005)
            b.cyl((0, 0, 0.127), 0.046, 0.251, "steel", n=12, b=0.004)
    b.rod(
        (-0.121, -0.557, 1.441), (-0.121, 0.557, 1.441), 0.035, "frame", n=12, lip=0.004
    )
    b.rod((-0.121, -0.526, 1.119), (-0.121, 0.526, 1.119), 0.019, "stud", n=10)
    with b.at((-0.121, 0.491, 1.444)):
        b.cyl((0, 0, 0.072), 0.026, 0.144, "alloy", n=14, b=0.003)
        b.cyl((0, 0, 0.154), 0.071, 0.053, "frame", n=18, b=0.006)
        b.cyl((0, 0, 0.222), 0.056, 0.109, "marker", n=20, b=0.009)
        for j in range(3):
            b.cyl((0, 0, 0.186 + 0.033 * j), 0.057, 0.006, "custard", n=18)
        b.cyl((0, 0, 0.281), 0.047, 0.012, "frame", n=16, b=0.004)
    # Near-side console and dead-man switch.
    with b.at((0.321, 0.354, 0.394)):
        b.box((0, 0, 0.221), (0.513, 0.238, 0.442), "charcoal", 0.063, 0.017, n=3)
        b.box((0, 0, 0.467), (0.518, 0.247, 0.061), "frame", 0.059, 0.017, n=3)
        b.cyl((0.104, 0, 0.516), 0.053, 0.032, "gold", n=16, b=0.004)
        b.cyl((0.104, 0, 0.547), 0.034, 0.049, "red", n=16, b=0.008)
        b.rod((-0.062, 0, 0.478), (-0.119, 0, 0.693), 0.014, "alloy", n=8)
        b.box((-0.119, 0, 0.698), (0.083, 0.068, 0.084), "carbon", 0.027, 0.023, n=4)


def cargo_deck(b):
    fairing(
        b,
        [
            (0.321, -0.988, 1.719, 0.716, 0.137),
            (0.367, -1.016, 1.766, 0.819, 0.156),
            (0.584, -1.012, 1.761, 0.838, 0.166),
            (0.679, -0.993, 1.821, 1.099, 0.168),
            (0.716, -0.99, 1.791, 1.134, 0.129),
        ],
        "flame",
    )
    b.box(
        (-0.972, 0, 0.722), (1.858, 1.414, 0.108), "papaya", 0.124, 0.024, n=6, roll=2
    )
    b.box((-0.979, 0, 0.779), (1.768, 1.257, 0.029), "stud", 0.069, 0.009, n=4)
    for j in range(13):
        b.box(
            (-0.976, (j - 6) * 0.091, 0.794),
            (1.708, 0.039, 0.017),
            "carbon",
            0.011,
            0.005,
            n=2,
        )
    for s in (-1, 1):
        y = s * 0.653
        b.box((-0.961, y, 0.897), (1.787, 0.108, 0.328), "papaya", 0.039, 0.021, n=4)
        b.box((-0.961, y, 1.058), (1.806, 0.121, 0.064), "charcoal", 0.047, 0.015, n=4)
        b.box((-0.961, y, 1.085), (1.761, 0.111, 0.023), "alloy", 0.036, 0.006, n=3)
        b.panel(
            (-0.971, s * 0.711, 0.883),
            (1.724, 0.018, 0.039),
            "custard",
            0.009,
            0.003,
            n=2,
        )
        b.panel(
            (-0.987, s * 0.718, 0.894),
            (1.088, 0.024, 0.213),
            "charcoal",
            0.041,
            0.007,
            n=4,
        )
        with b.at((-0.991, s * 0.732, 0.894), 0.0 if s < 0 else pi):
            wordmark(b, 0.913)
        for x in (-1.716, -0.268):
            b.panel(
                (x, s * 0.711, 0.91), (0.091, 0.059, 0.161), "stud", 0.019, 0.005, n=2
            )
            b.panel(
                (x, s * 0.746, 0.924), (0.062, 0.021, 0.086), "alloy", 0.011, 0.004, n=2
            )
            b.cyl((x, s * 0.738, 0.862), 0.014, 0.104, "alloy", rot=RY, n=10, b=0.002)
        for x in (-1.607, -0.362):
            b.panel(
                (x, s * 0.723, 0.866),
                (0.078, 0.021, 0.041),
                "marker" if x > -0.5 else "lava",
                0.011,
                0.004,
                n=2,
            )
        b.box(
            (-0.546, s * 0.591, 0.528),
            (0.701, 0.158, 0.246),
            "charcoal",
            0.047,
            0.017,
            n=4,
        )
        b.panel(
            (-0.546, s * 0.678, 0.526),
            (0.634, 0.023, 0.196),
            "papaya",
            0.034,
            0.009,
            n=3,
        )
        for k in range(9):
            b.panel(
                (-0.748 + 0.052 * k, s * 0.691, 0.517),
                (0.023, 0.009, 0.093),
                "frame",
                0.009,
                n=2,
            )
        b.box(
            (-1.742, s * 0.592, 0.484),
            (0.188, 0.109, 0.297),
            "flame",
            0.042,
            0.019,
            n=3,
        )
        b.box(
            (-1.861, s * 0.483, 0.593),
            (0.111, 0.236, 0.153),
            "charcoal",
            0.048,
            0.019,
            n=4,
        )
        for i, col in enumerate(("lava", "lava", "marker")):
            b.cyl(
                (-1.926, s * (0.42 + 0.063 * i), 0.596),
                0.024,
                0.027,
                col,
                rot=RY,
                n=16,
                b=0.004,
            )
    b.box((-1.834, 0, 0.864), (0.103, 1.306, 0.366), "papaya", 0.036, 0.017, n=3)
    b.box((-1.843, 0, 1.045), (0.129, 1.322, 0.071), "frame", 0.037, 0.012, n=3)
    with b.at((-1.893, 0, 0.882), -pi / 2):
        wordmark(b, 0.717, "ivory")
    for s in (-1, 1):
        b.cyl((-1.896, s * 0.377, 0.729), 0.024, 0.267, "alloy", rot=RX, n=10, b=0.005)
    b.box((-0.119, 0, 0.907), (0.081, 1.291, 0.307), "charcoal", 0.027, 0.007, n=3)


def instrument_case(b):
    b.box((0, 0, 0.021), (0.641, 0.492, 0.043), "carbon", 0.049, 0.011, n=3)
    b.box((0, 0, 0.168), (0.667, 0.511, 0.297), "bluecase", 0.041, 0.017, n=4)
    b.box((0, 0, 0.291), (0.681, 0.523, 0.029), "seal", 0.049, 0.006, n=3)
    b.box((0, 0, 0.356), (0.681, 0.523, 0.093), "bluecase", 0.049, 0.014, n=4)
    for i in range(-2, 3):
        b.box((i * 0.101, 0, 0.401), (0.061, 0.381, 0.021), "stud", 0.017, 0.006, n=2)
    for s in (-1, 1):
        b.tube(
            [
                (s * 0.282, -0.141, 0.088),
                (s * 0.342, -0.141, 0.081),
                (s * 0.342, 0.141, 0.081),
                (s * 0.282, 0.141, 0.088),
            ],
            0.012,
            "alloy",
            n=8,
        )
        for x in (-0.194, 0.194):
            b.panel(
                (x, s * 0.263, 0.29), (0.076, 0.046, 0.128), "alloy", 0.011, 0.003, n=2
            )
            b.panel(
                (x, s * 0.289, 0.291), (0.054, 0.012, 0.079), "charcoal", 0.005, n=2
            )
        b.panel((0, s * 0.261, 0.178), (0.173, 0.009, 0.078), "sheet", 0.014, n=2)
        for j in range(9):
            b.panel(
                (-0.057 + j * 0.014, s * 0.269, 0.179),
                (0.006 if j % 2 else 0.009, 0.009, 0.05),
                "ink",
            )
    b.tube(
        [
            (-0.116, -0.02, 0.413),
            (-0.116, -0.02, 0.467),
            (0.116, -0.02, 0.467),
            (0.116, -0.02, 0.413),
        ],
        0.012,
        "alloy",
        n=8,
    )
    b.rod(
        (-0.071, -0.02, 0.468), (0.071, -0.02, 0.468), 0.019, "carbon", n=10, lip=0.006
    )


def parcel(b, w, d, h):
    b.box((0, 0, h * 0.5), (w, d, h), "kraft", 0.011, 0.004, n=2)
    b.box((0, 0, h - 0.021), (w + 0.009, d + 0.009, 0.067), "linen", 0.009, 0.003, n=2)
    for x in (-w * 0.279, w * 0.279):
        b.box((x, 0, h + 0.016), (0.027, d + 0.013, 0.009), "ivory", 0.004, n=1)
        for s in (-1, 1):
            b.box(
                (x, s * (d * 0.5 + 0.006), h * 0.5), (0.027, 0.007, h + 0.039), "ivory"
            )
    b.box((0, -0.021, h + 0.013), (w * 0.393, d * 0.432, 0.006), "sheet")
    for i in range(12):
        b.box(
            (-0.071 + 0.012 * i, -0.039, h + 0.017),
            (0.006 if i % 2 else 0.009, 0.071, 0.003),
            "black",
        )
    b.box((0, 0.027, h + 0.017), (0.127, 0.014, 0.002), "ocean")
    b.box((0, 0.048, h + 0.017), (0.071, 0.006, 0.003), "orange")


def loadout(b):
    with b.at((-0.598, -0.289, 0.801)):
        instrument_case(b)
    with b.at((-0.609, 0.292, 0.801)):
        parcel(b, 0.713, 0.527, 0.342)
    with b.at((-1.362, 0.194, 0.801)):
        parcel(b, 0.738, 0.683, 0.246)
        with b.at((0, 0, 0.268), 0.029):
            parcel(b, 0.671, 0.592, 0.167)
    with b.at((-1.382, -0.376, 0.823)):
        b.box((0, 0, 0.083), (0.696, 0.337, 0.181), "gray", 0.043, 0.009, n=3)
        b.box((0, 0, 0.171), (0.646, 0.291, 0.037), "ink", 0.023, 0.008, n=3)
        for j, m in enumerate(("ivory", "yellow", "ivory", "red", "blue")):
            x = (j - 2) * 0.119
            h = 0.243 if j % 2 else 0.194
            b.cyl((x, 0, 0.166 + h * 0.5), 0.053, h, "alloy", n=16, b=0.007)
            b.cyl((x, 0, 0.166 + h * 0.53), 0.054, 0.116, m, n=16, b=0.002)
            b.cyl((x, 0, 0.166 + h + 0.011), 0.033, 0.022, "frame", n=12, b=0.005)
            b.cyl((x, 0, 0.166 + h + 0.032), 0.019, 0.026, "alloy", n=12, b=0.003)
    # A retaining strap crosses the two stacks with a stamped buckle.
    for y in (-0.552, 0.522):
        b.tube(
            [(-1.361, y, 0.902), (-1.361, y, 1.061), (-1.361, y * 0.548, 1.267)],
            0.011,
            "custard",
            n=8,
        )
    b.box((-1.361, 0.031, 1.271), (0.043, 0.748, 0.016), "custard", 0.011, 0.003, n=2)
    b.box((-1.361, -0.213, 1.283), (0.063, 0.097, 0.021), "alloy", 0.016, 0.005, n=3)


def build():
    """The host moves this whole library along the aisle and spins its four tire pivots."""
    from tug_pilot import chauffeur

    shop = Shop()
    paint(shop)
    shop.section("Campus tug")
    for name, builder in (
        ("Tug | backbone", chassis),
        ("Tug | prow", nose),
        ("Tug | controls", cockpit),
        ("Tug | pickup", cargo_deck),
        ("Tug | deliveries", loadout),
    ):
        shop.instance(name, xf(), builder)
    for x, label in ((FRONT, "f"), (REAR, "r")):
        for side, letter in ((1, "l"), (-1, "r")):
            key = label + letter
            pivot = shop.anchor(
                "Axle_" + key, xf((x, side * OFFSET, RADIUS)), move="tire_" + key
            )
            wheel = shop.instance("Tug | tire " + letter, xf(), lambda b: tire(b, side))
            wheel.parent = pivot
            wheel.matrix_parent_inverse = Matrix.Identity(4)
            wheel.matrix_basis = Matrix.Identity(4)
    chauffeur(shop, SEAT, DRIVER_Y, FLOOR)
    shop.section("Tug guide")
    for k in range(STEPS + 1):
        shop.anchor(f"Van_{k:03}", xf(((k / STEPS - 0.5) * LENGTH, LANE, 0.0)))
