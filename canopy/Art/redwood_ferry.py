"""Horizon 01. Twin wave-piercing bows, panoramic roof and open stern annulus."""

from math import cos, pi, sin, tau

from redwood_land import strip, v
from redwood_riders import passenger
from stations_kit import RXN, bezier

FINISHES = {
    "nacre": ((0.94, 0.854, 0.737), "paint", 0.19, 0.27),
    "champagne": ((0.82, 0.492, 0.224), "metal", 0.22, 0.8),
    "obsidian": ((0.019, 0.026, 0.039), "paint", 0.21, 0.46),
    "cognac": ((0.442, 0.119, 0.029), "cloth", 0.38),
    "welt": ((0.185, 0.054, 0.022), "paint", 0.34),
    "ice": ((0.19, 0.886, 1.0), "glow", 0.2, 0, 4.6),
    "skylight": ((0.119, 0.201, 0.255), "glass", 0.09, 0.41),
}


def skin(b, rows, mat, flip=False):
    """Smooth an open loft without blending across material seams."""
    normals = []
    for i, row in enumerate(rows):
        section = []
        for j in range(len(row)):
            across = row[min(j + 1, len(row) - 1)] - row[max(0, j - 1)]
            along = rows[min(i + 1, len(rows) - 1)][j] - rows[max(0, i - 1)][j]
            section.append(across.cross(along).normalized() * (-1 if flip else 1))
        normals.append(section)
    strip(b, rows, mat, open_loop=True, reverse=flip, normals=normals)


def hull(b, side):
    # The immersed section follows the 1.043 m buoyancy line. Only the
    # topsides flare out to the full 3.60 m beam.
    lower, upper = [], []
    for i in range(65):
        t = i / 64
        y = 8.355 * t - 4.195
        flare = 1 - (1 - t) ** 9
        w = (0.008 + 0.7387 * flare) * (1 - 0.155 * t**18)
        x = 1.043 + 0.12 * (1 - flare)
        keel = -0.46 * (1 - (1 - t) ** 7) + 0.19 * t**6
        seam = 0.04 + 0.255 * flare + 0.045 * t + 0.043 * sin(t * pi * 2)
        crown = seam + 0.034 + 0.394 * flare + 0.135 * t**5 - 0.1 * sin(t * pi) ** 6

        def point(u, z, x=x, w=w, y=y):
            return v(side * (x + w * u), y, z)

        chine = point(0.94, seam)
        inner = point(-0.74, seam)
        lower.append(
            [
                chine,
                point(0.85, seam * 0.52),
                point(0.59, keel * 0.49),
                point(0.24, keel * 0.89),
                point(0, keel),
                point(-0.27, keel * 0.86),
                point(-0.54, keel * 0.45),
                point(-0.7, seam * 0.55),
                inner,
            ]
        )
        upper.append(
            [
                inner,
                point(-0.62, 0.5 * (seam + crown)),
                point(-0.39, min(0.601, crown - 0.018)),
                point(0.036, min(0.615, crown)),
                point(0.26, crown),
                point(0.53, crown - 0.017 * flare),
                point(0.82, crown - 0.075 * flare),
                point(0.98, seam + 0.52 * (crown - seam)),
                point(1, seam + 0.18 * (crown - seam)),
                chine,
            ]
        )
    skin(b, lower, "obsidian", side < 0)
    skin(b, upper, "nacre", side < 0)
    for i in (0, -1):
        outline = lower[i] + upper[i][1:-1]
        face = tuple(range(len(outline)))
        b.add(
            outline, [face if (i == 0) == (side < 0) else face[::-1]], "obsidian" if i else "nacre"
        )
    b.tube([r[0] for r in lower], 0.014, "champagne")
    b.tube([r[6] for r in upper[4:]], 0.016, "champagne")
    for j in (0, -1):
        line = [r[j].lerp(r[1 if j == 0 else -2], 0.31) for r in lower[1:12]]
        b.tube(line, 0.034, "obsidian")
        b.tube([p + v(side * (0.024 if j == 0 else -0.024), 0, 0) for p in line], 0.018, "ice")
    # Flush ventilation grilles follow the curve of the aft quarters.
    grille = []
    for i, row in enumerate(upper[54:]):
        lo = row[8].lerp(row[9], 0.48)
        hi = row[8].lerp(row[7], min(1, (i + 1) / 3))
        offset = v(side * 0.009, 0, 0)
        grille.append([hi + offset, row[8] + offset, lo + offset])
    skin(b, grille, "obsidian", side < 0)
    for j in (0, 2):
        b.tube([row[j] for row in grille], 0.012, "champagne", n=6)
    for a, end in zip(grille[2:-1], grille[3:], strict=True):
        for k in range(3):
            b.rod(a[0].lerp(end[0], k / 3), a[1].lerp(end[1], k / 3), 0.006, "silver", n=5)
    # Twin recessed waterjet outlets.
    for y, width, height, finish in (
        (4.155, 0.72, 0.37, "champagne"),
        (4.162, 0.666, 0.319, "obsidian"),
        (4.169, 0.52, 0.207, "silver"),
        (4.177, 0.49, 0.18, "ink"),
    ):
        b.panel((side * 1.043, y, 0.113), (width, 0.017, height), finish, 0.075, 0.006, n=4)
    b.panel((side * 1.043, 4.163, 0.53), (0.786, 0.023, 0.182), "champagne", 0.08, 0.01)
    b.panel((side * 1.043, 4.176, 0.53), (0.761, 0.022, 0.156), "obsidian", 0.075, 0.01)
    b.panel((side * 1.043, 4.189, 0.53), (0.592, 0.012, 0.026), "ice", 0.012, 0.004)
    for z in (0.07, 0.117, 0.164):
        b.box((side * 1.043, 4.19, z), (0.447, 0.015, 0.012), "bronze")


