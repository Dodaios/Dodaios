"""Produce or rebuild /Game/Fjord/Maps/FjordBasin as a 16.1x16.1 km war-industry open world.

Pass this file to UnrealEditor-Cmd -run=pythonscript -script=<absolute path>.
Build the project's editor target first. All source data is local and versioned.
"""

import array
import hashlib
import json
import math
import random
import sys
from pathlib import Path

import unreal

sys.path.insert(0, str(Path(__file__).parent))
from fjord_infrastructure import infrastructure
from fjord_lighting import apply_daylight
from fjord_material_usage import finalize_material_usage
from fjord_materials import ASSETS, import_content, surfaces
from fjord_quay_crane import place_quay_crane

MAP = "/Game/Fjord/Maps/FjordBasin"
TAG = "Fjord.Generated"
ROOT = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()))
TERRAIN = ROOT / "SourceArt" / "Terrain"
ACTORS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
LEVELS = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)


def tag(actor, label, folder, extra=None):
    if not actor:
        raise RuntimeError(f"Unable to create {label}")
    actor.set_actor_label(label)
    actor.set_folder_path(folder)
    actor.set_editor_property("tags", [TAG, *(extra or [])])
    return actor


def spawn(cls, label, group, at=(0, 0, 0), rot=None):
    actor = ACTORS.spawn_actor_from_class(cls, unreal.Vector(*at), rot or unreal.Rotator())
    return tag(actor, label, group)


def new_mesh(source, directory, name):
    package = directory + "/" + name
    meshes = [
        a for a in import_content(source, directory, name) if isinstance(a, unreal.StaticMesh)
    ]
    if len(meshes) != 1:
        raise RuntimeError(f"{source.name}: expected one static mesh, got {len(meshes)}")
    mesh = meshes[0]
    if mesh.get_path_name().split(".")[0] != package and not ASSETS.rename_loaded_asset(
        mesh, package
    ):
        raise RuntimeError(f"Could not publish mesh {package}")
    ASSETS.save_loaded_asset(mesh, only_if_is_dirty=False)
    return mesh


def mesh_actor(mesh, label, folder, at, scale=(1.0, 1.0, 1.0), rot=None, material=None):
    actor = spawn(unreal.StaticMeshActor, label, folder, at, rot)
    component = actor.static_mesh_component
    component.set_static_mesh(mesh)
    if material:
        component.set_material(0, material)
    actor.set_actor_scale3d(unreal.Vector(*scale))
    return actor


def sky():
    spawn(unreal.SkyAtmosphere, "Maritime atmosphere", "Fjord/Lighting")
    sun = spawn(unreal.DirectionalLight, "Late winter sun", "Fjord/Lighting")
    light = sun.light_component
    light.set_mobility(unreal.ComponentMobility.MOVABLE)
    light.set_editor_property("atmosphere_sun_light", True)
    fill = spawn(unreal.SkyLight, "Fjord skylight", "Fjord/Lighting").light_component
    fill.set_mobility(unreal.ComponentMobility.MOVABLE)
    fog = spawn(
        unreal.ExponentialHeightFog, "Maritime haze", "Fjord/Lighting", (0, 0, 18000)
    ).component
    fog.set_editor_property("fog_density", 0.0055)
    fog.set_editor_property("fog_height_falloff", 0.065)
    fog.set_editor_property("start_distance", 16000.0)
    fog.set_editor_property("enable_volumetric_fog", False)
    apply_daylight(ACTORS.get_all_level_actors())


