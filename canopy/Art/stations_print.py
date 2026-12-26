"""Large-format proofing, print finishing, storage and gallery rail system."""

from math import asin, cos, pi
from random import Random

from stations_kit import RX, RXN, RY, RYN, rz, xf
from stations_home import foliage
import stations_press as press
from stations_fixtures import (
    INK_COLORS,
    display_panel,
    push_stop,
    console,
    workbench,
    print_stack,
    cart,
    storage,
    pedestal,
)

PLOT_X = 22.90
PLOT_Y = -15.75
# The outfeed surface is tangent to the metering drum at the print line.
# Its top edge is the origin of the native sheet's travel down the platen.
SLOPE = asin(0.40)
SLOT = (PLOT_X, PLOT_Y - 0.85, 1.58)
PAGE = (PLOT_X, SLOT[1] - 1.5 * cos(SLOPE), SLOT[2] - 1.5 * 0.4)
PAGE_TILT = -pi / 2 + SLOPE
DRUM = (PLOT_X, SLOT[1] + 0.4 * 0.105, SLOT[2] - cos(SLOPE) * 0.105)
PRESSURE = (PLOT_X, DRUM[1], DRUM[2] + 0.105 + 0.032 + 0.0016)
PREPRESS = (10.56, -19.55, 0.955)
SCREEN = (12.15, -19.20, 1.37)
SCANNER = (22.9, -16.52, 1.82)
DELIVERY = (17.20, -19.35, 0.907)
PRINTER = (10.56, -18.70, 0)
GALLERY_X = (9.50, 13.00, 16.50)


