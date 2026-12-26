"""One articulated three-display assembly. All measurements are in metres."""

from __future__ import annotations

from math import pi

from mathutils import Vector

from stations_kit import RX, RY, bezier, rz, xf

# Glass centres are in seat space. Local -Y faces the operator. Rotation
# around Z puts the operator's right display on the negative seat X axis.
WIDTH, HEIGHT, WING = 0.896, 0.504, 0.420
CENTER = (0, -0.865, 1.10)
PANELS = (
    ("Screen", CENTER, pi, WIDTH),
    ("TaskScreen", (0.659, -0.735, 1.10), pi + rz(30), WING),
    ("SideScreen", (-0.659, -0.735, 1.10), pi - rz(30), WING),
)
PIVOT = (0, 0.086, -0.012)


def _display(b, width):
    """Thin oxide shell, polished cut line, recessed glass and a second rear skin."""
    half = HEIGHT * 0.5
    b.panel(
        (0, 0.013, 0), (width + 0.021, 0.020, HEIGHT + 0.023), "dark", 0.013, 0.003, n=5
    )
    b.panel(
        (0, 0.0043, 0),
        (width + 0.020, 0.003, HEIGHT + 0.022),
        "titan",
        0.012,
        0.0007,
        n=4,
    )
    b.panel(
        (0, 0.002, 0),
        (width + 0.017, 0.003, HEIGHT + 0.019),
        "display",
        0.011,
        0.0009,
        n=4,
    )
    b.panel(
        (0, 0.025, 0), (width * 0.83, 0.021, 0.381), "black", 0.044, 0.010, n=4, roll=2
    )
    b.panel((0, 0.036, 0), (width * 0.64, 0.012, 0.237), "dark", 0.021, 0.005, n=3)
    # Recessed convection slots above the mount and a slim light pipe below.
    for sign in (-1, 1):
        for i in range(8):
            b.panel(
                (sign * (0.023 + i * 0.014), 0.0356, 0.15),
                (0.006, 0.0014, 0.032),
                "ink",
                0.002,
                n=1,
            )
        b.panel(
            (sign * (width * 0.5 - 0.024), 0.012, -half - 0.0115),
            (0.015, 0.007, 0.003),
            "black",
            0.001,
            n=1,
        )
    b.panel((0, 0, -half - 0.005), (0.041, 0.0014, 0.002), "text", 0.001, n=2)
    b.panel(
        (0, 0.007, -half - 0.0115), (width * 0.64, 0.004, 0.0016), "ice", 0.0007, n=1
    )
    if width == WIDTH:
        # A flush camera and two apertures, only on the primary display.
        b.panel(
            (0, 0.009, half + 0.010), (0.071, 0.015, 0.015), "dark", 0.005, 0.0012, n=3
        )
        for x in (-0.018, 0.018):
            b.cyl((x, 0.001, half + 0.010), 0.0018, 0.0015, "ink", rot=RX, n=8)
        b.cyl((0, 0.0005, half + 0.010), 0.0055, 0.0028, "titan", rot=RX, n=14)
        b.cyl((0, -0.001, half + 0.010), 0.0044, 0.0018, "ink", rot=RX, n=14)
        b.cyl((0, -0.002, half + 0.010), 0.0024, 0.001, "ocean", rot=RX, n=10)

    # Pitch hinge through the centre of the removable rear mounting plate.
    b.cyl((0, 0.043, -0.012), 0.065, 0.012, "titan", rot=RX, n=20, b=0.002)
    b.cyl((0, 0.059, -0.012), 0.048, 0.028, "black", rot=RX, n=16, b=0.003)
    b.cyl(PIVOT, 0.028, 0.104, "steel", rot=RY, n=16, b=0.002)
    for sign in (-1, 1):
        b.cyl((sign * 0.049, 0.086, -0.012), 0.0285, 0.005, "brass", rot=RY, n=14)
        b.socket((sign * 0.052, 0.086, -0.012), 0.013, rot=(0, sign * pi / 2, 0), n=8)


def _mast(b):
    # Shared vertical carriage. The rubber sole rests on the oak at z=0.740.
    b.box((0, -0.996, 0.742), (0.192, 0.136, 0.004), "rubber", 0.043, n=4)
    b.box((0, -0.996, 0.751), (0.199, 0.140, 0.014), "dark", 0.044, 0.004, n=5)
    b.box((0, -1.006, 0.759), (0.126, 0.121, 0.009), "titan", 0.032, 0.002, n=4)
    b.box((0, -1.006, 0.861), (0.082, 0.078, 0.206), "dark", 0.022, 0.004)
    b.box((0, -1.006, 1.024), (0.067, 0.063, 0.188), "steel", 0.019, 0.003)
    b.box((0, -1.006, 0.965), (0.086, 0.082, 0.017), "black", 0.023, 0.003)
    b.beam(
        (0, -1.006, 1.089), (0, -0.951, 1.088), 0.054, 0.048, "dark", r=0.009, bv=0.002
    )
    for sign in (-1, 1):
        # The primary's short service loops end in the two rear grommets.
        path = bezier(
            (sign * 0.130, -0.901, 1.005),
            (sign * 0.139, -0.932, 0.900),
            (sign * 0.040, -0.983, 0.935),
            (sign * 0.041, -1.018, 0.898),
            7,
        )
        path += bezier(
            path[-1],
            (sign * 0.042, -1.058, 0.836),
            (sign * 0.071, -1.088, 0.844),
            (sign * 0.069, -1.088, 0.741),
            7,
        )[1:]
        b.tube(path, 0.0042, "ink", n=6)


def _swing_arm(b, sign, pivot):
    base = (sign * 0.028, -1.006, 1.013)
    elbow = (sign * 0.444, -1.016, 1.013)
    lead = (sign * 0.510, -1.025, 0.744)
    for a, end in ((base, elbow), (elbow, pivot)):
        b.beam(a, end, 0.051, 0.043, "dark", r=0.011, bv=0.003)
        # Exposed cylinder above the elbow and a captive cable below it.
        b.rod(
            Vector(a) + Vector((0, 0, 0.025)),
            Vector(end) + Vector((0, 0, 0.025)),
            0.008,
            "titan",
            n=8,
        )
    for joint in (elbow, pivot):
        x, y, z = joint
        b.cyl(joint, 0.034, 0.072, "black", b=0.003, n=14)
        b.cyl((x, y, z + 0.032), 0.0345, 0.004, "brass", n=14)
        b.socket((x, y, z + 0.036), 0.014, n=10)
    path = bezier(
        Vector(pivot) - Vector((0, 0, 0.025)),
        (sign * 0.705, -0.821, 0.987),
        (sign * 0.532, -0.966, 1.001),
        (sign * 0.462, -1.016, 0.975),
        7,
    )
    path += bezier(
        path[-1], (sign * 0.371, -1.075, 0.922), (sign * 0.511, -1.025, 0.886), lead, 9
    )[1:]
    b.tube(path, 0.005, "ink", n=7)


def chassis(b):
    _mast(b)
    for _, position, yaw, width in PANELS:
        with b.at(position, yaw):
            _display(b, width)
        if width == WING:
            pivot = xf(position, yaw) @ Vector(PIVOT)
            _swing_arm(b, -1 if position[0] < 0 else 1, pivot)


def mount(shop, seat, index):
    shop.instance("Triptych | Carriage", seat, chassis)
    for role, position, yaw, width in PANELS:
        shop.anchor(f"{role}_{index:02}", seat @ xf(position, yaw), width, HEIGHT)
