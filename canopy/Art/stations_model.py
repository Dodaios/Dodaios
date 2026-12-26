"""Additive manufacturing cell and precision surface-plate station."""

from math import sin, cos, pi

from gantry import rails, rig
from gantry_gallery import gallery
from stations_kit import RX, RXN, corners, arc, xf, rz
from stations_home import foliage
from stations_fixtures import (
    push_stop,
    display_panel,
    cart,
    console,
    workbench,
    storage,
    pull,
)

CELL_X = (-24.0, -19.0, -14.0)
CELL_Y = -14.80
MODEL = (-13.4, -19.46, 0.972)
INSPECTOR = (-14.35, -18.19, 0)
MAKER = (-6.18, -15.70, 0)
SCREEN = (-16.30, -19.18, 1.37)


def hood(b, x, w, t, mat, *, offset=0.0, r=0.009, n=2):
    """Continuous formed section, running up the front and over the roof."""
    radius = 0.382
    y = 0.823
    z = 2.807
    path = [(-y - radius, 0.158, -1.0, 0.0)]
    for i in range(13):
        a = i * pi / 24
        path.append((-y - radius * cos(a), z + radius * sin(a), -cos(a), sin(a)))
    for i in range(13):
        a = i * pi / 24
        path.append((y + radius * sin(a), z + radius * cos(a), sin(a), cos(a)))
    path.append((y + radius, 0.158, 1.0, 0.0))
    r = min(r, t * 0.475, w * 0.47)
    rings = []
    norms = []
    for cy, cz, dy, dz in path:
        cross = []
        normals = []
        for i, j, u, v in corners(n):
            depth = offset - j * (t * 0.5 - r) - r * v
            cross.append(
                (x + i * (w * 0.5 - r) + u * r, cy + depth * dy, cz + depth * dz)
            )
            normals.append((u, -dy * v, -dz * v))
        rings.append(cross)
        norms.append(normals)
    b.stack(rings, mat, norms)


