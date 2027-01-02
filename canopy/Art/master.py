"""Assemble the complete editable Canopy studio from this project's native meshes.

blender -b --factory-startup --python Art/master.py -- --out <directory> --save --preview

The saved camera is the 4K overview. --preview renders one 1440 x 810 proof.
Set --variant redwood|circuit|harbor|mesa to choose a site. Each build targets
its own output directory. Use --render --camera hero map grove to render a
sequence from one assembly. The four saved masters open on the overview.
A build without a render flag needs no GPU. Cycles selects a local GPU by default.
"""

from __future__ import annotations

import argparse
import gc
import importlib
import json
import sys
import time
from datetime import UTC, datetime
from math import atan2, pi, radians
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
BEGIN = time.perf_counter()
IDENTITY = Matrix.Identity(4)


def event(label, **values):
    print(
        "CANOPY",
        json.dumps(
            {
                "event": label,
                "utc": datetime.now(UTC).isoformat(timespec="seconds"),
                "elapsed_s": round(time.perf_counter() - BEGIN, 2),
                **values,
            }
        ),
        flush=True,
    )


def folder(name, parent=None):
    collection = bpy.data.collections.new(name)
    (parent if parent is not None else bpy.context.scene.collection).children.link(
        collection
    )
    return collection


def marker(name, collection, position=(0, 0, 0), yaw=0.0):
    obj = bpy.data.objects.new(name, None)
    collection.objects.link(obj)
    obj.empty_display_size = 0.1
    obj.location = position
    obj.rotation_euler.z = yaw
    return obj


def anchor(name):
    obj = bpy.data.objects.get(name)
    if obj is None or obj.type != "EMPTY":
        raise RuntimeError(f"Missing studio anchor {name}")
    return obj


def attach(child, parent, local):
    child.parent = parent
    child.matrix_parent_inverse = IDENTITY
    child.matrix_basis = local


def build_layer(name, label):
    """Keep authored collections intact beneath a single named department."""
    scene = bpy.context.scene
    bpy.context.view_layer.active_layer_collection = (
        bpy.context.view_layer.layer_collection
    )
    before = {item.as_pointer() for item in scene.collection.children}
    loose = {item.as_pointer() for item in scene.collection.objects}
    event("build", layer=name)
    # Apex creates geometry during import as well as in build(). It must
    # run first, before any other root collections are present.
    module = importlib.import_module(name)
    result = module.build()
    children = [
        group for group in scene.collection.children if group.as_pointer() not in before
    ]
    objects = [obj for obj in scene.collection.objects if obj.as_pointer() not in loose]
    layer = folder(label)
    for group in children:
        layer.children.link(group)
        scene.collection.children.unlink(group)
    for obj in objects:
        layer.objects.link(obj)
        scene.collection.objects.unlink(obj)
    bpy.context.view_layer.update()
    gc.collect()
    event("assembled", layer=name, objects=len(layer.all_objects))
    return layer, result


def forest_at_anchors(layer):

    (tree,) = [obj for obj in layer.objects if obj.type == "MESH"]
    sites = sorted(
        (obj for obj in bpy.context.scene.objects if obj.name.startswith("Tree_")),
        key=lambda obj: obj.name,
    )
    if not sites:
        raise RuntimeError("The redwood site did not yield any forest anchors")
    for index, site in enumerate(sites):
        instance = tree if index == 0 else tree.copy()
        if index:
            layer.objects.link(instance)
        instance.name = f"Coast redwood | {index:03}"
        attach(instance, site, IDENTITY)
    return len(sites)


def branch_detail(stage):
    """Share each detailed prototype across a ring of surveyed roots."""
    import cedars

    lookup = {
        cedars.name(tier, variant): (tier, variant)
        for tier in range(4)
        for variant in range(8)
    }
    colors = cedars.palette()
    meshes = {}
    near_count = middle_count = 0
    for tree in stage.all_objects:
        if tree.type != "MESH" or tree.data.name not in lookup:
            continue
        location = tree.matrix_world.translation
        distance = location.xy.length
        if distance > 525:
            continue
        tier, variant = lookup[tree.data.name]
        near = distance < 225
        key = (tier, variant, near)
        if key not in meshes:
            data = cedars.mesh(tier, variant, near, colors)
            data.name = cedars.name(tier, variant) + (
                " | Near" if near else " | Hillside"
            )
            meshes[key] = data
        tree.data = meshes[key]
        near_count += int(near)
        middle_count += int(not near)
    if not near_count or not middle_count:
        raise RuntimeError("The detailed cedar prototypes were not placed")
    event("linked_crowns", near=near_count, middle=middle_count, unique=len(meshes))
    return near_count, middle_count


