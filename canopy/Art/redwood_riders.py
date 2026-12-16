"""Seated, enamel-clad commuters and the panoramic passenger tram interior."""

from math import pi

from redwood_land import v


def passenger(b, look, accent, reading=False):
    """The cushion is the local origin. Both lower legs reach the floor."""
    for side in (-1, 1):
        x = 0.109 * side
        hip = v(x, 0, 0.098)
        knee = v(x, -0.314, 0.064)
        ankle = v(x, -0.381, -0.286)
        b.rod(hip, knee, 0.077, "ivory", n=7)
        b.rod(knee, ankle, 0.067, "silver", n=6)
        b.rod(knee.lerp(ankle, 0.174), ankle, 0.074, "ivory", n=7)
        b.cyl(knee, 0.091, 0.145, "smoke", n=8, rot=(0, pi / 2, 0))
        b.box((x, -0.419, -0.331), (0.157, 0.257, 0.107), "smoke", 0.051, n=2)
        shoulder = v(side * 0.208, -0.008, 0.433)
        elbow = v(side * 0.254, -0.094, 0.181)
        hand = v(
            side * (0.153 if reading else 0.224), -0.309, 0.272 if reading else 0.168
        )
        b.rod(shoulder, elbow, 0.063, "ivory", n=7)
        b.rod(elbow, hand, 0.062, "silver", n=7)
        b.cyl(shoulder, 0.089, 0.092, accent, n=9, rot=(0, pi / 2, 0))
        b.cyl(hand, 0.063, 0.113, "smoke", n=6)
    b.box((0, -0.015, 0.095), (0.354, 0.277, 0.203), "smoke", 0.062, n=2)
    b.box((0, -0.023, 0.337), (0.361, 0.287, 0.348), "ivory", 0.103, 0.034, n=3)
    b.box((0, 0.121, 0.394), (0.227, 0.049, 0.119), accent, 0.018, n=2)
    b.cyl((0, -0.029, 0.522), 0.103, 0.115, "smoke", n=9)
    with b.at((0, -0.052, 0.731), rot=(0.238 if reading else -0.068, 0, look)):
        b.box((0, 0, 0), (0.451, 0.413, 0.352), "ivory", 0.152, 0.092, n=4)
        b.panel((0, -0.184, -0.011), (0.393, 0.088, 0.212), "smoke", 0.092, n=4)
        for s in (-1, 1):
            b.panel(
                (s * 0.083, -0.228, -0.017),
                (0.036, 0.015, 0.069),
                "headlight",
                0.013,
                n=2,
            )
            b.cyl((s * 0.222, 0, 0), 0.078, 0.047, accent, n=9, rot=(0, pi / 2, 0))
        b.box((0, 0.01, 0.177), (0.214, 0.056, 0.031), accent, 0.019, n=2)
    if reading:
        with b.at((0, -0.322, 0.285), (-0.78, 0, 0)):
            b.box((0, 0, 0), (0.329, 0.185, 0.022), "smoke", 0.019, n=2)
            b.box((0, 0, 0.013), (0.286, 0.149, 0.007), "lagoon", 0.011, n=2)


def glazing(b):
    # A single optical surface per opening avoids two layers of glass tint.
    for s in (-1, 1):
        x = s * 1.193
        b.add(
            [
                (x, -3.174, 1.219),
                (x, 3.174, 1.219),
                (x, 3.174, 2.619),
                (x, -3.174, 2.619),
            ],
            [(0, 1, 2, 3)],
            "glass",
        )
        y = s * 3.514
        b.add(
            [
                (-0.893, y, 1.216),
                (0.893, y, 1.216),
                (0.893, y, 2.634),
                (-0.893, y, 2.634),
            ],
            [(0, 1, 2, 3)],
            "glass",
        )
        for t in (-1, 1):
            a = v(t * 1.191, s * 3.159, 1.208)
            c = v(t * 0.869, s * 3.518, 1.208)
            b.add(
                (a, c, c + v(0, 0, 1.431), a + v(0, 0, 1.431)), [(0, 1, 2, 3)], "smoke"
            )