def vessel(b):
    # Segmented steel plinth and corner leveling feet.
    b.box((0, 0, 0.259), (4.591, 2.351, 0.404), "dark", 0.082, 0.022, n=6, roll=2)
    b.box((0, 0, 0.133), (4.654, 2.460, 0.089), "steel", 0.063, 0.014, n=5)
    b.box((0, 0, 0.428), (4.603, 2.410, 0.098), "black", 0.025, 0.009, n=4)
    for x in (-2.12, -0.969, 0.969, 2.12):
        for y in (-1.023, 1.023):
            b.cyl((x, y, 0.046), 0.091, 0.092, "rubber", n=16, b=0.012)
    for x in (-1.668, -0.539, 0.591, 1.717):
        b.panel((x, -1.190, 0.281), (1.095, 0.071, 0.282), "titan", 0.018, 0.006, n=3)
        b.panel((x, -1.227, 0.296), (0.699, 0.009, 0.061), "black", 0.016, 0.002)
        for k in range(-9, 10):
            b.panel((x + k * 0.034, -1.232, 0.295), (0.006, 0.006, 0.056), "steel")
    b.panel((-0.093, -1.216, 0.508), (3.977, 0.087, 0.174), "titan", 0.016, 0.008)
    b.panel((-0.093, -1.261, 0.518), (3.819, 0.012, 0.066), "black", 0.010, 0.004)
    b.panel((-0.093, -1.270, 0.509), (3.763, 0.008, 0.009), "brass", 0.002, n=1)
    # Jambs are nested curved profiles, layered seals and machined reveal strips.
    for sign in (-1, 1):
        with b.at((-0.065, 0, 0)):
            hood(b, sign * 1.963, 0.100, 0.103, "dark", offset=0.005)
            hood(b, sign * 1.914, 0.021, 0.063, "bronze", offset=0.006, n=1)
            hood(b, sign * 1.988, 0.020, 0.109, "chrome", offset=0.010, n=1)
            hood(b, sign * 2.013, 0.018, 0.104, "ink", offset=0.018, n=1)
        w = 0.304 if sign < 0 else 0.437
        x = -2.185 if sign < 0 else 2.118
        hood(b, x, w, 0.139, "titan", offset=0.016, r=0.023, n=3)
        hood(b, x + sign * (w * 0.5 - 0.014), 0.018, 0.106, "steel", offset=0.025, n=2)
        b.box((x, 0, 0.401), (w - 0.006, 2.474, 0.497), "titan", 0.028, 0.009, n=3)
        b.box((x, 0.947, 1.706), (w - 0.016, 0.353, 2.537), "steel", 0.032, 0.009, n=3)
        b.box((x, -0.967, 1.724), (w - 0.019, 0.364, 2.593), "dark", 0.025, 0.009, n=3)
        b.box((x, 0, 3.051), (w - 0.009, 1.748, 0.151), "dark", 0.031, 0.010)
        for y in (-0.731, 0.731):
            b.box((x, y, 1.733), (0.039, 0.042, 2.558), "alloy", 0.010, 0.003, n=2)
        for z in (0.234, 0.587, 2.383, 2.681):
            b.socket((x, -1.287, z), 0.014, rot=RX)
        b.panel((x, -1.291, 2.554), (w - 0.123, 0.010, 0.038), "ink", 0.008, n=2)
        b.panel((x, -1.297, 2.555), (w - 0.157, 0.005, 0.014), "warm", 0.005, n=2)
        for k in range(7):
            b.panel(
                (x, -1.289, 0.794 + k * 0.039),
                (w - 0.125, 0.008, 0.014),
                "dark",
                0.006,
                n=1,
            )
        b.box((x, 0.02, 0.547), (w - 0.010, 1.863, 0.193), "steel", 0.034, 0.009)
        # Door pulls stand clear of the active print envelope.
        x = sign * 1.747 - 0.065
        for z in (1.103, 1.628):
            b.cyl((x, -1.240, z), 0.046, 0.058, "dark", rot=RX, b=0.007)
        handle = arc((x, -1.266, 1.159), (0, 0, -0.056), (0, -0.056, 0), n=5)
        handle += arc((x, -1.266, 1.572), (0, -0.056, 0), (0, 0, 0.056), n=5)
        b.tube(handle, 0.022, "alloy", n=12)
        b.rod((x, -1.322, 1.212), (x, -1.322, 1.519), 0.025, "dark", lip=0.004)
    # Backplane and LED task lighting above the machine travel.
    b.panel((0, 1.188, 1.646), (4.191, 0.064, 2.597), "dark", 0.059, 0.011, n=4)
    b.panel((0, 1.148, 1.770), (3.706, 0.034, 2.181), "steel", 0.037, 0.005)
    for i in range(-16, 17):
        b.panel((i * 0.106, 1.128, 1.710), (0.015, 0.018, 2.078), "dark", 0.005, n=1)
    for z in (1.097, 1.857, 2.761):
        b.box((0, 1.103, z), (3.739, 0.060, 0.094), "dark", 0.018, 0.005)
        b.panel((0, 1.069, z), (3.633, 0.019, 0.016), "warm", 0.004, n=2)
    for y in (-0.751, 0.723):
        b.box((-0.073, y, 3.094), (3.830, 0.141, 0.096), "black", 0.015, 0.006, n=3)
        b.box((-0.073, y, 3.043), (3.655, 0.061, 0.018), "warm", 0.007, 0.003)
    rails(b)
    # Raised kinematic platen.
    b.box((0, 0, 0.541), (3.647, 1.845, 0.156), "black", 0.043, 0.006)
    b.box((0, 0, 0.625), (3.736, 1.909, 0.070), "titan", 0.042, 0.006)
    b.box((0, 0, 0.670), (3.672, 1.868, 0.037), "orange", 0.045, 0.006)
    b.box((0, 0, 0.697), (3.700, 1.889, 0.044), "dark", 0.035, 0.006)
    b.box((0, 0, 0.719), (3.661, 1.850, 0.012), "alloy", 0.035, 0.003)
    for i in range(25):
        for sign in (-1, 1):
            b.cyl((0.142 * (i - 12), 0.849 * sign, 0.725), 0.010, 0.001, "ink", n=8)
    for i in range(14):
        b.socket(((i - 6.5) * 0.258, -0.961, 0.623), 0.012, rot=RX, n=10)
    # Controls in the wide right jamb.
    b.panel((2.118, -1.291, 1.768), (0.373, 0.022, 0.789), "black", 0.025, 0.009, n=4)
    with b.at((2.118, -1.316, 1.871)):
        display_panel(b, 0.271, 0.452)
    for i, m in enumerate(("steel", "steel", "steel", "steel", "ready")):
        b.cyl(
            (2.009 + i * 0.054, -1.311, 1.499), 0.015, 0.017, m, n=12, b=0.002, rot=RX
        )
    with b.at((2.118, -1.294, 1.226)):
        push_stop(b, 0.065)
    b.panel((-2.184, -1.292, 2.043), (0.092, 0.014, 0.263), "dark", 0.017, 0.005)
    for i, m in enumerate(("gray", "gray", "ready")):
        b.panel(
            (-2.184, -1.301, 1.975 + i * 0.067), (0.063, 0.006, 0.040), m, 0.006, n=2
        )


def windows(b):
    hood(b, -0.065, 3.823, 0.014, "glass", offset=0.002, r=0.002, n=1)
    for s in (-1, 1):
        x = 2.277 * s
        b.box((x, 0, 1.783), (0.013, 1.617, 2.476), "glass", 0.004, 0.003, n=2)