def trail_detail(stage):
    """Keep the original root transforms and link each close mesh only once."""
    import trail

    lookup = trail.generators()
    colors = trail.palette()
    meshes = {}
    count = 0
    for obj in stage.all_objects:
        if obj.type != "MESH" or obj.data.name not in lookup:
            continue
        key = obj.data.name
        if key not in meshes:
            meshes[key] = trail.mesh(key + " | Trail", lookup[key], colors)
        obj.data = meshes[key]
        count += 1
    if set(meshes) != set(lookup):
        raise RuntimeError("Missing linked woodland families")
    event("linked_trail", planted=count, unique=len(meshes))
    return count


def place_tug(layer):
    pivot = anchor("Van_066")
    body = [
        ob
        for ob in layer.all_objects
        if ob.parent is None and not ob.name.startswith("Van_")
    ]
    for obj in body:
        attach(obj, pivot, obj.matrix_world.copy())


def inspection(layer):
    """Three stages in the cells and three studies on the output plinths."""
    components = sorted(
        (obj for obj in layer.all_objects if obj.type == "MESH"),
        key=lambda obj: obj.name,
    )
    bounds = [obj.matrix_world @ Vector(v) for obj in components for v in obj.bound_box]
    low = Vector([min(p[i] for p in bounds) for i in range(3)])
    high = Vector([max(p[i] for p in bounds) for i in range(3)])
    center = (low + high) * 0.5
    center.z = low.z
    placements = {obj: obj.matrix_world.copy() for obj in components}
    cells = folder("02b | Additive studies")
    resin = bpy.data.materials.new("Cell | Ceramic proof")
    resin.use_nodes = True
    resin.diffuse_color = (0.735, 0.668, 0.514, 1)
    shader = resin.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = resin.diffuse_color
    shader.inputs["Roughness"].default_value = 0.51
    filament = resin.copy()
    filament.name = "Cell | Amber forming lattice"
    filament.diffuse_color = (1, 0.355, 0.048, 1)
    hot = filament.node_tree.nodes.get("Principled BSDF").inputs
    hot["Base Color"].default_value = filament.diffuse_color
    hot["Emission Color"].default_value = filament.diffuse_color
    hot["Emission Strength"].default_value = 1.85
    hot["Metallic"].default_value = 0.42

    def layout(group, parent, label, stage):
        model = marker(label, group)
        scale = min(
            parent["cp_width"] * 0.965 / (high.y - low.y),
            parent["cp_height"] * 0.96 / (high.x - low.x),
        )
        matrix = Matrix.Translation((0, 0, 0.002)) @ Matrix.Rotation(-pi * 0.5, 4, "Z")
        matrix = matrix @ Matrix.Scale(scale, 4) @ Matrix.Translation(-center)
        attach(model, parent, matrix)
        for obj in components:
            if stage == 0 and not obj.name.startswith(("Rim ", "01", "06", "07")):
                continue
            if stage == 1 and not obj.name.startswith(("Rim ", "01", "04", "06", "07")):
                continue
            if stage == 2 and obj.name.startswith("05"):
                continue
            part = obj if stage == 4 else obj.copy()
            if stage != 4:
                group.objects.link(part)
                part.name = label + " | " + obj.name
                if stage < 2 and obj.name.startswith("01"):
                    # Preserve the linked shell. Build the triangulated resin
                    # lattice as editable modifiers on just the first two copies.
                    sparse = part.modifiers.new("Shell contours", "DECIMATE")
                    sparse.ratio = 0.055 if not stage else 0.135
                    sparse.use_collapse_triangulate = True
                    web = part.modifiers.new("Scaffold", "WIREFRAME")
                    web.thickness = 0.011 if not stage else 0.014
                    web.use_even_offset = False
                    web.use_boundary = True
                    for slot in part.material_slots:
                        slot.link = "OBJECT"
                        slot.material = filament
                if stage == 2 and not obj.name.startswith(("Rim ", "06", "07")):
                    for slot in part.material_slots:
                        slot.link = "OBJECT"
                        slot.material = resin
            attach(part, model, placements[obj])

    for index, label in enumerate(("Axle study", "Floor assembly", "Clay buck")):
        layout(folder(label, cells), anchor(f"PrintBed_{index:02}"), label, index)
    for index, label in enumerate(("Full prototype", "Ceramic study", "Shell lattice")):
        layout(folder(label, cells), anchor(f"Output_{index:02}"), label, 3 - index)
    layout(layer, anchor("HeroModel"), "Apex | Inspection", 4)


