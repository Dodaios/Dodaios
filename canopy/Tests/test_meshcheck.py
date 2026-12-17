"""Independent, tiny CNY7 fixtures. No Blender, renderer or game files needed."""

from __future__ import annotations

import hashlib
import io
import json
import math
from pathlib import Path
import struct
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import numpy as np

from Tools import meshcheck as mc

IDENTITY = [0, 0, 0, 0, 0, 0, 1, 1, 1, 1]
INSTANCE = {"node": -1, "t": IDENTITY}
P = (0, 0, 0)
Q = (10, 0, 0)
R = (10, 10, 0)
S = (0, 10, 0)
T = (P, Q, S)


def geometry(
    name,
    faces,
    *,
    color=(71, 81, 91),
    kind=0,
    glow=0,
    normal=(0, 0, -32767),
    instances=None,
    indices=None,
):
    """Match the C++ layout with struct.pack, independently of the checker's NumPy dtype."""
    xyz = [p for f in faces for p in f]
    if indices is None:
        indices = range(len(xyz))
    vertices = b"".join(
        struct.pack("<fffhhhBBBBBBf", *p, *normal, *color, kind, 121, 0, glow)
        for p in xyz
    )
    g = dict(
        name=name,
        indices=len(indices),
        vertices=len(xyz),
        glass=kind == 4,
        instances=[INSTANCE] if instances is None else instances,
    )
    return g, vertices + struct.pack(f"<{len(indices)}I", *indices)


def write(root, stem, *groups, nodes=(), anchors=None):
    header = json.dumps(
        dict(
            tag=stem, groups=[g for g, _ in groups], nodes=nodes, anchors=anchors or {}
        ),
        separators=(",", ":"),
    ).encode()
    file = root / f"{stem}.cny"
    file.write_bytes(
        struct.pack("<4sI", b"CNY7", len(header))
        + header
        + b"".join(b for _, b in groups)
    )
    return file


def lift(face, cm):
    return [(x, y, z + cm) for x, y, z in face]


class MeshCheckTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def scan(self, *groups, options=None, **kwargs):
        path = write(self.root, "test", *groups, **kwargs)
        return mc.report(mc.audit([path], options))

    def test_exact_duplicates_ignore_vertex_indices_permutation_and_signed_zero(self):
        data = self.scan(
            geometry("a", [T]),
            geometry("b", [(Q, S, (-0.0, 0.0, 0.0))]),
            geometry("c", [(S, Q, P)], color=(79, 43, 201)),
        )
        self.assertFalse(data["problems"])
        self.assertEqual(len(data["overlaps"]), 3)
        self.assertEqual(data["pair_counts"], {"redundant": 1, "contact": 2})
        for row in data["overlaps"]:
            self.assertEqual(row["match"], "exact")
            self.assertAlmostEqual(row["summed_cm2"], 50.0)
        self.assertEqual(data["files"]["test"]["triangles"], 3)

    def test_complementary_cut_faces_are_not_an_automatic_failure(self):
        path = write(self.root, "art", geometry("contact", [T, T[::-1]]))
        digest = hashlib.sha256(path.read_bytes()).digest()
        out = self.root / "report"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(mc.main([str(path), "--out", str(out)]), 0)
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), digest)
        report = json.loads((out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["pair_counts"], {"contact": 1})
        self.assertEqual(report["files"]["art"]["sha256"], digest.hex())
        self.assertIn("contact", (out / "overlaps.csv").read_text(encoding="utf-8-sig"))
        self.assertIn(
            "Canopy geometry", (out / "summary.md").read_text(encoding="utf-8")
        )

    def test_opposing_diagonal_tessellations_count_actual_area(self):
        data = self.scan(
            geometry("one", [(P, Q, R), (R, S, P)]),
            geometry("two", [(P, Q, S), (Q, R, S)], color=(211, 0, 43)),
            options=mc.Options(area_cm2=1.0),
        )
        rows = data["overlaps"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["match"], "coplanar")
        self.assertEqual(rows[0]["pairs"], 4)
        self.assertAlmostEqual(rows[0]["summed_cm2"], 100.0)
        self.assertAlmostEqual(rows[0]["largest_cm2"], 25.0)

    def test_non_intersections_and_edge_contact_are_excluded(self):
        data = self.scan(
            geometry("one", [T]),
            geometry("shares edge", [(Q, R, S)]),
            geometry("orthogonal", [(P, Q, (4, 0, 8))]),
            geometry("in bounds but outside", [((8, 8, 0), (6, 9, 0), (9, 9, 0))]),
            options=mc.Options(area_cm2=0),
        )
        # The little patch only intersects the complementary half, not T.
        self.assertEqual(
            [(r["mesh_a"], r["mesh_b"]) for r in data["overlaps"]],
            [("shares edge", "in bounds but outside")],
        )
        self.assertAlmostEqual(data["overlaps"][0]["summed_cm2"], 1.5)

    def test_units_and_glazing_threshold(self):
        tiny = ((0, 0, 0), (2, 0, 0), (0, 2, 0))
        data = self.scan(
            geometry("inside", [tiny], kind=4),
            geometry("outside", [lift(tiny, 0.052)[::-1]], kind=4),
        )
        row = data["overlaps"][0]
        self.assertEqual(row["signal"], "glass skins")
        self.assertEqual(row["winding"], "opposed")
        self.assertAlmostEqual(row["gap_max_mm"], 0.52, places=5)
        self.assertAlmostEqual(row["largest_cm2"], 2.0)
        far = self.scan(geometry("a", [T]), geometry("b", [lift(T, 0.106)]))
        self.assertFalse(far["overlaps"])
        tight = self.scan(geometry("a", [T]), geometry("b", [lift(T, 0.0015)]))
        self.assertEqual(tight["overlaps"][0]["match"], "coplanar")
        self.assertAlmostEqual(tight["overlaps"][0]["gap_min_mm"], 0.015, places=6)

    def test_exact_and_retriangulated_small_glass(self):
        exact = self.scan(geometry("inside", [T, T[::-1]], kind=4))
        self.assertEqual(exact["overlaps"][0]["signal"], "double glazing")
        self.assertEqual(exact["overlaps"][0]["priority"], "review")
        data = self.scan(
            geometry("one", [(P, Q, R), (R, S, P)], kind=4),
            geometry("two", [(P, Q, S), (Q, R, S)], kind=4),
        )
        self.assertEqual(data["overlaps"][0]["signal"], "double glazing")

    def test_nested_rig_and_rotated_scaled_placement(self):
        s = math.sqrt(0.5)
        nodes = [
            dict(
                role="move", name="base", parent=-1, t=[30, 30, 4, 0, 0, s, s, 1, 1, 1]
            ),
            dict(role="joint", name="child", parent=0, t=[2, 0, 0, *IDENTITY[3:]]),
        ]
        data = self.scan(
            geometry(
                "one", [T], instances=[dict(node=1, t=[0, 2, 0, 0, 0, 0, 1, 2, 1, 1])]
            ),
            geometry("other", [((28, 32, 4), (28, 52, 4), (18, 32, 4))]),
            nodes=nodes,
        )
        row = data["overlaps"][0]
        self.assertEqual(row["match"], "exact")
        self.assertAlmostEqual(row["summed_cm2"], 100.0)
        self.assertEqual(row["example"]["a"]["motion"], "child")
        self.assertLess(row["example"]["blender_m"][1], 0)

    def test_mutually_exclusive_head_instances_do_not_collide(self):
        nodes = [
            dict(role="head", name=str(j), parent=-1, t=IDENTITY) for j in range(2)
        ]
        data = self.scan(
            geometry(
                "variants", [T], instances=[dict(node=j, t=IDENTITY) for j in range(2)]
            ),
            nodes=nodes,
        )
        self.assertEqual(data["files"]["test"]["valid_world_faces"], 2)
        self.assertFalse(data["overlaps"])

    def test_exposure_distinguishes_a_sealed_layer(self):
        top = [((0, 0, 10), (0, 10, 10), (10, 0, 10))]
        pair = [geometry("paint", top), geometry("film", top, color=(83, 75, 22))]
        visible = self.scan(*pair)
        self.assertEqual(visible["overlaps"][0]["priority"], "review")
        cover = [((-10, -10, 11), (-10, 30, 11), (30, -10, 11))]
        buried = self.scan(*pair, geometry("cover", cover))
        row = buried["overlaps"][0]
        self.assertEqual(row["priority"], "covered sample")
        self.assertEqual(row["exposure"]["clear_rays"], 0)
        self.assertAlmostEqual(row["exposure"]["front_depth_cm"], 0.997, places=5)

    def test_steep_parallel_faces_and_oblique_projection(self):
        face = ((0, 1, 0), (10, 1, 10), (0, 11, 0))
        data = self.scan(geometry("a", [face]), geometry("b", [lift(face, 0.05)]))
        row = data["overlaps"][0]
        self.assertEqual(row["layer"], "inclined")
        self.assertAlmostEqual(row["gap_min_mm"], 0.5 / math.sqrt(2), places=4)
        self.assertGreater(row["summed_cm2"], 69.0)

    def test_integrity_counts_and_invalid_references(self):
        broken = self.scan(
            geometry("repeat", [T], indices=[0, 1, 1]),
            geometry("flat", [(P, Q, (7, 0, 0))]),
            geometry("index", [T], indices=[0, 77, 2]),
            geometry("bad normal", [T], normal=(0, 0, 0)),
            geometry("bad glow", [T], glow=math.inf),
            geometry("bad position", [[(math.nan, 0, 0), Q, S]]),
            geometry("bad type", [T], kind=77),
        )
        stats = broken["files"]["test"]
        self.assertEqual(stats["zero_area"], 2)
        self.assertEqual(stats["bad_index_faces"], 1)
        self.assertEqual(stats["repeated_indices"], 1)
        self.assertEqual(stats["invalid_normals"], 3)
        self.assertEqual(stats["invalid_kinds"], 3)
        self.assertEqual(stats["nonfinite_vertices"], 4)
        self.assertTrue(broken["problems"])
        self.assertEqual(
            broken["groups"]["test:3 bad normal"]["example_indices"]["invalid_normals"],
            [0, 1, 2],
        )
        self.assertEqual(
            broken["groups"]["test:2 index"]["example_indices"]["bad_index_faces"], [0]
        )

    def test_corrupt_envelope_and_transform_errors_fail_closed(self):
        for buf in (b"", b"FAKE" + b"\0" * 4, b"CNY7" + struct.pack("<I", 4) + b"{}"):
            path = self.root / "corrupt.cny"
            path.write_bytes(buf)
            self.assertTrue(mc.audit([path]).errors)
        path = write(self.root, "tail", geometry("a", [T]))
        path.write_bytes(path.read_bytes() + b"x")
        self.assertTrue(mc.audit([path]).errors)
        broken = self.scan(
            geometry(
                "bad", [T], instances=[dict(node=-1, t=[math.nan, *IDENTITY[1:]])]
            ),
            anchors={"bad": dict(t=IDENTITY, w=math.nan)},
        )
        self.assertEqual(len(broken["problems"]), 2)
        cycle = self.scan(
            geometry("bad", [T]),
            nodes=[dict(role="joint", name="self", parent=0, t=IDENTITY)],
        )
        self.assertTrue(cycle["problems"])

    def test_only_compatible_static_assets_are_joined(self):
        paths = [
            write(self.root, name, geometry(name, [T]))
            for name in ("campus", "loft", "stations", "robots")
        ]
        doc = mc.report(mc.audit(paths))
        self.assertEqual(doc["cross_faces"], 3)
        pairs = {(r["asset_a"], r["asset_b"]) for r in doc["overlaps"]}
        self.assertEqual(pairs, {("campus", "stations"), ("loft", "stations")})
        self.assertFalse(mc.audit(paths, joined=False).rows)

    def test_chunking_and_hash_collisions(self):
        # Exercise runs spanning a chunk, and require full equality after a hash match.
        with (
            patch.object(mc, "CHUNK", 2),
            patch.object(mc, "PAIR_BATCH", 2),
            patch.object(
                mc, "canonical_hash", lambda p: np.zeros(len(p), dtype=np.uint64)
            ),
        ):
            data = self.scan(geometry("flat", [T, T, T, lift(T, 0.03), lift(T, 2.0)]))
        pairs = {r["match"]: r["pairs"] for r in data["overlaps"]}
        self.assertEqual(pairs, {"exact": 3, "near": 3})

    def test_partial_floor_gap_reported_in_millimetres(self):
        data = self.scan(
            geometry("slab", [T]), geometry("mat", [lift(T, 0.071)], color=(11, 22, 33))
        )
        row = data["overlaps"][0]
        self.assertEqual(row["layer"], "ground")
        self.assertEqual(row["match"], "near")
        self.assertAlmostEqual(row["gap_max_mm"], 0.71, places=5)

    def test_cross_file_checks_skip_alternates_and_moving_stations(self):
        a = write(
            self.root,
            "mesa",
            geometry("tram", [T], instances=[dict(node=0, t=IDENTITY)]),
            nodes=[dict(name="tram_a", role="move", parent=-1, t=IDENTITY)],
        )
        b = write(self.root, "stations", geometry("stand", [T]))
        c = write(self.root, "pitlane", geometry("lap", [T]))
        d = write(self.root, "sandstone", geometry("cliff", [T]))
        report = mc.report(mc.audit([a, b, c, d]))
        self.assertEqual(report["cross_faces"], 3)
        self.assertEqual(
            {(r["asset_a"], r["asset_b"]) for r in report["overlaps"]},
            {("pitlane", "stations"), ("sandstone", "stations")},
        )

    def test_noop_empty_libraries_and_nonpositive_options(self):
        empty = self.scan()
        self.assertEqual(empty["files"]["test"]["valid_world_faces"], 0)
        with self.assertRaises(ValueError):
            mc.Options(gap_mm=-1.0)
        with self.assertRaises(ValueError):
            mc.Options(area_cm2=math.nan)
        with self.assertRaises(ValueError):
            mc.Options(coplanar_mm=2.0, gap_mm=1.0)


if __name__ == "__main__":
    unittest.main()
