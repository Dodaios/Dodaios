"""Cartesian production cells. Axes and clearances are in Blender metres.

The tool origin is the physical outlet. The bridge follows Y and Z, while the
two lift rails share only Z. Cable loops terminate at sliding power pickups.
"""

from math import cos, sin, tau

from stations_kit import RX, RY, bezier, xf

BED = 0.725
WIDTH, DEPTH = 3.04, 1.44
PARK = (-1.409, 0.502, BED + 1.60)
GUIDE = 1.775
SADDLE = 1.702


def rails(b):
    """Paired ground Z guides and leadscrews. The middle stroke is unobstructed."""
    for side in (-1, 1):
        for y in (-0.961, 0.961):
            x = GUIDE * side
            b.cyl((x, y, 1.831), 0.026, 2.337, "chrome", n=20, b=0.002)
            b.cyl((x - side * 0.059, y, 1.830), 0.014, 2.329, "brass", n=14)
            for z in (0.778, 2.946):
                b.box(
                    (x - side * 0.023, y, z),
                    (0.139, 0.138, 0.131),
                    "dark",
                    0.015,
                    0.006,
                )
                b.box(
                    (x - side * 0.023, y, z - 0.046),
                    (0.143, 0.143, 0.014),
                    "steel",
                    0.007,
                    0.002,
                )
                for d in (-1, 1):
                    b.socket(
                        (x - side * 0.023 + d * 0.041, y - 0.070, z), 0.009, rot=RX
                    )
            # Absolute encoder behind the lift block with major and minor marks.
            b.box(
                (x + side * 0.044, y, 1.858),
                (0.017, 0.035, 2.085),
                "dark",
                0.004,
                n=1,
            )
            if y < 0:
                for i in range(39):
                    b.panel(
                        (x + side * 0.044, y - 0.018, 0.916 + 0.05 * i),
                        (0.013 if i % 5 == 0 else 0.007, 0.002, 0.003),
                        "alloy",
                    )


def elevator(b):
    """Side rails and captive lift nuts ride on four vertical columns."""
    for side in (-1, 1):
        x = SADDLE * side
        b.box((x, 0, 0.235), (0.084, 1.983, 0.073), "black", 0.009, 0.004)
        b.box((x, 0, 0.249), (0.089, 1.932, 0.018), "titan", 0.006, 0.003)
        for dx in (-0.024, 0.024):
            b.rod((x + dx, -0.934, 0.287), (x + dx, 0.934, 0.287), 0.011, "chrome")
        for y in (-0.961, 0.961):
            u = side * GUIDE
            b.box(
                (u - side * 0.034, y, 0.280),
                (0.158, 0.107, 0.131),
                "titan",
                0.018,
                0.005,
            )
            for z in (0.216, 0.348):
                b.cyl((u, y, z), 0.039, 0.033, "dark", b=0.004)
                b.cyl((u - side * 0.059, y, z), 0.020, 0.026, "brass", b=0.002)
            b.panel(
                (u - side * 0.027, y - 0.055, 0.295), (0.110, 0.008, 0.015), "orange"
            )
            for dx in (-0.041, 0.041):
                b.socket((u - side * 0.031 + dx, y - 0.055, 0.256), 0.010, rot=RX)


def bridge(b):
    """Y-axis trucks, extrusion, toothed belt, two linear X rails and service bus."""
    b.box((0, 0.160, 0.312), (3.382, 0.109, 0.169), "dark", 0.017, 0.007)
    b.panel((0, 0.102, 0.312), (3.322, 0.017, 0.107), "titan", 0.009, 0.003)
    b.panel((0, 0.088, 0.314), (3.332, 0.022, 0.063), "black", 0.006, 0.002)
    b.panel((0, 0.076, 0.312), (3.239, 0.005, 0.021), "ink", 0.004)
    for i in range(-63, 64):
        b.panel((i * 0.025, 0.072, 0.312), (0.006, 0.005, 0.023), "gray")
    for z in (0.255, 0.373):
        b.rod((-1.678, 0.085, z), (1.678, 0.085, z), 0.014, "chrome", n=16)
    # Electropneumatic pickup rail reaches the cable loop atop the carriage.
    b.box((0, 0.174, 0.400), (3.282, 0.042, 0.017), "steel", 0.003, 0.002)
    b.box((0, 0.167, 0.409), (3.259, 0.014, 0.006), "brass", 0.002)
    b.box((0, 0.124, 0.225), (3.196, 0.029, 0.012), "bronze", 0.004, 0.002)
    b.box((0, 0.123, 0.218), (3.164, 0.021, 0.005), "warm", 0.002)
    for side in (-1, 1):
        x = side * SADDLE
        b.box((x, 0.107, 0.290), (0.100, 0.185, 0.064), "steel", 0.014, 0.006)
        b.box((x, 0.117, 0.356), (0.096, 0.171, 0.109), "dark", 0.019, 0.007)
        b.panel((x, 0.028, 0.352), (0.077, 0.012, 0.076), "titan", 0.012, 0.004)
        b.cyl((x, 0.017, 0.351), 0.026, 0.018, "steel", rot=RX, b=0.003)
        b.socket((x, 0.007, 0.351), 0.014, rot=RX)
        for u in (-0.024, 0.024):
            b.cyl((x + u, 0.104, 0.287), 0.019, 0.204, "black", rot=RX, b=0.003)
    for x in (-1.582, -1.053, -0.527, 0, 0.527, 1.053, 1.582):
        b.socket((x, 0.095, 0.352), 0.007, rot=RX, n=10)


