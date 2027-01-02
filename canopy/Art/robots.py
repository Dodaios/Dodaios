"""Modular articulated service workers for the atrium and prototyping studios.

The neutral model faces -Y. All joints use translated identity frames. Distances
here are millimetres, converted to metres once at mesh and joint creation.
"""

from math import cos, sin, radians, pi
from types import SimpleNamespace

from mathutils import Vector

from robots_mesh import (
    Z,
    RIGHT,
    Parts,
    curve,
    joint,
    material,
    rot,
    signed,
)


def finishes():
    return SimpleNamespace(
        shell=material(
            "Porcelain enamel", (0.807, 0.802, 0.760), 0.204, 0.125, coat=0.46
        ),
        under=material("Bone ceramic", (0.545, 0.551, 0.525), 0.29, 0.21, coat=0.28),
        edge=material("Opal chamfer", (0.91, 0.911, 0.88), 0.18, 0.24, coat=0.37),
        tire=material("Nitrile", (0.012, 0.015, 0.020), 0.52, 0.03, "rubber"),
        seal=material("Woven graphite", (0.026, 0.032, 0.040), 0.352, 0.36, "rubber"),
        frame=material("Gunmetal", (0.067, 0.080, 0.099), 0.25, 0.79, "metal"),
        steel=material("Titanium", (0.348, 0.391, 0.433), 0.24, 0.855, "metal"),
        alloy=material(
            "Machined aluminium", (0.597, 0.628, 0.622), 0.197, 0.913, "metal"
        ),
        brass=material("Brass", (0.742, 0.369, 0.084), 0.26, 0.856, "metal"),
        led=material("Signal light", (0.117, 0.642, 0.89), 0.18, 0.21, "glow", 1.75),
    )


def jacket(
    p, mat, levels, start, end, *, n=12, power=0.86, thick=5.0, warp=None, mirror=1
):
    """Open shell with a solid inner return and a machined lip along each edge.

    A profile row has height, side and fore-aft radii, optional rear offset and
    seam sweep in degrees. Each shell shares a curved datum with its neighbours.
    """
    rings = []
    for i, row in enumerate(levels):
        z, rx, ry, y0, sweep = (row + (0.0, 0.0))[:5]
        ring = []
        for j in range(n + 1):
            t = radians((start + j / n * (end - start) + sweep) * mirror)
            u, v = signed(sin(t), power), -signed(cos(t), power)
            point = Vector((rx * u, y0 + ry * v, z))
            ring.append(warp(point, u, v, i) if warp else point)
        if mirror < 0:
            ring.reverse()
        inner = [
            Vector(
                (pt.x * (1.0 - thick / rx), y0 + (pt.y - y0) * (1.0 - thick / ry), pt.z)
            )
            for pt in ring
        ]
        for j in (0, -1):
            ring[j] = ring[j].lerp(inner[j], 0.21)
        rings.append(ring + inner[::-1])
    p.skin(mat, rings)


def fastener(p, m, center, axis, size=1.0, gold=False):
    """Countersunk socket, with the supplied centre lying on the casting."""
    f = Z.rotation_difference(Vector(axis).normalized()).to_matrix()
    r = size
    p.spin(
        [m.tire, m.frame, m.brass if gold else m.steel],
        center,
        ((-2 * r, 4 * r), (0.025 * r, 4 * r), (0.7 * r, 3.2 * r), (0.94 * r, 2.8 * r)),
        frame=f,
        n=10,
    )
    p.spin(m.tire, center, ((0.86 * r, 1.42 * r), (1.01 * r, 1.45 * r)), frame=f, n=6)


