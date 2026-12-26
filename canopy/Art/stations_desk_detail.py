"""Linked, human-scale workbench fittings for the Canopy desk islands.

All hardware stays on the desktop or the existing acoustic divider. Neither
the footprint nor the operator's keyboard, monitor and chair are moved.
"""

from __future__ import annotations

from math import cos, pi, sin

from stations_kit import RX, xf, rz


# The two opposing faces share a sloping upholstered panel. A low end and
# a high end alternate between groups to keep sightlines across the studio.
FABRIC = (
    "fern",
    "moss",
    "linen",
    "moss",
    "moss",
    "fern",
    "moss",
    "linen",
    "fern",
    "moss",
    "fern",
)
# Deliberate pairs, indexed by island. The caddy end gets just one return,
# above the book stack and opposite its plant.
RETURNS = (
    ("high", "low"),
    ("low", "short"),
    ("short", "high"),
    ("low", "low"),
    ("low", "high"),
    ("high", "short"),
    ("short", "low"),
    ("high", "high"),
    (None, "short"),
    (None, "high"),
    (None, "low"),
)
TOOLS = (
    (0, 4, 2, 1),
    (3, 5, 1, 0),
    (1, 2, 5, 4),
    (5, 3, 0, 2),
    (2, 1, 4, 3),
    (4, 0, 5, 1),
    (0, 2, 3, 5),
    (1, 4, 3, 0),
    (3, 2),
    (4, 1),
    (0, 5),
)
# Outer, middle and inner shoots turn away from the newly upholstered edges.
# Rows follow the three positions in the trough, columns the four leaf meshes.
LEAF_ANGLES = (
    (260, 120, 210, 290),
    (320, 180, 120, 190),
    (40, 230, 180, 250),
)


def return_panel(b, profile):
    """A tapered wool panel with self-piping, walnut rail and brass clamps."""
    length, height, linen = {
        "high": (0.732, 1.477, "moss"),
        "low": (0.694, 1.357, "fern"),
        "short": (0.529, 1.428, "linen"),
    }[profile]
    # The return flares up to the spine, with a large radius by the elbow.
    start, bottom = 0.043, 0.77
    rise = height - bottom
    yz = [
        (start, bottom),
        (length - 0.058, bottom),
        (length - 0.026, bottom + 0.006),
        (length - 0.008, bottom + 0.019),
        (length, bottom + 0.046),
        (length, bottom + rise * 0.49),
        (length - 0.009, bottom + rise * 0.59),
        (length - 0.036, bottom + rise * 0.676),
        (length - 0.084, bottom + rise * 0.751),
        (length - 0.159, bottom + rise * 0.808),
        (length * 0.51, bottom + rise * 0.906),
        (length * 0.35, bottom + rise * 0.977),
        (length * 0.247, height),
        (start, height),
    ]
    rings = []
    for x, shrink in ((-0.025, 0.958), (-0.02, 1.0), (0.02, 1.0), (0.025, 0.958)):
        rings.append(
            [
                (
                    x,
                    length * 0.5 + (y - length * 0.5) * shrink,
                    bottom + rise * 0.5 + (z - bottom - rise * 0.5) * shrink,
                )
                for y, z in yz
            ]
        )
    b.stack(rings, linen)
    b.tube(
        [(0, y, z) for y, z in yz[5:]],
        0.0058,
        "saddle" if linen == "linen" else "honey",
        n=6,
    )
    b.box(
        (0, (start + length) / 2, 0.767),
        (0.052, length - start, 0.026),
        "walnut",
        0.008,
        0.003,
        n=2,
    )
    for y in (0.145, length - 0.093):
        b.box((0, y, 0.750), (0.075, 0.053, 0.020), "brass", 0.007, 0.002, n=2)
    # Sparse pressed ribs on the outer face, with deliberately uneven lengths.
    for sign in (-1, 1):
        for i in range(5):
            z = 0.263 + 0.036 * i
            b.box(
                (sign * 0.025, length * 0.47 - i * 0.042, 0.868 + z / 2),
                (0.0035, 0.008, z),
                "moss" if linen != "moss" else "fern",
            )


