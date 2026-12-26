"""Reader lounges, editorial tables, architectural illumination and floor insets."""

from __future__ import annotations

from math import cos, pi, sin
from random import Random

from campus_gardens import ring, round_table
from campus_geom import UP, X, Y, arc, circle, p, rounded
from campus_library import books, lathe, stacked_book
from campus_pods import chair, teacup


def finishes(s):
    s.finish("Smoked oak 1", (0.299, 0.149, 0.061), "wood", 0.391)
    s.finish("Smoked oak 2", (0.352, 0.180, 0.084), "wood", 0.384)
    s.finish("Smoked oak 3", (0.391, 0.217, 0.092), "wood", 0.418)
    s.finish("Smoked oak 4", (0.327, 0.166, 0.071), "wood", 0.371)
    s.finish("Crema", (0.688, 0.616, 0.501), "stone", 0.377)
    s.finish("Sinter", (0.504, 0.448, 0.371), "stone", 0.391)
    s.finish("Fern velvet", (0.096, 0.153, 0.064), "cloth", 0.811)
    s.finish("Laurel", (0.174, 0.236, 0.11), "cloth", 0.784)
    s.finish("Jute", (0.406, 0.304, 0.183), "cloth", 0.887)
    s.finish("Welt", (0.479, 0.367, 0.229), "cloth", 0.827)
    s.finish("Bottle glass", (0.024, 0.081, 0.052), "paint", 0.234, 0.163)
    s.finish("Milk", (0.996, 0.775, 0.432), "glow", glow=1.602)
    s.finish("Lamp", (0.997, 0.596, 0.223), "glow", glow=4.127)
    s.finish("Library return", (0.83, 0.477, 0.144), "metal", 0.411, 0.523, glow=0.321)
    s.finish("Library enamel", (0.897, 0.844, 0.761), "paint", 0.324, 0.16, glow=0.146)
    s.finish("Wayfinding", (0.039, 0.071, 0.058), "paint", 0.359, 0.207)


def parquet(s):
    """Flush plank fields replace whole stone bays to keep the sill level."""
    s.group = "Reserve wood floors"
    rng = Random(978)
    for west, east, south, north in (
        (-8.956, 9.024, 12.012, 20.988),
        (-17.956, -8.976, 15.012, 20.988),
    ):
        step = 0.2992
        n = round((north - south) / step)
        for i in range(n):
            y1 = south + i * (north - south) / n
            y2 = south + (i + 1) * (north - south) / n
            x = west
            first = True
            while x < east - 0.001:
                width = (
                    rng.uniform(1.997, 3.126) if not first else (0.934 + 0.73 * (i % 3))
                )
                next_x = min(east, x + width)
                if east - next_x < 0.581:
                    next_x = east
                s.box(
                    p((x + next_x) * 0.5, (y1 + y2) * 0.5, -0.009),
                    next_x - x - 0.008,
                    y2 - y1 - 0.007,
                    0.018,
                    "Smoked oak " + str(rng.randrange(1, 5)),
                    bevel=0.002,
                )
                x = next_x
                first = False
        for y in (south + 0.071, north - 0.071):
            s.box(
                p((west + east) / 2, y, 0.001),
                east - west - 0.147,
                0.019,
                0.005,
                "Brass",
            )
        for x in (west + 0.068, east - 0.068):
            s.box(
                p(x, (south + north) / 2, 0.001),
                0.019,
                north - south - 0.136,
                0.005,
                "Brass",
            )
    # Cast-in marker dots at the crossing of movement joints.
    for y in (-12.0, -6.0, 0.0, 6.0, 12.0):
        for x in (-30.0, -21.0, 21.0, 30.0):
            s.disc(p(x + 0.034, y, -0.002), 0.051, 0.012, "Pewter", 12)
            s.disc(p(x + 0.034, y, 0.004), 0.026, 0.004, "Champagne", 10)


def lamp(s, at, height=0.531):
    scale = height / 0.531
    s.disc(
        at + UP * 0.016 * scale,
        0.147 * scale,
        0.032 * scale,
        "Pewter",
        16,
        0.133 * scale,
    )
    s.disc(at + UP * 0.241 * scale, 0.019 * scale, 0.419 * scale, "Brass", 10)
    q = at + UP * 0.379 * scale
    lathe(
        s,
        q,
        [
            (z * scale, r * scale)
            for z, r in (
                (-0.058, 0.059),
                (-0.019, 0.131),
                (0.041, 0.143),
                (0.097, 0.116),
                (0.135, 0.064),
                (0.147, 0.017),
            )
        ],
        "Milk",
        16,
    )
    s.disc(q + UP * 0.141 * scale, 0.036 * scale, 0.023 * scale, "Champagne", 10)


