"""Machined plotter components and the colour-proofing work cell."""

from math import cos, sin, tau
import bpy
from stations_kit import RX, RY, RYN, xf, bezier, rz
from stations_fixtures import workbench, print_stack
from stations_home import foliage

PROCESS = (
    "press_rose",
    "press_magenta",
    "press_violet",
    "press_navy",
    "press_cyan",
    "press_teal",
    "press_green",
    "press_lime",
    "press_yellow",
    "press_orange",
    "press_brick",
    "ink",
)


def inks(shop):
    # Four measured tints of each swatch. No emissive colours on physical paper.
    stock = (0.917, 0.888, 0.815)
    for name, color in zip(
        PROCESS,
        (
            (0.731, 0.024, 0.164),
            (0.491, 0.013, 0.126),
            (0.198, 0.057, 0.342),
            (0.017, 0.072, 0.191),
            (0.003, 0.352, 0.683),
            (0.002, 0.304, 0.283),
            (0.051, 0.264, 0.063),
            (0.347, 0.506, 0.042),
            (0.993, 0.671, 0.012),
            (0.923, 0.202, 0.007),
            (0.621, 0.046, 0.017),
            (0.008, 0.009, 0.012),
        ),
    ):
        for i, k in enumerate((1.0, 0.844, 0.616, 0.329)):
            key = tint(name, i)
            if key == "ink":
                continue
            rgb = tuple(a * k + s * (1.0 - k) for a, s in zip(color, stock))
            label = "Press | " + key
            material = bpy.data.materials.get(label)
            if material is None:
                material = bpy.data.materials.new(label)
                material.use_nodes = True
                material.diffuse_color = (*rgb, 1.0)
                material.roughness = 0.312
                material.metallic = 0.0
                material["cp_kind"] = "paper"
                material["cp_glow"] = 0.0
                pins = material.node_tree.nodes.get("Principled BSDF").inputs
                pins["Base Color"].default_value = (*rgb, 1.0)
                pins["Roughness"].default_value = 0.312
                pins["Coat Weight"].default_value = 0.161
            shop.palette[key] = material


def tint(name, index):
    return name if not index else name + "_" + str(index)


