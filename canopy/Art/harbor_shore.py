"""Tidal water, retaining walls, quays, freight access and the distant folded coast."""

from __future__ import annotations

from math import cos, sin
from random import Random

from campus_geom import UP, Y, p
from harbor_mesh import DOCK, LAND, SEA, put
from pavement import joint


def water(s):
    # A continuous grid near the terminal, widening towards the horizon.
    verts, faces, smooth = s.mesh("Water")

    def axis(center):
        q = [center + i * 1.976 for i in range(-96, 97)]
        return (
            [q[0] - d for d in (1040, 460, 201, 81, 39, 19, 9, 4)]
            + q
            + [q[-1] + d for d in (4, 9, 19, 39, 81, 201, 460, 1040)]
        )

    xs, ys = axis(25), axis(9)
    for j, y in enumerate(ys):
        for i, x in enumerate(xs):
            # Two swell systems and an oblique wind ripple.
            t = 0.063 * sin(0.526 * x + 0.133 * y + 0.51 * sin(y * 0.686))
            t += 0.048 * sin(0.849 * y - 0.197 * x + 0.338 * sin(x * 0.245))
            t += 0.036 * cos(1.367 * x + 0.819 * y) + 0.021 * sin(1.237 * y - 1.397 * x)
            verts.append((x, y, SEA + t))
            if i and j:
                k = len(verts) - 1
                n = len(xs)
                smooth.append(len(faces))
                faces.append((k - n - 1, k - n, k, k - 1))
    s.place("Tidal channels")


def land_block(s, x0, y0, x1, y1, top=LAND, mat="Wharf"):
    base = SEA - 1.731
    s.box(
        p((x0 + x1) / 2, (y0 + y1) / 2, (base + top) / 2),
        x1 - x0,
        y1 - y0,
        top - base,
        mat,
        bevel=0.167,
    )


def masonry(s, a, b):
    # Straight urban quay. Clockwise shorelines put the water to the left.
    direction = (b - a).normalized()
    normal = UP.cross(direction)
    length = (b - a).length
    p0 = a + UP * LAND
    p1 = b + UP * LAND
    for shift, dz, width, h, finish in (
        (0.0, -0.016, 0.827, 0.226, "Ashlar"),
        (0.131, -1.546, 0.427, 2.978, "Spall"),
        (0.367, -2.981, 0.162, 0.641, "Charcoal"),
    ):
        delta = normal * shift + UP * dz
        inset = shift * 0.061
        s.beam(
            p0 + delta + direction * inset,
            p1 + delta - direction * inset,
            width,
            h,
            finish,
            bevel=0.044,
        )
    count = max(1, round(length / 3.596))
    unit = length / count
    for i in range(count):
        q = p0 + direction * ((i + 0.5) * unit)
        s.beam(
            q + normal * 0.343 - direction * (unit * 0.496) - UP * 0.693,
            q + normal * 0.343 + direction * (unit * 0.496) - UP * 0.693,
            0.113,
            1.107,
            "Granite" if i % 3 else "Ashlar",
            bevel=0.036,
        )
        if i % 2 == 0:
            s.rod(
                q + normal * 0.59 - UP * 3.721,
                q + normal * 0.59 + UP * 0.236,
                0.166,
                "Pitch",
                10,
            )
            s.disc(q + normal * 0.59 + UP * 0.236, 0.183, 0.124, "Iron", 12)
            s.disc(q + normal * 0.59 - UP * 0.631, 0.184, 0.119, "Steel", 10)
        if i % 3 == 1:
            edge = q - normal * 0.12
            s.disc(edge + UP * 0.106, 0.284, 0.121, "Iron", 12)
            s.disc(edge + UP * 0.254, 0.174, 0.322, "Iron", 12, 0.141)
            s.disc(edge + UP * 0.437, 0.214, 0.107, "Safety", 12)


def bollard(s, at):
    s.disc(at + UP * 0.086, 0.142, 0.162, "Steel", 10)
    s.disc(at + UP * 0.471, 0.088, 0.781, "Iron", 10, 0.074)
    s.disc(at + UP * 0.831, 0.089, 0.13, "Lantern", 10)
    s.disc(at + UP * 0.938, 0.091, 0.092, "Iron", 10, 0.056)


