"""Occupied window bays, perimeter lighting and short meeting spots."""

from __future__ import annotations

from math import cos, pi, sin
from random import Random

from campus_gardens import round_table
from campus_geom import UP, X, Y, p
from campus_layers import lamp, lounge, rug
from campus_library import lathe, stacked_book, vase
from campus_pods import chair, teacup
from campus_shell import survey


def ledge(s, center, sign, width, seated):
    # The long axis is parallel to the side wall.
    s.box(
        center + UP * 0.104, 0.814, width - 0.165, 0.208, "Walnut", r=0.121, bevel=0.016
    )
    s.box(center + UP * 0.382, 0.947, width, 0.514, "Honey", r=0.139, bevel=0.014)
    s.box(
        center + UP * 0.659, 1.063, width + 0.078, 0.082, "Birch", r=0.176, bevel=0.015
    )
    s.box(center - X * sign * 0.484 + UP * 0.571, 0.031, width - 0.247, 0.023, "Lamp")
    for j in range(4):
        q = center + Y * ((j - 1.5) * (width - 0.332) / 4) - X * sign * 0.479
        s.box(
            q + UP * 0.366,
            0.027,
            (width - 0.402) / 4,
            0.346,
            "Smoked oak 4",
            bevel=0.009,
        )
        s.box(q - X * sign * 0.029 + UP * 0.437, 0.044, 0.189, 0.018, "Brass")
    yaw = 0 if sign < 0 else pi
    if seated:
        for i in (-1, 1):
            q = center + Y * i * 0.789
            chair(s, q - X * sign * 0.897, yaw, "Fern velvet" if i < 0 else "Sage")
            teacup(s, q + Y * 0.136 - X * sign * 0.183 + UP * 0.702)
            stacked_book(
                s, q - Y * 0.263 + UP * 0.702, 0.293, 0.214, 0.043, "Ocean", yaw + 0.117
            )
        lamp(s, center + X * sign * 0.257 + UP * 0.701, 0.614)
    else:
        for i in range(9):
            c = center + Y * (i - 4) * 0.343 + UP * 0.701
            tone = ("Ocean", "Merlot", "Canvas", "Ochre")[i % 4]
            for k in range(1 + i % 3):
                stacked_book(
                    s,
                    c + UP * k * 0.043,
                    0.284,
                    0.221,
                    0.043,
                    tone,
                    pi * 0.5 + i * 0.041,
                )
        vase(s, center + Y * (width * 0.412) + UP * 0.704, 0.461, "Porcelain", 1)


def window_lighting(s):
    path, bents = survey()
    for i in (5, 6, 7, 8, 18, 19, 20, 21):
        v = path[bents[i]]
        sign = 1 if v.x > 0 else -1
        q = p(v.x - sign * 0.826, v.y, 2.931)
        # Cantilevered polished-brass opal sconces at the primary bents.
        s.box(q, 0.061, 0.291, 0.486, "Bronze", bevel=0.018)
        s.rod(q, q - X * sign * 0.551, 0.034, "Brass", 9)
        s.rod(
            q - X * sign * 0.542, q - X * sign * 0.542 - UP * 0.28, 0.016, "Bronze", 7
        )
        at = q - X * sign * 0.542 - UP * 0.469
        lathe(
            s,
            at,
            (
                (-0.224, 0.068),
                (-0.137, 0.177),
                (0.027, 0.212),
                (0.156, 0.151),
                (0.211, 0.046),
            ),
            "Milk",
            16,
        )
        s.disc(at + UP * 0.167, 0.171, 0.089, "Brass", 18, 0.066)
        s.disc(at - UP * 0.219, 0.089, 0.043, "Bronze", 12)
        # A low reading bench alternates with the longer table bays.
        foot = p(v.x - sign * 1.189, v.y, 0.01)
        s.box(foot + UP * 0.115, 0.354, 0.782, 0.23, "Bronze", r=0.083, bevel=0.013)
        s.box(foot + UP * 0.239, 0.311, 0.488, 0.041, "Milk", r=0.064)


def quiet_table(s, q):
    rug(s, q, 1.643)
    round_table(s, q + UP * 0.034, 0.571, 0.579, "Birch")
    for j, a in enumerate((0.529, 2.724, 4.367)):
        lounge(
            s,
            q + p(cos(a), sin(a)) * 1.103 + UP * 0.034,
            a,
            "Olive" if j == 0 else "Fern velvet",
        )
    teacup(s, q + p(-0.296, 0.087, 0.614))
    stacked_book(s, q + p(0.137, -0.131, 0.616), 0.272, 0.197, 0.038, "Paprika", 0.219)
    lamp(s, q + p(0.012, 0.211, 0.615), 0.449)


def build(s):
    s.group = "Glazed perimeter furniture"
    for x, y, w, seats in (
        (-33.154, -4.117, 3.436, True),
        (-33.219, 2.488, 3.78, False),
        (-33.146, 9.929, 3.578, True),
        (33.197, -6.034, 3.253, False),
        (33.073, 0.176, 3.454, True),
        (33.268, 7.08, 3.536, False),
    ):
        ledge(s, p(x, y), 1 if x > 0 else -1, w, seats)
    s.group = "Timber post sconces"
    window_lighting(s)
    s.group = "Atrium meeting nook"
    quiet_table(s, p(3.43, 0.322))
    # File trolleys use brakes on all four casters and open shelves on both sides.
    s.group = "Mobile reference racks"
    rng = Random(967)
    for x, y, angle in (
        (-29.681, 3.216, 0.268),
        (-21.794, -1.944, -0.137),
        (29.991, -0.177, -0.256),
        (19.944, -3.884, 0.147),
    ):
        q = p(x, y)
        u = p(cos(angle), sin(angle))
        v = p(-sin(angle), cos(angle))
        for sign in (-1, 1):
            for side in (-1, 1):
                a = q + u * 0.523 * sign + v * side * 0.208
                s.rod(
                    a - u * 0.029 + UP * 0.071,
                    a + u * 0.029 + UP * 0.071,
                    0.071,
                    "Iron",
                    8,
                )
                s.rod(a + UP * 0.093, a + UP * 1.18, 0.019, "Bronze", 7)
            s.rod(
                q + u * 0.523 * sign + v * 0.211 + UP * 1.171,
                q + u * 0.523 * sign - v * 0.211 + UP * 1.171,
                0.024,
                "Brass",
                8,
            )
        for i in range(3):
            at = q + UP * (0.186 + i * 0.376)
            s.box(at, 1.147, 0.574, 0.054, "Pine", angle, r=0.041, bevel=0.009)
            for k in (-1, 0, 1):
                loc = at + u * 0.33 * k + UP * 0.029
                for j in range(rng.randrange(1, 5)):
                    stacked_book(
                        s,
                        loc + UP * 0.047 * j,
                        0.291,
                        0.236,
                        0.047,
                        rng.choice(("Merlot", "Ocean", "Walnut", "Olive")),
                        angle + rng.uniform(-0.14, 0.11),
                    )
