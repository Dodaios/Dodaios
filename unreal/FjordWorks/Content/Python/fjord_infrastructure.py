"""Author PBR-textured war-industry sector bastions, piers and 16 km power lines."""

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


def finish_pbr(name, rgb, roughness, metallic, tex_dir=None, tex_prefix=None, tile=4.0, emissive=None):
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
            for value, prop in ((roughness, unreal.MaterialProperty.MP_ROUGHNESS), (metallic, unreal.MaterialProperty.MP_METALLIC)):
                expr = edit.create_material_expression(material, unreal.MaterialExpressionConstant)
                expr.set_editor_property("r", value)
                edit.connect_material_property(expr, "", prop)
    else:
        tint = edit.create_material_expression(material, unreal.MaterialExpressionConstant3Vector)
        tint.set_editor_property("constant", unreal.LinearColor(*rgb, 1))
        edit.connect_material_property(tint, "", unreal.MaterialProperty.MP_BASE_COLOR)
        for value, prop in ((roughness, unreal.MaterialProperty.MP_ROUGHNESS), (metallic, unreal.MaterialProperty.MP_METALLIC)):
            expr = edit.create_material_expression(material, unreal.MaterialExpressionConstant)
            expr.set_editor_property("r", value)
            edit.connect_material_property(expr, "", prop)

    if emissive is not None:
        glow = edit.create_material_expression(material, unreal.MaterialExpressionConstant3Vector)
        glow.set_editor_property("constant", unreal.LinearColor(*emissive, 1))
        edit.connect_material_property(glow, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)

    edit.recompile_material(material)
    lib.save_loaded_asset(material)
    return material