def plotter_finish(b):
    # Gasketed covers, polished ribs, detents and a warm narrow task strip.
    b.panel((0, -0.806, 2.284), (4.285, 0.023, 0.097), "dark", 0.023, 0.008, n=3)
    b.panel((0, -0.819, 2.297), (4.168, 0.008, 0.013), "steel", 0.004, n=2)
    b.panel((0, -0.820, 2.264), (4.132, 0.007, 0.009), "bronze", 0.004, n=1)
    for s in (-1, 1):
        for x in (s * 1.996, s * 1.658):
            b.panel(
                (x, -0.824, 2.163), (0.139, 0.038, 0.116), "dark", 0.019, 0.005, n=2
            )
            b.panel(
                (x, -0.845, 2.171), (0.094, 0.014, 0.064), "steel", 0.012, 0.003, n=2
            )
            b.cyl((x, -0.846, 2.127), 0.012, 0.106, "chrome", rot=RY, n=10, b=0.002)
        b.panel((s * 2.087, -0.832, 2.088), (0.138, 0.019, 0.069), "black", 0.009, n=2)
        b.panel((s * 2.087, -0.844, 2.087), (0.084, 0.009, 0.026), "ready", 0.004, n=1)
        b.panel(
            (s * 2.453, -0.897, 2.176),
            (0.299, 0.018, 0.036),
            "bronze",
            0.009,
            0.003,
            n=2,
        )
        b.panel((s * 2.454, -0.909, 2.176), (0.194, 0.009, 0.012), "alloy", 0.004, n=2)
        for y in (-0.473, 0.434):
            b.box(
                (s * 2.445, y, 2.49), (0.319, 0.144, 0.029), "steel", 0.023, 0.007, n=2
            )
        # Exposed bearing blocks tie the platen into the end castings.
        for z, y in ((1.484, -0.808), (1.307, -0.81), (1.933, -0.611)):
            b.box((s * 2.132, y, z), (0.124, 0.116, 0.103), "dark", 0.019, 0.009, n=2)
            b.cyl(
                (s * 2.132, y - 0.069, z), 0.039, 0.042, "brass", rot=RX, n=12, b=0.005
            )
            b.socket((s * 2.132, y - 0.091, z), 0.018, rot=RX, n=8)
        b.box(
            (s * 2.091, -0.639, 1.833),
            (0.069, 0.144, 0.277),
            "steel",
            0.009,
            0.004,
            n=2,
        )
        b.box(
            (s * 2.085, -0.723, 1.83), (0.061, 0.039, 0.185), "black", 0.016, 0.005, n=2
        )
        b.rod(
            (s * 2.069, -0.547, 1.889), (s * 2.069, -0.555, 2.042), 0.014, "brass", n=8
        )
        b.panel((s * 2.364, -0.768, 1.126), (0.246, 0.013, 0.049), "black", 0.014, n=2)
        b.panel((s * 2.364, -0.777, 1.126), (0.201, 0.009, 0.024), "alloy", 0.007, n=2)
        for z in (0.292, 1.181):
            for x in (2.204, 2.519):
                b.socket((x * s, -0.767, z), 0.011, rot=RX, n=8)
        with b.at((s * 2.749, 0, 1.855), 0):
            for y in (-0.501, 0.428):
                b.box((0, y, 0.031), (0.016, 0.177, 0.339), "dark", 0.007, 0.003, n=2)
                b.box((s * 0.009, y, 0.024), (0.011, 0.129, 0.288), "titan", 0.004, n=2)
            for k in range(8):
                b.box(
                    (s * 0.01, -0.227 + k * 0.066, 0.226),
                    (0.018, 0.014, 0.109),
                    "black",
                    0.004,
                    n=1,
                )
    # Index rail, hot-shoe strip, and encoder teeth are set behind the moving head.
    b.panel((0, -0.565, 1.989), (4.188, 0.037, 0.046), "alloy", 0.006, n=2)
    b.panel((0, -0.588, 1.988), (4.054, 0.014, 0.016), "warm", 0.004, n=2)
    b.panel((0, -0.561, 1.873), (4.126, 0.031, 0.067), "steel", 0.005, n=2)
    for i in range(-40, 41):
        h = 0.043 if i % 5 == 0 else 0.024
        b.box((i * 0.05, -0.578, 1.848 + h * 0.5), (0.006, 0.004, h), "ink")
    for s in (-1, 1):
        for i in range(4):
            x = s * (2.371 + i * 0.053)
            b.box(
                (x, -0.821, 2.333),
                (0.012, 0.036, 0.091),
                "ink",
                0.004,
                n=1,
                rot=(-0.73, 0, 0),
            )
    # Segmented vacuum cover and contrasting clamps along the top.
    for i in range(-2, 3):
        x = i * 0.873
        b.box((x, 0.181, 2.523), (0.846, 0.426, 0.018), "steel", 0.029, 0.006, n=2)
        for j in range(9):
            b.box(
                (x + (j - 4) * 0.081, 0.181, 2.535),
                (0.018, 0.301, 0.009),
                "dark",
                0.009,
                n=2,
            )
    for x in (-1.401, 1.401):
        b.box((x, -0.339, 2.511), (0.401, 0.133, 0.029), "titan", 0.036, 0.007, n=3)
        b.box((x, -0.339, 2.528), (0.311, 0.057, 0.011), "ink", 0.017, n=3)


def carriage_detail(b):
    b.panel((0, -0.141, 0.089), (0.126, 0.012, 0.014), "black", 0.004, n=1)
    for col in range(4):
        b.box(
            (-0.078 + 0.052 * col, -0.144, -0.016),
            (0.031, 0.01, 0.021),
            ("blue", "pink", "yellow", "black")[col],
        )
    for s in (-1, 1):
        b.box(
            (s * 0.146, -0.004, 0.037),
            (0.029, 0.157, 0.181),
            "steel",
            0.012,
            0.004,
            n=2,
        )
        b.cyl((s * 0.128, -0.091, 0.102), 0.013, 0.051, "chrome", n=10, b=0.003, rot=RX)
        b.socket((s * 0.094, -0.141, -0.026), 0.008, rot=RX, n=8)
        b.cyl((s * 0.076, -0.084, -0.116), 0.021, 0.013, "brass", n=10, b=0.002)
    b.panel((0, -0.141, 0.126), (0.106, 0.011, 0.008), "warm", 0.003, n=1)


