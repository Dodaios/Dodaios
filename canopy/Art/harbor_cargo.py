"""Quayside gantries, reusable freight containers, working vessels and moorings."""

from __future__ import annotations

from math import cos, pi
from random import Random

from campus_geom import UP, X, Y, p, ringskin
from harbor_mesh import LAND, SEA, put


def gangway(s, a, b, depth, width, sections, paint):
    t = (b - a).normalized()
    rt = t.cross(UP).normalized()
    up = rt.cross(t)
    for side in (-1, 1):
        for z in (0, -depth):
            delta = rt * (width * 0.5 * side) + up * z
            s.beam(a + delta, b + delta, 0.249, 0.247, paint, bevel=0.021)
        for i in range(sections):
            q0 = a.lerp(b, i / sections) + rt * (width * 0.5 * side)
            q1 = a.lerp(b, (i + 1) / sections) + rt * (width * 0.5 * side)
            s.beam(q0, q0 - up * depth, 0.114, 0.117, paint)
            s.beam(
                q0 if i % 2 else q0 - up * depth,
                q1 - up * depth if i % 2 else q1,
                0.117,
                0.139,
                paint,
            )
            if side == 1:
                s.beam(q0, q0 - rt * width, 0.187, 0.134, "Blue steel")
    s.beam(a - up * 0.121, b - up * 0.121, width, 0.147, "Iron", endcut=0.031)


def rail(s, a, b, count):
    s.rod(a + UP * 1.03, b + UP * 1.03, 0.026, "Safety", 6)
    s.rod(a + UP * 0.549, b + UP * 0.549, 0.021, "Iron", 6)
    for i in range(count):
        q = a.lerp(b, i / count)
        s.rod(q, q + UP * 1.031, 0.033, "Steel", 6)


def cargo_box(s, paint):
    s.box(p(0, 0, 1.311), 12.114, 2.388, 2.565, paint, bevel=0.039)
    for sign in (-1, 1):
        for h in (0.089, 2.526):
            s.box(p(0, sign * 1.216, h), 12.133, 0.096, 0.148, "Blue steel")
        for k in range(24):
            # Folded sheet ribs share their concealed backs with the container wall.
            center = -5.814 + k * 0.504
            row = [
                p(center + sign * x, sign * y, 0.139)
                for x, y in (
                    (-0.111, 1.19),
                    (-0.081, 1.236),
                    (0.081, 1.236),
                    (0.111, 1.19),
                )
            ]
            for a, b in zip(row, row[1:]):
                s.polygon((b, a, a + UP * 2.322, b + UP * 2.322), paint)
        for side in (-1, 1):
            s.box(p(sign * 6.076, side * 1.168, 1.301), 0.099, 0.115, 2.567, "Iron")
            s.box(p(sign * 6.083, side * 0.553, 1.291), 0.054, 1.034, 2.296, paint)
            for x in (0.249, 0.857):
                s.box(p(sign * 6.132, x * side, 1.298), 0.043, 0.051, 2.193, "Steel")
        s.box(p(5.017, sign * 1.244, 2.109), 0.911, 0.022, 0.271, "Glacier")
        s.box(p(4.974, sign * 1.256, 2.108), 0.651, 0.012, 0.084, "Ink stencil")