def scatter(model, decoded, nature):
    rng = random.Random(127)  # noqa: S311 - fixed world seed rebuilds identical geology clusters.
    side = model["samples"]
    grid = model["xy_scale_cm"]
    origin = model["origin_cm"]
    max_coord = origin + (side - 2) * grid
    sites = list(model["sites_cm"].values())
    lx, ly, lz = model["lake_cm"]

    def z_at(x, y):
        cx = max(origin + grid, min(max_coord - grid, x))
        cy = max(origin + grid, min(max_coord - grid, y))
        col, row = (cx - origin) / grid, (cy - origin) / grid
        ix, iy = int(col), int(row)
        fx, fy = col - ix, row - iy
        a, b = decoded[iy * side + ix : iy * side + ix + 2]
        c, d = decoded[(iy + 1) * side + ix : (iy + 1) * side + ix + 2]
        h = (1 - fy) * (a + (b - a) * fx) + fy * (c + (d - c) * fx)
        return (h - 32768) * model["z_scale"] / 128

    batches = {key: [] for key in nature}
    span = abs(origin) - 25000
    for _ in range(28000):
        x, y = rng.uniform(-span, span), rng.uniform(-span, span)
        z = z_at(x, y)
        if z < 250 or any(abs(x - px) < 16500 and abs(y - py) < 12500 for px, py, _ in sites):
            continue
        if abs(x - lx) < 52000 and abs(y - ly) < 40000 and z < lz + 400:
            continue
        dx = (z_at(x + grid, y) - z_at(x - grid, y)) / (2 * grid)
        dy = (z_at(x, y + grid) - z_at(x, y - grid)) / (2 * grid)
        grade = math.hypot(dx, dy)
        cloud = math.sin(x / 18000 + math.sin(y / 22000)) + 0.7 * math.sin(
            y / 14000 - 0.5 * math.cos(x / 16000)
        )
        if grade > 0.38 and rng.random() < 0.24:
            kind = "rock_face_01"
            desired_cm = rng.uniform(750.0, 2600.0)
        elif z < 34000 + cloud * 9000 and grade < 0.65 and cloud > 0.15 and rng.random() < 0.35:
            kind = "fir_sapling"
            desired_cm = rng.uniform(450.0, 1250.0)
        elif rng.random() < 0.22:
            kind = "boulder_01"
            desired_cm = rng.uniform(220.0, 1150.0)
        else:
            continue
        bounds = nature[kind].get_bounding_box()
        scale = desired_cm / max(1.0, bounds.max.z - bounds.min.z)
        sink = desired_cm * (0.20 if kind != "fir_sapling" else 0.04)
        yaw = (
            rng.uniform(-180, 180) if kind != "rock_face_01" else math.degrees(math.atan2(-dy, -dx))
        )
        transform = unreal.Transform()
        height_scale = scale * rng.uniform(0.92, 1.12)
        transform.translation = unreal.Vector(x, y, z - bounds.min.z * height_scale - sink)
        transform.rotation = unreal.Rotator(pitch=0, yaw=yaw, roll=0).quaternion()
        transform.scale3d = unreal.Vector(scale, scale, height_scale)
        batches[kind].append(transform)
    for kind, instances in batches.items():
        if not instances:
            continue
        tag(
            unreal.FjordLandscapeAuthoring.place_instances(nature[kind], instances),
            kind,
            "Fjord/Geology and forest",
        )
        unreal.log(f"Fjord: placed {len(instances)} instances of {kind}")
    return z_at