def metering_drum(b):
    """Split traction sleeves on the driven shaft, authored about its X axis."""
    b.cyl((0, 0, 0), 0.036, 4.139, "alloy", rot=RY, n=24, b=0.005)
    b.cyl((0, 0, 0), 0.103, 4.015, "chrome", rot=RY, n=64, b=0.004)
    for i in range(-9, 10):
        x = i * 0.216
        b.cyl((x, 0, 0), 0.105, 0.086, "rubber", rot=RY, n=48, b=0.0015)
        for side in (-1, 1):
            b.cyl((x + side * 0.049, 0, 0), 0.104, 0.005, "steel", rot=RY, n=32)
        # Index marks make the feed visible even on an unprinted margin.
        for j in range(3):
            with b.at((x, 0, 0), (j * tau / 3, 0, 0)):
                b.box((0, 0, 0.105), (0.051, 0.007, 0.0007), "alloy")
    for side in (-1, 1):
        x = side * 2.015
        b.cyl((x, 0, 0), 0.105, 0.013, "brass", rot=RY, n=40, b=0.002)
        b.cyl((side * 2.035, 0, 0), 0.074, 0.026, "black", rot=RY, n=32, b=0.004)
        for i in range(6):
            with b.at((x, 0, 0), (i * tau / 6, 0, 0)):
                b.box((0, 0, 0.105), (0.012, 0.013, 0.001), "ink")


def pressure_wheels(b):
    """Nineteen wheels rotate in their stationary forks on a common axis."""
    for i in range(-9, 10):
        x = i * 0.216
        b.cyl((x, 0, 0), 0.032, 0.073, "rubber", rot=RY, n=24, b=0.004)
        b.cyl((x, 0, 0), 0.012, 0.076, "alloy", rot=RY, n=14)
        for side in (-1, 1):
            b.cyl((x + side * 0.027, 0, 0), 0.0322, 0.004, "steel", rot=RY, n=24)
        for j in range(3):
            with b.at((x, 0, 0), (j * tau / 3, 0, 0)):
                b.box((0, 0, 0.032), (0.039, 0.005, 0.0007), "titan")


def print_shoe(b, slope):
    # The ink manifold reaches from the guide carriage to a row of nozzles
    # exactly one feed increment long. Coordinates below are in the sheet plane.
    b.box((0, -0.122, -0.149), (0.187, 0.055, 0.101), "ink", 0.013, 0.005)
    for side in (-1, 1):
        x = side * 0.101
        b.beam((x, -0.102, -0.078), (x, -0.175, -0.219), 0.026, 0.034, "steel", r=0.006)
        b.cyl((x, -0.149, -0.153), 0.016, 0.031, "brass", rot=RY, n=16, b=0.003)
    with b.at((0, -0.080, -0.240), (slope, 0, 0)):
        b.box((0, -0.084, 0.048), (0.242, 0.174, 0.061), "black", 0.017, 0.006)
        b.box((0, -0.084, 0.081), (0.211, 0.151, 0.013), "steel", 0.011, 0.004)
        b.box((0, -0.084, 0.015), (0.205, 0.166, 0.011), "brass", 0.005, 0.002)
        b.box((0, -0.170, 0.032), (0.193, 0.007, 0.011), "ice", 0.003, 0.002)
        for i, ink in enumerate(("press_cyan", "press_magenta", "press_yellow", "ink")):
            x = (i - 1.5) * 0.041
            b.box((x, -0.084, 0.009), (0.032, 0.164, 0.003), "ink", 0.001)
            b.box((x, -0.146, 0.088), (0.033, 0.019, 0.004), ink, 0.002)
            b.panel((x, -0.172, 0.056), (0.024, 0.007, 0.011), ink, 0.002)


def platen(b):
    """Vacuum rails and low-friction belts under the travelling sheet."""
    for i in range(-9, 10):
        x = i * 0.216
        b.panel((x, 0.002, -0.056), (0.196, 0.004, 2.903), "steel", 0.002, n=1)
        b.panel((x, -0.0003, -0.056), (0.085, 0.001, 2.903), "rubber")
        for j in range(21):
            z = -1.416 + j * 0.136
            for dx in (-0.072, 0.072):
                b.panel((x + dx, -0.0003, z), (0.008, 0.001, 0.063), "ink", 0.003, n=2)
    for side in (-1, 1):
        x = side * 2.033
        b.panel((x, 0.0017, -0.056), (0.041, 0.004, 2.91), "titan", 0.002, n=1)