def staff(template_layer, template_root, variant="redwood", review_layer=None):
    """Give each linked worker an independent, editable hierarchy and pose."""
    import robots

    templates = [template_root, *template_root.children_recursive]
    badges = sorted(obj["cp_head"] for obj in templates if "cp_head" in obj)
    layer = folder("08 | Studio crew")
    floor = folder("At the benches", layer)
    lab = folder("Fabrication", layer)
    crossing = folder("Walkway", layer)
    counter = 0

    def place(target, parent, mode, index, finish=None):
        nonlocal counter
        badge = badges[(5 * index + index // 7 + 4) % len(badges)]
        if finish:
            badge = next(
                obj.parent["cp_head"]
                for obj in templates
                if obj.type == "MESH"
                and obj.parent
                and "cp_head" in obj.parent
                and any(finish in mat.name for mat in obj.data.materials)
            )
        label = f"{index + 1:02} | {mode}"
        group = folder(label, target)
        source = [
            obj
            for obj in templates
            if obj.get("cp_head", badge) == badge
            and (obj.parent is None or obj.parent.get("cp_head", badge) == badge)
        ]
        copies = {}
        for original in source:
            obj = original.copy()
            obj.name = (
                label + " | " + ("Insignia" if "cp_head" in original else original.name)
            )
            group.objects.link(obj)
            copies[original] = obj
        for original, obj in copies.items():
            attach(
                obj,
                copies[original.parent] if original.parent else parent,
                original.matrix_basis.copy(),
            )
        hips = copies[template_root]
        robots.pose(hips, mode, 3.517 + index * 0.483, (index * 17) % 31, badge)
        hips["studio_pose"] = mode
        counter += 1

    seats = sorted(
        (obj for obj in bpy.context.scene.objects if obj.name.startswith("Seat_")),
        key=lambda obj: obj.name,
    )
    if len(seats) != 38:
        raise RuntimeError(f"Expected 38 seats, found {len(seats)}")
    modes = ("Type", "Review", "Type", "Glance", "Wait", "Type", "Review")
    for index, seat in enumerate(seats):
        place(floor, seat, modes[index % len(modes)], index)
    for name, mode in (
        ("Maker", "Tool"),
        ("Inspector", "Inspect"),
        ("Printer", "Print"),
    ):
        place(
            lab,
            anchor(name),
            mode,
            counter,
            "Burnt tangerine" if name == "Inspector" else None,
        )
    witness = anchor("Witness")
    place(lab, witness, "Tool", counter, "Lilac glass enamel")
    place(lab, anchor("ProofWest"), "Match", counter, "Cobalt glaze")
    place(lab, anchor("ProofEast"), "Compare", counter, "Lilac glass enamel")
    if review_layer is not None:
        guests = folder("Presentation | Visitors", review_layer)
        for seat in ("ViewGuest_00", "ViewGuest_01"):
            if seat in bpy.data.objects:
                place(guests, anchor(seat), "Stand", counter)
    route = (
        ("A", 19, 1),
        ("A", 32, -1),
        ("A", 43, 1),
        ("A", 54, -1),
        ("B", 6, 1),
    )
    if variant == "harbor":
        route = (("A", 37, 1), ("A", 42, -1), ("A", 48, 1), ("A", 56, -1), ("B", 6, 1))
    for branch, position, sign in route:

        def point(offset, branch=branch, position=position):
            return anchor(f"Walk{branch}_{position + offset:02}").location.copy()

        forward = (point(1) - point(-1)) * sign
        base = marker(
            f"Walk {branch} | {position:02}",
            crossing,
            point(0),
            atan2(forward.x, -forward.y),
        )
        place(crossing, base, "Walk", counter)
    # The complete rest rig stays available to artists, never in the render.
    template_layer.hide_render = True
    template_layer.hide_viewport = True
    return counter


def photograph(scene, variant="redwood"):
    from master_sites import DISTRICTS, additional_cameras, practical_lights

    site = DISTRICTS[variant]
    group = folder("09 | Photography")
    world = bpy.data.worlds.new("Afternoon | " + site.title)
    world.use_nodes = True
    scene.world = world
    tree = world.node_tree
    sky = tree.nodes.new("ShaderNodeTexSky")
    sky.name = "Clear sky | west light"
    sky.location = (-520, 200)
    sky.sky_type = "MULTIPLE_SCATTERING"
    sky.sun_disc = False
    sky.sun_elevation = radians(site.sky[0])
    sky.sun_rotation = radians(site.sky[1])
    sky.altitude = 75
    sky.air_density = 1.0
    background = tree.nodes.get("Background")
    background.inputs["Strength"].default_value = site.sky[2]
    warmth = tree.nodes.new("ShaderNodeMixRGB")
    warmth.name = "Amber bounce | cedar terrace"
    warmth.blend_type = "MULTIPLY"
    warmth.location = (-290, 200)
    warmth.inputs[0].default_value = 1.0
    warmth.inputs[2].default_value = site.sky[3]
    tree.links.new(sky.outputs["Color"], warmth.inputs[1])
    tree.links.new(warmth.outputs[0], background.inputs["Color"])

    def lamp(name, kind, energy, color, origin, aim, size, height):
        data = bpy.data.lights.new(name, kind)
        data.energy, data.color = energy, color
        if kind == "SUN":
            data.angle = radians(size)
        else:
            data.shape, data.size, data.size_y = "RECTANGLE", size, height
        obj = bpy.data.objects.new(name, data)
        group.objects.link(obj)
        obj.location = origin
        obj.rotation_euler = (
            (Vector(aim) - Vector(origin)).to_track_quat("-Z", "Y").to_euler()
        )
        return obj

    lamp(
        "Sun | amber through glass",
        "SUN",
        site.sun[0],
        site.sun[1],
        site.sun[2],
        (0, 0, 0),
        site.sun[3],
        0,
    )
    # Large reflected sources keep the faces readable underneath the cut eaves.
    for i, x in enumerate((-25, 0, 25)):
        lamp(
            f"Stacks | {i + 1}",
            "AREA",
            475,
            (1.0, 0.62, 0.298),
            (x, 15.2, 8.5),
            (x, 18, 1.3),
            9,
            3.4,
        )
    for i, x in enumerate((-14, 14)):
        lamp(
            f"Work light | {i + 1}",
            "AREA",
            327,
            (1.0, 0.84, 0.665),
            (x, -17.4, 6.3),
            (x, -18.7, 1.2),
            7.8,
            2.4,
        )

    # Match the actual opal diffusers, gallery rail and work-cell strips.
    for mat in bpy.data.materials:
        if mat.name in {
            "Pavilion | Pearl",
            "Pavilion | Chalk",
            "Pavilion | Shell",
            "Pavilion | Promenade",
        }:
            polish = mat.node_tree.nodes.get("Principled BSDF").inputs
            polish["Coat Weight"].default_value = 0.29
            polish["Coat Roughness"].default_value = 0.185
        if mat.get("cp_kind") != "glow" or not mat.get("cp_glow", 0):
            continue
        surface = mat.node_tree.nodes.get("Principled BSDF")
        r, g, b, _ = mat.diffuse_color
        if surface and r > 0.80 and r > g > b:
            surface.inputs["Emission Strength"].default_value = mat["cp_glow"] * 2.7
            surface.inputs["Emission Color"].default_value = (1.0, 0.492, 0.146, 1.0)
    for i, x in enumerate((-24, -19, -14, -9)):
        lamp(
            f"Cell | Rail {i + 1}",
            "AREA",
            44,
            (1.0, 0.65, 0.367),
            (x, -15.55, 3.013),
            (x, -14.8, 0.82),
            3.39,
            0.064,
        )
    for i, x in enumerate((9.5, 13, 16.5)):
        lamp(
            f"Gallery | Wash {i + 1}",
            "AREA",
            32,
            (1.0, 0.63, 0.29),
            (x, -14.44, 3.12),
            (x, -13.68, 1.9),
            2.57,
            0.089,
        )
    for i in range(0 if variant == "harbor" else 10):
        x = -6.972 + 1.55 * i
        lamp(
            f"Library | Reading rail {i + 1}",
            "AREA",
            10.5,
            (1, 0.50, 0.19),
            (x, 19.55, 3.959),
            (x, 20.17, 2.1),
            0.72,
            0.043,
        )
    for i, (x, y, z) in enumerate(
        ()
        if variant == "harbor"
        else (
            (4.62, -7.42, 3.25),
            (9.17, -7.42, 3.25),
            (13.48, -7.42, 3.25),
            (-26.5, 18.55, 3.58),
            (-21.26, 18.55, 3.58),
        )
    ):
        lamp(
            f"Studio | Lantern {i + 1}",
            "AREA",
            102,
            (1, 0.436, 0.137),
            (x, y, z),
            (x, y - 0.15, 0),
            1.28,
            1.18,
        )
    lamp(
        "Apex | Inspection strip",
        "AREA",
        89,
        (1, 0.86, 0.735),
        (-12.36, -18.31, 3.6),
        (-13.4, -19.46, 1.18),
        3.27,
        0.155,
    )
    lamp(
        "Apex | Front silk",
        "AREA",
        62,
        (1.0, 0.86, 0.72),
        (-16.45, -21.45, 3.8),
        (-13.95, -19.46, 1.3),
        2.6,
        0.83,
    )

    practical_lights(variant, lamp)

    def camera(name, position, target, lens):
        data = bpy.data.cameras.new(name)
        data.lens = lens
        data.sensor_width = 36.0
        data.sensor_fit = "HORIZONTAL"
        data.clip_start, data.clip_end = 0.05, 5000.0
        data.passepartout_alpha = 1.0
        obj = bpy.data.objects.new(name, data)
        group.objects.link(obj)
        obj.location = position
        obj.rotation_euler = (
            (Vector(target) - Vector(position)).to_track_quat("-Z", "Y").to_euler()
        )
        data.dof.focus_distance = (Vector(target) - Vector(position)).length
        return obj

    overview = camera("01 | Canopy • " + site.title, *site.hero)
    car = camera(
        "02 | Apex • Table",
        (-17.38, -20.783, 1.825),
        (-14.56, -18.24, 1.398),
        22.71,
    )
    car.data.dof.use_dof = True
    car.data.dof.aperture_fstop = 9.0
    car.data.dof.aperture_blades = 9
    proofing = camera(
        "06 | Ink • Proofing", (8.77, -20.71, 2.48), (11.60, -17.34, 0.40), 21.6811
    )
    plotter = camera(
        "07 | Print • Platen", (18.60, -20.65, 2.14), (21.89, -17.32, 0.736), 21.22487
    )
    scene.camera = overview
    return {
        "hero": overview,
        "car": car,
        "proofing": proofing,
        "plotter": plotter,
        **additional_cameras(variant, camera),
    }


def configure(scene, preview=False):
    from master_sites import DISTRICTS

    settings = scene.render
    settings.engine = "CYCLES"
    settings.resolution_x, settings.resolution_y = (
        (1440, 810) if preview else (3840, 2160)
    )
    settings.resolution_percentage = 100
    settings.image_settings.file_format = "PNG"
    settings.image_settings.color_mode = "RGB"
    settings.image_settings.color_depth = "8" if preview else "16"
    settings.image_settings.compression = 23
    settings.film_transparent = False
    settings.use_persistent_data = False
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = DISTRICTS[
        scene.get("canopy_variant", "redwood")
    ].exposure
    cycles = scene.cycles
    cycles.device = "GPU"
    cycles.samples = 48 if preview else 160
    cycles.seed = 412
    cycles.use_adaptive_sampling = True
    cycles.adaptive_threshold = 0.032 if preview else 0.011
    cycles.adaptive_min_samples = 12 if preview else 28
    cycles.use_denoising = True
    cycles.denoiser = "OPENIMAGEDENOISE"
    cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    cycles.max_bounces = 8
    cycles.diffuse_bounces = 3
    cycles.glossy_bounces = 3
    cycles.transmission_bounces = 4
    cycles.transparent_max_bounces = 14
    cycles.caustics_reflective = False
    cycles.caustics_refractive = False
    cycles.sample_clamp_indirect = 4.0
    cycles.use_light_tree = True
    cycles.use_auto_tile = False


def workspace(scene):
    # A self-contained, image-free master. Opening in material-coloured solid
    # view keeps the camera composition available without starting a GPU render.
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                space.overlay.show_overlays = False
                space.shading.type = "SOLID"
                space.shading.light = "STUDIO"
                space.shading.color_type = "MATERIAL"
                space.clip_end = 1500
                space.region_3d.view_perspective = "CAMERA"
                space.region_3d.view_camera_zoom = 7.5
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = scene.camera


def assemble(variant="redwood"):
    from master_sites import DISTRICTS, cast_archive, pose_transit

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = False
    scene = bpy.context.scene
    scene.name = "Canopy | " + DISTRICTS[variant].title
    scene["canopy_variant"] = variant
    event("start", blender=bpy.app.version_string, variant=variant)
    apex, _ = build_layer("apex", "01 | Apex • Hero assembly")
    build_layer("stations", "02 | Work islands and fabrication")
    build_layer("instruments", "02d | Metrology")
    books, _ = build_layer("archive", "02e | Archive • Reference bindings")
    book_count = cast_archive(books)
    review_layer = None
    if (HERE / "review.py").is_file():
        review_layer, _ = build_layer("review", "02f | Presentation studio")
    if variant == "harbor":
        build_layer("loft", "03 | Engine hall and valley oak")
    else:
        build_layer("campus", "03 | Timber pavilion")
        build_layer("garden", "04 | Indoor gardens")
    stage, _ = build_layer(variant, "05 | " + DISTRICTS[variant].title)
    if variant == "redwood":
        near, middle = branch_detail(stage)
        scene["canopy_near_cedars"] = near
        scene["canopy_middle_cedars"] = middle
        scene["canopy_trail_plants"] = trail_detail(stage)
    if variant in ("circuit", "mesa"):
        build_layer(
            "pitlane" if variant == "circuit" else "sandstone", "05b | Site exhibition"
        )
    # The port and desert place their own botanical meshes directly. The
    # coastal sites instead provide roots for the linked forest prototype.
    tree_count = sum(
        obj.type == "MESH"
        and obj.data.name.startswith(
            ("Estuary | Bay tree ", "Estuary | Riverside plane tree", "Joshua ")
        )
        for obj in stage.all_objects
    )
    if any(obj.name.startswith("Tree_") for obj in stage.all_objects):
        trees, _ = build_layer("forest", "06 | Redwood grove")
        tree_count += forest_at_anchors(trees)
    pose_transit(variant, apex, stage)
    tug, _ = build_layer("tug", "07 | Delivery vehicle")
    place_tug(tug)
    airfield, _ = build_layer("kestrel", "07b | Kestrel 06")
    for obj in airfield.all_objects:
        if obj.parent is None:
            obj.location += Vector((-20.2, 24.7, 18.5))
        elif obj.get("cp_move", "").startswith("Jet"):
            obj.rotation_euler.y = pi / 2
        elif obj.get("cp_move") == "Ramp":
            obj.hide_render = True
            obj.hide_set(True)
    inspection(apex)
    rig, hips = build_layer("robots", "99 | Rig library • rest pose")
    crew_count = staff(rig, hips, variant, review_layer)
    bpy.context.view_layer.update()
    import master_relief

    reliefs = master_relief.build(folder("02c | Screens and cut paper"), review_layer)
    cameras = photograph(scene, variant)
    configure(scene)
    workspace(scene)
    bpy.context.view_layer.update()
    assert not bpy.data.libraries, "The master must not depend on other .blend files"
    assert not any(i.source == "FILE" and i.filepath for i in bpy.data.images), (
        "Unexpected file texture"
    )
    # Joining the car's individual parts leaves temporary data blocks in
    # memory. Count only the editable meshes and finishes in the saved scene.
    meshes = {obj.data for obj in scene.objects if obj.type == "MESH"}
    materials = {
        slot.material
        for obj in scene.objects
        if obj.type == "MESH"
        for slot in obj.material_slots
        if slot.material is not None
    }
    stats = {
        "trees": tree_count,
        "crew": crew_count,
        "reliefs": reliefs,
        "sample_books": book_count,
        "objects": len(scene.objects),
        "meshes": len(meshes),
        "vertices": sum(len(mesh.vertices) for mesh in meshes),
        "polygons": sum(len(mesh.polygons) for mesh in meshes),
        "materials": len(materials),
    }
    for key, value in stats.items():
        scene["canopy_" + key] = value
    event("assembled_master", **stats)
    return scene, cameras


def run(argv):
    from master_sites import DISTRICTS
    from render_device import BACKENDS, configure_device

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", choices=("AUTO", *BACKENDS, "CPU"), default="AUTO")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--save", action="store_true", help="Save the editable 4K-ready master"
    )
    size = parser.add_mutually_exclusive_group()
    size.add_argument(
        "--preview", action="store_true", help="Render one 1440 x 810 proof"
    )
    size.add_argument(
        "--render",
        action="store_true",
        help="Render the selected camera at 3840 x 2160",
    )
    parser.add_argument("--variant", choices=tuple(DISTRICTS), default="redwood")
    parser.add_argument(
        "--camera",
        nargs="+",
        choices=(
            "hero",
            "car",
            "vista",
            "archive",
            "review",
            "proofing",
            "plotter",
            "map",
            "grove",
            "street",
            "trio",
            "bay0",
            "output",
        ),
        default=["hero"],
    )
    args = parser.parse_args(argv)
    out = args.out.absolute()
    out.mkdir(parents=True, exist_ok=True)
    scene, cameras = assemble(args.variant)
    missing = set(args.camera).difference(cameras)
    if missing:
        raise RuntimeError(f"Missing cameras {sorted(missing)}")
    if len(set(args.camera)) != len(args.camera):
        raise RuntimeError("A camera appears twice in the sequence")
    if args.save:
        target = out / "Canopy.blend"
        if target.exists():
            raise FileExistsError(target)
        scene.render.filepath = "//Canopy.png"
        event("saving", path=str(target))
        result = bpy.ops.wm.save_as_mainfile(
            filepath=str(target), compress=True, check_existing=False
        )
        if "FINISHED" not in result or not target.is_file():
            raise RuntimeError("The studio master was not written")
        event("saved", path=str(target), bytes=target.stat().st_size)
    if not args.preview and not args.render:
        return
    configure(scene, args.preview)
    backend = configure_device([scene], args.device)
    # Keep Cycles' acceleration structures for the remaining perspectives.
    # This option belongs to the render session, not the saved .blend.
    scene.render.use_persistent_data = len(args.camera) > 1
    for key in args.camera:
        scene.camera = cameras[key]
        suffix = "-" + key if key != "hero" else ""
        photo = out / (
            "Canopy" + suffix + ("-preview" if args.preview else "") + ".png"
        )
        if photo.exists():
            raise FileExistsError(photo)
        scene.render.filepath = str(photo)
        event(
            "render_start",
            engine=scene.render.engine,
            device=backend,
            camera=key,
            resolution=[scene.render.resolution_x, scene.render.resolution_y],
            samples=scene.cycles.samples,
            path=str(photo),
        )
        now = time.perf_counter()
        result = bpy.ops.render.render(write_still=True)
        if "FINISHED" not in result or not photo.is_file():
            raise RuntimeError("The studio image was not written")
        event(
            "render_end",
            camera=key,
            duration_s=round(time.perf_counter() - now, 2),
            bytes=photo.stat().st_size,
        )


if __name__ == "__main__":
    run(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])
