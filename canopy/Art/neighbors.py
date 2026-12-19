"""Linked street robot shells, pivot-local limbs and the parcels they relay."""

from math import pi

from redwood_blocks import avenue
from redwood_land import heading, v
from stations_kit import xf

ACCENTS = ("persimmon", "lagoon", "gold")
AXLE = (0, pi / 2, 0)


def helmet(b, accent, street=False):
    # The black gasket follows the visor, leaving the LEDs outside both shells.
    b.box((0, 0, 0), (0.516, 0.422, 0.392), "ivory", 0.164, 0.104, n=5)
    b.panel((0, -0.170, -0.008), (0.463, 0.12, 0.297), "bronze", 0.125, 0.022, n=5)
    b.panel((0, -0.205, -0.008), (0.435, 0.082, 0.27), "smoke", 0.113, 0.025, n=5)
    for s in (-1, 1):
        b.panel((s * 0.088, -0.249, 0.01), (0.042, 0.012, 0.092), "headlight", 0.021)
        b.cyl((s * 0.25, 0, 0), 0.096, 0.046, "bronze", n=16, b=0.008, rot=AXLE)
        b.cyl((s * 0.277, 0, 0), 0.074, 0.022, accent, n=16, b=0.007, rot=AXLE)
        b.cyl((s * 0.289, 0, 0), 0.028, 0.006, "waylight", n=10, rot=AXLE)
    b.box((0, 0, 0.187), (0.20, 0.26, 0.032), accent, 0.016, 0.008)
    if street:
        if accent == "persimmon":
            b.box((0, -0.07, 0.143), (0.525, 0.436, 0.042), accent, 0.142, 0.015, n=5)
            b.panel((0, -0.212, 0.105), (0.132, 0.04, 0.026), "headlight", 0.012)
        elif accent == "lagoon":
            b.rod((0.149, 0.04, 0.14), (0.178, 0.078, 0.30), 0.015, "smoke", n=8)
            b.cyl((0.178, 0.078, 0.30), 0.031, 0.068, "headlight", n=12, b=0.014)
            b.box((0, 0.009, 0.157), (0.48, 0.374, 0.080), accent, 0.143, 0.036)
        else:
            for x in (-0.11, 0.11):
                b.box((x, 0, 0.171), (0.047, 0.376, 0.093), accent, 0.023, 0.019)
    for x in (-0.075, 0, 0.075):
        b.box((x, 0.211, 0), (0.039, 0.015, 0.071), "bronze", 0.006)


def torso(b, accent):
    b.box((0, 0, 0.014), (0.366, 0.258, 0.171), "bronze", 0.072, 0.025)
    b.cyl((0, 0, 0.121), 0.131, 0.132, "smoke", n=12)
    b.box((0, 0, 0.297), (0.408, 0.326, 0.353), "ivory", 0.112, 0.067)
    b.cyl((0, 0, 0.49), 0.093, 0.124, "bronze", n=12)
    b.panel((0, -0.165, 0.339), (0.243, 0.033, 0.119), accent, 0.041, 0.008)
    b.panel((0, -0.184, 0.339), (0.119, 0.009, 0.025), "headlight", 0.012)
    b.box((0, 0.19, 0.292), (0.329, 0.142, 0.297), accent, 0.048, 0.029)
    b.box((0, 0.263, 0.292), (0.215, 0.015, 0.086), "smoke", 0.006)
    for x in (-0.063, 0, 0.063):
        b.box((x, 0.274, 0.292), (0.039, 0.008, 0.033), "waylight", 0.003)


def limb(b, length, radius, hand=False):
    b.cyl((0, 0, 0), radius, 1.94 * radius, "smoke", rot=AXLE, n=10, b=0.012)
    b.cyl((0, 0, -length * 0.5), 0.62 * radius, length, "silver", n=9)
    b.lathe(
        (0, 0, 0),
        [
            (-length * a, radius * r)
            for a, r in ((0.83, 0.72), (0.77, 0.92), (0.28, 1.02), (0.21, 0.93))
        ],
        "ivory",
        n=10,
    )
    if hand:
        b.box((0, 0, -length), (0.115, 0.139, 0.142), "smoke", 0.044, 0.029)
        b.cyl((0, 0, 0.014 - length), 0.078, 0.024, "gold", n=10)


def boot(b):
    b.box((0, -0.043, -0.064), (0.178, 0.293, 0.052), "ink", 0.053, 0.012)
    b.box((0, -0.04, -0.011), (0.172, 0.272, 0.094), "ivory", 0.058, 0.028)
    b.cyl((0, 0, 0.014), 0.068, 0.147, "bronze", n=10, rot=AXLE)


def parcel(b):
    b.box((0, 0, 0), (0.357, 0.233, 0.241), "persimmon", 0.03, 0.017)
    b.box((0, 0, 0.099), (0.364, 0.237, 0.045), "gold", 0.018, 0.009)
    for s in (-1, 1):
        b.box((0, s * 0.117, 0), (0.147, 0.008, 0.081), "ivory", 0.003)
        b.box((s * 0.179, 0, 0), (0.019, 0.137, 0.053), "smoke", 0.009)


def townspeople(site):
    site.section("Station commuters")
    # Three standing reference assemblies share hinge-local parts. The runtime
    # instances these along the two closed paths exported with the pavements.
    for i, accent in enumerate(ACCENTS):
        assembly(site, i, accent)


def assembly(site, i, accent):
    p = v(*avenue(i * 2, False), -0.458)
    at = xf(p, heading(v(*avenue(i * 2 + 1, False), p.z) - p) + pi / 2)

    def part(name, origin, factory):
        site.instance("Neighbor_" + name, at @ xf(origin), factory)

    part(f"Body{i}", (0, 0, 0.77), lambda b: torso(b, accent))
    part(f"Head{i}", (0, 0, 1.473), lambda b: helmet(b, accent, street=True))
    for s in (-1, 1):
        part("Thigh", (s * 0.111, 0, 0.77), lambda b: limb(b, 0.34, 0.081))
        part("Shin", (s * 0.111, 0, 0.43), lambda b: limb(b, 0.34, 0.075))
        part("Boot", (s * 0.111, 0, 0.09), boot)
        part("Arm", (s * 0.257, 0, 1.14), lambda b: limb(b, 0.243, 0.072))
        part("Forearm", (s * 0.257, 0, 0.897), lambda b: limb(b, 0.252, 0.068, True))
    if not i:
        part("Parcel", (0, -0.326, 0.994), parcel)
