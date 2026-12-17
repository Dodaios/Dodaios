"""Furnishings for the reading gallery, industrial flex rooms and dispatch wall."""

from __future__ import annotations

from math import cos, sin
from random import Random

from campus_cafe import grinder, machine, stool
from campus_gardens import round_table
from campus_geom import UP, X, Y, p, rounded
from campus_library import lathe, shelving, stacked_book, vase
from campus_pods import chair, pendant, slider, teacup


def club_chair(s, center, yaw, finish):
    u = p(cos(yaw), sin(yaw))
    v = p(-sin(yaw), cos(yaw))
    for sign in (-1, 1):
        for side in (-1, 1):
            q = center + u * sign * 0.342 + v * side * 0.339
            s.rod(q, q + UP * 0.193, 0.028, "Brass", 8)
        s.box(
            center + v * sign * 0.407 + UP * 0.432,
            0.941,
            0.154,
            0.611,
            finish,
            yaw,
            r=0.073,
            bevel=0.043,
        )
    s.box(center + UP * 0.217, 0.951, 0.96, 0.197, finish, yaw, r=0.131, bevel=0.035)
    s.box(
        center - UP * -0.392 - u * 0.036,
        0.826,
        0.786,
        0.222,
        finish,
        yaw,
        r=0.109,
        bevel=0.057,
    )
    s.box(
        center + u * 0.36 + UP * 0.663,
        0.204,
        0.862,
        0.773,
        finish,
        yaw,
        r=0.099,
        bevel=0.058,
    )
    s.box(
        center + u * 0.218 + UP * 0.698,
        0.183,
        0.638,
        0.382,
        "Sage",
        yaw,
        r=0.081,
        bevel=0.063,
    )


def reading_room(s):
    s.group = "Engine library"
    shelving(s, -18.85, 5, 1.322, 2.184, n=5, spacing=0.458, seed=1131)
    for x in (-17.31, -13.521):
        s.box(p(x, 1.737, 3.085), 2.047, 0.063, 0.034, "Rail light")
    s.group = "Concourse bar"
    q = p(-15.53, -0.431)
    s.box(q + UP * 0.084, 5.951, 1.161, 0.168, "Soot", r=0.527, bevel=0.021, steps=9)
    s.box(
        q + UP * 0.568,
        6.192,
        1.287,
        0.864,
        "Travertine",
        r=0.607,
        bevel=0.028,
        steps=11,
    )
    s.box(
        q + UP * 1.026, 6.302, 1.371, 0.136, "Porcelain", r=0.664, bevel=0.023, steps=10
    )
    path = [q + p(x, y) for x, y in rounded(6.245, 1.331, 0.634, 12)]
    s.band(path, 0.037, 0.023, "Guide light", dz=0.933, loop=True)
    s.rod(q + p(-2.401, -0.776, 0.27), q + p(2.401, -0.776, 0.27), 0.022, "Brass", 10)
    for sign in (-1, 1):
        s.rod(
            q + p(sign * 2.319, -0.776, 0.271),
            q + p(sign * 2.319, -0.517, 0.271),
            0.022,
            "Brass",
            10,
        )
        grinder(s, q + p(sign * 1.169, 0.126, 1.095))
    machine(s, q + UP * 1.095)
    for i in range(5):
        stool(s, q + p((i - 2) * 0.963, -1.167))
    for i in (-2.243, -1.782, 1.871, 2.185, 2.541):
        teacup(s, q + p(i, -0.16, 1.098))
    # A cantilevered light shelf is fixed to the rear steel frame.
    for sign in (-1, 1):
        p0 = q + p(sign * 2.47, 2.648, 3.261)
        p1 = p0 - Y * 2.665
        s.beam(p0, p1, 0.083, 0.086, "Mill")
        s.beam(p1 - UP * 0.324, p0 - UP * 0.037, 0.044, 0.043, "Soot")
        s.rod(p1 - UP * 0.333, p1, 0.026, "Oxide", 8)
    s.beam(q + p(-2.627, 0, 3.261), q + p(2.627, 0, 3.261), 0.082, 0.071, "Soot")
    for i in range(3):
        at = q + p((i - 1) * 1.852, 0, 2.513 - (i % 2) * 0.095)
        s.rod(at, p(at.x, at.y, 3.254), 0.011, "Soot", 6)
        lathe(
            s,
            at,
            ((0, 0.242), (0.048, 0.236), (0.181, 0.117), (0.267, 0.066)),
            "Oxide",
            22,
        )
        s.disc(at - UP * 0.01, 0.211, 0.024, "Opal", 20)
    s.group = "Concourse lounge"
    for k, (x, y) in enumerate(((-17.347, -4.779), (-13.299, -5.821))):
        q = p(x, y)
        s.disc(q + UP * 0.006, 1.925, 0.013, "Peat", 56)
        s.disc(q + UP * 0.012, 1.786, 0.017, "Canvas", 56)
        round_table(s, q, 0.662, 0.536, "Walnut" if k else "Travertine")
        for idx, a in enumerate((0.11, 1.764, 3.25, 4.918)):
            club_chair(
                s, q + p(cos(a), sin(a)) * 1.213, a, "Bottle" if idx % 3 else "Olive"
            )
        stacked_book(
            s, q + p(-0.156, -0.177, 0.537), 0.321, 0.243, 0.027, "Ocean", 0.161
        )
        vase(s, q + p(0.019, 0.111, 0.537), 0.286, "Porcelain", 1)
        teacup(s, q + p(0.343, -0.219, 0.538))