def standing_light(s, base, yaw):
    u = p(cos(yaw), sin(yaw))
    v = p(-sin(yaw), cos(yaw))
    s.disc(base + UP * 0.027, 0.254, 0.054, "Bronze", 20, 0.241)
    s.disc(base + UP * 0.062, 0.167, 0.029, "Brass", 16)
    s.rod(base + UP * 0.067, base + UP * 1.606, 0.026, "Bronze", 10)
    q = base + UP * 1.588
    joint = q - u * 0.204 + UP * 0.397
    cap = q + u * 0.536 + UP * 0.521
    for a, b in ((q, joint), (joint, cap), (cap, cap - UP * 0.142)):
        s.rod(a, b, 0.021, "Brass", 8)
    for a in (q, joint):
        s.rod(a - v * 0.044, a + v * 0.044, 0.043, "Bronze", 10)
        s.rod(a - v * 0.049, a + v * 0.049, 0.022, "Champagne", 8)
    lathe(
        s,
        cap - UP * 0.348,
        ((0, 0.241), (0.024, 0.244), (0.199, 0.09), (0.231, 0.057)),
        "Bottle glass",
        20,
    )
    s.disc(cap - UP * 0.352, 0.221, 0.012, "Lamp", 18)


def lounge(s, at, yaw, finish):
    u = p(cos(yaw), sin(yaw))
    v = p(-sin(yaw), cos(yaw))
    for side in (-1, 1):
        for f in (-1, 1):
            q = at + v * 0.306 * side + u * f * 0.261
            s.rod(q, q - u * 0.061 * f + UP * 0.291, 0.022, "Bronze", 7, 0.032)
            s.disc(q + UP * 0.023, 0.025, 0.048, "Champagne", 8)
    s.box(
        at + UP * 0.261,
        0.853,
        0.914,
        0.127,
        "Walnut",
        yaw,
        r=0.254,
        bevel=0.031,
        steps=4,
    )
    s.box(
        at + UP * 0.381 - u * 0.066,
        0.856,
        0.846,
        0.191,
        finish,
        yaw,
        r=0.218,
        bevel=0.058,
        steps=5,
    )
    sweep = arc(at, 0.424, yaw - 1.837, yaw + 1.837, 22)
    s.sweep(sweep, rounded(0.148, 0.641, 0.054, 3), finish, dz=0.572, smooth=True)
    s.sweep(sweep, circle(0.009, 6), "Welt", dx=0.069, dz=0.823, smooth=True)
    s.sweep(sweep, rounded(0.061, 0.155, 0.023, 2), "Honey", dx=0.079, dz=0.399)
    s.box(
        at + u * 0.237 + UP * 0.686,
        0.204,
        0.512,
        0.387,
        "Sage",
        yaw,
        r=0.087,
        bevel=0.051,
    )
    for side in (-1, 1):
        q = at + v * 0.431 * side - u * 0.159
        s.box(q + UP * 0.664, 0.312, 0.127, 0.144, finish, yaw, r=0.058, bevel=0.034)
    return at


def rug(s, at, r):
    s.disc(at + UP * 0.011, r, 0.022, "Jute", 56)
    s.disc(at + UP * 0.024, r - 0.089, 0.014, "Welt", 56)
    for k in range(3):
        curve = ring(at, r - 0.141 - 0.034 * k, 56)
        s.band(curve, 0.013, 0.008, "Jute" if k != 1 else "Canvas", dz=0.031, loop=True)


def book_open(s, at, yaw):
    u = p(cos(yaw), sin(yaw))
    v = p(-sin(yaw), cos(yaw))
    s.box(at + UP * 0.006, 0.405, 0.293, 0.012, "Ocean", yaw, r=0.008)
    for side in (-1, 1):
        s.box(at + u * side * 0.101 + UP * 0.025, 0.183, 0.274, 0.021, "Pages", yaw)
        for k in range(8):
            c = at + v * (0.089 - 0.022 * k) + u * side * 0.102 + UP * 0.036
            s.box(c, 0.106 if k % 4 else 0.076, 0.003, 0.002, "Pewter", yaw)
    s.box(at + v * 0.119 + UP * 0.041, 0.012, 0.139, 0.004, "Paprika", yaw)


