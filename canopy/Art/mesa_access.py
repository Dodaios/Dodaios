"""Canyon walk, visitor bridge, rim overlook and solar service road."""

from math import sin, cos, tau, pi
from random import Random

from mesa_base import AXIS, LOW, UP, YAW, SPAN, GROUND, WALK, RIDGE, v, world
from pavement import Network, joint
from redwood_land import frames, resample, strip, heading
from stations_kit import xf, RY, bezier


KERB = ((0.035, "gold"), (0.067, "corten"))
# The splayed landing in tram coordinates, and the foot of its stair.
LANDING = (-13.71, 0, 5.143, 4.54)
STAIR = -11.55


def route(ctrl, n, loop=False):
    points = []
    for group in ctrl:
        points.extend(bezier(*(v(x, y) for x, y in group), 32)[:-1])
    if not loop:
        points.append(v(*ctrl[-1][-1]))
    return frames(resample(points, n, loop), loop)


def foothold():
    return route(
        (
            ((-25.0, -27.76), (-8.0, -27.76), (8.0, -27.76), (25.0, -27.76)),
            ((25.0, -27.76), (34.12, -27.76), (37.554, -23.641), (37.554, -14.347)),
            ((37.554, -14.347), (37.554, -5.17), (38.34, 6.17), (38.34, 15.46)),
            ((38.34, 15.46), (38.34, 23.89), (34.53, 26.86), (26.42, 26.86)),
            ((26.42, 26.86), (9.58, 26.86), (-9.58, 27.452), (-26.167, 27.452)),
            ((-26.167, 27.452), (-35.513, 27.452), (-38.77, 23.13), (-38.77, 13.43)),
            ((-38.77, 13.43), (-38.77, 4.76), (-38.84, -5.29), (-38.84, -13.21)),
            ((-38.84, -13.21), (-38.84, -21.6), (-34.763, -27.76), (-25.0, -27.76)),
        ),
        257,
        True,
    )


def kerbs(b, path):
    """Run the brass and steel edge round the walk and into each landing."""
    walk = Network(fillet=0.9, cell=0.1)
    edge = sum(w for w, _ in KERB)
    walk.path([p for p, _, _ in path], 1.044 + edge, None, "Garden walk", loop=True)
    x, y, length, width = LANDING
    at = LOW + AXIS * x
    along = (AXIS.x, AXIS.y)
    size = (length + 2 * edge, width + 2 * edge)
    walk.slab(at.x, at.y, *size, "honed", "Tram landing", 0.241, along)
    foot = LOW + AXIS * (STAIR + 1)
    walk.void(foot.x, foot.y, 2, width - 0.34, "Tram stair", along)
    # The threshold keeps its own slabs. Pale stone fills its two flares.
    for key, name in ((None, "Main threshold"), ("honed", "")):
        walk.slab(0, -25.64, 9.76 + 2 * edge, 2.52, key, name)
    # The bridge deck continues the walk, so the edge stops at its two corners.
    walk.slab(0, -28.4, 7.31 + 2 * edge, 1.2, "honed", "Wash bridge")
    walk.void(0, -29.84, 2, 9, "Wash bridge deck", (0, -1), 7)
    walk.build(b, WALK + 0.001, KERB, (0.006, 0.09, "joint"))


