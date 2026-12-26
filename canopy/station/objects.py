"""Bounded in-memory import of static geometry for the Canopy inspection table.

No external reads, image decoders, scripts or material libraries. glTF uses
Y-up, OBJ uses the table's Blender Z-up coordinates. Output follows the CNY7
left-handed centimeter convention, including its unchanged triangle order.
"""

from __future__ import annotations

import io
import json
import math
import os
import re
import struct
import tempfile
from array import array
from functools import lru_cache
from pathlib import Path
from typing import Any

MAX_BYTES = 64 * 1024 * 1024
MAX_TRIANGLES = 150_000
_MAX_VERTICES = 3 * MAX_TRIANGLES
_MAX_JSON = 4 * 1024 * 1024
_MAX_NODES = 4096
_MAX_VALUE = 1e12
_FIT = (2.0, 4.78, 1.65)
_VERTEX = struct.Struct("<3f3h6Bf")
_U32 = struct.Struct("<I")
_DEFAULT = bytes((180, 180, 180, 0, 100, 0))
_Y_UP = (1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0)
Vec = tuple[float, float, float]
Matrix = tuple[float, ...]


class ModelError(ValueError):
    """Fixed codes only. No untrusted text is returned to the caller."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _check(condition: Any, code: str = "invalid_geometry") -> None:
    if not condition:
        raise ModelError(code)


def _number(value: Any) -> float:
    _check(type(value) in (float, int) and abs(value) <= _MAX_VALUE, "invalid_number")
    return float(value)


def _integer(value: Any, high: int, low: int = 0) -> int:
    _check(type(value) is int and low <= value <= high, "invalid_range")
    return value


def _sub(a: Vec, b: Vec) -> Vec:
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


def _cross(a: Vec, b: Vec) -> Vec:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _unit(a: Vec) -> Vec:
    length = math.hypot(*a)
    _check(length > 0 and math.isfinite(length), "invalid_normal")
    return a[0] / length, a[1] / length, a[2] / length


def _point(m: Matrix, p: Vec) -> Vec:
    x, y, z = p
    values = (
        m[0] * x + m[1] * y + m[2] * z + m[3],
        m[4] * x + m[5] * y + m[6] * z + m[7],
        m[8] * x + m[9] * y + m[10] * z + m[11],
    )
    _check(all(abs(v) <= _MAX_VALUE for v in values), "invalid_position")
    return values


def _compose(a: Matrix, b: Matrix) -> Matrix:
    # Compact row-major affine matrices. The implicit fourth row is 0,0,0,1.
    result = tuple(
        a[i] * b[j]
        + a[i + 1] * b[j + 4]
        + a[i + 2] * b[j + 8]
        + (a[i + 3] if j == 3 else 0)
        for i in (0, 4, 8)
        for j in range(4)
    )
    _check(all(abs(v) <= _MAX_VALUE for v in result), "invalid_transform")
    return result


def _normal_matrix(m: Matrix) -> tuple[Matrix, bool]:
    """The inverse transpose, up to a positive scale removed by normalization."""
    a, b, c = ((m[i], m[i + 4], m[i + 8]) for i in range(3))
    u, v, w = _cross(b, c), _cross(c, a), _cross(a, b)
    det = sum(x * y for x, y in zip(a, u))
    _check(
        abs(det) > 1e-12 * math.hypot(*a) * math.hypot(*b) * math.hypot(*c),
        "singular_transform",
    )
    sign = -1 if det < 0 else 1
    largest = max(abs(value) for col in (u, v, w) for value in col)
    return tuple(
        sign * value / largest for i in range(3) for value in (u[i], v[i], w[i], 0)
    ), det < 0


class _Geometry:
    """Store corners in bounded numeric arrays before uniform fitting."""

    def __init__(self):
        self.corners = array("d")
        self.colors = bytearray()
        self.low = [math.inf] * 3
        self.high = [-math.inf] * 3
        self.triangles = 0
        self.skipped = 0
        self.fallback = False
        self.textures = False
        self.alpha = False
        self.materials: set[bytes] = set()

    def add(
        self, points: list[Vec], normals: list[Vec] | None, material: bytes
    ) -> None:
        _check(self.triangles + self.skipped < MAX_TRIANGLES, "triangle_limit")
        a, b, c = points
        face = _cross(_sub(b, a), _sub(c, a))
        if not math.hypot(*face):
            self.skipped += 1
            return
        if normals is None:
            normals = [_unit(face)] * 3
        for p, n in zip(points, normals):
            for i, value in enumerate(p):
                self.low[i] = min(self.low[i], value)
                self.high[i] = max(self.high[i], value)
            self.corners.extend(p)
            self.corners.extend(n)
        self.colors.extend(material)
        self.materials.add(material)
        self.triangles += 1

    def save(self, suffix: str, dest: Path) -> dict[str, Any]:
        _check(self.triangles, "empty_geometry")
        spans = [b - a for a, b in zip(self.low, self.high)]
        _check(max(spans) > 1e-12, "invalid_scale")
        scale = min(limit / size for limit, size in zip(_FIT, spans) if size > 0)
        cm = scale * 100
        x0, y0 = (self.low[i] + spans[i] / 2 for i in range(2))
        points: dict[bytes, int] = {}
        indices = bytearray()
        data = self.corners
        for face in range(self.triangles):
            color = self.colors[face * 6 : face * 6 + 6]
            for at in (face * 18, face * 18 + 6, face * 18 + 12):
                x, y, z, nx, ny, nz = data[at : at + 6]
                vertex = _VERTEX.pack(
                    (x - x0) * cm,
                    (y0 - y) * cm,
                    (z - self.low[2]) * cm,
                    round(nx * 32767),
                    round(-ny * 32767),
                    round(nz * 32767),
                    *color,
                    0.0,
                )
                indices.extend(_U32.pack(points.setdefault(vertex, len(points))))
        group = {
            "name": "Model",
            "glass": False,
            "vertices": len(points),
            "indices": self.triangles * 3,
            "instances": [{"node": -1, "t": [0, 0, 0, 0, 0, 0, 1, 1, 1, 1]}],
        }
        header = json.dumps(
            {"tag": "inspection", "groups": [group], "anchors": {}, "nodes": []},
            separators=(",", ":"),
            allow_nan=False,
        ).encode("ascii")
        dest.parent.mkdir(parents=True, exist_ok=True)
        temp = tempfile.NamedTemporaryFile(dir=dest.parent, delete=False)
        path = Path(temp.name)
        try:
            with temp as stream:
                stream.write(struct.pack("<4sI", b"CNY7", len(header)))
                stream.write(header)
                stream.writelines(points)
                stream.write(indices)
            # Publish only a complete file and never replace someone else's path.
            if os.name == "nt":
                path.rename(dest)
            else:
                os.link(path, dest)
        finally:
            path.unlink(missing_ok=True)
        width, length, height = (round(size * scale, 6) for size in spans)
        return {
            "format": suffix,
            "triangles": self.triangles,
            "vertices": len(points),
            "width": width,
            "length": length,
            "height": height,
            "materials": len(self.materials),
            "fallback": self.fallback,
            "textures_ignored": self.textures,
            "alpha_ignored": self.alpha,
            "skipped": self.skipped,
        }


def _unique(pairs: list[tuple[str, Any]]) -> dict:
    item = {}
    for key, value in pairs:
        _check(
            key not in item and key.lower() not in ("uri", "url"),
            "invalid_or_external_field",
        )
        item[key] = value
    return item


def _invalid_constant(_: str) -> None:
    raise ModelError("invalid_number")


def _list(value: Any, limit: int = 16384) -> list:
    _check(isinstance(value, list) and len(value) <= limit, "invalid_array")
    return value


def _dict(value: Any) -> dict:
    _check(isinstance(value, dict), "invalid_object")
    return value


def _entry(items: list, index: Any) -> dict:
    return _dict(items[_integer(index, len(items) - 1)])


def _vector(value: Any, count: int) -> tuple[float, ...]:
    _check(isinstance(value, list) and len(value) == count, "invalid_vector")
    return tuple(_number(v) for v in value)


def _transform(node: dict) -> Matrix:
    if "matrix" in node:
        _check(
            not any(key in node for key in ("translation", "scale", "rotation")),
            "ambiguous_transform",
        )
        matrix = _vector(node["matrix"], 16)
        _check(matrix[3::4] == (0, 0, 0, 1), "invalid_transform")
        return tuple(matrix[row + 4 * col] for row in range(3) for col in range(4))
    a, b, c = _vector(node.get("scale", [1, 1, 1]), 3)
    tx, ty, tz = _vector(node.get("translation", [0, 0, 0]), 3)
    q = _vector(node.get("rotation", [0, 0, 0, 1]), 4)
    length = math.hypot(*q)
    _check(abs(length - 1) < 0.001, "invalid_rotation")
    x, y, z, w = (v / length for v in q)
    return (
        (1 - 2 * (y * y + z * z)) * a,
        2 * (x * y - z * w) * b,
        2 * (x * z + y * w) * c,
        tx,
        2 * (x * y + z * w) * a,
        (1 - 2 * (x * x + z * z)) * b,
        2 * (y * z - x * w) * c,
        ty,
        2 * (x * z - y * w) * a,
        2 * (y * z + x * w) * b,
        (1 - 2 * (x * x + y * y)) * c,
        tz,
    )


def _instances(doc: dict, meshes: list):
    nodes = _list(doc.get("nodes", []), _MAX_NODES)
    scenes = _list(doc.get("scenes", []), _MAX_NODES)
    if not nodes and not scenes:
        _check("scene" not in doc, "invalid_scene")
        for mesh in meshes:
            yield _dict(mesh), _Y_UP
        return
    parents = set()
    for node in nodes:
        _check("skin" not in _dict(node) and "weights" not in node, "animated_model")
        for child in _list(node.get("children", []), _MAX_NODES):
            _entry(nodes, child)
            _check(child not in parents, "shared_child")
            parents.add(child)
    roots = [i for i in range(len(nodes)) if i not in parents]
    if scenes:
        scene = _entry(scenes, doc.get("scene", 0))
        chosen = _list(scene.get("nodes", []), _MAX_NODES)
        for index in chosen:
            _entry(nodes, index)
            _check(index not in parents, "invalid_scene")
        _check(len(set(chosen)) == len(chosen), "invalid_scene")
    else:
        _check("scene" not in doc, "invalid_scene")
        chosen = roots
    selected = set(chosen)
    stack = [(i, _Y_UP, i in selected, 1) for i in reversed(roots)]
    visited = 0
    while stack:
        index, parent, visible, depth = stack.pop()
        _check(depth <= 128, "scene_too_deep")
        node = nodes[index]
        visited += 1
        world = _compose(parent, _transform(node))
        if "mesh" in node:
            mesh = _entry(meshes, node["mesh"])
            if visible:
                yield mesh, world
        for child in reversed(node.get("children", [])):
            stack.append((child, world, visible, depth + 1))
    _check(visited == len(nodes), "cyclic_scene")


class _Accessor:
    def __init__(self, doc: dict, data: memoryview, index: Any, role: str):
        item = _entry(_list(doc["accessors"]), index)
        _check(
            "sparse" not in item and item.get("normalized", False) is False,
            "unsupported_accessor",
        )
        view = _entry(_list(doc["bufferViews"]), item["bufferView"])
        component = _integer(item["componentType"], 5126)
        if role == "indices":
            _check(
                item["type"] == "SCALAR" and component in (5121, 5123, 5125),
                "invalid_indices",
            )
            _check("byteStride" not in view, "invalid_stride")
            layout = {5121: "<B", 5123: "<H", 5125: "<I"}[component]
        else:
            _check(item["type"] == "VEC3" and component == 5126, "unsupported_accessor")
            layout = "<3f"
        self.data = data
        self.decoder = struct.Struct(layout)
        self.count = _integer(item["count"], _MAX_VERTICES, 1)
        self.stride = view.get("byteStride", self.decoder.size)
        offset = _integer(item.get("byteOffset", 0), view["byteLength"])
        self.start = view.get("byteOffset", 0) + offset
        align = min(self.decoder.size, 4)
        _check(
            self.stride >= self.decoder.size
            and self.start % align == offset % align == 0,
            "invalid_stride",
        )
        _check(
            offset + (self.count - 1) * self.stride + self.decoder.size
            <= view["byteLength"],
            "invalid_range",
        )

    def get(self, index: int) -> tuple:
        _check(0 <= index < self.count, "invalid_index")
        return self.decoder.unpack_from(self.data, self.start + index * self.stride)

    def mapped(self, matrix: Matrix, indexed: bool, normal: bool = False):
        # A small local cache avoids redoing the same transform for adjacent
        # triangles. Unindexed primitives never reuse a corner.
        def transformed(index: int) -> Vec:
            value = _point(matrix, self.get(index))
            return _unit(value) if normal else value

        return lru_cache(maxsize=8192)(transformed) if indexed else transformed


def _material(primitive: dict, doc: dict, geometry: _Geometry) -> bytes:
    if "material" not in primitive:
        geometry.fallback = True
        return _DEFAULT
    material = _entry(_list(doc.get("materials", [])), primitive["material"])
    pbr = _dict(material.get("pbrMetallicRoughness", {}))
    for obj, key in (
        (pbr, "baseColorTexture"),
        (pbr, "metallicRoughnessTexture"),
        (material, "normalTexture"),
        (material, "occlusionTexture"),
        (material, "emissiveTexture"),
    ):
        if key in obj:
            _entry(_list(doc.get("textures", [])), _dict(obj[key])["index"])
            geometry.textures = True
    rough = _number(pbr.get("roughnessFactor", 1))
    metal = _number(pbr.get("metallicFactor", 1))
    _check(0 <= rough <= 1 and 0 <= metal <= 1, "invalid_material")
    if "baseColorFactor" in pbr:
        rgba = _vector(pbr["baseColorFactor"], 4)
        _check(all(0 <= v <= 1 for v in rgba), "invalid_color")
        rgb = tuple(round(math.sqrt(v) * 255) for v in rgba[:3])
        geometry.alpha |= rgba[3] < 1
    else:
        geometry.fallback = True
        rgb = _DEFAULT[:3]
    geometry.alpha |= material.get("alphaMode", "OPAQUE") != "OPAQUE"
    return bytes((*rgb, 0, round(rough * 255), round(metal * 255)))


def _glb(blob: bytes, geometry: _Geometry) -> None:
    _check(len(blob) >= 28, "invalid_glb")
    magic, version, size, n, chunk = struct.unpack_from("<4sIII4s", blob)
    _check(magic == b"glTF" and version == 2 and size == len(blob), "invalid_glb")
    _check(
        chunk == b"JSON" and n % 4 == 0 and n <= _MAX_JSON and n + 28 <= size,
        "invalid_json_chunk",
    )
    nbin, kind = struct.unpack_from("<I4s", blob, n + 20)
    _check(
        kind == b"BIN\x00" and nbin % 4 == 0 and nbin + n + 28 == size,
        "invalid_bin_chunk",
    )
    text = blob[20 : 20 + n].decode("utf-8")
    _check(sum(text.count(c) for c in ",[{") < 250_000, "json_limit")
    doc = _dict(
        json.loads(
            text,
            object_pairs_hook=_unique,
            parse_constant=_invalid_constant,
            parse_float=_decimal,
        )
    )
    _check(_dict(doc["asset"]).get("version") == "2.0", "unsupported_glb")
    _check(not doc.get("skins") and not doc.get("animations"), "animated_model")
    _check(not doc.get("extensionsRequired"), "required_extension")
    buffers = _list(doc["buffers"], 1)
    _check(len(buffers) == 1, "invalid_buffers")
    length = _integer(_dict(buffers[0])["byteLength"], nbin, 1)
    _check(
        nbin - length <= 3 and not any(blob[n + 28 + length :]),
        "invalid_buffer_padding",
    )
    data = memoryview(blob)[n + 28 : n + 28 + length]
    views = _list(doc["bufferViews"])
    for view in views:
        _integer(_dict(view)["buffer"], 0)
        start = _integer(view.get("byteOffset", 0), length)
        _integer(view["byteLength"], length - start, 1)
        _check(not view.get("extensions"), "unsupported_compression")
        if "byteStride" in view:
            _check(_integer(view["byteStride"], 252, 4) % 4 == 0, "invalid_stride")
    images = _list(doc.get("images", []))
    for image in images:
        _entry(views, _dict(image)["bufferView"])
        _check(
            image.get("mimeType") in ("image/png", "image/jpeg", "image/webp"),
            "unsupported_image",
        )
    for texture in _list(doc.get("textures", [])):
        _entry(images, _dict(texture)["source"])
    meshes = _list(doc["meshes"])
    expanded = 0
    for mesh, world in _instances(doc, meshes):
        normal_matrix, mirrored = _normal_matrix(world)
        primitives = _list(mesh["primitives"])
        _check(primitives and not mesh.get("weights"), "unsupported_mesh")
        for primitive in primitives:
            _check(
                _dict(primitive).get("mode", 4) == 4 and "targets" not in primitive,
                "triangles_only",
            )
            attributes = _dict(primitive["attributes"])
            positions = _Accessor(doc, data, attributes["POSITION"], "position")
            normals = (
                _Accessor(doc, data, attributes["NORMAL"], "normal")
                if "NORMAL" in attributes
                else None
            )
            indices = (
                _Accessor(doc, data, primitive["indices"], "indices")
                if "indices" in primitive
                else None
            )
            _check(
                normals is None or normals.count == positions.count,
                "mismatched_normals",
            )
            count = indices.count if indices else positions.count
            _check(count % 3 == 0, "invalid_triangles")
            expanded += count // 3
            _check(expanded <= MAX_TRIANGLES, "triangle_limit")
            color = _material(primitive, doc, geometry)
            point = positions.mapped(world, indices is not None)
            direction = (
                normals.mapped(normal_matrix, indices is not None, normal=True)
                if normals
                else None
            )
            for i in range(0, count, 3):
                order = (i, i + 2, i + 1) if mirrored else (i, i + 1, i + 2)
                ids = [indices.get(j)[0] if indices else j for j in order]
                coords = [point(j) for j in ids]
                directions = [direction(j) for j in ids] if direction else None
                geometry.add(coords, directions, color)


_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_INDEX = re.compile(r"[+-]?[0-9]{1,9}")


def _decimal(token: str) -> float:
    _check(len(token) <= 64 and _DECIMAL.fullmatch(token), "invalid_number")
    return _number(float(token))


def _obj_index(token: str, count: int) -> int:
    _check(_INDEX.fullmatch(token), "invalid_index")
    index = int(token)
    value = index - 1 if index > 0 else count + index
    _check(0 <= value < count, "invalid_index")
    return value


def _corner(
    token: str, positions: int, normals: int, uv: int
) -> tuple[int, int | None]:
    fields = token.split("/")
    _check(len(fields) <= 3 and fields[-1], "invalid_corner")
    point = _obj_index(fields[0], positions)
    if len(fields) >= 2 and fields[1]:
        _obj_index(fields[1], uv)
    normal = _obj_index(fields[2], normals) if len(fields) == 3 else None
    return point, normal


def _turn(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _polygon(points: list[Vec], budget: list[int]):
    """Ear clipping in the polygon's dominant projection, preserving winding."""
    count = len(points)
    if count == 3:
        yield (0, 1, 2)
        return
    budget[0] -= count * count
    _check(budget[0] >= 0, "polygon_limit")
    fan = [_sub(p, points[0]) for p in points]
    faces = [_cross(fan[i], fan[i + 1]) for i in range(1, count - 1)]
    normal = tuple(math.fsum(n[i] for n in faces) for i in range(3))
    drop = max(range(3), key=lambda i: abs(normal[i]))
    sign = 1 if normal[drop] > 0 else -1
    _check(normal[drop] != 0, "invalid_polygon")
    xy = [(p[(drop + 1) % 3], p[(drop + 2) % 3]) for p in fan]
    _check(len(set(xy)) == count, "invalid_polygon")
    if count > 4:
        # Non-adjacent edges must not cross, including self-intersecting stars.
        for i in range(count):
            a, b = xy[i], xy[(i + 1) % count]
            for j in range(i + 2, count):
                if i == 0 and j == count - 1:
                    continue
                c, d = xy[j], xy[(j + 1) % count]
                if (
                    max(a[0], b[0]) < min(c[0], d[0])
                    or max(c[0], d[0]) < min(a[0], b[0])
                    or max(a[1], b[1]) < min(c[1], d[1])
                    or max(c[1], d[1]) < min(a[1], b[1])
                ):
                    continue
                _check(
                    _turn(a, b, c) * _turn(a, b, d) > 0
                    or _turn(c, d, a) * _turn(c, d, b) > 0,
                    "invalid_polygon",
                )
    remaining = list(range(count))
    while len(remaining) > 3:
        for i, current in enumerate(remaining):
            previous, following = remaining[i - 1], remaining[(i + 1) % len(remaining)]
            a, b, c = xy[previous], xy[current], xy[following]
            if sign * _turn(a, b, c) <= 0:
                continue
            budget[0] -= len(remaining)
            _check(budget[0] >= 0, "polygon_limit")
            if any(
                sign * _turn(a, b, p) >= 0
                and sign * _turn(b, c, p) >= 0
                and sign * _turn(c, a, p) >= 0
                for index in remaining
                if index not in (previous, current, following)
                for p in (xy[index],)
            ):
                continue
            yield previous, current, following
            del remaining[i]
            break
        else:
            raise ModelError("invalid_polygon")
    a, b, c = remaining
    _check(sign * _turn(xy[a], xy[b], xy[c]) > 0, "invalid_polygon")
    yield a, b, c


