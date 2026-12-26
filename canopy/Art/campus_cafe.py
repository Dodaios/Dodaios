"""Coffee counter, brewing appliances, service cabinets and lounge tables."""

from __future__ import annotations

from math import cos, pi, sin, tau
from random import Random

from campus_gardens import ring, round_table
from campus_geom import UP, X, Y, circle, p, rounded
from campus_library import lathe, vase
from campus_pods import chair, teacup


def machine(s, q):
    """Two-group countertop machine with a plumbed wand and cup warmer."""
    s.box(q + p(0, 0.176, 0.307), 1.25, 0.331, 0.546, "Pewter", r=0.051, bevel=0.012)
    s.box(q + UP * 0.072, 1.31, 0.722, 0.111, "Nickel", r=0.080, bevel=0.015)
    s.box(q + UP * 0.531, 1.322, 0.632, 0.247, "Nickel", r=0.066, bevel=0.022)
    s.box(q + p(0, -0.310, 0.528), 1.181, 0.041, 0.14, "Ink", r=0.013, bevel=0.009)
    s.box(q + p(0, -0.184, 0.134), 1.156, 0.264, 0.018, "Ink")
    for i in range(27):
        s.box(q + p((i - 13) * 0.041, -0.183, 0.145), 0.009, 0.257, 0.012, "Nickel")
    for sign in (-1, 1):
        a = q + p(sign * 0.280, -0.201, 0.390)
        s.disc(a, 0.114, 0.092, "Pewter", 18)
        s.disc(a - UP * 0.057, 0.091, 0.052, "Nickel", 18)
        s.rod(
            a + p(0, -0.064, -0.064),
            a + p(sign * 0.139, -0.289, -0.064),
            0.023,
            "Iron",
            10,
        )
        s.rod(a - UP * 0.051, a - UP * 0.101, 0.023, "Brass", 8)
        teacup(s, q + p(sign * 0.280, -0.207, 0.152))
        # Service gauges and pilot lamps.
        g = q + p(sign * 0.492, -0.342, 0.532)
        s.rod(g, g - Y * 0.041, 0.061, "Brass", 16)
        s.rod(g - Y * 0.042, g - Y * 0.046, 0.050, "Porcelain", 16)
        s.rod(g - Y * 0.047, g - Y * 0.047 + p(0.024, 0, 0.027), 0.005, "Iron", 6)
        for i in range(4):
            c = q + p(sign * (0.098 + i * 0.084), -0.331, 0.525)
            s.rod(c, c - Y * 0.011, 0.016, "Lightstrip" if i == 0 else "Nickel", 8)
        w = q + p(sign * 0.559, -0.157, 0.416)
        mid = w + p(sign * 0.166, -0.054, -0.138)
        s.rod(w, mid, 0.016, "Nickel", 8)
        s.rod(mid, mid - UP * 0.171, 0.014, "Nickel", 8)
        s.rod(mid - UP * 0.15, mid - UP * 0.196, 0.023, "Pewter", 8)
        s.box(
            q + p(sign * 0.636, 0.024, 0.219), 0.079, 0.362, 0.35, "Walnut", bevel=0.012
        )
    for i in range(6):
        s.disc(
            q + p(-0.427 + 0.172 * i, 0.049, 0.721),
            0.064,
            0.132,
            "Porcelain",
            14,
            0.041,
        )
    for i in range(3):
        q0 = q + p(-0.545, 0.24 - 0.187 * i, 0.740)
        s.rod(q0, q0 + X * 1.09, 0.009, "Brass", 8)


def grinder(s, q):
    s.box(q + UP * 0.038, 0.324, 0.429, 0.073, "Nickel", r=0.032, bevel=0.008)
    s.disc(q + p(0, 0.057, 0.270), 0.131, 0.428, "Ink", 20, 0.143)
    s.disc(q + p(0, 0.057, 0.489), 0.148, 0.074, "Brass", 20)
    s.disc(q + p(0, 0.057, 0.625), 0.088, 0.198, "Walnut", 18, 0.164)
    s.disc(q + p(0, 0.057, 0.679), 0.102, 0.314, "Pod glass", 18, 0.189)
    s.disc(q + p(0, 0.057, 0.844), 0.197, 0.039, "Pewter", 20)
    s.box(q + p(0, -0.097, 0.349), 0.11, 0.144, 0.139, "Nickel", r=0.012, bevel=0.009)
    s.disc(q + p(0, -0.134, 0.164), 0.068, 0.173, "Pewter", 14, 0.077)


def stool(s, q):
    s.disc(q + UP * 0.031, 0.211, 0.062, "Bronze", 24, 0.186)
    s.disc(q + UP * 0.367, 0.036, 0.668, "Brass", 12)
    s.disc(q + UP * 0.692, 0.203, 0.083, "Pine", 20, 0.24)
    s.disc(q + UP * 0.761, 0.256, 0.087, "Canvas", 24, 0.239)
    s.sweep(
        ring(q, 0.196, 20), circle(0.013, 6), "Brass", dz=0.286, loop=True, smooth=True
    )
    s.rod(q + p(-0.193, 0, 0.286), q + p(0.193, 0, 0.286), 0.014, "Brass", 6)