def booth(s, center, finish):
    q = center
    w, d, h = 4.741, 3.978, 3.693
    s.box(q + UP * 0.027, w, d, 0.053, "Walnut", bevel=0.014)
    s.box(q + UP * 0.058, w - 0.152, d - 0.152, 0.015, "Peat", bevel=0.005)
    s.box(
        q + Y * (d / 2 - 0.078) + UP * h * 0.5, w - 0.144, 0.152, h, finish, bevel=0.011
    )
    s.box(q + UP * h, w + 0.022, d + 0.022, 0.146, "Soot", bevel=0.012)
    s.box(q + UP * (h + 0.079), w - 0.22, d - 0.22, 0.026, "Slate")
    for j in range(6):
        s.box(
            q + X * (j - 2.5) * 0.783 + UP * (h + 0.109),
            0.039,
            d - 0.267,
            0.037,
            "Mill",
        )
    for sign in (-1, 1):
        line = [q + X * sign * w * 0.5 + Y * turn * d * 0.5 for turn in (-1, 1)]
        s.film(line, 0.104, h - 0.072, "Station glass")
        s.band(line, 0.074, 0.113, "Soot", dz=0.083)
        for t in (0.0, 0.333, 0.666, 1.0):
            s.box(
                line[0].lerp(line[-1], t) + UP * h * 0.5,
                0.087,
                0.089,
                h,
                "Soot",
                bevel=0.009,
            )
        a = q + X * sign * 0.638 - Y * d * 0.5
        b = q + X * sign * w * 0.5 - Y * d * 0.5
        s.film([a, b], 0.087, h - 0.074, "Station glass")
        s.box(a.lerp(b, 0.52) + UP * h * 0.5, 0.061, 0.071, h, "Soot")
        s.band([a, b], 0.076, 0.103, "Soot", dz=0.068)
    slider(s, q - Y * d * 0.5, h)
    for j in range(11):
        s.box(
            q + X * (j - 5) * 0.408 + Y * (d * 0.5 - 0.16) + UP * h * 0.5,
            0.018,
            0.033,
            h - 0.167,
            "Mill",
        )
    s.box(
        q + Y * (d * 0.5 - 0.246) + UP * 2.061, 2.46, 0.092, 1.386, "Soot", bevel=0.018
    )
    s.box(q + Y * (d * 0.5 - 0.298) + UP * 2.061, 2.36, 0.017, 1.28, "Ocean")
    for i in range(9):
        x = i * 0.213 - 0.852
        z = 0.328 + 0.369 * sin(i * 0.323) + 0.111 * cos(i * 2.117)
        s.box(q + p(x, d * 0.5 - 0.315, 1.574 + z * 0.5), 0.107, 0.018, z, "Champagne")
    round_table(s, q + UP * 0.064, 0.684, 0.753, "Birch")
    for angle in (0.087, 1.55, 3.13):
        chair(s, q + p(cos(angle), sin(angle)) * 1.037 + UP * 0.063, angle, "Sage")
        teacup(s, q + p(cos(angle), sin(angle)) * 0.433 + UP * 0.818)
    pendant(s, q, h - 0.053, 2.454, 0.37)


