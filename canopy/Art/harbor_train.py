"""Articulated four-car airport express. Runtime animates a single rigid root."""

from __future__ import annotations

from math import pi

import bpy

from campus_geom import UP, X, Y, p, ringskin, rounded
from harbor_mesh import RAIL_Z, TRACK_X, put

LENGTH = 56.0


def bogie(s, center):
    s.box(center + UP * 0.51, 2.214, 2.505, 0.37, "Iron", r=0.162, bevel=0.034)
    s.box(center + UP * 0.724, 2.43, 2.238, 0.174, "Black", bevel=0.012)
    for d in (-0.876, 0.876):
        q = center + UP * 0.395 + Y * d
        s.rod(q - X * 0.906, q + X * 0.906, 0.135, "Steel", 10)
        for sign in (-1, 1):
            axle = q + X * sign * 0.755
            s.rod(axle - X * 0.074, axle + X * 0.074, 0.395, "Steel", 20)
            s.rod(axle - X * sign * 0.105, axle - X * sign * 0.064, 0.434, "Iron", 20)
            arm = q + X * sign * 1.153
            s.rod(arm - X * 0.063, arm + X * 0.063, 0.178, "Steel", 12)
            s.rod(arm - X * 0.073, arm + X * 0.073, 0.087, "Bright", 10)
            for i in range(3):
                s.disc(
                    arm + Y * 0.272 + UP * (0.077 + i * 0.077),
                    0.127,
                    0.048,
                    "Mill spring",
                    12,
                )
    for side in (-1, 1):
        s.box(
            center + X * side * 1.152 + UP * 0.482,
            0.129,
            2.33,
            0.217,
            "Blue steel",
            bevel=0.059,
        )
        s.box(
            center + X * side * 1.243 + UP * 0.498,
            0.051,
            0.837,
            0.115,
            "Black",
            bevel=0.016,
        )


