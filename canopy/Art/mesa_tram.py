"""Two counter-running observation cars and their cliff-edge terminal structures."""

from math import atan, pi
from mathutils import Matrix

from mesa_base import LOW, HIGH, YAW, SPAN, LOOP, GAUGE, SADDLE, rope_height, tram
from stations_kit import RX, RY, xf, corners


def wrap(b, levels, key, cap=False):
    """Compound radiused aluminium forms and curved glazing on a common section."""
    rings = []
    normals = []
    profile = corners(7)
    for i, (z, w, d, r) in enumerate(levels):
        lower = levels[max(0, i - 1)]
        upper = levels[min(i + 1, len(levels) - 1)]
        rise = upper[0] - lower[0]
        grow = (upper[1] - lower[1] + upper[2] - lower[2]) * 0.25
        ring = []
        norm = []
        for x, y, u, q in profile:
            ring.append((x * (w * 0.5 - r) + u * r, y * (d * 0.5 - r) + q * r, z))
            if cap and i in (0, len(levels) - 1):
                norm.append((0, 0, -1 if i == 0 else 1))
            else:
                norm.append((u * rise, q * rise, -grow))
        rings.append(ring)
        normals.append(norm)
    b.stack(rings, key, normals, caps=cap)


def body(b, color):
    wrap(
        b,
        [
            (-0.303, 3.584, 1.799, 0.389),
            (-0.282, 3.851, 1.984, 0.428),
            (-0.232, 4.061, 2.148, 0.462),
            (-0.171, 4.242, 2.276, 0.456),
            (-0.116, 4.358, 2.352, 0.426),
            (-0.082, 4.397, 2.391, 0.412),
            (-0.021, 4.409, 2.401, 0.41),
            (-0.014, 4.321, 2.325, 0.384),
        ],
        "frame",
        True,
    )
    b.box((0, 0, -0.013), (4.301, 2.321, 0.026), "seal", 0.382, 0.006, n=6)
    wrap(
        b,
        [
            (-0.099, 4.379, 2.379, 0.407),
            (-0.043, 4.447, 2.437, 0.409),
            (0.031, 4.479, 2.473, 0.427),
            (0.165, 4.48, 2.478, 0.434),
            (0.431, 4.448, 2.462, 0.42),
            (0.545, 4.416, 2.428, 0.412),
        ],
        color,
    )
    wrap(
        b,
        [
            (0.527, 4.424, 2.439, 0.413),
            (0.556, 4.433, 2.447, 0.418),
            (0.596, 4.432, 2.446, 0.419),
            (0.606, 4.394, 2.417, 0.415),
        ],
        "frame",
    )
    wrap(
        b,
        [
            (0.602, 4.385, 2.401, 0.409),
            (0.647, 4.393, 2.416, 0.409),
            (2.071, 4.319, 2.369, 0.398),
            (2.136, 4.291, 2.336, 0.379),
        ],
        "window",
    )
    wrap(
        b,
        [
            (2.105, 4.334, 2.374, 0.397),
            (2.166, 4.340, 2.378, 0.397),
            (2.219, 4.404, 2.405, 0.389),
        ],
        "frame",
    )
    wrap(
        b,
        [
            (2.201, 4.376, 2.387, 0.405),
            (2.229, 4.502, 2.509, 0.437),
            (2.289, 4.529, 2.546, 0.433),
            (2.368, 4.523, 2.535, 0.453),
            (2.422, 4.471, 2.498, 0.441),
            (2.467, 4.309, 2.336, 0.469),
            (2.500, 3.976, 2.113, 0.454),
            (2.502, 3.783, 1.971, 0.487),
        ],
        "pearl",
        True,
    )
    wrap(b, [(0.099, 4.484, 2.482, 0.435), (0.141, 4.485, 2.486, 0.436)], "pearl")
    wrap(b, [(2.309, 4.536, 2.552, 0.446), (2.337, 4.532, 2.55, 0.447)], color)
    # Double sliding doors and narrow outer pillars. The eye-level line is clear.
    for sign in (-1, 1):
        for x in (-1.768, -0.703, 0.703, 1.768):
            b.beam(
                (x, sign * 1.206, 0.524),
                (x * 0.977, sign * 1.172, 2.18),
                0.067,
                0.083,
                "frame",
                r=0.015,
                bv=0.003,
                n=2,
            )
        for x in (-0.726, 0.0, 0.726):
            b.box(
                (x, sign * 1.224, 1.167),
                (0.052 if x else 0.063, 0.087, 2.152),
                "frame",
                0.014,
                0.004,
                n=2,
            )
            b.box((x, sign * 1.271, 1.175), (0.021, 0.012, 2.104), "alum", 0.004, n=1)
        b.panel(
            (0, sign * 1.232, 0.057), (1.593, 0.121, 0.121), "alum", 0.014, 0.004, n=2
        )
        b.panel(
            (0, sign * 1.239, 2.137), (1.593, 0.102, 0.107), "frame", 0.013, 0.004, n=2
        )
        for side in (-1, 1):
            b.panel(
                (side * 0.346, sign * 1.252, 0.344),
                (0.646, 0.029, 0.357),
                color,
                0.021,
                0.006,
            )
            b.cyl(
                (side * 0.582, sign * 1.266, 0.867), 0.016, 0.387, "alum", n=10, b=0.004
            )
            for z in (0.726, 1.017):
                b.cyl(
                    (side * 0.582, sign * 1.238, z), 0.014, 0.065, "alum", n=10, rot=RX
                )
            b.panel((side * 0.558, sign * 1.271, 0.434), (0.113, 0.012, 0.014), "guide")
        # Passenger benches face one another across a clear standing area.
        with b.at((sign * 1.534, 0, 0)):
            b.box((0, 0, 0.183), (0.413, 1.706, 0.366), "frame", 0.109, 0.021, n=4)
            b.box(
                (0, 0, 0.404), (0.554, 1.864, 0.122), "seat", 0.118, 0.047, n=5, roll=3
            )
            b.box(
                (sign * 0.306, 0, 0.683),
                (0.131, 1.873, 0.668),
                "seat",
                0.065,
                0.047,
                n=5,
                roll=2,
                rot=(0, 0.104 * sign, 0),
            )
            b.box(
                (sign * 0.321, 0, 1.034),
                (0.108, 1.791, 0.051),
                "cedar",
                0.041,
                0.014,
                n=4,
            )
            for y in (-0.428, 0, 0.428):
                b.box((0, y, 0.465), (0.408, 0.006, 0.003), "cedar", 0.002, n=1)
            for y in (-0.871, 0.871):
                b.rod(
                    (-0.303 * sign, y, 0.431),
                    (-0.303 * sign, y, 2.206),
                    0.018,
                    "alum",
                    n=12,
                )
        b.box(
            (0, sign * 0.787, 2.196), (3.778, 0.102, 0.034), "halo", 0.037, 0.009, n=3
        )
        b.rod(
            (-1.756, sign * 0.914, 2.118),
            (1.756, sign * 0.914, 2.118),
            0.018,
            "alum",
            n=10,
        )
        for x in (-0.887, 0.887):
            b.rod(
                (x, sign * 0.914, 2.117), (x, sign * 0.914, 2.222), 0.014, "frame", n=8
            )
        b.box(
            (sign * 2.235, 0, 0.348), (0.071, 0.869, 0.164), "frame", 0.027, 0.007, n=3
        )
        for y in (-0.332, 0.332):
            b.cyl(
                (sign * 2.278, y, 0.353),
                0.043,
                0.029,
                "signal" if sign < 0 else "guide",
                n=14,
                b=0.006,
                rot=RY,
            )
        # Horizontal lower roller-skate graphic, cut from ivory enamel.
        for s in (-1, 1):
            for j in range(3):
                with b.at(
                    (sign * (1.231 + j * 0.139), s * 1.236, 0.368), (0, 0.336 * sign, 0)
                ):
                    b.box(
                        (0, 0, 0),
                        (0.049, 0.016, 0.167 - 0.026 * j),
                        "pearl",
                        0.007,
                        0.003,
                        n=2,
                    )
        b.box(
            (sign * 1.184, 0, 2.536), (0.923, 1.271, 0.086), "alum", 0.118, 0.018, n=3
        )
        for j in range(9):
            b.box(
                (sign * 1.184, (j - 4) * 0.123, 2.581),
                (0.766, 0.076, 0.017),
                "frame",
                0.017,
                0.005,
                n=2,
            )
    b.box((0, 0, 2.173), (0.427, 0.681, 0.094), "pearl", 0.076, 0.019, n=3)
    b.box((0, 0, 2.121), (0.356, 0.556, 0.014), "halo", 0.059, 0.004, n=3)