def plotter(b):
    press.plotter_finish(b)
    # Aluminum platen, lower ink cabinets and cantilevered roller housing.
    b.box((0, 0.149, 0.124), (5.406, 1.304, 0.113), "dark", 0.108, 0.019, n=5)
    b.box((0, 0.122, 0.643), (5.114, 1.157, 1.021), "steel", 0.078, 0.020, n=4)
    for x in (-2.364, 2.364):
        for y in (-0.394, 0.619):
            b.cyl((x, y, 0.046), 0.094, 0.092, "rubber", n=16, b=0.012)
        b.box((x, 0.063, 0.804), (0.471, 1.426, 1.376), "titan", 0.065, 0.017, n=5)
        b.box((x, -0.691, 0.754), (0.437, 0.109, 1.059), "dark", 0.028, 0.011)
        b.panel((x, -0.745, 0.742), (0.389, 0.042, 0.967), "alloy", 0.024, 0.007)
        for k in range(7):
            b.panel(
                (x, -0.767, 0.427 + 0.034 * k),
                (0.273, 0.009, 0.012),
                "dark",
                0.005,
                n=1,
            )
    for k in range(8):
        x = (k - 3.5) * 0.505
        b.panel((x, -0.466, 0.692), (0.475, 0.062, 0.826), "black", 0.022, 0.006)
        b.panel((x, -0.505, 0.666), (0.413, 0.033, 0.703), "gray", 0.021, 0.009)
        b.panel(
            (x, -0.529, 0.843), (0.091, 0.018, 0.141), INK_COLORS[k % 7], 0.007, 0.003
        )
        b.panel((x, -0.527, 0.506), (0.274, 0.014, 0.026), "dark", 0.008, n=2)
    b.box((0, 0.074, 1.312), (5.343, 1.156, 0.305), "dark", 0.091, 0.028, n=5, roll=2)
    b.box((0, 0.064, 1.963), (4.793, 1.007, 0.782), "black", 0.058, 0.019, n=4)
    b.box((0, -0.268, 1.706), (4.526, 0.481, 0.582), "dark", 0.043, 0.010, n=3)
    b.box((0, -0.386, 2.204), (4.602, 0.784, 0.396), "steel", 0.046, 0.012, n=3)
    # Profiled hood and shoulder shells, rounded perpendicular to the paper feed.
    b.box(
        (0, 0.097, 2.230),
        (0.504, 1.557, 4.78),
        "steel",
        0.214,
        0.018,
        rot=RY,
        n=8,
        roll=2,
    )
    b.box(
        (0, -0.086, 2.278),
        (0.461, 1.433, 4.74),
        "dark",
        0.163,
        0.015,
        rot=RY,
        n=7,
        roll=2,
    )
    b.box((0, 0.166, 2.498), (4.53, 0.511, 0.047), "titan", 0.051, 0.012, n=5, roll=2)
    for sign in (-1, 1):
        x = sign * 2.445
        b.box(
            (x, 0, 1.862),
            (1.282, 1.787, 0.554),
            "titan",
            0.301,
            0.034,
            rot=RY,
            n=8,
            roll=3,
        )
        b.box(
            (x + sign * 0.262, 0.021, 1.871),
            (1.183, 1.678, 0.073),
            "steel",
            0.248,
            0.021,
            rot=RY,
            n=6,
        )
        b.box(
            (sign * 2.172, 0, 1.851),
            (1.225, 1.744, 0.044),
            "black",
            0.266,
            0.010,
            rot=RY,
            n=6,
        )
        b.panel((x, -0.895, 1.550), (0.526, 0.014, 0.023), "ink", 0.004)
        for y in (-0.581, 0.581):
            for z in (1.486, 2.139):
                b.socket((x + sign * 0.303, y, z), 0.018, rot=RY if sign > 0 else RYN)
        b.box(
            (x + sign * 0.300, -0.006, 1.819), (0.009, 0.557, 0.128), "dark", 0.004, n=1
        )
        for j in range(13):
            b.box(
                (x + sign * 0.307, -0.246 + j * 0.04, 1.818),
                (0.007, 0.018, 0.106),
                "steel",
                0.003,
                n=1,
            )
    # Gate gap keeps the moving carriage visible in elevation.
    b.panel((0, -0.803, 2.187), (4.355, 0.022, 0.111), "black", 0.014, 0.004)
    b.panel((0, -0.817, 2.158), (4.144, 0.012, 0.008), "warm")
    b.panel((0, -0.518, 1.894), (4.395, 0.031, 0.306), "ink", 0.026, 0.006)
    for i in range(-23, 24):
        b.panel((i * 0.089, -0.535, 1.823), (0.007, 0.007, 0.264), "dark")
    for y, z, r, m in (
        (-0.611, 1.945, 0.031, "alloy"),
        (-0.611, 1.796, 0.023, "chrome"),
        (-0.602, 1.395, 0.081, "dark"),
        (-0.812, 1.307, 0.048, "steel"),
    ):
        b.cyl((0, y, z), r, 4.471, m, rot=RY, n=24, b=0.005)
        for s in (-1, 1):
            b.cyl((s * 2.088, y, z), r * 1.17, 0.169, "black", rot=RY, n=18, b=0.008)
            b.cyl((s * 2.037, y, z), r * 1.20, 0.017, "titan", rot=RY, n=16, b=0.003)
    for i in range(-9, 10):
        b.box(
            (i * 0.216, -0.636, 1.638),
            (0.053, 0.270, 0.048),
            "steel",
            0.014,
            0.006,
            n=2,
        )
        for side in (-1, 1):
            b.box(
                (i * 0.216 + side * 0.045, -0.763, 1.626),
                (0.013, 0.113, 0.034),
                "dark",
                0.005,
                0.002,
                n=2,
            )
        b.box((i * 0.216, -0.738, 1.64), (0.093, 0.028, 0.025), "dark", 0.005, n=2)
    # Gallery-width top control on near shoulder and status beacon.
    with b.at((-2.45, -0.900, 1.917), (-0.10, 0, 0)):
        b.panel((0, 0.028, 0), (0.386, 0.076, 0.412), "black", 0.036, 0.010, n=5)
        with b.at((0, -0.009, 0)):
            display_panel(b, 0.299, 0.307, style=1)
    with b.at((-2.449, -0.904, 1.656)):
        push_stop(b, 0.047)
    with b.at((-2.486, -0.394, 2.501)):
        b.cyl((0, 0, 0.025), 0.067, 0.054, "dark", n=20, b=0.009)
        for i, col in enumerate(("ready", "dark", "ready", "black")):
            b.cyl((0, 0, 0.072 + 0.032 * i), 0.049, 0.030, col, n=20, b=0.003)
    for i, col in enumerate(INK_COLORS):
        x = 2.297 + i * 0.048
        b.panel((x, -0.899, 1.892), (0.033, 0.011, 0.182), "black", 0.008, n=2)
        b.panel((x, -0.906, 1.884), (0.023, 0.007, 0.123), col, 0.005, n=2)
    b.panel((2.439, -0.899, 1.762), (0.329, 0.009, 0.018), "steel", 0.004, n=2)


