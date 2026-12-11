"""Place real Blender-authored multi-material PBR war-industry assets across 16x16 km."""

import math
from pathlib import Path

import unreal
from fjord_materials import ASSETS, import_content


def _load_station_tex(tex_dir, filename, dest_name, srgb=True):
    pkg = "/Game/Fjord/Textures/" + dest_name
    if ASSETS.does_asset_exist(pkg):
        tex = ASSETS.load_asset(pkg)
        if isinstance(tex, unreal.Texture2D):
            return tex
    imported = [
        a for a in import_content(tex_dir / filename, "/Game/Fjord/Textures", dest_name)
        if isinstance(a, unreal.Texture2D)
    ]
    if not imported:
        return None
    tex = imported[0]
    tex.set_editor_property("srgb", srgb)
    ASSETS.save_loaded_asset(tex, only_if_is_dirty=False)
    return tex


def finish_pbr(name, rgb, roughness, metallic, tex_dir=None, tex_prefix=None, tile=4.0):
    lib = unreal.EditorAssetLibrary
    path = "/Game/Fjord/Materials/" + name
    material = (
        lib.load_asset(path)
        if lib.does_asset_exist(path)
        else unreal.AssetToolsHelpers.get_asset_tools().create_asset(
            name, "/Game/Fjord/Materials", unreal.Material, unreal.MaterialFactoryNew()
        )
    )
    edit = unreal.MaterialEditingLibrary
    edit.delete_all_material_expressions(material)

    diff_tex = nor_tex = arm_tex = None
    if tex_dir is not None and tex_prefix is not None:
        diff_tex = _load_station_tex(tex_dir, f"{tex_prefix}-Diffuse.jpg", f"T_{tex_prefix}_Diff", True)
        nor_tex = _load_station_tex(tex_dir, f"{tex_prefix}-nor_gl.jpg", f"T_{tex_prefix}_Nor", False)
        arm_tex = _load_station_tex(tex_dir, f"{tex_prefix}-arm.jpg", f"T_{tex_prefix}_ARM", False)

    if diff_tex is not None:
        uv = edit.create_material_expression(material, unreal.MaterialExpressionTextureCoordinate)
        uv.set_editor_property("u_tiling", tile)
        uv.set_editor_property("v_tiling", tile)
        diff = edit.create_material_expression(material, unreal.MaterialExpressionTextureSample)
        diff.set_editor_property("texture", diff_tex)
        edit.connect_material_expressions(uv, "", diff, "UVs")
        tint = edit.create_material_expression(material, unreal.MaterialExpressionConstant3Vector)
        tint.set_editor_property("constant", unreal.LinearColor(*rgb, 1))
        mul = edit.create_material_expression(material, unreal.MaterialExpressionMultiply)
        edit.connect_material_expressions(diff, "", mul, "A")
        edit.connect_material_expressions(tint, "", mul, "B")
        edit.connect_material_property(mul, "", unreal.MaterialProperty.MP_BASE_COLOR)
        if nor_tex is not None:
            nor = edit.create_material_expression(material, unreal.MaterialExpressionTextureSample)
            nor.set_editor_property("texture", nor_tex)
            nor.set_editor_property("sampler_type", unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR)
            edit.connect_material_expressions(uv, "", nor, "UVs")
            edit.connect_material_property(nor, "", unreal.MaterialProperty.MP_NORMAL)
        if arm_tex is not None:
            arm = edit.create_material_expression(material, unreal.MaterialExpressionTextureSample)
            arm.set_editor_property("texture", arm_tex)
            arm.set_editor_property("sampler_type", unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR)
            edit.connect_material_expressions(uv, "", arm, "UVs")
            edit.connect_material_property(arm, "G", unreal.MaterialProperty.MP_ROUGHNESS)
            edit.connect_material_property(arm, "B", unreal.MaterialProperty.MP_METALLIC)
    else:
        tint = edit.create_material_expression(material, unreal.MaterialExpressionConstant3Vector)
        tint.set_editor_property("constant", unreal.LinearColor(*rgb, 1))
        edit.connect_material_property(tint, "", unreal.MaterialProperty.MP_BASE_COLOR)
        for value, prop in ((roughness, unreal.MaterialProperty.MP_ROUGHNESS), (metallic, unreal.MaterialProperty.MP_METALLIC)):
            expr = edit.create_material_expression(material, unreal.MaterialExpressionConstant)
            expr.set_editor_property("r", value)
            edit.connect_material_property(expr, "", prop)

    edit.recompile_material(material)
    lib.save_loaded_asset(material)
    return material