def body(s, cab):
    # Constant ring topology lets the windscreen sweep back into a higher roof.
    if cab:
        sections = [
            (0.0, 1.011, 0.984, 1.721),
            (0.121, 1.209, 0.906, 1.886),
            (0.466, 1.367, 0.714, 2.081),
            (0.947, 1.434, 0.628, 2.36),
            (1.415, 1.485, 0.597, 2.814),
            (2.024, 1.54, 0.588, 3.319),
            (2.765, 1.569, 0.588, 3.665),
            (3.531, 1.571, 0.588, 3.768),
            (7.5, 1.571, 0.588, 3.768),
            (13.694, 1.571, 0.588, 3.768),
            (13.837, 1.50, 0.632, 3.69),
        ]
    else:
        sections = [
            (0.071, 1.463, 0.627, 3.671),
            (0.205, 1.571, 0.588, 3.768),
            (13.689, 1.571, 0.588, 3.768),
            (13.884, 1.471, 0.621, 3.657),
        ]
    hoops = []
    for y, width, low, top in sections:
        edge = rounded(width * 2, top - low, min(0.414, (top - low) * 0.239), 5)
        hoops.append([p(x, y, z + (low + top) * 0.5) for x, z in edge])
    ringskin(s.mesh("Glacier"), hoops, smooth=True)
    for sign in (-1, 1):
        lo = 3.31 if cab else 0.271
        dy = 13.72 - lo
        at = p(sign * 1.569, lo + dy * 0.5)
        s.box(at + UP * 2.489, 0.029, dy, 1.229, "Carriage", bevel=0.011)
        s.box(at + UP * 1.719, 0.037, dy, 0.089, "Signal red", bevel=0.011)
        s.box(at + UP * 1.107, 0.046, dy, 0.481, "Fjord", bevel=0.015)
        s.box(at + UP * 1.365, 0.044, dy, 0.033, "Bright")
        s.box(at + UP * 3.25, 0.038, dy, 0.085, "Fjord", bevel=0.012)
        for k in range(2 if not cab else 1):
            y = (1.845 if k == 0 else 12.086) if not cab else 4.491
            q = p(sign * 1.596, y, 1.964)
            s.box(q, 0.041, 1.124, 2.209, "Signal red", bevel=0.014)
            for side in (-1, 1):
                s.box(
                    q + Y * side * 0.552 + X * sign * 0.032,
                    0.031,
                    0.041,
                    2.131,
                    "Black",
                )
                s.box(
                    q + Y * side * 0.265 + X * sign * 0.032 + UP * 0.462,
                    0.023,
                    0.421,
                    0.886,
                    "Carriage",
                    bevel=0.009,
                )
            s.box(q + X * sign * 0.032, 0.021, 0.022, 2.076, "Iron")
            s.box(q - UP * 1.076, 0.221, 1.126, 0.06, "Steel")
        for k in range(6):
            y = (5.901 if cab else 3.362) + k * 1.368
            q = p(sign * 1.598, y, 2.481)
            s.box(q, 0.043, 1.143, 0.901, "Black", bevel=0.018)
            s.box(q + X * sign * 0.023, 0.016, 1.052, 0.811, "Daylight", bevel=0.006)
            s.box(q + X * sign * 0.036 + UP * 0.319, 0.013, 1.011, 0.098, "Saloon")
            s.box(q + X * sign * 0.037 - UP * 0.248, 0.014, 1.026, 0.155, "Carriage")
            if k % 3 == 0:
                s.box(q + X * sign * 0.038, 0.016, 0.027, 0.811, "Iron")
        # Flush service panels and reflective edge strips at the bogie fairings.
        for k in range(9):
            c = p(sign * 1.578, lo + 0.416 + k * (dy - 0.81) / 8, 0.915)
            s.box(c + X * sign * 0.021, 0.014, 0.024, 0.226, "Blue steel")
    s.box(p(0, 7.364, 0.764), 2.623, 11.892, 0.708, "Iron", r=0.179, bevel=0.096)
    bogie(s, p(0, 3.344 if cab else 2.238))
    bogie(s, p(0, 11.563))
    # Roof-mounted ventilation and a folded collector on the intermediate cars.
    for y in (5.413, 9.748):
        s.box(p(0, y, 3.801), 1.713, 2.881, 0.173, "Steel", r=0.123, bevel=0.023)
        for sign in (-1, 1):
            for i in range(14):
                s.box(
                    p(sign * 0.434, y - 1.153 + i * 0.169, 3.896),
                    0.671,
                    0.081,
                    0.017,
                    "Iron",
                )
    for sign in (-1, 1):
        s.box(p(sign * 1.016, 8.678, 3.779), 0.093, 9.771, 0.061, "Bright", bevel=0.014)
    if not cab:
        for sign in (-1, 1):
            q = p(sign * 0.509, 1.423, 3.767)
            s.disc(q + UP * 0.082, 0.116, 0.157, "Fjord", 10)
            knee = q + p(0, 0.957, 0.417)
            s.beam(q + UP * 0.121, knee, 0.057, 0.073, "Iron")
            s.beam(knee, q + p(0, 0.224, 0.692), 0.046, 0.058, "Signal red")
        for dy in (1.524, 1.753):
            s.rod(p(-0.889, dy, 4.466), p(0.889, dy, 4.466), 0.023, "Cable", 8)
    if not cab:
        return
    # Nose trim follows the actual sloping shells rather than a vertical plane.
    for a, b in zip(sections[3:7], sections[4:8]):

        def line(v):
            y, width, _, top = v
            return [p(-width * 0.73, y, top + 0.018), p(width * 0.73, y, top + 0.018)]

        low, high = line(a), line(b)
        s.polygon([low[0], low[1], high[1], high[0]], "Carriage")
        s.beam(
            (low[0] + low[1]) * 0.5, (high[0] + high[1]) * 0.5, 0.038, 0.019, "Steel"
        )
        for sign in (-1, 1):
            s.beam(
                p(sign * a[1] * 0.735, a[0], a[3]),
                p(sign * b[1] * 0.735, b[0], b[3]),
                0.054,
                0.049,
                "Iron",
            )
    for side in (-1, 1):
        for i in range(6):
            a = sections[i]
            b = sections[i + 1]
            start = p(side * (a[1] + 0.016), a[0], 1.302 + 0.111 * min(i, 4))
            end = p(side * (b[1] + 0.016), b[0], 1.302 + 0.111 * min(i + 1, 4))
            s.beam(start, end, 0.045, 0.086, "Signal red")
        s.beam(end, p(side * 1.587, 3.319, 1.719), 0.045, 0.086, "Signal red")
        s.box(
            p(0.693 * side, -0.013, 1.445),
            0.468,
            0.081,
            0.088,
            "Headlight",
            bevel=0.036,
        )
        s.box(p(side * 1.456, 1.375, 1.877), 0.067, 0.669, 0.168, "Black", bevel=0.033)
    s.box(p(0, -0.024, 1.302), 2.041, 0.039, 0.083, "Signal red", bevel=0.013)
    s.box(p(0, -0.027, 1.201), 1.831, 0.085, 0.144, "Fjord", bevel=0.031)
    s.box(p(0, -0.041, 1.462), 0.729, 0.065, 0.201, "Carriage", bevel=0.021)
    for k in range(7):
        s.box(p((k - 3) * 0.082, -0.081, 1.479), 0.037, 0.018, 0.058, "Lantern")
    s.box(p(0, 0.592, 0.743), 2.387, 0.677, 0.321, "Iron", r=0.179, bevel=0.066)


def build(s):
    s.finish("Mill spring", (0.31, 0.17, 0.052), "metal", 0.44, 0.552)
    root = bpy.data.objects.new("HarborExpress", None)
    root["cp_move"] = "HarborExpress"
    root.location = p(TRACK_X, 24.0, RAIL_Z)
    root.empty_display_size = 0.14
    bpy.context.collection.objects.link(root)
    body(s, True)
    cab = s.asset("Express driving car")
    put(cab, parent=root)
    put(cab, p(0, LENGTH), pi, parent=root)
    body(s, False)
    coach = s.asset("Express trailer")
    put(coach, p(0, 14.0), parent=root)
    put(coach, p(0, 42.0), pi, parent=root)
    for y in (14.0, 28.0, 42.0):
        s.box(p(0, y, 2.068), 2.341, 0.562, 2.473, "Black", r=0.184, bevel=0.079)
        for dy in (-0.083, 0, 0.083):
            s.box(p(0, y + dy, 2.09), 2.38, 0.043, 2.51, "Iron", bevel=0.016)
    s.place("Express diaphragms", parent=root)
