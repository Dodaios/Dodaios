"""Pit architecture, grandstands, lighting and timing equipment for the wet circuit."""

from math import pi
from random import Random
from stations_kit import RX, bezier, xf
from pavement import joint
from redwood_land import SOIL, UP, frames, strip, v


def digits(b, text, height, color, weight=0.106):
    """Machine cut seven-segment signage, sitting flush on the XZ face."""
    bars = (
        (0, 0.5, 0.518, weight),
        (0, -0.5, 0.518, weight),
        (0, 0, 0.517, weight),
        (-0.266, 0.25, weight, 0.405),
        (0.266, 0.25, weight, 0.405),
        (-0.266, -0.25, weight, 0.405),
        (0.266, -0.25, weight, 0.405),
    )
    numbers = (
        "013456",
        "46",
        "04251",
        "04261",
        "3246",
        "03261",
        "032561",
        "046",
        "0123456",
        "034261",
    )
    for j, ch in enumerate(text):
        x = (j - (len(text) - 1) * 0.5) * height * 0.752
        for index in numbers[int(ch)]:
            dx, z, w, h = bars[int(index)]
            b.panel(
                (x + dx * height, 0, z * height),
                (w * height, 0.024, h * height),
                color,
                0.012,
                n=1,
            )


def timing_bridge(b):
    # Local X spans the road. Traffic approaches along the local +Y axis.
    for sign in (-1, 1):
        x = sign * 6.954
        b.box((x, 0, 0.413), (0.758, 1.223, 0.826), "barrier", 0.128, 0.033, n=3)
        b.box((x, 0, 3.349), (0.537, 0.845, 5.817), "gunmetal", 0.039, 0.014, n=3)
        b.panel((x, -0.428, 2.614), (0.417, 0.047, 3.261), "black", 0.033, 0.008, n=3)
        for k in range(7):
            b.panel(
                (x, -0.464, 1.214 + k * 0.433),
                (0.253, 0.021, 0.062),
                "ice" if k % 2 else "red",
                0.008,
                n=1,
            )
        b.box((x, 0, 5.814), (0.637, 0.967, 1.658), "red", 0.038, 0.014, n=2)
        b.box((x, 0, 6.651), (0.709, 0.985, 0.171), "alloy", 0.024, 0.007, n=2)
    for y in (-0.439, 0.439):
        for z in (5.223, 6.605):
            b.rod((-7.131, y, z), (7.131, y, z), 0.061, "rail", n=12, lip=0.012)
        for i in range(-10, 10):
            x = i * 0.683
            low, high = (5.223, 6.605) if i % 2 else (6.605, 5.223)
            b.rod((x, y, low), (x + 0.683, y, high), 0.029, "rail", n=8)
    b.box((0, 0, 5.918), (13.545, 0.853, 1.137), "navy", 0.041, 0.014, n=3)
    b.box((0, 0, 6.517), (13.642, 0.873, 0.126), "red", 0.022, 0.008, n=3)
    b.box((0, 0, 5.333), (13.608, 0.889, 0.095), "white", 0.019, 0.005, n=3)
    b.box((0, -0.547, 5.922), (13.294, 0.134, 1.066), "black", 0.026, 0.006)
    for sign in (-1, 1):
        with b.at((5.352 * sign, -0.627, 5.91)):
            digits(b, "01" if sign < 0 else "42", 0.641, "ice")
        for q in range(5):
            x = sign * (3.401 + q * 0.196)
            for k in (0, 1, 2, 3):
                b.panel(
                    (x, -0.629, 5.614 + k * 0.198),
                    (0.173, 0.025, 0.173),
                    "white" if (q + k) % 2 else "navy",
                )
    # Segmented start lights with lenses and separate hoods.
    for i in range(5):
        x = (i - 2) * 0.887
        b.panel((x, -0.684, 5.912), (0.687, 0.264, 1.022), "frame", 0.075, 0.016, n=4)
        for j in range(2):
            z = 5.682 + j * 0.468
            b.cyl((x, -0.832, z), 0.202, 0.117, "ink", rot=RX, n=16, b=0.012)
            b.cyl(
                (x, -0.894, z),
                0.164,
                0.041,
                "signal" if j == 1 else "oxide",
                rot=RX,
                n=20,
                b=0.011,
            )
            b.box(
                (x, -0.897, z + 0.198),
                (0.436, 0.251, 0.042),
                "frame",
                0.029,
                0.007,
                n=2,
            )
    for j in range(10):
        b.box(
            ((j - 4.5) * 1.266, 0.006, 5.245),
            (0.863, 0.374, 0.049),
            "ice",
            0.034,
            0.009,
            n=2,
        )


