"""Additional runner emblems, modelled as small industrial sculptures."""

from math import cos, sin, tau, pi
from mathutils import Vector

from robots_mesh import curve, material, section, Y
from robots_heads import ccw, lift, inset, slab


def bezel(p, face, edge, outer, inner, *, depth=112.0, bevel=5.0, y=0.0):
    """Machine an open frame with bevels on both faces and the inside wall."""
    h, f = depth / 2, bevel
    profiles = ((h, f), (h - f, 0), (f - h, 0), (-h, f))
    boundary, bore = ccw(outer), ccw(inner)
    assert len(boundary) == len(bore)
    a = [p.add(lift(inset(boundary, d), y + dy)) for dy, d in profiles]
    b = [p.add(lift(inset(bore, -d), y + dy)) for dy, d in profiles]
    for i in range(1, len(a)):
        p.bridge(edge if i == 2 else face, a[i - 1], a[i])
        p.bridge(edge, b[i], b[i - 1])
    p.bridge(face, a[-1], b[-1], False)
    p.bridge(face, b[0], a[0], False)


def ellipse(z, rx, rz, n=48, x=0, power=1.0):
    return [(x + rx * u, z + rz * v) for u, v in section(n, power)]


def path(start, segments, steps=10):
    pts = []
    for control_a, control_b, end in segments:
        pts.extend(curve(start, control_a, control_b, end, steps)[:-1])
        start = end
    return pts


def prism(p):
    charcoal = material(
        "Graphite crystal", (0.021, 0.033, 0.049), 0.198, 0.63, "metal", coat=0.27
    )
    silver = material("Pearl crystal", (0.825, 0.862, 0.887), 0.216, 0.38, coat=0.49)
    tin = material("Brushed facets", (0.314, 0.379, 0.458), 0.281, 0.62, "metal")
    pearl = material("Quartz point", (0.959, 0.951, 0.931), 0.17, 0.18, coat=0.48)
    outer = [(0, 3), (168, 100), (168, 291), (0, 388), (-168, 291), (-168, 100)]
    slab(p, charcoal, outer, depth=111, bevel=7.0)
    # Offset apex, triangular polished facets and a contrasting pointer blade.
    for sign in (-1, 1):
        outline = [(x, z) for x, z in inset(ccw(outer), 14.0)]
        border = p.add(lift(outline, sign * 54.0))
        vertex = p.add([Vector((sign * 34.0, sign * 106.0, 184.0))])[0]
        p.face(charcoal, border if sign == 1 else border[::-1], False)
        for i, tint in enumerate((tin, charcoal, charcoal, silver, pearl, tin)):
            tri = (border[i - 1], border[i], vertex)
            p.face(tint, tri if sign == -1 else tri[::-1], False)


def aperture(p):
    pearl = material("Alabaster casting", (0.79, 0.785, 0.742), 0.27, 0.18, coat=0.33)
    rim = material("Basalt reveal", (0.09, 0.101, 0.12), 0.22, 0.39)
    bezel(
        p,
        pearl,
        rim,
        ellipse(172, 164, 164, 32, power=0.18),
        ellipse(172, 84, 84, 32, power=0.18),
        depth=144,
        bevel=6.0,
    )
    # A setback inner frame gives the aperture a real sill in side views.
    bezel(
        p,
        rim,
        rim,
        ellipse(172, 88, 88, 32, power=0.18),
        ellipse(164, 64, 71, 32, power=0.18),
        depth=91,
        bevel=2.5,
    )


def wave(p):
    cobalt = material("Lapislazuli", (0.056, 0.179, 0.94), 0.202, 0.18, coat=0.59)
    back = material("Midnight wave", (0.027, 0.093, 0.543), 0.184, 0.21, coat=0.32)
    foam = material("Foam", (0.838, 0.938, 1.0), 0.24, 0.12, coat=0.4)
    outline = path(
        (-216, 170),
        (
            ((-216, 62), (-100, 4), (0, 4)),
            ((112, 4), (177, 80), (189, 180)),
            ((211, 200), (234, 239), (235, 286)),
            ((191, 278), (170, 261), (158, 238)),
            ((147, 272), (102, 295), (75, 299)),
            ((74, 246), (99, 215), (122, 184)),
            ((38, 192), (9, 259), (-89, 262)),
            ((-161, 264), (-216, 230), (-216, 170)),
        ),
        11,
    )
    curl = path(
        (-164, 130),
        (
            ((-91, 87), (-20, 84), (66, 131)),
            ((31, 74), (-23, 55), (-64, 65)),
            ((-105, 75), (-138, 91), (-164, 130)),
        ),
    )
    slab(
        p,
        cobalt,
        outline,
        depth=133,
        bevel=3.5,
        side=back,
        inlays=[
            (ellipse(193, 14, 14, 20, -138), cobalt, back, foam),
            (curl, cobalt, back, foam),
        ],
    )


