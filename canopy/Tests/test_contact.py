"""Geometry contracts for the Blender contact pass, without a renderer."""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np

from Art.contact import VERTEX, basis, read, save, tessellate, triangles


class FloorTests(unittest.TestCase):
    def setUp(self):
        self.v = np.zeros(7, dtype=VERTEX)
        self.v["xyz"] = [
            (0.0, 0.0, 0.0),
            (210.0, 0.0, 0.0),
            (210.0, 210.0, 0.0),
            (0.0, 210.0, 0.0),
            (0.0, 0.0, -2.0),
            (210.0, 0.0, -2.0),
            (0.0, 0.0, 0.0),
        ]
        self.v["normal"][:4, 2] = 32767
        self.v["kind"] = 2
        self.v["rough"] = 94
        self.v["rgb"] = [128, 123, 101]
        self.faces = np.array([(0, 1, 2), (2, 3, 0), (4, 5, 6)], dtype="<u4")
        self.obj = {
            "name": "test",
            "glass": False,
            "instances": [
                {"node": -1, "t": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0]}
            ],
        }

    def test_tessellation_preserves_winding_area_and_shared_diagonal(self):
        for n in (1, 2, 12, 18):
            bary, grid = basis(n)
            np.testing.assert_allclose(bary.sum(axis=1), 1)
            self.assertEqual(len(grid), n * n)
            top, faces, side, walls = tessellate(self.v, self.faces, n)
            self.assertEqual(len(top), (n + 1) ** 2)
            self.assertEqual(len(faces), 2 * n * n)
            self.assertEqual(len({tuple(pt) for pt in top["xyz"]}), len(top))
            a, b, c = top["xyz"][faces].transpose(1, 0, 2)
            area = np.cross(b - a, c - a)
            self.assertGreater(area[:, 2].min(), 0)
            self.assertAlmostEqual(
                float(np.sum(area[:, 2], dtype="f8") / 2.0), 210**2, delta=0.01
            )
            self.assertTrue(np.all(top["rough"] == 94))
            np.testing.assert_array_equal(self.v[self.faces[2]], side[walls[0]])

    def test_unexpected_geometry_aborts(self):
        for field in ("normal", "kind", "xyz"):
            damaged = self.v.copy()
            damaged[field][:4] = 0 if field != "xyz" else 12
            with self.assertRaises(ValueError):
                tessellate(damaged, self.faces, 12)

    def test_translucent_moving_and_subfloor_faces_never_occlude(self):
        block = (self.obj, self.v, self.faces)
        self.assertEqual(list(triangles([block])), [])
        xf = self.obj["instances"][0]
        xf["t"][2] = 21.0
        hits = list(triangles([block]))
        self.assertEqual(len(hits), 1)
        self.assertAlmostEqual(float(hits[0][:, :, 2].max()), 21.0)
        xf["node"] = 0
        self.assertEqual(list(triangles([block])), [])
        xf["node"] = -1
        self.obj["glass"] = True
        self.assertEqual(list(triangles([block])), [])

    def test_runtime_guide_and_cargo_leave_no_permanent_floor_shadows(self):
        self.obj["instances"][0]["t"][2] = 21.0
        blocks = [
            ({**self.obj, "name": name}, self.v, self.faces)
            for name in ("Guide_Boot", "Guide_Carton", "Guide_Case")
        ]
        self.assertEqual(list(triangles(blocks)), [])
        rail = ({**self.obj, "name": "Guide rail"}, self.v, self.faces)
        self.assertEqual(len(list(triangles([rail]))), 1)

    def test_new_index_stream_is_readable_without_any_sidecar(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "foyer.cny"
            doc = {"groups": [self.obj], "anchors": {}, "nodes": [], "tag": "foyer"}
            save(path, doc, [(self.obj, self.v, self.faces)])
            header, items = read(path)
            self.assertEqual(header, doc)
            self.assertEqual(header["groups"][0]["indices"], self.faces.size)
            np.testing.assert_array_equal(items[0][1], self.v)
            np.testing.assert_array_equal(items[0][2], self.faces)
            self.assertEqual(list(path.parent.iterdir()), [path])