def scan_head(b):
    press.carriage_detail(b)
    press.print_shoe(b, SLOPE)
    # Child mesh is authored relative to its live animation pivot.
    # Keep the front face fixed but set the back of the carriage ahead of the
    # guide shafts, and the shoe ahead of the pinch roller supports.
    b.box((0, 0.0055, 0.038), (0.289, 0.237, 0.240), "black", 0.025, 0.009, n=4)
    b.panel((0, -0.119, 0.046), (0.245, 0.039, 0.191), "titan", 0.021, 0.008, n=4)
    b.box((0, -0.059, -0.067), (0.261, 0.145, 0.087), "dark", 0.016, 0.005)
    b.panel((0, -0.140, 0.047), (0.163, 0.005, 0.033), "ink", 0.006)
    b.panel((0, -0.144, 0.049), (0.125, 0.003, 0.009), "ice")
    b.box((0, -0.118, -0.111), (0.216, 0.027, 0.009), "ice", 0.003, 0.002)
    for s in (-1, 1):
        b.socket((s * 0.092, -0.138, 0.108), 0.009, rot=RX, n=10)


def feed_tray(b):
    """Origin at paper center. Clear area is four by three metres."""
    press.guide(b)
    # The unoccupied bed must be visibly different from paper. Start the
    # support below the tangent so the drum does not rotate through it.
    b.panel((0, 0.021, -0.075), (4.137, 0.034, 2.976), "dark", 0.009, 0.003, n=2)
    b.panel((0, 0.056, -0.096), (4.194, 0.031, 2.968), "black", 0.012, 0.004)
    press.platen(b)
    for sign in (-1, 1):
        x = sign * 2.083
        b.box((x, 0.001, 0), (0.057, 0.104, 3.140), "alloy", 0.015, 0.007, n=3)
        b.box(
            (x + sign * 0.027, 0.018, 0),
            (0.026, 0.085, 3.130),
            "dark",
            0.010,
            0.004,
            n=2,
        )
        for i in range(-4, 5):
            b.socket((x, -0.052, i * 0.338), 0.008, rot=RX, n=10)
        for k in range(6):
            b.panel(
                (sign * 2.034, -0.0002, -1.318 + k * 0.031),
                (0.020, 0.006, 0.026),
                INK_COLORS[k],
                0.001,
                n=1,
            )
    b.box((0, 0.042, -1.550), (4.253, 0.102, 0.081), "alloy", 0.016, 0.008, n=4)
    b.box((0, 0.004, -1.523), (4.124, 0.037, 0.017), "steel", 0.009, 0.003)
    for i in range(4):
        b.box(
            (0, 0.085, -1.331 + i * 0.831),
            (4.177, 0.066, 0.048),
            "steel",
            0.007,
            0.003,
            n=2,
        )


def catcher(b):
    for sign in (-1, 1):
        x = sign * 2.067
        for d in (0.419, 2.597):
            y = -0.850 - d
            z = 1.58 - d * 0.43643578 - 0.042
            b.cyl((x, y, z * 0.5 + 0.021), 0.030, z - 0.035, "alloy", n=14, b=0.006)
            b.cyl((x, y, 0.065), 0.034, 0.046, "black", n=12, b=0.004)
            b.cyl((x, y, 0.035), 0.019, 0.051, "chrome", n=12)
            b.cyl((x, y, 0.014), 0.049, 0.028, "rubber", n=14, b=0.005)
        b.beam(
            (x, -1.267, 0.186),
            (x, -3.447, 0.186),
            0.036,
            0.065,
            "steel",
            r=0.009,
            bv=0.004,
        )
        b.beam(
            (x, -1.267, 0.294),
            (x, -2.636, 0.722),
            0.032,
            0.041,
            "dark",
            r=0.007,
            bv=0.004,
        )


