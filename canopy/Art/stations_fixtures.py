"""Shared fabrication-shop hardware, fitted workbenches and mobile storage."""

from random import Random

from stations_kit import RX, RY, arc, rz
from stations_home import monitor, keyboard, cad_mouse, pencils

INK_COLORS = ("ink", "blue", "pink", "yellow", "ivory", "red", "ocean")


def display_panel(b, width, height, *, style=0):
    """Machine HMI in front elevation. Origin at glass, normal along -Y."""
    w, h = width, height
    b.panel((0, 0.005, 0), (w + 0.024, 0.022, h + 0.025), "black", 0.014, 0.004, n=4)
    b.panel((0, -0.007, 0), (w, 0.004, h), "display", 0.009, n=4)
    b.panel((0, -0.0093, 0.399 * h), (w * 0.917, 0.001, h * 0.109), "ocean", 0.002)
    b.panel((-0.221 * w, -0.0099, 0.407 * h), (w * 0.327, 0.001, h * 0.026), "text")
    b.panel((0.349 * w, -0.0099, 0.407 * h), (w * 0.101, 0.001, h * 0.028), "ice")
    if style == 0:
        ring = min(w, h) * 0.234
        b.tube(
            arc((0, -0.010, h * 0.124), (ring, 0, 0), (0, 0, ring), -0.54, 4.78, 24),
            ring * 0.065,
            "ice",
            n=5,
        )
        b.cyl((0, -0.01, h * 0.124), ring * 0.55, 0.008, "ocean", n=16, rot=RX)
        b.cyl((0, -0.014, h * 0.124), ring * 0.236, 0.002, "teal", n=16, rot=RX)
        b.panel((0, -0.0097, -0.125 * h), (w * 0.564, 0.0015, h * 0.019), "text")
    else:
        for i, col in enumerate(("teal", "ice", "violet", "amber", "gray")):
            y = (0.276 - i * 0.068) * h
            b.panel((-0.278 * w, -0.0099, y), (w * 0.243, 0.0015, h * 0.018), "text")
            b.panel((0.153 * w, -0.0099, y), (w * 0.479, 0.0015, h * 0.038), "ocean")
            b.panel(
                ((0.135 - i * 0.051) * w, -0.0109, y),
                (w * (0.44 - i * 0.102), 0.0015, h * 0.031),
                col,
            )
    b.panel((0, -0.0096, -0.219 * h), (w * 0.844, 0.001, h * 0.11), "ocean")
    b.panel((-0.132 * w, -0.0105, -0.221 * h), (w * 0.58, 0.001, h * 0.026), "teal")
    for i, c in enumerate(("gray", "gray", "ice", "amber")):
        b.panel(
            ((i - 1.5) * w * 0.209, -0.010, -0.378 * h),
            (w * 0.16, 0.002, h * 0.111),
            c,
            0.003,
            n=1,
        )


def push_stop(b, r=0.054):
    for y, m, q in (
        (0, "dark", 1.25),
        (-0.009, "yellow", 1.08),
        (-0.021, "black", 0.63),
        (-0.029, "red", 0.76),
        (-0.041, "red", 0.875),
    ):
        b.cyl((0, y, 0), q * r, 0.015, m, rot=RX, b=0.003, n=16)


def pull(b, p, w):
    with b.at(p):
        for s in (-1, 1):
            b.cyl(
                (s * (w * 0.5 - 0.011), -0.018, 0), 0.007, 0.036, "steel", rot=RX, n=10
            )
        b.box((0, -0.034, 0), (w, 0.018, 0.021), "alloy", 0.006, 0.004, n=2)


def pedestal(b, w, d, h, n, *, face="steel", body="dark"):
    """Self-contained drawer stack on a plinth, front facing -Y."""
    b.box((0, 0, h * 0.5), (w, d, h), body, 0.019, 0.005, n=3)
    b.box((0, 0, h - 0.021), (w + 0.012, d + 0.009, 0.032), "steel", 0.021, 0.005, n=3)
    for k in range(n):
        ht = (h - 0.081) / n
        center = 0.041 + (k + 0.5) * ht
        b.panel(
            (0, -d * 0.5 - 0.009, center),
            (w - 0.034, 0.030, ht - 0.009),
            face,
            0.007,
            0.004,
            n=2,
        )
        pull(b, (0, -d * 0.5 - 0.024, center + 0.14 * ht), min(0.218, w * 0.54))
        if ht > 0.14:
            b.panel(
                (w * 0.317, -d * 0.5 - 0.025, center - 0.17 * ht),
                (0.072, 0.002, 0.024),
                "ink",
                0.002,
                n=2,
            )
            b.panel(
                (w * 0.317, -d * 0.5 - 0.027, center - 0.17 * ht),
                (0.056, 0.002, 0.013),
                "linen",
            )