def _obj(blob: bytes, geometry: _Geometry) -> None:
    positions, normals = array("d"), array("d")
    uv = 0
    budget = [6_000_000]
    geometry.fallback = True
    for line, raw in enumerate(io.BytesIO(blob), 1):
        _check(line <= 1_500_000 and len(raw) <= 65536, "obj_limit")
        if line == 1:
            raw = raw.removeprefix(b"\xef\xbb\xbf")
        text = raw.decode("utf-8").rstrip("\r\n").replace("\t", " ")
        _check(text.isprintable(), "invalid_obj")
        fields = text.partition("#")[0].split()
        if not fields:
            continue
        op, args = fields[0], fields[1:]
        if op == "v":
            _check(
                len(args) in (3, 4) and len(positions) < 3 * _MAX_VERTICES,
                "invalid_vertex",
            )
            w = _decimal(args[3]) if len(args) == 4 else 1.0
            _check(w != 0, "invalid_vertex")
            positions.extend(_number(_decimal(v) / w) for v in args[:3])
        elif op == "vn":
            _check(
                len(args) == 3 and len(normals) < 3 * _MAX_VERTICES, "invalid_normal"
            )
            normals.extend(_unit(tuple(_decimal(v) for v in args)))
        elif op == "vt":
            _check(1 <= len(args) <= 3 and uv < _MAX_VERTICES, "invalid_uv")
            for value in args:
                _decimal(value)
            uv += 1
        elif op == "f":
            _check(3 <= len(args) <= 512, "invalid_face")
            _check(
                geometry.triangles + geometry.skipped + len(args) - 2 <= MAX_TRIANGLES,
                "triangle_limit",
            )
            refs = [
                _corner(v, len(positions) // 3, len(normals) // 3, uv) for v in args
            ]
            _check(
                all((n is None) == (refs[0][1] is None) for _, n in refs),
                "mismatched_normals",
            )
            coords = [tuple(positions[3 * i : 3 * i + 3]) for i, _ in refs]
            directions = [
                tuple(normals[3 * n : 3 * n + 3]) for _, n in refs if n is not None
            ]
            for triangle in _polygon(coords, budget):
                geometry.add(
                    [coords[i] for i in triangle],
                    [directions[i] for i in triangle] if directions else None,
                    _DEFAULT,
                )
        elif op not in ("o", "g", "s", "usemtl"):
            # In particular, never follow material, link, include or shell records.
            raise ModelError("unsupported_obj_record")


def _stl(blob: bytes, geometry: _Geometry) -> None:
    """Binary or ASCII STL in table coordinates. Rebuild winding normals."""
    geometry.fallback = True
    records = _U32.unpack_from(blob, 80)[0] if len(blob) >= 84 else 0
    if records and len(blob) == 84 + 50 * records:
        _check(records <= MAX_TRIANGLES, "triangle_limit")
        for facet in struct.iter_unpack("<12fH", memoryview(blob)[84:]):
            values = [_number(x) for x in facet[3:12]]
            geometry.add([tuple(values[i : i + 3]) for i in (0, 3, 6)], None, _DEFAULT)
        return
    _check(blob[:128].lstrip().lower().startswith(b"solid"), "invalid_stl")
    stage = "begin"
    triangle = []
    solids = 0
    for lineno, line in enumerate(io.BytesIO(blob), 1):
        _check(len(line) <= 1024 and lineno < 1500000, "invalid_stl")
        words = line.decode("ascii").strip().lower().split()
        if not words:
            continue
        if stage == "begin" and words[0] == "solid":
            stage = "facet"
            solids += 1
        elif stage == "facet" and words[0] == "endsolid":
            stage = "begin"
        elif stage == "facet" and words[:2] == ["facet", "normal"] and len(words) == 5:
            for value in words[2:]:
                _decimal(value)
            stage = "loop"
        elif stage == "loop" and words == ["outer", "loop"]:
            stage = "vertex"
            triangle = []
        elif stage == "vertex" and words[0] == "vertex" and len(words) == 4:
            triangle.append(tuple(_decimal(n) for n in words[1:]))
            if len(triangle) == 3:
                stage = "endloop"
        elif stage == "endloop" and words == ["endloop"]:
            stage = "endfacet"
        elif stage == "endfacet" and words == ["endfacet"]:
            geometry.add(triangle, None, _DEFAULT)
            stage = "facet"
        else:
            raise ModelError("invalid_stl")
    _check(stage == "begin" and solids, "invalid_stl")


def import_model(blob: bytes, suffix: str, dest: Path) -> dict[str, Any]:
    """Convert one local upload to a fresh CNY7 file and return numeric metadata."""
    _check(isinstance(blob, bytes) and 0 < len(blob) <= MAX_BYTES, "invalid_size")
    _check(
        isinstance(suffix, str)
        and suffix.lower() in ("obj", ".obj", "glb", ".glb", "stl", ".stl"),
        "unsupported_type",
    )
    _check(
        isinstance(dest, Path)
        and dest.suffix.lower() == ".cny"
        and not str(dest).startswith(("\\\\", "//")),
        "invalid_destination",
    )
    fmt = suffix.lower().removeprefix(".")
    geometry = _Geometry()
    try:
        if fmt == "glb":
            _glb(blob, geometry)
        elif fmt == "stl":
            _stl(blob, geometry)
        else:
            _obj(blob, geometry)
        return geometry.save(fmt, dest)
    except ModelError:
        raise
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        ArithmeticError,
        RecursionError,
        struct.error,
    ):
        raise ModelError("invalid_model") from None
    except OSError:
        raise ModelError("write_failed") from None