def pit_module(b):
    # A single repeatable pit and viewing suite.
    b.box((0, 0.149, 0.153), (6.09, 10.899, 0.306), "barrier", 0.024, 0.009, n=2)
    b.box((0, 0.058, 3.858), (6.09, 10.763, 0.403), "frame", 0.017, 0.006, n=2)
    b.box((0, 0.102, 6.918), (6.09, 11.829, 0.442), "roof", 0.021, 0.009, n=2)
    b.panel((0, 5.301, 3.568), (6.089, 0.247, 6.848), "gunmetal")
    for sign in (-1, 1):
        x = sign * 2.914
        b.box((x, -5.072, 3.465), (0.253, 0.411, 6.831), "alloy", 0.024, 0.009, n=2)
        b.box((x, 0, 1.952), (0.213, 10.352, 3.673), "barrier")
        b.box((x, 0, 5.572), (0.111, 10.242, 2.907), "glass")
        b.panel((x, -5.283, 0.578), (0.237, 0.018, 0.917), "red")
        b.beam(
            (x, -4.954, 3.16),
            (x, -6.384, 4.049),
            0.091,
            0.139,
            "rail",
            r=0.009,
            bv=0.003,
            n=1,
        )
    b.panel((0, -5.197, 3.273), (5.622, 0.341, 0.902), "black", 0.031, 0.007, n=2)
    for k in range(4):
        b.panel((0, -5.385, 3.219 + k * 0.109), (5.318, 0.038, 0.059), "gunmetal")
    b.panel((0, -5.399, 2.948), (5.477, 0.059, 0.069), "ice")
    b.panel((0, -5.049, 5.434), (5.812, 0.061, 2.592), "glass")
    for x in (-1.391, 0.0, 1.391):
        b.box((x, -5.094, 5.381), (0.086, 0.126, 2.664), "frame")
    b.box((0, -5.584, 4.053), (6.098, 2.447, 0.269), "alloy", 0.027, 0.007, n=2)
    b.box((0, -6.794, 3.960), (6.104, 0.123, 0.149), "red")
    b.box((0, -6.391, 3.866), (5.788, 0.124, 0.119), "ice")
    b.box((0, -6.428, 4.604), (6.076, 0.067, 0.974), "glass")
    b.box((0, -6.428, 5.119), (6.098, 0.085, 0.064), "rail")
    for x in (-2.823, 0, 2.823):
        b.box((x, -6.428, 4.663), (0.058, 0.093, 1.057), "rail")
    # Workshop casework, retractable cable service and ceiling light strips.
    for x in (-2.502, 2.502):
        for z in (0.671, 1.472):
            b.box((x, -1.471, z), (0.606, 4.916, 0.783), "red", 0.024, 0.009, n=2)
        for y in (-3.48, -1.71, 0.211):
            b.box((x, y, 1.906), (0.629, 1.461, 0.089), "alloy", 0.021, 0.007, n=2)
        b.box((x * 0.689, -0.572, 3.573), (0.154, 7.898, 0.077), "ice")
    for i in range(5):
        b.panel((i * 0.922 - 1.844, 4.965, 1.366), (0.874, 0.256, 1.814), "frame")
        b.panel((i * 0.922 - 1.844, 4.829, 1.771), (0.764, 0.044, 0.572), "red")
    for x in (-1.61, 1.61):
        b.box((x, 0.837, 5.056), (0.18, 0.26, 1.725), "rail")
        b.box((x, 0.837, 5.949), (2.123, 0.693, 0.077), "cloud", 0.046, 0.009, n=2)
        b.box((x, 0.132, 6.587), (2.341, 0.183, 0.092), "ice")