def guide(b):
    # Keep registration marks outside the four-metre paper width.
    for sign in (-1, 1):
        for i in range(27):
            z = -1.047 + 0.091 * i
            b.box(
                (sign * 2.032, 0.0017, z),
                (0.021 if i % 5 == 0 else 0.011, 0.003, 0.004),
                "ink",
            )
        for z in (-1.497, 1.445):
            b.box((sign * 2.03, -0.001, z), (0.041, 0.011, 0.006), "black")
            b.box((sign * 2.03, -0.001, z), (0.005, 0.011, 0.037), "steel")
        for z in (-1.372, 0.773):
            x = sign * 2.092
            b.panel((x, -0.049, z), (0.079, 0.029, 0.189), "titan", 0.017, 0.006, n=2)
            b.panel((x, -0.068, z), (0.047, 0.021, 0.113), "black", 0.011, 0.005, n=2)
            b.cyl((x, -0.073, z + 0.053), 0.014, 0.077, "chrome", rot=RY, n=10, b=0.003)
        for i in range(6):
            b.panel(
                (sign * 2.032, 0.0014, -1.422 + 0.009 * i),
                (0.022, 0.003, 0.005),
                tint("ink", min(i, 3)),
            )
    for i in range(-12, 13):
        b.socket((i * 0.157, -0.011, -1.554), 0.009, rot=RX, n=8)


def densitometer(b):
    b.box((0, 0, 0.013), (0.083, 0.184, 0.026), "black", 0.034, 0.009, n=4)
    b.box((0, -0.003, 0.039), (0.075, 0.171, 0.044), "ivory", 0.031, 0.016, n=4)
    b.box((0, 0.009, 0.061), (0.057, 0.104, 0.014), "ink", 0.016, 0.006, n=3)
    b.box((0, 0.024, 0.069), (0.039, 0.042, 0.005), "ocean", 0.006, n=2)
    for i, c in enumerate(("blue", "pink", "yellow", "sheet")):
        b.box((-0.012 + i * 0.008, 0.028, 0.072), (0.005, 0.017, 0.002), c)
    b.cyl((0, -0.022, 0.069), 0.009, 0.006, "steel", n=10, b=0.002)
    b.box((0, -0.075, 0.029), (0.037, 0.029, 0.014), "rubber", 0.006, n=2)


def loupe(b):
    b.cyl((0, 0, 0.008), 0.053, 0.016, "dark", n=20, b=0.003)
    b.cyl((0, 0, 0.019), 0.044, 0.009, "chrome", n=20, b=0.002)
    b.cyl((0, 0, 0.041), 0.042, 0.037, "black", n=20, b=0.004)
    b.cyl((0, 0, 0.062), 0.043, 0.011, "brass", n=20, b=0.002)
    b.cyl((0, 0, 0.069), 0.039, 0.006, "dark", n=20, b=0.002)
    b.cyl((0, 0, 0.073), 0.033, 0.004, "display", n=20, b=0.001)
    for k in range(16):
        a = k * tau / 16
        b.box(
            (0.042 * cos(a), 0.042 * sin(a), 0.042),
            (0.003, 0.007, 0.023),
            "gray",
            rot=a,
        )


def arch_box(b, w, d, h):
    b.box((0, 0, h * 0.5), (w, d, h), "kraft", 0.011, 0.004, n=2)
    b.box((0, 0, h - 0.006), (w + 0.007, d + 0.008, 0.027), "linen", 0.009, 0.003, n=2)
    b.panel((0, -d * 0.5 - 0.004, h * 0.5), (0.137, 0.012, 0.046), "bronze", 0.006, n=2)
    b.panel((0, -d * 0.5 - 0.011, h * 0.5), (0.122, 0.006, 0.034), "sheet", 0.004, n=1)
    b.panel((0, -d * 0.5 - 0.015, h * 0.5), (0.067, 0.003, 0.006), "gray")
    b.panel((0, -d * 0.5 - 0.004, h * 0.756), (0.113, 0.012, 0.017), "ink", 0.006, n=2)


