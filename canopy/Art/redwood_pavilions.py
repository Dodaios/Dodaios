"""Small independent garden structures across the creek."""

from math import pi
from redwood_land import WALK
from stations_kit import xf
from redwood_detail import bench

LODGES = ((-61.0, 10.5, pi * 0.5), (59.0, -8.5, -pi * 0.5), (-18.0, 49.0, 0.0))


def base(b, w, d, deck=True):
    b.box((0, 0, -0.139), (w + 0.60, d + 0.81, 0.249), "slate", 0.226, 0.016, n=4)
    if deck:
        boards = round(d / 0.228)
        for i in range(boards + 1):
            b.box(
                (0, -d * 0.5 + i * d / boards, -0.046),
                (w + 0.637, d / boards - 0.008, 0.092),
                "wood" if i % 4 else "beam",
                0.006,
                0.003,
                n=1,
            )
    else:
        b.box((0, 0, -0.056), (w + 0.676, d + 0.815, 0.112), "chalk", 0.133, 0.012, n=4)
    # A seven-millimetre sill separates the terrace and path surfaces.
    b.box(
        (0, -d * 0.5 - 0.271, -0.0735),
        (w + 0.578, 0.358, 0.161),
        "dune",
        0.018,
        0.006,
        n=2,
    )


def sheltered(b):
    w, d = 11.4, 7.40
    base(b, w, d)
    for x in (-5.346, 0, 5.346):
        for y in (-3.286, 3.286):
            b.box((x, y, 0.141), (0.364, 0.404, 0.282), "bronze", 0.016, 0.005, n=2)
            b.box((x, y, 1.8), (0.254, 0.327, 3.523), "wood", 0.018, 0.007, n=2)
            b.box((x, y, 3.408), (0.310, 0.357, 0.141), "gold", 0.014, 0.005, n=2)
        b.box((x, 0, 3.611), (0.259, 8.676, 0.404), "beam", 0.013, 0.005, n=2)
    for y in (-3.29, 3.29):
        b.box((0, y, 3.427), (12.611, 0.353, 0.408), "wood", 0.018, 0.006, n=2)
    for k in range(28):
        x = (k - 13.5) * 0.443
        b.box((x, 0, 3.877), (0.116, 8.662, 0.225), "beam", 0.009, 0.003, n=1)
    b.box((0, 0, 4.0), (12.591, 8.753, 0.041), "glass", 0.009, n=1)
    for y in (-4.375, 4.375):
        b.box((0, y, 4.02), (12.716, 0.072, 0.117), "bronze", 0.008, n=1)
    for i in range(28):
        y = (i - 13.5) * 0.226
        b.box((-5.347, y, 1.768), (0.103, 0.116, 3.221), "heart", 0.009, n=1, rot=0.413)
    for x in (-2.67, 2.67):
        for y in (-1.291, 1.291):
            with b.at((x, y, 0)):
                bench(b)
        for y in (-0.351, 0.351):
            b.box((x, y, 0.418), (0.216, 0.135, 0.82), "bronze", 0.028, 0.009, n=2)
        b.box((x, 0, 0.828), (3.511, 1.334, 0.096), "beam", 0.165, 0.019, n=3)
        b.cyl((x, 0, 2.897), 0.012, 1.71, "bronze", n=8)
        b.lathe(
            (x, 0, 2.069),
            [(0, 0.27), (0.051, 0.28), (0.134, 0.213), (0.207, 0.053)],
            "gold",
            n=20,
        )
        b.cyl((x, 0, 2.042), 0.217, 0.041, "glow", n=16)


def entry(b, y=-3.502):
    for side in (-1, 1):
        x = side * 0.676
        b.panel((x, y, 1.42), (1.344, 0.068, 2.84), "bronze", 0.044, 0.009, n=3)
        b.panel((x, y - 0.003, 1.44), (1.197, 0.079, 2.651), "glass", 0.038, n=3)
        # Exposed timber door leaves.
        b.panel((x, y - 0.047, 1.455), (1.193, 0.014, 2.635), "wood", 0.015, n=2)
        for i in range(6):
            b.panel(
                (x - 0.501 + i * 0.20, y - 0.056, 1.464), (0.012, 0.008, 2.598), "heart"
            )
        b.rod(
            (side * 0.144, y - 0.138, 1.118),
            (side * 0.144, y - 0.138, 1.781),
            0.024,
            "gold",
            n=10,
        )
        for z in (1.162, 1.741):
            b.rod(
                (side * 0.144, y - 0.137, z),
                (side * 0.144, y - 0.041, z),
                0.015,
                "gold",
                n=8,
            )


