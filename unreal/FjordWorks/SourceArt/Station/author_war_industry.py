"""Author 7 modular dark sci-fi war-industry glTF 3D assets in Blender 5 (metres).

blender -b -P author_war_industry.py -- --textures Textures
Produces multi-material PBR glTF meshes with beveled edges, weighted normals,
box-projected UVs and scanned Diffuse/Normal/ARM maps for Unreal Engine 5.9.
"""

import argparse
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--textures", required=True, type=Path)
args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])

bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"

batches = {}
materials = {}
repeat = {}


def material(name, color, roughness, metallic=0.0, scan=None, scale=3.0, luminous=0.0):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1.0)
    mat.use_nodes = True
    tree = mat.node_tree
    bs = tree.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = (*color, 1.0)
    bs.inputs["Roughness"].default_value = roughness
    bs.inputs["Metallic"].default_value = metallic
    if luminous:
        bs.inputs["Emission Color"].default_value = (*color, 1.0)
        bs.inputs["Emission Strength"].default_value = luminous
    if scan:
        def image(channel, non_color):
            tex = tree.nodes.new("ShaderNodeTexImage")
            tex.image = bpy.data.images.load(
                str(args.textures / f"{scan}-{channel}.jpg"), check_existing=True
            )
            if non_color:
                tex.image.colorspace_settings.name = "Non-Color"
            return tex

        # Tint scanned diffuse slightly so concrete/iron reads as dark fortress armor
        diff = image("Diffuse", False)
        mix = tree.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        mix.inputs["Factor"].default_value = 0.72
        mix.inputs["B"].default_value = (*color, 1.0)
        tree.links.new(diff.outputs["Color"], mix.inputs["A"])
        tree.links.new(mix.outputs["Result"], bs.inputs["Base Color"])

        normal = tree.nodes.new("ShaderNodeNormalMap")
        tree.links.new(image("nor_gl", True).outputs["Color"], normal.inputs["Color"])
        tree.links.new(normal.outputs["Normal"], bs.inputs["Normal"])

        packed = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(image("arm", True).outputs["Color"], packed.inputs["Color"])
        tree.links.new(packed.outputs["Green"], bs.inputs["Roughness"])
        tree.links.new(packed.outputs["Blue"], bs.inputs["Metallic"])

    batches[name] = ([], [])
    materials[name] = mat
    repeat[name] = scale
    return name


stone = material("Bastion concrete", (0.48, 0.50, 0.52), 0.88, 0.04, scan="concrete_wall_006", scale=3.2)
armor = material("Fortress armor", (0.36, 0.40, 0.44), 0.48, 0.78, scan="corrugated_iron_02", scale=2.6)
rust = material("Weathered iron", (0.46, 0.34, 0.26), 0.58, 0.72, scan="rusty_painted_metal", scale=2.8)
steel = material("Gunmetal steel", (0.11, 0.13, 0.15), 0.42, 0.82)
zinc = material("Brushed steel trim", (0.38, 0.42, 0.45), 0.36, 0.85)
ochre = material("Hazard ochre", (0.84, 0.36, 0.05), 0.44, 0.24)
rubber = material("Heavy rubber", (0.025, 0.028, 0.032), 0.84, 0.04)
glass = material("Armored glass", (0.08, 0.16, 0.22), 0.16, 0.55)
glow = material("Forge amber glow", (1.0, 0.54, 0.14), 0.25, 0.10, luminous=14.0)


def add_mesh(mat, vertices, faces):
    verts, polys = batches[mat]
    first = len(verts)
    verts.extend(tuple(p) for p in vertices)
    polys.extend(tuple(first + i for i in face) for face in faces)


BOX_FACES = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]


def box(mat, at, size, rotation=None):
    hx, hy, hz = (s / 2.0 for s in size)
    pts = [
        (-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz),
        (-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz),
    ]
    o = Vector(at)
    add_mesh(mat, [o + (rotation @ Vector(v) if rotation else Vector(v)) for v in pts], BOX_FACES)