def shutters(b):
    b.panel((0, -5.048, 1.558), (5.619, 0.113, 2.858), "rail", 0.016, n=1)
    for k in range(14):
        b.panel((0, -5.113, 0.353 + k * 0.185), (5.614, 0.039, 0.037), "frame")
    b.panel((0, -5.137, 1.875), (4.838, 0.031, 0.379), "navy")
    for k in range(5):
        b.panel(((k - 2) * 0.928, -5.164, 1.875), (0.784, 0.026, 0.267), "glass")


def service_wheels(b):
    for i in range(4):
        z = 0.074 + i * 0.317
        b.cyl((0, 0, z + 0.147), 0.343, 0.292, "ink", n=18, b=0.028)
        b.cyl((0, 0, z + 0.088), 0.344, 0.021, "yellow" if i % 2 else "red", n=18)
    b.cyl((0, 0, 1.337), 0.187, 0.018, "frame", n=18)
    b.cyl((0, 0, 1.347), 0.086, 0.018, "ink", n=12)
    b.box((0, 0, 0.049), (0.681, 0.677, 0.094), "gunmetal", 0.031, 0.009, n=2)


PIT = -0.415
PIT_END = 44.97
PIT_FALL = 3.6


def pit_surface(b, path):
    """Pave up to the track edge and slope down onto the lanes at both ends."""
    from circuit import level

    def edge(x, d=7.0):
        """Follow the curve at this distance from the track center."""
        line = sorted((p + n * d).to_2d()[:] for p, _, n in path if p.y > 40)
        i = next(i for i, q in enumerate(line) if q[0] > x)
        (a, b0), (c, b1) = line[i - 1 : i + 1]
        return b0 + (b1 - b0) * (x - a) / (c - a)

    def fall(d, f):
        """The ramp ends three millimetres above the lane it runs onto."""
        lane = level(d) if d < 9.9 else -0.483
        return PIT + (lane + 0.003 - PIT) * min(1.0, max(0.0, f))

    low = level(7.0)
    n = 40
    xs = [PIT_END * (2 * i / n - 1) for i in range(n + 1)]
    strip(
        b,
        [
            [v(x, edge(x), low), v(x, edge(x) + 0.9, PIT), v(x, 76.017, PIT)]
            for x in reversed(xs)
        ],
        "pit macadam",
        open_loop=True,
    )
    for s in (-1, 1):
        rows = []
        for k in range(7):
            f = k / 6
            x = s * (PIT_END + PIT_FALL * f)
            y = edge(x)
            rows.append(
                [
                    v(x, y, low),
                    v(x, y + 0.9, fall(7.9, f)),
                    *(v(x, edge(x, d), fall(d, f)) for d in (9.875, 10.731, 14.234)),
                    v(x, edge(x, 14.234) + 0.2, SOIL - 0.05),
                ]
            )
        # Shade the slight fall as level, or the wet asphalt mirrors a hard edge.
        flat = [[UP] * len(row) for row in rows]
        strip(b, rows, "pit macadam", open_loop=True, reverse=s > 0, normals=flat)
        x, y = s * PIT_END, edge(s * PIT_END, 14.234)
        b.add(
            [v(x, y, PIT), v(x, 76.017, PIT), v(x, 76.017, -0.6), v(x, y, -0.6)],
            [(0, 1, 2, 3) if s < 0 else (3, 2, 1, 0)],
            "pit macadam",
        )
        side = "East" if s > 0 else "West"
        for name, d, width in (("Service road", 12.48, 3.4), ("Runoff", 7.75, 1.2)):
            y = edge(s * PIT_END, d)
            joint(
                f"{name} at pit lane, {side}",
                s * PIT_END,
                y,
                PIT,
                (-s, 0),
                width,
                reach=(1.4, 2.4),
            )
        # Carry both edge lines of the service road over to those of the pit lane.
        for d, y, w, key in (
            (10.788, 65.42, 0.112, "yellow"),
            (14.125, 67.993, 0.136, "white"),
        ):
            lane = min(
                (row for row in path if row[0].x * s > 0 and row[0].y > 40),
                key=lambda row: abs(
                    abs((row[0] + row[2] * d).x) - PIT_END - PIT_FALL - 0.4
                ),
            )
            a = lane[0] + lane[2] * d
            t = lane[1] * (1 if lane[1].x * s < 0 else -1)
            c = v(s * 40.75, y)
            line = bezier(v(a.x, a.y), v(a.x, a.y) + t * 1.9, c + v(s * 1.9, 0), c, 14)
            rows = []
            for p, _, side in frames(line, False):
                p = v(p.x, p.y, fall(d, (abs(p.x) - PIT_END) / PIT_FALL) + 0.006)
                rows.append([p - side * w / 2, p + side * w / 2])
            strip(b, rows, key, open_loop=True)