def streetlight(s):
    s.disc(p(0, 0, 0.137), 0.236, 0.274, "Iron", 12, 0.188)
    s.disc(p(0, 0, 1.04), 0.12, 1.823, "Blue steel", 12, 0.083)
    s.disc(p(0, 0, 3.789), 0.092, 4.513, "Iron", 10, 0.062)
    s.beam(p(0, 0, 6.011), p(1.397, 0, 6.321), 0.106, 0.102, "Steel", bevel=0.014)
    s.beam(p(0, 0, 5.358), p(1.221, 0, 6.238), 0.041, 0.051, "Iron")
    s.box(p(1.466, 0, 6.312), 0.874, 0.367, 0.167, "Iron", r=0.091, bevel=0.031)
    s.box(p(1.486, 0, 6.217), 0.773, 0.289, 0.056, "Lantern", r=0.121, bevel=0.013)


def bench(s):
    for x in (-0.894, 0.894):
        for y in (-0.225, 0.225):
            s.box(p(x, y, 0.242), 0.091, 0.082, 0.48, "Iron", bevel=0.01)
        s.box(p(x, 0, 0.403), 0.123, 0.628, 0.084, "Blue steel")
        s.beam(p(x, 0.213, 0.247), p(x, 0.367, 0.911), 0.069, 0.072, "Iron")
    for j in range(5):
        s.box(
            p(0, (j - 2) * 0.121, 0.483),
            2.329,
            0.106,
            0.066,
            "Coastal oak",
            bevel=0.011,
        )
    for j in range(3):
        s.box(
            p(0, 0.248 + j * 0.026, 0.619 + j * 0.122),
            2.318,
            0.067,
            0.11,
            "Coastal oak",
            bevel=0.01,
        )


def promenade(s):
    rng = Random(708)
    # The three westernmost bays reach the crossing at the dock road.
    for i in (*range(32), -1, -2, -3):
        for j in range(4):
            q = p(-37.2 + (i + 0.5) * 2.325, -32.338 + (j + 0.5) * 2.013, LAND + 0.007)
            s.box(
                q,
                2.311,
                2.001,
                0.031,
                rng.choice(("Paving", "Paving warm")),
                bevel=0.006,
            )
    # The last strip of paving meets the edge of the dock road.
    edge = DOCK[0] + DOCK[3] / 2
    s.box(
        p((edge - 44.169) / 2, -28.312, LAND + 0.007),
        -44.169 - edge,
        8.04,
        0.031,
        "Paving",
    )
    for j in range(24):
        a = p(-36.411 + j * 3.125, -32.102, LAND + 0.023)
        if abs(a.x) > 4.473:
            bollard(s, a)
    for x in (-43.942, -4.848, 4.848, 36.926):
        s.box(p(x, -28.615, LAND + 0.0145), 0.071, 7.248, 0.021, "Steel")
    for i in range(31):
        x = -43.715 + (i + 0.5) * 2.601
        s.box(p(x, -26.173, LAND + 0.022), 2.579, 0.138, 0.016, "Charcoal")
        for d in (-0.047, 0, 0.047):
            s.box(p(x, -26.173 + d, LAND + 0.034), 2.578, 0.018, 0.012, "Steel")
    for sign in (-1, 1):
        for x in (11, 25):
            for j in range(3):
                q = p(sign * (x + 1.28 * j), -30.081, LAND + 0.048)
                s.box(q, 1.171, 0.184, 0.021, "Lime")
                s.box(q - Y * 0.368, 1.171, 0.184, 0.021, "Lime")
    # The promenade crosses the dock road on one zebra, kerb to kerb.
    x0, _, _, width = DOCK
    for i in range(9):
        x = x0 + (i - 4) * (width - 0.864) / 9
        s.box(p(x, -28.312, LAND + 0.026), 0.468, 3.554, 0.012, "Buff")
    for sign in (-1, 1):
        for dx in (1.66, 1.87):
            s.box(
                p(-122.0, 13.14 * sign + dx, LAND + 0.031), 112.0, 0.072, 0.061, "Iron"
            )
    s.place("Passenger forecourt")
    bench(s)
    seat = s.asset("Dockside bench")
    for x in (-29.0, -18.0, -8.34, 8.34, 18.0, 29.0):
        put(seat, p(x, -30.833, LAND + 0.027))
    streetlight(s)
    lamp = s.asset("Crook arm lamp")
    for y in range(-24, 30, 13):
        put(lamp, p(-44.172, y, LAND), 3.14159)
    for i in range(7):
        put(lamp, p(-43.251 - i * 17.82, 27.971, LAND), -1.57)
        # The first bay is the road itself.
        if i:
            put(lamp, p(-49.47 - i * 18.31, -31.511, LAND), 1.57)
    for y in range(-108, 246, 18):
        put(lamp, p(148.741, y, LAND))


