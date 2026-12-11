"""Engineer the cable route and the quay against the actual sampled relief."""

import math

import unreal


def finish(name, rgb, roughness, metallic):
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
    edit.recompile_material(material)
    lib.save_loaded_asset(material)
    return material


def infrastructure(sites, height, tag):
    batches = {"Wire": [], "Girder": [], "Concrete": [], "Stripe": [], "Fender": []}

    def element(kind, at, size, rotation=None):
        batches[kind].append(
            unreal.Transform(
                unreal.Vector(*at),
                rotation or unreal.Rotator(),
                unreal.Vector(*(v / 100 for v in size)),
            )
        )

    def strut(kind, a, b, width, thickness=None):
        delta = [b[i] - a[i] for i in range(3)]
        length = math.sqrt(sum(d * d for d in delta))
        yaw = math.degrees(math.atan2(delta[1], delta[0]))
        pitch = math.degrees(math.atan2(delta[2], math.hypot(*delta[:2])))
        if kind == "Wire":
            rotation = unreal.Rotator(pitch=pitch - 90, yaw=yaw, roll=0)
            size = (width, width, length)
        else:
            rotation = unreal.Rotator(pitch=pitch, yaw=yaw, roll=0)
            size = (length, width, thickness or width)
        element(kind, [(a[i] + b[i]) * 0.5 for i in range(3)], size, rotation)

    sx, sy, sz = sites["Summit"]
    vx, vy, vz = sites["Valley"]
    start, end = (sx - 3400, sy + 1800, sz + 820), (vx - 3500, vy + 900, vz + 840)
    heads = [list(start)]
    for i in range(1, 6):
        t = i / 6
        cx = start[0] + (end[0] - start[0]) * t
        cy = start[1] + (end[1] - start[1]) * t
        az = height(cx, cy)
        heads.append([cx, cy, az + 1470])
    heads.append(list(end))
    # Size supports for the lower catenary over both edges of the service
    # corridor, including a convex granite shoulder below the upper station.
    for k, (a, b) in enumerate(zip(heads[:-1], heads[1:], strict=True)):
        span = math.hypot(b[0] - a[0], b[1] - a[1])
        for sample in range(1, 64):
            t = sample / 64
            x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            floor = max(height(x - 270, y), height(x + 270, y))
            clearance = a[2] + (b[2] - a[2]) * t - span * 0.095 * 4 * t * (1 - t) - floor
            deficit = max(0.0, 260.0 - clearance)
            if deficit:
                total = (1 - t if k > 0 else 0) + (t if k < len(heads) - 2 else 0)
                if k > 0:
                    a[2] += deficit / total
                if k < len(heads) - 2:
                    b[2] += deficit / total
    for cx, cy, head in heads[1:-1]:
        # Tapered four-leg trusses are founded separately to follow cross-slope.
        upper = [
            (cx + dx * 115, cy + dy * 85, head - 90)
            for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
        lower = [
            (cx + dx * 230, cy + dy * 180, height(cx + dx * 230, cy + dy * 180))
            for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
        for k in range(4):
            ax, ay, az = lower[k]
            element("Concrete", (ax, ay, az + 18), (105, 105, 82))
            strut("Girder", lower[k], upper[k], 22)
            for level in range(4):
                ta, tb = level / 4, (level + 1) / 4
                i0, i1 = (k, (k + 1) % 4) if level % 2 else ((k + 1) % 4, k)
                a = [lower[i0][n] + (upper[i0][n] - lower[i0][n]) * ta for n in range(3)]
                b = [lower[i1][n] + (upper[i1][n] - lower[i1][n]) * tb for n in range(3)]
                strut("Girder", a, b, 11)
        element("Stripe", (cx, cy, head - 70), (750, 75, 65))
    for a, b in zip(heads[:-1], heads[1:], strict=True):
        span = math.hypot(b[0] - a[0], b[1] - a[1])
        for offset in (-270.0, 270.0):
            previous = (a[0] + offset, a[1], a[2])
            for i in range(1, 17):
                t = i / 16
                current = (
                    a[0] + (b[0] - a[0]) * t + offset,
                    a[1] + (b[1] - a[1]) * t,
                    a[2] + (b[2] - a[2]) * t - span * 0.095 * 4 * t * (1 - t),
                )
                strut("Wire", previous, current, 5.0)
                previous = current

    # A piled working pier continues beyond the cut shore bench. Each
    # pile terminates below the sampled sea bed, including the outer dolphins.
    hx, hy, hz = sites["Harbor"]
    y = hy + 850
    x0 = hx - 2900
    x1 = x0 - 8100
    for i in range(18):
        x = x0 - 450 * i
        element("Concrete", (x, y, hz - 24), (448, 950, 78))
        for side in (-1, 1):
            py = y + side * 330
            bottom = height(x, py) - 220
            element("Girder", (x, py, (bottom + hz - 58) * 0.5), (40, 40, hz - 58 - bottom))
            if i % 3 == 0:
                element("Fender", (x, py + side * 180, hz - 83), (145, 57, 195))
                element("Stripe", (x, py + side * 95, hz + 22), (38, 38, 86))
    for side in (-1, 1):
        strut("Girder", (x0, y + side * 330, hz - 79), (x1 + 350, y + side * 330, hz - 79), 48, 83)
    finishes = {
        "Wire": ("Cable", (0.032, 0.039, 0.043), 0.43, 0.68),
        "Girder": ("Zinc", (0.20, 0.24, 0.25), 0.65, 0.71),
        "Concrete": ("Quay", (0.23, 0.25, 0.25), 0.87, 0.02),
        "Stripe": ("SignalOchre", (0.67, 0.25, 0.052), 0.47, 0.36),
        "Fender": ("Rubber", (0.022, 0.026, 0.029), 0.83, 0.03),
    }
    for kind, transforms in batches.items():
        mesh = unreal.EditorAssetLibrary.load_asset(
            "/Engine/BasicShapes/" + ("Cylinder" if kind == "Wire" else "Cube")
        )
        owner = unreal.FjordLandscapeAuthoring.place_instances(mesh, transforms)
        tag(owner, "Harbor and aerial line · " + kind, "Fjord/Infrastructure")
        component = owner.get_component_by_class(unreal.HierarchicalInstancedStaticMeshComponent)
        component.set_material(0, finish("M_Fjord" + finishes[kind][0], *finishes[kind][1:]))