def hanger(b):
    b.box((0, 0, 2.537), (1.286, 1.157, 0.116), "frame", 0.115, 0.027, n=5)
    b.box((0, 0, 2.626), (0.649, 0.811, 0.137), "alum", 0.061, 0.014, n=4)
    for side in (-1, 1):
        for q in (-1, 1):
            b.socket((side * 0.518, q * 0.419, 2.604), 0.043, mat="alum", n=10)
            b.beam(
                (q * 0.375, side * 0.397, 2.62),
                (q * 0.172, side * 0.211, 3.124),
                0.088,
                0.099,
                "cable",
                r=0.014,
                bv=0.004,
                n=2,
            )
        b.beam(
            (0, 0.241 * side, 2.671),
            (0, 0.154 * side, 4.094),
            0.226,
            0.104,
            "alum",
            r=0.034,
            bv=0.008,
            n=3,
        )
        b.box(
            (0, 0.216 * side, 3.314), (0.146, 0.041, 0.641), "frame", 0.016, 0.005, n=2
        )
    for z in (2.733, 3.051, 4.042):
        b.cyl((0, 0, z), 0.114, 0.662, "frame", rot=RX, n=16, b=0.017)
        for side in (-1, 1):
            b.cyl((0, 0.342 * side, z), 0.071, 0.041, "gold", rot=RX, n=10, b=0.006)
    slope = atan((HIGH.z - LOW.z) / SPAN)
    with b.at((0, 0, SADDLE), (0, -slope, 0)):
        b.box((0, 0, -0.282), (1.063, 0.617, 0.151), "frame", 0.039, 0.016, n=3)
        for side in (-1, 1):
            b.box(
                (0, side * 0.421, 0.079),
                (1.166, 0.089, 0.37),
                "alum",
                0.021,
                0.009,
                n=2,
            )
            b.box(
                (0, side * 0.394, -0.183),
                (0.662, 0.139, 0.366),
                "frame",
                0.023,
                0.008,
                n=2,
            )
            b.panel(
                (0, side * 0.466, 0.102), (0.883, 0.011, 0.078), "safety", 0.006, n=2
            )
            for x in (-0.322, 0.322):
                b.cyl(
                    (x, side * 0.259, 0.169),
                    0.139,
                    0.191,
                    "seal",
                    rot=RX,
                    n=20,
                    b=0.013,
                )
                b.cyl(
                    (x, side * 0.259, 0.169),
                    0.105,
                    0.478,
                    "alum",
                    rot=RX,
                    n=16,
                    b=0.008,
                )
                b.cyl(
                    (x, side * 0.511, 0.169),
                    0.057,
                    0.042,
                    "frame",
                    rot=RX,
                    n=6,
                    b=0.003,
                )
        b.box((0, 0, 0.349), (1.057, 0.851, 0.108), "frame", 0.056, 0.016, n=4)
        b.box((0, 0, 0.403), (0.941, 0.693, 0.027), "alum", 0.039, 0.008, n=3)