def landing(s, length):
    # A steel plate carries the way over the raised coping of the quay wall.
    for x0, z0, x1, z1 in (
        (-1.5, 0.006, -0.68, 0.106),
        (-0.68, 0.106, 0.18, 0.106),
        (0.18, 0.106, 0.86, 0.068),
    ):
        s.add(
            [p(x, y, z) for x, z in ((x0, z0), (x1, z1)) for y in (-1.5, 1.5)]
            + [
                p(x, y, z - 0.012) for x, z in ((x0, z0), (x1, z1)) for y in (-1.5, 1.5)
            ],
            [(0, 2, 3, 1), (4, 5, 7, 6), (0, 4, 6, 2), (1, 3, 7, 5), (0, 1, 5, 4)],
            "Steel",
        )
    s.box(p(length * 0.5, 0, -0.192), length, 3.342, 0.363, "Pitch")
    n = round(length / 0.243)
    for i in range(n):
        s.box(
            p((i + 0.5) * length / n, 0, 0.029),
            length / n - 0.009,
            3.328,
            0.063,
            "Coastal oak" if i % 5 else "Cable",
        )
    for side in (-1, 1):
        for k in range(1, 7):
            q = p(length * (k - 0.094) / 6, side * 1.533)
            s.disc(q - UP * 1.962, 0.121, 4.783, "Pitch", 12)
            s.disc(q + UP * 0.377, 0.149, 0.114, "Steel", 12)
            if k % 2 == 0:
                bollard(s, q - Y * side * 0.339)


def build(s):
    s.finish("Paving", (0.324, 0.302, 0.266), "stone", 0.547)
    s.finish("Paving warm", (0.373, 0.347, 0.304), "stone", 0.552)
    water(s)
    from harbor_ridge import finishes, terrain

    finishes(s)
    terrain(s)
    land_block(s, -205, -33.65, 46.94, 29.683)
    land_block(s, -205, 127.103, 58, 381)
    land_block(s, -205, -381, 57.5, -126)
    land_block(s, 146, -381, 446, 381)
    land_block(s, -446, -381, -205, 381)
    land_block(s, 111, -87, 146.184, -34.96, LAND - 0.019)
    land_block(s, 116, 113, 146.184, 163, LAND - 0.019)
    s.place("Working waterfront")
    masonry(s, p(-204.4, 29.626), p(46.91, 29.626))
    masonry(s, p(46.92, 29.555), p(46.92, -33.477))
    masonry(s, p(46.84, -33.566), p(-204.4, -33.566))
    masonry(s, p(57.794, 127.138), p(-204.6, 127.138))
    masonry(s, p(-204.94, 127.067), p(-204.94, 29.638))
    masonry(s, p(-204.94, -33.818), p(-204.94, -126.074))
    masonry(s, p(57.77, 322), p(57.77, 127.187))
    masonry(s, p(-204.8, -126.163), p(57.443, -126.163))
    masonry(s, p(57.421, -126.266), p(57.421, -319.1))
    masonry(s, p(146.1, -34.88), p(146.1, 112.96))
    for x, y0, y1 in ((111.139, -86.951, -35.063), (116.137, 113.048, 162.92)):
        masonry(s, p(x, y0), p(x, y1))
        masonry(s, p(x, y1), p(146, y1))
        masonry(s, p(146, y0), p(x, y0))
    s.place("Waterline masonry")
    promenade(s)
    landing(s, 19.1)
    pier = s.asset("Mooring jetty")
    joint("Main entrance", 0, -25.16, LAND, (0, 1), 7, steps=True, reach=(2.4, 0.5))
    joint(
        "Promenade at dock road",
        -44.175,
        -28.312,
        LAND + 0.02,
        (-1, 0),
        3.5,
        reach=(2.4, 1.0),
    )
    for name, y in (("South", -22.691), ("North", 17.672)):
        put(pier, p(47.182, y, LAND))
        joint(f"{name} jetty at east quay", 47.182, y, LAND, (1, 0), 3.3)
    for x in (-34.0, -12.0, 25.0):
        put(pier, p(x, 29.868, LAND), 1.570796)
        joint(f"Jetty {x:g} at north quay", x, 29.868, LAND, (0, 1), 3.3)