def paving(b, path):
    rng = Random(76)
    rows = []
    for p, t, n in path:
        rows.append(
            [
                p + n * d + UP * (WALK + h)
                for d, h in (
                    (-1.144, -2.241),
                    (-1.144, -0.017),
                    (1.144, -0.017),
                    (1.144, -2.241),
                )
            ]
        )
    strip(b, rows, "joint")
    for s in (-1, 1):
        strip(
            b,
            [
                [p + n * (1.151 * s) + UP * (WALK + h) for h in (-0.351, -0.071)]
                for p, _, n in path
            ],
            "bluff",
            reverse=s > 0,
        )
    for i, (p, t, n) in enumerate(path):
        q, u, m = path[(i + 1) % len(path)]
        for a, c in ((-1.041, -0.183), (-0.174, 1.039)):
            key = rng.choice(("honed", "flagstone", "fossil", "flagstone"))
            pts = (
                p + n * a + t * 0.005,
                p + n * c + t * 0.005,
                q + m * c - u * 0.005,
                q + m * a - u * 0.005,
            )
            center = sum(pts, v(0, 0)) * 0.25
            risers = [
                [f + UP * (WALK + z) + (center - f).normalized() * w for f in pts]
                for w, z in ((0, -0.047), (0, -0.009), (0.011, 0))
            ]
            b.stack(risers, key)
    kerbs(b, path)
    # The stone threshold sits just below the main doorway.
    b.box((0, -25.587, WALK - 0.044), (9.733, 2.214, 0.062), "joint", 0.033, 0.008, n=2)
    for i in range(-5, 6):
        b.box(
            (i * 0.881, -25.594, WALK - 0.016),
            (0.871, 2.174, 0.036),
            "honed" if i % 2 else "flagstone",
            0.009,
            0.004,
            n=2,
        )
    for s in (-1, 1):
        b.box(
            (s * 4.876, -25.613, WALK - 0.002),
            (0.051, 2.115, 0.016),
            "bronze",
            0.007,
            0.003,
            n=2,
        )
    # The lower tram stair and the perimeter path meet on a splayed landing.
    with b.at(LOW, YAW):
        b.box(
            (LANDING[0], LANDING[1], WALK - LOW.z - 0.118),
            (*LANDING[2:], 0.211),
            "flagstone",
            0.241,
            0.031,
            n=4,
        )
        for i in range(5):
            for j in range(5):
                x, y = -15.632 + i * 0.902, (j - 2) * 0.852
                corners = [
                    b.frame @ v(x + 0.447 * s, y + 0.422 * t)
                    for s in (-1, 1)
                    for t in (-1, 1)
                ]
                # Whole slabs only. The mouth itself is one honed threshold.
                if (
                    min((c.xy - p.xy).length for c in corners for p, _, _ in path)
                    < 1.17
                ):
                    continue
                b.box(
                    (x, y, WALK - LOW.z - 0.0055),
                    (0.894, 0.844, 0.017),
                    "honed",
                    0.009,
                    0.004,
                    n=1,
                )


def boardwalk(b):
    # A shallow structural arch carries the crossing above the dry channel.
    for sign in (-1, 1):
        x = sign * 3.707
        for y in (-7.986, 7.986):
            b.box((x, y, -1.052), (0.846, 1.142, 2.104), "bluff", 0.104, 0.017, n=3)
            b.box((x, y, -0.294), (0.937, 1.292, 0.441), "corten", 0.103, 0.016, n=3)
        beam = []
        for i in range(25):
            t = i / 24.0
            z = -1.783 + 1.414 * sin(t * pi)
            p0 = v(x, 17.716 * (t - 0.5), z)
            beam.append(p0)
            if i % 2 == 0:
                b.rod(p0, v(x, p0.y, -0.122), 0.043, "bronze", n=8)
        b.tube(beam, 0.151, "corten", n=10)
        b.box((x, 0, -0.173), (0.331, 18.424, 0.263), "corten", 0.032, 0.009, n=2)
        b.box((x, 0, 0.561), (0.062, 18.136, 0.926), "rail")
        b.box((x, 0, 1.086), (0.106, 18.476, 0.081), "oak", 0.034, 0.009, n=3)
        b.box((x, 0, 0.117), (0.104, 18.472, 0.104), "bronze", 0.031, 0.009, n=2)
        b.box((x - sign * 0.051, 0, 0.114), (0.009, 18.417, 0.035), "halo")
        for k in range(13):
            y = (k - 6) * 1.516
            b.box((x, y, 0.514), (0.078, 0.081, 1.093), "bronze", 0.019, 0.005, n=2)
            b.box((x, y, 0.139), (0.149, 0.154, 0.278), "corten", 0.023, 0.008, n=2)
            b.box((x, y, 0.284), (0.138, 0.142, 0.028), "gold", 0.021, 0.006, n=2)
    b.box((0, 0, -0.118), (7.526, 18.426, 0.152), "bronze", 0.036, 0.01, n=2)
    for i in range(68):
        y = (i - 33.5) * 0.271
        for s in (-1, 1):
            b.box(
                (s * 1.829, y, -0.035),
                (3.649, 0.263, 0.071),
                "cedar" if i % 6 == 0 else "oak",
                0.007,
                0.004,
                n=1,
            )
    for x in (-2.681, -0.949, 0.949, 2.681):
        b.box((x, 0, -0.229), (0.163, 18.413, 0.141), "bronze", 0.011, 0.004, n=1)


def walklight(b):
    b.box((0, 0, 0.026), (0.327, 0.236, 0.052), "bronze", 0.031, 0.007, n=2)
    for s in (-1, 1):
        b.box((s * 0.092, 0, 0.338), (0.067, 0.177, 0.627), "corten", 0.013, 0.003, n=2)
    b.box((0, 0, 0.638), (0.273, 0.187, 0.062), "bronze", 0.024, 0.007, n=2)
    b.box((0, 0, 0.512), (0.117, 0.133, 0.163), "halo", 0.014, 0.004, n=2)


