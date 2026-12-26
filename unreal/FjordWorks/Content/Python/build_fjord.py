"""Produce or rebuild /Game/Fjord/Maps/FjordBasin in the Unreal project.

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

NATURE_SPECIES = (
    "fir_sapling",
    "pine_sapling_small",
    "shrub_02",
    "fern_02",
    "grass_medium_01",
    "rock_face_01",
    "rock_face_02",
    "boulder_01",
    "rock_moss_set_01",
    "dead_tree_trunk",
)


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
    clouds = spawn(unreal.VolumetricCloud, "Nordic clouds", "Fjord/Lighting")
    if clouds is not None:
        comp = clouds.get_component_by_class(unreal.VolumetricCloudComponent)
        if comp is not None:
            comp.set_editor_property("layer_bottom_altitude", 2.4)
            comp.set_editor_property("layer_height", 3.6)
    sun = spawn(unreal.DirectionalLight, "Late winter sun", "Fjord/Lighting")
    light = sun.light_component
    light.set_mobility(unreal.ComponentMobility.MOVABLE)
    light.set_editor_property("atmosphere_sun_light", True)
    fill = spawn(unreal.SkyLight, "Fjord skylight", "Fjord/Lighting").light_component
    fill.set_mobility(unreal.ComponentMobility.MOVABLE)
    fog = spawn(
        unreal.ExponentialHeightFog, "Maritime haze", "Fjord/Lighting", (0, 0, 4200)
    ).component
    fog.set_editor_property("fog_density", 0.0085)
    fog.set_editor_property("fog_height_falloff", 0.15)
    fog.set_editor_property("start_distance", 5500.0)
    fog.set_editor_property("enable_volumetric_fog", False)
    apply_daylight(ACTORS.get_all_level_actors())


def scatter(model, decoded, nature):
    rng = random.Random(127)  # noqa: S311 - fixed alpine ecology seed rebuilds identical clusters.
    side = model["samples"]
    grid = model["xy_scale_cm"]
    origin = model["origin_cm"]
    sites = list(model["sites_cm"].values())
    lx, ly, lz = model["lake_cm"]

    def z_at(x, y):
        col, row = (x - origin) / grid, (y - origin) / grid
        ix, iy = int(col), int(row)
        fx, fy = col - ix, row - iy
        a, b = decoded[iy * side + ix : iy * side + ix + 2]
        c, d = decoded[(iy + 1) * side + ix : (iy + 1) * side + ix + 2]
        h = (1 - fy) * (a + (b - a) * fx) + fy * (c + (d - c) * fx)
        return (h - 32768) * model["z_scale"] / 128

    batches = {key: [] for key in nature}

    def add_instance(kind, x, y, z, desired_cm, yaw, pitch=0.0, roll=0.0, sink_ratio=0.14):
        if kind not in nature:
            return
        bounds = nature[kind].get_bounding_box()
        scale = desired_cm / max(1.0, bounds.max.z - bounds.min.z)
        sink = desired_cm * sink_ratio
        height_scale = scale * rng.uniform(0.90, 1.14)
        transform = unreal.Transform()
        transform.translation = unreal.Vector(x, y, z - bounds.min.z * height_scale - sink)
        transform.rotation = unreal.Rotator(pitch=pitch, yaw=yaw, roll=roll).quaternion()
        transform.scale3d = unreal.Vector(scale, scale, height_scale)
        batches[kind].append(transform)

    # 1. Monumental photogrammetry cliff outcrops embedded into steep mountain ridges & faces
    for _ in range(9500):
        x, y = rng.uniform(-147000, 147000), rng.uniform(-147000, 147000)
        z = z_at(x, y)
        if z < 300 or any(abs(x - px) < 6400 and abs(y - py) < 4200 for px, py, _ in sites):
            continue
        if abs(x - lx) < 7600 and abs(y - ly) < 11000 and z < lz + 400:
            continue
        dx = (z_at(x + grid, y) - z_at(x - grid, y)) / (2 * grid)
        dy = (z_at(x, y + grid) - z_at(x, y - grid)) / (2 * grid)
        grade = math.hypot(dx, dy)
        if grade > 0.42 and rng.random() < 0.28:
            kind = "rock_face_02" if rng.random() < 0.52 else "rock_face_01"
            desired_cm = rng.uniform(950.0, 2900.0) * (0.85 + min(0.55, grade * 0.4))
            yaw = math.degrees(math.atan2(-dy, -dx)) + rng.uniform(-24.0, 24.0)
            add_instance(kind, x, y, z, desired_cm, yaw, pitch=rng.uniform(-8, 8), sink_ratio=0.28)

    # 2. Dense Nordic conifer forests, mossy boulders, alpine tundra shrubs, ferns & grass
    for _ in range(36000):
        x, y = rng.uniform(-147500, 147500), rng.uniform(-147500, 147500)
        z = z_at(x, y)
        if z < 45 or any(abs(x - px) < 5700 and abs(y - py) < 3600 for px, py, _ in sites):
            continue
        if abs(x - lx) < 7400 and abs(y - ly) < 10800 and z < lz + 220:
            continue
        dx = (z_at(x + grid, y) - z_at(x - grid, y)) / (2 * grid)
        dy = (z_at(x, y + grid) - z_at(x, y - grid)) / (2 * grid)
        grade = math.hypot(dx, dy)
        cloud = math.sin(x / 3700 + math.sin(y / 4900)) + 0.7 * math.sin(
            y / 2300 - 0.5 * math.cos(x / 2900)
        )
        # Mature Nordic pine & fir forest belt (up to ~235 m)
        if z < 22000 + cloud * 4600 and grade < 0.88 and cloud > -0.34:
            r = rng.random()
            if r < 0.44:
                kind = "fir_sapling"
                desired_cm = rng.uniform(550.0, 1650.0) * min(
                    1.0, (24000 + cloud * 4600 - z) / 8500 + 0.45
                )
                add_instance(kind, x, y, z, desired_cm, rng.uniform(-180, 180), sink_ratio=0.05)
            elif r < 0.74:
                kind = "pine_sapling_small"
                desired_cm = rng.uniform(620.0, 1850.0) * min(
                    1.0, (24000 + cloud * 4600 - z) / 8500 + 0.45
                )
                add_instance(kind, x, y, z, desired_cm, rng.uniform(-180, 180), sink_ratio=0.05)
            elif r < 0.84 and grade < 0.65:
                add_instance("shrub_02", x, y, z, rng.uniform(140.0, 340.0), rng.uniform(-180, 180), sink_ratio=0.08)
            elif r < 0.91 and z < 16500 and grade < 0.58:
                add_instance("fern_02", x, y, z, rng.uniform(80.0, 190.0), rng.uniform(-180, 180), sink_ratio=0.06)
            elif r < 0.96 and z < 18500 and grade < 0.55:
                add_instance("grass_medium_01", x, y, z, rng.uniform(65.0, 155.0), rng.uniform(-180, 180), sink_ratio=0.05)
            elif z < 16000 and grade < 0.45 and rng.random() < 0.25:
                add_instance("dead_tree_trunk", x, y, z, rng.uniform(90.0, 210.0), rng.uniform(-180, 180), sink_ratio=0.14)
        # Alpine treeline tundra shrubs & mossy scree (200 m .. 295 m)
        elif z < 29500 and grade < 0.72 and rng.random() < 0.14:
            if rng.random() < 0.55:
                add_instance("shrub_02", x, y, z, rng.uniform(110.0, 260.0), rng.uniform(-180, 180), sink_ratio=0.10)
            else:
                add_instance("rock_moss_set_01", x, y, z, rng.uniform(130.0, 420.0), rng.uniform(-180, 180), sink_ratio=0.18)
        # Shoreline & high-altitude alpine boulders / talus
        elif rng.random() < 0.16:
            kind = "rock_moss_set_01" if (z < 19000 and rng.random() < 0.5) else "boulder_01"
            desired_cm = rng.uniform(120.0, 560.0)
            add_instance(kind, x, y, z, desired_cm, rng.uniform(-180, 180), sink_ratio=0.20)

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
    for name in ("SM_FjordTransfer", "SM_FjordFrame", "SM_FjordFoundations", "SM_FjordCarrier"):
        mesh = new_mesh(
            ROOT / "SourceArt" / "Station" / (name + ".gltf"), "/Game/Fjord/Industry", name
        )
        if name == "SM_FjordTransfer":
            station = mesh
    nature = {}
    for key in NATURE_SPECIES:
        gltf_path = TERRAIN / "Scans" / key / ("SM_" + key + ".gltf")
        if gltf_path.is_file():
            nature[key] = new_mesh(gltf_path, "/Game/Fjord/Nature", "SM_" + key)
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
    tag(actor, "Lofoten watershed", "Fjord/Geology and forest")
    sky()
    z_at = scatter(model, decoded, nature)
    plane = ASSETS.load_asset("/Engine/BasicShapes/Plane")
    for label, point, size in (
        ("Tidal fjord", (0, 0, 0), 5400.0),
        ("Glacial tarn", model["lake_cm"], 230.0),
    ):
        water = mesh_actor(
            plane, label, "Fjord/Water", point, (size, size, 1.0), material=water_mat
        )
        water.static_mesh_component.set_collision_enabled(unreal.CollisionEnabled.NO_COLLISION)
        water.static_mesh_component.set_cast_shadow(False)
    sites = model["sites_cm"]
    infrastructure(sites, z_at, tag)
    place_quay_crane(sites["Harbor"], tag)
    for district, at in sites.items():
        marker = spawn(
            unreal.TargetPoint, district + " construction bench", "Fjord/Construction", at
        )
        marker.set_editor_property("tags", [TAG, "Fjord." + district])
    x, y, z = sites["Summit"]
    vx, vy, vz = sites["Valley"]
    mesh_actor(
        station,
        "Valley receiving terminal",
        "Fjord/Infrastructure",
        (vx - 3500, vy + 1700, vz),
        rot=unreal.Rotator(pitch=0, yaw=-74, roll=0),
    )
    mesh_actor(
        station,
        "Summit transfer terminal",
        "Fjord/Infrastructure",
        (x - 3400, y + 1300, z),
        rot=unreal.Rotator(pitch=0, yaw=106, roll=0),
    )
    pivot = (x - 1100, y + 400, z + 180)
    yaw = math.degrees(math.atan2(vy - y, vx - x))
    spawn(
        unreal.PlayerStart,
        "Summit overlook",
        "Fjord/Camera",
        pivot,
        unreal.Rotator(pitch=0, yaw=yaw, roll=0),
    )
    look = unreal.Rotator(pitch=-38, yaw=yaw, roll=0)
    eye = unreal.Vector(*pivot) - unreal.MathLibrary.get_forward_vector(look) * 11000
    unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).set_level_viewport_camera_info(
        eye, look
    )
    finalize_material_usage()
    if not LEVELS.save_current_level():
        raise RuntimeError("Failed to save FjordBasin")
    unreal.log("FJORD_MAP_AUTHORED " + MAP)


if __name__ == "__main__":
    author()
