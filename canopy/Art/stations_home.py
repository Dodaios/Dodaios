"""Canopy desks, adjustable seating, office accessories and planted dividers."""

from math import cos, sin, pi, tau
from random import Random
from mathutils import Vector

from stations_kit import RX, RXN, RY, Z, xf, arc, bezier, rz
import stations_desk_detail as detail
import desk_displays

DESK_SPACING = 2.094
SEAT_Y = 1.165
PODS = (
    (-26.35, -6.86, 14),
    (-25.24, -0.75, -15),
    (-26.69, 5.42, 16),
    (-25.49, 11.63, -13),
    (25.71, -6.87, -13),
    (26.48, -0.69, 16),
    (25.44, 5.55, -15),
    (26.57, 11.69, 12),
    (-4.95, 17.12, 10),
    (0.00, 16.64, -1),
    (4.95, 17.12, -10),
)


def monitor(b, w, h):
    """Fixed pedestal display used on the measurement and print benches."""
    b.panel((0, 0.027, 0), (w + 0.029, 0.044, h + 0.032), "black", 0.017, 0.003, n=5)
    b.panel((0, 0.0056, 0), (w + 0.020, 0.005, h + 0.021), "ink", 0.009, 0.001, n=4)
    b.panel(
        (0, 0.052, 0), (w * 0.83, 0.036, h * 0.78), "dark", 0.036, 0.016, n=4, roll=3
    )
    b.panel((0, 0.077, 0), (w * 0.54, 0.020, h * 0.48), "black", 0.025, 0.009, n=4)
    for i in range(-14, 15):
        b.panel(
            (i * 0.013, 0.0702, h * 0.275), (0.006, 0.0015, 0.032), "ink", 0.002, n=1
        )
    b.panel(
        (w * 0.438, 0.001, -h * 0.5 - 0.006),
        (0.016, 0.002, 0.0017),
        "ready",
        0.0007,
        n=1,
    )
    b.panel((0, 0.010, h * 0.5 + 0.011), (0.060, 0.012, 0.017), "dark", 0.006, 0.002)
    b.cyl((0, 0.003, h * 0.5 + 0.011), 0.005, 0.004, "ink", rot=RX, n=12)
    b.cyl((0, 0.0007, h * 0.5 + 0.011), 0.0025, 0.001, "ocean", rot=RX, n=10)
    b.cyl((0, 0.086, -0.013), 0.067, 0.028, "steel", rot=RX, n=24, b=0.005)
    b.cyl((0, 0.103, -0.013), 0.051, 0.045, "black", rot=RX, b=0.004)
    b.cyl((0, 0.121, -0.013), 0.032, 0.128, "alloy", rot=RY, n=16, b=0.002)
    b.panel((0, 0.142, -0.107), (0.081, 0.059, 0.322), "dark", 0.011, 0.005)
    b.box((0, 0.144, -0.247), (0.063, 0.038, 0.209), "steel", 0.008, 0.003)
    b.box((0, 0.107, -0.349), (0.347, 0.254, 0.021), "dark", 0.045, 0.004, n=6, roll=2)
    b.box((0, 0.107, -0.3575), (0.326, 0.226, 0.005), "rubber", 0.036, n=4)
    b.panel((0, 0.173, -0.124), (0.045, 0.018, 0.075), "black", 0.017, 0.005)
    for i in (-1, 1):
        cable = bezier(
            (0.105 * i, 0.076, -0.073),
            (0.12 * i, 0.15, -0.234),
            (0.022 * i, 0.176, -0.068),
            (0.016 * i, 0.177, -0.15),
            6,
        )
        cable += bezier(
            cable[-1],
            (0.008 * i, 0.184, -0.240),
            (0.072 * i, 0.232, -0.235),
            (0.069 * i, 0.223, -0.371),
            6,
        )[1:]
        b.tube(cable, 0.004, "ink", n=6)