def proof_island(b):
    # Back edge stays 0.608 m clear of the two standing reviewers.
    workbench(b, 2.26, 0.984, 0.886, bank=-1)
    b.box((0, 0, 0.891), (2.177, 0.908, 0.01), "slate", 0.019, 0.003, n=3)
    for i in range(39):
        b.box(((i - 19) * 0.054, 0, 0.8963), (0.0011, 0.851, 0.0005), "gray")
    for i in range(15):
        b.box((0, (i - 7) * 0.054, 0.8968), (2.116, 0.0011, 0.0005), "gray")
    b.box((0.246, 0, 0.151), (1.603, 0.81, 0.039), "alloy", 0.023, 0.006, n=2)
    for i in range(3):
        with b.at((-0.295 + i * 0.219, -0.087, 0.171)):
            arch_box(b, 0.195, 0.526, 0.308)
    for i, c in enumerate(
        ("honey", "ivory", "black", "linen", "gray", "walnut", "ivory", "bronze")
    ):
        x = 0.318 + i * 0.068
        b.box((x, -0.006, 0.337), (0.065, 0.654, 0.332), c, 0.008, 0.003, n=2)
        b.panel((x, -0.336, 0.364), (0.041, 0.009, 0.118), "sheet", 0.004, n=1)
        b.cyl((x, -0.341, 0.235), 0.013, 0.006, "steel", rot=RX, n=8)
    b.box((0.247, 0.0, 0.537), (1.593, 0.788, 0.032), "steel", 0.021, 0.009, n=2)
    for i, x in enumerate((-0.151, 0.348, 0.817)):
        for j in range(2 + (i == 0)):
            print_stack(b, x, -0.083, 0.553 + j * 0.073, 0.394, 0.508, 0.071)
    with b.at((-0.786, 0.149, 0.898), rz(8)):
        print_stack(b, 0, 0, 0.0, 0.367, 0.441, 0.047)
        with b.at((0, 0, 0.047)):
            grey_step(b, 0.312, 0.227)
    with b.at((-0.622, -0.256, 0.8975), rz(-4)):
        densitometer(b)
    with b.at((-0.399, -0.215, 0.8975)):
        loupe(b)
    with b.at((0.958, -0.173, 0.8975), scale=0.539):
        foliage(b, 37, "pots", False)
    b.box((0.141, -0.391, 0.901), (1.166, 0.041, 0.008), "alloy", 0.004, n=2)
    for i in range(-27, 28):
        b.box(
            (0.141 + i * 0.021, -0.389, 0.906),
            (0.0017, 0.027 if i % 5 == 0 else 0.014, 0.001),
            "ink",
        )
    for i, x in enumerate((-0.255, 0.381)):
        with b.at((x, 0.103, 0.8975), rz(-4.0 + i * 8.0)):
            b.box((0, 0, 0.034), (0.537, 0.462, 0.068), "sheet", 0.007, 0.003, n=2)
            contact(b, 0.492, 0.386, 0.068, offset=4 * i)


def grey_step(b, w, d):
    b.box((0, 0, 0.001), (w, d, 0.002), "sheet", 0.003, n=1)
    for i, f in enumerate(("ink", "black", "gray", "steel", "titan", "ivory")):
        b.box(((i - 2.5) * w * 0.148, 0, 0.00235), (0.132 * w, 0.86 * d, 0.0007), f)


def contact(b, w, d, z, offset=0):
    for i in range(10):
        for j in range(4):
            x = (i - 4.5) * w * 0.096
            y = (j - 1.5) * d * 0.232
            b.box(
                (x, y, z + 0.0006),
                (w * 0.088, d * 0.208, 0.0012),
                tint(PROCESS[(i + offset) % 12], 3 - j),
            )


def rack_labels(b):
    for i in range(3):
        x = -0.227 + i * 0.481
        b.panel((x, -0.341, 0.342), (0.174, 0.011, 0.079), "bronze", 0.007, n=2)
        b.panel((x, -0.348, 0.342), (0.148, 0.006, 0.056), "sheet", 0.004, n=1)
        b.box((x - 0.013, -0.352, 0.347), (0.091, 0.003, 0.008), "gray")
        b.panel((x, -0.341, 0.427), (0.123, 0.014, 0.027), "ink", 0.011, n=2)
        b.panel(
            (x + 0.154, -0.342, 0.36), (0.058, 0.011, 0.166), PROCESS[i * 3], 0.005, n=2
        )