def bench(b):
    b.box((0, 0.026, 0.188), (2.661, 0.588, 0.376), "bluff", 0.076, 0.016, n=3)
    b.box((0, 0.023, 0.349), (2.721, 0.611, 0.056), "bronze", 0.064, 0.014, n=3)
    b.box((0, -0.288, 0.336), (2.547, 0.016, 0.027), "halo")
    for j in range(5):
        b.box(
            (0, (j - 2) * 0.137, 0.411), (2.907, 0.126, 0.083), "oak", 0.033, 0.009, n=2
        )
    for s in (-1, 1):
        b.box(
            (s * 1.243, 0.266, 0.597),
            (0.076, 0.082, 0.438),
            "bronze",
            0.017,
            0.005,
            n=2,
        )
    for j in range(3):
        b.box(
            (0, 0.243, 0.562 + j * 0.119),
            (2.881, 0.068, 0.106),
            "oak",
            0.023,
            0.007,
            n=3,
        )


def overlook(b):
    # Local +X looks away from the canyon. The outer half of the viewing deck is clear.
    radius = 6.01
    b.cyl((0, 0, -0.286), radius, 0.532, "corten", n=96, b=0.064)
    b.cyl((0, 0, -0.157), radius + 0.026, 0.089, "bronze", n=96, b=0.018)
    b.cyl((0, 0, -0.041), radius - 0.062, 0.081, "honed", n=96, b=0.026)
    for j in range(32):
        with b.at(rot=tau * j / 32):
            b.box((3.765, 0, 0.002), (4.216, 0.026, 0.005), "bronze")
            b.box((1.423, 0, 0.005), (0.317, 0.039, 0.008), "gold")
    b.cyl((0, 0, 0.005), 1.179, 0.014, "bronze", n=64, b=0.004)
    b.cyl((0, 0, 0.013), 1.118, 0.009, "patina", n=64, b=0.003)
    for i in range(8):
        with b.at((0, 0, 0.021), i * pi * 0.25):
            b.add(
                ((0, 0, 0), (0.29, -0.117, 0), (1.011, 0, 0), (0.29, 0.117, 0)),
                [(0, 1, 2, 3)],
                "gold",
            )
    pts = []
    for i in range(31):
        a = 0.387 * pi + i * 1.226 * pi / 30
        p = v(cos(a), sin(a)) * 5.842
        b.cyl(p + UP * 0.552, 0.027, 1.104, "bronze", n=8)
        if i:
            prev = pts[-1]
            b.add(
                (prev + UP * 0.047, p + UP * 0.047, p + UP * 1.073, prev + UP * 1.073),
                [(0, 1, 2, 3)],
                "rail",
            )
        pts.append(p)
    b.tube([p + UP * 1.101 for p in pts], 0.052, "oak", n=12)
    b.tube([p + UP * 0.037 for p in pts], 0.036, "bronze", n=10)
    for s in (-1, 1):
        b.box(
            (-0.767, s * 3.11, -4.626),
            (0.579, 0.564, 8.981),
            "bluff",
            0.055,
            0.019,
            n=3,
        )
        b.beam(
            (-0.768, s * 3.11, -3.393),
            (-4.366, s * 3.11, -0.429),
            0.219,
            0.229,
            "bronze",
            r=0.021,
            bv=0.007,
            n=3,
        )
    # Pivoting binoculars.
    for y in (-1.9, 1.91):
        with b.at((-4.672, y, 0.0), -0.27 * y):
            b.cyl((0, 0, 0.081), 0.229, 0.158, "bronze", n=16, b=0.016)
            b.cyl((0, 0, 0.741), 0.066, 1.329, "alum", n=14, b=0.009)
            b.box((0, 0, 1.372), (0.231, 0.421, 0.178), "frame", 0.061, 0.014, n=4)
            for s in (-1, 1):
                b.cyl(
                    (-0.124, s * 0.118, 1.449),
                    0.098,
                    0.431,
                    "alum",
                    rot=RY,
                    n=16,
                    b=0.011,
                )
                b.cyl(
                    (0.112, s * 0.118, 1.449),
                    0.077,
                    0.091,
                    "seal",
                    rot=RY,
                    n=14,
                    b=0.006,
                )
                b.cyl(
                    (-0.341, s * 0.118, 1.449),
                    0.081,
                    0.027,
                    "pv",
                    rot=RY,
                    n=16,
                    b=0.006,
                )