def wall(b):
    press.illuminated_wall(b)
    # Timber edge frames a textile rail wall behind three independent print mounts.
    b.panel((0, 0, 1.714), (11.090, 0.211, 3.376), "walnut", 0.021, 0.009)
    b.panel((0, -0.116, 1.713), (10.926, 0.053, 3.246), "linen", 0.017, 0.006)
    for s in (-1, 1):
        for x in (s * 5.464, s * 1.751):
            b.box((x, -0.145, 1.689), (0.029, 0.008, 3.249), "honey", 0.003, n=1)
        b.box(
            (s * 5.558, -0.033, 1.697), (0.148, 0.285, 3.394), "oak", 0.013, 0.003, n=2
        )
        b.box(
            (s * 5.472, -0.017, 0.156),
            (0.209, 0.347, 0.312),
            "bronze",
            0.019,
            0.005,
            n=3,
        )
    b.box((0, -0.018, 3.447), (11.419, 0.350, 0.151), "oak", 0.016, 0.005)
    b.box((0, -0.146, 3.356), (11.133, 0.096, 0.055), "bronze", 0.009, 0.003)
    b.box((0, -0.148, 0.156), (11.092, 0.039, 0.249), "honey", 0.008, 0.003)
    b.rod(
        (-5.392, -0.222, 3.188), (5.392, -0.222, 3.188), 0.017, "dark", n=12, lip=0.003
    )
    for i in range(-5, 6):
        x = i * 1.024
        b.cyl((x, -0.164, 3.188), 0.034, 0.046, "steel", rot=RX, n=12, b=0.005)
        b.cyl((x, -0.207, 3.188), 0.014, 0.077, "bronze", rot=RX, n=10)


def mounted_print(b):
    press.mount_details(b)
    # Actual printed media is inserted at local y=0 after assembly.
    b.panel((0, 0.042, 0), (3.076, 0.063, 1.778), "bronze", 0.008, 0.004)
    b.panel((0, 0.014, 0), (3.053, 0.019, 1.754), "oak", 0.005, 0.002)
    b.panel((0, 0.006, 0), (3.030, 0.006, 1.735), "sheet", 0.003, 0.001, n=2)
    for s in (-1, 1):
        x = s * 1.263
        b.rod((x, 0.056, 0.869), (x, 0.042, 1.236), 0.0035, "steel", n=7)
        b.panel((x, -0.005, 0.902), (0.079, 0.029, 0.074), "dark", 0.006, 0.002)
        b.socket((x, -0.020, 0.911), 0.009, rot=RX, n=10)
        b.cyl((x, 0.006, 0.875), 0.014, 0.103, "alloy", rot=RY, n=12, b=0.003)
        b.cyl((x, 0.028, 1.238), 0.035, 0.051, "bronze", rot=RY, n=12, b=0.003)
    b.panel((0, 0.066, -0.953), (0.486, 0.018, 0.064), "titan", 0.004, 0.002)
    for i in range(2):
        b.panel(
            (-0.047 * i, 0.053, -0.942 - i * 0.020),
            (0.339 - i * 0.094, 0.005, 0.006),
            "black",
        )
    for s in (-1, 1):
        x = 0.899 * s
        b.cyl((x, 0.061, 1.124), 0.047, 0.048, "bronze", rot=RX, n=14, b=0.006)
        b.tube(bezier_lamp(x), 0.012, "alloy", n=10)
    with b.at((0, -0.272, 1.104), (0.23, 0, 0)):
        b.box((0, 0, 0), (2.184, 0.105, 0.067), "bronze", 0.024, 0.012, n=4)
        b.box((0, 0, -0.036), (2.082, 0.064, 0.016), "warm", 0.006, 0.003, n=2)
        for s in (-1, 1):
            b.box((s * 1.057, 0, 0), (0.016, 0.109, 0.072), "brass", 0.006, 0.003)