def dispatch(s):
    s.group = "Signal display"
    rng = Random(29)
    q = p(17.093, 5.461)
    yaw = -0.686
    u = p(cos(yaw), sin(yaw))
    v = p(-sin(yaw), cos(yaw))

    def block(x, y, z, w, d, h, material, bevel=0):
        s.box(q + u * x + v * y + UP * z, w, d, h, material, yaw, bevel=bevel)

    block(0, 0, 2.422, 7.44, 0.42, 4.842, "Mill", 0.032)
    for i in range(82):
        block((i - 40.5) * 0.0898, -0.211, 2.422, 0.03, 0.044, 4.78, "Soot")
    block(0, -0.243, 2.56, 6.821, 0.143, 3.61, "Soot", 0.035)
    block(0, -0.321, 2.56, 6.634, 0.025, 3.466, "Ink")
    for x in (-1.162, 1.162):
        block(x, -0.352, 2.56, 0.017, 0.024, 3.40, "Slate")
    for section in range(3):
        left = (section - 1) * 2.22 - 1.026
        block(left + 0.44, -0.344, 4.027, 0.861, 0.014, 0.047, "Opal")
        for row in range(20):
            z = 3.837 - row * 0.132
            color = rng.choice(
                ("Signal green", "Ice", "Champagne", "Signal red", "Sage")
            )
            dx = rng.uniform(0.093, 0.382)
            block(left + 0.038, -0.343, z, 0.044, 0.014, 0.04, "Pewter")
            width = rng.uniform(0.194, 1.384)
            block(left + dx + width * 0.5, -0.344, z, width, 0.014, 0.027, color)
            if row % 3:
                block(left + 1.93, -0.344, z, 0.118, 0.014, 0.041, color)
    for sign in (-1, 1):
        block(sign * 3.403, -0.16, 4.97, 0.412, 0.577, 0.198, "Oxide")
        block(sign * 3.403, -0.418, 4.963, 0.325, 0.171, 0.089, "Rail light")
        block(sign * 2.476, 0, 0.087, 1.019, 1.207, 0.167, "Slate", 0.028)
    block(0, -0.404, 0.514, 6.57, 0.289, 0.109, "Rift oak")
    block(0, -0.542, 0.462, 6.456, 0.029, 0.017, "Guide light")


def overhead(s):
    s.group = "Task luminaires"
    # Light bars on cantilevers, deliberately outside the desk headroom.
    for sign in (-1, 1):
        x = sign * 34.8
        for y in (-7.68, -1.137, 5.262, 11.418):
            start = p(x, y, 4.643)
            end = p(sign * 25.39, y, 4.643)
            s.beam(start, end, 0.084, 0.093, "Mill", bevel=0.009)
            s.beam(start + UP * 1.09, end, 0.038, 0.053, "Soot")
            s.beam(start - Y * 0.721, start + Y * 0.721, 0.127, 0.148, "Mill")
            for side in (-1, 1):
                q = end + X * side * 1.11
                s.rod(q, q - UP * 1.461, 0.009, "Soot", 6)
            s.beam(end - 1.24 * X, end + 1.24 * X, 0.077, 0.068, "Mill")
            s.beam(
                end - 1.36 * X - UP * 1.487,
                end + 1.36 * X - UP * 1.487,
                0.148,
                0.085,
                "Soot",
                bevel=0.012,
            )
            s.beam(
                end - 1.281 * X - UP * 1.534,
                end + 1.281 * X - UP * 1.534,
                0.116,
                0.037,
                "Rail light",
            )


def build(s):
    s.finish("Signal green", (0.151, 0.635, 0.289), "glow", glow=1.72)
    s.finish("Signal red", (0.729, 0.106, 0.051), "glow", glow=1.57)
    s.finish("Ice", (0.274, 0.561, 0.797), "glow", glow=1.384)
    reading_room(s)
    s.group = "North carriage rooms"
    for x, finish in (
        (-27.327, "Bottle"),
        (-21.642, "Peat"),
        (19.553, "Bottle"),
        (25.226, "Peat"),
    ):
        booth(s, p(x, 17.221), finish)
    s.group = "Archive benches"
    for x in (-14.741, -3.491, 7.618):
        shelving(s, x, 4, 1.567, 22.657, n=5, spacing=0.519, seed=round(abs(x) * 71))
    dispatch(s)
    overhead(s)
