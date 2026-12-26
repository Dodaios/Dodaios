# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender 5 API for explicit Canopy deliveries. Also builds the offline ZIP."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import stat
import struct
import sys
import tempfile
import zipfile

MAX_TRIANGLES = 150_000
MAX_IMAGE = 24 * 1024 * 1024
MAX_PIXELS = 24_000_000
_CAPS = {"glb": 64 * 1024 * 1024, "png": MAX_IMAGE}
_CORNER = struct.Struct("<6f")


def _directory(folder):
    """Check the whole chain before writing, including Windows junctions."""
    if (
        not folder.is_absolute()
        or str(folder).startswith(("//", "\\\\"))
        or any(
            part == ".."
            or ":" in part
            or not part.isprintable()
            or (os.name == "nt" and part.endswith((" ", ".")))
            for part in folder.parts[1:]
        )
    ):
        raise ValueError("Choose an absolute local Canopy directory")
    if os.name == "nt":
        import ctypes

        if folder.is_reserved():
            raise ValueError("Choose a local directory for Canopy")
        if ctypes.windll.kernel32.GetDriveTypeW(folder.anchor) not in (2, 3, 6):
            raise ValueError("Choose a local drive for Canopy")
    chain = []
    for path in (*reversed(folder.parents), folder):
        info = path.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & 0x400
        ):
            raise ValueError(
                "Canopy needs a local directory without links or junctions"
            )
        chain.append((info.st_dev, info.st_ino))
    return chain


def _inbox(base):
    if base is None:
        local = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share"))
        base = local / "Dodaios" / "Canopy"
    tray = Path(base) / "Incoming"
    try:
        return tray, _directory(tray)
    except FileNotFoundError as exc:
        raise ValueError(
            "Open the local Canopy station once to create its inbox"
        ) from exc


def _publish(base, kind, write):
    """Write privately, then publish once without replacing an earlier delivery."""
    if kind not in _CAPS:
        raise ValueError("Choose a model or a print")
    tray, identity = _inbox(base)
    target = tray / (secrets.token_hex(16) + "." + kind)
    with tempfile.TemporaryDirectory(prefix=".canopy-", dir=tray) as stage:
        scratch = Path(stage)
        chain = _directory(scratch)
        if chain[:-1] != identity:
            raise OSError("The Canopy inbox changed")
        draft = scratch / (".pending-" + secrets.token_hex(12) + "." + kind)
        write(draft)
        if _directory(scratch) != chain:
            raise OSError("The Canopy inbox changed")
        before = draft.lstat()
        if (
            not stat.S_ISREG(before.st_mode)
            or getattr(before, "st_file_attributes", 0) & 0x400
            or before.st_nlink != 1
            or not 0 < before.st_size <= _CAPS[kind]
        ):
            raise ValueError(
                f"Expected a local {kind.upper()} up to {_CAPS[kind] >> 20} MiB"
            )
        with draft.open("r+b") as output:
            if not os.path.samestat(before, os.fstat(output.fileno())):
                raise OSError("The staged delivery changed")
            if kind == "png":
                header = output.read(24)
                if len(header) < 24 or not header.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError("Finish a still render before sending it")
                _check_pixels(*struct.unpack_from(">II", header, 16))
            output.seek(0)
            digest = hashlib.file_digest(output, "sha256").hexdigest()
            os.fsync(output.fileno())
        if _directory(scratch) != chain:
            raise OSError("The Canopy inbox changed")
        after = draft.lstat()
        if (
            not os.path.samestat(before, after)
            or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
            or after.st_nlink != 1
        ):
            raise OSError("The staged delivery changed")
        if os.name == "nt":
            draft.rename(target)
        else:
            os.link(draft, target, follow_symlinks=False)
    print(f"CANOPY_EXPORT {target.name} {digest}", flush=True)
    return target


def _factor(number):
    if not math.isfinite(number):
        raise ValueError("Choose finite material values")
    return min(1.0, max(0.0, number))