def alternate_bench(b):
    workbench(b, 2.497, 0.954, 0.874, bank=1)
    b.box((-0.261, 0, 0.197), (1.632, 0.784, 0.034), "steel", 0.019, 0.004)
    for k in range(2):
        x = -0.733 + k * 0.742
        for j in range(k + 2):
            with b.at((x, -0.023, 0.214 + j * 0.143)):
                arch_box(b, 0.659, 0.681, 0.133)
    b.box((-0.403, 0, 0.879), (1.573, 0.812, 0.01), "slate", 0.013, 0.004, n=2)
    for i, h in enumerate((0.059, 0.123, 0.082)):
        with b.at((-0.906 + i * 0.483, 0.009, 0.884), rz(4 - i * 5)):
            print_stack(b, 0, 0, 0.0, 0.383, 0.492, h)
            if i == 1:
                grey_height = h
                with b.at((0, 0, grey_height)):
                    grey_step(b, 0.334, 0.399)
            else:
                contact(b, 0.357, 0.413, h, offset=i)
    # A desk-mounted twin-roller proof laminator sits below the framed print.
    with b.at((0.803, 0.041, 0.874)):
        b.box((0, 0, 0.029), (0.717, 0.639, 0.058), "black", 0.044, 0.009, n=3)
        for s in (-1, 1):
            b.box(
                (s * 0.334, 0.041, 0.107),
                (0.083, 0.411, 0.167),
                "titan",
                0.026,
                0.009,
                n=3,
            )
        b.cyl((0, 0.041, 0.092), 0.044, 0.673, "rubber", rot=RY, n=16, b=0.004)
        b.cyl((0, 0.041, 0.174), 0.031, 0.649, "chrome", rot=RY, n=16, b=0.004)
        b.box((0, 0.117, 0.201), (0.691, 0.178, 0.043), "dark", 0.013, 0.006, n=3)
        b.box((0.24, 0.088, 0.225), (0.061, 0.022, 0.006), "ready")
        b.box(
            (0, -0.156, 0.128),
            (0.474, 0.42, 0.004),
            "ivory",
            0.007,
            n=2,
            rot=(0.11, 0, 0),
        )
    with b.at((0.427, -0.193, 0.874), rz(11)):
        densitometer(b)


def illuminated_wall(b):
    # A fluted oak return, floating brass sight strip and dark toe kick.
    b.box((0, -0.159, 0.061), (11.077, 0.042, 0.107), "bronze", 0.008, n=1)
    b.box((0, -0.18, 0.118), (10.868, 0.024, 0.012), "warm", 0.003, n=1)
    b.box((0, -0.181, 3.319), (10.767, 0.044, 0.031), "brass", 0.011, 0.004, n=2)
    for s in (-1, 1):
        for i in range(5):
            x = s * (5.134 + i * 0.066)
            b.box((x, -0.169, 1.747), (0.036, 0.054, 3.155), "oak", 0.006, 0.003, n=2)
        for x in (1.703, 1.793):
            b.box((x * s, -0.148, 1.751), (0.011, 0.011, 3.101), "brass", 0.004, n=1)


def mount_details(b):
    # Wall face is 112.5 mm behind the paper plane.
    b.panel((0, 0.098, -0.953), (0.284, 0.042, 0.044), "bronze", 0.009, n=2)
    for side in (-1, 1):
        x = side * 0.899
        b.cyl((x, 0.097, 1.124), 0.033, 0.057, "steel", rot=RX, n=12, b=0.004)
        b.cyl((x, 0.087, 1.124), 0.055, 0.019, "brass", rot=RX, n=16, b=0.004)
        b.cyl((x, -0.239, 1.119), 0.031, 0.107, "bronze", rot=RX, n=12, b=0.004)
        b.panel((x, -0.281, 1.076), (0.117, 0.044, 0.034), "brass", 0.009, 0.004, n=2)
        b.cyl(
            (side * 1.096, -0.272, 1.102), 0.037, 0.041, "brass", rot=RY, n=14, b=0.004
        )
        b.socket((side * 1.119, -0.272, 1.102), 0.013, rot=RY if side > 0 else RYN, n=8)
        q = side * 1.263
        b.panel((q, -0.011, 0.883), (0.129, 0.034, 0.057), "bronze", 0.009, 0.003, n=2)
        b.panel((q, -0.031, 0.866), (0.086, 0.015, 0.021), "brass", 0.005, n=1)
    b.panel((0, -0.321, 1.078), (2.112, 0.016, 0.018), "warm", 0.005, n=2)
    b.panel((0, -0.319, 1.129), (2.041, 0.019, 0.01), "brass", 0.003, n=2)