def cables(b):
    # The sampled track and the actual suspension cables share their knot vector.
    knots = [-3.884 / SPAN] + [i / LOOP for i in range(LOOP + 1)] + [1 + 3.884 / SPAN]
    for side in (-1, 1):
        for d, dz, r in ((-0.259, 0, 0.033), (0.259, 0, 0.033), (0, 0.089, 0.019)):
            path = [
                (t * SPAN, side * GAUGE + d, rope_height(t) + SADDLE + dz)
                for t in knots
            ]
            b.tube(path, r, "cable", n=8)
        b.tube(
            [
                (t * SPAN, side * (GAUGE + 1.019), rope_height(t) + SADDLE + 0.849)
                for t in knots
            ],
            0.021,
            "frame",
            n=6,
        )
        for i in range(4, LOOP, 8):
            f = i / LOOP
            with b.at(
                (f * SPAN, side * (GAUGE + 1.019), rope_height(f) + SADDLE + 0.849)
            ):
                b.lathe(
                    (0, 0, 0),
                    [
                        (-0.137, 0.034),
                        (-0.087, 0.115),
                        (0, 0.141),
                        (0.087, 0.115),
                        (0.137, 0.034),
                    ],
                    "poppy" if i % 16 == 4 else "pearl",
                    n=12,
                )