def reading_area(s):
    s.group = "West reading alcove"
    center = p(-13.517, 17.177)
    rug(s, center, 2.351)
    round_table(s, center + UP * 0.033, 0.736, 0.589, "Crema")
    for i, angle in enumerate((0.019, 1.121, 2.767, 4.212)):
        lounge(
            s,
            center + p(cos(angle), sin(angle)) * 1.433 + UP * 0.036,
            angle,
            ("Fern velvet", "Olive", "Laurel", "Fern velvet")[i],
        )
    lamp(s, center + p(0.175, 0.176, 0.622), 0.566)
    book_open(s, center + p(-0.142, -0.281, 0.622), 0.165)
    teacup(s, center + p(0.447, -0.143, 0.622))
    standing_light(s, p(-14.76, 18.733, 0.032), -0.716)
    # Freestanding reverse-faced book display behind the reading circle.
    s.box(p(-13.64, 20.015, 0.169), 5.583, 0.685, 0.338, "Walnut", r=0.091, bevel=0.015)
    s.box(p(-13.64, 20.22, 0.866), 5.431, 0.174, 1.612, "Honey", bevel=0.021)
    for i in range(5):
        x = -15.861 + i * 1.106
        s.box(p(x - 0.548, 20.034, 0.857), 0.056, 0.603, 1.534, "Pine", bevel=0.012)
        for z in (0.362, 0.809, 1.261):
            s.box(p(x, 19.998, z), 1.084, 0.525, 0.054, "Honey", bevel=0.01)
            books(
                s,
                Random(672 + i + round(21 * z)),
                p(x - 0.481, 19.971, z + 0.028),
                0.949,
            )
    s.box(p(-10.901, 20.034, 0.857), 0.056, 0.603, 1.534, "Pine", bevel=0.011)
    s.box(p(-13.64, 20.013, 1.696), 5.72, 0.675, 0.075, "Birch", r=0.043, bevel=0.011)
    for x in (-15.54, -11.823):
        lamp(s, p(x, 19.983, 1.739), 0.508)
    s.group = "Editorial project table"
    at = p(-15.403, -7.814)
    yaw = -0.139
    x = p(cos(yaw), sin(yaw))
    y = p(-sin(yaw), cos(yaw))
    s.box(at + UP * 0.009, 5.691, 3.763, 0.018, "Jute", yaw, r=0.873, steps=7)
    s.box(at + UP * 0.018, 5.451, 3.536, 0.014, "Sinter", yaw, r=0.817, steps=7)
    s.box(
        at + UP * 0.803, 3.486, 1.419, 0.091, "Pine", yaw, r=0.642, bevel=0.026, steps=8
    )
    for sign in (-1, 1):
        q = at + x * sign * 0.952
        s.disc(q + UP * 0.058, 0.352, 0.071, "Bronze", 18)
        s.disc(q + UP * 0.41, 0.237, 0.699, "Honey", 18, 0.203)
        s.disc(q + UP * 0.741, 0.367, 0.044, "Pewter", 18)
        for side in (-1, 1):
            seat = at + x * sign * 0.694 + y * side * 1.07
            chair(
                s,
                seat + UP * 0.026,
                yaw + side * 1.569,
                "Sage" if side == 1 else "Laurel",
            )
        q = at + x * sign * 2.091
        chair(s, q + UP * 0.026, yaw + (pi if sign < 0 else 0), "Fern velvet")
        book_open(s, at + x * sign * 0.791 + y * 0.189 + UP * 0.852, yaw + 0.13 * sign)
        teacup(s, at + x * sign * 1.168 - y * 0.069 + UP * 0.85)
    for k in range(3):
        stacked_book(
            s,
            at - x * 0.512 - y * 0.357 + UP * (0.849 + 0.043 * k),
            0.363,
            0.257,
            0.043,
            ("Paprika", "Ocean", "Canvas")[k],
            yaw + 0.13 * k,
        )
    lamp(s, at + UP * 0.851, 0.581)
    s.box(
        at + x * 0.891 - y * 0.378 + UP * 0.863,
        0.437,
        0.242,
        0.027,
        "Bronze",
        yaw,
        r=0.013,
    )
    s.box(at + x * 0.891 - y * 0.378 + UP * 0.882, 0.411, 0.229, 0.013, "Ocean", yaw)
    standing_light(s, at - x * 2.431 + y * 1.233 + UP * 0.025, yaw - 0.18)