def bezier_lamp(x):
    return [
        (x, 0.054, 1.124),
        (x, -0.043, 1.124),
        (x, -0.182, 1.162),
        (x, -0.241, 1.145),
        (x, -0.269, 1.121),
    ]


def swatches(b, *, count=12):
    cols = (
        "yellow",
        "orange",
        "red",
        "pink",
        "violet",
        "ocean",
        "blue",
        "teal",
        "moss",
        "walnut",
        "gray",
        "ink",
    )
    for i, c in enumerate(cols[:count]):
        with b.at((0, 0, i * 0.00145), rz(8.7 * i)):
            b.box((0, 0.132, 0.0007), (0.054, 0.285, 0.0014), "sheet", 0.004, n=1)
            for k in range(4):
                b.box(
                    (0, 0.092 + 0.049 * k, 0.00145),
                    (0.047, 0.046, 0.00025),
                    press.tint(press.PROCESS[i], 3 - k),
                )
    b.cyl((0, 0, 0.012), 0.009, 0.022, "steel", n=12, b=0.002)


def colorbar(b, w, d):
    b.box((0, 0, 0.001), (w, d, 0.002), "sheet", 0.002, n=1)
    for i, c in enumerate(
        (
            "red",
            "pink",
            "blue",
            "ocean",
            "teal",
            "moss",
            "yellow",
            "orange",
            "gray",
            "ink",
        )
    ):
        x = (i - 4.5) * (w * 0.094)
        for j in range(4):
            y = (j - 1.5) * (d * 0.228)
            b.box(
                (x, y, 0.00225),
                (w * 0.088, d * 0.208, 0.0005),
                press.tint(press.PROCESS[i], 3 - j),
            )


def station(b):
    press.preview_desk(b)
    workbench(b, 3.653, 1.088, 0.935, finish="honey", bank=2)
    with b.at((0.85, 0.350, 0)):
        console(b, "print")
    print_stack(b, -0.74, 0, 0.935, 0.604, 0.431, 0.019)
    with b.at((-1.325, -0.282, 0.935), rz(-24)):
        swatches(b)
    with b.at((-0.707, -0.341, 0.935)):
        colorbar(b, 0.628, 0.134)
    with b.at((-0.307, 0.008, 0.935), pi / 2):
        colorbar(b, 0.421, 0.124)
    for i in range(3):
        print_stack(b, -1.412, 0.224, 0.935 + 0.032 * i, 0.359, 0.244, 0.032)
    b.box((-1.41, 0.224, 1.032), (0.315, 0.199, 0.002), "ocean")
    for i, col in enumerate(("yellow", "orange", "pink", "blue")):
        b.box((-1.521 + i * 0.071, 0.223, 1.0335), (0.056, 0.136, 0.001), col)
    b.box((0, 0.136, 0.155), (1.835, 0.594, 0.031), "steel", 0.013, 0.004)
    for i in range(4):
        b.box(
            (-0.655 + i * 0.436, 0.128, 0.369),
            (0.398, 0.527, 0.397),
            "kraft",
            0.009,
            0.003,
            n=2,
        )
        b.box(
            (-0.655 + i * 0.436, 0.128, 0.559),
            (0.403, 0.542, 0.036),
            "linen",
            0.008,
            0.003,
            n=2,
        )