def frustum(mat, at, bot_xy, top_xy, height):
    """Tapered armored plinth / bunker base (battered walls like Dawn of War bastions)."""
    bx, by = bot_xy[0] / 2.0, bot_xy[1] / 2.0
    tx, ty = top_xy[0] / 2.0, top_xy[1] / 2.0
    o = Vector(at)
    pts = [
        o + Vector((-bx, -by, 0)), o + Vector((bx, -by, 0)), o + Vector((bx, by, 0)), o + Vector((-bx, by, 0)),
        o + Vector((-tx, -ty, height)), o + Vector((tx, -ty, height)), o + Vector((tx, ty, height)), o + Vector((-tx, ty, height)),
    ]
    add_mesh(mat, pts, BOX_FACES)


def girder(mat, a, b, w, d=None):
    start, end = Vector(a), Vector(b)
    v = end - start
    if v.length < 1e-4:
        return
    box(mat, (start + end) * 0.5, (w, d or w, v.length), v.to_track_quat("Z", "Y"))


def cyl(mat, a, b, r0, r1=None, sides=12):
    r1 = r0 if r1 is None else r1
    a, b = Vector(a), Vector(b)
    v = b - a
    if v.length < 1e-4:
        return
    aim = v.to_track_quat("Z", "Y")
    ring = [aim @ Vector((math.cos(i * math.tau / sides), math.sin(i * math.tau / sides), 0)) for i in range(sides)]
    verts = [a + d * r0 for d in ring] + [b + d * r1 for d in ring]
    faces = [(i, (i + 1) % sides, sides + (i + 1) % sides, sides + i) for i in range(sides)]
    faces.append(tuple(reversed(range(sides))))
    faces.append(tuple(range(sides, 2 * sides)))
    add_mesh(mat, verts, faces)


def railing(a, b, h=1.05):
    a, b = Vector(a), Vector(b)
    for z in (h * 0.5, h):
        cyl(ochre, a + Vector((0, 0, z)), b + Vector((0, 0, z)), 0.045, sides=6)
    n = max(1, math.ceil((b - a).length / 2.2))
    for i in range(n + 1):
        p = a.lerp(b, i / n)
        cyl(steel, p, p + Vector((0, 0, h)), 0.05, sides=6)


# ==============================================================================
# 1. SM_WarBastionWall (24 m modular fortified bunker wall segment)
# ==============================================================================
def build_bastion_wall():
    # Battered concrete glacis base (24 m wide, 5.2 m tall)
    frustum(stone, (0, 0, 0), (24.0, 4.6), (24.0, 2.8), 4.6)
    # Armored steel parapet lip & hazard curb
    box(armor, (0, 0, 4.95), (24.0, 3.1, 0.7))
    box(ochre, (0, 1.58, 4.95), (23.6, 0.14, 0.28))
    # 5 heavy sloped steel buttress ribs along both faces
    for x in (-10.0, -5.0, 0.0, 5.0, 10.0):
        frustum(steel, (x, 0, 0), (1.15, 5.8), (0.85, 3.3), 5.3)
        box(zinc, (x, 0, 5.45), (0.95, 3.5, 0.3))
        # Armored embrasure battlements between ribs
        if x < 10.0:
            box(stone, (x + 2.5, 1.1, 5.65), (3.4, 0.85, 1.15))
            box(steel, (x + 2.5, 1.1, 6.28), (3.6, 0.96, 0.18))
            # Recessed glowing tactical slit
            box(glow, (x + 2.5, 1.56, 3.2), (1.8, 0.12, 0.28))
    # Catwalk deck & safety railing along inner edge
    box(steel, (0, -0.5, 5.32), (24.0, 1.8, 0.16))
    railing((-11.8, -1.3, 5.4), (11.8, -1.3, 5.4))