def keyboard(b):
    """Low-profile keyboard, origin at desk level, local -Y toward user."""
    b.box((0, 0, 0.006), (0.428, 0.147, 0.012), "dark", 0.011, 0.002, n=4)
    b.box((0, 0, 0.013), (0.424, 0.144, 0.009), "black", 0.009, 0.002, n=3)
    b.box((-0.0005, 0.001, 0.0175), (0.409, 0.128, 0.002), "ink", 0.004, n=2)
    pitch = 0.0188
    rows = [
        [1.35, 1.35, 1.25, 6.20, 1.2, 1.2, 1.22, 1.23],
        [2.28] + [1.0] * 10 + [2.72],
        [1.78] + [1.0] * 11 + [2.22],
        [1.45] + [1.0] * 12 + [1.55],
        [1.0] * 13 + [2.0],
        [1.0] + [1.11] * 12 + [0.68],
    ]
    for row, widths in enumerate(rows):
        offset = -0.2015
        for k, units in enumerate(widths):
            w = pitch * units
            y = (row - 2.55) * 0.0205 + (0.008 if row == 5 else 0)
            x = offset + w * 0.5
            offset += w
            mat = (
                "gray"
                if (row == 0 and k == 3)
                else ("orange" if row == 5 and k == 0 else "black")
            )
            b.box((x, y, 0.022), (w - 0.0025, 0.0169, 0.008), mat, 0.0023, 0.0013, n=1)
            if row != 0 or k != 3:
                b.box(
                    (x - 0.002, y + 0.002, 0.02615),
                    (0.0023 + (k % 4) * 0.00056, 0.00078, 0.00035),
                    "alloy",
                )
    for col in range(6):
        for row in range(6):
            if col < 2 and row in (2, 3):
                continue
            x = 0.094 + pitch * col + (0.005 if col > 1 else 0)
            y = (row - 2.55) * 0.0205 + (0.008 if row == 5 else 0)
            b.box(
                (x, y, 0.022),
                (0.0164, 0.0169, 0.008),
                "gray" if row == 5 else "black",
                0.002,
                0.0012,
                n=1,
            )
            b.box((x, y, 0.02615), (0.0038, 0.0008, 0.0004), "alloy")
    b.box((0.176, 0.068, 0.018), (0.019, 0.0018, 0.001), "ready")


def mouse(b):
    """The operator slides this one, so it is not part of the table mesh."""
    b.lathe(
        (0, 0, 0),
        [(0, 0.020), (0.004, 0.033), (0.016, 0.032), (0.027, 0.024), (0.031, 0.016)],
        "black",
        n=16,
        oval=1.62,
    )
    b.box((0, -0.018, 0.030), (0.006, 0.021, 0.004), "gray", 0.002)


def cad_mouse(b):
    b.lathe(
        (0, 0, 0),
        [
            (0, 0.044),
            (0.003, 0.052),
            (0.008, 0.053),
            (0.021, 0.047),
            (0.027, 0.043),
            (0.030, 0.038),
        ],
        "black",
        n=24,
    )
    b.cyl((0, 0, 0.028), 0.036, 0.005, "ice", n=24)
    b.lathe(
        (0, 0, 0),
        [(0.030, 0.029), (0.037, 0.027), (0.053, 0.028), (0.057, 0.025)],
        "dark",
        n=24,
    )
    b.cyl((0, 0, 0.057), 0.023, 0.0012, "rubber", n=20)