def trim_bench(b):
    workbench(b, 2.411, 0.952, 0.874)
    b.box((0, 0, 0.885), (2.158, 0.851, 0.022), "black", 0.024, 0.005)
    b.box((0, -0.011, 0.900), (1.946, 0.764, 0.008), "slate", 0.009, n=2)
    for k in range(-18, 19):
        b.box((k * 0.051, -0.011, 0.9043), (0.0017, 0.728, 0.0006), "gray")
    for k in range(-6, 7):
        b.box((0, -0.011 + k * 0.054, 0.9046), (1.909, 0.0017, 0.0006), "gray")
    for s in (-1, 1):
        b.box((s * 1.047, 0.124, 0.944), (0.111, 0.223, 0.126), "dark", 0.014, 0.005)
    b.rod((-1.079, 0.121, 0.995), (1.079, 0.121, 0.995), 0.018, "chrome", n=16)
    b.box((0, 0.163, 0.962), (2.107, 0.023, 0.043), "yellow", 0.009, 0.003)
    b.box((0, 0.071, 0.941), (2.064, 0.044, 0.063), "alloy", 0.009, 0.003)
    b.box((-0.552, 0.086, 0.995), (0.144, 0.146, 0.126), "orange", 0.019, 0.006)
    b.box((-0.552, 0.074, 1.045), (0.125, 0.124, 0.047), "black", 0.019, 0.006)
    print_stack(b, 0.263, -0.102, 0.905, 0.827, 0.481, 0.024)


def test_bench(b):
    press.rack_labels(b)
    workbench(b, 2.497, 0.954, 0.874, bank=-1)
    for i, h in enumerate((0.192, 0.076, 0.124)):
        x = (i - 1) * 0.719
        print_stack(b, x, 0, 0.874, 0.604, 0.436, h)
        with b.at((x, 0, 0.874 + h), rz(i - 1)):
            colorbar(b, 0.559, 0.376)
    for y in (-0.322, 0.322):
        b.rod((-0.997, y, 0.182), (0.997, y, 0.182), 0.016, "alloy")
    b.box((0.261, 0, 0.197), (1.632, 0.784, 0.034), "steel", 0.019, 0.004)
    for i in range(3):
        b.box(
            (-0.227 + i * 0.481, 0, 0.356),
            (0.453, 0.676, 0.284),
            "kraft",
            0.009,
            0.003,
            n=2,
        )
        b.box(
            (-0.227 + i * 0.481, 0, 0.486),
            (0.463, 0.694, 0.029),
            "linen",
            0.009,
            0.003,
            n=2,
        )


def compact_press(b):
    workbench(b, 2.053, 1.052, 0.734, bank=2)
    b.box((0, 0.062, 0.829), (1.794, 0.803, 0.184), "steel", 0.047, 0.015, n=4)
    for x in (-0.708, 0.708):
        b.box((x, 0.039, 1.045), (0.393, 0.808, 0.468), "titan", 0.065, 0.017, n=4)
    b.box((0, 0.071, 1.226), (1.792, 0.786, 0.184), "titan", 0.049, 0.011, n=4)
    b.box((0, 0.101, 1.341), (1.573, 0.631, 0.067), "dark", 0.059, 0.010, n=4)
    b.box((0, 0.203, 1.402), (1.316, 0.371, 0.095), "alloy", 0.024, 0.007)
    b.panel((0, -0.238, 1.039), (1.043, 0.184, 0.236), "black", 0.024, 0.011)
    b.cyl((0, -0.331, 1.065), 0.035, 1.043, "chrome", rot=RY, n=16, b=0.004)
    b.box((0, -0.346, 0.928), (1.041, 0.461, 0.031), "dark", 0.017, 0.006)
    print_stack(b, 0, -0.369, 0.943, 0.711, 0.392, 0.052)
    with b.at((0.703, -0.397, 1.137), (-0.116, 0, 0)):
        display_panel(b, 0.248, 0.199, style=1)
    for k in range(7):
        x = -0.862 + k * 0.051
        b.panel((x, -0.374, 1.059), (0.038, 0.021, 0.113), "black", 0.008, n=2)
        b.panel((x, -0.387, 1.046), (0.029, 0.006, 0.064), INK_COLORS[k], 0.006, n=2)