# ==============================================================================
# 2. SM_WarWatchtower (22 m corner armored bastion turret / watchtower)
# ==============================================================================
def build_watchtower():
    # Stepped battered concrete bastion plinth
    frustum(stone, (0, 0, 0), (10.5, 10.5), (7.6, 7.6), 7.5)
    # Four corner angled armor buttresses
    for sx in (-1, 1):
        for sy in (-1, 1):
            girder(steel, (sx * 5.1, sy * 5.1, 0.2), (sx * 3.6, sy * 3.6, 7.6), 0.9, 0.9)
    # Cantilevered bunker deck with catwalk balcony
    box(armor, (0, 0, 7.9), (9.4, 9.4, 0.8))
    box(ochre, (0, 0, 7.55), (9.55, 9.55, 0.22))
    # Armored octagonal/chamfered bunker house
    frustum(armor, (0, 0, 8.3), (7.2, 7.2), (6.4, 6.4), 4.8)
    # Recessed glowing observation slits on all 4 sides
    for rot_z in (0, math.pi / 2, math.pi, 3 * math.pi / 2):
        q = Matrix.Rotation(rot_z, 3, "Z").to_quaternion()
        box(glow, q @ Vector((0, 3.35, 11.2)), (4.2, 0.25, 0.55), q)
        box(steel, q @ Vector((0, 3.45, 11.65)), (4.6, 0.45, 0.24), q)
        box(steel, q @ Vector((0, 3.45, 10.75)), (4.6, 0.45, 0.24), q)
    # Roof armor cap + twin floodlight pods + tall comms spire
    frustum(steel, (0, 0, 13.1), (7.0, 7.0), (5.0, 5.0), 1.4)
    box(rust, (0, 0, 14.8), (3.2, 3.2, 0.9))
    cyl(zinc, (0, 0, 15.2), (0, 0, 22.0), 0.22, 0.08, sides=8)
    for h in (17.5, 19.8):
        box(steel, (0, 0, h), (2.4, 0.16, 0.16))
        box(steel, (0, 0, h), (0.16, 2.4, 0.16))
    cyl(glow, (0, 0, 21.8), (0, 0, 22.3), 0.26, 0.26, sides=8)
    # Balcony railings
    for y in (-4.4, 4.4):
        railing((-4.4, y, 8.3), (4.4, y, 8.3))
    for x in (-4.4, 4.4):
        railing((x, -4.4, 8.3), (x, 4.4, 8.3))


# ==============================================================================
# 3. SM_WarCitadelSpire (38 m Dawn-of-War Command Citadel Spire)
# ==============================================================================
def build_citadel_spire():
    # Monumental tiered fortress base
    frustum(stone, (0, 0, 0), (22.0, 18.0), (17.5, 14.5), 9.0)
    frustum(armor, (0, 0, 9.0), (16.5, 13.5), (13.2, 10.8), 10.0)
    frustum(steel, (0, 0, 19.0), (12.4, 10.0), (9.2, 7.6), 9.5)
    # 8 heavy gothic-industrial flying buttresses gripping all 4 corners & mid-walls
    for sx in (-1, 1):
        for sy in (-1, 1):
            girder(steel, (sx * 11.4, sy * 9.2, 0.0), (sx * 6.8, sy * 5.6, 19.2), 1.5, 1.5)
            girder(rust, (sx * 7.4, sy * 6.0, 19.0), (sx * 4.8, sy * 3.9, 28.4), 1.0, 1.0)
        girder(stone, (sx * 11.6, 0, 0), (sx * 8.2, 0, 14.5), 1.8, 2.6)
    # Glowing amber command bridge windows & vertical reactor core vents
    for sy in (-1, 1):
        box(glow, (0, sy * 6.1, 14.5), (8.6, 0.35, 1.3))
        box(steel, (0, sy * 6.25, 15.3), (9.2, 0.65, 0.35))
        box(steel, (0, sy * 6.25, 13.7), (9.2, 0.65, 0.35))
        box(glow, (0, sy * 4.4, 24.0), (5.8, 0.32, 1.0))
        box(ochre, (0, sy * 7.6, 8.8), (14.5, 0.3, 0.5))
    # Armored crown deck + rotating-style radar dish + twin comms spires
    box(armor, (0, 0, 28.9), (9.8, 8.2, 1.0))
    cyl(steel, (0, 0, 29.4), (0, 0, 32.2), 1.6, 1.2, sides=10)
    # Angled dish assembly
    q = Matrix.Rotation(math.radians(-32), 3, "X").to_quaternion()
    box(zinc, (0, 1.2, 33.4), (6.4, 0.35, 4.2), q)
    box(ochre, (0, 1.0, 33.4), (6.6, 0.2, 0.45), q)
    for sx in (-3.6, 3.6):
        cyl(zinc, (sx, -1.8, 29.4), (sx, -1.8, 38.5), 0.32, 0.10, sides=8)
        cyl(glow, (sx, -1.8, 38.2), (sx, -1.8, 39.0), 0.34, 0.34, sides=8)