def gantry(s):
    # Rails on two orthogonal axes move the portal and the suspended trolley.
    for sign in (-1, 1):
        x = 6.25 * sign
        for direction in (-1, 1):
            foot = p(x, 7.194 * direction, 0.589)
            head = p(x, 4.114 * direction, 24.291)
            s.box(foot, 1.518, 7.061, 1.112, "Blue steel", bevel=0.094)
            for k in (-2.364, 0, 2.364):
                q = foot + Y * k
                s.rod(q - X * 0.871, q + X * 0.871, 0.514, "Iron", 12)
                s.rod(q - X * 0.894, q + X * 0.894, 0.289, "Bright", 10)
            s.beam(foot, head, 1.122, 1.092, "Safety", bevel=0.069)
            s.beam(
                foot + UP * 1.379,
                p(-x, 4.146 * direction, 23.996),
                0.408,
                0.433,
                "Safety",
            )
            s.beam(
                head,
                p(x * 0.369, 3.682 * direction, 41.315),
                0.714,
                0.739,
                "Safety",
                bevel=0.042,
            )
            s.beam(head, p(x, 4.114 * direction, 26.289), 0.743, 0.741, "Safety")
        s.box(p(x, 0, 23.812), 1.767, 10.631, 1.318, "Safety", bevel=0.041)
        s.box(p(x, 0, 26.001), 1.24, 10.783, 0.511, "Steel")
        s.box(p(x, 0, 27.017), 1.021, 10.781, 0.756, "Safety")
        s.box(p(x * 0.369, 0, 41.23), 1.282, 8.44, 0.745, "Safety", bevel=0.041)
        s.disc(p(x * 0.369, 0, 41.702), 0.159, 0.277, "Brake", 10)
    for side in (-1, 1):
        q = p(-41.374, side * 3.402, 27.171)
        b = p(24.16, side * 3.402, 27.171)
        gangway(s, q, b, 2.337, 0.941, 24, "Safety")
        rail(
            s, q + Y * side * 0.411 + UP * 0.122, b + Y * side * 0.411 + UP * 0.122, 26
        )
        peak = p(-2.307, side * 3.682, 41.315)
        for pos in (-39.787, -29.164, -16.014):
            s.rod(peak, p(pos, side * 3.402, 27.29), 0.076, "Iron", 8)
        s.rod(
            p(2.307, side * 3.682, 41.315),
            p(23.61, side * 3.402, 27.181),
            0.113,
            "Steel",
            8,
        )
        for x in (-40.729, -23.881, -5.151, 11.419, 23.883):
            s.box(p(x, side * 3.429, 24.612), 0.593, 0.533, 0.15, "Lantern")
        s.box(p(-40.891, side * 3.406, 27.347), 0.268, 0.372, 0.398, "Brake")
    for x in (-41.14, 23.711):
        s.box(p(x, 0, 25.98), 0.897, 7.891, 2.376, "Safety")
        s.box(p(x - 0.46, 0, 25.823), 0.039, 6.544, 0.532, "Glacier")
    # Machinery housing, access bridge and operator cab.
    s.box(p(16.81, 0, 25.71), 11.965, 5.939, 5.157, "Glacier", bevel=0.284)
    s.box(p(16.81, 0, 28.299), 12.274, 6.589, 0.39, "Slate grey", bevel=0.046)
    for side in (-1, 1):
        for j in range(5):
            s.box(
                p(14.019, side * 2.995, 24.762 + j * 0.477),
                4.397,
                0.092,
                0.237,
                "Steel",
            )
        s.box(p(19.332, side * 2.998, 25.761), 2.014, 0.146, 3.711, "Safety")
    at = p(-16.349, 0, 24.296)
    s.box(at, 4.941, 8.779, 0.916, "Iron", bevel=0.112)
    s.box(at + p(0.51, 4.98, -1.198), 3.157, 2.188, 3.012, "Safety", bevel=0.112)
    s.box(at + p(0.51, 5.061, -1.069), 3.243, 2.189, 1.621, "Daylight", bevel=0.029)
    s.box(at + p(0.51, 6.16, -0.489), 2.767, 0.052, 0.134, "Saloon")
    for side in (-1, 1):
        for j in (-1, 1):
            q = at + p(side * 1.681, j * 2.095, 0)
            s.rod(q, q + p(-0.622 * side, 2.391 * j, -10.984), 0.041, "Iron", 6)
            s.rod(q, q + p(-0.86 * side, 2.591 * j, -10.984), 0.026, "Steel", 6)
    s.box(at - UP * 11.127, 2.589, 12.119, 0.491, "Safety", bevel=0.032)
    for sign in (-1, 1):
        s.box(
            at + Y * sign * 5.79 - UP * 11.141, 2.842, 0.617, 0.87, "Iron", bevel=0.026
        )
        s.box(at + X * sign * 1.311 - UP * 11.218, 0.078, 8.919, 0.177, "Black")