def author():
    model = json.loads((TERRAIN / "basin.json").read_text(encoding="utf-8"))
    path = TERRAIN / "FjordBasin.r16"
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != model["height_sha256"]:
        raise RuntimeError("The basin heightfield and its layout manifest do not match")
    decoded = array.array("H")
    decoded.frombytes(raw)
    if sys.byteorder != "little":
        decoded.byteswap()
    land_mat, water_mat = surfaces(TERRAIN)
    station = None
    frame_mesh = None
    found_mesh = None
    for name in ("SM_FjordTransfer", "SM_FjordFrame", "SM_FjordFoundations", "SM_FjordCarrier"):
        mesh = new_mesh(
            ROOT / "SourceArt" / "Station" / (name + ".gltf"), "/Game/Fjord/Industry", name
        )
        if name == "SM_FjordTransfer":
            station = mesh
        elif name == "SM_FjordFrame":
            frame_mesh = mesh
        elif name == "SM_FjordFoundations":
            found_mesh = mesh
    war_meshes = {}
    for name in (
        "SM_WarBastionWall",
        "SM_WarWatchtower",
        "SM_WarCitadelSpire",
        "SM_WarBlastFurnace",
        "SM_WarGantryCrane",
        "SM_WarPowerPylon",
        "SM_WarArmoredHauler",
    ):
        war_meshes[name] = new_mesh(
            ROOT / "SourceArt" / "Station" / (name + ".gltf"), "/Game/Fjord/Industry", name
        )
    nature = {
        key: new_mesh(
            TERRAIN / "Scans" / key / ("SM_" + key + ".gltf"), "/Game/Fjord/Nature", "SM_" + key
        )
        for key in ("fir_sapling", "rock_face_01", "boulder_01")
    }
    if ASSETS.does_asset_exist(MAP):
        if not LEVELS.load_level(MAP):
            raise RuntimeError("Could not open the existing FjordBasin map")
        for actor in ACTORS.get_all_level_actors():
            if TAG in [str(item) for item in actor.tags] and not ACTORS.destroy_actor(actor):
                raise RuntimeError("Could not remove a previously generated actor")
    else:
        ASSETS.make_directory("/Game/Fjord/Maps")
        if not LEVELS.new_level(MAP, is_partitioned_world=False):
            raise RuntimeError("Could not create FjordBasin")
    origin = model["origin_cm"]
    actor = unreal.FjordLandscapeAuthoring.import_relief(
        str(path),
        model["samples"],
        unreal.Vector(origin, origin, 0),
        unreal.Vector(model["xy_scale_cm"], model["xy_scale_cm"], model["z_scale"]),
        land_mat,
    )
    tag(actor, "Iron Bastion 16km Continent", "Fjord/Geology and forest")
    sky()
    z_at = scatter(model, decoded, nature)
    plane = ASSETS.load_asset("/Engine/BasicShapes/Plane")
    for label, point, size in (
        ("Tidal fjord", (0, 0, 0), 22000.0),
        ("Glacial tarn", model["lake_cm"], 1100.0),
    ):
        water = mesh_actor(
            plane, label, "Fjord/Water", point, (size, size, 1.0), material=water_mat
        )
        water.static_mesh_component.set_collision_enabled(unreal.CollisionEnabled.NO_COLLISION)
        water.static_mesh_component.set_cast_shadow(False)
    sites = model["sites_cm"]
    infrastructure(
        sites,
        z_at,
        tag,
        sector_roles=model.get("sector_roles", {}),
        routes=model.get("routes", []),
        root_dir=ROOT,
        war_meshes=war_meshes,
    )
    for coastal in ("harbor", "shipyard"):
        if coastal in sites:
            place_quay_crane(sites[coastal], tag)
    for district, at in sites.items():
        marker = spawn(
            unreal.TargetPoint, district + " construction bench", "Fjord/Construction", at
        )
        marker.set_editor_property("tags", [TAG, "Fjord." + district])
        # Populate every strategic sector with real authored glTF industrial complexes
        hx, hy, hz = at
        mesh_actor(
            station,
            f"{district} primary complex",
            "Fjord/Infrastructure",
            (hx - 4300, hy - 2300, hz),
            scale=(1.35, 1.35, 1.35),
            rot=unreal.Rotator(pitch=0, yaw=0, roll=0),
        )
        if frame_mesh is not None:
            mesh_actor(
                frame_mesh,
                f"{district} assembly frame",
                "Fjord/Infrastructure",
                (hx + 4300, hy - 2100, hz),
                scale=(1.25, 1.25, 1.25),
                rot=unreal.Rotator(pitch=0, yaw=180, roll=0),
            )
        if found_mesh is not None:
            mesh_actor(
                found_mesh,
                f"{district} staging deck",
                "Fjord/Infrastructure",
                (hx, hy - 2600, hz),
                scale=(1.2, 1.2, 1.2),
                rot=unreal.Rotator(pitch=0, yaw=0, roll=0),
            )
    # PlayerStart at Command Citadel (summit) looking south-east across the 16 km continent
    sx, sy, sz = sites["summit"]
    fx, fy, fz = sites["foundry"]
    pivot = (sx, sy, sz + 260)
    yaw = math.degrees(math.atan2(fy - sy, fx - sx))
    spawn(
        unreal.PlayerStart,
        "Citadel continent overlook",
        "Fjord/Camera",
        pivot,
        unreal.Rotator(pitch=0, yaw=yaw, roll=0),
    )
    look = unreal.Rotator(pitch=-24, yaw=yaw, roll=0)
    eye = unreal.Vector(*pivot) - unreal.MathLibrary.get_forward_vector(look) * 24000
    unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).set_level_viewport_camera_info(
        eye, look
    )
    finalize_material_usage()
    if not LEVELS.save_current_level():
        raise RuntimeError("Failed to save FjordBasin")
    unreal.log("FJORD_MAP_AUTHORED " + MAP)


if __name__ == "__main__":
    author()