def gondolas(site):
    site.section("Sky tram")
    site.instance("Suspension span", xf((LOW.x, LOW.y, 0), YAW), cables)
    for side, letter, color in ((-1, "A", "poppy"), (1, "B", "teal")):
        for i in range(LOOP + 1):
            site.anchor(f"Tram{letter}_{i:03}", tram(i / LOOP, side))
        pivot = site.anchor(
            "Gondola" + letter,
            tram(0 if side == -1 else 1, side),
            move="tram_" + letter.lower(),
        )
        for label, fn in (
            ("Observation cabin " + letter, lambda b: body(b, color)),
            ("Suspension bogie", hanger),
        ):
            obj = site.instance(label, xf(), fn)
            obj.parent = pivot
            obj.matrix_parent_inverse = Matrix.Identity(4)
            obj.matrix_basis = Matrix.Identity(4)


def platforms(b, high):
    # The upper deck cantilevers above an open slot for descending cars.
    gap = 1.417
    inner = GAUGE - gap
    edge = GAUGE + gap
    width = 6.113
    setback = 2.557 if high else 0.0
    delta = setback * 0.5
    for side in (-1, 1):
        for x in (-5.35, -1.34, 4.52 - setback):
            y = side * 5.106
            depth = 14.0 if high and x > 1 else (6.6 if high else 3.631)
            # Stop the piers inside the slab, below the walking surface.
            b.box(
                (x, y, -(depth + 0.18) * 0.5),
                (0.584, 0.612, depth - 0.18),
                "bluff",
                0.054,
                0.017,
                n=3,
            )
            b.box((x, y, -0.643), (0.743, 0.744, 0.423), "frame", 0.039, 0.012, n=3)
            if x > -5:
                continue
            b.box(
                (x, y, 3.314 + 0.043 * x),
                (0.258, 0.301, 6.781 + 0.086 * x),
                "bronze",
                0.039,
                0.011,
                n=3,
            )
            b.box((x, y, 0.246), (0.351, 0.392, 0.492), "corten", 0.039, 0.008, n=3)
            b.box((x, y, 0.513), (0.348, 0.39, 0.042), "gold", 0.021, 0.006, n=2)
            for sign in (-1, 1):
                b.beam(
                    (x, y, 4.717),
                    (x + 1.144 * sign, y, 6.538 + 0.086 * (x + sign * 1.144)),
                    0.149,
                    0.173,
                    "oak",
                    r=0.017,
                    bv=0.004,
                    n=2,
                )
        b.box(
            (-0.232 - delta, side * (edge + width) * 0.5, -0.181),
            (12.147 - setback, width - edge, 0.362),
            "flagstone",
            0.026,
            0.009,
            n=3,
        )
        b.box(
            (-0.198 - delta, side * (edge + 0.116), 0.008),
            (12.062 - setback, 0.129, 0.016),
            "safety",
            0.014,
            0.004,
            n=2,
        )
        b.box(
            (-0.213 - delta, side * (edge + 0.234), 0.009),
            (12.106 - setback, 0.037, 0.018),
            "bronze",
        )
        b.box(
            (-0.248 - delta, side * 5.011, -0.437),
            (12.592 - setback, 0.532, 0.329),
            "frame",
            0.026,
            0.008,
            n=3,
        )
        b.beam(
            (-1.347, 5.144 * side, -2.712),
            (4.531 - setback, 5.142 * side, -0.491),
            0.284,
            0.328,
            "bronze",
            r=0.023,
            bv=0.006,
            n=2,
        )
        for k in range(10):
            x = -5.697 + (1.191 - setback / 9.0) * k
            b.box(
                (x, side * 5.971, 0.513),
                (0.057, 0.061, 1.022),
                "bronze",
                0.011,
                0.003,
                n=2,
            )
        b.box(
            (-0.241 - delta, side * 5.971, 0.522),
            (12.066 - setback, 0.054, 0.913),
            "rail",
        )
        b.box(
            (-0.241 - delta, side * 5.971, 1.012),
            (12.189 - setback, 0.109, 0.081),
            "oak",
            0.023,
            0.008,
            n=3,
        )
        for x in (-2.384, 2.403):
            b.box(
                (x, side * 4.388, 0.413),
                (0.234, 0.246, 0.826),
                "bronze",
                0.053,
                0.009,
                n=3,
            )
            b.panel(
                (x, side * 4.254, 0.623),
                (0.127, 0.027, 0.059),
                "halo",
                0.011,
                0.003,
                n=2,
            )
        for x in (-1.995, 0.013):
            b.rod(
                (x, side * 5.232, 4.192),
                (x, side * 5.232, 6.661 + 0.086 * x),
                0.016,
                "alum",
                n=8,
            )
        # Recessed boarding signs and cast-metal route glyph.
        with b.at((-0.991, side * 5.232, 3.869), (0, 0, 0 if side < 0 else pi)):
            b.panel((0, 0, 0), (2.801, 0.092, 0.742), "frame", 0.054, 0.008, n=4)
            for k in (-1, 0, 1):
                x = k * 0.482
                for sign in (-1, 1):
                    b.beam(
                        (x + 0.132 * sign, -0.064, -0.139),
                        (x, -0.064, 0.135),
                        0.043,
                        0.022,
                        "halo",
                        r=0.006,
                        bv=0.002,
                        n=2,
                    )
            b.panel(
                (0, -0.061, -0.237), (2.496, 0.03, 0.021), "teal" if high else "poppy"
            )
    # Align the three landing edges at the same station on the top riser.
    b.box(
        (-0.22175, 0, -0.176), (12.1685, inner * 2, 0.352), "honed", 0.028, 0.008, n=3
    )
    b.box((-0.138, 0, -0.456), (12.08, 1.074, 0.243), "frame", 0.049, 0.011, n=2)
    for x in (-4.882, 1.2, 5.081):
        b.box(
            (x, 0, -5.27 if high else -1.871),
            (0.514, 0.692, 10.48 if high else 3.721),
            "bluff",
            0.054,
            0.011,
            n=3,
        )
    for sign in (-1, 1):
        b.box(
            (-0.216, sign * (inner - 0.096), 0.007),
            (12.123, 0.111, 0.014),
            "safety",
            0.009,
            n=2,
        )
        b.box(
            (-4.596, sign * GAUGE, -0.18),
            (3.422, 2 * gap - 0.004, 0.36),
            "flagstone",
            0.013,
            0.003,
            n=2,
        )
        b.box((-2.925, sign * GAUGE, 0.513), (0.079, 2.793, 1.026), "rail")
        b.box(
            (-2.93, sign * GAUGE, 1.049),
            (0.099, 2.824, 0.064),
            "bronze",
            0.014,
            0.004,
            n=2,
        )
    for y in (-5.081, 0.0, 5.081):
        end = 5.741 - setback if y else 5.741
        panel = 1.811 if y else 2.562
        b.box((end, y, 0.532), (0.067, panel, 0.994), "rail")
        b.box(
            (end, y, 1.043), (0.073, panel + 0.064, 0.057), "bronze", 0.024, 0.007, n=2
        )
    # Centreline kingposts suspend the far eaves, leaving both platforms column-free.
    for x in (-1.34, 4.52):
        height = 8.416 + 0.086 * x
        b.box((x, 0, height * 0.5), (0.213, 0.254, height), "bronze", 0.033, 0.007, n=3)
        b.box((x, 0, 0.261), (0.396, 0.409, 0.522), "corten", 0.058, 0.012, n=3)
        b.box((x, 0, height), (0.324, 0.389, 0.137), "gold", 0.033, 0.009, n=2)
        b.box(
            (x, 0, height - 1.855), (0.203, 12.722, 0.269), "cedar", 0.028, 0.009, n=3
        )
        for side in (-1, 1):
            b.beam(
                (x, 0, height - 3.76),
                (x, side * 1.169, height - 1.923),
                0.141,
                0.162,
                "oak",
                r=0.018,
                bv=0.007,
                n=2,
            )
            for y in (3.131, 6.342):
                b.rod(
                    (x, 0, height - 0.051),
                    (x, side * y, height - 1.211),
                    0.031,
                    "alum",
                    n=8,
                )
                b.box(
                    (x, side * y, height - 1.207),
                    (0.172, 0.243, 0.134),
                    "gold",
                    0.027,
                    0.007,
                    n=2,
                )
    # Back access stair, aligned to the arrival path at ground level.
    rise = (2.4 + 0.432) / 17.0
    for i in range(17):
        x = -6.435 - (16 - i) * 0.309
        top = -(16 - i) * rise
        trim = 0.045 if i == 16 else 0.0
        b.box(
            (x - trim * 0.5, 0, top - 0.116),
            (0.341 - trim, 3.649, 0.232),
            "honed",
            0.018,
            0.006,
            n=2,
        )
        b.box((x - 0.126, 0, top + 0.001), (0.028, 3.566, 0.004), "bronze")
        if i % 4 == 0:
            b.box((x - 0.172, 0, top - 0.041), (0.008, 3.414, 0.021), "halo")
    for s in (-1, 1):
        y = 1.849 * s
        b.beam(
            (-11.593, y, -2.967),
            (-6.202, y, -0.156),
            0.196,
            0.212,
            "frame",
            r=0.026,
            bv=0.008,
            n=2,
        )
        b.rod((-11.537, y, -1.858), (-6.204, y, 1.004), 0.044, "alum", n=12)
        for i in range(5):
            x = -11.383 + i * 1.236
            b.cyl(
                (x, y, -(16.0 - 4.0 * i) * rise + 0.406), 0.034, 1.118, "bronze", n=10
            )
        b.box((-6.18, 3.918 * s, 0.531), (0.074, 3.847, 1.049), "rail")
        b.box((-6.18, 3.918 * s, 1.071), (0.084, 3.881, 0.053), "bronze")