def pit_lane(b, path):
    pit_surface(b, path)
    for y, w, color in (
        (62.2, 0.138, "white"),
        (65.42, 0.131, "yellow"),
        (67.993, 0.176, "white"),
    ):
        b.box((0, y, -0.411), (81.5, w, 0.006), color)
    for i in range(25):
        x = (12 - i) * 2.561
        b.box((x, 60.737, -0.107), (2.548, 0.591, 0.712), "barrier", 0.042, 0.011, n=2)
        b.box(
            (x, 60.736, 0.268),
            (2.548, 0.586, 0.083),
            "red" if i % 3 else "white",
            0.029,
            0.006,
            n=2,
        )
        b.box((x, 60.736, 0.742), (2.547, 0.062, 0.885), "glass")
        b.box((x, 60.737, 1.206), (2.553, 0.121, 0.092), "frame")
        b.box((x + 1.238, 60.736, 0.764), (0.078, 0.13, 0.982), "rail")
    for k in range(10):
        x = (k - 4.5) * 6.11
        for s in (-1, 1):
            b.box((x + s * 2.527, 68.456, -0.405), (0.085, 3.866, 0.006), "yellow")
        b.box((x, 66.59, -0.405), (5.102, 0.089, 0.006), "yellow")
        b.box((x, 68.63, -0.401), (2.699, 0.053, 0.006), "white")
        with b.at((x, 68.414, -0.397), (pi / 2, 0, 0)):
            digits(b, f"{k + 1:02}", 0.974, "white", 0.169)
    # Grid-side communications islands.
    for x in (-24.29, -9.716, 6.117, 25.041):
        b.box((x, 61.364, 0.216), (2.451, 0.581, 1.223), "navy", 0.027, 0.009)
        for s in (-1, 1):
            b.box((x + s * 1.12, 61.421, 1.253), (0.077, 0.071, 2.247), "rail")
            b.panel(
                (x + s * 0.551, 61.062, 1.123),
                (0.819, 0.094, 0.515),
                "frame",
                0.026,
                0.006,
            )
            b.panel((x + s * 0.551, 61.010, 1.123), (0.746, 0.019, 0.427), "solar")
        b.box((x, 61.15, 2.406), (2.911, 1.808, 0.139), "roof", 0.025, 0.006)
        b.box((x, 60.269, 2.366), (2.852, 0.101, 0.091), "red")


