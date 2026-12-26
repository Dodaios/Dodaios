"""Synthetic model uploads only. Never load a third-party file or a game."""

from __future__ import annotations

import json
import math
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from station import objects
from station.objects import ModelError, import_model


def glb(doc, data):
    text = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8")
    text += b" " * (-len(text) % 4)
    data = bytes(data) + b"\x00" * (-len(data) % 4)
    return (
        struct.pack(
            "<4sIII4s", b"glTF", 2, 28 + len(text) + len(data), len(text), b"JSON"
        )
        + text
        + struct.pack("<I4s", len(data), b"BIN\x00")
        + data
    )


def fixture(component=5123):
    binary = bytearray()
    for pos in [(0, 0, 0), (1, 0, 0), (0, 1, 1)]:
        binary.extend(struct.pack("<6f", *pos, 0, -math.sqrt(0.5), math.sqrt(0.5)))
    indices = struct.pack({5121: "<3B", 5123: "<3H", 5125: "<3I"}[component], 0, 1, 2)
    binary.extend(indices)
    return {
        "asset": {"version": "2.0", "generator": "PRIVATE_LABEL"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "PRIVATE_LABEL"}],
        "meshes": [
            {
                "name": "PRIVATE_LABEL",
                "primitives": [
                    {
                        "indices": 2,
                        "attributes": {"POSITION": 0, "NORMAL": 1},
                        "material": 0,
                    }
                ],
            }
        ],
        "materials": [
            {
                "name": "PRIVATE_LABEL",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [0.25, 0.04, 1.0, 0.4],
                    "metallicFactor": 0.8,
                    "roughnessFactor": 0.4,
                },
            }
        ],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteStride": 24, "byteLength": 72},
            {"buffer": 0, "byteOffset": 72, "byteLength": len(indices)},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "type": "VEC3", "count": 3},
            {
                "bufferView": 0,
                "componentType": 5126,
                "type": "VEC3",
                "byteOffset": 12,
                "count": 3,
            },
            {"bufferView": 1, "componentType": component, "type": "SCALAR", "count": 3},
        ],
    }, binary


def unpack(dest):
    raw = dest.read_bytes()
    magic, size = struct.unpack_from("<4sI", raw)
    if magic != b"CNY7":
        raise AssertionError("incorrect CNY header")
    doc = json.loads(raw[8 : 8 + size])
    (group,) = doc["groups"]
    offset = 8 + size
    end = offset + 28 * group["vertices"]
    vertices = list(struct.iter_unpack("<3f3h6Bf", raw[offset:end]))
    indices = struct.unpack("<" + str(group["indices"]) + "I", raw[end:])
    return doc, vertices, indices


def cross(a, b, c):
    x, y, z = [v - u for u, v in zip(a[:3], b[:3])]
    p, q, r = [v - u for u, v in zip(a[:3], c[:3])]
    return y * r - z * q, z * p - x * r, x * q - y * p


class ModelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dest = self.root / "example.cny"

    def assert_rejected(self, data, extension=".glb"):
        with self.assertRaises(ModelError) as error:
            import_model(data, extension, self.dest)
        self.assertRegex(str(error.exception), r"^[a-z_]+$")
        self.assertFalse(list(self.root.iterdir()))

    def test_interleaved_glb_color_winding_and_index_formats(self):
        for component in (5121, 5123, 5125):
            with self.subTest(component=component):
                doc, binary = fixture(component)
                dest = self.root / f"{component}.cny"
                stats = import_model(glb(doc, binary), ".GLB", dest)
                self.assertEqual((stats["vertices"], stats["triangles"]), (3, 1))
                self.assertEqual(
                    (stats["width"], stats["length"], stats["height"]),
                    (1.65, 1.65, 1.65),
                )
                self.assertTrue(stats["alpha_ignored"])
                self.assertFalse(stats["fallback"])
                header, vertices, indices = unpack(dest)
                self.assertEqual(header["nodes"], [])
                self.assertEqual(header["anchors"], {})
                self.assertFalse(header["groups"][0]["glass"])
                self.assertEqual(
                    header["groups"][0]["instances"],
                    [
                        {"node": -1, "t": [0, 0, 0, 0, 0, 0, 1, 1, 1, 1]},
                    ],
                )
                self.assertEqual(indices, (0, 1, 2))
                self.assertNotIn(b"PRIVATE_LABEL", dest.read_bytes())
                self.assertNotIn("PRIVATE_LABEL", repr(stats))
                self.assertEqual(vertices[0][6:], (128, 51, 255, 0, 102, 204, 0))
                self.assertEqual(vertices[2][:3], (-82.5, 82.5, 165.0))
                self.assertEqual(vertices[0][3:6], (0, 23170, -23170))

    def test_nested_matrix_nonuniform_scaling_rotation_and_mirror(self):
        doc, binary = fixture()
        q = math.sqrt(0.5)
        doc["nodes"] = [
            {"translation": [100, 25, -8], "rotation": [0, q, 0, q], "children": [1]},
            {"mesh": 0, "matrix": [-2, 0, 0, 0, 0, 3, 0, 0, 0, 0, 4, 0, 1, 2, 3, 1]},
        ]
        stats = import_model(glb(doc, binary), "glb", self.dest)
        self.assertEqual(
            (stats["width"], stats["length"], stats["height"]), (2, 1, 1.5)
        )
        _, vertices, indices = unpack(self.dest)
        ordered = [vertices[i] for i in indices]
        for got, expected in zip(
            ordered, [(-100, -50, 0), (100, -50, 150), (-100, 50, 0)]
        ):
            for value, target in zip(got[:3], expected):
                self.assertAlmostEqual(value, target, places=4)
            for value, target in zip(got[3:6], (0.6, 0, -0.8)):
                self.assertAlmostEqual(value / 32767, target, places=4)
        # CNY keeps source winding through the final handedness change.
        normal = cross(*ordered)
        self.assertLess(sum(a * b for a, b in zip(normal, ordered[0][3:6])), 0)

    def test_scene_selection_instancing_flat_normals_and_opaque_fallback(self):
        doc, binary = fixture()
        primitive = doc["meshes"][0]["primitives"][0]
        del (
            primitive["attributes"]["NORMAL"],
            primitive["indices"],
            primitive["material"],
        )
        doc["nodes"] += [
            {"mesh": 0, "translation": [0, 0, 9]},
            {"mesh": 0, "translation": [500, 0, 0]},
        ]
        doc["scenes"] = [{"nodes": [2]}, {"nodes": [0, 1]}]
        doc["scene"] = 1
        stats = import_model(glb(doc, binary), "glb", self.dest)
        self.assertEqual((stats["triangles"], stats["length"]), (2, 4.78))
        self.assertTrue(stats["fallback"])
        self.assertEqual(stats["width"], 0.478)
        _, vertices, indices = unpack(self.dest)
        self.assertEqual(len(indices), 6)
        self.assertEqual(vertices[0][3:6], (0, 23170, -23170))
        self.assertEqual(vertices[0][6:], (180, 180, 180, 0, 100, 0, 0))

    def test_material_boundaries_survive_combining_primitives(self):
        doc, binary = fixture()
        primitives = doc["meshes"][0]["primitives"]
        primitives.append({**primitives[0], "material": 1})
        doc["materials"].append(
            {
                "pbrMetallicRoughness": {
                    "baseColorFactor": [1, 0, 0, 1],
                    "roughnessFactor": 1,
                    "metallicFactor": 0,
                }
            }
        )
        stats = import_model(glb(doc, binary), ".glb", self.dest)
        self.assertEqual(stats["materials"], 2)
        header, vertices, indices = unpack(self.dest)
        self.assertEqual(len(header["groups"]), 1)
        self.assertEqual((len(vertices), len(indices)), (6, 6))
        self.assertEqual(vertices[0][:6], vertices[3][:6])
        self.assertEqual(vertices[3][6:12], (255, 0, 0, 0, 255, 0))

    def test_embedded_images_are_not_decoded(self):
        doc, binary = fixture(5125)
        doc["bufferViews"].append(
            {"buffer": 0, "byteOffset": len(binary), "byteLength": 8}
        )
        binary += b"NOTPNG!!"
        doc["buffers"][0]["byteLength"] = len(binary)
        doc["images"] = [{"bufferView": 2, "mimeType": "image/png"}]
        doc["textures"] = [{"source": 0}]
        pbr = doc["materials"][0]["pbrMetallicRoughness"]
        del pbr["baseColorFactor"]
        pbr["baseColorTexture"] = {"index": 0}
        stats = import_model(glb(doc, binary), "glb", self.dest)
        self.assertTrue(stats["textures_ignored"])
        self.assertTrue(stats["fallback"])
        self.assertEqual(unpack(self.dest)[1][0][6:9], (180, 180, 180))

    def test_concave_obj_face_ear_clipping_and_negative_indices(self):
        blob = b"""
# table
o PRIVATE_LABEL
v 0 0 2
v 4 0 2
v 4 4 2
v 2 1 2
v 0 4 2
vn 0 0 4
vt 1 0
s 1
f -5/1/1 -4/1/1 -3/1/1 -2/1/1 -1/1/1
"""
        report = import_model(blob, "obj", self.dest)
        self.assertEqual((report["triangles"], report["vertices"]), (3, 5))
        self.assertEqual(
            (report["width"], report["length"], report["height"]), (2, 2, 0)
        )
        _, vertices, indices = unpack(self.dest)
        area = 0.0
        for start in range(0, len(indices), 3):
            a, b, c = (vertices[i] for i in indices[start : start + 3])
            self.assertEqual(a[3:6], (0, 0, 32767))
            signed = cross(a, b, c)[2] / 2.0
            self.assertLess(signed, 0)
            area += abs(signed)
        self.assertAlmostEqual(area, 25000)
        self.assertNotIn(b"PRIVATE_LABEL", self.dest.read_bytes())

    def test_obj_flat_faces_center_fit_and_no_clobber(self):
        data = b"v 12 0 -7\nv 12 1 -7\nv 12 1 -5\nv 12 0 -5\nf 1 2 3 4\n"
        stats = import_model(data, ".OBJ", self.dest)
        self.assertEqual(
            (stats["width"], stats["length"], stats["height"]), (0, 0.825, 1.65)
        )
        _, vertices, _ = unpack(self.dest)
        self.assertEqual({v[2] for v in vertices}, {0, 165})
        self.assertEqual({v[3:6] for v in vertices}, {(32767, 0, 0)})
        before = self.dest.read_bytes()
        with self.assertRaises(ModelError):
            import_model(data, ".obj", self.dest)
        self.assertEqual(self.dest.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.dest])

    def test_obj_rejects_non_geometry_unsafe_directives_and_bad_indices(self):
        base = b"v 0 0 0\nv 1 0 0\nv 0 1 0\n"
        for fragment in (
            b"f 0 1 2",
            b"f -4 1 2",
            b"f 1 2 4",
            b"f 1 2",
            b"f 1 1 2",
            b"f 1//1 2 3",
            b"f 1/1 2/1 3/1",
            b"f 1 2 3/",
            b"vn 0 0 0\nf 1 2 3",
            b"v 1e500 2 3\nf 1 2 3",
            b"v inf 1 2\nf 1 2 3",
            b"v NaN 1 2\nf 1 2 3",
            b"v 1 1 1 0\nf 1 2 3",
            b"\x00\nf 1 2 3",
            b"mtllib ../../private.mtl\nf 1 2 3",
            b"call other.obj\nf 1 2 3",
            b"csh command\nf 1 2 3",
            b"untrusted free text\nf 1 2 3",
            b"#" + b"x" * 65537 + b"\nf 1 2 3",
            b"v 1 1 0\nf 1 4 2 3",
        ):
            self.assert_rejected(base + fragment, ".obj")
        self.assert_rejected(b"hello world", ".obj")
        self.assert_rejected(base + b"f 1 2 3", ".gltf")
        self.assert_rejected(base + b"f 1 2 3", "anything.obj")

    def test_glb_rejects_uri_sparse_animation_malformed_transforms_and_cycles(self):
        for change in (
            lambda d: d["buffers"][0].update(uri="https://invalid.example/data"),
            lambda d: d.update(images=[{"uri": "data:image/png;base64,AAAA"}]),
            lambda d: d.update(extras={"nested": {"uri": "local.file"}}),
            lambda d: d.update(extensionsRequired=["KHR_draco_mesh_compression"]),
            lambda d: d["bufferViews"][0].update(byteLength=1000),
            lambda d: d["bufferViews"][0].update(byteStride=2),
            lambda d: d["bufferViews"][0].update(byteStride=8),
            lambda d: d["accessors"][0].update(byteOffset=-1),
            lambda d: d["accessors"][0].update(sparse={}),
            lambda d: d["accessors"][0].update(count=5000000),
            lambda d: d["accessors"][1].update(count=2),
            lambda d: d["accessors"][2].update(byteOffset=1),
            lambda d: d["accessors"][2].update(componentType=5126),
            lambda d: d["meshes"][0]["primitives"][0].update(mode=1),
            lambda d: d["meshes"][0]["primitives"][0].update(targets=[]),
            lambda d: d["nodes"][0].update(scale=[0, 1, 1]),
            lambda d: d["nodes"][0].update(rotation=[0, 0, 0, 0]),
            lambda d: d["nodes"][0].update(skin=0),
            lambda d: d["nodes"][0].update(matrix=[1] * 16),
            lambda d: d["nodes"][0].update(children=[0]),
            lambda d: d["nodes"].extend([{"children": [2]}, {"children": [1]}]),
            lambda d: d["nodes"][0].update(mesh=True),
            lambda d: d["materials"][0]["pbrMetallicRoughness"].update(
                metallicFactor=2
            ),
            lambda d: d.update(scene=-1),
        ):
            doc, binary = fixture()
            change(doc)
            self.assert_rejected(glb(doc, binary))

    def test_glb_rejects_nonfinite_components_out_of_bounds_and_bad_container(self):
        doc, binary = fixture()
        data = glb(doc, binary)
        for blob in (
            b"",
            b"invalid",
            data[:-1],
            data + b"x",
            b"fake" + data[4:],
            data[:4] + b"\x03" + data[5:],
        ):
            self.assert_rejected(blob)
        struct.pack_into("<H", binary, 72, 3)
        self.assert_rejected(glb(doc, binary))
        for value in (float("inf"), float("nan"), 1e20):
            doc, binary = fixture()
            struct.pack_into("<f", binary, 4, value)
            self.assert_rejected(glb(doc, binary))

    def test_limits_apply_to_expanded_geometry(self):
        doc, binary = fixture()
        doc["nodes"].append({"mesh": 0})
        doc["scenes"][0]["nodes"].append(1)
        with patch.object(objects, "MAX_TRIANGLES", 1):
            self.assert_rejected(glb(doc, binary))
            self.assert_rejected(
                b"v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4", "obj"
            )
        with patch.object(objects, "MAX_BYTES", 4):
            self.assert_rejected(glb(doc, binary))


if __name__ == "__main__":
    unittest.main()