def upper_walk(b):
    # Gentle accessible ramp across the saddle from the last riser.
    pts = bezier(
        (12.36, 0, 0.0945),
        (18.733, 0.051, 0.172),
        (17.449, 8.734, 0.76),
        (8.886, 11.741, 0.825),
        21,
    )
    path = frames(pts, False)
    rows = []
    for p, _, n in path:
        rows.append(
            [
                p + n * d + UP * h
                for d, h in (
                    (-1.146, -0.537),
                    (-1.146, 0.0),
                    (1.146, 0.0),
                    (1.146, -0.537),
                )
            ]
        )
    strip(b, rows, "flagstone", open_loop=True)
    for sign in (-1, 1):
        rail = [p + n * (1.106 * sign) + UP * 0.837 for p, _, n in path]
        b.tube(rail, 0.032, "bronze", n=8)
        for p in rail[::2]:
            b.cyl(p - UP * 0.426, 0.024, 0.852, "bronze", n=8)
    b.box((11.97, 0, 0.024), (1.012, 3.719, 0.129), "honed", 0.109, 0.021, n=3)


def footing(b):
    from campus_shell import survey
    from campus_geom import offset_path

    base = [v(p.x, p.y) for p in survey()[0]]
    side = offset_path(base, -0.348)
    # Continuous heel under the building raft. It closes the movement joint
    # without changing the existing entrance treads or the internal floor.
    for z, top, key in ((-0.953, -0.477, "flagstone"), (-0.477, -0.424, "bronze")):
        strip(b, [[p + UP * z, p + UP * top] for p in side], key)
    b.box((0, -23.673, -0.756), (8.631, 0.523, 0.631), "bluff", 0.056, 0.011, n=2)


def apron(site):
    site.section("Garden approach")
    path = foothold()
    site.instance("Sandstone footing", xf(), footing)
    site.instance("Split flagstone", xf(), lambda b: paving(b, path))
    site.instance("Wash bridge", xf((0, -38.047, WALK)), boardwalk)
    for i, (p, t, n) in enumerate(path):
        if i % 10 == 4 and not (
            (p.y < -21 and abs(p.x) < 7) or (p.x > 32.0 and p.y < -9.0)
        ):
            site.instance(
                "Walk light", xf(p + n * 1.032 + UP * WALK, heading(t)), walklight
            )
    for x, y, a in (
        (-17.113, -25.136, 0),
        (17.113, -25.136, 0),
        (-36.712, 1.393, pi / 2),
        (36.5, 0.129, -pi / 2),
    ):
        site.instance("Gallery bench", xf((x, y, GROUND), a), bench)
    site.section("Summit")
    site.instance(
        "Compass deck", xf(world(SPAN + 3.46, 12.148, RIDGE + 0.815), YAW), overlook
    )
    site.instance("Rim approach", xf(world(SPAN, 0, RIDGE), YAW), upper_walk)
    joint("Main entrance", 0, -25.16, WALK, (0, 1), 7, steps=True, reach=(2.4, 0.5))
    for name, u, w, z, s in (
        ("Rim approach at tram stair", 12.3, 0, 0.089, 1),
        ("Rim approach at compass deck", 9.4, 11.6, 0.82, -1),
    ):
        q = world(SPAN + u, w, RIDGE + z)
        joint(name, *q, (AXIS.x * s, AXIS.y * s), 2, reach=(0.6, 1.4))
    site.anchor(
        "MesaOverlook", xf(world(SPAN + 1.52, 12.148, RIDGE + 0.815), YAW - pi / 2)
    )
    return path


def highway():
    return route(
        (
            ((-119.0, 145.0), (-123.0, 117.0), (-109.24, 66.1), (-109.24, 19.7)),
            ((-109.24, 19.7), (-109.24, 6.3), (-109.03, -12.68), (-109.03, -24.3)),
            ((-109.03, -24.3), (-109.03, -48.52), (-90.89, -63.62), (-65.66, -63.62)),
            ((-65.66, -63.62), (-39.8, -63.62), (-11.72, -64.83), (14.78, -64.83)),
            ((14.78, -64.83), (58.11, -64.83), (78.24, -85.112), (105.392, -91.886)),
            (
                (105.392, -91.886),
                (129.16, -97.815),
                (154.99, -94.156),
                (182.11, -111.1),
            ),
        ),
        293,
    )