def saloon(b, cab):
    """Continuous low floor, glazed corners and two skylights around the air unit."""
    b.box((0, 0, 0.601), (2.421, 7.137, 0.244), "smoke", 0.409, 0.049, n=5)
    b.box((0, 0, 0.716), (2.283, 6.939, 0.052), "wood", 0.331, n=4)
    for s in (-1, 1):
        b.box((s * 1.137, 0, 0.921), (0.161, 6.488, 0.672), "persimmon", 0.061, n=2)
        b.box((0, s * 3.281, 0.911), (2.427, 0.571, 0.703), "persimmon", 0.278, n=6)
        b.box((s * 1.14, 0, 2.812), (0.163, 6.416, 0.434), "ivory", 0.071, 0.028, n=3)
        b.box((s * 1.072, 0, 2.618), (0.179, 6.106, 0.094), "smoke", 0.053, n=2)
        b.box((s * 1.199, 0, 2.687), (0.069, 6.322, 0.065), "waylight")
        b.box((s * 0.994, 0, 2.632), (0.061, 5.576, 0.032), "glow")
        b.box((0, s * 3.174, 2.824), (2.452, 0.845, 0.477), "ivory", 0.397, 0.062, n=6)
        # Fixed, raised glass and a continuous longitudinal cap strip on either edge.
        a, c = 0.742 * s, 2.831 * s
        b.add(
            [
                (-1.133, a, 2.976),
                (1.133, a, 2.976),
                (1.133, c, 2.976),
                (-1.133, c, 2.976),
            ],
            [(0, 1, 2, 3)],
            "glass",
        )
        for y in (1.102, 2.008, 2.686):
            b.box((0, s * y, 2.979), (2.269, 0.083, 0.061), "silver")
        for y in (-3.135, -2.047, -0.764, 0.764, 2.047, 3.135):
            b.box((s * 1.198, y, 1.931), (0.054, 0.061, 1.433), "bronze")
        for t in (-1, 1):
            b.box((s * 1.211, t * 0.366, 0.951), (0.049, 0.714, 0.642), "ivory")
            b.box((s * 1.212, t * 0.023, 1.918), (0.058, 0.034, 1.422), "silver")
            b.box((s * 1.211, t * 0.721, 1.904), (0.069, 0.051, 1.398), "ivory")
        for j in range(3):
            b.box((0, s * (3.039 + j * 0.117), 3.079), (1.192, 0.076, 0.057), "smoke")
    glazing(b)
    b.box((0, 0, 2.855), (2.413, 1.539, 0.468), "ivory", 0.17, 0.063, n=4)
    b.box((0, 0, 3.123), (1.856, 1.451, 0.165), "guide", 0.184, 0.054, n=3)
    for j in range(6):
        b.box(((j - 2.5) * 0.212, 0, 3.211), (0.104, 1.017, 0.041), "smoke")
    b.box((0, 0, 2.961), (0.119, 5.708, 0.093), "bronze")
    for s in (-1, 1):
        for j, y in enumerate((-2.487, -1.443, 1.323, 2.413)):
            x = s * 0.733
            # The backs face away from the central vestibule.
            with b.at((x, y, 1.124), pi if y < 0 else 0):
                b.box((0, 0, -0.236), (0.386, 0.341, 0.349), "bronze", 0.067, n=2)
                b.box((0, 0, -0.052), (0.66, 0.457, 0.104), "lagoon", 0.061, n=2)
                b.box((0, 0.217, 0.247), (0.633, 0.104, 0.578), "lagoon", 0.046, n=2)
                if (j + (1 if s > 0 else 0) + (1 if cab else 0)) % 2:
                    passenger(
                        b,
                        (0.729 if y > 0 else -0.819) * s,
                        "persimmon" if j % 2 else "gold",
                        j == 1,
                    )