def control_tower(b):
    for floor_no in range(3):
        z = floor_no * 3.431
        w = 8.24 + floor_no * 0.433
        d = 7.21 + floor_no * 0.472
        b.box(
            (0, 0, z + 0.216),
            (w + 0.593, d + 0.88, 0.434),
            "barrier" if not floor_no else "navy",
            0.317,
            0.043,
            n=5,
        )
        b.box((0, 0, z + 1.836), (w, d, 3.112), "glass", 0.268, 0.038, n=5)
        b.box(
            (0, 0.61, z + 1.926),
            (w - 2.633, d - 3.016, 3.279),
            "gunmetal",
            0.131,
            0.024,
            n=3,
        )
        for s in (-1, 1):
            for i in range(-3, 4):
                b.box(
                    (i * (w / 7), s * d * 0.5, z + 1.86), (0.123, 0.159, 3.248), "frame"
                )
                b.box(
                    (s * w * 0.5, i * d / 7, z + 1.878), (0.149, 0.113, 3.281), "frame"
                )
        b.panel((0, -d * 0.5 - 0.035, z + 0.633), (w + 0.101, 0.127, 0.261), "red")
        b.box((0, -d * 0.5 - 0.051, z + 3.379), (w + 0.132, 0.079, 0.087), "ice")
    b.box((0, 0, 10.536), (10.021, 9.082, 0.511), "alloy", 0.368, 0.057, n=5)
    b.box((0, 0, 10.85), (9.821, 8.819, 0.149), "red", 0.349, 0.039, n=5)
    for i in (-1, 1):
        b.cyl((i * 3.47, 2.729, 12.148), 0.063, 2.998, "rail", n=10, b=0.004)
        b.cyl((i * 3.47, 2.729, 13.652), 0.074, 0.136, "signal", n=12, b=0.005)


def light_mast(b):
    b.cyl((0, 0, 0.411), 0.446, 0.822, "barrier", n=16, b=0.048)
    b.lathe(
        (0, 0, 0),
        [
            (0.714, 0.273),
            (0.854, 0.279),
            (1.116, 0.201),
            (12.462, 0.114),
            (12.568, 0.098),
        ],
        "rail",
        n=12,
    )
    b.cyl((0, 0, 10.718), 0.151, 0.942, "gunmetal", n=12, b=0.021)
    for z in (11.116, 12.407):
        b.box((0, 0, z), (4.457, 0.216, 0.162), "rail", 0.024, 0.009, n=2)
    for x in (-1.677, -0.559, 0.559, 1.677):
        for z in (11.131, 12.421):
            with b.at((x, -0.214, z), (0.39, 0, 0)):
                b.box((0, 0, 0), (0.953, 0.293, 0.838), "frame", 0.075, 0.022, n=2)
                for i in range(-1, 2):
                    b.panel(
                        (0, -0.153, i * 0.226), (0.853, 0.018, 0.171), "ice", 0.016, n=1
                    )
    b.cyl((0, 0, 13.119), 0.061, 0.722, "rail", n=10, b=0.004)
    b.cyl((0, 0, 13.503), 0.082, 0.141, "signal", n=10, b=0.006)


def marshal(b):
    b.box((0, 0, 0.218), (2.921, 2.211, 0.436), "barrier", 0.097, 0.026, n=3)
    b.box((0, 0, 0.902), (2.747, 2.151, 1.255), "navy", 0.055, 0.019, n=3)
    b.box((0, 0, 1.946), (2.702, 2.121, 1.082), "glass", 0.038, n=2)
    for s in (-1, 1):
        for q in (-1, 1):
            b.box(
                (s * 1.339, q * 1.031, 2.02),
                (0.116, 0.117, 1.269),
                "alloy",
                0.017,
                0.006,
                n=2,
            )
    b.box((0, 0, 2.623), (3.451, 2.871, 0.226), "roof", 0.078, 0.024, n=3)
    b.box((0, 0, 2.497), (3.437, 2.867, 0.036), "red", 0.061, 0.012, n=2)
    b.box((0, 0, 1.313), (2.951, 2.259, 0.114), "rail", 0.046, 0.009, n=2)
    for i, c in enumerate(("amber", "black", "amber", "black")):
        b.panel(
            ((i - 1.5) * 0.505, -1.092, 0.859), (0.501, 0.033, 0.356), c, 0.024, n=2
        )
    b.cyl((1.0, 0, 2.868), 0.121, 0.264, "amber", n=12, b=0.014)