# ==============================================================================
# 4. SM_WarBlastFurnace (44 m heavy smelting / plasma blast-furnace tower)
# ==============================================================================
def build_blast_furnace():
    # Heavy concrete & steel furnace foundation block
    frustum(stone, (0, 0, 0), (16.0, 16.0), (13.4, 13.4), 6.5)
    # Cylindrical armored furnace vessel
    cyl(armor, (0, 0, 6.2), (0, 0, 18.0), 5.4, 4.6, sides=12)
    # Molten amber forge-core inspection grille
    for a in range(0, 360, 90):
        q = Matrix.Rotation(math.radians(a), 3, "Z").to_quaternion()
        box(glow, q @ Vector((0, 5.15, 11.2)), (3.4, 0.3, 4.2), q)
        for rx in (-1.1, 0.0, 1.1):
            box(steel, q @ Vector((rx, 5.3, 11.2)), (0.28, 0.32, 4.4), q)
    # Twin external coolant silos + heavy curved overhead pipes
    for sx in (-6.8, 6.8):
        cyl(rust, (sx, 0, 0.5), (sx, 0, 15.5), 2.1, 2.0, sides=10)
        cyl(steel, (sx, 0, 15.5), (sx, 0, 16.6), 2.2, 1.4, sides=10)
        girder(zinc, (sx, 0, 15.8), (sx * 0.48, 0, 17.5), 0.75, 0.75)
        girder(zinc, (sx, 0, 9.5), (sx * 0.65, 0, 9.5), 0.75, 0.75)
    # Tapered riveted smokestack rising to 44 m with hazard bands & glowing crown
    cyl(steel, (0, 0, 17.8), (0, 0, 42.5), 3.2, 2.0, sides=12)
    for z in (24.0, 31.0, 38.0):
        r = 3.2 - (z - 17.8) / 24.7 * 1.2 + 0.25
        cyl(ochre if z == 38.0 else zinc, (0, 0, z - 0.55), (0, 0, z + 0.55), r, r, sides=12)
    # Catwalk ring at z = 18.2 m
    box(steel, (0, 0, 18.2), (12.8, 12.8, 0.3))
    cyl(glow, (0, 0, 42.2), (0, 0, 44.0), 1.85, 1.65, sides=12)


# ==============================================================================
# 5. SM_WarGantryCrane (32 m heavy war-industry overhead gantry crane)
# ==============================================================================
def build_gantry_crane():
    # Four concrete rail footings + tapered cross-braced lattice legs
    span_x = 15.0
    span_y = 6.5
    top_z = 26.0
    for sx in (-1, 1):
        for sy in (-1, 1):
            bx, by = sx * span_x, sy * span_y
            tx, ty = sx * (span_x - 2.2), sy * (span_y - 2.4)
            frustum(stone, (bx, by, 0), (3.4, 3.4), (2.4, 2.4), 2.2)
            girder(rust, (bx, by, 2.0), (tx, ty, top_z), 0.72, 0.72)
        # Cross-bracing between front and back legs on each side
        for level in range(4):
            t0, t1 = level / 4.0, (level + 1) / 4.0
            a0 = Vector((sx * (span_x - 2.2 * t0), -span_y + 2.4 * t0, 2.0 + (top_z - 2.0) * t0))
            b0 = Vector((sx * (span_x - 2.2 * t0), span_y - 2.4 * t0, 2.0 + (top_z - 2.0) * t0))
            a1 = Vector((sx * (span_x - 2.2 * t1), -span_y + 2.4 * t1, 2.0 + (top_z - 2.0) * t1))
            b1 = Vector((sx * (span_x - 2.2 * t1), span_y - 2.4 * t1, 2.0 + (top_z - 2.0) * t1))
            girder(steel, a0, b1, 0.32)
            girder(steel, b0, a1, 0.32)
            girder(steel, a1, b1, 0.38)
    # Main twin truss bridge girder cantilevered across 38 m
    for sy in (-2.2, 2.2):
        box(armor, (0, sy, top_z + 1.4), (38.0, 0.9, 2.8))
        box(ochre, (0, sy, top_z + 2.95), (38.0, 0.95, 0.42))
    # Cross ties & top machinery house
    for x in range(-16, 17, 4):
        box(steel, (x, 0, top_z + 2.7), (0.45, 5.0, 0.45))
    box(rust, (2.5, 0, top_z + 4.4), (7.2, 5.2, 3.0))
    box(glow, (2.5, 2.68, top_z + 4.5), (4.6, 0.16, 0.75))
    # Suspended heavy lifting cables & armored hook block
    for sx in (-1.2, 1.2):
        cyl(zinc, (2.5 + sx, 0, top_z + 2.8), (2.5 + sx, 0, 12.0), 0.11, 0.11, sides=6)
    box(ochre, (2.5, 0, 11.4), (3.4, 1.8, 1.4))
    box(steel, (2.5, 0, 10.2), (1.2, 0.9, 1.2))