def hull(s, stations, paint):
    rings = []
    for y, r, bottom, top in stations:
        shape = (
            (-r * 0.59, bottom),
            (r * 0.59, bottom),
            (r * 0.86, bottom * 0.717),
            (r, top * 0.711),
            (r, top),
            (-r, top),
            (-r, top * 0.711),
            (-r * 0.86, bottom * 0.717),
        )
        rings.append([p(x, y, z) for x, z in shape])
    ringskin(s.mesh(paint), rings)
    for side in (-1, 1):
        for a, b in zip(stations, stations[1:]):
            u = p(side * a[1], a[0], a[3] - 0.122)
            v = p(side * b[1], b[0], b[3] - 0.122)
            s.beam(u, v, 0.119, 0.182, "Glacier", bevel=0.024)


def deckhouse(s, q, w, d, h):
    s.box(q + UP * (h * 0.5), w, d, h, "Glacier", r=0.229, bevel=0.081)
    s.box(
        q + UP * (h * 0.681),
        w + 0.066,
        d + 0.053,
        h * 0.358,
        "Carriage",
        r=0.166,
        bevel=0.057,
    )
    s.box(q + UP * h, w + 0.462, d + 0.477, 0.244, "Iron", r=0.193, bevel=0.044)
    for sign in (-1, 1):
        for j in range(6):
            s.box(
                q + p((j - 2.5) * w / 6, sign * (d / 2 + 0.034), h * 0.683),
                0.069,
                0.049,
                h * 0.343,
                "Glacier",
            )
        for j in range(4):
            s.box(
                q + p(sign * (w / 2 + 0.043), (j - 1.5) * d / 4, h * 0.678),
                0.052,
                0.059,
                h * 0.345,
                "Glacier",
            )
    s.disc(q + UP * (h + 1.619), 0.116, 3.248, "Steel", 10, 0.058)
    s.box(q + UP * (h + 2.449), 3.389, 0.116, 0.104, "Steel")
    s.disc(q + UP * (h + 3.291), 0.098, 0.193, "Lantern", 8)


def feeder(s):
    stations = (
        (-34, 1.28, -1.021, 3.652),
        (-32, 4.036, -2.841, 3.261),
        (-27, 6.017, -3.137, 2.818),
        (-20, 6.487, -3.281, 2.778),
        (20, 6.487, -3.281, 2.778),
        (29, 5.622, -2.734, 2.875),
        (33, 4.481, -2.518, 2.968),
    )
    hull(s, stations, "Red oxide")
    s.box(p(0, 20, 5.289), 10.779, 8.682, 5.018, "Glacier", r=0.291, bevel=0.109)
    deckhouse(s, p(0, 19.038, 7.791), 11.763, 5.287, 3.687)
    for side in (-1, 1):
        rail(s, p(side * 6.383, -19, 2.78), p(side * 6.383, 19.9, 2.78), 18)
        s.box(
            p(side * 3.812, 26.204, 6.481),
            1.791,
            2.828,
            7.53,
            "Safety",
            r=0.429,
            bevel=0.117,
        )
        s.box(
            p(side * 3.812, 26.204, 10.167),
            1.921,
            3.026,
            0.659,
            "Black",
            r=0.357,
            bevel=0.115,
        )
        for i in range(14):
            s.box(p(side * 6.379, -18 + i * 2.709, 2.129), 0.128, 0.628, 0.146, "Iron")
    for y in (-22.0, -28.0):
        s.disc(p(0, y, 3.458), 0.747, 1.179, "Steel", 16)
        s.disc(p(0, y, 4.147), 0.872, 0.296, "Iron", 16)
    s.box(p(0, -29.419, 5.043), 0.173, 0.243, 3.721, "Steel")
    s.disc(p(0, -29.419, 6.998), 0.136, 0.259, "Lantern", 10)