def cabin(b):
    # Each station gives the half beam, longitudinal position and sill height
    # of the glazing. The front edge sweeps forward at the centreline.
    spine = bezier(
        (1.24, -2.62, 0.607), (1.23, -2.08, 0.855), (1.22, -1.846, 1.935), (1.19, -0.87, 2.035), 16
    )
    spine += bezier(spine[-1], (1.15, -0.19, 2.09), (1.15, 1.43, 2.09), (1.19, 1.92, 2.03), 16)[1:]
    spine += bezier(spine[-1], (1.205, 2.68, 1.95), (1.27, 2.91, 1.04), (1.28, 2.52, 0.71), 16)[1:]
    roof = []
    for i, (x, y, z) in enumerate(spine[:37]):
        row = []
        for j in range(-12, 13):
            u = j / 12
            arc = 1 - u * u
            row.append(
                v(
                    x * u,
                    y - arc * 0.345 * max(0, 1 - i / 16) ** 2,
                    z + arc * (0.19 - 0.142 * max(0, 1 - i / 12) ** 2),
                )
            )
        roof.append(row)
    skin(b, roof[:14], "glass")
    skin(b, roof[13:], "skylight")
    for i in (0, 13, 22, 32, 36):
        b.tube(roof[i], 0.026 if i in (0, 13, 36) else 0.015, "champagne" if i != 22 else "silver")
    for s in (-1, 1):
        path = [v(s * p.x, p.y, p.z) for p in spine]
        # Flattened structural ribbon with a gold lip on both edges.
        rows = []
        for i, p in enumerate(path):
            tangent = (path[min(48, i + 1)] - path[max(0, i - 1)]).normalized()
            width = 0.042 + 0.065 * max(0, 1 - i / 16) ** 0.5 + 0.108 * (max(0, i - 32) / 16) ** 0.7
            d = v(0, -tangent.z, tangent.y) * width
            h = v(s * 0.043, 0, 0)
            rows.append(
                [p + d, p + d * 0.82 + h, p + h * 1.13, p - d * 0.82 + h, p - d, p - h, p + d]
            )
        skin(b, rows, "champagne", s < 0)
        b.tube([r[4] for r in rows], 0.014, "obsidian")
        b.tube([r[0] for r in rows], 0.012, "nacre")
        b.rod((s * 1.265, 0.38, 0.64), path[22], 0.031, "champagne")
        for i in (19, 25):
            b.tube(
                bezier((s * 1.25, 0.38, 1.53), (s * 1.24, 0.38, 1.96), path[i], path[i]),
                0.016,
                "champagne",
            )
        for y in (-1.54, 1.38):
            b.tube(
                bezier(
                    (s * 1.38, y - 0.61, 0.66),
                    (s * 1.43, y - 0.61, 0.96),
                    (s * 1.43, y + 0.61, 0.96),
                    (s * 1.38, y + 0.61, 0.66),
                ),
                0.021,
                "champagne",
            )
        b.tube(
            bezier(
                (s * 1.24, -2.68, 0.595),
                (s * 1.44, -1.41, 0.827),
                (s * 1.37, 1.96, 0.588),
                (s * 1.35, 3.54, 0.897),
                24,
            ),
            0.044,
            "champagne",
        )