def gallery(s, center):
    s.group = "Roastery shelves"
    x, y = center.x, center.y
    rng = Random(134)
    s.box(
        center + p(0, 0.25, 1.815), 10.475, 0.415, 3.63, "Walnut", r=0.121, bevel=0.018
    )
    s.box(
        center + p(0, -0.141, 0.507),
        10.388,
        0.745,
        0.979,
        "Chestnut",
        r=0.073,
        bevel=0.013,
    )
    s.box(
        center + p(0, -0.161, 1.018), 10.57, 0.839, 0.091, "Basalt", r=0.09, bevel=0.017
    )
    s.box(
        center + p(0, -0.128, 3.549), 10.636, 0.899, 0.205, "Pine", r=0.09, bevel=0.013
    )
    s.box(center + p(0, -0.49, 3.431), 10.479, 0.037, 0.046, "Lightstrip")
    for i in range(16):
        c = center + p((i - 7.5) * 0.635, -0.518, 0.531)
        s.box(c, 0.616, 0.07, 0.822, "Honey", bevel=0.009)
        s.box(c + p(0, -0.056, 0.249), 0.287, 0.038, 0.024, "Brass")
    for i in range(7):
        c = center + p((i - 3) * 1.69, 0, 1.06)
        s.box(c + p(0, -0.179, 1.16), 0.085, 0.512, 2.38, "Honey", bevel=0.008)
    for bay in range(6):
        q = center + p((bay - 2.5) * 1.69, -0.216, 1.063)
        if bay in (2, 3):
            s.box(q + p(0, 0.161, 1.41), 1.51, 0.072, 1.57, "Pine", bevel=0.013)
            s.box(q + p(0, 0.104, 1.41), 1.417, 0.058, 1.465, "Ink", bevel=0.017)
            # Pictographic tasting menu using recessed brass inlays.
            for j in range(5):
                c = q + p(-0.51, 0.069, 1.896 - j * 0.224)
                s.rod(c, c - Y * 0.01, 0.038, "Champagne", 10)
                w = rng.uniform(0.465, 0.808)
                s.box(c + p(0.113 + w * 0.5, 0, 0.015), w, 0.012, 0.021, "Pages")
                s.box(
                    c + p(0.113 + w * 0.34, 0, -0.036),
                    w * 0.68,
                    0.012,
                    0.011,
                    "Champagne",
                )
                s.box(c + p(1.002, 0, 0.008), 0.105, 0.013, 0.024, "Pages")
            continue
        for row in range(4):
            a = q + UP * (row * 0.564)
            if row:
                s.box(a, 1.609, 0.469, 0.071, "Birch", bevel=0.009)
                s.box(a + p(0, -0.194, -0.042), 1.55, 0.032, 0.016, "Lightstrip")
            for i in range(6):
                b = a + p(
                    (i - 2.5) * 0.245, rng.uniform(-0.041, 0.057), 0.036 if row else 0
                )
                color = rng.choice(
                    ("Porcelain", "Olive", "Honey", "Chestnut", "Ocean", "Canvas")
                )
                if row == 1 or (i + bay) % 5 == 0:
                    h = rng.uniform(0.21, 0.33)
                    s.disc(b + UP * (h / 2), 0.079, h, color, 12)
                    s.disc(b + UP * h, 0.084, 0.036, "Brass", 12)
                    s.disc(b + UP * (h * 0.51), 0.081, 0.081, "Pages", 12)
                elif row == 2 or i in (0, 1, 2):
                    for k in range(rng.randint(1, 3)):
                        s.disc(
                            b + UP * (0.067 + k * 0.094),
                            0.058,
                            0.132,
                            "Porcelain",
                            12,
                            0.078,
                        )
                        s.disc(b + UP * (0.134 + k * 0.094), 0.067, 0.003, "Basalt", 12)
                else:
                    vase(s, b, rng.uniform(0.25, 0.36), color, i + row)
    machine(s, p(x, y - 0.209, 1.064))
    for sign in (-1, 1):
        grinder(s, p(x + sign * 1.178, y - 0.24, 1.064))
        grinder(s, p(x + sign * 1.637, y - 0.24, 1.064))


def pastry_case(s, at):
    s.box(at + UP * 0.044, 1.567, 0.702, 0.089, "Pewter", r=0.05, bevel=0.008)
    for h in (0.101, 0.313, 0.541):
        s.box(at + UP * h, 1.506, 0.682, 0.019, "Pod glass", r=0.032)
        s.box(at + p(0, -0.345, h), 1.526, 0.018, 0.024, "Champagne")
    for sign in (-1, 1):
        c = at + p(sign * 0.752, 0, 0.312)
        s.box(c, 0.011, 0.671, 0.456, "Pod glass")
        for side in (-1, 1):
            s.box(c + p(0, side * 0.327), 0.024, 0.023, 0.467, "Brass")
    s.box(at + p(0, -0.329, 0.321), 1.469, 0.009, 0.410, "Pod glass")
    for h in (0.117, 0.329):
        for i in range(5):
            for j in range(2):
                c = at + p((i - 2) * 0.262, (j - 0.5) * 0.249, h)
                s.disc(c, 0.119, 0.022, "Porcelain", 14)
                s.disc(c + UP * 0.063, 0.095, 0.082, "Honey", 14, 0.088)
                s.disc(
                    c + UP * 0.114, 0.088, 0.027, "Walnut" if j else "Pages", 14, 0.072
                )