def tug(s):
    stations = (
        (-8.277, 0.46, -0.667, 1.689),
        (-6.436, 1.943, -1.39, 1.468),
        (-3.241, 2.531, -1.471, 1.399),
        (4.39, 2.531, -1.471, 1.399),
        (6.817, 1.966, -1.183, 1.487),
    )
    hull(s, stations, "Fjord")
    s.box(p(0, -0.331, 2.165), 3.429, 6.441, 1.523, "Safety", r=0.176, bevel=0.078)
    deckhouse(s, p(0, -1.632, 2.914), 3.849, 3.429, 2.439)
    for side in (-1, 1):
        for i in range(6):
            q = p(side * 2.493, -2.948 + i * 1.372, 0.794)
            s.rod(q - X * 0.161, q + X * 0.161, 0.472, "Black", 12)
            s.rod(q - X * 0.189, q + X * 0.189, 0.194, "Steel", 12)
        s.box(
            p(side * 1.382, 2.331, 3.612),
            0.506,
            0.913,
            2.24,
            "Iron",
            r=0.091,
            bevel=0.059,
        )
        s.box(p(side * 1.382, 2.331, 4.461), 0.561, 0.99, 0.252, "Signal red")
        rail(s, p(side * 2.386, -3.11, 1.4), p(side * 2.386, 4.237, 1.4), 6)
    s.disc(p(0, 4.717, 1.861), 0.68, 0.879, "Iron", 14)
    s.disc(p(0, 4.717, 2.31), 0.833, 0.149, "Safety", 14)


def build(s):
    s.finish("Ink stencil", (0.016, 0.017, 0.024), "paint")
    s.finish("Slate grey", (0.216, 0.242, 0.231), "metal", 0.408, 0.579)
    rng = Random(87)
    boxes = []
    for paint in (
        "Signal red",
        "Fjord",
        "Petrol",
        "Glacier",
        "Blue steel",
        "Safety",
        "Red oxide",
    ):
        cargo_box(s, paint)
        boxes.append(s.asset("Intermodal " + paint))
    gantry(s)
    crane = s.asset("Gantry crane")
    for y in (-70.87, -47.245, 127.51, 149.223):
        x = 123.293 if y < 0 else 128.491
        put(crane, p(x, y, LAND + 0.137))
        # One suspended container on every other crane.
        if y < -60 or 115 < y < 137:
            put(boxes[1 if y < 0 else 2], p(x - 16.349, y, LAND + 10.446), pi / 2)
    for x, y0, y1 in ((123.293, -86.231, -36.201), (128.491, 114.231, 161.551)):
        for side in (-1, 1):
            at = p(x + side * 6.25, (y0 + y1) / 2, LAND)
            s.box(at + UP * 0.072, 0.19, y1 - y0, 0.144, "Steel")
            s.box(at + X * side * 1.47 + UP * 0.009, 0.091, y1 - y0, 0.022, "Safety")
    s.place("Crane rails")
    for x0, y0, nx, ny in (
        (164.0, -83.0, 5, 7),
        (163.0, 119.0, 5, 7),
        (181.0, -8.0, 3, 8),
        (-96.0, -24.0, 3, 5),
        (-92.0, 15.4, 3, 4),
        (151.0, -147.0, 4, 5),
    ):
        for i in range(nx):
            for j in range(ny):
                x = x0 + i * 13.324
                y = y0 + j * 3.066
                for z in range(rng.choice((0, 1, 1, 2, 2, 3))):
                    put(rng.choice(boxes), p(x, y, LAND + z * 2.624))
    feeder(s)
    ship = s.asset("Coastal feeder ship")
    for x, y, heading in ((102.23, -61.692, 0.0), (107.621, 141.118, pi)):
        put(ship, p(x, y, SEA), heading)
        for i in range(3):
            for j in range(4):
                xx = x + (j - 1.5) * 2.669 * cos(heading)
                yy = y + (-15.666 + i * 12.764) * cos(heading)
                for k in range(rng.choice((1, 2, 2, 3))):
                    put(
                        rng.choice(boxes),
                        p(xx, yy, SEA + 2.796 + k * 2.615),
                        heading + pi / 2,
                    )
    tug(s)
    boat = s.asset("Harbor tender")
    for x, y, yaw, scale in (
        (78.631, 17.861, 0.474, 0.87),
        (-15.491, 72.841, 1.396, 1.21),
        (21.071, 42.563, 0.013, 0.719),
        (127.312, 61.039, -0.448, 0.93),
        (-13.112, -54.739, -1.396, 0.836),
    ):
        put(boat, p(x, y, SEA), yaw, scale)