def feed(b):
    """Flexible armoured loom with brass gland fittings and a separate feed tube."""
    for x in (-0.053, 0.053):
        for y, z in ((-0.007, 0.415), (0.166, 0.430)):
            b.cyl((x, y, z), 0.026, 0.032, "dark", b=0.003, n=12)
            b.cyl((x, y, z + 0.019), 0.021, 0.021, "brass", n=6, b=0.002)
            b.cyl((x, y, z + 0.031), 0.018, 0.014, "ink", n=12)
    b.box((0, 0.166, 0.418), (0.172, 0.061, 0.024), "black", 0.007, 0.003)
    path = bezier(
        (-0.053, -0.007, 0.449),
        (-0.058, -0.013, 0.640),
        (-0.052, 0.169, 0.654),
        (-0.053, 0.166, 0.462),
        24,
    )
    b.tube(path, 0.014, "ink", n=12)
    for i in range(1, len(path) - 1):
        axis = (path[i + 1] - path[i - 1]).normalized() * 0.005
        b.rod(path[i] - axis, path[i] + axis, 0.016, "dark", n=12, lip=0.001)
    for x, r, mat, h in (
        (0.053, 0.009, "orange", 0.597),
        (0.026, 0.005, "black", 0.607),
    ):
        curve = bezier(
            (x, -0.007, 0.419), (x, -0.047, h), (x, 0.173, h), (x, 0.166, 0.437), 20
        )
        b.tube(curve, r, mat, n=10)


def nozzle(b):
    """Fan grille, metering motor, finned heat break, heater block and brass die."""
    for z in (0.255, 0.373):
        b.cyl((0, 0.085, z), 0.026, 0.206, "dark", rot=RY, b=0.003)
        for s in (-1, 1):
            b.cyl((s * 0.098, 0.085, z), 0.024, 0.017, "brass", rot=RY, b=0.002)
    b.box((0, 0.002, 0.290), (0.202, 0.130, 0.226), "dark", 0.020, 0.008, n=5)
    b.panel((0, -0.065, 0.299), (0.217, 0.038, 0.215), "titan", 0.019, 0.007, n=5)
    b.panel((0, -0.085, 0.300), (0.180, 0.009, 0.177), "black", 0.017, 0.003)
    b.cyl((0, -0.091, 0.313), 0.069, 0.009, "ink", rot=RX, n=40, b=0.002)
    for i in range(9):
        a = i * tau / 9
        b.beam(
            (0.022 * cos(a), -0.097, 0.313 + 0.022 * sin(a)),
            (0.057 * cos(a + 0.31), -0.097, 0.313 + 0.057 * sin(a + 0.31)),
            0.013,
            0.003,
            "gray",
            r=0.001,
        )
    for r in (0.027, 0.038, 0.049, 0.060):
        loop = [
            (r * cos(k * tau / 32), -0.102, 0.313 + r * sin(k * tau / 32))
            for k in range(33)
        ]
        b.tube(loop, 0.0018, "alloy", n=6)
    for i in range(4):
        a = (i + 0.5) * tau / 4
        b.rod(
            (0, -0.104, 0.313),
            (0.072 * cos(a), -0.104, 0.313 + 0.072 * sin(a)),
            0.0024,
            "steel",
            n=8,
        )
    b.cyl((0, -0.102, 0.313), 0.019, 0.016, "titan", rot=RX, b=0.002, n=24)
    b.socket((0, -0.111, 0.313), 0.011, "dark", rot=RX)
    for side in (-1, 1):
        for z in (0.217, 0.382):
            b.socket((side * 0.088, -0.085, z), 0.008, rot=RX)
        b.box((side * 0.104, 0, 0.271), (0.019, 0.092, 0.146), "steel", 0.006, 0.003)
        for i in range(7):
            b.box((side * 0.114, 0, 0.225 + 0.014 * i), (0.003, 0.063, 0.005), "ink")
    b.panel((0, -0.092, 0.228), (0.103, 0.009, 0.009), "amber", 0.004, 0.001)
    b.box((0, 0, 0.185), (0.184, 0.101, 0.026), "alloy", 0.015, 0.005)
    b.cyl((0, 0, 0.136), 0.034, 0.082, "brass", n=20, b=0.003)
    for i in range(6):
        b.cyl((0, 0, 0.105 + 0.012 * i), 0.061, 0.007, "steel", n=24, b=0.0015)
    b.box((0, 0, 0.083), (0.104, 0.082, 0.035), "bronze", 0.009, 0.004)
    b.cyl((0, 0, 0.064), 0.042, 0.014, "heat", n=20, b=0.002)
    b.cyl((0, 0, 0.051), 0.039, 0.018, "brass", n=6, b=0.002)
    b.lathe(
        (0, 0, 0),
        [(0.003, 0.008), (0.009, 0.010), (0.038, 0.029), (0.044, 0.031)],
        "brass",
        n=24,
    )
    b.cyl((0, 0, 0.002), 0.008, 0.004, "heat", n=16)
    feed(b)


def rig(shop, base, index):
    # Separate transforms let Unreal update each degree of freedom once, even
    # when the material plane stops while the nozzle hops across a cavity.
    for title, part, pos, factory in (
        ("Lift rails", "Elevator", (0, 0, PARK[2]), elevator),
        ("Cross slide", "Bridge", (0, PARK[1], PARK[2]), bridge),
        ("Deposition head", "Nozzle", PARK, nozzle),
    ):
        obj = shop.instance(title, base @ xf(pos), factory)
        obj["cp_move"] = f"{part}{index}"
    shop.anchor(f"PrintBed_{index:02}", base @ xf((0, 0, BED)), WIDTH, DEPTH)
    shop.anchor(f"PrintEye_{index:02}", base @ xf((-0.815, -3.760, 1.853)))
    shop.anchor(f"PrintAim_{index:02}", base @ xf((0, 0, 1.156)))