def bearing(p, m, center, side, radius, depth, *, pale=True, n=20):
    """Layered rotary bearing, from the inner gasket to the recessed hub."""
    f = RIGHT if side == 1 else rot("Y", -90)
    base = Vector(center)
    p.spin(
        [
            m.tire,
            m.seal,
            m.frame,
            m.steel,
            m.frame,
            m.frame,
            m.under if pale else m.steel,
            m.shell if pale else m.alloy,
            m.frame,
            m.brass,
            m.brass,
            m.tire,
        ],
        base,
        [
            (a * depth, b * radius)
            for a, b in (
                (-0.29, 0.86),
                (-0.18, 1.0),
                (0.20, 1.0),
                (0.27, 0.948),
                (0.41, 0.948),
                (0.51, 0.90),
                (0.55, 0.81),
                (0.66, 0.775),
                (0.7, 0.704),
                (0.7, 0.45),
                (0.76, 0.428),
                (0.76, 0.38),
                (0.72, 0.351),
            )
        ],
        frame=f,
        n=n,
    )
    p.spin(
        m.tire,
        base,
        [(0.717 * depth, 0.35 * radius), (0.738 * depth, 0.306 * radius)],
        n=12,
        frame=f,
    )
    p.spin(
        m.steel,
        base,
        [(0.724 * depth, 0.19 * radius), (0.773 * depth, 0.155 * radius)],
        n=8,
        frame=f,
    )


def torso(p, m):
    """Spinal stack, split ribcage, removable sternum, dorsal radiator and cowl."""
    p.spin(
        [m.tire, m.frame, m.steel, m.frame, m.seal, m.tire, m.frame, m.brass, m.seal],
        (0, 0, 0),
        (
            (-24, 72),
            (-12, 81),
            (3, 83),
            (10, 83),
            (13, 74),
            (36, 74),
            (41, 79),
            (52, 79),
            (54, 75),
            (96, 75),
        ),
        n=24,
    )
    p.loft(
        m.seal,
        ((55, 81, 74), (69, 97, 81), (109, 106, 92), (142, 106, 91), (181, 111, 95)),
        n=24,
        power=0.77,
    )
    for s in (-1, 1):
        p.rod(m.frame, (s * 70, 18, 27), (s * 100, 26, 150), 17, n=14, bevel=2)
        p.rod(m.alloy, (s * 75, -24, 46), (s * 106, -45, 154), 9, n=12)
        p.rod(m.frame, (s * 86, -31, 83), (s * 106, -45, 160), 13, n=14, bevel=2)
        p.tube(
            m.tire,
            curve(
                (s * 49, 56, 23),
                (s * 54, 82, 55),
                (s * 99, 69, 122),
                (s * 92, 75, 186),
                8,
            ),
            7,
            n=8,
        )
        p.tube(
            m.frame,
            curve(
                (s * 25, 68, 12),
                (s * 24, 85, 52),
                (s * 68, 85, 143),
                (s * 66, 88, 182),
                7,
            ),
            4,
            n=8,
        )
    jacket(
        p,
        m.under,
        (
            (43, 76, 80),
            (48, 82, 85),
            (90, 96, 95, 1),
            (111, 99, 95, 1),
            (114, 94, 92, 1),
        ),
        -36,
        36,
        n=10,
        power=0.68,
    )
    jacket(
        p,
        m.shell,
        ((118, 91, 94, 1), (122, 102, 98, 1), (147, 109, 99), (154, 104, 96)),
        -46,
        46,
        n=10,
        power=0.72,
    )
    p.block(m.frame, (0, -86, 66), (58, 8, 15), 2, frame=rot("X", 11))
    p.block(m.steel, (0, -91, 67), (43, 3, 6), 1, frame=rot("X", 11))
    p.loft(
        m.frame,
        (
            (148, 97, 91),
            (170, 114, 100),
            (270, 157, 121, -5),
            (343, 153, 113, -5),
            (405, 151, 92, 0),
            (430, 126, 78),
            (451, 82, 72),
        ),
        power=0.81,
        n=28,
    )

    def cut(pt, u, v, idx):
        # The lower edge rises in the middle to clear the waist during deep flexion.
        influence = (1.0, 1.0, 0.87, 0.4, 0.08, 0.0, 0.0, 0.0, 0.0, 0.0)
        pt.z += influence[idx] * (37 * (1.0 - abs(u)) ** 2 + 5 * v)
        if idx > 5:
            pt.z -= (idx - 5) * 5.5 * u * u
        return pt

    shell = (
        (149, 103, 99, 0),
        (153, 113, 108, 0),
        (175, 129, 112, 0),
        (239, 154, 129, -3),
        (290, 169, 135, -5),
        (340, 170, 129, -6),
        (380, 160, 115, -3),
        (419, 157, 102),
        (443, 136, 88),
        (449, 127, 83),
    )
    jacket(p, m.shell, shell, -32.4, 32.4, n=12, power=0.84, thick=10, warp=cut)
    jacket(p, m.shell, shell, 139.8, 220.2, n=12, power=0.84, thick=10, warp=cut)
    for s in (-1, 1):
        jacket(
            p,
            m.shell,
            shell,
            33.25,
            66.3,
            n=6,
            power=0.84,
            thick=10,
            warp=cut,
            mirror=s,
        )
        jacket(
            p,
            m.under,
            shell[:6],
            67.1,
            113.1,
            n=6,
            power=0.84,
            thick=10,
            warp=cut,
            mirror=s,
        )
        jacket(
            p,
            m.shell,
            shell,
            113.9,
            139.0,
            n=5,
            power=0.84,
            thick=10,
            warp=cut,
            mirror=s,
        )
        for u, v, z, nx, ny in (
            (125, -105.8, 318, 0.63, -0.8),
            (107.5, -85.3, 405.7, 0.65, -0.8),
            (125, 97, 304, 0.63, 0.8),
            (102, 78, 397, 0.65, 0.8),
            (94.9, -84.4, 172.6, 0.65, -0.8),
        ):
            fastener(p, m, (s * u, v, z), (s * nx, ny, 0.14), 0.93)
        # Exposed annular drives between the shoulder bells and the rib cage.
        p.rod(m.tire, (s * 112, 0, 389), (s * 189, 0, 389), 74, n=32, bevel=5)
        for x, radius, width, finish in (
            (145, 83, 13, m.shell),
            (156, 80, 5, m.steel),
            (165, 79, 10, m.frame),
            (177, 76, 4, m.brass),
        ):
            p.rod(
                finish,
                (s * x, 0, 389),
                (s * (x + width), 0, 389),
                radius,
                n=24,
                bevel=1.5,
            )
        # Service vents on the rear quarters.
        for j in range(3):
            p.block(
                m.frame,
                (s * 119, 89 + j * 1.6, 233 + j * 11),
                (32, 7, 5),
                1.25,
                frame=rot("Z", -s * 36),
            )
    # Collar and the dark tendon sockets visible above the upper breastplate.
    p.loft(
        m.under,
        ((420, 99, 83), (440, 105, 90), (451, 98, 82), (456, 87, 72)),
        power=0.8,
        n=20,
    )
    p.spin(
        [m.frame, m.seal, m.steel],
        (0, 0, 0),
        ((451, 68), (460, 71), (468, 70), (471, 63)),
        n=24,
    )
    for s in (-1, 1):
        p.tube(
            m.tire,
            curve(
                (s * 78, -99, 396),
                (s * 90, -97, 470),
                (s * 90, 37, 496),
                (s * 90, 81, 408),
                10,
            ),
            (12, 9),
            power=0.45,
        )
    # Rear cooling stack. The central spine stays visible over a low chair back.
    p.loft(
        m.frame,
        (
            (218, 48, 6, 119),
            (241, 53, 12, 121),
            (299, 64, 13, 129),
            (362, 58, 11, 117),
            (384, 44, 8, 109),
        ),
        n=12,
        power=0.38,
    )
    for i in range(-4, 5):
        height = 300 + 13 * i
        p.block(
            m.steel if abs(i) == 4 else m.seal,
            (0, 142 - abs(i) * 2.32, height),
            (99 - abs(i) * 4, 12, 6),
            1.5,
        )
    p.block(m.frame, (0, -135.2, 336), (55, 5, 11), 1.2, frame=rot("X", -10))
    p.block(m.led, (0, -138.0, 336), (35, 1.5, 3.3), 0.45, frame=rot("X", -10))