def counter(s):
    s.group = "Espresso island"
    q = p(18.64, 17.844)
    s.box(q + UP * 0.095, 10.06, 1.449, 0.191, "Bronze", r=0.697, bevel=0.018, steps=10)
    s.box(
        q + UP * 0.551, 10.297, 1.563, 0.891, "Basalt", r=0.733, bevel=0.024, steps=12
    )
    s.box(q + UP * 0.981, 10.34, 1.594, 0.065, "Brass", r=0.745, bevel=0.008, steps=12)
    s.box(q + UP * 1.045, 10.536, 1.764, 0.101, "Joint", r=0.808, bevel=0.021, steps=12)
    s.box(
        q + UP * 1.088, 10.543, 1.769, 0.034, "Basalt", r=0.812, bevel=0.008, steps=12
    )
    perimeter = [q + p(x, y) for x, y in rounded(10.347, 1.61, 0.765, 16)]
    s.band(perimeter, 0.018, 0.021, "Lightstrip", dz=0.939, loop=True)
    for sign in (-1, 1):
        for i in range(17):
            theta = -0.5 * pi + i * pi / 16
            u = p(sign * cos(theta), sin(theta))
            base = q + p(sign * 4.417, 0) + u * 0.779
            s.rod(base + UP * 0.171, base + UP * 0.91, 0.021, "Brass", 8)
    for x in (-3.82, -2.62, -1.42, -0.22, 0.98, 2.18):
        stool(s, q + p(x, -1.323))
    s.rod(q + p(-4.063, -0.937, 0.256), q + p(3.88, -0.937, 0.256), 0.022, "Brass", 10)
    for x in (-4.037, -1.533, 0.966, 3.849):
        s.rod(q + p(x, -0.779, 0.256), q + p(x, -0.946, 0.256), 0.021, "Brass", 8)
    pastry_case(s, q + p(3.61, -0.085, 1.104))
    grinder(s, q + p(-4.102, 0.171, 1.106))
    for i in range(4):
        teacup(s, q + p(-2.486 + i * 0.746, -0.296, 1.106))
    # Service terminal and a pair of fluted ceramic cups.
    c = q + p(1.659, 0.09, 1.105)
    s.box(c + UP * 0.019, 0.38, 0.344, 0.038, "Ink", r=0.066)
    s.rod(c, c + p(0, 0.082, 0.26), 0.034, "Bronze", 10)
    s.box(c + p(0, 0.079, 0.318), 0.489, 0.063, 0.321, "Ink", bevel=0.016)
    s.box(c + p(0, 0.043, 0.318), 0.453, 0.016, 0.276, "Ocean")
    for i in range(2):
        vase(s, q + p(-3.483 + i * 0.242, 0.24, 1.105), 0.261, "Porcelain", 1)
    # A cantilevered light shelf supports hand-blown opal pendants.
    for sign in (-1, 1):
        a = q + p(sign * 4.77, 3.070, 3.611)
        s.beam(a, a - Y * 3.18, 0.147, 0.206, "Honey", bevel=0.015)
    s.beam(
        q - p(4.901, 0, -3.601),
        q + p(4.901, 0, 3.601),
        0.147,
        0.193,
        "Honey",
        bevel=0.015,
    )
    globe = (
        (-0.188, 0.052),
        (-0.145, 0.122),
        (-0.074, 0.167),
        (0.0, 0.181),
        (0.074, 0.167),
        (0.145, 0.122),
        (0.188, 0.052),
    )
    for i in range(5):
        c = q + p((i - 2) * 2.144, 0, 2.447 + (i % 2) * 0.124)
        s.rod(c + UP * 0.19, p(c.x, c.y, 3.558), 0.009, "Bronze", 6)
        s.disc(c + UP * 0.203, 0.059, 0.096, "Brass", 14)
        lathe(s, c, globe, "Opal", 16)


def build(s):
    gallery(s, p(18.64, 20.941))
    counter(s)
    s.group = "Cafe tables"
    for i, (x, y) in enumerate(((26.186, 17.189), (29.726, 17.351), (27.833, 19.713))):
        q = p(x, y)
        round_table(s, q, 0.662, 0.758)
        for j in range(3):
            angle = i * 0.434 + tau * j / 3
            if j == 2 and i == 2:
                continue
            u = p(cos(angle), sin(angle))
            chair(s, q + u * 1.017, angle, "Canvas" if i != 1 else "Sage")
            teacup(s, q + u * 0.396 + UP * 0.758)
        vase(s, q + UP * 0.758, 0.221, "Sage", 1)