def table(b):
    b.box((0, -0.685, 0.714), (2.076, 0.84, 0.052), "oak", 0.101, 0.010, n=8, roll=3)
    b.box((0, -0.685, 0.694), (2.063, 0.828, 0.018), "edge", 0.096, 0.005, n=6)
    b.box((0, -0.685, 0.677), (2.007, 0.787, 0.023), "walnut", 0.083, 0.006, n=5)
    b.box((0, -0.829, 0.639), (1.796, 0.107, 0.068), "dark", 0.015, 0.005)
    b.box((0, -0.963, 0.579), (1.478, 0.145, 0.082), "bronze", 0.017, 0.005)
    for dy in (-0.06, 0.06):
        b.rod(
            (-0.69, -0.963 + dy, 0.632), (0.69, -0.963 + dy, 0.632), 0.007, "steel", n=8
        )
    for side in (-1, 1):
        with b.at((0.842 * side, -0.701, 0)):
            b.box(
                (0, 0, 0.055),
                (0.103, 0.668, 0.047),
                "bronze",
                0.040,
                0.012,
                n=4,
                roll=2,
            )
            for y in (-0.269, 0.269):
                b.cyl((0, y, 0.020), 0.035, 0.040, "rubber", n=12, b=0.005)
            b.box((0, -0.039, 0.213), (0.081, 0.115, 0.328), "bronze", 0.016, 0.005)
            b.box((0, -0.039, 0.374), (0.085, 0.116, 0.031), "ink", 0.016, 0.004)
            b.box((0, -0.039, 0.475), (0.067, 0.093, 0.194), "steel", 0.013, 0.003)
            b.box((0, -0.039, 0.547), (0.072, 0.098, 0.029), "bronze", 0.012, 0.003)
            b.box((0, -0.039, 0.605), (0.059, 0.086, 0.102), "dark", 0.010, 0.003)
            b.box((0, 0.013, 0.644), (0.127, 0.644, 0.043), "dark", 0.027, 0.007)
            for y in (-0.249, 0.243):
                b.socket((0, y, 0.077), 0.009)
        b.cyl((side * 0.069, -1.088, 0.740), 0.016, 0.003, "bronze", n=12)
    b.box((-0.716, -0.287, 0.669), (0.154, 0.071, 0.032), "dark", 0.012, 0.006)
    for i in range(3):
        b.panel(
            (-0.701 + i * 0.021, -0.251, 0.668), (0.015, 0.002, 0.009), "gray", 0.002
        )
    b.panel((-0.75, -0.250, 0.668), (0.032, 0.002, 0.008), "ice", 0.002)
    for x in (-0.51, 0.51):
        b.box((x, -1.025, 0.741), (0.139, 0.052, 0.005), "bronze", 0.017, 0.0018)
        b.box((x, -1.025, 0.743), (0.098, 0.021, 0.003), "ink", 0.009)
    b.box((0, -0.478, 0.741), (0.844, 0.374, 0.002), "slate", 0.030, n=5)
    with b.at((0, -0.435, 0.742), pi):
        keyboard(b)
    b.box((-0.666, -0.888, 0.758), (0.226, 0.165, 0.036), "dark", 0.027, 0.005, n=4)
    b.box((-0.666, -0.888, 0.778), (0.218, 0.157, 0.008), "gray", 0.025, 0.002, n=4)
    for x in (-0.72, -0.693, -0.666):
        b.panel((x, -0.805, 0.76), (0.019, 0.003, 0.006), "ink", 0.002)
    b.panel((-0.594, -0.805, 0.76), (0.005, 0.003, 0.004), "ready", 0.001)
    b.tube(
        bezier(
            (-0.666, -0.968, 0.757),
            (-0.666, -1.044, 0.800),
            (-0.537, -0.983, 0.793),
            (-0.51, -1.026, 0.739),
        ),
        0.004,
        "ink",
        n=6,
    )
    b.tube(
        bezier(
            (-0.670, -0.99, 0.589),
            (-0.889, -0.982, 0.588),
            (-0.878, -0.762, 0.515),
            (-0.876, -0.762, 0.361),
        ),
        0.008,
        "rubber",
        n=6,
    )