def pelvis(p, m):
    p.loft(
        m.tire,
        (
            (-103, 58, 74),
            (-89, 84, 83),
            (-25, 133, 95),
            (43, 145, 92),
            (71, 103, 78),
            (78, 88, 74),
        ),
        n=24,
        power=0.76,
    )
    p.spin(
        [m.frame, m.steel, m.frame], (0, 0, 0), ((66, 86), (80, 90), (85, 90), (92, 83))
    )
    waist = (
        (-95, 46, 81),
        (-89, 57, 91),
        (-31, 80, 103),
        (48, 121, 106),
        (66, 116, 95),
        (69, 110, 93),
    )
    jacket(p, m.shell, waist, -51.0, 51.0, n=12, power=0.64, thick=9)
    jacket(p, m.under, waist, 115.0, 245.0, n=14, power=0.64, thick=9)
    for s in (-1, 1):
        p.ball(m.frame, (s * 94, 0, 0), (73, 84, 73), n=20, rows=8)
        bearing(p, m, (s * 147, 0, 0), s, 58, 37)
        fastener(p, m, (s * 68, -99.5, 43.4), (s * 0.29, -1, 0.1))
        fastener(p, m, (s * 50, 101.6, 19), (s * 0.16, 1, 0))
        p.tube(
            m.tire,
            curve(
                (s * 71, 24, 76),
                (s * 102, 104, 113),
                (s * 153, 92, 43),
                (s * 146, 30, 21),
                9,
            ),
            7,
        )
        p.rod(m.brass, (s * 69, 26, 83), (s * 81, 54, 84), 9, n=10)


