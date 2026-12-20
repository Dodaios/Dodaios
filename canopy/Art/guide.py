"""The playable studio guide, with local pivots shared by all districts."""

from neighbors import boot, helmet, limb, torso
from stations_kit import xf


def crown(b):
    helmet(b, "ocean")
    for side in (-1, 1):
        b.rod((side * 0.13, 0.065, 0.135), (side * 0.186, 0.105, 0.29), 0.014, "brass", n=12)
        b.cyl((side * 0.186, 0.105, 0.29), 0.033, 0.063, "teal", n=16, b=0.021)
    b.box((0, 0.003, 0.155), (0.50, 0.39, 0.065), "ocean", 0.15, 0.026, n=6)
    b.box((0, 0.003, 0.133), (0.502, 0.392, 0.013), "teal", 0.15, 0.005, n=6)


def pack(b):
    torso(b, "ocean")
    b.cyl((0, 0, 0.495), 0.205, 0.076, "saddle", n=32, b=0.022)
    b.box((0, 0.264, 0.29), (0.303, 0.048, 0.248), "brass", 0.046, 0.016)
    b.box((0, 0.286, 0.29), (0.279, 0.04, 0.224), "ocean", 0.04, 0.015)
    for i, height in enumerate((0.042, 0.091, 0.145, 0.078, 0.042)):
        b.box(((i - 2) * 0.041, 0.309, 0.29), (0.019, 0.012, height), "teal", 0.006, 0.004)


def guide(shop):
    shop.section("Campus guide")
    shop.palette.update(
        bronze=shop.palette["brass"],
        smoke=shop.palette["black"],
        headlight=shop.palette["ice"],
        waylight=shop.palette["teal"],
        silver=shop.palette["alloy"],
        gold=shop.palette["brass"],
    )

    def part(key, x, z, make):
        shop.instance("Guide_" + key, xf((x, 0, z)), make)

    part("Body", 0, 0.77, pack)
    part("Head", 0, 1.473, crown)
    for side in (-1, 1):
        part("Thigh", side * 0.111, 0.77, lambda b: limb(b, 0.34, 0.081))
        part("Shin", side * 0.111, 0.43, lambda b: limb(b, 0.34, 0.075))
        part("Boot", side * 0.111, 0.09, boot)
        part("Arm", side * 0.257, 1.14, lambda b: limb(b, 0.243, 0.072))
        part("Forearm", side * 0.257, 0.897, lambda b: limb(b, 0.252, 0.068, True))