def undercroft(s):
    s.group = "Bridge reading room"
    q = p(-3.186, 4.327)
    rug(s, q, 1.792)
    arc_path = arc(q, 1.636, 0.861, 3.722, 36)
    s.band(arc_path, 0.178, 1.257, "Honey", dz=0.676, bevel=0.023)
    s.band(arc_path, 0.203, 0.074, "Birch", dz=1.331, bevel=0.021)
    s.film(arc_path, 1.371, 2.684, "Pod glass")
    s.band(arc_path, 0.109, 0.089, "Bronze", dz=2.709, bevel=0.014)
    for at in arc_path[::6]:
        s.rod(at + UP * 1.329, at + UP * 2.721, 0.024, "Bronze", 8)
    for i in range(4):
        path = arc(q, 1.293, 0.916 + i * 0.682, 1.578 + i * 0.682, 8)
        s.sweep(
            path, rounded(0.701, 0.213, 0.072, 3), "Fern velvet", dz=0.396, smooth=True
        )
        s.sweep(
            path,
            rounded(0.211, 0.64, 0.082, 3),
            "Laurel",
            dx=0.173,
            dz=0.699,
            smooth=True,
        )
        s.band(path, 0.586, 0.263, "Walnut", dz=0.161, bevel=0.024)
    round_table(s, q + UP * 0.034, 0.597, 0.624, "Birch")
    lamp(s, q + p(-0.211, 0.073, 0.66), 0.48)
    stacked_book(s, q + p(0.159, 0.196, 0.661), 0.313, 0.224, 0.036, "Paprika", 0.411)
    teacup(s, q + p(0.211, -0.246, 0.662))
    chair(s, q + p(1.045, -0.311, 0.033), -0.226, "Sage")
    chair(s, q + p(0.362, -1.03, 0.033), -1.234, "Canvas")


def library_light(s):
    s.group = "Library luminaires"
    # Continuous brass rail with independently aimable museum reading lamps.
    y = 19.888
    s.rod(p(-7.821, y, 3.986), p(7.821, y, 3.986), 0.036, "Brass", 10)
    for i in range(10):
        x = -6.972 + i * 1.55
        q = p(x, y, 3.986)
        s.rod(q, q + Y * 0.582, 0.022, "Bronze", 8)
        s.rod(q, q - Y * 0.317 + UP * 0.063, 0.024, "Pewter", 8)
        head = q - Y * 0.326 + UP * 0.059
        s.rod(head - X * 0.385, head + X * 0.385, 0.063, "Brass", 10)
        s.box(head - UP * 0.062, 0.741, 0.044, 0.027, "Lamp", bevel=0.009)
        # Recessed light at the top and the lower lending shelf.
        s.box(p(x, 19.956, 3.756), 1.429, 0.043, 0.037, "Milk")
        s.box(p(x, 19.897, 0.765), 1.408, 0.036, 0.016, "Library return")
    # Rail ladder with bronze wheels and ten pegged treads.
    for side in (-1, 1):
        x = -6.988 + side * 0.303
        foot = p(x, 19.047, 0.098)
        head = p(x, y, 4.048)
        s.beam(foot, head, 0.066, 0.081, "Honey", bevel=0.013)
        s.rod(foot - X * 0.049, foot + X * 0.049, 0.098, "Bronze", 14)
        s.rod(foot - X * 0.054, foot + X * 0.054, 0.048, "Brass", 12)
        s.rod(head - X * 0.047, head + X * 0.047, 0.087, "Bronze", 14)
        for i in range(10):
            q = foot.lerp(head, 0.071 + i * 0.083)
            s.rod(q - X * 0.044, q + X * 0.044, 0.019, "Brass", 6)
            if side < 0:
                s.box(q + X * 0.303, 0.566, 0.124, 0.044, "Pine", bevel=0.009)
    for sign in (-1, 1):
        x = sign * 5.387
        s.box(p(x, 20.472, 5.706), 1.742, 0.074, 0.022, "Champagne")
        s.disc(p(x, 20.206, 3.887), 0.193, 0.054, "Bronze", 16)
    for src, dst in (("Brass", "Library return"), ("Porcelain", "Library enamel")):
        s.data["Library wordmark", dst] = s.data.pop(("Library wordmark", src))


def build(s):
    parquet(s)
    reading_area(s)
    undercroft(s)
    library_light(s)


def batch(s, previous):
    """Use one batch per finish for all added furniture, preserving local wood axes."""
    for ident, (verts, faces, smooth) in list(s.data.items()):
        group, key = ident
        if ident in previous or group == "Library wordmark":
            continue
        target = ("Reading rooms and wayfinding", key)
        target_v, target_f, target_s = s.data[target]
        offset = len(target_v)
        target_s.extend(i + len(target_f) for i in smooth)
        target_v.extend(verts)
        target_f.extend(tuple(offset + i for i in face) for face in faces)
        if ident in s.fibres:
            points = s.fibres.pop(ident)
            s.fibres[target].update((offset + i, uvw) for i, uvw in points.items())
        del s.data[ident]