def leg(root, m, side, suffix):
    thigh = joint("hip_" + suffix, root, (side * 94, 0, 0))
    p = Parts(thigh)
    s = side
    p.loft(
        m.seal,
        (
            (-416, 40, 42),
            (-383, 46, 49),
            (-268, 52, 65),
            (-110, 63, 74),
            (-61, 58, 60),
            (0, 54, 53),
        ),
        power=0.79,
    )
    p.rod(m.frame, (0, 0, -435), (0, 0, -309), 40, n=18)
    femur = (
        (-381, 48, 54, -3, 5),
        (-377, 56, 61, -3, 5),
        (-333, 57, 64, -3, 2),
        (-239, 62, 78, 3),
        (-147, 72, 85, 8),
        (-102, 74, 84, 6),
        (-85, 69, 74, 2),
        (-81, 64, 69, 2),
    )
    for angle_a, angle_b, n, finish in (
        (-57, 48, 10, m.shell),
        (49.3, 126, 8, m.shell),
        (127.4, 225, 9, m.under),
        (226.4, 301.6, 6, m.shell),
    ):
        jacket(p, finish, femur, angle_a, angle_b, n=n, thick=7.0, mirror=s)
    # A forked link exposes a piston through the hip notch.
    p.rod(m.steel, (s * 54, 1, -187), (s * 56, 0, -36), 13, n=14)
    p.rod(m.frame, (s * 54, 1, -99), (s * 56, 0, -51), 19, n=14, bevel=3)
    p.rod(m.brass, (s * 56, 1, -86), (s * 56, 1, -79), 20, n=14, bevel=1)
    p.rod(m.tire, (0, 0, -394), (0, 0, -377), 51, n=20, bevel=2)
    p.rod(m.steel, (0, 0, -390), (0, 0, -385), 52, n=20, bevel=1)
    p.block(m.frame, (s * 64, 0, -243), (6, 52, 23), 2)
    p.block(m.brass, (s * 67, 1, -243), (3, 30, 11), 1)
    p.block(m.tire, (s * 69, 1, -243), (2, 16, 5), 0.7)
    for x, y, z, norm in (
        (36.3, -54.7, -350.2, (0.6, -0.8, -0.1)),
        (39, -65, -126, (0.53, -0.8, 0.03)),
        (44, 75, -183, (0.6, 0.8, 0)),
    ):
        fastener(p, m, (s * x, y, z), (s * norm[0], *norm[1:]))
    p.emit()

    knee = joint("knee_" + suffix, thigh, (0, 0, -435))
    p = Parts(knee)
    p.ball(m.tire, (0, 0, 0), (56, 59, 56), n=20, rows=8)
    bearing(p, m, (s * 47, 0, 0), s, 47, 28)
    bearing(p, m, (-s * 44, 0, 0), -s, 41, 22, pale=False, n=16)
    p.block(m.frame, (0, -48, -1), (76, 35, 65), 8, power=0.65)
    p.block(m.under, (0, -60, -3), (68, 23, 55), 7, power=0.61)
    p.loft(
        m.seal,
        (
            (-398, 31, 31),
            (-336, 35, 44),
            (-220, 42, 48, 10),
            (-114, 55, 60, 12),
            (-50, 45, 54),
            (-12, 41, 40),
        ),
        power=0.83,
    )
    calf = (
        (-348, 36, 41, 0, 6),
        (-343, 41, 47, 0, 6),
        (-311, 43, 48, 2, 5),
        (-233, 48, 55, 5, 2),
        (-147, 58, 68, 10),
        (-98, 60, 70, 9),
        (-65, 53, 60, 4),
        (-61, 49, 56, 4),
    )
    jacket(p, m.shell, calf, -61, 61, n=12, power=0.76, mirror=s)
    jacket(p, m.shell, calf, 62.5, 147, n=8, power=0.76, mirror=s)
    jacket(p, m.under, calf, 149.0, 211.0, n=6, power=0.76, mirror=s)
    jacket(p, m.shell, calf, 213.0, 297.5, n=8, power=0.76, mirror=s)
    # Ankle bellows and small metal cuff.
    p.spin(
        [m.frame, m.alloy, m.frame, m.seal, m.frame, m.tire],
        (0, 0, 0),
        (
            (-386, 30),
            (-378, 38),
            (-374, 38),
            (-371, 35),
            (-361, 35),
            (-358, 40),
            (-344, 39),
        ),
        n=18,
    )
    fastener(p, m, (s * 30, -49, -100), (s * 0.45, -0.88, 0.1))
    fastener(p, m, (s * 23, -38, -312), (s * 0.5, -0.8, -0.1))
    for z in (-168, -181, -194):
        p.block(
            m.frame, (0, 76 + (z + 168) * 0.2, z), (41, 7, 5), 1, frame=rot("X", -11)
        )
    p.emit()

    ankle = joint("ankle_" + suffix, knee, (0, 0, -410))
    p = Parts(ankle)
    p.ball(m.tire, (0, 0, 0), (42, 47, 45), n=16, rows=8)
    bearing(p, m, (s * 37, 0, -1), s, 31, 22, pale=False, n=16)
    p.loft(
        [m.tire, m.tire, m.frame, m.under, m.frame],
        (
            (-95, 55, 113, -52),
            (-92, 63, 122, -52),
            (-78, 65, 124, -52),
            (-74, 64, 124, -52),
            (-68, 63, 123, -52),
            (-65, 58, 118, -52),
        ),
        n=24,
        power=0.45,
    )
    p.loft(
        m.shell,
        (
            (-68, 57, 57, -116),
            (-65, 62, 60, -114),
            (-50, 62, 58, -112),
            (-42, 61, 56, -111),
            (-33, 54, 44, -102),
            (-29, 48, 32, -91),
        ),
        n=20,
        power=0.62,
    )
    p.loft(
        m.under,
        (
            (-68, 55, 63, 1),
            (-63, 59, 65, 2),
            (-23, 57, 62, 3),
            (-12, 49, 55, 4),
            (-8, 44, 52, 4),
        ),
        n=20,
        power=0.66,
    )
    p.block(m.tire, (0, -63, -51), (104, 29, 37), 9, power=0.58)
    p.block(m.shell, (0, -47, -28), (93, 52, 28), 6, frame=rot("X", 19))
    p.block(m.frame, (0, 65, -42), (73, 11, 33), 3)
    p.block(m.steel, (0, 71, -43), (50, 2, 8), 0.8)
    p.emit()