def workbench(b, w, d, height, *, finish="steel", bank=0):
    z = height
    b.box((0, 0, z - 0.050), (w - 0.025, d - 0.026, 0.072), "dark", 0.035, 0.010, n=3)
    b.box((0, 0, z - 0.022), (w, d, 0.044), finish, 0.042, 0.006, n=5, roll=2)
    b.box((0, 0, z - 0.059), (w - 0.009, d - 0.014, 0.012), "alloy", 0.035, 0.004, n=4)
    for sign in (-1, 1):
        x = (w * 0.5 - 0.078) * sign
        for y in (d * 0.5 - 0.074, -d * 0.5 + 0.074):
            b.box(
                (x, y, (z - 0.018) * 0.5),
                (0.063, 0.064, z - 0.142),
                "steel",
                0.012,
                0.003,
                n=2,
            )
            b.cyl((x, y, 0.079), 0.031, 0.058, "dark", b=0.003)
            b.cyl((x, y, 0.043), 0.019, 0.063, "chrome", b=0.002)
            b.cyl((x, y, 0.014), 0.049, 0.028, "rubber", b=0.004)
        b.box((x, 0, 0.181), (0.048, d - 0.121, 0.057), "alloy", 0.008, 0.003)
        b.box((x, 0, z - 0.095), (0.064, d - 0.102, 0.051), "dark", 0.006, 0.002)
        if bank == 2 or bank == sign:
            with b.at(((w * 0.5 - 0.393) * sign, 0, 0.176)):
                pedestal(b, 0.546, d - 0.149, z - 0.263, 4, face="titan")
    b.box((0, d * 0.5 - 0.072, 0.216), (w - 0.178, 0.047, 0.059), "steel", 0.008, 0.003)
    b.box(
        (0, d * 0.5 - 0.074, z - 0.122), (w - 0.155, 0.107, 0.116), "dark", 0.008, 0.003
    )
    for x in (-w * 0.5 + 0.082, w * 0.5 - 0.082):
        b.socket((x, -d * 0.5 + 0.074, z - 0.122), 0.012, rot=RX)


def console(b, kind):
    """Hero art direction station. Origin at the foot of the screen."""
    with b.at((0, 0, 0.935)):
        b.box((0, 0.087, 0.033), (0.456, 0.284, 0.066), "black", 0.025, 0.007, n=4)
        b.box((0, 0.087, 0.069), (0.455, 0.283, 0.012), "steel", 0.025, 0.004, n=4)
        b.panel((0.141, -0.056, 0.035), (0.064, 0.002, 0.003), "ready")
        for i in range(-4, 5):
            b.panel(
                (-0.085 + 0.014 * i, -0.056, 0.034),
                (0.007, 0.002, 0.026),
                "ink",
                0.002,
                n=1,
            )
        with b.at((0, 0, 0.435)):
            monitor(b, 1.18, 0.66375)
        with b.at((0.029, -0.322, 0)):
            keyboard(b)
        with b.at((0.327, -0.314, 0)):
            cad_mouse(b)
        if kind == "model":
            with b.at((-0.638, -0.269, 0)):
                pencils(b)
            b.box((0.622, -0.314, 0.003), (0.291, 0.352, 0.006), "rubber", 0.014)
            for i in range(10):
                b.box((0.620, -0.45 + 0.03 * i, 0.0063), (0.260, 0.001, 0.0005), "gray")
                b.box(
                    (0.490 + 0.029 * i, -0.314, 0.0064), (0.001, 0.291, 0.0005), "gray"
                )
            with b.at((0.620, -0.354, 0.0064), rz(-12)):
                caliper(b)