def chair(b, cover="slate"):
    b.lathe(
        (0, 0, 0),
        [
            (0.083, 0.046),
            (0.094, 0.058),
            (0.115, 0.055),
            (0.137, 0.031),
            (0.243, 0.031),
            (0.250, 0.029),
        ],
        "dark",
        n=16,
    )
    b.cyl((0, 0, 0.287), 0.022, 0.19, "chrome", b=0.003)
    b.cyl((0, 0, 0.343), 0.049, 0.061, "dark", b=0.009)
    for i in range(5):
        with b.at(rot=i * tau / 5 + 0.14):
            b.beam(
                (0.016, 0, 0.118),
                (0.283, 0, 0.083),
                0.033,
                0.044,
                "dark",
                r=0.009,
                bv=0.003,
            )
            b.cyl((0.278, 0, 0.070), 0.015, 0.044, "steel", n=10, b=0.002)
            b.cyl((0.299, 0, 0.034), 0.027, 0.047, "black", rot=RX, n=12)
            for s in (-1, 1):
                b.cyl(
                    (0.299, s * 0.015, 0.034),
                    0.034,
                    0.021,
                    "rubber",
                    rot=RX,
                    n=12,
                    b=0.004,
                )
                b.cyl((0.299, s * 0.026, 0.034), 0.017, 0.003, "steel", rot=RX, n=10)
    b.box((0, 0.004, 0.364), (0.306, 0.292, 0.061), "black", 0.063, 0.017, n=4)
    b.box((0, -0.003, 0.404), (0.485, 0.449, 0.057), "dark", 0.099, 0.022, n=5, roll=2)
    b.box((0, -0.006, 0.429), (0.507, 0.460, 0.062), cover, 0.095, 0.029, n=6, roll=3)
    b.rod((-0.119, 0.014, 0.366), (-0.275, -0.017, 0.336), 0.008, "alloy", n=10)
    b.box((-0.263, -0.020, 0.337), (0.058, 0.034, 0.015), "rubber", 0.014, 0.005)
    for side in (-1, 1):
        with b.at((0.292 * side, 0, 0)):
            b.tube(
                bezier(
                    (-0.178 * side, 0.034, 0.382),
                    (0.011 * side, 0.034, 0.376),
                    (0, 0.056, 0.373),
                    (0, 0.047, 0.517),
                ),
                0.019,
                "dark",
                n=10,
            )
            b.box((0, 0.047, 0.547), (0.035, 0.056, 0.126), "steel", 0.010, 0.004)
            b.box((0, 0.029, 0.606), (0.071, 0.23, 0.033), "dark", 0.031, 0.010)
            b.box((0, 0.029, 0.623), (0.076, 0.239, 0.024), "rubber", 0.034, 0.010, n=4)
    # Tilted waterfall back, dual Y-shaped arms and flexible lumbar support.
    b.tube(
        bezier(
            (0, 0.057, 0.379), (0, 0.332, 0.348), (0, 0.275, 0.468), (0, 0.312, 0.652)
        ),
        0.031,
        "dark",
    )
    with b.at((0, 0.238, 0.694), (-0.158, 0, 0)):
        b.panel(
            (0, 0.026, 0.008), (0.479, 0.042, 0.549), "dark", 0.097, 0.018, n=6, roll=2
        )
        b.panel(
            (0, 0.000, 0.006), (0.452, 0.043, 0.527), cover, 0.087, 0.019, n=6, roll=2
        )
        b.panel((0, 0.047, 0.012), (0.408, 0.013, 0.465), cover, 0.083, 0.005, n=6)
        for i in range(14):
            z = -0.160 + i * 0.026
            b.panel(
                (0, 0.054, z),
                (0.340 - 0.37 * abs(z), 0.002, 0.003),
                "rubber",
                0.001,
                n=1,
            )
        for s in (-1, 1):
            b.tube(
                bezier(
                    (0, 0.085, -0.105),
                    (0.115 * s, 0.105, -0.027),
                    (0.149 * s, 0.073, -0.015),
                    (0.206 * s, 0.044, 0.189),
                ),
                0.017,
                "black",
            )
            b.cyl(
                (s * 0.193, 0.052, 0.167), 0.022, 0.020, "steel", rot=RX, n=12, b=0.004
            )
            b.socket((s * 0.193, 0.061, 0.167), 0.009, rot=RXN)
        b.panel((0, 0.068, -0.088), (0.322, 0.033, 0.056), "dark", 0.025, 0.009)
        b.panel((0, -0.025, -0.103), (0.401, 0.032, 0.119), cover, 0.059, 0.014, n=5)


def _vessel(b, clay):
    b.lathe(
        (0, 0, 0),
        [
            (0, 0.124),
            (0.009, 0.144),
            (0.035, 0.151),
            (0.241, 0.192),
            (0.263, 0.193),
            (0.271, 0.187),
            (0.272, 0.174),
            (0.258, 0.169),
            (0.235, 0.167),
            (0.224, 0.158),
        ],
        clay,
        n=24,
    )
    b.cyl((0, 0, 0.255), 0.166, 0.013, "earth", n=24)
    b.cyl(
        (0, 0, 0.023),
        0.151,
        0.011,
        "bronze" if clay == "pots" else "walnut",
        n=24,
        b=0.003,
    )