def arm(chest, m, side, suffix):
    s = side
    shoulder = joint("shoulder_" + suffix, chest, (s * 218, 0, 389))
    p = Parts(shoulder)
    p.ball(m.tire, (0, 0, 0), (68, 72, 70), n=20, rows=9)
    p.spin(
        [m.frame, m.steel, m.seal, m.frame, m.seal, m.frame, m.frame, m.seal],
        (0, 0, 0),
        (
            (-283, 32),
            (-250, 36),
            (-239, 41),
            (-183, 41),
            (-167, 47),
            (-128, 46),
            (-104, 54),
            (-91, 52),
            (2, 49),
        ),
        n=18,
    )
    bell = (
        (-111, 54, 58),
        (-107, 60, 62),
        (-72, 65, 67),
        (-40, 69, 71),
        (0, 73, 75),
        (32, 67, 69),
        (53, 52, 55),
        (65, 38, 40),
        (69, 22, 24),
    )
    # The upper bell is open on its inboard side, leaving room to pivot.
    jacket(p, m.shell, bell, -8, 58, n=6, thick=7.0, mirror=s)
    jacket(p, m.shell, bell, 59.4, 120.6, n=6, thick=7.0, mirror=s)
    jacket(p, m.shell, bell, 122, 188, n=6, thick=7.0, mirror=s)
    p.ball(m.shell, (s * 9, 0, 60), (35, 34, 12), n=16, rows=6)
    p.block(m.frame, (s * 65, 0, -74), (5, 28, 13), 1.75, frame=rot("Y", s * 6))
    p.block(m.brass, (s * 68, 0, -74), (2, 15, 5), 0.7, frame=rot("Y", s * 6))
    fastener(p, m, (s * 70, 0, 19), (s * 0.95, 0, 0.28))
    fastener(p, m, (s * 23.6, -63.5, -75.3), (s * 0.35, -0.92, -0.17), 0.85)
    upper = (
        (-245, 39, 43),
        (-242, 45, 47),
        (-218, 47, 50),
        (-177, 52, 53),
        (-135, 57, 56),
        (-127, 54, 54),
        (-124, 49, 52),
    )
    jacket(p, m.shell, upper, -67, 74, n=11, power=0.73, mirror=s)
    jacket(p, m.shell, upper, 75.6, 192, n=9, power=0.73, mirror=s)
    jacket(p, m.under, upper, 194.0, 291.4, n=8, power=0.73, mirror=s)
    p.block(m.frame, (s * 43, -1, -224), (10, 22, 25), 2)
    for z in (-121, -116):
        p.rod(m.steel if z == -121 else m.frame, (0, 0, z), (0, 0, z + 4), 54.0, n=20)
    p.emit()

    elbow = joint("elbow_" + suffix, shoulder, (0, 0, -289))
    p = Parts(elbow)
    p.ball(m.tire, (0, 0, 0), (45, 46, 46), n=18, rows=8)
    bearing(p, m, (s * 37, 0, 0), s, 38, 23, pale=False)
    bearing(p, m, (-s * 30, 0, 0), -s, 31, 18, n=16)
    p.spin(
        [m.tire, m.frame, m.alloy, m.seal, m.frame, m.frame, m.tire],
        (0, 0, 0),
        (
            (-267, 23),
            (-247, 25),
            (-231, 30),
            (-223, 30),
            (-200, 33),
            (-121, 37),
            (-46, 40),
            (-18, 33),
        ),
        n=16,
    )
    forearm = (
        (-208, 31, 32, 0, 9),
        (-204, 37, 37, 0, 9),
        (-175, 40, 40, 1, 7),
        (-103, 47, 52, 4, 2),
        (-67, 48, 53, 4),
        (-47, 43, 49, 3),
        (-43, 38, 43, 2),
    )
    jacket(p, m.shell, forearm, -45.0, 48.0, n=9, power=0.65, mirror=s)
    jacket(p, m.shell, forearm, 50.0, 153.0, n=9, power=0.65, mirror=s)
    jacket(p, m.under, forearm, 155.0, 313.0, n=11, power=0.65, mirror=s)
    p.tube(
        m.under,
        curve(
            (s * 26, 29, -70), (s * 27, 83, -7), (s * 21, 64, 40), (s * 20, 6, 26), 10
        ),
        (7, 5),
        power=0.55,
    )
    fastener(p, m, (s * 47, 6, -85), (s, 0, 0.02), 0.77)
    fastener(p, m, (s * 40, 1, -165), (s, 0, -0.1), 0.77)
    p.spin(
        [m.frame, m.shell, m.shell, m.under, m.steel],
        (0, 0, 0),
        ((-251, 26), (-249, 30), (-245, 35), (-221, 36), (-218, 34), (-216, 29)),
        n=20,
    )
    p.rod(m.brass, (0, 0, -257), (0, 0, -252), 27, n=18, bevel=1)
    p.emit()
    hand(elbow, m, side, suffix)