def _finish(material):
    """Prefer a direct Principled surface. Linked inputs use viewport factors."""
    if material is None:
        return (0.5, 0.5, 0.5, 0.4, 0.0)
    rgb = material.diffuse_color[:3]
    roughness, metallic = material.roughness, material.metallic
    tree = material.node_tree
    output = tree.get_output_node("ALL") if tree else None
    if output:
        links = output.inputs["Surface"].links
        shader = links[0].from_node if links else None
        if shader and shader.type == "BSDF_PRINCIPLED":
            inputs = shader.inputs
            if not inputs["Base Color"].is_linked:
                rgb = inputs["Base Color"].default_value[:3]
            if not inputs["Roughness"].is_linked:
                roughness = inputs["Roughness"].default_value
            if not inputs["Metallic"].is_linked:
                metallic = inputs["Metallic"].default_value
    return tuple(map(_factor, (*rgb, roughness, metallic)))


class _Primitive:
    """One interleaved triangle stream per unique physical finish."""

    def __init__(self):
        self.data = bytearray()
        self.low = [math.inf] * 3
        self.high = [-math.inf] * 3

    def add(self, position, normal):
        # Blender Z up to glTF Y up, preserving handedness.
        xyz = position.x, position.z, -position.y
        for axis, value in enumerate(xyz):
            if not abs(value) <= 1e12:
                raise ValueError("Check object positions and scale")
            self.low[axis] = min(self.low[axis], value)
            self.high[axis] = max(self.high[axis], value)
        if not 0.99 < normal.length_squared < 1.01:
            raise ValueError("Recalculate invalid mesh normals")
        self.data.extend(_CORNER.pack(*xyz, normal.x, normal.z, -normal.y))


def _encode(groups):
    if not groups:
        raise ValueError("Select meshes with nonempty triangle faces")
    primitives, materials, views, accessors = [], [], [], []
    binary = bytearray()
    for i, (finish, batch) in enumerate(groups.items()):
        index = len(accessors)
        primitives.append(
            {
                "attributes": {"POSITION": index, "NORMAL": index + 1},
                "material": i,
                "mode": 4,
            }
        )
        materials.append(
            {
                "pbrMetallicRoughness": {
                    "baseColorFactor": [*finish[:3], 1.0],
                    "roughnessFactor": finish[3],
                    "metallicFactor": finish[4],
                }
            }
        )
        views.append(
            {
                "buffer": 0,
                "byteOffset": len(binary),
                "byteLength": len(batch.data),
                "byteStride": _CORNER.size,
                "target": 34962,
            }
        )
        accessor = {
            "bufferView": i,
            "componentType": 5126,
            "type": "VEC3",
            "count": len(batch.data) // _CORNER.size,
        }
        accessors.append(dict(accessor, min=batch.low, max=batch.high))
        accessors.append(dict(accessor, byteOffset=12))
        binary.extend(batch.data)
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": primitives}],
        "materials": materials,
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": views,
        "accessors": accessors,
    }
    text = json.dumps(document, separators=(",", ":"), allow_nan=False).encode("ascii")
    text += b" " * (-len(text) % 4)
    return b"".join(
        (
            struct.pack(
                "<4sIII4s", b"glTF", 2, 28 + len(text) + len(binary), len(text), b"JSON"
            ),
            text,
            struct.pack("<I4s", len(binary), b"BIN\0"),
            binary,
        )
    )


def model_glb(objects=None):
    """Encode evaluated meshes in the current view layer without changing selection."""
    import bpy

    context = bpy.context
    context.view_layer.update()
    graph = context.evaluated_depsgraph_get()
    groups = {}
    count = 0
    selected = context.selected_objects if objects is None else objects
    for original in selected:
        if original.type != "MESH":
            continue
        if original.mode != "OBJECT":
            raise ValueError("Switch the selected meshes to Object Mode")
        obj = original.evaluated_get(graph)
        world = obj.matrix_world
        linear = world.to_3x3()
        determinant = linear.determinant()
        if not math.isfinite(determinant) or determinant == 0:
            raise ValueError("Remove zero scale from the selected meshes")
        normal_matrix = linear.inverted().transposed()
        reverse = determinant < 0
        mesh = obj.to_mesh()
        try:
            mesh.calc_loop_triangles()
            count += len(mesh.loop_triangles)
            if count > MAX_TRIANGLES:
                raise ValueError(
                    "Reduce the selection to 150,000 triangles after modifiers"
                )
            slots = obj.material_slots
            finishes = {}
            normals = mesh.corner_normals
            for tri in mesh.loop_triangles:
                if tri.area <= 0:
                    continue
                loops = tuple(reversed(tri.loops)) if reverse else tri.loops
                points = [
                    world @ mesh.vertices[mesh.loops[i].vertex_index].co for i in loops
                ]
                a, b, c = points
                if (b - a).cross(c - a).length_squared == 0:
                    raise ValueError(
                        "Move geometry closer to the origin or increase its scale"
                    )
                slot = tri.material_index
                if slot not in finishes:
                    mat = slots[slot].material if slot < len(slots) else None
                    finish = _finish(mat)
                    if finish not in groups:
                        if len(groups) >= 2048:
                            raise ValueError(
                                "Use up to 2,048 distinct material finishes"
                            )
                        groups[finish] = _Primitive()
                    finishes[slot] = groups[finish]
                stream = finishes[slot]
                for loop, point in zip(loops, points):
                    normal = normal_matrix @ normals[loop].vector
                    stream.add(point, normal.normalized())
        finally:
            obj.to_mesh_clear()
    return _encode(groups)


