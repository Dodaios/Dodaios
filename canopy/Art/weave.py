"""Compile evaluated Blender geometry into indexed material/instance streams."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import struct
import sys
import time

import bpy
import numpy as np
from mathutils import Matrix

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
BIN = HERE.parent / "Saved" / "Scene"
KINDS = (
    "paint",
    "metal",
    "stone",
    "wood",
    "glass",
    "cloth",
    "leaf",
    "glow",
    "rubber",
    "bark",
    "water",
    "turf",
    "paper",
    "asphalt",
    "cedar",
    "sand",
)
DT = np.dtype(
    [
        ("pos", "<f4", 3),
        ("norm", "<i2", 3),
        ("color", "u1", 3),
        ("kind", "u1"),
        ("rough", "u1"),
        ("metal", "u1"),
        ("emit", "<f4"),
    ]
)
MT = np.dtype(DT.descr[2:])
assert DT.itemsize == 28 and MT.itemsize == 10


def pack_color(mat):
    if not mat:
        return (np.array((180, 180, 180), np.uint8), 0, 100, 0, 0.0)
    tag = mat.get("cp_kind", "paint")
    rgb = np.array(mat.diffuse_color[:3])
    rgb = np.rint(np.sqrt(np.clip(rgb, 0.0, 1.0)) * 255).astype(np.uint8)
    kind = KINDS.index(tag) if tag in KINDS else 0
    return (
        rgb,
        kind,
        round(255 * mat.roughness),
        round(255 * mat.metallic),
        float(mat.get("cp_glow", 0.0)),
    )


def transform(m):
    p, q, s = m.decompose()
    return [
        round(v, 7)
        for v in (p.x * 100, -p.y * 100, p.z * 100, -q.x, q.y, -q.z, q.w, s.x, s.y, s.z)
    ]


def fetch(seq, attr, dtype, n=1):
    a = np.empty(len(seq) * n, dtype=dtype)
    seq.foreach_get(attr, a)
    return a.reshape(-1, n) if n > 1 else a


def polygons(mesh):
    mesh.calc_loop_triangles()
    if not len(mesh.loop_triangles):
        return []
    pos = fetch(mesh.vertices, "co", np.float32, 3)
    sounding = mesh.attributes.get("cp_sounding")
    if sounding is not None:
        if sounding.domain != "POINT" or sounding.data_type != "FLOAT":
            raise ValueError(f"{mesh.name} requires vertex soundings")
        sounding = fetch(sounding.data, "value", np.float32)
        if not np.isfinite(sounding).all() or np.any(np.abs(sounding) > 16.001):
            raise ValueError(f"{mesh.name} has out-of-range soundings")
    pos *= np.array([100.0, -100.0, 100.0], dtype=np.float32)
    normals = fetch(mesh.corner_normals, "vector", np.float32, 3)
    normals[:, 1] *= -1.0
    idx = fetch(mesh.loop_triangles, "vertices", np.int32, 3)
    loops = fetch(mesh.loop_triangles, "loops", np.int32, 3)
    polys = fetch(mesh.loop_triangles, "polygon_index", np.int32)
    mats = fetch(mesh.polygons, "material_index", np.int32)[polys]
    table = np.array(
        [pack_color(mat) for mat in mesh.materials] or [pack_color(None)], dtype=MT
    )
    mats = np.clip(mats, 0, len(table) - 1)
    transparent = table["kind"][mats] == 4
    a, b, c = pos[idx[:, 0]], pos[idx[:, 1]], pos[idx[:, 2]]
    sizes = np.cross(b - a, c - a)
    good = (sizes * sizes).sum(axis=1) > 1.0e-13
    out = []
    for translucent in (False, True):
        mask = (transparent == translucent) & good
        if not mask.any():
            continue
        indexes = idx[mask].reshape(-1)
        n = normals[loops[mask].reshape(-1)]
        missing = np.sum(n * n, axis=1) < 0.25
        if missing.any():
            tri = -sizes[mask][np.flatnonzero(missing) // 3]
            n[missing] = tri / np.linalg.norm(tri, axis=1, keepdims=True)
        m = table[mats[mask]].repeat(3)
        rows = np.empty(len(indexes), dtype=DT)
        rows["pos"] = pos[indexes]
        rows["norm"] = np.rint(np.clip(n, -1.0, 1.0) * 32767.0).astype(np.int16)
        for k in MT.names:
            rows[k] = m[k]
        if sounding is not None:
            if not np.isin(m["kind"], (10, 11, 15)).all() or np.any(m["emit"]):
                raise ValueError(
                    f"{mesh.name} must use non-emitting water, turf or sand"
                )
            rows["emit"] = sounding[indexes]
        if not np.isfinite(rows["pos"]).all():
            raise ValueError(mesh.name)
        bits = rows.view("V28").reshape(-1)
        _, ix, imap = np.unique(bits, return_index=True, return_inverse=True)
        keys = np.argsort(ix)
        final = np.argsort(keys)[imap.reshape(-1)].astype("<u4")
        unique = rows[ix[keys]]
        out.append((translucent, unique, final))
    return out


def compile_scene(tag):
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    lib = {}
    groups = []
    data = []
    anchors = {}
    rigs = []
    transforms = []
    sizes = []
    joints = {}

    def classify(ob):
        if ob is None:
            return -1
        if ob in joints:
            return joints[ob]
        p = classify(ob.parent)
        roles = [
            (k[3:], str(ob[k])) for k in ("cp_joint", "cp_head", "cp_move") if k in ob
        ]
        if not roles:
            joints[ob] = p
            return p
        kind, name = roles[0]
        local = (
            transforms[p].inverted_safe() if p >= 0 else Matrix.Identity(4)
        ) @ ob.matrix_world
        idx = len(rigs)
        rigs.append(dict(role=kind, name=name, parent=p, t=transform(local)))
        transforms.append(ob.matrix_world.copy())
        joints[ob] = idx
        return idx

    for ob in bpy.context.scene.objects:
        node = classify(ob)
        if ob.type == "EMPTY":
            if node == -1 or "cp_move" in ob:
                anchors[ob.name] = dict(
                    t=transform(ob.matrix_world),
                    w=ob.get("cp_width", 0),
                    h=ob.get("cp_height", 0),
                )
            continue
        if ob.type not in {"MESH", "CURVE", "FONT", "SURFACE"}:
            continue
        if ob.hide_render and tag != "robots":
            continue
        identity = ob if ob.modifiers or ob.type != "MESH" else ob.data
        if identity not in lib:
            source = ob.evaluated_get(deps)
            mesh = source.to_mesh()
            lib[identity] = []
            if mesh is not None:
                for glass, points, indices in polygons(mesh):
                    ix = len(groups)
                    groups.append(
                        dict(
                            name=ob.data.name,
                            glass=glass,
                            vertices=len(points),
                            indices=len(indices),
                        )
                    )
                    lib[identity].append(ix)
                    data.extend((points.tobytes(), indices.tobytes()))
                    sizes.append(len(indices) // 3)
            source.to_mesh_clear()
        m = ob.matrix_world
        if node >= 0:
            m = transforms[node].inverted_safe() @ m
        t = transform(m)
        if any(abs(v) < 0.000001 for v in t[7:]):
            continue
        for ix in lib[identity]:
            groups[ix].setdefault("instances", []).append(dict(node=node, t=t))
    doc = dict(tag=tag, groups=groups, anchors=anchors, nodes=rigs)
    header = json.dumps(
        doc, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode()
    BIN.mkdir(exist_ok=True, parents=True)
    file = BIN / (tag + ".cny")
    with file.with_suffix(".tmp").open("wb") as stream:
        stream.write(struct.pack("<4sI", b"CNY7", len(header)))
        stream.write(header)
        for block in data:
            stream.write(block)
    file.with_suffix(".tmp").replace(file)
    print(
        tag,
        "MB",
        round(file.stat().st_size / 1e6, 2),
        "groups",
        len(groups),
        "unique tris",
        sum(sizes),
        "total tris",
        sum(n * len(g.get("instances", [])) for n, g in zip(sizes, groups)),
        "anchors",
        len(anchors),
        "nodes",
        len(rigs),
        flush=True,
    )
    print(
        "  dynamics",
        [(n["role"], n["name"]) for n in rigs if n["role"] != "joint"],
        flush=True,
    )
    print(
        "  marks",
        [
            k
            for k in anchors
            if not k.startswith(("Walk", "Seat", "Screen", "SideScreen"))
        ][:35],
        flush=True,
    )


def run():
    parts = sys.argv[sys.argv.index("--") + 1 :]
    for name in parts or ["campus", "stations", "robots"]:
        t = time.perf_counter()
        bpy.ops.wm.read_factory_settings(use_empty=True)
        part = importlib.import_module(name)
        part.build()
        compile_scene(name)
        print("  elapsed", round(time.perf_counter() - t, 2), flush=True)


if __name__ == "__main__":
    run()