def edition(b):
    # The moving parent stays at the tray datum. The artwork is applied to
    # the stock at +63 mm, leaving a 17.5 mm side trim on the top sheet.
    b.box((0, 0, 0.9375), (1.193, 0.701, 0.061), "ivory", 0.004, 0.001, n=2)
    for i in range(1, 7):
        b.box((0, 0, 0.907 + 0.0085 * i), (1.194, 0.702, 0.001), "linen")
    b.box((0, 0, 0.969), (1.195, 0.703, 0.002), "sheet", 0.003, 0.0006, n=2)
    # Edge stops and corner pads surround, but never cover, the live delivery surface.
    for s in (-1, 1):
        for q in (-1, 1):
            b.box(
                (s * 0.641, q * 0.404, 0.916),
                (0.039, 0.046, 0.049),
                "brass",
                0.011,
                0.004,
                n=2,
            )
        b.box((s * 0.644, 0, 0.916), (0.031, 0.557, 0.031), "black", 0.011, 0.004, n=2)
        b.panel(
            (0.334 * s, -0.404, 0.757),
            (0.154, 0.021, 0.074),
            "bronze",
            0.009,
            0.003,
            n=2,
        )
        b.panel((0.334 * s, -0.419, 0.757), (0.112, 0.014, 0.041), "sheet", 0.005, n=2)
    b.panel((0, -0.423, 0.848), (0.804, 0.014, 0.023), "brass", 0.004, n=1)
    for i in range(3):
        x = -0.389 + i * 0.391
        b.panel((x, -0.398, 0.256), (0.097, 0.011, 0.031), "sheet", 0.004, n=1)
        b.panel((x, -0.405, 0.253), (0.071, 0.006, 0.009), PROCESS[i * 3], 0.002, n=1)
        b.panel((x, -0.398, 0.311), (0.134, 0.011, 0.019), "ink", 0.008, n=2)


def mats(shop):
    # Both operators face the back edge of the joint reading surface.
    shop.instance("Colour matching island", xf((13.77, -17.37, 0)), proof_island)
    shop.anchor("ProofWest", xf((13.18, -16.27, 0)))
    shop.anchor("ProofEast", xf((14.21, -16.27, 0)))


def ink_bank(b):
    for i, c in enumerate(
        (
            "ink",
            "gray",
            "press_yellow",
            "press_magenta",
            "press_violet",
            "press_cyan",
            "ink",
        )
    ):
        x = (i - 3) * 0.233
        b.box((x, -0.154, 2.117), (0.091, 0.071, 0.047), "black", 0.009, 0.003, n=2)
        b.panel((x, -0.225, 1.827), (0.047, 0.017, 0.127), "dark", 0.011, n=2)
        b.panel(
            (x, -0.237, 1.81), (0.029, 0.011, 0.078 + (i % 3) * 0.021), c, 0.008, n=2
        )
        b.cyl((x, -0.061, 1.523), 0.028, 0.051, "dark", n=10, b=0.004)
        b.panel((x, -0.247, 1.943), (0.089, 0.014, 0.016), c, 0.004, n=1)
        for k in range(3):
            b.cyl((x, -0.065, 1.444 + 0.021 * k), 0.052, 0.008, "dark", n=10)
        # Clear chemical line leading from the bottle neck to the rear manifold.
        b.tube(
            bezier(
                (x, -0.166, 2.121),
                (x + 0.043, -0.102, 2.249),
                (x - 0.046, 0.089, 2.098),
                (x, 0.285, 2.117),
                6,
            ),
            0.012,
            "ink",
            n=6,
        )
    for x in (-0.768, 0.768):
        b.cyl((x, -0.099, 2.201), 0.024, 0.317, "chrome", rot=RX, n=10, b=0.004)
    b.box((0, -0.353, 2.266), (1.803, 0.027, 0.049), "bronze", 0.009, 0.003, n=2)
    b.box((0, -0.365, 2.244), (1.678, 0.019, 0.014), "warm", 0.006, n=2)


def preview_desk(b):
    with b.at((0.057, -0.174, 0.935), rz(13)):
        densitometer(b)
    with b.at((0.139, -0.358, 0.935)):
        loupe(b)
    for i in range(4):
        x = -0.655 + i * 0.436
        b.panel((x, -0.141, 0.406), (0.176, 0.017, 0.064), "steel", 0.009, n=2)
        b.panel((x, -0.153, 0.409), (0.142, 0.008, 0.046), "ivory", 0.004, n=2)
        b.panel((x, -0.159, 0.411), (0.074, 0.006, 0.009), "dark")
    with b.at((1.614, -0.316, 0.936), scale=0.578):
        foliage(b, 21, "ivory", False)
