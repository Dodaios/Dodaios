"""Bridge maintenance access, tie details, harbor lights and the pier waiting bay."""

from __future__ import annotations

import bpy

from campus_geom import UP, X, Y, p
from harbor_mesh import LAND, TRACK_X
from harbor_rail import END, START


def lamp(index, location):
    """Runtime anchor for the limited pool of local lights. The exporter supplies cm."""
    node = bpy.data.objects.new(f"QuayLamp_{index:03d}", None)
    node.empty_display_size = 0.104
    node.location = location
    bpy.context.collection.objects.link(node)


def chord(side, y):
    t = (y - START) / (END - START)
    shape = t * (1.0 - t) * 4
    return p(TRACK_X + side * (3.429 - 0.381 * shape), y, 9.774 + 19.713 * shape)


def arch(s):
    s.finish("Lead", (0.098, 0.034, 0.023), "metal", 0.446, 0.63)
    s.finish("Crown paint", (0.468, 0.085, 0.043), "paint", 0.473, 0.418)
    s.finish("Heat", (0.793, 0.374, 0.121), "glow", glow=1.646)
    s.finish("Inspection", (0.569, 0.521, 0.401), "metal", 0.415, 0.73)
    for side in (-1, 1):
        x = TRACK_X + side * 3.794
        # A continuous rolled flange and narrow utility pipes under the deck.
        for h, offset, material in ((8.171, 0.073, "Lead"), (8.308, -0.093, "Cable")):
            s.rod(
                p(x - side * offset, 30.248, h),
                p(x - side * offset, 125.752, h),
                0.066,
                material,
                8,
            )
        s.box(p(x, 78, 8.507), 0.109, 95.813, 0.094, "Crown paint")
        for i in range(24):
            y = 32 + i * 4
            q = p(x - side * 0.032, y, 8.891)
            s.box(q, 0.213, 0.174, 0.981, "Red oxide")
            for dz in (-0.271, 0.271):
                a = q + UP * dz
                s.rod(
                    a - X * 0.127, a + X * 0.127, 0.046, "Inspection", 6, smooth=False
                )
        for i in range(1, 24):
            y = 30 + i * 4.0
            lo = chord(side, y)
            fraction = (y - 30.0) / 96.0
            high = lo + UP * (3.217 * 4 * fraction * (1.0 - fraction))
            along = (chord(side, y + 0.216) - chord(side, y - 0.216)).normalized()
            # External doubled plates stand proud of the rolled arch webs.
            s.beam(
                lo - along * 0.337 + X * side * 0.228,
                lo + along * 0.337 + X * side * 0.228,
                0.044,
                0.595,
                "Crown paint",
                bevel=0.014,
            )
            s.beam(
                high - along * 0.424 + X * side * 0.342,
                high + along * 0.424 + X * side * 0.342,
                0.061,
                0.792,
                "Red oxide",
                bevel=0.012,
            )
            for sign in (-1, 1):
                pin = high + along * (sign * 0.238) + X * side * 0.377
                s.rod(
                    pin - X * 0.041,
                    pin + X * 0.041,
                    0.053,
                    "Inspection",
                    6,
                    smooth=False,
                )
            socket = p(TRACK_X + side * 3.409, y, 9.328)
            if (lo - socket).length > 3.1:
                s.rod(lo.lerp(socket, 0.091), lo, 0.136, "Red oxide", 8)
                for j in (0.023, 0.071):
                    c = lo.lerp(socket, j)
                    s.disc(c, 0.157, 0.068, "Steel", 8)
            # Inspection lamps with short cantilevered arms face toward the arch.
            if y in (38, 50, 62, 74, 82, 94, 106, 118):
                q = lo + X * side * 0.458 - UP * 0.178
                s.box(q, 0.507, 0.488, 0.128, "Lead", bevel=0.029)
                s.box(q + UP * 0.116, 0.326, 0.387, 0.124, "Heat", bevel=0.021)
                if side == 1:
                    lamp(
                        (38, 50, 62, 74, 82, 94, 106, 118).index(y),
                        q + X * 0.383 + UP * 0.639,
                    )
        for y in (30.083, 125.917):
            q = p(x, y, 9.116)
            s.box(q, 0.445, 2.214, 0.437, "Lead")
            s.box(q + UP * 0.287, 0.495, 2.294, 0.129, "Steel")
            for j in range(6):
                s.box(
                    q + p(0.22 * side, (j - 2.5) * 0.381, 0.172),
                    0.191,
                    0.12,
                    0.527,
                    "Vermilion",
                )
    s.place("Bowstring bearing plates")