def foliage(b, seed=1, clay="pots", full=True):
    """Articulated branches and curved leaves with a folded midrib."""
    rand = Random(seed)
    if clay != "earth":
        _vessel(b, clay)  # A shared planter already has a trough and soil.
    for i in range(7 if full else 5):
        a = i * 2.39996 + seed
        e = Vector((cos(a), sin(a), 0))
        v = Z.cross(e)
        start = e * rand.uniform(0.018, 0.11) + Z * 0.25
        height = rand.uniform(0.42, 0.87) if full else rand.uniform(0.25, 0.42)
        delta = e * rand.uniform(0.07, 0.292)
        stem = bezier(
            start,
            start + Z * (height * 0.55),
            start + delta * 0.83 + Z * (height * 0.87),
            start + delta + Z * height,
            6,
        )
        b.tube(stem, 0.006 if full else 0.004, "leaf0", n=6)
        for k in range(2, 7):
            angle = rand.uniform(-0.15, 0.15) + (-1 if k % 2 else 1) * (
                0.87 if k < 6 else 0
            )
            f = e * cos(angle) + v * sin(angle)
            side = Z.cross(f)
            size = rand.uniform(0.156, 0.294) * (1.0 if full else 0.82)
            tilt = rand.uniform(0.18, 0.46) + (k - 3) * 0.125
            verts = []
            faces = []
            for j in range(7):
                t = j / 6
                w = (0.012 + 0.294 * sin(t * pi) ** 0.88) * size
                center = (
                    stem[k]
                    + f * (size * t)
                    + Z * (size * (t * tilt - 0.51 * t * t + 0.168 * sin(t * pi)))
                )
                for q in (-1, 0, 1):
                    verts.append(
                        center
                        + side * (q * w)
                        + Z * (abs(q) * w * 0.29)
                        - f * (abs(q) * w * 0.12)
                    )
                if j:
                    p = (j - 1) * 3
                    faces.extend(
                        [(p, p + 3, p + 4, p + 1), (p + 1, p + 4, p + 5, p + 2)]
                    )
            hue = rand.choice((1, 1, 2, 2, 3)) if k > 4 else rand.choice((0, 1, 1, 2))
            b.add(verts, faces, "leaf" + str(hue))
            if k > 4:
                b.tube(verts[1::3], 0.0014, "leaf3", n=4)


def mug(b, mat):
    b.lathe(
        (0, 0, 0),
        [
            (0.0, 0.029),
            (0.004, 0.035),
            (0.021, 0.040),
            (0.083, 0.041),
            (0.091, 0.040),
            (0.094, 0.038),
            (0.094, 0.036),
            (0.090, 0.035),
            (0.079, 0.035),
            (0.077, 0.033),
        ],
        mat,
        n=20,
    )
    b.cyl((0, 0, 0.084), 0.034, 0.002, "walnut", n=20)
    b.tube(
        arc((0.038, 0, 0.048), (0.024, 0, 0), (0, 0, 0.028), -pi / 2, pi / 2),
        0.0055,
        mat,
        n=8,
    )


def pencils(b):
    b.cyl((0, 0, 0.048), 0.040, 0.096, "steel", b=0.002, n=16)
    b.cyl((0, 0, 0.096), 0.036, 0.002, "ink", n=16)
    for i, mat in enumerate(("orange", "alloy", "yellow", "dark", "brass", "black")):
        with b.at(
            (0.025 * cos(i), 0.025 * sin(i), 0.095), (sin(i) * -0.12, cos(i) * 0.27, 0)
        ):
            b.cyl((0, 0, 0.026), 0.004, 0.095, mat, n=6)
            b.cyl((0, 0, 0.076), 0.0043, 0.009, "chrome", n=8)


def book(b, color, w=0.17, d=0.23, h=0.024):
    b.box((0, 0, h * 0.5), (w - 0.004, d - 0.007, h - 0.006), "sheet", 0.003, n=1)
    for z in (0.0015, h - 0.0015):
        b.box((0, 0, z), (w, d, 0.003), color, 0.004, n=1)
    b.box((w * 0.5 - 0.002, 0, h * 0.5), (0.006, d, h), color, 0.002, n=1)


def desktop_life(b, style):
    detail.soft_edges(b, style)
    if style == 5:
        with b.at((0.714, -0.618, 0.740), rz(-9)):
            detail.color_fan(b)
    else:
        with b.at((0.713, -0.571, 0.74), rz(7 - 4 * style)):
            book(b, ["linen", "ocean", "slate", "moss", "saddle"][style])
            if style in (0, 2):
                with b.at((0.006, 0.007, 0.024), rz(6)):
                    book(b, "saddle", 0.148, 0.201, 0.019)
            if style == 4:
                with b.at((0, -0.036, 0.024), rz(8)):
                    detail.glasses(b)
            else:
                with b.at((0.005, 0.006, 0.049 if style in (0, 2) else 0.030), rz(26)):
                    b.cyl((0, 0, 0), 0.005, 0.149, "brass", rot=RX, n=8)
                    b.cyl((0, 0.042, 0), 0.006, 0.024, "black", rot=RX, n=8)
    if style not in (2, 5):
        x, y = (-0.617, -0.509) if style != 4 else (-0.583, -0.462)
        b.cyl(
            (x, y, 0.742),
            0.059,
            0.004,
            "saddle" if style % 2 else "walnut",
            n=18,
            b=0.0007,
        )
        with b.at((x, y, 0.744), rz(style * 32 + 111)):
            mug(b, ("ivory", "moss", "black", "clay", "ocean")[style])
    if style in (1, 2):
        with b.at((0.802, -0.918, 0.740)):
            pencils(b)
    if style in (0, 3):
        with b.at((0.861, -0.925, 0.740), scale=0.292):
            foliage(b, style, "ivory" if not style else "clay", False)
    if style in (1, 4, 5):
        detail.reading_light(b, {1: "ivory", 4: "moss", 5: "ocean"}[style])