def returns(shop, center, profile, *, double):
    if not profile:
        return
    name = "Upholstered return | " + profile
    shop.instance(name, center, lambda b: return_panel(b, profile))
    if double:
        shop.instance(name, center @ xf(rot=pi), lambda b: return_panel(b, profile))


def reading_light(b, shade):
    """A pivoting reading hood clipped to the rail, clear of the active glass."""
    x = 0.794
    b.panel((x, -1.114, 1.378), (0.083, 0.029, 0.064), "bronze", 0.012, 0.002, n=2)
    b.cyl((x, -1.09, 1.381), 0.019, 0.025, "brass", n=10, b=0.002, rot=RX)
    b.tube(
        [
            (x, -1.08, 1.381),
            (x, -1.032, 1.389),
            (x, -1.003, 1.389),
            (x, -0.978, 1.379),
            (x, -0.966, 1.348),
            (x, -0.962, 1.309),
        ],
        0.009,
        "brass",
        n=7,
    )
    b.cyl((x, -0.962, 1.304), 0.018, 0.031, "bronze", n=10, b=0.001)
    # Rolled metal shade with a real milky diffuser and a brass lip.
    b.lathe(
        (x, -0.962, 1.224),
        [(0, 0.118), (0.011, 0.118), (0.039, 0.096), (0.063, 0.057), (0.071, 0.022)],
        shade,
        n=16,
    )
    b.cyl((x, -0.962, 1.225), 0.119, 0.008, "brass", n=16)
    b.cyl((x, -0.962, 1.218), 0.108, 0.008, "warm", n=16)


def color_fan(b):
    """Pivoting finish samples. No writing or imitated project state."""
    b.box((0, 0, 0.009), (0.221, 0.228, 0.018), "saddle", 0.018, 0.003, n=2)
    b.box((0, 0, 0.019), (0.206, 0.215, 0.004), "linen", 0.013, n=2)
    for i, mat in enumerate(("moss", "ocean", "ivory", "clay", "oak")):
        with b.at((0, 0.075, 0.024 + i * 0.0026), rz(-30 + i * 15)):
            b.box((0, -0.063, 0), (0.047, 0.169, 0.0023), "sheet", 0.004, n=1)
            b.box((0, -0.087, 0.0012), (0.041, 0.110, 0.0004), mat, 0.002, n=1)
    b.cyl((0, 0.075, 0.036), 0.008, 0.006, "brass", n=10, b=0.001)


def glasses(b):
    """Thin metal reading glasses resting on a closed folio."""
    for side in (-1, 1):
        loops = []
        for j in range(15):
            angle = 2 * pi * j / 14
            loops.append((side * 0.035 + 0.030 * cos(angle), 0.021 * sin(angle), 0.007))
        b.tube(loops, 0.0018, "bronze", n=5)
        b.tube(
            [
                (side * 0.064, 0, 0.007),
                (side * 0.063, 0.016, 0.004),
                (side * 0.046, 0.078, 0.003),
                (side * 0.040, 0.088, 0.003),
            ],
            0.0024,
            "saddle",
            n=5,
        )
    b.rod((-0.007, 0.003, 0.007), (0.007, 0.003, 0.007), 0.0021, "brass", n=6)


def soft_edges(b, style):
    """Narrow binding and two cast rivets, outside the keys and pointing hand."""
    trim = ("saddle", "linen", "moss", "saddle", "fern", "linen")[style]
    for x in (-0.414, 0.414):
        b.box((x, -0.478, 0.7424), (0.005, 0.306, 0.0008), trim)
        for y in (-0.607, -0.349):
            b.cyl((x, y, 0.743), 0.004, 0.001, "brass", n=7)
    b.box((0, -0.658, 0.7424), (0.752, 0.004, 0.0008), trim)