def caliper(b):
    b.box((0, 0, 0.004), (0.217, 0.012, 0.008), "alloy", 0.002, 0.0008, n=1)
    b.box((-0.095, 0.004, 0.006), (0.010, 0.060, 0.012), "steel", 0.003, 0.001, n=2)
    b.box((-0.056, 0.004, 0.006), (0.013, 0.060, 0.012), "steel", 0.003, 0.001, n=2)
    b.box((-0.052, 0, 0.014), (0.055, 0.029, 0.012), "black", 0.003, 0.001, n=2)
    b.box((-0.052, 0, 0.020), (0.045, 0.020, 0.001), "moss")
    b.cyl((-0.051, -0.017, 0.012), 0.007, 0.016, "brass", rot=RY, n=12)
    for i in range(18):
        b.box(
            (-0.014 + 0.006 * i, 0, 0.0083),
            (0.0007, 0.008 if i % 5 == 0 else 0.004, 0.0005),
            "ink",
        )


def caster(b):
    b.box((0, 0, 0.127), (0.083, 0.080, 0.019), "dark", 0.013, 0.003, n=2)
    b.cyl((0, 0, 0.105), 0.024, 0.039, "steel", b=0.004, n=12)
    for s in (-1, 1):
        b.panel(
            (0.013, s * 0.026, 0.076), (0.065, 0.009, 0.071), "alloy", 0.015, 0.003, n=2
        )
        b.cyl((0.023, s * 0.030, 0.05), 0.015, 0.010, "dark", n=12, rot=RX)
    b.cyl((0.023, 0, 0.050), 0.050, 0.042, "rubber", n=16, rot=RX, b=0.007)


def cart(b, *, delivery=False):
    """Tray datum .907 above floor, shared by shop and delivery trolleys."""
    w, d = (1.34, 0.87) if delivery else (0.919, 0.613)
    for i in (-1, 1):
        for j in (-1, 1):
            x, y = i * (w * 0.5 - 0.045), j * (d * 0.5 - 0.045)
            with b.at((x, y, 0), rz(13 * i + 47 * j)):
                caster(b)
            b.cyl((x, y, 0.510), 0.022, 0.768, "alloy", n=12, b=0.002)
            for z in (0.188, 0.810):
                b.cyl((x, y, z), 0.026, 0.041, "dark", n=10, b=0.002)
    for z in (0.149, 0.436, 0.884):
        b.box((0, 0, z), (w, d, 0.046), "steel", 0.040, 0.007, n=4)
        b.box(
            (0, 0, z - 0.018), (w + 0.006, d + 0.006, 0.011), "dark", 0.041, 0.004, n=4
        )
    for sign in (-1, 1):
        x = sign * (w * 0.5 - 0.044)
        b.box((x, 0, 0.284), (0.028, d - 0.086, 0.234), "titan", 0.006, 0.003, n=2)
        b.box((x, 0, 0.673), (0.028, d - 0.086, 0.391), "titan", 0.006, 0.003, n=2)
    for y in (-d * 0.5 + 0.092, d * 0.5 - 0.092):
        b.tube(
            [
                (w * 0.5 - 0.032, y, 0.817),
                (w * 0.5 + 0.049, y, 0.866),
                (w * 0.5 + 0.136, y, 0.925),
            ],
            0.015,
            "steel",
            n=10,
        )
    b.rod(
        (w * 0.5 + 0.134, -d * 0.5 + 0.063, 0.924),
        (w * 0.5 + 0.134, d * 0.5 - 0.063, 0.924),
        0.021,
        "rubber",
        lip=0.004,
    )
    if delivery:
        for i in range(3):
            b.box(
                (-0.389 + 0.391 * i, 0, 0.268),
                (0.352, d - 0.094, 0.188),
                "kraft",
                0.009,
                0.003,
                n=2,
            )
            b.box(
                (-0.389 + 0.391 * i, 0, 0.366),
                (0.363, d - 0.079, 0.034),
                "linen",
                0.009,
                0.003,
                n=2,
            )
            b.panel(
                (-0.389 + 0.391 * i, -d * 0.5 + 0.046, 0.283),
                (0.13, 0.002, 0.047),
                "sheet",
            )
        with b.at((0, 0, 0.461)):
            pedestal(b, w - 0.134, d - 0.065, 0.396, 2, face="alloy")
    else:
        with b.at((0, 0, 0.461)):
            pedestal(b, w - 0.128, d - 0.066, 0.392, 3)
        for i in range(6):
            x = 0.121 * (i - 2.5)
            b.box((x, 0, 0.275), (0.107, 0.353, 0.206), "black", 0.004, n=1)
            b.panel(
                (x, -0.179, 0.313), (0.081, 0.007, 0.057), INK_COLORS[i], 0.006, n=1
            )
            b.panel((x, -0.184, 0.244), (0.061, 0.007, 0.014), "linen")
        b.box((0, 0, 0.913), (w - 0.090, d - 0.104, 0.012), "rubber", 0.021, 0.003, n=3)
        with b.at((0.121, -0.077, 0.919), rz(19)):
            caliper(b)
        with b.at((-0.299, 0.127, 0.919)):
            pencils(b)
        for i in range(4):
            with b.at((-0.31 + 0.063 * i, -0.124, 0.919)):
                b.cyl((0, 0, 0.022), 0.025, 0.044, "alloy", n=12, b=0.002)
                b.cyl((0, 0, 0.044), 0.015, 0.002, "ink", n=12)
        for i in range(5):
            with b.at((-0.095 + 0.077 * i, 0.133, 0.919)):
                b.cyl(
                    (0, 0, 0.061),
                    0.036,
                    0.122,
                    "alloy" if i % 2 else "titan",
                    n=12,
                    b=0.004,
                )
                b.cyl((0, 0, 0.072), 0.0364, 0.051, INK_COLORS[i], n=12)
                b.cyl((0, 0, 0.141), 0.021, 0.038, "black", n=12, b=0.003)


