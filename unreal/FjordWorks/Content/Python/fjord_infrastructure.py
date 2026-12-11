"""Author monumental war-industry sector bastions, landmarks and 16 km supply routes."""

import math

import unreal


def finish(name, rgb, roughness, metallic, emissive=None):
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
    tint = edit.create_material_expression(material, unreal.MaterialExpressionConstant3Vector)
    tint.set_editor_property("constant", unreal.LinearColor(*rgb, 1))
    edit.connect_material_property(tint, "", unreal.MaterialProperty.MP_BASE_COLOR)
    for value, prop in (
        (roughness, unreal.MaterialProperty.MP_ROUGHNESS),
        (metallic, unreal.MaterialProperty.MP_METALLIC),
    ):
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


def infrastructure(sites, height, tag, sector_roles=None, routes=None):
    sector_roles = sector_roles or {}
    routes = routes or []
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
        # 1. Fortified concrete deck & corner bastion watchtowers framing the two build pads
        # Keep the two build pads at (cx +/- 1450, cy) and worker tracks (cy + 1200) clear!
        element("Concrete", (cx, cy, cz - 75.0), (16500, 11500, 150))
        # Perimeter blast walls (north, east, west; south stays open for convoys & camera)
        element("Concrete", (cx, cy - 5500, cz + 420), (16200, 380, 840))
        element("Armor", (cx, cy - 5500, cz + 880), (16400, 440, 140))
        for side in (-1, 1):
            element("Concrete", (cx + side * 8100, cy - 1200, cz + 380), (380, 8800, 760))
            element("Armor", (cx + side * 8100, cy - 1200, cz + 800), (440, 9000, 130))
            # Corner armored watchtowers with amber beacon bands
            for wy in (-5400, 3200):
                tx, ty = cx + side * 7900, cy + wy
                element("Concrete", (tx, ty, cz + 950), (1100, 1100, 1900))
                element("Armor", (tx, ty, cz + 2100), (1320, 1320, 520))
                element("Glow", (tx, ty, cz + 2420), (1160, 1160, 140))
                element("Girder", (tx, ty, cz + 2850), (140, 140, 750))
        # Hazard-ochre perimeter guide strips on the deck
        for side in (-1, 1):
            element("Stripe", (cx + side * 1450, cy + 2800, cz + 6), (2600, 160, 16))
            element("Stripe", (cx + side * 1450, cy - 2600, cz + 6), (2600, 160, 16))

        # 2. Monumental role-specific Dawn-of-War industrial landmark on the northern citadel terrace
        by = cy - 3900
        if role in ("citadel", "fortress"):
            # Twin stepped armored command spires + skybridge + comms array
            for side in (-1, 1):
                sx = cx + side * 2600
                element("Concrete", (sx, by, cz + 1800), (2400, 2200, 3600))
                element("Armor", (sx, by, cz + 4600), (1850, 1750, 2400))
                element("Armor", (sx, by, cz + 6800), (1200, 1200, 2200))
                element("Glow", (sx, by + 620, cz + 5400), (1300, 140, 240))
                element("Glow", (sx, by + 620, cz + 7200), (850, 140, 220))
                element("Girder", (sx, by, cz + 9400), (160, 160, 3400))
            element("Armor", (cx, by, cz + 4200), (4200, 900, 680))
            element("Glow", (cx, by + 460, cz + 4200), (3400, 90, 160))
        elif role in ("foundry", "refinery", "reactor"):
            # Quad/triple colossal blast-furnace smokestacks + glowing forge core
            stack_xs = (-3600, -1200, 1200, 3600) if role == "foundry" else (-2800, 0, 2800)
            element("Concrete", (cx, by, cz + 1200), (9600, 2600, 2400))
            element("Armor", (cx, by, cz + 2700), (9200, 2200, 700))
            element("Glow", (cx, by + 1150, cz + 1450), (7600, 180, 420))
            for sx in stack_xs:
                element("Armor", (cx + sx, by - 350, cz + 5600), (1050, 1050, 7400))
                element("Stripe", (cx + sx, by - 350, cz + 8600), (1120, 1120, 320))
                element("Glow", (cx + sx, by - 350, cz + 9350), (820, 820, 240))
        elif role in ("arsenal", "proving"):
            # Monumental twin gantry assembly frames & reinforced blast bunker
            element("Concrete", (cx, by, cz + 1050), (7800, 2400, 2100))
            element("Armor", (cx, by, cz + 2350), (8200, 2600, 520))
            element("Glow", (cx, by + 1250, cz + 1350), (5400, 140, 280))
            for gx in (-4400, 4400):
                element("Girder", (cx + gx, by - 400, cz + 3100), (420, 420, 6200))
                element("Girder", (cx + gx, by + 1600, cz + 3100), (420, 420, 6200))
                element("Armor", (cx + gx, by + 600, cz + 6100), (520, 2600, 480))
            element("Armor", (cx, by + 600, cz + 6150), (9400, 680, 540))
            element("Stripe", (cx, by + 600, cz + 6480), (9400, 240, 140))
        elif role == "archive":
            # Towering stepped basalt-and-steel vault monolith
            element("Concrete", (cx, by, cz + 2200), (4400, 3400, 4400))
            element("Armor", (cx, by, cz + 5800), (3200, 2500, 3600))
            element("Armor", (cx, by, cz + 9200), (2000, 1800, 3400))
            element("Glow", (cx, by + 950, cz + 7800), (1600, 160, 2400))
            element("Glow", (cx, by, cz + 11100), (1800, 1600, 420))
        else:
            # Logistics / depot / harbor / shipyard heavy freight terminal & overhead crane bridge
            element("Concrete", (cx, by, cz + 950), (8800, 2100, 1900))
            element("Armor", (cx, by, cz + 2150), (9200, 2300, 480))
            element("Glow", (cx, by + 1100, cz + 1450), (6800, 120, 240))
            for px in (-3800, 0, 3800):
                element("Girder", (cx + px, by - 600, cz + 3600), (340, 340, 4800))
            element("Stripe", (cx, by - 600, cz + 5900), (8600, 420, 360))

        # 3. Warm amber industrial floodlight beacon (non-shadowing for zero GPU hit)
        light_actor = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).spawn_actor_from_class(
            unreal.PointLight, unreal.Vector(cx, by + 1800, cz + 3800), unreal.Rotator()
        )
        if light_actor:
            tag(light_actor, f"{sector_id} forge beacon", "Fjord/Lighting")
            comp = light_actor.point_light_component
            comp.set_mobility(unreal.ComponentMobility.MOVABLE)
            comp.set_cast_shadows(False)
            comp.set_intensity(140000.0)
            comp.set_attenuation_radius(22000.0)
            comp.set_light_color(unreal.LinearColor(1.0, 0.58, 0.22, 1.0))

    # Build all 12 fortified strategic sectors
    for sector_id, pos in sites.items():
        build_sector_bastion(sector_id, pos, sector_roles.get(sector_id, "logistics"))

    # Build heavy continent-wide power pylons & elevated supply conduits along all routes
    for src, dst in routes:
        if src not in sites or dst not in sites:
            continue
        ax, ay, az = sites[src]
        bx, by, bz = sites[dst]
        dist = math.hypot(bx - ax, by - ay)
        spans = max(3, min(14, int(dist / 52000.0)))
        heads = []
        for i in range(spans + 1):
            t = i / spans
            px = ax + (bx - ax) * t
            py = ay + (by - ay) * t
            gz = max(250.0, height(px, py))
            heads.append((px, py, gz + 2400.0))
        # Place heavy armored lattice pylons at interior span nodes, rotated perpendicular to route
        rdx, rdy = bx - ax, by - ay
        rlen = max(1.0, math.hypot(rdx, rdy))
        pylon_rot = unreal.Rotator(pitch=0.0, yaw=math.degrees(math.atan2(rdx / rlen, -rdy / rlen)), roll=0.0)
        for px, py, head in heads[1:-1]:
            gz = height(px, py)
            if gz < 50.0:
                continue
            element("Concrete", (px, py, gz + 160.0), (950, 950, 520), pylon_rot)
            element("Armor", (px, py, gz + 1250.0), (360, 360, 2300), pylon_rot)
            element("Stripe", (px, py, head - 120.0), (1450, 180, 160), pylon_rot)
            element("Glow", (px, py, head + 40.0), (240, 240, 180), pylon_rot)
        # Dual high-tension overhead cables between pylons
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
                    sag = span * 0.032 * 4.0 * t * (1.0 - t)
                    curr = (
                        p0[0] + dx * t + nx * side,
                        p0[1] + dy * t + ny * side,
                        p0[2] + (p1[2] - p0[2]) * t - sag,
                    )
                    strut("Wire", prev, curr, 18.0)
                    prev = curr

    # Deepwater industrial piers for both coastal sectors (harbor & shipyard)
    for coastal in ("harbor", "shipyard"):
        if coastal not in sites:
            continue
        hx, hy, hz = sites[coastal]
        y = hy + 5800.0
        x0 = hx - 4800.0
        for i in range(20):
            x = x0 + 520.0 * i
            element("Concrete", (x, y, hz - 40.0), (500, 1600, 160))
            for side in (-1, 1):
                py = y + side * 620.0
                bottom = height(x, py) - 450.0
                h = max(300.0, hz - 80.0 - bottom)
                element("Girder", (x, py, bottom + h * 0.5), (75, 75, h))
                if i % 4 == 0:
                    element("Fender", (x, py + side * 240.0, hz - 90.0), (190, 80, 260))
                    element("Glow", (x, py + side * 120.0, hz + 95.0), (70, 70, 140))

    finishes = {
        "Wire": ("Cable", (0.025, 0.030, 0.034), 0.45, 0.72, None),
        "Girder": ("Zinc", (0.14, 0.16, 0.18), 0.58, 0.78, None),
        "Concrete": ("Quay", (0.13, 0.14, 0.15), 0.88, 0.04, None),
        "Stripe": ("SignalOchre", (0.72, 0.30, 0.045), 0.44, 0.35, None),
        "Fender": ("Rubber", (0.018, 0.020, 0.024), 0.85, 0.03, None),
        "Armor": ("ArmorPlate", (0.075, 0.085, 0.098), 0.46, 0.84, None),
        "Glow": ("ForgeGlow", (0.95, 0.46, 0.08), 0.25, 0.10, (16.0, 6.2, 0.9)),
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
        name, rgb, rough, metal, emissive = finishes[kind]
        component.set_material(0, finish("M_Fjord" + name, rgb, rough, metal, emissive))
        unreal.log(f"Fjord: placed {len(transforms)} instances of {kind}")