def service_drive(b, canyon, path, rows):
    """Drape a drive over the sand from the highway edge to the array gate."""
    k = min(range(len(path)), key=lambda i: (path[i][0] - v(-109, -25.4)).length)
    edge = rows[k][1]
    line = [edge.lerp(v(-96, -25.4), i / 14) for i in range(14)]
    line += [v(-96 + i * 0.7, -25.4) for i in range(19)]
    line += bezier(
        v(-82.7, -25.4), v(-80.6, -25.4), v(-79.63, -24.4), v(-79.63, -22.4), 9
    )
    line.append(v(-79.63, -20.6))
    side = sorted(
        (q[1] for q in rows if q[1].x < -90 and q[1].y > -45), key=lambda q: q.y
    )

    def verge(y):
        i = next(i for i, q in enumerate(side) if q.y > y)
        a, c = side[i - 1 : i + 1]
        return a.lerp(c, (y - a.y) / (c.y - a.y))

    across = []
    for i, (p, _, n) in enumerate(frames([v(q.x, q.y) for q in line], False)):
        half = 2.1 + 2.0 * max(0.0, 1 - i / 6) ** 2
        blend = max(0.0, 1 - i / 6)
        row = []
        for d in (-1.06, -1, -0.66, -0.33, 0, 0.33, 0.66, 1, 1.06):
            q = p + n * half * d
            # Fade into the sand just inside the gate.
            deep = 0.012 if i == len(line) - 1 else 0.06
            low = deep if abs(d) <= 1 else -0.12
            # The first row is the edge of the highway itself, bend and grade.
            if blend:
                lip = verge(q.y)
                q.x += (lip.x - 0.04 - edge.x) * blend
                low += 0.004 * blend
                rise = lip.z - canyon.ground(lip.x, lip.y).z - 0.06
                low += rise * blend
            row.append(v(q.x, q.y, canyon.ground(q.x, q.y).z + low))
        across.append(row)
    strip(b, across, "macadam", open_loop=True)
    joint("Solar drive at highway", edge.x, edge.y, edge.z, (1, 0), 6)
    gate = canyon.ground(-79.63, -22.64)
    joint(
        "Solar drive at array gate",
        gate.x,
        gate.y,
        gate.z + 0.06,
        (0, 1),
        4,
        reach=(2.0, 2.4),
    )


def road(b, canyon, path):
    # A crowned two-lane road. Read pavement heights from the same triangles as the sand.
    rows = []
    for p, t, n in path:
        deck = []
        for d in (-5.577, -4.267, -3.134, 0.0, 3.134, 4.267, 5.577):
            q = p + n * d
            base = canyon.ground(q.x, q.y)
            deck.append(
                base + UP * (0.178 - 0.013 * abs(d) if abs(d) < 5.4 else -0.024)
            )
        rows.append(deck)
    strip(b, [r[1:6] for r in rows], "road", open_loop=True)
    for end in (0, 5):
        strip(b, [r[end : end + 2] for r in rows], "wash", open_loop=True)
    entry = [abs(p.x) < 23.5 and -70 < p.y < -55 for p, _, _ in path]
    drive = [abs(p.y + 25.4) < 4.2 and p.x < -100 for p, _, _ in path]
    for d, w, key in (
        (-0.111, 0.097, "safety"),
        (0.111, 0.097, "safety"),
        (-3.472, 0.121, "roadwhite"),
        (3.472, 0.121, "roadwhite"),
    ):

        def at(r, x):
            widths = (-5.577, -4.267, -3.134, 0.0, 3.134, 4.267, 5.577)
            i = next(
                i for i in range(len(widths) - 1) if widths[i] <= x <= widths[i + 1]
            )
            return (
                r[i].lerp(r[i + 1], (x - widths[i]) / (widths[i + 1] - widths[i]))
                + UP * 0.009
            )

        line = [[at(row, d - w * 0.5), at(row, d + w * 0.5)] for row in rows]
        for i in range(len(line) - 1):
            # Broken along the visitor lot and open at the solar drive.
            mouth = d == -3.472 and ((entry[i] and i % 4 > 1) or drive[i])
            if not mouth:
                strip(b, line[i : i + 2], key, open_loop=True)
    for j in range(0, len(path), 6):
        p, t, n = path[j]
        b.box(
            rows[j][3] + UP * 0.011,
            (0.074, 0.108, 0.022),
            "safety",
            0.017,
            0.006,
            n=1,
            rot=heading(t),
        )
    # Shouldered service and visitor aprons on the inside of the curve.
    b.box((0, -52.66, -0.491), (39.614, 11.063, 0.228), "macadam", 1.281, 0.036, n=8)
    ramps = []
    for (p, _, _), row in zip(path, rows, strict=True):
        if abs(p.x) < 26.5 and -70 < p.y < -55:
            q = row[1]
            f = min(1.0, max(0.0, (abs(p.x) - 18.4) / 7.6))
            f = f * f * (3 - 2 * f)
            top = v(p.x, -58.1 + (q.y + 58.1) * f, -0.3755 + (q.z + 0.3755) * f)
            ramps.append([v(top.x, top.y + 0.12, -0.6), top, top.lerp(q, 0.5), q])
    strip(b, ramps, "macadam", open_loop=True)
    service_drive(b, canyon, path, rows)
    k = min(
        range(len(path)), key=lambda i: abs(path[i][0].x) + 99 * (path[i][0].y > -50)
    )
    edge = rows[k][1]
    joint("Visitor lot at highway", edge.x, edge.y, edge.z, (0, 1), 34)
    # The bridge deck lies 5 cm below the asphalt. Bring it up over a metre.
    ends = ((-46.05, WALK + 0.004), (-47.2, -0.3755))
    ramp = [[v(x, y, z) for x in (3.58, -3.58)] for y, z in ends]
    strip(b, ramp, "macadam", open_loop=True)
    joint("Wash bridge at visitor lot", 0, -47.13, -0.377, (0, 1), 7)
    for s in (-1, 1):
        for i in range(4):
            x = s * (4.291 + i * 2.782)
            b.box((x, -50.922, -0.371), (0.096, 5.411, 0.012), "roadwhite")
            if i < 3:
                b.box(
                    (x + s * 1.391, -49.421, -0.351),
                    (1.513, 0.137, 0.077),
                    "flagstone",
                    0.026,
                    0.007,
                    n=2,
                )
    for k in range(7):
        b.box((0, -49.518 - k * 0.638, -0.371), (4.221, 0.218, 0.012), "roadwhite")
    for sign in (-1, 1):
        for i in range(3):
            piece = v(14.532 * sign, -52.229 - i * 0.422, -0.372)
            b.box(piece, (2.911, 0.176, 0.007), "roadwhite")
    for s in (-1, 1):
        b.box((s * 12.821, -53.1, -0.371), (0.096, 9.807, 0.012), "roadwhite")