def machinery(b, high):
    z = (
        rope_height(1 + 3.884 / SPAN) - HIGH.z
        if high
        else rope_height(-3.884 / SPAN) - LOW.z
    ) + SADDLE
    for side in (-1, 1):
        with b.at((-3.884, GAUGE * side, z)):
            b.box((0, 0, -0.397), (0.728, 1.024, 0.596), "frame", 0.086, 0.017, n=3)
            for y in (-0.259, 0.0, 0.259):
                r = 0.417 if y else 0.505
                b.cyl((0, y, -0.409), r, 0.137, "cable", rot=RX, n=28, b=0.019)
                for f in (-1, 1):
                    b.cyl(
                        (0, y + f * 0.062, -0.409),
                        r + 0.024,
                        0.039,
                        "safety",
                        n=28,
                        b=0.012,
                        rot=RX,
                    )
            b.cyl((0, 0, -0.409), 0.174, 1.364, "alum", n=16, b=0.017, rot=RX)
            for f in (-1, 1):
                b.cyl((0, 0.683 * f, -0.409), 0.103, 0.079, "frame", rot=RX, n=8)
        b.rod(
            (-3.884, side * GAUGE, z - 0.444),
            (-3.884, side * (GAUGE + 1.019), z + 0.846),
            0.056,
            "cable",
            n=10,
        )
        b.rod(
            (-3.884, side * (GAUGE + 1.019), z + 0.846),
            (-3.884, side * 5.106, 5.946),
            0.041,
            "alum",
            n=10,
        )
        b.cyl(
            (-3.884, side * (GAUGE + 1.019), z + 0.846),
            0.106,
            0.108,
            "gold",
            n=12,
            b=0.019,
        )
        b.box(
            (-3.88, side * GAUGE, (z - 0.842) * 0.5),
            (0.417, 0.543, z - 0.781),
            "bronze",
            0.055,
            0.011,
            n=3,
        )
        b.box(
            (-4.02, side * GAUGE, 0.781),
            (0.891, 1.303, 1.562),
            "corten",
            0.086,
            0.021,
            n=3,
        )
        for j in range(8):
            b.box(
                (-3.573, side * GAUGE, 0.621 + 0.083 * j),
                (0.043, 0.836, 0.028),
                "frame",
            )
        b.box(
            (-5.188, side * 4.386, 1.237),
            (1.389, 1.167, 2.474),
            "pearl",
            0.088,
            0.016,
            n=4,
        )
        b.box(
            (-5.188, side * 4.386, 2.482),
            (1.415, 1.206, 0.089),
            "bronze",
            0.081,
            0.013,
            n=3,
        )
        b.box(
            (-5.188, side * 4.386, 2.516),
            (0.837, 0.729, 0.076),
            "teal" if high else "poppy",
            0.046,
            0.009,
            n=2,
        )
        b.box(
            (-5.892, side * 4.386, 1.316),
            (0.061, 0.883, 1.947),
            "bronze",
            0.019,
            0.005,
            n=2,
        )
        b.box(
            (-5.928, side * 4.386, 1.329),
            (0.045, 0.828, 1.853),
            "alum",
            0.016,
            0.005,
            n=2,
        )
        for k in range(10):
            b.box(
                (-5.951, side * 4.386, 0.589 + k * 0.084),
                (0.021, 0.624, 0.026),
                "frame",
            )
        b.box(
            (-5.962, side * 4.386, 1.810),
            (0.028, 0.541, 0.136),
            "teal" if high else "poppy",
        )
        b.box(
            (-4.485, side * 4.386, 1.576),
            (0.064, 0.724, 0.512),
            "frame",
            0.021,
            0.006,
            n=3,
        )
        b.box((-4.444, side * 4.386, 1.582), (0.021, 0.608, 0.385), "pv", 0.008, n=2)
        for j in range(5):
            b.box(
                (-4.43, side * 4.374, 1.457 + j * 0.061),
                (0.013, 0.501 - j * 0.051, 0.019),
                "guide",
            )