def platen(b):
    # Inspection fixture, locating pins, ground reference plane and fastening grid.
    workbench(b, 3.876, 1.832, 0.761, bank=2)
    b.box((0, 0, 0.842), (3.806, 1.778, 0.162), "black", 0.048, 0.008, n=5)
    b.box((0, 0, 0.943), (3.838, 1.813, 0.058), "steel", 0.048, 0.008, n=6, roll=2)
    for s in (-1, 1):
        for i in range(-10, 11):
            x = i * 0.164
            for y in (0.779 * s, 0.849 * s):
                b.cyl((x, y, 0.9722), 0.013, 0.0011, "ink", n=10)
        for i in range(-4, 5):
            for x in (1.749 * s, 1.819 * s):
                b.cyl((x, 0.156 * i, 0.9722), 0.013, 0.0011, "ink", n=10)
        for q in (-1, 1):
            x, y = s * 1.791, q * 0.799
            b.lathe(
                (x, y, 0.972),
                [
                    (0, 0.071),
                    (0.006, 0.078),
                    (0.025, 0.075),
                    (0.031, 0.054),
                    (0.086, 0.052),
                    (0.092, 0.048),
                ],
                "alloy",
                n=20,
            )
            b.cyl((x, y, 1.065), 0.035, 0.004, "dark", n=16)
            b.cyl((x, y, 1.067), 0.022, 0.003, "ink", n=12)
            b.box(
                (s * 1.812, q * 0.817, 0.838),
                (0.202, 0.188, 0.169),
                "titan",
                0.018,
                0.006,
            )
            for z in (0.792, 0.886):
                b.socket((s * 1.813, q * 0.913, z), 0.015, rot=RX if q < 0 else RXN)
        for j in range(7):
            x = (j - 3) * 0.430
            b.socket((x, s * 0.904, 0.942), 0.010, rot=RX if s < 0 else RXN)
    b.panel((0, -0.897, 0.834), (0.506, 0.023, 0.091), "dark", 0.009, 0.003)
    b.panel((0, -0.911, 0.834), (0.419, 0.006, 0.008), "warm")
    b.panel((-0.745, -0.893, 0.854), (0.233, 0.012, 0.056), "titan", 0.009, 0.003)
    for i in range(16):
        b.panel(
            (-0.840 + i * 0.012, -0.900, 0.854),
            (0.007 if i % 3 else 0.004, 0.003, 0.036),
            "ink",
        )
    b.box((0, 0, 0.204), (2.447, 1.496, 0.059), "steel", 0.029, 0.007)
    for i in range(4):
        x = (i - 1.5) * 0.564
        b.box((x, -0.185, 0.378), (0.537, 0.916, 0.289), "gray", 0.020, 0.006)
        b.box((x, -0.185, 0.515), (0.549, 0.928, 0.045), "dark", 0.020, 0.006)
        pull(b, (x, -0.643, 0.379), 0.182)


def model_console(b):
    workbench(b, 1.973, 1.072, 0.935, bank=-1)
    with b.at((0, 0.280, 0)):
        console(b, "model")


def modeling(shop):
    shop.section("Model shop | cell bank")
    for i, x in enumerate(CELL_X):
        base = xf((x, CELL_Y, 0))
        shop.instance("Forming cell", base, vessel)
        shop.instance("Forming cell | glazing", base, windows)
        rig(shop, base, i)
    gallery(shop, -9.0, CELL_Y)
    shop.section("Model shop | inspection")
    shop.anchor("HeroModel", xf(MODEL), 3.40, 1.48)
    shop.anchor("ModelScreen", xf(SCREEN), 1.18, 0.66375)
    shop.anchor("Maker", xf(MAKER))
    shop.anchor("Inspector", xf(INSPECTOR))
    shop.instance("Inspection plate", xf((*MODEL[:2], 0)), platen)
    shop.instance("Measurement console", xf((SCREEN[0], MODEL[1], 0)), model_console)
    shop.section("Model shop | equipment")
    for x, y, a in (
        (-27.04, -17.381, 8),
        (-21.66, -17.130, -9),
        (-10.37, -18.919, 18),
        (-6.18, -16.667, -4),
    ):
        shop.instance("Tool trolley", xf((x, y, 0), rz(a)), cart)
    for x in (-28.493, -5.24):
        shop.instance("Library | steel", xf((x, -13.941, 0)), storage)
        shop.instance(
            "Cell planting",
            xf((x - 0.439, -13.97, 2.0535), rz(x * 2), 0.824),
            lambda b: foliage(b, 12, "pots"),
        )
    for i, x in enumerate((-27.827, -4.448)):
        shop.instance(
            "Rubber tree",
            xf((x, -15.529, 0), rz(i * 61), 1.596),
            lambda b: foliage(b, 31, "pots"),
        )
