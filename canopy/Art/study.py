"""Physical design iterations, derived from the coupe's editable surface panels."""

import importlib
import sys
import bpy
import bmesh


def assemble(stage):
    # The same export pass may already have evaluated the master in a different
    # Blender scene. Reinitialize its authoring collections in the current one.
    sys.modules.pop("apex", None)
    car = importlib.import_module("apex")
    car.build()
    resin = bpy.data.materials.new("Cast epoxy")
    resin.diffuse_color = (0.746, 0.633, 0.461, 1.0)
    resin.metallic = 0.08
    resin.roughness = 0.413
    hot = bpy.data.materials.new("Temporary scaffolding")
    hot.diffuse_color = (1.0, 0.276, 0.033, 1.0)
    hot.metallic = 0.375
    hot.roughness = 0.244
    hot["cp_kind"] = "metal"
    hot["cp_glow"] = 1.04
    for part in bpy.context.scene.objects:
        if part.type != "MESH":
            continue
        if "cp_move" in part:
            del part["cp_move"]
        wheel = part.name.startswith(("Rim ", "06", "07"))
        if stage == 0 and not part.name.startswith(("01", "06", "07", "Rim ")):
            part.hide_render = True
        elif stage == 1 and not part.name.startswith(("01", "04", "06", "07", "Rim ")):
            part.hide_render = True
        elif stage == 2 and part.name.startswith("05"):
            part.hide_render = True
        elif stage == 2 and not wheel:
            for i in range(len(part.data.materials)):
                part.data.materials[i] = resin
        elif stage < 2 and part.name.startswith("01"):
            collapse = part.modifiers.new("Section", "DECIMATE")
            collapse.ratio = 0.064 if stage == 0 else 0.144
            collapse.use_collapse_triangulate = True
            wire = part.modifiers.new("Framework", "WIREFRAME")
            wire.thickness = 0.013 if stage == 0 else 0.011
            wire.use_even_offset = False
            wire.use_boundary = True
            for i in range(len(part.data.materials)):
                part.data.materials[i] = hot
            # Weld coincident edges created where the decimated shell meets
            # itself. A shared strut must have one continuous render surface.
            bpy.context.view_layer.update()
            deps = bpy.context.evaluated_depsgraph_get()
            mesh = bpy.data.meshes.new_from_object(part.evaluated_get(deps))
            part.modifiers.clear()
            bm = bmesh.new()
            bm.from_mesh(mesh)
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.000002)
            bmesh.ops.dissolve_degenerate(bm, edges=bm.edges[:], dist=0.0000001)
            bm.normal_update()
            for face in bm.faces:
                face.smooth = False
            bm.to_mesh(mesh)
            bm.free()
            part.data = mesh
        part.data.update()
    bpy.context.view_layer.update()