def print_stack(b, x, y, z, w, d, h, color="sheet"):
    # Reserve the cover stock's thickness within the specified stack height.
    cover = min(0.0018, h * 0.12)
    b.box((x, y, z + (h - cover) * 0.5), (w, d, h - cover), color, 0.003, 0.001, n=1)
    for i in range(1, 7):
        b.box(
            (x, y, z + h * i / 7),
            (w + 0.002, d + 0.002, min(h * 0.04, 0.0015)),
            "linen",
        )
    b.box((x + 0.001, y, z + h - cover * 0.5), (w + 0.002, d + 0.001, cover), "sheet")


def storage(b, seed=5):
    """Open caddy with binders, cases and cardboard file boxes."""
    rand = Random(seed)
    for z in (0.139, 0.608, 1.081, 1.557, 2.025):
        b.box((0, 0, z), (1.593, 0.555, 0.057), "oak", 0.026, 0.006, n=3)
        b.box((0, -0.276, z - 0.021), (1.586, 0.016, 0.028), "dark", 0.004, n=1)
    for x in (-0.754, 0.754):
        for y in (-0.244, 0.244):
            b.box((x, y, 1.034), (0.044, 0.045, 2.064), "bronze", 0.007, 0.003, n=2)
            b.cyl((x, y, 0.015), 0.031, 0.030, "dark", n=12)
    for k, z in enumerate((0.1675, 0.6365, 1.1095, 1.5855)):
        if k % 2 == 0:
            for i in range(3):
                x = (i - 1) * 0.471
                b.box(
                    (x, 0, z + 0.151),
                    (0.436, 0.455, 0.302),
                    "kraft" if k else "gray",
                    0.008,
                    0.003,
                    n=2,
                )
                b.box(
                    (x, 0, z + 0.315),
                    (0.452, 0.469, 0.036),
                    "linen" if k else "black",
                    0.006,
                    n=1,
                )
                b.panel(
                    (x, -0.229, z + 0.181), (0.128, 0.005, 0.069), "ivory", 0.004, n=1
                )
                for j in range(3):
                    b.panel(
                        (x - 0.017 * j, -0.232, z + 0.199 - j * 0.016),
                        (0.107 - 0.034 * j, 0.002, 0.006),
                        "gray",
                    )
        else:
            for i in range(14):
                x = (i - 6.5) * 0.099
                color = rand.choice(
                    ("ivory", "kraft", "slate", "moss", "black", "saddle")
                )
                b.box(
                    (x, -0.031, z + 0.168),
                    (0.088, 0.386, 0.336),
                    color,
                    0.005,
                    0.002,
                    n=1,
                )
                b.panel(
                    (x, -0.226, z + 0.215), (0.056, 0.004, 0.158), "sheet", 0.003, n=1
                )
                b.cyl((x, -0.227, z + 0.079), 0.019, 0.009, "steel", n=10, rot=RX)
                b.cyl((x, -0.232, z + 0.079), 0.013, 0.002, "ink", n=10, rot=RX)
