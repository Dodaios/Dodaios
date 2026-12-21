"""Cabin trim, flight consoles and side sticks in local airframe metres."""

from math import cos, pi, sin, tau

from campus_geom import p, ringskin, rounded


def panel(s, x, y, z, width, height, depth, finish, r=0.024):
    loop = rounded(width, height, r, 5)
    s.solid(*[[p(u, y + a, z + b) for a, b in loop] for u in (x - depth, x)], finish)


def trace(s, points, r, mat):
    for a, b in zip(points, points[1:], strict=False):
        s.rod(a, b, r, mat, 6)


def consoles(s):
    s.finish("Slate", (0.038, 0.054, 0.072), "paint", 0.42, 0.15)
    s.finish("Screen black", (0.002, 0.009, 0.018), "paint", 0.24, 0.08)
    s.finish("Indigo", (0.008, 0.075, 0.132), "glow", glow=0.96)
    s.finish("Cyan", (0.06, 0.68, 0.94), "glow", glow=2.15)
    s.finish("Mint", (0.23, 0.94, 0.62), "glow", glow=1.5)
    s.finish("Cognac", (0.22, 0.067, 0.024), "cloth", 0.7)
    s.box(p(-3.48, 0, 1.492), 0.53, 1.76, 0.81, "Slate", r=0.11, bevel=0.06)
    s.box(p(-3.397, 0, 1.899), 0.532, 1.81, 0.06, "Carbon", r=0.11, bevel=0.022)
    s.box(p(-3.136, 0, 1.872), 0.012, 1.576, 0.004, "Cyan")
    for sign in (-1, 1):
        cy = sign * 0.386
        panel(s, -3.18, cy, 1.732, 0.742, 0.289, 0.076, "Steel")
        panel(s, -3.17, cy, 1.732, 0.731, 0.28, 0.018, "Screen black")
        for y, w in ((0.153, 0.208), (0.34, 0.14), (0.582, 0.302)):
            panel(s, -3.16, sign * y, 1.735, w, 0.23, 0.012, "Indigo", 0.012)
            panel(s, -3.157, sign * y, 1.735, w - 0.007, 0.223, 0.005, "Screen black", 0.009)
            for k in range(6):
                h = 1.637 + k * 0.036
                s.box(
                    p(-3.154, sign * (y + w * 0.45), h),
                    0.002,
                    0.007 + 0.003 * (k % 2),
                    0.002,
                    "Cyan",
                )
            s.box(p(-3.154, sign * y, 1.839), 0.002, w * 0.77, 0.002, "Indigo")
        # Range arcs and flight director marks on the copilot's map.
        if sign > 0:
            for n in range(3):
                path = [
                    p(
                        -3.153,
                        cy + 0.16 + (0.05 + n * 0.044) * cos(a),
                        1.648 + (0.05 + n * 0.044) * sin(a),
                    )
                    for a in (pi * j / 28 for j in range(29))
                ]
                trace(s, path, 0.0018, "Cyan")
            trace(
                s,
                [p(-3.15, 0.537, 1.646), p(-3.15, 0.57, 1.719), p(-3.15, 0.528, 1.8)],
                0.003,
                "Guide",
            )
            for j in range(12):
                s.box(
                    p(-3.152, 0.107 + j * 0.012, 1.70),
                    0.003,
                    0.006,
                    0.02 + 0.06 * abs(sin(j * 0.4)),
                    "Mint",
                )
        for j in range(13):
            y = sign * (0.056 + j * 0.054)
            panel(s, -3.149, y, 1.561, 0.048, 0.035, 0.038, "Tyre", 0.005)
            panel(
                s,
                -3.143,
                y,
                1.566,
                0.03,
                0.004,
                0.009,
                ("Indigo", "Mint", "Cyan", "Guide")[j % 4],
                0.001,
            )
        for y in (0.072, 0.249, 0.496, 0.716):
            q = p(-3.158, y * sign, 1.496)
            s.rod(q, q + p(0.056, 0), 0.027, "Titanium", 24)
            s.rod(q + p(0.038, 0), q + p(0.059, 0), 0.024, "Tyre", 24)
            s.box(q + p(0.059, 0, 0.014), 0.003, 0.003, 0.012, "Platinum")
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
        s.beam(p(-3.08, 0.88 * sign, 1.57), p(-1.68, 1.078 * sign, 1.63), 0.046, 0.009, "Cyan")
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
        for j in range(7):
            y = (0.124 + j * 0.069) * sign
            s.box(p(-3.174, y, 1.932), 0.021, 0.038, 0.003, "Mint" if j < 4 else "Indigo")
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
    # Opposite the sliding door, a padded equipment bay and recessed hand rails.
    s.box(p(-0.65, 0.933, 1.807), 1.244, 0.113, 1.32, "Slate", r=0.055, bevel=0.044)
    s.box(p(-0.65, 0.866, 1.85), 1.087, 0.049, 0.79, "Cognac", r=0.024, bevel=0.023)
    for i in range(12):
        s.box(p(-1.122 + i * 0.086, 0.837, 1.85), 0.067, 0.021, 0.741, "Hide", r=0.01, bevel=0.009)
    for side in (-1, 1):
        s.rod(
            p(-0.65 + side * 0.513, 0.79, 1.62),
            p(-0.65 + side * 0.513, 0.79, 2.127),
            0.021,
            "Titanium",
            16,
        )
        for z in (1.62, 2.127):
            s.rod(
                p(-0.65 + side * 0.513, 0.79, z),
                p(-0.65 + side * 0.513, 0.891, z),
                0.019,
                "Steel",
                16,
            )
    s.box(p(-0.65, 0.854, 2.36), 1.076, 0.051, 0.014, "Guide")
    s.box(p(-0.65, 0.902, 1.226), 1.166, 0.053, 0.016, "Guide")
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
    # Centre aisle, illuminated side trims and service bulkhead.
    s.box(p(0.27, 0, 0.812), 5.03, 0.31, 0.023, "Slate", r=0.04)
    for side in (-1, 1):
        s.box(p(1.48, side * 0.164, 0.825), 2.85, 0.012, 0.007, "Guide")
        s.box(p(1.41, side * 0.882, 1.346), 2.76, 0.184, 0.236, "Cognac", r=0.045, bevel=0.03)
        s.box(p(1.42, side * 0.812, 1.465), 2.74, 0.008, 0.01, "Guide")
        s.box(p(1.46, side * 0.968, 1.54), 2.74, 0.15, 0.13, "Slate", r=0.05, bevel=0.015)
        for x in (0.72, 1.97, -2.35):
            y = side * 0.48
            s.box(p(x, y, 0.972), 0.51, 0.505, 0.302, "Steel", r=0.076, bevel=0.023)
            for j in (-1, 1):
                m = "Cognac" if x > 0 else "Slate"
                s.box(
                    p(x + 0.169, y + 0.238 * j, 1.642), 0.157, 0.112, 0.749, m, r=0.051, bevel=0.035
                )
                s.beam(
                    p(x + 0.157, y + 0.135 * j, 2.093),
                    p(x + 0.046, y + 0.092 * j, 1.285),
                    0.055,
                    0.019,
                    "Tyre",
                    0.006,
                )
                s.box(
                    p(x + 0.056, y + 0.09 * j, 1.304), 0.056, 0.079, 0.084, "Titanium", bevel=0.013
                )
                s.box(p(x - 0.12, y + 0.32 * j, 1.437), 0.41, 0.09, 0.062, m, r=0.024, bevel=0.014)
                s.box(
                    p(x + 0.188, y + 0.171 * j, 1.655), 0.02, 0.007, 0.689, "Tangerine", bevel=0.002
                )
    panel(s, 2.97, 0.0, 1.723, 1.51, 1.476, 0.13, "Slate", 0.32)
    panel(s, 2.829, 0.0, 1.741, 1.21, 1.303, 0.042, "Steel", 0.22)
    panel(s, 2.782, 0.0, 1.74, 1.161, 1.258, 0.02, "Carbon", 0.21)
    s.box(p(2.75, 0.0, 1.752), 0.021, 0.009, 1.145, "Guide")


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