def color_station(b):
    press.ink_bank(b)
    with b.at((0, 0, 0.063)):
        pedestal(b, 1.777, 0.694, 0.946, 6, face="titan")
    for s in (-1, 1):
        for t in (-1, 1):
            b.cyl((s * 0.781, t * 0.286, 0.032), 0.046, 0.064, "dark", n=12, b=0.005)
        b.box((s * 0.867, 0, 1.621), (0.051, 0.694, 1.235), "steel", 0.012, 0.003)
    b.panel((0, 0.313, 1.626), (1.709, 0.069, 1.239), "dark", 0.036, 0.010)
    for z in (1.027, 1.551, 2.231):
        b.box((0, 0, z), (1.809, 0.724, 0.045), "titan", 0.019, 0.005)
    b.box((0, -0.232, 2.209), (1.609, 0.056, 0.017), "warm", 0.006, 0.002)
    for i, c in enumerate(("black", "gray", "yellow", "pink", "ocean", "blue", "ink")):
        x = (i - 3) * 0.233
        b.box((x, -0.022, 1.831), (0.212, 0.403, 0.496), c, 0.044, 0.012, n=4)
        b.box((x, -0.158, 2.085), (0.111, 0.084, 0.032), "dark", 0.011, 0.003, n=2)
        b.panel((x, -0.224, 1.967), (0.146, 0.016, 0.136), "ivory", 0.004, n=1)
        for k in range(3):
            b.panel(
                (x, -0.233, 1.999 - k * 0.028),
                (0.10 - 0.018 * k, 0.004, 0.009),
                "black",
            )
        b.cyl((x, -0.065, 1.239), 0.086, 0.373, "black", n=16, b=0.008)
        b.cyl((x, -0.065, 1.269), 0.087, 0.171, c if i % 2 else "alloy", n=16, b=0.004)
        b.cyl((x, -0.065, 1.463), 0.049, 0.077, "steel", n=12, b=0.005)
    for z in (1.186, 1.765):
        b.rod((-0.878, -0.288, z), (0.878, -0.288, z), 0.015, "chrome", n=14)


def rolls(b, *, cut_stock=False):
    b.box((0, 0, 0.146), (1.335, 0.662, 0.069), "alloy", 0.041, 0.010, n=4)
    for s in (-1, 1):
        for q in (-1, 1):
            x = s * 0.631
            y = q * 0.284
            b.cyl((x, y, 0.345), 0.017, 0.641, "chrome", n=12, b=0.005)
            b.cyl((x, y, 0.017), 0.029, 0.034, "rubber", n=12, b=0.005)
        for z in (0.627, 0.276):
            b.rod((-0.648, s * 0.285, z), (0.648, s * 0.285, z), 0.017, "alloy", n=12)
            b.rod((s * 0.634, -0.294, z), (s * 0.634, 0.294, z), 0.017, "alloy", n=12)
    rand = Random(506 if cut_stock else 81)
    for k in range(2):
        for i in range(5):
            x = (i - 2) * 0.239
            if cut_stock and (i, k) in {(2, 0), (4, 1)}:
                continue
            h = rand.uniform(0.756, 1.271) + 0.387 * k
            if cut_stock:
                h = 0.60 + 0.22 * k + rand.uniform(0.03, 0.44)
            r = rand.uniform(0.067, 0.115)
            with b.at((x, (k - 0.5) * 0.251, 0.181)):
                b.lathe(
                    (0, 0, 0),
                    [
                        (0, r - 0.004),
                        (0.006, r),
                        (h - 0.005, r),
                        (h, r - 0.004),
                        (h, 0.048),
                        (h - 0.004, 0.046),
                    ],
                    "kraft"
                    if cut_stock and i == 1
                    else ("ivory" if i % 3 else "sheet"),
                    n=20,
                    caps=False,
                )
                b.lathe(
                    (0, 0, 0),
                    [(h, 0.047), (h + 0.001, 0.039), (h - 0.116, 0.039)],
                    "kraft",
                    n=16,
                    caps=False,
                    smooth=False,
                )
                b.cyl((0, 0, h - 0.119), 0.041, 0.007, "earth", n=16)
                b.cyl(
                    (0, 0, 0.512),
                    r + 0.002,
                    0.011,
                    press.PROCESS[(3 * i + k) % 11],
                    n=20,
                )
                b.cyl((0, 0, 0.553), r + 0.0015, 0.044, "kraft", n=20)