def hand(elbow, m, side, suffix):
    """Pronation happens at the wrist. Local +Y is the soft, palmar side."""
    s = side
    wrist = joint("wrist_" + suffix, elbow, (0, 0, -267))
    p = Parts(wrist)
    p.ball(m.tire, (0, 0, 0), (27, 24, 24), n=14, rows=6)
    p.loft(
        m.frame,
        ((-83, 39, 14), (-72, 42, 15), (-32, 36, 19), (-6, 23, 16)),
        power=0.55,
        n=14,
    )
    p.loft(
        m.shell,
        (
            (-78, 36, 10, -5),
            (-75, 43, 14, -5),
            (-36, 38, 17, -4),
            (-15, 29, 16, -3),
            (-11, 24, 12, -3),
        ),
        power=0.51,
        n=16,
    )
    p.block(m.seal, (0, 13, -53), (70, 13, 51), 5, power=0.58)
    for x in (-30, 30):
        fastener(p, m, (x, -17.5, -63), (0, -1, 0), 0.66)
    p.emit()
    for name, x, z, link, tip in (
        ("index", -29, -80, 35, 35),
        ("middle", -9, -83, 38, 38),
        ("ring", 11, -81, 35, 34),
        ("little", 30, -76, 30, 29),
        ("thumb", -36, -34, 34, 34),
    ):
        thumb = name == "thumb"
        r = 10.1 if thumb else 8.65 if name != "little" else 7.85
        root = joint(name + "_" + suffix, wrist, (s * x, 5 if thumb else 0, z))
        p = Parts(root)
        p.rod(m.tire, (-r, 0, 0), (r, 0, 0), r * 1.12, n=10)
        p.rod(m.steel, (-r - 1, 0, 0), (r + 1, 0, 0), r * 0.56, n=8)
        p.rod(m.frame, (0, 0, 0), (0, 0, -link), r * 0.78, n=8)
        p.block(
            m.shell,
            (0, -1, -0.5 * link),
            (r * 2, r * 2.12, link - 11),
            2.0,
            power=0.54,
            n=8,
        )
        p.block(
            m.tire, (0, r - 0.8, -0.52 * link), (r * 1.72, 4.5, link - 16), 1.0, n=8
        )
        p.emit()
        root = joint(name + "_tip_" + suffix, root, (0, 0, -link))
        p = Parts(root)
        p.rod(m.frame, (-r, 0, 0), (r, 0, 0), r, n=10)
        p.rod(m.alloy, (-r - 0.3, 0, 0), (r + 0.3, 0, 0), r * 0.45, n=8)
        p.loft(
            m.shell,
            (
                (-tip + 2, r * 0.59, r * 0.74),
                (-tip + 5, r * 0.86, r * 0.92),
                (-13, r * 0.96, r),
                (-6, r * 0.85, r * 0.85),
            ),
            n=10,
            power=0.61,
        )
        p.loft(
            m.tire,
            (
                (-tip, r * 0.5, r * 0.56, 2),
                (-tip + 3.5, r * 0.84, r * 0.81, 3),
                (-13, r * 0.76, r * 0.62, 5),
            ),
            n=8,
            power=0.67,
        )
        p.emit()