def pv_table(b):
    for x in (-2.093, 2.093):
        b.cyl((x, 0, 0.117), 0.161, 0.232, "flagstone", n=10, b=0.016)
        b.box((x, 0, 0.806), (0.131, 0.137, 1.623), "cable", 0.017, 0.006, n=2)
        b.beam(
            (x, 0, 0.511),
            (x, 1.443, 2.039),
            0.069,
            0.113,
            "alum",
            r=0.009,
            bv=0.003,
            n=1,
        )
    with b.at((0, 0, 1.713), (0.389, 0, 0)):
        for y in (-1.321, 0.0, 1.321):
            b.box((0, y, -0.106), (5.754, 0.137, 0.129), "alum", 0.009, n=1)
        for x in (-2.091, 2.091):
            b.box((x, 0, -0.183), (0.141, 3.892, 0.144), "cable", 0.011, n=1)
        for i in range(5):
            for j in range(2):
                with b.at(((i - 2) * 1.143, (j - 0.5) * 1.982, 0)):
                    b.box((0, 0, 0), (1.122, 1.959, 0.073), "alum", 0.011, 0.004, n=1)
                    b.box(
                        (0, 0, 0.041),
                        (1.081, 1.909, 0.011),
                        "pv" if (i + j) % 3 else "pv2",
                    )
                    for k in range(5):
                        b.box(
                            ((k - 2) * 0.179, 0, 0.049),
                            (0.006, 1.879, 0.004),
                            "pv_wire",
                        )
                    for k in range(11):
                        b.box(
                            (0, (k - 5) * 0.156, 0.049),
                            (1.067, 0.006, 0.004),
                            "pv_wire",
                        )
                    b.box(
                        (0, 0, -0.072), (0.231, 0.211, 0.079), "ink", 0.026, 0.006, n=1
                    )
        b.tube(
            bezier(
                (-2.262, -0.343, -0.123),
                (-1.862, -0.443, -0.626),
                (-1.017, -0.176, -0.742),
                (-1.121, 0.067, -0.062),
            ),
            0.027,
            "seal",
            n=6,
        )