def shade_sails(b):
    # A thin, cantilevered roof shelters both cable tracks. Open towards the valley.
    with b.at((0, 0, 6.956), (0, -0.086, 0)):
        b.box((0, 0, 0), (14.237, 13.859, 0.301), "pearl", 0.527, 0.043, n=6)
        b.box((0, 0, -0.176), (14.056, 13.687, 0.105), "oak", 0.481, 0.018, n=5)
        for sign in (-1, 1):
            b.box(
                (0, sign * 5.127, -0.341),
                (14.042, 0.367, 0.343),
                "cedar",
                0.047,
                0.012,
                n=3,
            )
            b.box(
                (0, sign * 6.817, -0.188),
                (13.409, 0.163, 0.144),
                "bronze",
                0.036,
                0.008,
                n=2,
            )
            b.box(
                (sign * 7.048, 0, -0.168),
                (0.116, 12.803, 0.132),
                "bronze",
                0.031,
                0.009,
                n=2,
            )
            b.box((sign * 7.109, 0, -0.22), (0.021, 12.517, 0.036), "halo")
            for i in range(7):
                x = (i - 3) * 2.123
                b.box(
                    (x, sign * 5.102, -0.377),
                    (0.201, 2.717, 0.214),
                    "oak",
                    0.024,
                    0.007,
                    n=2,
                )
        for i in range(18):
            y = (i - 8.5) * 0.694
            b.box((0, y, -0.243), (13.746, 0.038, 0.057), "cedar")
            if i % 4 == 0:
                b.box((0, y, -0.276), (13.143, 0.029, 0.012), "halo")
        for i in range(7):
            x = (i - 3) * 1.806
            for j in range(5):
                y = (j - 2) * 2.42
                b.box(
                    (x, y, 0.183),
                    (1.786, 2.399, 0.051),
                    "pv" if j % 2 else "pv2",
                    0.014,
                    0.004,
                    n=2,
                )
                for k in (-2, -1, 0, 1, 2):
                    b.box((x, y + 0.484 * k, 0.213), (1.715, 0.013, 0.012), "pv_wire")


def terminals(site):
    site.section("Canyon terminals")
    for high, origin, title in ((False, LOW, "Valley"), (True, HIGH, "Rim")):
        frame = xf(origin, YAW + (pi if high else 0))
        site.instance(title + " platform", frame, lambda b: platforms(b, high))
        site.instance(title + " terminal gearing", frame, lambda b: machinery(b, high))
        site.instance("Solar shade", frame, shade_sails)
        site.anchor("Tram" + title, frame @ xf((-4.746, 0, 0)))