def moving(shop, anchor, name, factory, local):
    obj = shop.instance(name, local, factory)
    obj.parent = anchor
    obj.matrix_parent_inverse.identity()
    obj.matrix_basis = local


def printworks(shop):
    press.inks(shop)
    shop.section("Print shop | gallery")
    shop.instance("Gallery wall", xf((13.0, -13.42, 0)), wall)
    for i, x in enumerate(GALLERY_X):
        m = xf((x, -13.675, 1.95))
        shop.instance("Gallery | art mount", m, mounted_print)
        shop.anchor(f"Gallery_{i:02}", m, 2.96, 1.665)
    shop.instance("Print trimmer", xf((9.5, -14.306, 0)), trim_bench)
    shop.instance("Proofing bench", xf((13.0, -14.33, 0)), test_bench)
    shop.instance("Compact press", xf((6.378, -18.988, 0), rz(-9)), compact_press)
    shop.instance("Fine art paper stock", xf((16.5, -14.33, 0)), press.alternate_bench)
    press.mats(shop)
    shop.instance("Ink station", xf((6.132, -14.175, 0)), color_station)
    shop.instance(
        "Petite fig",
        xf((5.514, -14.185, 2.254), rz(121), 0.665),
        lambda b: foliage(b, 12, "pots"),
    )
    shop.section("Print shop | large format")
    frame = xf((PLOT_X, PLOT_Y, 0))
    shop.instance("Giclee press", frame, plotter)
    shop.instance("Outfeed table | legs", frame, catcher)
    page = xf(PAGE, (PAGE_TILT, 0, 0))
    shop.instance("Outfeed table | media", page, feed_tray)
    shop.anchor("PlotterPage", page, 4.0, 3.0)
    roller = shop.anchor("FeedRoller", xf(DRUM), 0.21, 0.21, move="feed_roller")
    moving(shop, roller, "Metering drum", press.metering_drum, xf())
    pinch = shop.anchor(
        "PinchRoller", xf(PRESSURE), 0.064, 0.064, move="pressure_roller"
    )
    moving(shop, pinch, "Pressure wheels", press.pressure_wheels, xf())
    scanner = shop.anchor("Scanner", xf(SCANNER), move="scanner")
    moving(shop, scanner, "Scan carriage", scan_head, xf())
    shop.section("Print shop | finishing")
    shop.instance(
        "Short paper stock",
        xf((8.84, -18.18, 0), rz(-14), 0.88),
        lambda b: rolls(b, cut_stock=True),
    )
    shop.instance("Prepress | desk", xf((11.30, -19.55, 0)), station)
    shop.anchor("PrintScreen", xf(SCREEN), 1.18, 0.66375)
    shop.anchor("DesignPage", xf(PREPRESS, RXN), 0.594, 0.420)
    shop.anchor("Printer", xf(PRINTER))
    delivery = shop.anchor("Delivery", xf(DELIVERY), 1.24, 0.78, move="delivery")
    moving(
        shop,
        delivery,
        "Outbox carriage",
        delivery_cart,
        xf((0, 0, -DELIVERY[2])),
    )
    for x, y, a in ((19.048, -15.977, 13), (26.461, -17.507, -22), (6.730, -16.153, 8)):
        shop.instance("Roll paper rack", xf((x, y, 0), rz(a)), rolls)
    shop.instance("Library | steel", xf((27.793, -14.291, 0)), storage)
    shop.instance("Tool trolley", xf((27.855, -19.314, 0), rz(-12)), cart)
    for i, (x, y) in enumerate(
        ((4.437, -14.526), (28.445, -15.706), (18.976, -14.153))
    ):
        shop.instance(
            "Rubber tree",
            xf((x, y, 0), rz(i * 63), 1.459),
            lambda b: foliage(b, 31, "pots"),
        )


def delivery_cart(b):
    cart(b, delivery=True)
    press.edition(b)