def inverter(b):
    b.box((0, 0, 0.113), (2.747, 1.527, 0.226), "flagstone", 0.114, 0.011, n=3)
    b.box((0, 0, 0.299), (2.544, 1.362, 0.247), "frame", 0.086, 0.009, n=3)
    b.box((0, 0, 1.473), (2.577, 1.308, 2.109), "pearl", 0.072, 0.013, n=3)
    for i in (-1, 0, 1):
        x = 0.822 * i
        b.panel((x, -0.661, 1.471), (0.803, 0.031, 1.942), "alum", 0.028, 0.009, n=2)
        for z in range(9):
            b.panel((x, -0.684, 0.782 + 0.076 * z), (0.599, 0.023, 0.037), "frame")
        b.panel((x, -0.681, 1.831), (0.347, 0.026, 0.267), "ink", 0.019, 0.005, n=2)
        b.panel((x, -0.699, 1.865), (0.254, 0.016, 0.046), "guide")
    b.box((0, 0, 2.601), (2.881, 1.657, 0.153), "bronze", 0.071, 0.019, n=3)
    b.box((0, 0, 2.694), (2.631, 1.369, 0.044), "alum", 0.061, 0.012, n=2)


def road_marker(b):
    b.box((0, 0, 0.438), (0.106, 0.154, 0.876), "roadwhite", 0.028, 0.009, n=2)
    b.box((0, 0, 0.718), (0.116, 0.159, 0.196), "ink", 0.024, 0.007, n=2)
    b.box((0, 0, 0.729), (0.122, 0.091, 0.063), "safety", 0.011, n=2)


def solar(site, canyon):
    site.section("Desert highway")
    path = highway()
    site.instance("Mirage highway", xf(), lambda b: road(b, canyon, path))
    for j, (p, _, n) in enumerate(path):
        if j % 7 != 2:
            continue
        for sign in (-1, 1):
            q = p + n * sign * 5.057
            if (abs(q.x) < 23 and -70.0 < q.y < -55.0) or (
                -106.0 < q.x < -80.0 and -32.0 < q.y < -20.0
            ):
                continue
            site.instance(
                "Highway reflector",
                xf(canyon.ground(q.x, q.y), heading(n)),
                road_marker,
            )
    site.section("Photovoltaic garden")
    for x in (-97.266, -90.934, -84.602, -78.27, -71.938, -65.606):
        for y in (-14.41, -8.197, -1.984, 4.229, 10.442, 16.655):
            site.instance("Photovoltaic table", xf(canyon.ground(x, y)), pv_table)
    for x in (-95.376, -90.119, -84.862):
        site.instance("Power cabinet", xf(canyon.ground(x, -20.798)), inverter)
    site.anchor("MesaSolar", xf((-81.26, -22.0, 0.0)))
    return path


def solar_perimeter(b):
    # A galvanized perimeter and a double gate leave the maintenance aisle open.
    posts = set()
    marked = set()
    for a, c, spans in (
        (v(-102.0, -22.64), v(-102.0, 20.74), 16),
        (v(-102.0, 20.74), v(-61.338, 20.74), 15),
        (v(-61.338, 20.74), v(-61.338, -22.64), 16),
        (v(-61.338, -22.64), v(-76.62, -22.64), 6),
        (v(-82.647, -22.64), v(-102.0, -22.64), 7),
    ):
        axis = (c - a).normalized()
        for i in range(spans + 1):
            # Adjacent spans share one post and, if either requests it, one cap.
            q = c if i == spans else a.lerp(c, i / spans)
            point = tuple(q)
            if point not in posts:
                posts.add(point)
                b.cyl(q + UP * 0.709, 0.036, 1.421, "cable", n=8, b=0.006)
                b.cyl(q + UP * 0.053, 0.081, 0.106, "flagstone", n=8, b=0.007)
            if i % 4 == 0 and point not in marked:
                marked.add(point)
                b.cyl(q + UP * 1.436, 0.043, 0.041, "safety", n=8)
        for z in (0.176, 0.373, 0.572, 0.772, 0.969, 1.173, 1.395):
            b.rod(a + UP * z, c + UP * z, 0.019 if z > 1.3 else 0.005, "alum", n=6)
        for end, d in ((a, axis), (c, -axis)):
            b.rod(end + UP * 1.371, end + d * 1.33 + UP * 0.092, 0.021, "cable", n=8)
    for x in (-97.266, -90.934, -84.602, -78.27, -71.938, -65.606):
        b.box((x, 0.84, 0.061), (0.169, 35.87, 0.091), "cable", 0.014, 0.005, n=1)
    b.box((-81.381, -16.816, 0.072), (31.879, 0.287, 0.144), "alum", 0.017, 0.006, n=2)
    for x in (-95.376, -90.119, -84.862):
        b.box((x, -18.54, 0.063), (0.187, 3.717, 0.116), "cable", 0.021, 0.009, n=2)
    for x, a in ((-82.647, 0.198), (-76.62, -0.166)):
        y = -22.64
        b.box((x, y, 0.813), (0.151, 0.172, 1.626), "alum", 0.017, 0.006, n=2)
        b.box((x, y, 1.657), (0.117, 0.139, 0.129), "safety", 0.017, 0.006, n=2)
        with b.at((x, y, 0), a):
            for z in (0.216, 1.385):
                b.box((0, 1.46, z), (0.078, 2.983, 0.082), "cable", 0.016, 0.005, n=2)
            for k in range(12):
                b.box((0, 0.229 * k + 0.176, 0.791), (0.044, 0.045, 1.149), "alum")
            b.beam(
                (0, 0.06, 0.22),
                (0, 2.88, 1.387),
                0.073,
                0.056,
                "cable",
                r=0.013,
                bv=0.004,
            )