def divider(b, fabric):
    b.panel((0, 0, 1.036), (2.085, 0.082, 0.893), fabric, 0.096, 0.018, n=6, roll=2)
    b.box((0, 0, 1.486), (1.857, 0.067, 0.022), "honey", 0.018, 0.004, n=3)
    for sign in (-1, 1):
        b.box(
            (sign * 0.822, 0, 1.487), (0.039, 0.071, 0.027), "brass", 0.005, 0.002, n=2
        )
    b.panel((0, 0, 0.668), (2.080, 0.087, 0.104), "walnut", 0.021, 0.008)
    for sign in (-1, 1):
        for x in (-0.661, 0.661):
            b.panel(
                (x, sign * 0.044, 0.747), (0.055, 0.014, 0.152), "bronze", 0.017, 0.005
            )
        b.rod(
            (-0.919, sign * 0.041, 1.381), (0.919, sign * 0.041, 1.381), 0.008, "brass"
        )
        for x in (-0.940, 0.940):
            b.cyl(
                (x, sign * 0.046, 1.381), 0.019, 0.015, "bronze", rot=RX, b=0.003, n=12
            )
        for x in (-0.793, 0.782):
            for i in range(4):
                b.panel(
                    (x + i * 0.032, 0.041 * sign, 1.064),
                    (0.007, 0.003, 0.434 - i * 0.033),
                    "moss" if fabric != "moss" else "fern",
                    0.003,
                    n=1,
                )


def cabinet(b, seed):
    """Double sided low steel and oak bookshelves at the bench ends."""
    rand = Random(seed)
    for z in (0.104, 0.468, 0.831):
        b.box((0, 0, z), (0.455, 1.21, 0.039), "oak", 0.039, 0.006, n=4)
    for x in (-0.198, 0.198):
        for y in (-0.559, 0.559):
            b.box((x, y, 0.437), (0.037, 0.037, 0.833), "bronze", 0.008, 0.003)
            b.cyl((x, y, 0.012), 0.020, 0.024, "rubber", n=10, b=0.002)
    for y in (-0.523, 0.0, 0.523):
        b.box((0, y, 0.467), (0.366, 0.022, 0.698), "honey", 0.007, 0.003, n=2)
    for side in (-1, 1):
        y = 0.252 * side
        b.box(
            (0, y, 0.245),
            (0.395, 0.435, 0.242),
            "kraft" if side > 0 else "linen",
            0.020,
            0.004,
            n=2,
        )
        b.box((0, y, 0.365), (0.409, 0.449, 0.037), "walnut", 0.009, 0.003, n=2)
        b.box((0.1975, y, 0.262), (0.003, 0.128, 0.052), "sheet", 0.001)
        b.box((0.200, y, 0.266), (0.005, 0.08, 0.008), "bronze")
        y = -0.475 if side < 0 else 0.027
        for i in range(9):
            h = rand.uniform(0.214, 0.309)
            w = rand.uniform(0.030, 0.051)
            d = rand.uniform(0.219, 0.320)
            color = rand.choice(
                ("slate", "ocean", "ivory", "kraft", "saddle", "moss", "gray", "walnut")
            )
            b.box(
                (0.168 - d * 0.5, y + w * 0.5, 0.488 + h * 0.5),
                (d, w - 0.002, h),
                color,
                0.004,
                0.002,
                n=1,
            )
            for z in (0.527, 0.477 + h - 0.023):
                b.box(
                    (0.168, y + w * 0.5, z),
                    (0.003, w - 0.009, 0.005),
                    "brass" if i % 2 else "linen",
                )
            y += w


