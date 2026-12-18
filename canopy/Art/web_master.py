"""Export the assembled Blender masters for the built-in player."""

import json
import sys
from math import pi
from pathlib import Path

import bpy
import master
import numpy as np
import weave
from master_sites import DISTRICTS
from mathutils import Matrix, Vector


def camera_view(camera):
    def point(depth):
        x, y, z = camera.matrix_world @ Vector((0, 0, -depth))
        return [round(v, 5) for v in (x, z, -y)]

    return dict(
        eye=point(0), target=point(camera.data.dof.focus_distance), lens=round(camera.data.lens, 5)
    )


def write_layer(path, objects):
    deps = bpy.context.evaluated_depsgraph_get()
    meshes, nodes, views, accessors = [], [], [], []
    library = {}
    basis = Matrix.Rotation(-pi / 2, 4, "X")

    def attribute(data, kind="VEC3", bounds=False):
        views.append(dict(buffer=0, byteOffset=stream.tell(), byteLength=data.nbytes))
        data.tofile(stream)
        entry = dict(
            bufferView=len(views) - 1,
            componentType=5125 if kind == "SCALAR" else 5126,
            count=len(data),
            type=kind,
        )
        if bounds:
            entry.update(min=data.min(axis=0).tolist(), max=data.max(axis=0).tolist())
        accessors.append(entry)
        return len(accessors) - 1

    with path.with_suffix(".bin").open("wb") as stream:
        for obj in objects:
            if obj.type not in {"MESH", "CURVE", "FONT", "SURFACE"} or obj.hide_render:
                continue
            key = obj if obj.modifiers or obj.type != "MESH" else obj.data
            if key not in library:
                source = obj.evaluated_get(deps)
                mesh = source.to_mesh()
                primitives = []
                for glass, points, indices in weave.polygons(mesh):
                    # Undo weave's conversion to Unreal centimetres and handedness.
                    xyz = points["pos"] * np.array([0.01, -0.01, 0.01], np.float32)
                    normal = points["norm"] / np.array([32767, -32767, 32767], np.float32)
                    rgb = (points["color"].astype(np.float32) / 255) ** 2
                    attrs = dict(
                        POSITION=attribute(xyz, bounds=True),
                        NORMAL=attribute(normal),
                        COLOR_0=attribute(rgb),
                    )
                    primitives.append(
                        dict(
                            attributes=attrs,
                            material=int(glass),
                            indices=attribute(indices, "SCALAR"),
                        )
                    )
                source.to_mesh_clear()
                library[key] = len(meshes) if primitives else None
                if primitives:
                    meshes.append(dict(primitives=primitives))
            if library[key] is not None:
                matrix = np.array(basis @ obj.matrix_world).T.flatten().tolist()
                nodes.append(dict(mesh=library[key], matrix=matrix))
        size = stream.tell()
    materials = [
        dict(
            doubleSided=True,
            alphaMode="BLEND" if glass else "OPAQUE",
            pbrMetallicRoughness=dict(
                baseColorFactor=[1, 1, 1, 0.16 if glass else 1],
                metallicFactor=0,
                roughnessFactor=0.8,
            ),
        )
        for glass in (False, True)
    ]
    result = dict(
        asset=dict(version="2.0"),
        scene=0,
        scenes=[dict(nodes=list(range(len(nodes))))],
        nodes=nodes,
        meshes=meshes,
        materials=materials,
        buffers=[dict(uri=path.name + ".bin", byteLength=size)],
        bufferViews=views,
        accessors=accessors,
    )
    path.with_suffix(".gltf").write_text(json.dumps(result), encoding="utf-8")
    print(path, len(nodes), len(meshes), size, flush=True)


def export(scene, cams, key, out):
    site = DISTRICTS[key]
    layers = {}
    for group in scene.collection.children:
        prefix = group.name[:2]
        if prefix in ("09", "99"):
            continue
        name = {
            "01": "apex",
            "02": "studio",
            "03": "loft" if key == "harbor" else "timber",
            "04": "garden",
            "07": "tug",
            "08": "port-crew" if key == "harbor" else "crew",
        }.get(prefix, key)
        layers.setdefault(name, []).extend(group.all_objects)
    metadata = dict(
        title=site.title,
        views={k: camera_view(v) for k, v in cams.items()},
        layers=list(layers),
        sun=site.sun,
    )
    (out / f"{key}.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    for name, objects in layers.items():
        if key == "redwood" or name in (key, "port-crew", "loft"):
            write_layer(out / name, objects)


if __name__ == "__main__":
    variant, folder = sys.argv[-2:]
    export(*master.assemble(variant), variant, Path(folder))