def build():
    """Create one reusable rest rig. No camera, world, collection or scene resets."""
    from robots_heads import heads

    m = finishes()
    root = joint("pelvis", None, (0, 0, 940))
    p = Parts(root)
    pelvis(p, m)
    p.emit()
    chest = joint("chest", root, (0, 0, 96))
    p = Parts(chest)
    torso(p, m)
    p.emit()
    neck = joint("neck", chest, (0, 0, 461))
    p = Parts(neck)
    p.spin(
        [m.seal, m.frame, m.steel, m.tire, m.frame, m.alloy],
        (0, 0, 0),
        ((-1, 42), (14, 53), (20, 53), (24, 46), (42, 46), (49, 51), (57, 45)),
        n=20,
    )
    for i in range(8):
        t = i * pi / 4
        x, y = 44 * cos(t), 44 * sin(t)
        p.rod(m.seal, (x, y, 22), (x, y, 45), 5, n=8)
    p.emit()
    head = joint("head", neck, (0, 0, 54))
    p = Parts(head)
    p.spin(
        [m.frame, m.steel, m.tire],
        (0, 0, 0),
        ((-18, 35), (4, 43), (9, 43), (17, 34)),
        n=18,
    )
    p.emit()
    heads(head)
    for side, suffix in ((1, "l"), (-1, "r")):
        arm(chest, m, side, suffix)
        leg(root, m, side, suffix)
    return root


def pose(pelvis, mode="Type", seconds=0.0, seed=0.0, head="codex-cli"):
    """Apply a snapshot to any linked copy, leaving shared meshes untouched."""
    from robots_pose import snapshot

    snapshot(pelvis, mode, seconds, seed, head)