def end_planter(b):
    for x in (-0.171, 0.171):
        for y in (-0.462, 0.462):
            b.box((x, y, 0.044), (0.044, 0.045, 0.086), "bronze", 0.009, 0.003)
    b.box((0, 0, 0.391), (0.470, 1.131, 0.634), "oak", 0.074, 0.020, n=4)
    for j in range(23):
        y = (j - 11) * 0.043
        for s in (-1, 1):
            b.box(
                (s * 0.236, y, 0.391), (0.014, 0.030, 0.584), "honey", 0.004, 0.002, n=1
            )
    b.box((0, 0, 0.698), (0.485, 1.146, 0.049), "bronze", 0.078, 0.009, n=5)
    b.box((0, 0, 0.714), (0.419, 1.089, 0.027), "earth", 0.061, n=5)


def offices(shop):
    seat_no = 0
    for pod, (x, y, angle) in enumerate(PODS):
        shop.section(f"Design island {pod + 1:02}")
        center = xf((x, y, 0), rz(angle))
        halves = 2 if pod < 8 else 1
        color = detail.FABRIC[pod]
        center_return, end_return = detail.RETURNS[pod]
        detail.returns(shop, center, center_return, double=True)
        for column in range(halves):
            dx = DESK_SPACING * (column - (halves - 1) * 0.5)
            axis = center @ xf((dx, 0, 0))
            shop.instance(
                "Acoustic spine | " + color, axis, lambda b: divider(b, color)
            )
            for s in (-1, 1):
                seat = axis @ xf((0, SEAT_Y * s, 0), pi if s < 0 else 0.0)
                shop.anchor(f"Seat_{seat_no:02}", seat)
                shop.instance("Oak lift desk", seat, table)
                hand = seat @ xf((-0.300, -0.439, 0.742))
                pivot = shop.anchor(f"Mouse_{seat_no:02}", hand, move=f"Mouse_{seat_no:02}")
                body = shop.instance("Pointing device", hand, mouse)
                body.parent = pivot
                body.matrix_world = hand
                desk_displays.mount(shop, seat, seat_no)
                cover = "slate" if (seat_no + pod) % 5 else "saddle"
                shop.instance("Swivel | " + cover, seat, lambda b: chair(b, cover))
                style = detail.TOOLS[pod][column * 2 + int(s > 0)]
                shop.instance(
                    f"Desk tools {style}", seat, lambda b: desktop_life(b, style)
                )
                seat_no += 1
        for s in (-1, 1):
            eff = s if pod % 2 else -s
            end = center @ xf(
                (s * (DESK_SPACING * halves * 0.5 + 0.284), 0, 0), 0 if s > 0 else pi
            )
            if eff < 0:
                detail.returns(shop, end @ xf((-0.338, 0, 0)), end_return, double=False)
                shop.instance("Book caddy", end, lambda b: cabinet(b, 673))
                with_seed = pod % 3
                shop.instance(
                    f"Myrtle {with_seed}",
                    end
                    @ xf(
                        (0.026, -0.327, 0.851),
                        rz(24 * pod),
                        (0.735, 0.753, 0.883 + 0.094 * (pod % 3)),
                    ),
                    lambda b: foliage(b, 12 + with_seed, "pots"),
                )
                shop.instance(
                    "Reference books", end @ xf((0, 0.296, 0.851), rz(5)), bookstack
                )
            else:
                shop.instance("Slatted planter", end, end_planter)
                for k in range(3):
                    seed = (k + pod) % 4
                    # Preserve the root height and narrow the crown near the
                    # portrait monitor. Alternate which stem rises above the bay.
                    spread = (0.879, 0.907, 0.805)[k]
                    h = (1.19, 1.512, 0.882)[(k + pod) % 3]
                    shop.instance(
                        f"Ficus {seed}",
                        end
                        @ xf(
                            (0.051, (k - 1) * 0.331, 0.728 - h * 0.252),
                            rz(detail.LEAF_ANGLES[k][seed]),
                            (spread, spread, h),
                        ),
                        lambda b: foliage(b, seed, "earth"),
                    )


def bookstack(b):
    for i, m in enumerate(("ocean", "slate", "linen", "saddle")):
        with b.at((0, 0, i * 0.037), rz(i * 3 - 5)):
            book(b, m, 0.240, 0.304, 0.037)