def masonry(s):
    for i, y in enumerate((START, END)):
        for side in (-1, 1):
            at = p(TRACK_X + side * 4.154, y, 0.0)
            for k in range(12):
                h = -2.379 + 0.856 * k
                s.box(
                    at + UP * h,
                    0.194,
                    3.456,
                    0.818,
                    ("Granite", "Spall", "Ashlar", "Granite")[k % 4],
                )
            for sign in (-1, 1):
                s.box(
                    at + Y * sign * 1.613 + UP * 2.396,
                    0.498,
                    0.396,
                    10.639,
                    "Ashlar",
                    bevel=0.069,
                )
            for h in (1.783, 6.859):
                s.box(at + UP * h, 0.46, 3.862, 0.211, "Buff", bevel=0.024)
            # Dampened stone near the water, steel fender, catwalk and service ladder.
            s.box(at - UP * 2.431, 0.536, 3.962, 1.141, "Charcoal", bevel=0.073)
            s.box(at + UP * 7.661, 0.712, 4.048, 0.262, "Granite", bevel=0.027)
            ledge = at + X * side * 0.217 + UP * 7.172
            s.box(ledge, 0.268, 1.192, 0.312, "Iron", bevel=0.062)
            s.box(ledge + X * side * 0.122 - UP * 0.068, 0.119, 0.974, 0.133, "Lantern")
            lamp(8 + i * 2 + int(side > 0), ledge + X * side * 0.812 - UP * 0.38)
            for sign in (-1, 1):
                q = at + Y * sign * 0.366 + X * side * 0.391
                s.rod(q - UP * 1.807, q + UP * 6.037, 0.041, "Steel", 8)
            for k in range(17):
                s.box(
                    at + X * side * 0.394 + UP * (-1.644 + k * 0.455),
                    0.067,
                    0.777,
                    0.063,
                    "Inspection",
                )
            for j in range(2):
                anchor = at + p(side * 0.396, (-1 + 2 * j) * 1.146, -1.174)
                s.box(anchor, 0.364, 0.326, 3.657, "Pitch", bevel=0.054)
                s.box(anchor + UP * 1.279, 0.389, 0.353, 0.229, "Safety")
        for direction in (-1, 1):
            q = p(TRACK_X, y + direction * 1.873, 0.0)
            for k in range(7):
                x = (k - 3) * 1.105
                s.box(q + p(x, 0, 2.54), 0.174, 0.143, 10.391, "Spall")
            s.box(q + UP * 6.952, 8.236, 0.354, 0.258, "Buff")
            s.box(q + UP * 7.664, 8.871, 0.437, 0.313, "Ashlar")
            s.box(q + UP * 0.163, 8.224, 0.29, 0.198, "Ashlar")
    s.place("Capped bridge abutments")


def mooring(s):
    # The unoccupied river apron is a small passenger landing, not a second station.
    for k, j in enumerate((2, 6, 9, 15, 18, 22)):
        lamp(12 + k, p(-36.411 + j * 3.125, -32.102, LAND + 1.102))
    for k, x in enumerate((-92.77, -47.158, -4.783, 48.093)):
        q = p(x, 129.811, LAND)
        s.disc(q + UP * 0.198, 0.282, 0.396, "Iron", 10, 0.187)
        s.disc(q + UP * 2.578, 0.099, 4.839, "Blue steel", 10, 0.073)
        s.beam(q + UP * 4.966, q + UP * 5.396 - Y * 1.537, 0.127, 0.144, "Steel")
        s.beam(q + UP * 4.282, q + UP * 5.301 - Y * 1.224, 0.064, 0.071, "Iron")
        cap = q + UP * 5.347 - Y * 1.483
        s.box(cap, 0.413, 0.691, 0.216, "Iron", bevel=0.019)
        s.box(cap - UP * 0.132, 0.339, 0.557, 0.071, "Lantern", bevel=0.014)
        lamp(18 + k, cap - UP * 0.312)
    for k, y in enumerate((0.0, 72.0)):
        lamp(22 + k, p(150.227, y, LAND + 6.021))
    # Pier edge, irregular safety markings and a shelter scaled for pedestrians.
    for x in range(47, 58, 2):
        s.box(p(x, 128.179, LAND + 0.027), 1.173, 0.132, 0.029, "Safety")
    for x in (47.114, 56.416):
        s.box(p(x, 147.533, LAND + 0.031), 0.103, 32.332, 0.042, "Lime")
    for i in range(5):
        q = p(54.846, 134.119 + 2.981 * i, LAND)
        s.box(q + UP * 0.206, 0.442, 0.442, 0.411, "Granite", bevel=0.036)
        s.box(q + UP * 2.266, 0.173, 0.172, 4.292, "Blue steel")
        s.beam(
            q + X * 1.27 + UP * 4.206, q - X * 2.63 + UP * 4.533, 0.134, 0.162, "Steel"
        )
        s.beam(q + UP * 2.984, q - X * 1.933 + UP * 4.493, 0.114, 0.117, "Iron")
    for k in range(9):
        x = 52.414 + k * 0.422
        s.box(
            p(x, 140.13, 4.165 - 0.035 * k),
            0.416,
            12.772,
            0.161,
            "Copper patina" if k % 3 else "Bearing",
        )
    for i in range(3):
        q = p(53.841, 136.781 + i * 3.373, LAND)
        s.box(q + UP * 0.429, 0.707, 2.812, 0.179, "Coastal oak", bevel=0.037)
        for sign in (-1, 1):
            s.box(q + UP * 0.194 + Y * sign * 1.097, 0.436, 0.171, 0.382, "Iron")
        s.box(q + X * 0.327 + UP * 0.739, 0.094, 2.797, 0.472, "Coastal oak")
    for i in range(11):
        q = p(57.117, 131.704 + i * 3.281, LAND)
        s.rod(q, q + UP * 1.238, 0.057, "Iron", 7)
        if i < 10:
            for z in (0.616, 1.181):
                s.rod(q + UP * z, q + Y * 3.281 + UP * z, 0.036, "Steel", 6)
        if i in (1, 5, 8):
            s.disc(q + UP * 1.257, 0.101, 0.139, "Lantern", 10)
    s.place("Ferry waiting bay")


def build(s):
    arch(s)
    masonry(s)
    mooring(s)
