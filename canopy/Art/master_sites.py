"""Per-site art direction for the local Canopy master. All positions are metres."""

from __future__ import annotations

from dataclasses import dataclass
from math import radians, tan

import bpy
from mathutils import Matrix, Vector


@dataclass(frozen=True)
class District:
    title: str
    hero: tuple
    sky: tuple
    sun: tuple
    exposure: float


DISTRICTS = {
    "redwood": District(
        "Timber studio",
        ((1, -153, 131), (0, -0.8, 2), 84.5),
        (26, 28, 0.212, (1.06, 0.875, 0.562, 1.0)),
        (11.6, (1.0, 0.695, 0.401), (26.0, 50.0, 27.0), 0.69),
        0.215,
    ),
    "circuit": District(
        "Rain circuit",
        ((-14, -156, 132), (0, 5.7, 2.2), 47.5),
        (26, 322, 0.249, (0.731, 0.865, 1.10, 1.0)),
        (5.16, (1.0, 0.827, 0.621), (-43, 26, 29), 3.9),
        0.08,
    ),
    "harbor": District(
        "Estuary rail works",
        ((-41, -120, 81), (7.5, 1.8, 3.55), 43.8),
        (29, 69, 0.203, (0.884, 0.91, 0.908, 1.0)),
        (8.09, (1.0, 0.747, 0.516), (-38, -21, 33), 1.17),
        0.14,
    ),
    "mesa": District(
        "High desert cableway",
        ((-32, -144, 113), (19, 1, 1.5), 50),
        (38, 124, 0.191, (0.949, 0.926, 0.861, 1.0)),
        (8.72, (1.0, 0.783, 0.545), (47, -35, 33), 1.07),
        0.06,
    ),
}


def cast_archive(layer):
    """Keep every binding editable. Display an authored sample, with no user records."""
    chosen = (7, 5, 8, 6, 6, 4, 7, 5, 6)
    count = 0
    # Visibility changes invalidate Blender's live collection iterator.
    for ob in tuple(layer.all_objects):
        if not ob.name.startswith("Volume_"):
            continue
        index = int(ob.name.split("_")[1])
        bay, slot = divmod(index, 8)
        visible = slot < chosen[bay]
        ob.hide_viewport = ob.hide_render = not visible
        ob["studio_sample"] = visible
        count += int(visible)
    if count != sum(chosen):
        raise RuntimeError("The complete set of ledger slots is required")
    return count


def pose_transit(key, apex, target):
    """Freeze the authored transport on its own surveyed track or cable."""
    objects = bpy.data.objects
    if key == "circuit":
        route = objects["Track_296"]
        pose = route.matrix_world.copy()
        # The race route's 15 mm navigation clearance is above the asphalt.
        pivot = bpy.data.objects.new("Apex | Home straight", None)
        target.objects.link(pivot)
        pivot.matrix_world = pose @ Matrix.Translation((0, 0.19978, -0.014))
        pivot.empty_display_size = 0.18
        for part in tuple(apex.all_objects):
            if part.type != "MESH":
                continue
            linked = part.copy()
            linked.name = "Circuit | " + part.name
            target.objects.link(linked)
            linked.parent = pivot
            linked.matrix_parent_inverse = Matrix.Identity(4)
            linked.matrix_basis = part.matrix_world.copy()
    if key == "harbor":
        train = objects["HarborExpress"]
        train.location.y = -25.6
    if key == "mesa":
        for tag, sample in (("A", 32), ("B", 96)):
            objects["Gondola" + tag].matrix_world = objects[
                f"Tram{tag}_{sample:03}"
            ].matrix_world.copy()


