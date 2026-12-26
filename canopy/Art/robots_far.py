"""Distant worker bodies for the same articulated rig used by robots.py.

Export with Art/weave.py -- robots_far. The renderer keeps the full badge meshes.
"""

from __future__ import annotations

from math import radians

import bpy
import numpy as np

import robots


def geometry(mesh):
    mesh.calc_loop_triangles()
    xyz = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    faces = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    slots = np.empty(len(faces), dtype=np.int32)
    mesh.vertices.foreach_get("co", xyz.ravel())
    mesh.loop_triangles.foreach_get("vertices", faces.ravel())
    mesh.loop_triangles.foreach_get("material_index", slots)
    return xyz, faces, slots


def protect(obj):
    """Keep the joint envelope and a real surface for every authored finish."""
    xyz, faces, slots = geometry(obj.data)
    a, b, c = xyz[faces].transpose(1, 0, 2)
    area = np.linalg.norm(np.cross(b - a, c - a), axis=1)
    # A thin band on a rotary bearing can otherwise vanish entirely. Lock
    # its largest triangle, leaving the adjacent edges free to collapse.
    samples = [np.argmax(area * (slots == slot)) for slot in np.unique(slots)]
    keep = np.unique(
        np.concatenate((faces[samples].ravel(), xyz.argmin(axis=0), xyz.argmax(axis=0)))
    )
    group = obj.vertex_groups.new(name="Finish and envelope")
    group.add(keep.tolist(), 1.0, "REPLACE")
    modifier = obj.modifiers.new("Distance simplification", "DECIMATE")
    modifier.decimate_type = "COLLAPSE"
    # The fingers need their separate pads. At the ankles, hips and collar the
    # closely stacked bearing rings carry most of the visible colour contrast.
    joint = obj.parent["cp_joint"].partition("_")[0]
    detailed = len(faces) <= 216 or joint in ("ankle", "pelvis", "neck")
    modifier.ratio = 0.30 if detailed else 0.20
    modifier.vertex_group = group.name
    modifier.invert_vertex_group = True
    modifier.use_collapse_triangulate = True
    return modifier, group, xyz.min(axis=0), xyz.max(axis=0)


def compact(mesh):
    """Drop isolated details that collapsed into two opposing coincident faces."""
    xyz, faces, slots = geometry(mesh)
    smooth = np.empty(len(faces), dtype=np.bool_)
    mesh.loop_triangles.foreach_get("use_smooth", smooth)
    _, indices, counts = np.unique(
        np.sort(faces, axis=1), axis=0, return_inverse=True, return_counts=True
    )
    live = counts[indices.ravel()] == 1
    vertices, remap = np.unique(faces[live].ravel(), return_inverse=True)
    return xyz[vertices], remap.reshape(-1, 3), slots[live], smooth[live]


def build():
    root = robots.build()
    parts = {}
    for obj in tuple(root.children_recursive):
        if obj.type != "MESH":
            continue
        if "cp_head" in obj.parent:
            # Keep the empty selectors so weave emits the identical node table.
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if not mesh.users:
                bpy.data.meshes.remove(mesh)
        else:
            parts[obj] = protect(obj)

    # Evaluate all joints together before changing any dependency graph inputs.
    graph = bpy.context.evaluated_depsgraph_get()
    reduced = {obj: compact(obj.evaluated_get(graph).data) for obj in parts}
    for obj, (modifier, group, low, high) in parts.items():
        mesh = obj.data
        xyz, faces, slots, smooth = reduced[obj]
        # Quadric collapse can put a new point just beyond a locked extreme.
        # Clip only those overshoots, without moving or rescaling the joint.
        np.clip(xyz, low, high, out=xyz)
        if not (
            np.array_equal(xyz.min(axis=0), low)
            and np.array_equal(xyz.max(axis=0), high)
        ):
            raise ValueError(f"Collapsed extremity on {mesh.name}")
        obj.modifiers.remove(modifier)
        obj.vertex_groups.remove(group)
        mesh.clear_geometry()
        mesh.from_pydata(xyz.tolist(), [], faces.tolist())
        mesh.polygons.foreach_set("material_index", slots)
        mesh.update()
        mesh.set_sharp_from_angle(angle=radians(61))
        mesh.polygons.foreach_set("use_smooth", smooth)
        mesh.update()
    bpy.context.view_layer.update()
    return root