def stand_base(b):
    for i in range(10):
        y = i * 0.884
        h = 1.311 + i * 0.481
        b.box((0, y, h * 0.5), (30.21, 0.946, h), "barrier", 0.019, 0.008, n=1)
        b.box((0, y - 0.368, h + 0.018), (30.213, 0.171, 0.039), "rail", 0.009, n=1)
        for x in (-14.47, -4.909, 4.909, 14.47):
            b.box((x, y - 0.235, h + 0.077), (1.008, 0.468, 0.144), "cloud")
            for j in (-1, 1):
                b.box(
                    (x + j * 0.472, y - 0.195, h + 0.155),
                    (0.053, 0.454, 0.015),
                    "yellow",
                )
    for s in (-1, 1):
        b.box((s * 15.149, 4.319, 3.051), (0.126, 8.729, 6.102), "gunmetal")
        b.rod(
            (s * 15.163, -0.297, 1.926), (s * 15.163, 8.529, 6.681), 0.043, "rail", n=8
        )
        for k in range(10):
            b.cyl((s * 15.165, 0.88 * k, 1.68 + k * 0.481), 0.028, 1.119, "rail", n=8)
    for x in (-14.419, -4.885, 4.885, 14.419):
        b.rod((x, -0.061, 2.156), (x, 8.221, 6.667), 0.043, "rail", n=8)
        for i in range(0, 10, 2):
            b.cyl((x, i * 0.884, 1.738 + i * 0.481), 0.034, 0.929, "rail", n=8)
    b.box((0, -0.578, 0.619), (30.661, 0.339, 1.238), "navy", 0.038, 0.017, n=2)
    b.box((0, -0.619, 1.213), (30.687, 0.297, 0.122), "red", 0.021, 0.009, n=2)
    b.box((0, -0.599, 1.784), (30.609, 0.077, 1.067), "glass")
    for i in range(-10, 11):
        b.cyl((i * 1.513, -0.59, 1.763), 0.033, 1.163, "rail", n=7)
    b.rod((-15.437, -0.59, 2.323), (15.437, -0.59, 2.323), 0.043, "rail", n=8)


def seat_bank(b, pattern):
    for k in range(14):
        x = (k - 6.5) * 0.564
        color = (
            "white" if (k + pattern) % 7 in (0, 1) else "red" if pattern < 4 else "navy"
        )
        with b.at((x, 0, 0)):
            b.box((0, 0, 0.213), (0.071, 0.087, 0.426), "frame")
            b.box((0, -0.016, 0.406), (0.491, 0.439, 0.069), color, 0.049, 0.015, n=2)
            b.panel((0, 0.176, 0.578), (0.481, 0.068, 0.377), color, 0.059, 0.019, n=3)


def grand_roof(b):
    for x in (-14.885, -7.39, 0, 7.39, 14.885):
        b.cyl((x, 8.596, 5.697), 0.153, 11.284, "alloy", n=12, b=0.009)
        b.beam(
            (x, 8.594, 8.492),
            (x, -1.802, 9.742),
            0.217,
            0.316,
            "rail",
            r=0.021,
            bv=0.009,
            n=1,
        )
        b.rod((x, 8.624, 11.238), (x, 0.418, 9.618), 0.039, "rail", n=7)
        b.rod((x, 8.624, 11.213), (x, 4.489, 9.184), 0.039, "rail", n=7)
        b.rod((x, 8.624, 11.16), (x, 9.943, 8.591), 0.046, "rail", n=7)
    with b.at((0, 4.017, 9.321), (-0.116, 0, 0)):
        b.box((0, 0, 0), (31.983, 12.419, 0.243), "roof", 0.117, 0.027, n=4)
        b.box((0, -6.173, -0.067), (32.09, 0.193, 0.384), "red", 0.031, 0.012, n=2)
        b.box((0, -6.118, -0.283), (31.989, 0.195, 0.057), "ice", 0.019, 0.009, n=2)
        for i in range(31):
            x = (i - 15) * 1.02
            b.box((x, 0, 0.142), (0.046, 12.391, 0.079), "alloy")
        for i in range(7):
            y = (i - 3) * 1.754
            b.box((0, y, -0.149), (31.822, 0.122, 0.163), "frame")