def infrastructure(sites, height, tag, sector_roles=None, routes=None, root_dir=None):
    sector_roles = sector_roles or {}
    routes = routes or []
    tex_dir = (Path(root_dir) / "SourceArt" / "Station" / "Textures") if root_dir else None
    batches = {
        "Wire": [],
        "Girder": [],
        "Concrete": [],
        "Stripe": [],
        "Fender": [],
        "Armor": [],
        "Glow": [],
    }

    def element(kind, at, size, rotation=None):
        batches[kind].append(
            unreal.Transform(
                unreal.Vector(*at),
                rotation or unreal.Rotator(),
                unreal.Vector(*(v / 100.0 for v in size)),
            )
        )

    def strut(kind, a, b, width, thickness=None):
        delta = [b[i] - a[i] for i in range(3)]
        length = math.sqrt(sum(d * d for d in delta))
        if length < 1.0:
            return
        yaw = math.degrees(math.atan2(delta[1], delta[0]))
        pitch = math.degrees(math.atan2(delta[2], math.hypot(*delta[:2])))
        if kind == "Wire":
            rotation = unreal.Rotator(pitch=pitch - 90.0, yaw=yaw, roll=0.0)
            size = (width, width, length)
        else:
            rotation = unreal.Rotator(pitch=pitch, yaw=yaw, roll=0.0)
            size = (length, width, thickness or width)
        element(kind, [(a[i] + b[i]) * 0.5 for i in range(3)], size, rotation)

    def build_sector_bastion(sector_id, pos, role):
        cx, cy, cz = pos
        # 1. Grounded armored concrete apron & low perimeter retaining curbs (no giant boxy cubes!)
        element("Concrete", (cx, cy, cz - 70.0), (15600, 10800, 140))
        # Low sloped concrete blast parapet along north/east/west edges
        element("Concrete", (cx, cy - 5200, cz + 220), (15400, 320, 440))
        element("Armor", (cx, cy - 5200, cz + 460), (15600, 380, 90))
        for side in (-1, 1):
            element("Concrete", (cx + side * 7600, cy - 1100, cz + 200), (320, 8200, 400))
            element("Armor", (cx + side * 7600, cy - 1100, cz + 420), (380, 8400, 85))
            # Corner floodlight masts with glowing amber beacons
            for wy in (-5100, 3100):
                tx, ty = cx + side * 7450, cy + wy
                element("Concrete", (tx, ty, cz + 420), (720, 720, 840))
                element("Girder", (tx, ty, cz + 1450), (220, 220, 1800))
                element("Armor", (tx, ty, cz + 2400), (620, 620, 240))
                element("Glow", (tx, ty, cz + 2580), (520, 520, 140))

        # Landing pad & build-lot guide markings
        for side in (-1, 1):
            element("Stripe", (cx + side * 1450, cy + 2600, cz + 8), (2400, 140, 16))
            element("Stripe", (cx + side * 1450, cy - 2200, cz + 8), (2400, 140, 16))

        # 2. Compact role-specific industrial gantry / spire accents behind the glTF complex
        by = cy - 4200
        if role in ("citadel", "fortress", "archive"):
            for side in (-1, 1):
                sx = cx + side * 3400
                element("Concrete", (sx, by, cz + 850), (1500, 1400, 1700))
                element("Armor", (sx, by, cz + 2150), (1250, 1150, 1100))
                element("Glow", (sx, by + 600, cz + 2350), (960, 100, 180))
                element("Girder", (sx, by, cz + 3800), (150, 150, 2400))
        elif role in ("foundry", "refinery", "reactor"):
            # Slender industrial exhaust chimneys with catwalk collars & glowing vents
            for sx in (-3400, 0, 3400):
                element("Concrete", (cx + sx, by, cz + 550), (1100, 1100, 1100))
                element("Armor", (cx + sx, by, cz + 2800), (620, 620, 3600))
                element("Stripe", (cx + sx, by, cz + 4200), (680, 680, 240))
                element("Glow", (cx + sx, by, cz + 4680), (520, 520, 180))
        else:
            # Heavy overhead gantry crane frame
            for gx in (-4200, 4200):
                element("Girder", (cx + gx, by, cz + 1850), (320, 320, 3700))
            element("Armor", (cx, by, cz + 3750), (8800, 480, 420))
            element("Stripe", (cx, by, cz + 4020), (8800, 200, 120))
            element("Glow", (cx, by + 260, cz + 3750), (6400, 90, 140))

        # 3. Dynamic warm amber industrial floodlight illuminating the glTF facility & deck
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

    for sector_id, pos in sites.items():
        build_sector_bastion(sector_id, pos, sector_roles.get(sector_id, "logistics"))

    # Continent-wide power pylons starting cleanly OUTSIDE each sector's perimeter (11,500 cm offset)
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
        pylon_rot = unreal.Rotator(pitch=0.0, yaw=math.degrees(math.atan2(ux, -uy)), roll=0.0)
        heads = []
        for i in range(spans + 1):
            t = i / spans
            px = sx + (ex - sx) * t
            py = sy + (ey - sy) * t
            gz = max(250.0, height(px, py))
            heads.append((px, py, gz + 2400.0))
        for px, py, head in heads:
            gz = height(px, py)
            if gz < 50.0:
                continue
            element("Concrete", (px, py, gz + 160.0), (880, 880, 480), pylon_rot)
            element("Girder", (px, py, gz + 1250.0), (300, 300, 2300), pylon_rot)
            element("Stripe", (px, py, head - 120.0), (1400, 160, 150), pylon_rot)
            element("Glow", (px, py, head + 40.0), (220, 220, 160), pylon_rot)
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
                    strut("Wire", prev, curr, 16.0)
                    prev = curr

    # Deepwater industrial piers for harbor & shipyard
    for coastal in ("harbor", "shipyard"):
        if coastal not in sites:
            continue
        hx, hy, hz = sites[coastal]
        y = hy + 5800.0
        x0 = hx - 4800.0
        for i in range(18):
            x = x0 + 540.0 * i
            element("Concrete", (x, y, hz - 40.0), (520, 1600, 160))
            for side in (-1, 1):
                py = y + side * 620.0
                bottom = height(x, py) - 450.0
                h = max(300.0, hz - 80.0 - bottom)
                element("Girder", (x, py, bottom + h * 0.5), (75, 75, h))
                if i % 4 == 0:
                    element("Fender", (x, py + side * 240.0, hz - 90.0), (190, 80, 260))
                    element("Glow", (x, py + side * 120.0, hz + 95.0), (70, 70, 140))

    finishes = {
        "Wire": ("Cable", (0.04, 0.045, 0.05), 0.45, 0.72, None, 1.0, None),
        "Girder": ("Zinc", (0.42, 0.46, 0.50), 0.55, 0.80, "rusty_painted_metal", 3.0, None),
        "Concrete": ("Quay", (0.48, 0.50, 0.53), 0.85, 0.04, "concrete_wall_006", 5.0, None),
        "Stripe": ("SignalOchre", (0.82, 0.36, 0.06), 0.42, 0.35, None, 1.0, None),
        "Fender": ("Rubber", (0.03, 0.035, 0.04), 0.85, 0.03, None, 1.0, None),
        "Armor": ("ArmorPlate", (0.34, 0.38, 0.43), 0.48, 0.82, "corrugated_iron_02", 4.0, None),
        "Glow": ("ForgeGlow", (1.0, 0.55, 0.12), 0.20, 0.05, None, 1.0, (42.0, 14.0, 1.8)),
    }
    for kind, transforms in batches.items():
        if not transforms:
            continue
        mesh = unreal.EditorAssetLibrary.load_asset(
            "/Engine/BasicShapes/" + ("Cylinder" if kind == "Wire" else "Cube")
        )
        owner = unreal.FjordLandscapeAuthoring.place_instances(mesh, transforms)
        if not owner:
            continue
        tag(owner, "Continent war-industry · " + kind, "Fjord/Infrastructure")
        component = owner.get_component_by_class(unreal.HierarchicalInstancedStaticMeshComponent)
        name, rgb, rough, metal, prefix, tile, emissive = finishes[kind]
        component.set_material(
            0, finish_pbr("M_Fjord" + name, rgb, rough, metal, tex_dir=tex_dir, tex_prefix=prefix, tile=tile, emissive=emissive)
        )
        unreal.log(f"Fjord: placed {len(transforms)} instances of {kind}")
