"""Horizon 01. Twin wave-piercing bows, panoramic roof and teak lounge."""

from math import cos, pi, sin, tau

from redwood_land import strip, v
from stations_kit import bezier

FINISHES = {
    "nacre": ((0.94, 0.854, 0.737), "paint", 0.19, 0.27),
    "champagne": ((0.82, 0.492, 0.224), "metal", 0.22, 0.8),
    "obsidian": ((0.019, 0.026, 0.039), "paint", 0.21, 0.46),
    "espresso": ((0.067, 0.029, 0.016), "cloth", 0.41),
    "grip": ((0.012, 0.014, 0.017), "cloth", 0.35),
    "ambient": ((1.0, 0.43, 0.109), "glow", 0.21, 0, 2.4),
    "cognac": ((0.442, 0.119, 0.029), "cloth", 0.38),
    "welt": ((0.185, 0.054, 0.022), "paint", 0.34),
    "ice": ((0.19, 0.886, 1.0), "glow", 0.2, 0, 4.6),
    "skylight": ((0.032, 0.078, 0.122), "glass", 0.09, 0.41),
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
        crown = seam + 0.034 + 0.394 * flare + 0.028 * t**5 - 0.1 * sin(t * pi) ** 6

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
    line = [r[7].lerp(r[6], 0.3) for r in upper[6:30]]
    b.tube(line, 0.032, "obsidian")
    b.tube([p + v(side * 0.024, 0, 0.012) for p in line[1:-1]], 0.014, "ice")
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
    # Loft transverse arches over the aisle. Keep the rear arch open for boarding.
    rows = []
    for i in range(49):
        t = i / 48
        y = -2.91 + 4.93 * t
        rise = 1 - (1 - t) ** 6
        width = 0.59 + 0.75 * (1 - (1 - t) ** 9) - 0.15 * t**6
        height = 0.035 + 1.665 * rise - 0.28 * t**7
        row = []
        for j in range(-20, 21):
            a = j * pi / 40
            row.append(
                v(width * sin(a), y + 0.33 * sin(a) ** 2 * (1 - t) ** 5, 0.655 + height * cos(a))
            )
        rows.append(row)
    skin(b, rows, "skylight")
    for edge in (rows[0], rows[-1], [r[0] for r in rows], [r[-1] for r in rows]):
        b.tube(edge, 0.035, "champagne")
    ridge = [
        [
            r[20] + v(x, 0, z)
            for x, z in (
                (-0.067, -0.008),
                (-0.056, 0.022),
                (0, 0.03),
                (0.056, 0.022),
                (0.067, -0.008),
            )
        ]
        for r in rows
    ]
    skin(b, ridge, "nacre")
    for j in (0, -1):
        b.tube([r[j] for r in ridge], 0.009, "champagne")
    for side in (-1, 1):
        b.tube([v(side * 1.32, y, 0.659) for y in (-1.6, 0, 1.72)], 0.025, "champagne")
    for y in (-0.6, 1.0):
        b.box((0, y, 2.296), (0.064, 0.34, 0.024), "glow", 0.025, 0.008)


def lounge(b):
    # Sweep the cushion and piping together so the seams follow the same radius.
    def arc(radius, z):
        return [
            v(radius * cos(a), 2.65 + radius * sin(a), z)
            for a in (pi * (i / 56 - 0.06) for i in range(64))
        ]

    for finish, profile in (
        ("champagne", [(0.73, 0.63), (0.73, 0.91), (1.19, 0.91), (1.19, 0.63)]),
        (
            "cognac",
            [
                (0.72, 0.9),
                (0.68, 0.94),
                (0.68, 1.02),
                (0.73, 1.06),
                (1.03, 1.06),
                (1.08, 1.33),
                (1.12, 1.38),
                (1.2, 1.38),
                (1.24, 1.34),
                (1.24, 0.95),
                (1.19, 0.9),
            ],
        ),
    ):
        rows = list(zip(*(arc(r, z) for r, z in profile), strict=True))
        b.stack(rows[1:-1] if finish == "champagne" else rows, finish)
    for r, z in ((0.69, 1.04), (1.095, 1.355)):
        b.tube(arc(r, z), 0.009, "welt")
    rail = arc(1.335, 1.455)
    b.tube(rail, 0.032, "champagne", n=12)
    for p in rail[::9]:
        b.rod((p.x, p.y, 0.61), p, 0.022, "champagne")


WHEEL = (-0.48, -1.415, 1.365)
LEVER = (-0.849, -1.39, 1.025)
BUTTONS = (0.25, 0.065, -0.12)


def helm(b):
    # The shoulder continues over the throttle pedestal under the side glass.
    sections = []
    for i in range(65):
        u = i / 32 - 1
        x = u * 1.04
        shoulder = max(0, (abs(u) - 0.35) / 0.65)
        z = 1.015 + 0.112 * sin(pi * shoulder) ** 2 + 0.031 * shoulder
        y = -1.704 + 0.114 * shoulder**2 - 0.038 * shoulder**8
        sections.append(
            [
                v(x, a, h)
                for a, h in (
                    (-2.05, 0.72),
                    (-2.05, 1.075),
                    (-1.88, z + 0.113),
                    (y, z + 0.094),
                    (y + 0.048, z + 0.046),
                    (y + 0.052, z + 0.015),
                    (y + 0.032, z - 0.013),
                    (y - 0.082, z - 0.13),
                    (-1.935, 0.72),
                    (-2.05, 0.72),
                )
            ]
        )
    skin(b, sections, "nacre", True)
    # A continuous padded brow ties the two display bezels into the coamings.
    for side, start in ((1, 0.454), (-1, 0.68)):
        top = 1.472 if side > 0 else 1.598
        edge = bezier(
            (side * start, -1.84, top),
            (side * (start + 0.11), -1.855, top + 0.004),
            (side * 0.852, -1.91, 1.155),
            (side * 1.012, -1.864, 1.104),
            28,
        )
        brow = []
        for p in edge:
            crest = p.z + 0.013
            foot = 1.018
            brow.append(
                [
                    v(p.x, py, height)
                    for py, height in (
                        (p.y - 0.085, foot),
                        (p.y - 0.085, crest - 0.04),
                        (p.y - 0.053, crest),
                        (p.y + 0.046, crest),
                        (p.y + 0.083, crest - 0.016),
                        (p.y + 0.094, crest - 0.046),
                        (p.y + 0.094, foot),
                    )
                ]
            )
        skin(b, brow, "espresso", side > 0)
        b.tube([r[4] for r in brow], 0.006, "champagne")
        b.tube([r[3] for r in brow], 0.003, "cognac")
    for row in (sections[0], sections[-1]):
        face = tuple(range(len(row) - 1))
        b.add(row[:-1], [face if row is sections[0] else face[::-1]], "nacre")
    b.tube([r[5] for r in sections], 0.006, "ice")
    b.tube([r[6] for r in sections], 0.009, "champagne")
    b.box((0, -1.974, 0.796), (1.72, 0.19, 0.311), "obsidian", 0.075, 0.036)
    b.box((0, -1.797, 0.924), (1.72, 0.226, 0.09), "espresso", 0.087, 0.036, n=5)
    b.rod((-0.775, -1.692, 0.896), (0.775, -1.692, 0.896), 0.006, "ambient")
    b.rod((-0.81, -1.865, 0.687), (0.81, -1.865, 0.687), 0.008, "ambient")
    # Recessed chart and instrument glass. The player supplies the live faces.
    for x, y, z, w, h in (
        (0.105, -1.778, 1.311, 0.673, 0.277),
        (-0.48, -1.802, 1.535, 0.366, 0.142),
    ):
        b.panel((x, y - 0.077, z), (w + 0.081, 0.149, h + 0.099), "espresso", 0.066, 0.026, n=6)
        b.panel((x, y, z), (w + 0.052, 0.017, h + 0.051), "champagne", 0.033, 0.007, n=6)
        b.panel((x, y + 0.009, z), (w + 0.039, 0.013, h + 0.038), "obsidian", 0.026, 0.006, n=6)
    for x, y, z in ((0.105, -1.778, 1.311), (-0.48, -1.802, 1.535)):
        width = 0.335 if x > 0 else 0.184
        h = 0.191 if x > 0 else 0.123
        b.tube(
            bezier(
                (x - width, y - 0.032, z + h - 0.022),
                (x - width * 0.68, y - 0.056, z + h + 0.013),
                (x + width * 0.68, y - 0.056, z + h + 0.013),
                (x + width, y - 0.032, z + h - 0.022),
                24,
            ),
            0.016,
            "espresso",
        )
    b.panel((-0.48, -1.84, 1.258), (0.455, 0.202, 0.391), "obsidian", 0.075, 0.026)
    b.panel((0.07, -1.73, 1.108), (0.62, 0.127, 0.139), "obsidian", 0.043, 0.022)
    for j, x in enumerate(BUTTONS):
        b.rod((x, -1.69, 1.11), (x, -1.641, 1.11), 0.048, "champagne", n=28)
        b.rod((x, -1.642, 1.11), (x, -1.635, 1.11), 0.041, "grip", n=28)

        def mark(a, c, x=x):
            b.rod(
                (x + a[0], -1.632, 1.11 + a[1]),
                (x + c[0], -1.632, 1.11 + c[1]),
                0.0025,
                "ivory",
                n=6,
            )

        if j == 0:
            b.tube(
                [
                    v(x + 0.019 * sin(t), -1.632, 1.11 + 0.019 * cos(t))
                    for t in (0.62 + k * (tau - 1.24) / 24 for k in range(25))
                ],
                0.0025,
                "ivory",
            )
            mark((0, 0.004), (0, 0.024))
        elif j == 1:
            for side in (-1, 1):
                mark((0, 0.023), (side * 0.019, -0.017))
                mark((0, -0.009), (side * 0.019, -0.017))
        else:
            for k in range(8):
                a = k * pi / 4
                mark((0.011 * cos(a), 0.011 * sin(a)), (0.023 * cos(a), 0.023 * sin(a)))
    b.rod((-0.48, -1.78, 1.248), WHEEL, 0.043, "champagne")
    b.rod((-0.48, -1.76, 1.254), (-0.48, -1.58, 1.312), 0.071, "grip", n=24)
    b.rod((-0.48, -1.598, 1.306), (-0.48, -1.576, 1.313), 0.073, "champagne", n=24)
    b.box((-0.849, -1.391, 0.84), (0.274, 0.671, 0.41), "nacre", 0.112, 0.036, n=6)
    b.box((-0.849, -1.38, 1.048), (0.242, 0.533, 0.033), "cognac", 0.106, 0.014, n=6)
    b.box((-0.849, -1.39, 1.066), (0.117, 0.36, 0.018), "obsidian", 0.05, 0.008)
    for k in range(-3, 4):
        b.box(
            (-0.769, -1.39 + 0.041 * k, 1.068), (0.023 if not k else 0.013, 0.004, 0.004), "ambient"
        )


def wheel(b):
    # Local +Y is the steering shaft. Flatten the lower rim for knee room.
    rim = []
    for i in range(81):
        a = tau * i / 80
        rim.append(v(0.164 * cos(a), 0, max(-0.129, 0.161 * sin(a))))
    b.tube(rim, 0.022, "grip", n=14)
    b.tube([p * 0.89 for p in rim], 0.005, "champagne")
    for x, z in ((-0.158, 0.016), (0.158, 0.016), (-0.073, -0.128), (0.073, -0.128)):
        b.beam((0, -0.016, 0), (x, 0, z), 0.036, 0.029, "champagne", r=0.009, bv=0.004)
    b.rod((0, -0.053, 0), (0, 0.025, 0), 0.071, "champagne", n=40)
    b.rod((0, 0.024, 0), (0, 0.029, 0), 0.063, "espresso", n=40)
    for k in (-1, 1):
        b.tube(
            bezier(
                (-0.035, 0.031, 0.006 * k),
                (-0.006, 0.031, 0.023 * k),
                (0.006, 0.031, -0.023 * k),
                (0.035, 0.031, 0.006 * k),
            ),
            0.0024,
            "champagne",
        )


def throttle(b):
    b.rod((0, 0, 0), (0, 0, 0.211), 0.016, "champagne", n=20)
    b.box((0, 0, 0.22), (0.139, 0.068, 0.046), "champagne", 0.033, 0.018, n=6)
    b.box((0, 0, 0.242), (0.13, 0.061, 0.019), "espresso", 0.029, 0.009, n=6)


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
    # The foredeck curls down into the tunnel between the stems.
    apron = []
    for i in range(-32, 33):
        x = i / 32
        y = -3.08 - 0.35 * x * x
        z = 0.41 - 0.25 * x * x
        apron.append(
            [
                v(x * 1.14, py, pz)
                for py, pz in (
                    (-2.55, 0.644),
                    (y + 0.15, 0.65 - 0.13 * x * x),
                    (y, 0.61 - 0.18 * x * x),
                    (y - 0.03, z + 0.08),
                    (y, z),
                    (-2.54, z),
                )
            ]
        )
    skin(b, apron, "nacre")
    b.tube([r[2] for r in apron], 0.012, "champagne")
    b.box((0, 0.716, 0.505), (2.76, 6.766, 0.201), "nacre", 0.37, 0.048, n=8)
    b.box((0, 0.71, 0.603), (2.5, 6.748, 0.047), "obsidian", 0.581, 0.021, n=7)
    for i in range(-8, 9):
        length = 6.69 - 0.81 * (abs(i) / 8) ** 8
        b.box(
            (i * 0.147, 0.71, 0.629),
            (0.143, length, 0.026),
            "wood" if i % 3 else "beam",
            0.012,
            0.004,
            n=1,
        )
    b.panel((0, 4.104, 0.551), (1.486, 0.078, 0.171), "nacre", 0.081, 0.021)
    b.panel((0, 4.143, 0.512), (1.306, 0.019, 0.038), "champagne", 0.019, 0.008)
    cabin(b)
    lounge(b)
    helm(b)
    for y in (-0.92, 0.145, 1.21):
        for side in (-1, 1):
            with b.at((side * 0.57, y, 1.026)):
                armchair(b)