def eclipse(p):
    black = material("Black pearl", (0.018, 0.021, 0.029), 0.165, 0.42, coat=0.61)
    blade = material("Moonstone", (0.897, 0.878, 0.842), 0.183, 0.29, coat=0.51)
    metal = material("Meteor iron", (0.234, 0.245, 0.289), 0.219, 0.79, "metal")
    bezel(
        p,
        black,
        metal,
        ellipse(177, 173, 173, 64),
        ellipse(177, 113, 113, 64),
        depth=97,
        bevel=5.0,
    )
    slash = ((-177, 0), (-114, 110), (189, 369), (118, 245))
    slab(p, blade, slash, depth=118, bevel=4.5, side=metal)


def loop(p):
    aqua = material("Sea-glass loop", (0.045, 0.716, 0.812), 0.214, 0.18, coat=0.53)
    indigo = material("Petrol loop", (0.039, 0.182, 0.419), 0.20, 0.45, coat=0.44)
    # A continuous twisted figure eight. Front and rear strands exchange depth.
    rail = []
    for i in range(104):
        t = i * tau / 104
        rail.append((186 * sin(t), 42 * cos(t), 149 + 102 * sin(2 * t) + 32 * sin(t)))
    p.tube(aqua, rail, (31, 30), n=12, power=0.54, side=Y, closed=True)
    p.loft(
        indigo,
        (
            (4, 36, 35),
            (9, 46, 40),
            (36, 68, 42),
            (73, 91, 40),
            (105, 66, 34),
            (132, 43, 26),
        ),
        power=0.63,
        n=16,
    )


def ribbon(p):
    iris = material("Iris ribbon", (0.211, 0.095, 0.74), 0.231, 0.19, coat=0.48)
    cyan = material("Ice ribbon", (0.07, 0.574, 0.946), 0.216, 0.17, coat=0.55)
    blue = material("Ink ribbon", (0.043, 0.162, 0.666), 0.226, 0.21, coat=0.57)
    slab(p, blue, ((-175, 9), (-78, 9), (178, 323), (79, 323)), depth=95, bevel=6)
    slab(
        p,
        cyan,
        ((-180, 335), (-114, 251), (114, 251), (177, 335)),
        depth=118,
        bevel=7.0,
    )
    slab(p, iris, ((-183, 3), (-117, 86), (119, 86), (183, 3)), depth=118, bevel=7.0)


def split(p):
    charcoal = material("Carbon brush", (0.018, 0.024, 0.053), 0.187, 0.26, coat=0.65)
    blue = material("Electric blue", (0.035, 0.176, 0.944), 0.208, 0.235, coat=0.48)
    vermilion = material("Vermilion pin", (0.93, 0.061, 0.044), 0.205, 0.18, coat=0.43)
    slab(
        p,
        charcoal,
        (
            (-135, 14),
            (-135, 345),
            (-54, 345),
            (-54, 201),
            (70, 345),
            (166, 345),
            (33, 187),
            (165, 14),
            (63, 14),
            (-54, 166),
            (-54, 14),
        ),
        depth=115,
        bevel=6,
    )
    slab(p, blue, ((-131, 7), (-81, 52), (106, 52), (153, 7)), depth=97, bevel=4)
    for sign in (-1, 1):
        p.ball(vermilion, (-96, sign * 58, 300), (23, 9, 23), n=18, rows=8)


def wing(p):
    gold = material(
        "Champagne wings", (0.875, 0.572, 0.182), 0.245, 0.68, "metal", coat=0.29
    )
    dark = material("Burnished ochre", (0.513, 0.241, 0.048), 0.263, 0.61, "metal")
    sun = material("Solar enamel", (0.979, 0.616, 0.136), 0.204, 0.133, coat=0.59)
    for side in (-1, 1):
        for i in range(3):
            outline = path(
                (39, 78),
                (
                    ((102, 78), (188, 128), (226, 218)),
                    ((168, 174), (98, 167), (33, 155)),
                    ((36, 132), (41, 101), (39, 78)),
                ),
                7,
            )
            points = [(side * (x * (0.79 + 0.1 * i)), z + 58 * i) for x, z in outline]
            slab(p, gold, points, depth=64, bevel=4.0, y=17 * i - 23, side=dark)
    p.spin(dark, (0, 0, 0), ((5, 33), (17, 44), (95, 55), (228, 39)), n=24)
    p.ball(sun, (0, 0, 210), (78, 85, 100), n=28, rows=14)
    p.ball(gold, (0, 0, 300), (39, 41, 40), n=22, rows=10)


