"""Original track graphics, spectators and timing crews for the Coast Cup."""

from math import sin, cos, pi
from random import Random

from redwood_land import SOIL, UP, v, heading, terrain_at
from stations_kit import RX, RY, xf


def text(site, matrix, label, height, key="Ivory"):
    # Blender's bundled typeface produces real bevelled geometry in the scene stream.
    import bpy

    name = f"Course lettering | {label}"
    part = bpy.data.curves.new(name, type="FONT")
    part.align_x = "CENTER"
    part.align_y = "CENTER"
    part.body = label
    part.size = height
    part.resolution_u = 4
    part.extrude = 0.006
    part.bevel_depth = 0.0018
    part.bevel_resolution = 1
    part.space_character = 1.044
    part.materials.append(site.palette[key])
    obj = bpy.data.objects.new(name, part)
    site.collection.objects.link(obj)
    obj.matrix_world = matrix @ xf(rot=RX)


def emblem(b, kind, tint):
    if kind == 0:
        # Parallel crests.
        for j in range(3):
            pts = [
                v(
                    (i / 12 - 0.5) * 0.903,
                    0.0,
                    0.079 * sin(0.585 * i) - 0.179 * j + 0.177,
                )
                for i in range(13)
            ]
            b.tube(pts, 0.036, tint, n=5)
    elif kind == 1:
        for i in range(3):
            with b.at((-0.264 + i * 0.268, 0.0, 0.0), (0, 0.369, 0)):
                b.panel((0, 0, 0), (0.138, 0.019, 0.604 - 0.11 * i), tint, 0.018, n=1)
    elif kind == 2:
        for i in range(3):
            for j in range(4):
                if (i + j) % 2 == 0:
                    b.panel(
                        ((j - 1.5) * 0.187, 0.0, (i - 1) * 0.177),
                        (0.184, 0.018, 0.174),
                        tint,
                    )
    else:
        for j in (-1, 1):
            b.tube(
                [
                    v(x, 0, z)
                    for x, z in (
                        (-0.341 + 0.121 * j, -0.22),
                        (0.121 * j, 0.237),
                        (0.341 + 0.121 * j, -0.22),
                    )
                ],
                0.041,
                tint,
                n=5,
            )


def board(b, index, bg, tint):
    for x in (-2.41, 2.41):
        b.box((x, 0.063, 0.862), (0.111, 0.148, 1.724), "rail", 0.016, 0.005, n=2)
        b.box((x, 0.063, 0.131), (0.448, 0.469, 0.262), "barrier", 0.031, 0.011, n=2)
    b.panel((0, 0.027, 1.47), (6.443, 0.197, 1.322), "frame", 0.061, 0.014, n=3)
    b.panel((0, -0.074, 1.47), (6.334, 0.029, 1.217), bg, 0.039, 0.005, n=3)
    b.panel((0, -0.094, 0.902), (6.282, 0.016, 0.057), tint, 0.009, n=1)
    with b.at((-2.461, -0.128, 1.483)):
        emblem(b, index, tint)
    b.panel((-1.728, -0.103, 1.487), (0.023, 0.026, 0.833), tint)
    for x in (-3.027, 3.027):
        for z in (1.016, 1.921):
            b.cyl((x, -0.097, z), 0.023, 0.024, "alloy", rot=RX, n=8)