def paddock(site, path):
    site.section("Timing & servicing")
    site.instance("Timing gantry", xf((17.92, 53.58, -0.443), pi / 2), timing_bridge)
    site.instance("Pit lane", xf(), lambda b: pit_lane(b, path))
    rand = Random(121)
    for i in range(10):
        x = (i - 4.5) * 6.11
        frame = xf((x, 76.26, -0.46))
        site.instance("Pit suite", frame, pit_module)
        if i in (0, 2, 5, 6, 9):
            site.instance("Roller shutter", frame, shutters)
        else:
            site.instance(
                "Service wheels",
                xf((x + 1.723, 70.227, -0.407), rand.random()),
                service_wheels,
            )
        site.instance(
            f"Garage {i + 1:02}",
            frame @ xf((-2.194, -5.447, 3.357)),
            lambda b: digits(b, f"{i + 1:02}", 0.534, "white"),
        )
    site.instance("Timekeepers", xf((-37.255, 76.041, SOIL)), control_tower)
    site.section("Circuit lighting")
    for index, (x, y, a) in enumerate(
        (
            (-60.21, 66.67, 2.34),
            (60.21, 66.67, -2.31),
            (-21.86, 85.01, 0),
            (20.19, 85.01, 0),
            (-63.55, -0.71, 1.51),
            (63.55, -0.71, -1.51),
            (-75.351, 47.26, 1.505),
            (75.351, 47.26, -1.505),
            (-54.69, -19.712, 1.522),
            (54.69, -19.712, -1.522),
            (-24.63, -48.293, pi),
            (24.63, -48.293, pi),
            (-7.81, -49.172, pi),
            (7.81, -49.172, pi),
            (-31.272, 44.802, pi),
            (31.272, 44.802, pi),
        )
    ):
        from redwood_land import terrain_at, v, heading

        p = v(x, y, terrain_at(x, y, True))
        target = min(path, key=lambda row: (row[0] - p).length_squared)[0].copy()
        target.z = -0.348
        yaw = heading(target - p) + pi * 0.5
        position = xf(p, yaw)
        site.instance("Floodlight tower", position, light_mast)
        emitter = position @ v(0, -0.685, 11.771)
        aim = (target - emitter).normalized().to_track_quat("X", "Z").to_matrix()
        site.anchor(f"PathLight_{index:03}", xf(emitter, aim))
    for x, y, a in (
        (-54.17, 67.1, 0.425),
        (54.17, 67.1, -0.425),
        (-61.99, -4.573, 1.392),
        (61.99, -4.573, -1.392),
        (-77.643, 43.3, 1.503),
        (77.643, 43.3, -1.503),
    ):
        site.instance("Marshal post", xf((x, y, SOIL), a), marshal)


def stands(site):
    site.section("Spectator terraces")
    for x, y, a in ((80.115, 25.351, -pi / 2), (-80.115, 25.35, pi / 2)):
        frame = xf((x, y, SOIL), a)
        site.instance("Stepped terrace", frame, stand_base)
        site.instance("Cantilever stadium canopy", frame, grand_roof)
        for i in range(10):
            for j in range(3):
                pattern = (0, 2, 4, 6)[(i + 3 * j) % 4]
                site.instance(
                    f"Fold seats {pattern}",
                    frame @ xf(((j - 1) * 9.72, i * 0.884, 1.311 + i * 0.481)),
                    lambda b: seat_bank(b, pattern),
                )


