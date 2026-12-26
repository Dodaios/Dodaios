"""Author a rail-mounted luffing harbor crane on the working pier."""

import math
from collections import defaultdict

import unreal

CRANE_TAG = "Fjord.HarborCrane"
MATERIAL_DIR = "/Game/Fjord/Industry/SM_FjordTransfer/Materials/"
CRANE_FINISHES = (
    "Dark_drawn_steel",
    "Brushed_zinc_edges",
    "Safety_ochre",
    "Weathered_machine_skin",
    "Glacier_glazing",
    "Graphite_rubber",
    "Petrol_blue_enamel",
)


def place_quay_crane(harbor, tag):
    """Local X follows the pier rails. The slewing jib reaches north over the water."""
    origin = (harbor[0] - 6650, harbor[1] + 850, harbor[2] + 15)
    dark, zinc, ochre, skin, glass, rubber, blue = CRANE_FINISHES
    batches = defaultdict(list)

    def element(shape, finish, point, size, rotation=None):
        batches[shape, finish].append(
            unreal.Transform(
                unreal.Vector(*(o + v for o, v in zip(origin, point, strict=True))),
                rotation or unreal.Rotator(),
                unreal.Vector(*(v / 100 for v in size)),
            )
        )

    def box(finish, at, size):
        element("Cube", finish, at, size)

    def section(finish, a, b, width, depth=None, round_section=False):
        delta = [v - u for u, v in zip(a, b, strict=True)]
        length = math.hypot(*delta)
        yaw = math.degrees(math.atan2(delta[1], delta[0]))
        pitch = math.degrees(math.atan2(delta[2], math.hypot(*delta[:2])))
        center = tuple((u + v) / 2 for u, v in zip(a, b, strict=True))
        if round_section:
            element(
                "Cylinder",
                finish,
                center,
                (width, width, length),
                unreal.Rotator(pitch=pitch - 90, yaw=yaw, roll=0),
            )
        else:
            element(
                "Cube",
                finish,
                center,
                (length, width, depth or width),
                unreal.Rotator(pitch=pitch, yaw=yaw, roll=0),
            )

    def tube(finish, a, b, diameter):
        section(finish, a, b, diameter, round_section=True)

    # Continuous flanged rails, base plates and wheel stops. Both running
    # surfaces sit above the precast quay deck along its entire length.
    for y in (-305, 305):
        for height, width, depth in ((2, 28, 4), (10, 8, 15), (19, 16, 5)):
            box(zinc if height == 19 else dark, (0, y, height), (6550, width, depth))
        for x in range(-3150, 3151, 150):
            box(zinc, (x, y, 2), (25, 45, 4))
        for x in (-3200, 3200):
            box(ochre, (x, y, 39), (46, 39, 65))

    # Four travelling bogies under a portal left clear for quay traffic.
    for x in (-365, 365):
        for y in (-305, 305):
            for dx in (-55, 55):
                tube(dark, (x + dx, y - 15, 55), (x + dx, y + 15, 55), 68)
            box(ochre, (x, y, 102), (205, 79, 45))
            section(blue, (x, y, 120), (x * 0.60, y * 0.68, 680), 54, 74)
    for sign in (-1, 1):
        section(blue, (-365, sign * 305, 155), (365, sign * 305, 155), 55, 78)
        section(blue, (sign * 260, -224, 630), (sign * 260, 224, 630), 70, 90)
        for side in (-1, 1):
            section(zinc, (sign * 365, side * 305, 220), (sign * 42, side * 208, 650), 18)
    box(blue, (0, 0, 668), (570, 508, 63))
    tube(dark, (0, 0, 696), (0, 0, 744), 465)
    tube(ochre, (0, 0, 744), (0, 0, 760), 482)
    box(dark, (0, -63, 786), (555, 825, 52))
    # Rear ballast, winch house, louvres and north-facing glazed operator cab.
    for i in range(4):
        box(skin, (0, -420 + i * 58, 900), (393, 54, 174))
    box(blue, (23, -100, 918), (350, 270, 211))
    box(zinc, (23, -100, 1031), (373, 292, 16))
    for y in range(-202, 7, 24):
        box(dark, (201, y, 943), (7, 13, 69))
    box(ochre, (-231, 82, 886), (145, 177, 152))
    box(glass, (-231, 172, 915), (129, 5, 68))
    box(glass, (-305, 81, 915), (5, 150, 68))
    box(dark, (-231, 82, 967), (159, 192, 12))
    # Access ladder and guard rails give the machinery human scale.
    for x in (-261, -205):
        tube(zinc, (x, -328, 112), (x, -328, 830), 6)
    for z in range(138, 820, 28):
        tube(zinc, (-261, -328, z), (-205, -328, z), 5)
    for x in (-269, 269):
        tube(ochre, (x, -452, 914), (x, 255, 914), 6)
        tube(zinc, (x, -452, 866), (x, 255, 866), 4)
        for y in range(-450, 253, 100):
            tube(ochre, (x, y, 811), (x, y, 914), 7)

    # Two backmast frames support the pendants and the tapered lattice jib.
    for x in (-150, 150):
        section(blue, (x, -276, 814), (x, -58, 1740), 35, 44)
        section(blue, (x, 183, 815), (x, -58, 1740), 32, 38)
        tube(rubber, (x, -400, 954), (x, -58, 1746), 10)
        tube(zinc, (x, -58, 1746), (x * 0.36, 1738, 2100), 12)
    section(ochre, (-170, -58, 1738), (170, -58, 1738), 45, 54)

    stations = []
    for step in range(9):
        t = step / 8
        y = 165 + 1820 * t
        z = 867 + 1230 * t
        half = 147 - 94 * t
        high = 175 - 80 * t
        stations.append(((-half, y, z), (half, y, z), (0, y - 24, z + high)))
    for i, (a, b) in enumerate(zip(stations[:-1], stations[1:], strict=True)):
        for corner in range(3):
            section(ochre, a[corner], b[corner], 19 if corner == 2 else 23)
            other = (corner + 1) % 3
            section(zinc, a[corner], a[other], 10)
            section(ochre, a[corner if i % 2 else other], b[other if i % 2 else corner], 13)
    tip_y, tip_z = stations[-1][0][1:]
    # Hoist runs from the real drum to the head sheaves. Twin vertical falls
    # terminate at the suspended block; the cargo sling hangs in four legs.
    tube(dark, (-126, 40, 1050), (126, 40, 1050), 112)
    for x in (-65, 65):
        tube(ochre, (x - 13, tip_y, tip_z + 27), (x + 13, tip_y, tip_z + 27), 82)
        tube(rubber, (x, 40, 1106), (x, tip_y - 4, tip_z + 65), 7)
        tube(rubber, (x, tip_y + 36, tip_z + 28), (x, tip_y + 36, 761), 7)
    box(ochre, (0, tip_y + 36, 736), (172, 55, 50))
    for x in (-176, 176):
        for y in (-85, 85):
            tube(dark, (0, tip_y + 36, 712), (x, tip_y + 36 + y, 507), 5)
        box(ochre, (x, tip_y + 36, 490), (26, 201, 34))
    for y in (-85, 85):
        box(ochre, (0, tip_y + 36 + y, 490), (377, 27, 34))

    for (shape, finish_name), transforms in batches.items():
        mesh = unreal.EditorAssetLibrary.load_asset("/Engine/BasicShapes/" + shape)
        material = unreal.EditorAssetLibrary.load_asset(MATERIAL_DIR + finish_name)
        if not mesh or not material:
            raise RuntimeError(f"Missing quay crane asset {shape}/{finish_name}")
        owner = unreal.FjordLandscapeAuthoring.place_instances(mesh, transforms)
        tag(
            owner,
            "Quay crane · " + finish_name + " " + shape,
            "Fjord/Infrastructure/Crane",
            [CRANE_TAG],
        )
        component = owner.get_component_by_class(unreal.HierarchicalInstancedStaticMeshComponent)
        component.set_material(0, material)
    unreal.log(
        f"FJORD_QUAY_CRANE_AUTHORED batches={len(batches)} parts={sum(map(len, batches.values()))}"
    )