def charge(b):
    b.box((0, 0, 0.061), (0.584, 0.518, 0.122), "flagstone", 0.073, 0.007, n=3)
    b.box((0, 0, 0.941), (0.441, 0.338, 1.761), "pearl", 0.091, 0.011, n=4)
    b.panel((0, -0.179, 1.322), (0.302, 0.046, 0.668), "frame", 0.052, 0.008, n=3)
    b.panel((0, -0.205, 1.463), (0.241, 0.019, 0.197), "pv", 0.021, 0.006, n=3)
    b.panel((0, -0.205, 1.212), (0.136, 0.021, 0.027), "guide", 0.007, 0.003, n=2)
    for s in (-1, 1):
        wire = bezier(
            (0.192 * s, 0.0, 1.596),
            (0.599 * s, 0, 1.772),
            (0.627 * s, -0.257, 0.36),
            (0.467 * s, -0.284, 0.324),
            11,
        )
        wire += bezier(
            wire[-1],
            (0.179 * s, -0.304, 0.177),
            (0.419 * s, -0.265, 0.874),
            (0.257 * s, -0.181, 0.961),
            9,
        )[1:]
        b.tube(wire, 0.018, "seal", n=8)
        b.beam(
            (s * 0.301, -0.211, 0.841),
            (s * 0.225, -0.139, 1.047),
            0.048,
            0.072,
            "teal",
            r=0.019,
            bv=0.006,
            n=2,
        )
    b.box((0, 0, 1.807), (0.403, 0.327, 0.072), "teal", 0.071, 0.009, n=4)


def shade_port(b):
    for x in (-2.782, 2.782):
        b.box((x, 2.284, 0.134), (0.673, 0.799, 0.268), "flagstone", 0.173, 0.017, n=3)
        b.box((x, 2.284, 1.831), (0.219, 0.249, 3.598), "bronze", 0.026, 0.006, n=3)
        for sign in (-1, 1):
            b.beam(
                (x, 2.284, 2.436),
                (x, 0.04 + sign * 2.513, 3.214 + sign * 0.344),
                0.091,
                0.164,
                "corten",
                r=0.019,
                bv=0.006,
                n=2,
            )
        with b.at((x, 1.841, 0)):
            charge(b)
    with b.at((0, 0, 3.421), (0.137, 0, 0)):
        b.box((0, 0, 0), (8.254, 5.977, 0.149), "alum", 0.078, 0.014, n=3)
        for x in (-2.783, 0.0, 2.783):
            b.box((x, 0, -0.14), (0.116, 5.982, 0.164), "bronze", 0.021, 0.007, n=2)
        for y in (-2.831, 2.831):
            b.box((0, y, -0.133), (8.278, 0.147, 0.122), "corten", 0.019, 0.005, n=2)
            b.box((0, y, -0.197), (8.089, 0.061, 0.014), "halo")
        for j in range(3):
            for i in range(7):
                x = (i - 3) * 1.147
                y = (j - 1) * 1.971
                b.box(
                    (x, y, 0.095),
                    (1.114, 1.938, 0.052),
                    "pv" if j % 2 else "pv2",
                    0.009,
                    n=1,
                )
                for k in (-2, -1, 0, 1, 2):
                    b.box((x + 0.187 * k, y, 0.123), (0.008, 1.884, 0.004), "pv_wire")


def services(site):
    site.section("Solar infrastructure")
    site.instance("Array perimeter", xf((0, 0, GROUND)), solar_perimeter)
    for s in (-1, 1):
        site.instance("Charging canopy", xf((s * 8.464, -50.462, -0.377)), shade_port)