def send_selection(objects=None, *, base=None):
    """Deliver one GLB. An explicit iterable restricts an agent to its own meshes."""

    def write(path):
        data = model_glb(objects)
        with path.open("xb") as file:
            file.write(data)

    return _publish(base, "glb", write)


def _check_pixels(width, height):
    if (
        min(width, height) < 2
        or max(width, height) > 16384
        or width * height > MAX_PIXELS
    ):
        raise ValueError(
            "Finish a still render between 2 x 2 and 24 MP, up to 16,384 px per side"
        )


def send_render(*, base=None):
    """Explicitly print the current Render Result. Never trigger a render."""
    import bpy

    def write(path):
        if bpy.app.is_job_running("RENDER"):
            raise ValueError("Wait for the current render to finish")
        image = bpy.data.images.get("Render Result")
        if not image or image.type != "RENDER_RESULT":
            raise ValueError("Finish a still render before sending it")
        # Blender 5 can report has_data=False and (0, 0) after a CPU render.
        # Check the final PNG dimensions again at the actual publication boundary.
        if all(image.size):
            _check_pixels(*image.size)
        scene = bpy.context.scene
        # A Render Result belongs to its original scene in Blender 5. Use its
        # full view transform, including color curves, and restore output options.
        if scene.render.use_multiview:
            raise ValueError("Choose a single view for a Canopy print")
        settings = scene.render.image_settings
        options = {
            "media_type": "IMAGE",
            "file_format": "PNG",
            "color_mode": "RGBA",
            "color_depth": "8",
            "compression": 85,
        }
        saved = {field: getattr(settings, field) for field in options}
        stamp = scene.render.use_stamp
        try:
            for field, value in options.items():
                if getattr(settings, field) != value:
                    setattr(settings, field, value)
            scene.render.use_stamp = False
            image.save_render(filepath=str(path), scene=scene)
        finally:
            scene.render.use_stamp = stamp
            for field, value in saved.items():
                if getattr(settings, field) != value:
                    setattr(settings, field, value)

    return _publish(base, "png", write)


def build_package(destination):
    """Create a byte-stable, dependency-free install archive."""
    directory = Path(__file__).parent
    destination = Path(destination)
    destination.parent.mkdir(exist_ok=True, parents=True)
    with zipfile.ZipFile(destination, "x") as archive:
        for name in ("blender_manifest.toml", "__init__.py", "blender_delivery.py"):
            data = (directory / name).read_bytes().replace(b"\r\n", b"\n")
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return destination


def main(argv):
    cli = argparse.ArgumentParser(description=__doc__)
    action = cli.add_mutually_exclusive_group(required=True)
    action.add_argument("--selection", action="store_true", help="Send selected meshes")
    action.add_argument(
        "--render-result", action="store_true", help="Send a completed render"
    )
    action.add_argument(
        "--package", type=Path, help="Build an install ZIP at a new path"
    )
    cli.add_argument(
        "--base", type=Path, help="Absolute local Canopy root containing Incoming"
    )
    args = cli.parse_args(argv)
    if args.package:
        print(build_package(args.package))
    else:
        action = send_selection if args.selection else send_render
        action(base=args.base)


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:])