def pincers(p):
    scarlet = material("Scarlet clamp", (0.897, 0.043, 0.029), 0.194, 0.183, coat=0.55)
    carmine = material("Carmine edges", (0.435, 0.014, 0.03), 0.221, 0.253, coat=0.42)
    metal = material("Satin hinge", (0.396, 0.411, 0.423), 0.198, 0.78, "metal")
    for s in (-1, 1):
        contour = path(
            (17, 40),
            (
                ((71, 28), (180, 82), (190, 202)),
                ((198, 288), (117, 352), (59, 354)),
                ((118, 287), (106, 226), (64, 198)),
                ((88, 230), (67, 262), (26, 279)),
                ((22, 222), (12, 208), (10, 178)),
                ((8, 118), (12, 82), (17, 40)),
            ),
            11,
        )
        slab(
            p,
            scarlet,
            [(s * x, z) for x, z in contour],
            depth=108,
            bevel=5.0,
            side=carmine,
        )
    p.rod(carmine, (0, -66, 80), (0, 66, 80), 76, n=32, bevel=7)
    p.rod(metal, (0, -69, 80), (0, 69, 80), 39, n=24, bevel=3)
    p.rod(carmine, (0, -70, 80), (0, 70, 80), 23, n=8)


def gear(p):
    bronze = material("Milled copper", (0.74, 0.32, 0.114), 0.265, 0.744, "metal")
    steel = material("Anodized copper", (0.421, 0.135, 0.045), 0.255, 0.706, "metal")
    glass = material("Turquoise rotor", (0.094, 0.705, 0.692), 0.149, 0.266, coat=0.63)
    contour, core = [], []
    for i in range(10):
        for phase, r in ((-0.36, 145), (-0.22, 186), (0.22, 186), (0.36, 145)):
            t = (i + phase) * tau / 10 + pi / 2
            contour.append((r * cos(t), 189 + r * sin(t)))
            core.append((72 * cos(t), 189 + 72 * sin(t)))
    bezel(p, bronze, steel, contour, core, depth=107, bevel=5)
    p.rod(steel, (0, -61, 189), (0, 61, 189), 89, n=36, bevel=5)
    p.ball(glass, (0, 0, 189), (65, 81, 65), n=24, rows=12)


def cortex(p):
    iris = material("Heather ceramic", (0.551, 0.255, 0.571), 0.222, 0.149, coat=0.48)
    orchid = material("Orchid ceramic", (0.779, 0.361, 0.652), 0.226, 0.151, coat=0.5)
    lilac = material("Pale mauve", (0.869, 0.565, 0.845), 0.235, 0.121, coat=0.48)
    core = material("Aubergine core", (0.175, 0.104, 0.224), 0.316, 0.241, coat=0.26)
    p.spin(core, (0, 0, 0), ((1, 29), (10, 42), (81, 62), (221, 55)), n=20)
    p.ball(core, (0, 0, 177), (156, 63, 139), n=24, rows=12)
    for s in (-1, 1):
        p.ball(iris, (s * 68, 0, 240), (65, 90, 103), n=20, rows=10)
        p.ball(orchid, (s * 133, 0, 184), (70, 84, 100), n=20, rows=10)
        p.ball(iris, (s * 82, 0, 103), (74, 81, 65), n=20, rows=10)
        for sign in (-1, 1):
            path_a = curve(
                (s * 63, sign * 78, 91),
                (s * 167, sign * 71, 178),
                (s * 19, sign * 88, 139),
                (s * 39, sign * 81, 252),
                12,
            )
            path_b = curve(
                (s * 99, sign * 74, 214),
                (s * 151, sign * 81, 246),
                (s * 167, sign * 68, 213),
                (s * 163, sign * 77, 156),
                9,
            )
            p.tube(lilac, path_a, 9, side=Y)
            p.tube(lilac, path_b, 9, side=Y)
            for point in (path_a[0], path_a[-1], path_b[0], path_b[-1]):
                p.ball(lilac, point, (12, 12, 12), n=8, rows=5)


BADGES = (
    ("cursor-cli", prism),
    ("opencode-cli", aperture),
    ("dsh-cli", wave),
    ("grok-cli", eclipse),
    ("devin-cli", loop),
    ("glm-cli", ribbon),
    ("kimi-cli", split),
    ("hermes-cli", wing),
    ("openclaw-cli", pincers),
    ("custom-cli", gear),
    ("brain", cortex),
)