def halo(b):
    center = (0, 3.55, 1.885)
    # Radial profile of the open housing, from the front bevel to the aft lip.
    for mat, profile in (
        (
            "champagne",
            [
                (-0.177, 1.172),
                (-0.203, 1.204),
                (-0.203, 1.317),
                (-0.17, 1.365),
                (-0.111, 1.392),
                (0.111, 1.392),
                (0.17, 1.365),
                (0.203, 1.317),
                (0.203, 1.204),
                (0.177, 1.172),
            ],
        ),
        (
            "obsidian",
            [
                (0.177, 1.172),
                (0.145, 1.121),
                (0.105, 1.097),
                (-0.105, 1.097),
                (-0.145, 1.121),
                (-0.177, 1.172),
            ],
        ),
        ("nacre", [(-0.091, 1.39), (-0.079, 1.4), (0.079, 1.4), (0.091, 1.39)]),
    ):
        b.lathe(center, profile, mat, n=96, rot=RXN, caps=False)
    for s in (-1, 1):
        for r, y, radius, key in (
            (1.103, 0.102, 0.019, "ice"),
            (1.33, 0.195, 0.018, "obsidian"),
            (1.305, 0.204, 0.007, "waylight"),
            (1.21, 0.201, 0.012, "nacre"),
        ):
            b.tube(
                [
                    v(r * cos(i * tau / 96), center[1] + s * y, center[2] + r * sin(i * tau / 96))
                    for i in range(97)
                ],
                radius,
                key,
                n=6,
            )
        # A flared shoulder blends each side of the annulus into the transom.
        rings = []
        for i in range(17):
            t = i / 16
            u = (1 - t) ** 3
            x = 1.303 - 0.218 * (1 - t) ** 2
            rings.append(
                [
                    v(
                        s * x + (0.087 + 0.464 * u) * cos(a * tau / 24),
                        3.55 + (0.148 + 0.427 * u) * sin(a * tau / 24),
                        0.55 + t * 1.25,
                    )
                    for a in range(24)
                ]
            )
        skin(b, [row + [row[0]] for row in rings], "nacre")


def armchair(b):
    b.cyl((0, 0, -0.234), 0.172, 0.286, "obsidian", n=16, b=0.024)
    b.cyl((0, 0, -0.359), 0.229, 0.05, "champagne", n=20, b=0.012)
    b.box((0, 0, -0.129), (0.695, 0.583, 0.064), "champagne", 0.087, 0.018)
    b.box((0, -0.02, -0.061), (0.662, 0.549, 0.124), "cognac", 0.102, 0.049, roll=2)
    with b.at((0, 0.205, -0.11), (-0.218, 0, 0)):
        b.panel((0, 0.046, 0.354), (0.668, 0.099, 0.728), "welt", 0.123, 0.03, n=4)
        b.panel((0, 0.096, 0.354), (0.586, 0.025, 0.661), "champagne", 0.105, 0.012)
        b.panel((0, 0.112, 0.354), (0.552, 0.023, 0.63), "obsidian", 0.095, 0.009)
        for z, h in ((0.301, 0.356), (0.592, 0.213)):
            b.panel((0, -0.021, z), (0.534, 0.131, h), "cognac", 0.076, 0.047, n=4, roll=2)
        for s in (-1, 1):
            b.panel((s * 0.282, -0.015, 0.365), (0.108, 0.166, 0.536), "cognac", 0.052, 0.038)
    for s in (-1, 1):
        x = s * 0.339
        b.tube(
            bezier((x, -0.206, -0.125), (x, -0.228, 0.144), (x, -0.22, 0.125), (x, 0.252, 0.165)),
            0.028,
            "champagne",
        )
        b.box((x, 0.021, 0.136), (0.082, 0.397, 0.047), "welt", 0.04, 0.018, rot=(0.11, 0, 0))


def launch(b):
    for side in (-1, 1):
        hull(b, side)
    b.box((0, 0.536, 0.505), (2.62, 7.126, 0.201), "champagne", 0.612, 0.048, n=8)
    b.box((0, 0.535, 0.603), (2.5, 7.098, 0.047), "obsidian", 0.581, 0.021, n=7)
    for i in range(-8, 9):
        length = 7.046 - 0.81 * (abs(i) / 8) ** 8
        b.box(
            (i * 0.147, 0.535, 0.629),
            (0.143, length, 0.026),
            "wood" if i % 3 else "beam",
            0.012,
            0.004,
            n=1,
        )
    b.panel((0, 4.104, 0.551), (1.486, 0.078, 0.171), "nacre", 0.081, 0.021)
    b.panel((0, 4.143, 0.512), (1.306, 0.019, 0.038), "champagne", 0.019, 0.008)
    cabin(b)
    halo(b)
    for j, y in enumerate((-0.775, 0.565, 1.858)):
        for s in (-1, 1):
            with b.at((s * 0.68, y, 1.026)):
                armchair(b)
                if (s, j) != (1, 1):
                    passenger(
                        b, (0.32, -0.37, 0.86)[j] * s, "champagne" if j != 1 else "lagoon", j == 1
                    )
    for y in (-0.16, 1.177):
        for z, r, h, key in (
            (0.678, 0.084, 0.074, "champagne"),
            (0.797, 0.056, 0.181, "glow"),
            (0.901, 0.074, 0.029, "champagne"),
        ):
            b.cyl((0, y, z), r, h, key, n=12, b=0.009)
