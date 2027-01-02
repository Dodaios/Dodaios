"""Hand-thrown low bowls of sword fern and aeonium around selected taller plants."""

from __future__ import annotations

from math import cos, sin, tau
from random import Random

from garden_atelier import instance, rosette
from garden_ground import fern
from garden_mesh import Mesh, Z, p, radial


def bowl(mesh, rng, tone, height):
    body = mesh.tones("Canyon glaze")
    metal = mesh.tones("Planter bronze")
    soil = mesh.tones("Duff")
    n = 48
    # A pinched, fluted slip-cast basin on a recessed bronze ring.
    rings = []
    for z, radius, depth in (
        (0.0, 0.136, 0.0),
        (0.08, 0.141, 0.0),
        (0.101, 0.173, 0.002),
        (0.203, 0.204, 0.004),
        (0.69, 0.245, 0.007),
        (0.86, 0.251, 0.002),
        (0.959, 0.244, 0.0),
        (1.0, 0.236, 0.0),
        (0.992, 0.211, 0.0),
        (0.84, 0.204, 0.0),
        (0.838, 0.169, 0.0),
    ):
        rings.append(
            [
                radial(a) * (radius + depth * cos(16 * a)) + Z * (height * z)
                for a in (i * tau / n for i in range(n))
            ]
        )

    def slip(row, side):
        if row < 2:
            return metal[row]
        if row == 7:
            return body[2]
        return body[tone]

    mesh.loft(rings, slip, smooth=True, caps=False)
    mesh.tube([Z * (height * 0.809), Z * (height * 0.902)], [0.211, 0.209], soil[1], 24)
    q = Z * (height * 0.897)
    stones = mesh.tones("Fieldstone")
    for j in range(13):
        axis = radial(j * 2.39996)
        here = q + axis * rng.uniform(0.086, 0.181)
        r = rng.uniform(0.009, 0.021)
        mesh.tube(
            [here - Z * 0.005, here + Z * 0.007, here + Z * 0.015],
            [r, r * 0.87, r * 0.529],
            stones[rng.randrange(2, 7)],
            5,
        )
    return q


def build(swatches):
    swatches.add(
        "Canyon glaze",
        "stone",
        ((0.276, 0.065, 0.028), (0.026, 0.073, 0.065), (0.571, 0.422, 0.209)),
        0.313,
    )
    spots = (
        # The lower companions flank pots on the aisle side, leaving doors and
        # the longitudinal travel paths clear. Seated cameras face into the desks.
        (
            "Crimson fern",
            0,
            (
                (-20.34, -5.588, 0.83, 1.04),
                (-21.081, 9.066, 0.9, 1.08),
                (-29.767, 7.443, 1.0, 1.16),
                (-9.68, 18.085, 0.92, 0.89),
                (-7.149, 14.74, 1.04, 0.94),
                (4.566, 4.126, 0.95, 0.94),
                (7.733, 16.523, 0.87, 1.12),
                (21.204, 7.856, 0.86, 1.03),
                (30.315, -8.528, 1.0, 1.04),
                (20.004, -0.607, 0.95, 0.94),
                (16.708, -10.835, 0.86, 0.906),
                (29.613, 4.382, 0.96, 1.14),
            ),
        ),
        (
            "Juniper fern",
            1,
            (
                (-21.151, -6.151, 0.96, 0.93),
                (-30.903, -1.453, 0.85, 1.04),
                (-20.926, 3.396, 0.926, 1.044),
                (-16.395, -11.513, 0.929, 1.077),
                (-4.2, 2.185, 1.0, 1.132),
                (4.72, -3.742, 0.94, 1.026),
                (29.71, 10.761, 1.0, 1.114),
                (31.563, -7.973, 1.045, 1.11),
                (20.973, 10.971, 0.93, 1.07),
                (22.716, -4.78, 0.9, 0.95),
                (10.641, 17.684, 1.01, 1.09),
            ),
        ),
        (
            "Amber houseleek",
            2,
            (
                (-21.524, 8.665, 0.722, 0.766),
                (-30.414, -1.921, 0.736, 0.698),
                (-8.183, 14.923, 0.783, 0.81),
                (-16.673, -10.783, 0.723, 0.78),
                (-4.791, 1.613, 0.76, 0.824),
                (31.329, -8.689, 0.84, 0.859),
                (21.125, 7.204, 0.722, 0.819),
                (16.996, -11.713, 0.78, 0.821),
                (30.405, 4.31, 0.8, 0.786),
                (20.313, 11.284, 0.77, 0.88),
                (4.861, -3.129, 0.733, 0.813),
            ),
        ),
    )
    for name, tone, places in spots:
        mesh = Mesh(swatches)
        rng = Random(8304 + tone)
        q = bowl(mesh, rng, tone, 0.355 if tone == 1 else 0.275)
        if tone == 2:
            for i in range(5):
                rosette(
                    mesh,
                    rng,
                    q + radial(i * 2.399) * 0.109,
                    rng.uniform(0.571, 0.816),
                    mesh.tones("Olive leaves"),
                )
        else:
            fern(mesh, rng, q, 0.689 if tone == 1 else 0.627)
            for i in range(4):
                rosette(
                    mesh,
                    rng,
                    q + radial(i * 1.57) * 0.129,
                    rng.uniform(0.404, 0.663),
                    mesh.tones("Lime tips"),
                )
        instance(
            mesh,
            name,
            [
                (p(x, y), 2.18 * sin(i * 1.81 + tone), w, h)
                for i, (x, y, w, h) in enumerate(places)
            ],
        )