# ==============================================================================
# 6. SM_WarPowerPylon (26 m authentic tapered 4-leg lattice transmission pylon)
# ==============================================================================
def build_power_pylon():
    bot, top, h = 3.2, 1.0, 25.0
    corners_b = [(-bot, -bot, 1.2), (bot, -bot, 1.2), (bot, bot, 1.2), (-bot, bot, 1.2)]
    corners_t = [(-top, -top, h), (top, -top, h), (top, top, h), (-top, top, h)]
    for i in range(4):
        bx, by, _ = corners_b[i]
        frustum(stone, (bx, by, 0), (1.9, 1.9), (1.3, 1.3), 1.4)
        girder(steel, corners_b[i], corners_t[i], 0.28)
        j = (i + 1) % 4
        for lv in range(6):
            t0, t1 = lv / 6.0, (lv + 1) / 6.0
            p0 = Vector(corners_b[i]).lerp(Vector(corners_t[i]), t0)
            q0 = Vector(corners_b[j]).lerp(Vector(corners_t[j]), t0)
            p1 = Vector(corners_b[i]).lerp(Vector(corners_t[i]), t1)
            q1 = Vector(corners_b[j]).lerp(Vector(corners_t[j]), t1)
            girder(zinc, p0, q1, 0.14)
            girder(zinc, q0, p1, 0.14)
            girder(steel, p1, q1, 0.16)
    # Tapered cantilevered dual crossarm truss at z = 23.8 m (13.6 m wide along local X)
    box(steel, (0, 0, 23.8), (13.6, 0.75, 0.75))
    box(ochre, (0, 0, 24.25), (13.6, 0.82, 0.22))
    for sx in (-1, 1):
        girder(steel, (sx * 1.2, 0, 20.6), (sx * 6.4, 0, 23.7), 0.24)
        # Ceramic insulator strings at cable attach points (+/- 5.2 m)
        cyl(zinc, (sx * 5.2, 0, 23.6), (sx * 5.2, 0, 22.1), 0.24, 0.18, sides=8)
    # Top warning beacon
    cyl(steel, (0, 0, h), (0, 0, h + 1.4), 0.18, 0.12, sides=6)
    cyl(glow, (0, 0, h + 1.2), (0, 0, h + 1.8), 0.28, 0.28, sides=8)