def infrastructure(sites, height, tag, sector_roles=None, routes=None, root_dir=None, war_meshes=None):
    sector_roles = sector_roles or {}
    routes = routes or []
    war_meshes = war_meshes or {}
    tex_dir = (Path(root_dir) / "SourceArt" / "Station" / "Textures") if root_dir else None

    # HISM batches for our real Blender 5.0 PBR glTF meshes
    mesh_batches = {key: [] for key in war_meshes}
    # Minimal utility batches for flat concrete ground aprons, pier decks & overhead cables
    util_batches = {"Concrete": [], "Girder": [], "Wire": [], "Stripe": []}

    def add_war(key, at, yaw=0.0, scale=1.0):
        if key not in mesh_batches:
            return
        mesh_batches[key].append(
            unreal.Transform(
                unreal.Vector(*at),
                unreal.Rotator(pitch=0.0, yaw=yaw, roll=0.0),
                unreal.Vector(scale, scale, scale),
            )
        )

    def add_util(kind, at, size, rotation=None):
        util_batches[kind].append(
            unreal.Transform(
                unreal.Vector(*at),
                rotation or unreal.Rotator(),
                unreal.Vector(*(v / 100.0 for v in size)),
            )
        )

    def wire_segment(a, b, width=14.0):
        delta = [b[i] - a[i] for i in range(3)]
        length = math.sqrt(sum(d * d for d in delta))
        if length < 1.0:
            return
        yaw = math.degrees(math.atan2(delta[1], delta[0]))
        pitch = math.degrees(math.atan2(delta[2], math.hypot(*delta[:2])))
        rot = unreal.Rotator(pitch=pitch - 90.0, yaw=yaw, roll=0.0)
        add_util("Wire", [(a[i] + b[i]) * 0.5 for i in range(3)], (width, width, length), rot)

    for sector_id, pos in sites.items():
        cx, cy, cz = pos
        role = sector_roles.get(sector_id, "logistics")

        # 1. Textured concrete ground apron & hazard landing pad markings
        add_util("Concrete", (cx, cy, cz - 70.0), (15600, 10800, 140))
        for side in (-1, 1):
            add_util("Stripe", (cx + side * 1450, cy + 2600, cz + 6), (2400, 120, 14))
            add_util("Stripe", (cx + side * 1450, cy - 2200, cz + 6), (2400, 120, 14))

        # 2. Real Blender modular fortified perimeter walls (SM_WarBastionWall, 24 m each)
        for x_off in (-6000, -3600, -1200, 1200, 3600, 6000):
            add_war("SM_WarBastionWall", (cx + x_off, cy - 5200, cz), yaw=0.0, scale=1.0)
        for y_off in (-3600, -1200, 1200):
            add_war("SM_WarBastionWall", (cx - 7500, cy + y_off, cz), yaw=90.0, scale=1.0)
            add_war("SM_WarBastionWall", (cx + 7500, cy + y_off, cz), yaw=-90.0, scale=1.0)

        # 3. 4 Corner armored watchtowers (SM_WarWatchtower, 22 m tall)
        for sx in (-1, 1):
            for sy in (-5200, 2800):
                add_war("SM_WarWatchtower", (cx + sx * 7600, cy + sy, cz), yaw=0.0 if sy < 0 else 180.0, scale=1.0)

        # 4. Monumental role-specific centerpiece landmarks behind the glTF work pads
        by = cy - 3600
        if role in ("citadel", "fortress", "archive"):
            for sx in (-3300, 3300):
                add_war("SM_WarCitadelSpire", (cx + sx, by, cz), yaw=0.0, scale=1.05)
        elif role in ("foundry", "refinery", "reactor"):
            for sx in (-3800, 0, 3800):
                add_war("SM_WarBlastFurnace", (cx + sx, by, cz), yaw=0.0, scale=1.0)
        else:
            for sx in (-3500, 3500):
                add_war("SM_WarGantryCrane", (cx + sx, by, cz), yaw=0.0, scale=0.95)

        # 5. Parked armored hauler near the sector staging yard
        add_war("SM_WarArmoredHauler", (cx + 4800, cy + 1600, cz), yaw=-90.0, scale=1.0)

        # 6. Warm amber industrial floodlight beacon (MOVABLE, non-shadowing)
        light_actor = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).spawn_actor_from_class(
            unreal.PointLight, unreal.Vector(cx, cy - 600, cz + 2600), unreal.Rotator()
        )
        if light_actor:
            tag(light_actor, f"{sector_id} forge beacon", "Fjord/Lighting")
            comp = light_actor.point_light_component
            comp.set_mobility(unreal.ComponentMobility.MOVABLE)
            comp.set_cast_shadows(False)
            comp.set_intensity(220000.0)
            comp.set_attenuation_radius(24000.0)
            comp.set_light_color(unreal.LinearColor(1.0, 0.62, 0.24, 1.0))

    # 7. Continent-wide lattice transmission pylons (SM_WarPowerPylon, 26 m) & catenary wires
    for src, dst in routes:
        if src not in sites or dst not in sites:
            continue
        ax, ay, az = sites[src]
        bx, by, bz = sites[dst]
        rdx, rdy = bx - ax, by - ay
        rlen = max(1.0, math.hypot(rdx, rdy))
        if rlen < 28000.0:
            continue
        ux, uy = rdx / rlen, rdy / rlen
        sx, sy = ax + ux * 11500.0, ay + uy * 11500.0
        ex, ey = bx - ux * 11500.0, by - uy * 11500.0
        eff_len = max(1.0, math.hypot(ex - sx, ey - sy))
        spans = max(2, min(12, int(eff_len / 55000.0)))
        pylon_yaw = math.degrees(math.atan2(ux, -uy))
        heads = []
        for i in range(spans + 1):
            t = i / spans
            px = sx + (ex - sx) * t
            py = sy + (ey - sy) * t
            gz = height(px, py)
            heads.append((px, py, max(250.0, gz) + 2210.0))
            if gz >= 50.0:
                add_war("SM_WarPowerPylon", (px, py, gz - 40.0), yaw=pylon_yaw, scale=1.0)
        for p0, p1 in zip(heads[:-1], heads[1:], strict=True):
            if height(p0[0], p0[1]) < 50.0 or height(p1[0], p1[1]) < 50.0:
                continue
            dx, dy = p1[0] - p0[0], p1[1] - p0[1]
            span = max(1.0, math.hypot(dx, dy))
            nx, ny = -dy / span, dx / span
            for side in (-520.0, 520.0):
                prev = (p0[0] + nx * side, p0[1] + ny * side, p0[2])
                for s in range(1, 5):
                    t = s / 4.0
                    sag = span * 0.030 * 4.0 * t * (1.0 - t)
                    curr = (
                        p0[0] + dx * t + nx * side,
                        p0[1] + dy * t + ny * side,
                        p0[2] + (p1[2] - p0[2]) * t - sag,
                    )
                    wire_segment(prev, curr, 14.0)
                    prev = curr

    # 8. Deepwater concrete piers for harbor & shipyard
    for coastal in ("harbor", "shipyard"):
        if coastal not in sites:
            continue
        hx, hy, hz = sites[coastal]
        y = hy + 5800.0
        x0 = hx - 4800.0
        for i in range(18):
            x = x0 + 540.0 * i
            add_util("Concrete", (x, y, hz - 40.0), (520, 1600, 160))
            for side in (-1, 1):
                py = y + side * 620.0
                bottom = height(x, py) - 450.0
                h = max(300.0, hz - 80.0 - bottom)
                add_util("Girder", (x, py, bottom + h * 0.5), (75, 75, h))

    # Place all real Blender PBR glTF meshes via HISM (preserves all multi-material slots!)
    for key, transforms in mesh_batches.items():
        if not transforms:
            continue
        owner = unreal.FjordLandscapeAuthoring.place_instances(war_meshes[key], transforms)
        if owner:
            tag(owner, "War-industry mesh · " + key, "Fjord/Infrastructure")
            unreal.log(f"Fjord: placed {len(transforms)} HISM instances of {key}")

    # Place utility slabs & overhead cables
    finishes = {
        "Wire": ("Cable", (0.04, 0.045, 0.05), 0.45, 0.72, None, 1.0),
        "Girder": ("Zinc", (0.42, 0.46, 0.50), 0.55, 0.80, "rusty_painted_metal", 3.0),
        "Concrete": ("Quay", (0.48, 0.50, 0.53), 0.85, 0.04, "concrete_wall_006", 5.0),
        "Stripe": ("SignalOchre", (0.82, 0.36, 0.06), 0.42, 0.35, None, 1.0),
    }
    for kind, transforms in util_batches.items():
        if not transforms:
            continue
        mesh = unreal.EditorAssetLibrary.load_asset(
            "/Engine/BasicShapes/" + ("Cylinder" if kind == "Wire" else "Cube")
        )
        owner = unreal.FjordLandscapeAuthoring.place_instances(mesh, transforms)
        if not owner:
            continue
        tag(owner, "Continent deck & cables · " + kind, "Fjord/Infrastructure")
        component = owner.get_component_by_class(unreal.HierarchicalInstancedStaticMeshComponent)
        name, rgb, rough, metal, prefix, tile = finishes[kind]
        component.set_material(
            0, finish_pbr("M_Fjord" + name, rgb, rough, metal, tex_dir=tex_dir, tex_prefix=prefix, tile=tile)
        )
        unreal.log(f"Fjord: placed {len(transforms)} instances of {kind}")