def banners(site, path):
    site.section("Course graphics")
    coords = (
        (-14.0, -31.4, "TIDELINE", "navy", "Seafoam", 0),
        (16.9, -31.4, "COAST CUP", "Tomato", "Ivory", 2),
        (44.2, -17.2, "PACIFIC", "Collective", "Marigold", 1),
        (45.7, -5.24, "SECTOR  01", "Marine blue", "Ivory", 3),
        (53.5, 10.48, "EAST RISE", "Wine", "Ivory", 3),
        (63.8, 24.32, "COAST CUP", "Tomato", "Ivory", 2),
        (61.3, 40.31, "WINDWARD", "navy", "Seafoam", 0),
        (-61.3, 40.31, "HEADLAND", "Wine", "Ivory", 3),
        (-63.7, 28.22, "TIDELINE", "navy", "Seafoam", 0),
        (-57.1, 14.4, "SECTOR  03", "Collective", "Marigold", 1),
        (-46.3, 0.32, "CYPRESS", "Marine blue", "Ivory", 3),
        (-45.46, -5.69, "LONG BAY", "navy", "Seafoam", 0),
        (-45.24, -16.31, "COAST CUP", "Tomato", "Ivory", 2),
    )
    for x, y, label, bg, tint, k in coords:
        p, t, n = min(path, key=lambda q: (q[0] - v(x, y)).length_squared)
        matrix = xf(p + n * 9.367 + UP * SOIL, heading(t) + pi)
        site.instance(
            f"Course marker | {bg} | {k}", matrix, lambda b: board(b, k, bg, tint)
        )
        text(site, matrix @ xf((0.681, -0.111, 1.477)), label, 0.745, "Bright")
    for s in (-1, 1):
        m = xf((80.115 * s, 25.351, SOIL), -pi * 0.5 * s)
        for k in range(3):
            p = m @ xf(((k - 1) * 9.61, -0.759, 0.651))
            text(site, p, ("MONTEREY", "COAST CUP", "GRAND PRIX")[k], 0.734, "Ivory")
        text(
            site,
            m @ xf((0.0, -2.309, 9.951)),
            "P A C I F I C" if s > 0 else "C Y P R E S S",
            0.377,
            "Bright",
        )
    for i, word in enumerate(("T I M I N G", "P I T   L A N E", "S E R V I C E")):
        text(site, xf(((i - 1) * 18.33, 69.391, 3.486)), word, 0.217, "Bright")


def spectator(b, key):
    # A compact non-articulated field robot, seated in the same shell as the terrace seats.
    rng = Random(8822 + key * 451)
    tone = (
        "Tomato",
        "Ivory",
        "Mist blue",
        "yellow",
        "Seafoam",
        "Marine blue",
        "Wine",
        "Marigold",
        "Ivory",
        "navy",
        "Overcast",
        "Ivory",
    )[key]
    pitch = rng.uniform(-0.116, 0.112)
    gaze = rng.uniform(-0.49, 0.49)
    with b.at((0, -0.023, 0.446), (pitch, 0.0, gaze * 0.3)):
        b.lathe(
            (0, 0, 0),
            [
                (0, 0.119),
                (0.029, 0.156),
                (0.117, 0.147),
                (0.309, 0.189),
                (0.391, 0.168),
                (0.431, 0.104),
            ],
            tone,
            n=7,
            oval=0.691,
        )
        b.cyl((0, 0, 0.458), 0.076, 0.077, "frame", n=6)
        b.cyl(
            (0, 0, 0.331),
            0.181,
            0.044,
            "Ivory" if key % 2 else "frame",
            n=7,
            oval=0.686,
        )
        with b.at((0, 0, 0.583), (-0.088, 0.0, gaze)):
            b.box(
                (0, 0, 0),
                (0.284, 0.261, 0.254),
                tone if key % 3 else "Overcast",
                0.067,
                0.041,
                n=2,
            )
            b.panel(
                (0, -0.118, -0.009),
                (0.249, 0.082, 0.141),
                "Collective",
                0.041,
                0.014,
                n=2,
            )
            for s in (-1, 1):
                b.panel(
                    (s * 0.052, -0.163, -0.009),
                    (0.038, 0.011, 0.036),
                    "Bright",
                    0.011,
                    n=1,
                )
                b.cyl((s * 0.144, 0, -0.016), 0.058, 0.026, "Wire", rot=RY, n=6)
            if key % 3 == 0:
                b.cyl(
                    (0, -0.021, 0.096), 0.179, 0.036, "red" if key % 2 else "navy", n=8
                )
        for s in (-1, 1):
            a = v(s * 0.161, 0.0, 0.338)
            c = v(s * 0.206, -0.149, 0.186)
            d = v(s * 0.087, -0.316, 0.223)
            if key in (0, 3, 7, 10) and (s == 1 or key == 7):
                c = v(s * 0.204, -0.154, 0.476)
                d = v(s * 0.234, -0.201, 0.685)
            elif key == 5:
                d = v(s * 0.105, -0.267, 0.45)
            b.rod(a, c, 0.049, tone, n=6)
            b.rod(c, d, 0.042, "Wire", n=6)
            b.cyl(d, 0.046, 0.069, "frame", n=6)
    for s in (-1, 1):
        x = s * 0.089
        b.rod((x, -0.035, 0.506), (x, -0.29, 0.49), 0.066, "navy", n=6)
        b.rod((x, -0.29, 0.49), (x, -0.331, 0.113), 0.054, "gunmetal", n=6)
        b.box((x, -0.386, 0.089), (0.127, 0.223, 0.118), "frame", 0.036, n=1)