# ==============================================================================
# 7. SM_WarArmoredHauler (14 m heavy 6-wheel armored convoy hauler)
# ==============================================================================
def build_armored_hauler():
    # Armored chassis frame
    box(steel, (0, 0, 1.65), (13.4, 3.8, 0.9))
    # Forward sloped armored cab (+X is forward)
    frustum(armor, (4.3, 0, 2.0), (4.4, 4.1), (3.4, 3.6), 2.6)
    box(glow, (6.15, 0, 3.4), (0.24, 2.8, 0.55))
    box(glow, (6.45, -1.3, 2.2), (0.22, 0.55, 0.35))
    box(glow, (6.45, 1.3, 2.2), (0.22, 0.55, 0.35))
    # Twin vertical exhaust stacks behind cab
    for sy in (-1.85, 1.85):
        cyl(zinc, (2.0, sy, 2.0), (2.0, sy, 5.2), 0.18, 0.16, sides=8)
    # Heavy armored cargo container with hazard stripes
    box(rust, (-2.2, 0, 3.55), (8.4, 4.0, 2.9))
    box(ochre, (-2.2, 0, 2.35), (8.52, 4.12, 0.38))
    for x in (-5.2, -2.2, 0.8):
        box(steel, (x, 0, 3.6), (0.45, 4.22, 3.05))
    # 6 massive armored bogie wheels
    for wx in (-4.8, -1.2, 4.2):
        for sy in (-1, 1):
            cyl(rubber, (wx, sy * 1.65, 1.2), (wx, sy * 2.45, 1.2), 1.2, 1.2, sides=14)
            cyl(zinc, (wx, sy * 2.42, 1.2), (wx, sy * 2.52, 1.2), 0.58, 0.58, sides=10)


def compile_meshes():
    for name, (vertices, faces) in batches.items():
        if not vertices:
            continue
        data = bpy.data.meshes.new(name)
        data.from_pydata(vertices, [], faces)
        data.update()
        obj = bpy.data.objects.new(name, data)
        scene.collection.objects.link(obj)
        obj.data.materials.append(materials[name])
        uv = data.uv_layers.new(name="UVMap")
        scale = repeat[name]
        for poly in data.polygons:
            n = poly.normal
            axis = max(range(3), key=lambda j: abs(n[j]))
            for corner in poly.loop_indices:
                p = data.vertices[data.loops[corner].vertex_index].co
                u, v = [(p.y, p.z), (p.x, p.z), (p.x, p.y)][axis]
                uv.data[corner].uv = (u / scale, v / scale)
        if name != glow:
            bevel = obj.modifiers.new("Machined radii", "BEVEL")
            bevel.width = 0.032 if name == stone else 0.018
            bevel.segments = 2
            bevel.affect = "EDGES"
            bevel.harden_normals = True
            obj.modifiers.new("Face normals", "WEIGHTED_NORMAL")


def export_gltf(stem):
    objects = [o for o in scene.objects if o.type == "MESH"]
    for obj in objects:
        obj.select_set(True)
    ctx = bpy.context
    for obj in objects:
        ctx.view_layer.objects.active = obj
        for modifier in list(obj.modifiers):
            bpy.ops.object.modifier_apply(modifier=modifier.name)
    ctx.view_layer.objects.active = objects[0]
    if len(objects) > 1:
        bpy.ops.object.join()
    asset = ctx.object
    world = asset.matrix_world.copy()
    asset.data.transform(world)
    asset.matrix_world = Matrix.Identity(4)
    asset.name = stem
    asset.data.name = stem
    bpy.ops.export_scene.gltf(
        filepath=str(ROOT / (stem + ".gltf")),
        export_format="GLTF_SEPARATE",
        export_texture_dir="Textures",
        use_selection=True,
        export_yup=True,
        export_extras=False,
        export_lights=False,
    )
    print(f"EXPORTED {stem}.gltf ({len(asset.data.polygons)} polys)")


ASSETS_TO_BUILD = [
    ("SM_WarBastionWall", build_bastion_wall),
    ("SM_WarWatchtower", build_watchtower),
    ("SM_WarCitadelSpire", build_citadel_spire),
    ("SM_WarBlastFurnace", build_blast_furnace),
    ("SM_WarGantryCrane", build_gantry_crane),
    ("SM_WarPowerPylon", build_power_pylon),
    ("SM_WarArmoredHauler", build_armored_hauler),
]

for stem, builder in ASSETS_TO_BUILD:
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for vertices, faces in batches.values():
        vertices.clear()
        faces.clear()
    builder()
    compile_meshes()
    export_gltf(stem)