def practical_lights(key, lamp):
    """Follow actual fixture placements. No photographic cards or backplates."""
    if key == "circuit":
        for marker in bpy.context.scene.objects[:]:
            if not marker.name.startswith("PathLight_"):
                continue
            where = marker.matrix_world.translation
            aim = marker.matrix_world.to_quaternion() @ Vector((1, 0, 0))
            lamp(
                "Track | " + marker.name,
                "AREA",
                3600,
                (0.684, 0.83, 1),
                where + aim * 0.12,
                where + aim * 17,
                3.14,
                1.1,
            )
    if key == "harbor":
        for marker in bpy.context.scene.objects[:]:
            if marker.name.startswith("QuayLamp_"):
                where = marker.matrix_world.translation
                lamp(
                    "Canal | " + marker.name,
                    "AREA",
                    94,
                    (1, 0.54, 0.221),
                    where - Vector((0, 0, 0.09)),
                    where - Vector((0, 0, 4)),
                    0.28,
                    0.28,
                )
        for side in (-1, 1):
            for i, y in enumerate((-7.68, -1.137, 5.262, 11.418)):
                x = side * 25.39
                lamp(
                    f"Engine hall | Task {side} {i}",
                    "AREA",
                    53,
                    (1, 0.701, 0.467),
                    (x, y, 3.073),
                    (x, y, 0.9),
                    2.64,
                    0.114,
                )
        for i, x in enumerate((-27.327, -21.642, 19.553, 25.226)):
            lamp(
                f"Engine hall | Carriage {i}",
                "AREA",
                117,
                (1, 0.512, 0.227),
                (x, 17.221, 3.01),
                (x, 17.221, 0.7),
                1.66,
                0.58,
            )
    if key == "mesa":
        for label in ("TramValley", "TramRim"):
            where = bpy.data.objects[label].matrix_world.translation
            lamp(
                "Terminal | " + label,
                "AREA",
                328,
                (1, 0.66, 0.29),
                where + Vector((0, 0, 4.14)),
                where,
                3.3,
                1.72,
            )


def additional_cameras(key, camera):
    frames = {}
    objects = bpy.data.objects
    if key == "redwood":
        view = ((6.1, -37.4, 4.27), (-0.2, -16.7, 2.4), 35.0)
        title = "Creek approach"
    elif key == "circuit":
        position = objects["Track_296"].matrix_world.translation
        view = (
            position + Vector((7.73, -3.38, 1.43)),
            position + Vector((0.27, 0.06, 0.54)),
            43,
        )
        title = "Home straight"
    elif key == "harbor":
        view = ((62.8, -44.3, 18.86), (40.8, -8, 12.37), 35.5)
        title = "Express • Estuary"
    else:
        position = objects["GondolaA"].matrix_world.translation
        view = (
            position + Vector((11.93, 5.04, 7.15)),
            position + Vector((-1.48, -2.62, 0.91)),
            38.5,
        )
        title = "Above the narrows"
    frames["vista"] = camera("03 | " + title, *view)
    if key == "redwood":
        for label, title, eye, focus, fov in (
            ("map", "08 | Arroyo • Canopy railway", (-62, -225, 214), (0, 12, 4), 52),
            ("grove", "09 | Arroyo • Estuary", (178, -341, 226), (16, -34, 5), 52),
            ("street", "10 | Arroyo • Station", (-8, -79, 1.3), (64, -53, 8), 71),
        ):
            frames[label] = camera(title, eye, focus, 18 / tan(radians(fov) / 2))
    if "Screen_00" in objects:
        screen = objects["Screen_00"].matrix_world
        frames["trio"] = camera(
            "11 | Instrument desk",
            screen @ Vector((0.09, -1.32, 1.66)),
            screen @ Vector((0.01, -0.11, -0.04)),
            18 / tan(radians(55.5) / 2),
        )
    if "PrintEye_00" in objects and "PrintAim_00" in objects:
        frames["bay0"] = camera(
            "12 | Deposition",
            objects["PrintEye_00"].matrix_world.translation,
            objects["PrintAim_00"].matrix_world.translation,
            18 / tan(radians(53) / 2),
        )
    if "Output_01" in objects:
        center = objects["Output_01"].matrix_world.translation
        frames["output"] = camera(
            "13 | Exhibit",
            center + Vector((-0.71, -4.34, 1.58)),
            center + Vector((0, -0.12, 0.16)),
            18 / tan(radians(66) / 2),
        )
    if "ArchiveCamera" in objects:
        import archive

        frames["archive"] = camera(
            "04 | West window • Archive", archive.EYE, archive.LOOK, archive.LENS
        )
    if "WebEye" in objects and "WebAim" in objects:
        import review

        frames["review"] = camera(
            "05 | Presentation island",
            objects["WebEye"].matrix_world.translation,
            objects["WebAim"].matrix_world.translation,
            18 / tan(radians(review.FOV) / 2),
        )
    return frames