def terraces(site):
    site.section("Coast Cup gallery")
    rng = Random(468)
    for s in (-1, 1):
        m = xf((80.115 * s, 25.351, SOIL), -pi * 0.5 * s)
        for i in range(10):
            for z in range(3):
                chance = rng.uniform(0.421, 0.937)
                for k in range(14):
                    if rng.random() > chance:
                        continue
                    key = rng.randrange(12)
                    x = (z - 1) * 9.72 + (k - 6.5) * 0.564
                    q = m @ xf(
                        (x, i * 0.884, 1.311 + i * 0.481),
                        rng.uniform(-0.104, 0.094),
                        rng.uniform(0.924, 1.073),
                    )
                    site.instance(f"Spectator {key:02}", q, lambda b: spectator(b, key))


def pennant(b, key):
    b.cyl((0, 0, 2.937), 0.041, 5.874, "rail", n=8, b=0.009)
    b.cyl((0, 0, 0.127), 0.151, 0.254, "barrier", n=8, b=0.009)
    b.cyl((0, 0, 5.896), 0.067, 0.084, "Marigold", n=8, b=0.007)
    color = ("Tomato", "Seafoam", "Marigold", "Marine blue")[key]
    for j in range(8):
        pts = []
        for i in range(13):
            x = i / 12
            for z in (j / 8, (j + 1) / 8):
                y = x * (0.132 * sin(x * 8.116 + z * 0.699) + 0.047 * cos(x * 15.42))
                pts.append(
                    (
                        0.046 + 1.901 * x,
                        y,
                        4.604 + 1.118 * z - 0.27 * x + 0.112 * x * sin(x * 6.66),
                    )
                )
        shade = "Sail" if j in (1, 5) else color
        b.add(pts, [(i, i + 2, i + 3, i + 1) for i in range(0, 24, 2)], shade)


def poles(site):
    site.section("Race paddock flags")
    for s in (-1, 1):
        for j in range(6):
            pos = v(s * (39.16 + j * 3.077), -46.7 + 1.234 * j, SOIL)
            pos.z = terrain_at(pos.x, pos.y, True)
            key = (j + (1 if s > 0 else 0)) % 4
            site.instance(
                f"Regatta colours {key}",
                xf(pos, 0.284 + 0.17 * sin(j)),
                lambda b: pennant(b, key),
            )
        for j in range(5):
            x = s * (92.38 + j * 0.454)
            y = 11.2 + j * 6.58
            key = (j + 1) % 4
            site.instance(
                f"Regatta colours {key}",
                xf((x, y, terrain_at(x, y, True)), 0.409),
                lambda b: pennant(b, key),
            )
    for j in range(7):
        key = (j + 2) % 4
        site.instance(
            f"Regatta colours {key}",
            xf(((j - 3) * 7.951, 86.51, SOIL), 0.321),
            lambda b: pennant(b, key),
        )