def lodge(b):
    w, d = 12.8, 7.0
    base(b, w, d, False)
    b.panel((0, 3.44, 1.777), (12.778, 0.146, 3.554), "wood", 0.014, n=1)
    for side in (-1, 1):
        for i in range(4):
            x = (1.34 + 0.633 + 1.247 * i) * side
            # Ten millimetres of clearance between panes, inside the mullion.
            b.panel((x, -3.488, 1.745), (1.237, 0.028, 3.479), "glass")
            b.box(
                (x + side * 0.61, -3.477, 1.731),
                (0.144, 0.163, 3.509),
                "beam",
                0.014,
                0.005,
                n=2,
            )
        x = 6.315 * side
        b.box((x, 0, 1.765), (0.098, 7.038, 3.524), "glass")
        for k in range(8):
            b.box((x, k - 3.5, 1.755), (0.156, 0.109, 3.531), "wood", 0.013, n=2)
        b.box((side * 3.823, -3.497, 0.146), (5.031, 0.126, 0.292), "slate")
        b.box((side * 3.823, -3.497, 3.397), (5.031, 0.142, 0.199), "heart")
    entry(b)
    b.panel((0, -3.479, 3.166), (2.706, 0.104, 0.668), "glass")
    for s in (-1, 1):
        with b.at((0, 0, 5.526), (-0.397 * s, 0, 0)):
            b.box(
                (0, 2.177 * s, 0), (14.128, 4.447, 0.214), "bronze", 0.026, 0.009, n=3
            )
            b.box((0, 2.177 * s, -0.133), (14.002, 4.354, 0.061), "wood", 0.014, n=2)
            for i in range(-13, 14):
                b.box((i * 0.508, 2.17 * s, 0.121), (0.028, 4.437, 0.041), "slate")
            for i in range(-3, 4):
                b.box(
                    (i * 2.091, 2.171 * s, -0.244),
                    (0.163, 4.381, 0.207),
                    "beam",
                    0.013,
                    0.005,
                    n=2,
                )
        b.box((0, 3.472 * s, 3.652), (13.477, 0.261, 0.355), "beam", 0.019, 0.005, n=2)
        b.box((0, 3.503 * s, 3.329), (12.287, 0.038, 0.034), "glow")
        x = s * 6.315
        b.add(
            ((x, -3.508, 3.532), (x, 3.508, 3.532), (x, 0, 5.432)), [(0, 1, 2)], "glass"
        )
    b.rod((-7.121, 0, 5.581), (7.121, 0, 5.581), 0.103, "bronze", n=12)
    for j in range(4):
        x = (j - 1.5) * 2.969
        b.cyl((x, 0.391, 3.663), 0.012, 2.17, "bronze", n=8)
        b.cyl((x, 0.391, 2.591), 0.317, 0.164, "glow", n=16, b=0.012)
        for y in (-1.438, 1.438):
            with b.at((x, y, 0), scale=0.764):
                bench(b)
        b.box((x, 0, 0.32), (0.216, 0.252, 0.642), "bronze")
        b.box((x, 0, 0.659), (2.236, 0.852, 0.067), "wood", 0.069, 0.008, n=3)


def west_studio(b):
    w, d = 13.0, 7.0
    base(b, w, d, False)
    for s in (-1, 1):
        x = 6.347 * s
        b.box((x, 0, 1.952), (0.218, 7.088, 3.907), "heart")
        for k in range(26):
            b.box(
                (x + 0.136 * s, (k - 12.5) * 0.269, 1.952),
                (0.091, 0.244, 3.897),
                "wood",
            )
        b.panel((3.905 * s, 3.516, 1.97), (5.215, 0.153, 3.94), "wood")
        b.panel((3.905 * s, -3.516, 1.898), (5.215, 0.046, 3.789), "glass")
        b.panel((3.905 * s, -3.541, 0.236), (5.214, 0.136, 0.466), "slate")
        for k in range(5):
            q = (1.387 + k * 1.231) * s
            b.box((q, -3.535, 1.899), (0.14, 0.211, 3.789), "beam", 0.009, 0.004, n=1)
        for k in range(11):
            q = (4.184 + k * 0.208) * s
            b.box(
                (q, -3.732, 1.78),
                (0.062, 0.239, 3.541),
                "wood",
                0.008,
                n=1,
                rot=0.405 * s,
            )
        b.box((3.927 * s, -3.589, 3.587), (5.116, 0.156, 0.159), "bronze")
    entry(b)
    b.panel((0, -3.517, 3.244), (2.752, 0.15, 0.863), "wood")
    b.panel((0, 3.516, 1.923), (2.803, 0.189, 3.897), "wood")
    b.box((0, 0, 3.894), (14.714, 8.172, 0.414), "bronze", 0.128, 0.045, n=4)
    b.box((0, -0.552, 3.719), (14.541, 8.131, 0.097), "beam", 0.096, 0.015, n=3)
    b.box((0, -4.055, 3.667), (14.48, 0.06, 0.034), "glow")
    b.box((0, 0.689, 4.601), (9.114, 4.364, 1.116), "glass")
    for i in range(-5, 6):
        b.box((0.901 * i, -1.487, 4.61), (0.084, 0.138, 1.146), "bronze")
    b.box((0, 0.689, 5.21), (9.687, 5.121, 0.212), "bronze", 0.065, 0.016, n=3)
    b.box((0, -1.83, 5.094), (9.611, 0.086, 0.036), "glow")
    for i in (-1, 1):
        x = i * 3.238
        b.box((x, 0.87, 0.449), (3.485, 0.881, 0.868), "wood", 0.076, 0.016, n=3)
        b.box((x, 0.87, 0.897), (3.551, 0.93, 0.067), "chalk", 0.029, 0.007, n=3)
        for j in range(-2, 3):
            b.panel(
                (x + j * 0.641, 0.419, 0.519),
                (0.627, 0.043, 0.654),
                "beam",
                0.014,
                0.003,
            )
        b.box((x, 0.9, 2.471), (3.292, 0.216, 0.063), "glow", 0.024, 0.012, n=3)
        for q in (-0.717, 0.717):
            b.rod((x + q, 0.9, 2.492), (x + q, 0.9, 3.704), 0.009, "bronze", n=8)


def buildings(site):
    site.section("Garden pavilions")
    for (x, y, yaw), name, fn in zip(
        LODGES,
        ("Field studio", "Study pergola", "Creek lodge"),
        (west_studio, sheltered, lodge),
    ):
        site.instance(name, xf((x, y, WALK), yaw), fn)