def canopy(b):
    # Lightweight infield hospitality terrace. Rear-facing glass doors, track views.
    b.box((0, 0, 0.129), (12.641, 4.754, 0.258), "barrier", 0.171, 0.021, n=3)
    b.box((0, 0, 0.269), (12.543, 4.647, 0.042), "slate", 0.148, 0.013, n=3)
    for sign in (-1, 1):
        for x in (-5.706, 0.0, 5.706):
            b.box(
                (x, sign * 1.718, 1.746),
                (0.177, 0.180, 3.012),
                "alloy",
                0.024,
                0.005,
                n=2,
            )
            b.box(
                (x, sign * 1.718, 0.559),
                (0.204, 0.206, 0.586),
                "red",
                0.021,
                0.006,
                n=2,
            )
        b.panel((0, sign * 2.081, 0.731), (12.284, 0.071, 0.917), "glass")
        b.box(
            (0, sign * 2.085, 1.206), (12.361, 0.115, 0.067), "rail", 0.009, 0.003, n=2
        )
        b.box((0, sign * 2.743, 3.484), (13.461, 0.097, 0.285), "red")
        b.box((0, sign * 2.762, 3.319), (13.282, 0.154, 0.046), "ice")
    b.box((0, 0, 3.501), (13.517, 5.532, 0.254), "roof", 0.067, 0.021, n=3)
    for i in range(-4, 5):
        b.box((i * 1.424, 0, 3.654), (1.344, 4.876, 0.077), "solar", 0.031, 0.006, n=2)
    for i in range(4):
        x = (i - 1.5) * 2.71
        b.cyl((x, 0, 0.298), 0.293, 0.061, "frame", n=12, b=0.005)
        b.cyl((x, 0, 0.691), 0.062, 0.843, "rail", n=10, b=0.004)
        b.cyl((x, 0, 1.111), 0.656, 0.069, "white", n=20, b=0.009)
        for side in (-1, 1):
            b.cyl((x, 0.917 * side, 0.537), 0.071, 0.512, "rail", n=10)
            b.cyl((x, 0.917 * side, 0.806), 0.257, 0.086, "red", n=14, b=0.009)
    for sign in (-1, 1):
        b.box(
            (sign * 6.442, 0, 0.069), (0.417, 3.667, 0.138), "cloud", 0.039, 0.009, n=2
        )


def apron(b):
    for sign in (-1, 1):
        b.box(
            (84.132 * sign, 25.342, -0.502),
            (12.314, 33.632, 0.064),
            "barrier",
            0.392,
            0.014,
            n=4,
        )
        b.box(
            (39.031 * sign, 32.993, -0.501),
            (15.493, 6.077, 0.069),
            "barrier",
            0.354,
            0.017,
            n=4,
        )
        side = "East" if sign > 0 else "West"
        for name, x, y, width in (
            ("Paddock walk at terrace", 31.285, 33.103, 2.8),
            ("Service road at grandstand", 77.99, 25.342, 20),
        ):
            joint(
                f"{name}, {side}",
                x * sign,
                y,
                -0.468,
                (sign, 0),
                width,
                reach=(2.4, 1.0),
            )
        for k in range(13):
            y = (k - 6) * 2.43 + 25.343
            b.box((78.881 * sign, y, -0.466), (1.123, 0.131, 0.006), "white")
    b.box((0, 33.103, -0.498), (62.6, 2.851, 0.0635), "barrier", 0.0, 0.013, n=4)
    for x in (-25.132, -12.15, 0.0, 12.15, 25.132):
        # A shallow ramp joins the garden kerb to the walk 5 cm below it.
        rows = [
            [
                v(x + side * 1.215, y, z - drop)
                for side, drop in ((-1, 0.1), (-1, 0), (1, 0), (1, 0.1))
            ]
            for y, z in ((30.93, -0.4185), (31.95, -0.4655))
        ]
        strip(b, rows, "dune", open_loop=True)
        joint(
            f"Garden ramp {x:g} at paddock walk",
            x,
            31.9,
            -0.4655,
            (0, -1),
            2.4,
            reach=(2.4, 1.3),
        )
    for j in range(14):
        x = (j - 6.5) * 4.256
        b.box((x, 31.718, -0.467), (4.106, 0.084, 0.013), "white")
        b.box((x, 34.501, -0.467), (4.106, 0.084, 0.013), "white")
    b.box((0, 39.17, -0.478), (49.788, 5.317, 0.107), "pit macadam", 0.523, 0.026, n=4)
    for i in range(-9, 10):
        b.box((i * 2.582, 39.172, -0.415), (0.064, 4.26, 0.012), "white")
        b.box((i * 2.582, 37.144, -0.407), (0.547, 0.071, 0.014), "white")


def refreshment(site):
    site.section("Infield terraces")
    site.instance("Service forecourts", xf(), apron)
    for s in (-1, 1):
        site.instance("Track terrace", xf((39.109 * s, 32.96, -0.463)), canopy)
    for i in (-2, -1, 0, 1, 2):
        site.instance(
            "Service wheels", xf((i * 10.216 - 1.74, 40.923, -0.423)), service_wheels
        )
