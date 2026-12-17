"""CPU-only Blender clearance audit for the two color-proof readers.

Run Blender in background factory mode with --python Art/proof_check.py.
Optional script arguments after -- are --fps 30, --periods 2, --out report.json.
All calculations are in millimetres in the actual workbench frame. No rendering,
animation baking or project output is required.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import robots  # noqa: E402
import robots_pose  # noqa: E402
import stations  # noqa: E402

DOWN = Vector((0, 0, -1))
PERIOD = math.tau / 0.531
PAIRS = (("Match", "ProofWest", "_l", 50), ("Compare", "ProofEast", "_r", 51))
INKS = ("press_cyan", "press_teal")


def read(seq, attribute, n, dtype=np.float32):
    data = np.empty(n * len(seq), dtype=dtype)
    seq.foreach_get(attribute, data)
    return data.reshape(-1, n)


def geometry(ob, frame):
    mesh = ob.data
    mesh.calc_loop_triangles()
    xyz = read(mesh.vertices, "co", 3).astype(np.float64)
    mat = np.array(frame)
    triangles = read(mesh.loop_triangles, "vertices", 3, np.int32)
    return (xyz @ mat[:3, :3].T + mat[:3, 3]) * 1000, triangles


def spatial(vertices, triangles):
    return BVHTree.FromPolygons(
        vertices.tolist(), triangles.tolist(), all_triangles=True
    )


class Bench:
    def __init__(self):
        scene = bpy.context.scene
        island = scene.objects["Colour matching island"]
        self.local = island.matrix_world.inverted()
        self.marks = {}
        for _, marker, _, _ in PAIRS:
            frame = self.local @ scene.objects[marker].matrix_world
            frame.translation *= 1000.0
            self.marks[marker] = frame
        xyz, indices = geometry(island, self.local @ island.matrix_world)
        self.tree = spatial(xyz, indices)
        self.surface_y = float(xyz[:, 1].max())
        self.surface_z = float(xyz[:, 2].max())
        self.names = [
            island.data.materials[t.material_index].name.split(" | ")[-1]
            for t in island.data.loop_triangles
        ]
        self.count = len(indices)

    def below(self, point):
        above = Vector((point[0], point[1], self.surface_z + 100.0))
        loc, _, idx, _ = self.tree.ray_cast(above, DOWN)
        if loc is None:
            return None, math.inf
        return self.names[idx], float(point[2] - loc.z)


class Rig:
    """Cache true mesh vertices in the exported joint frames, including all head variants."""

    def __init__(self, root):
        self.parts = []
        self.pivots = []

        def visit(joint):
            key = joint["cp_joint"]
            parent = joint.parent.get("cp_joint") if joint.parent else None
            self.pivots.append((key, parent, joint.location.copy() * 1000.0))
            descendants = list(joint.children)
            while descendants:
                ob = descendants.pop()
                if "cp_joint" in ob:
                    visit(ob)
                elif ob.type == "MESH":
                    local = joint.matrix_world.inverted() @ ob.matrix_world
                    points, faces = geometry(ob, local)
                    self.parts.append((key, points, faces))
                else:
                    descendants.extend(ob.children)

        visit(root)
        assert len(self.pivots) == 36
        self.count = sum(len(part[1]) for part in self.parts)

    def frames(self, mode, seconds, seed, mount):
        hip, pose = robots_pose.transforms(mode, seconds, seed)
        frames = {}
        for key, parent, offset in self.pivots:
            if parent:
                frame = frames[parent] @ Matrix.Translation(offset)
            else:
                frame = mount @ Matrix.Translation(hip * 1000.0)
            frames[key] = frame @ pose[key].to_4x4()
        return frames


class Reader:
    def __init__(self, mode, marker, inner, number, rig, bench):
        self.mode, self.marker, self.inner = mode, marker, inner
        self.seed = number * 1.0199
        self.rig, self.bench = rig, bench
        self.min_gap = math.inf
        self.min_mat = math.inf
        self.reach = 0.0
        self.upper_error = 0.0
        self.lower_error = 0.0
        self.min_elbow = 180.0
        self.tip_gap = {ink: math.inf for ink in INKS}
        self.contacts = Counter()
        self.active = []
        self.triangle_checks = 0
        self.hits = Counter()
        self.tip_positions = {}
        self.max_motion = 0.0
        self.last = None
        self.foot_drift = 0.0
        self.initial = {}
        self.nearest = math.inf
        self.nonhinged_overlaps = Counter()

    def inspect(self, seconds):
        matrices = self.rig.frames(
            self.mode, seconds, self.seed, self.bench.marks[self.marker]
        )
        for suffix in ("_l", "_r"):
            shoulder, elbow, wrist = (
                matrices[k + suffix].translation for k in ("shoulder", "elbow", "wrist")
            )
            upper, lower = elbow - shoulder, wrist - elbow
            self.reach = max(self.reach, (wrist - shoulder).length)
            self.upper_error = max(self.upper_error, abs(upper.length - 289.0))
            self.lower_error = max(self.lower_error, abs(lower.length - 267.0))
            self.min_elbow = min(self.min_elbow, math.degrees(upper.angle(lower)))
            foot = matrices["ankle" + suffix].translation
            start = self.initial.setdefault(suffix, foot.copy())
            self.foot_drift = max(self.foot_drift, (foot - start).length)
        xlimit = -math.inf if self.mode == "Match" else math.inf
        contact = None
        hand = []
        for key, local, triangles in self.rig.parts:
            frame = np.asarray(matrices[key])
            world = local @ frame[:3, :3].T + frame[:3, 3]
            if self.mode == "Match":
                xlimit = max(xlimit, world[:, 0].max())
            else:
                xlimit = min(xlimit, world[:, 0].min())
            if key == "index_tip" + self.inner or (
                key.startswith("middle_tip") and not key.endswith(self.inner)
            ):
                pad = world[world[:, 2].argmin()]
                finish, gap = self.bench.below(pad)
                if key.startswith("index"):
                    if self.last is not None:
                        self.max_motion = max(
                            self.max_motion, float(np.linalg.norm(pad - self.last))
                        )
                    self.last = pad.copy()
                    self.nearest = min(self.nearest, gap)
                    if finish in INKS:
                        if gap < self.tip_gap[finish]:
                            self.tip_gap[finish] = gap
                            self.tip_positions[finish] = pad.tolist()
                        if 0.0 <= gap <= 2.0:
                            self.contacts[finish] += 1
                            contact = finish
                elif finish is not None:
                    self.min_mat = min(self.min_mat, gap)
            # Check separate digits and the folded tips against the palm.
            # Adjacent links intentionally share their cylindrical hinges.
            if key.endswith(self.inner) and key.startswith(
                ("wrist", "index", "middle", "ring", "little", "thumb")
            ):
                lo, hi = world.min(axis=0), world.max(axis=0)
                tree = None
                for other, low, high, points, faces in hand:
                    if key.partition("_")[0] == other.partition("_")[0]:
                        continue
                    if "wrist" in key + other and "tip" not in key + other:
                        continue
                    if np.any(hi < low) or np.any(lo > high):
                        continue
                    if tree is None:
                        tree = spatial(world, triangles)
                    if tree.overlap(spatial(points, faces)):
                        self.nonhinged_overlaps[key + " / " + other] += 1
                hand.append((key, lo, hi, world, triangles))
            # Exact separation on either axis proves the part cannot touch the bench.
            if (
                world[:, 1].min() > self.bench.surface_y
                or world[:, 2].min() > self.bench.surface_z
            ):
                continue
            # Intersect the actual posed faces, including the thin ink patches.
            self.triangle_checks += len(triangles)
            cross = self.bench.tree.overlap(spatial(world, triangles))
            for bench_face, _ in cross:
                self.hits[key + " / " + self.bench.names[bench_face]] += 1
            if "tip" in key or "wrist" in key:
                vertex = world[world[:, 2].argmin()]
                _, gap = self.bench.below(vertex)
                self.min_gap = min(self.min_gap, gap)
        self.active.append(contact)
        return float(xlimit)

    def report(self, fps):
        return dict(
            marker=self.marker,
            mode=self.mode,
            seed=round(self.seed, 6),
            max_reach_mm=round(self.reach, 3),
            min_elbow_flex_degrees=round(self.min_elbow, 3),
            max_link_error_mm=round(max(self.upper_error, self.lower_error), 6),
            foot_drift_mm=round(self.foot_drift, 6),
            nearest_indicating_index_mm=round(self.nearest, 3),
            nearest_support_finger_mm=round(self.min_mat, 3),
            minimum_sampled_pad_clearance_mm=round(self.min_gap, 3),
            ink_clearance_mm={key: round(v, 3) for key, v in self.tip_gap.items()},
            fingertip_xyz_mm={
                key: [round(x, 3) for x in v] for key, v in self.tip_positions.items()
            },
            contact_frames=dict(self.contacts),
            peak_finger_speed_mm_s=round(self.max_motion * fps, 2),
            exact_triangle_tests=self.triangle_checks,
            intersections=dict(self.hits),
            nonhinged_hand_intersections=dict(self.nonhinged_overlaps),
        )


def run(fps, cycles):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = False
    stations.build()
    root = robots.build()
    bpy.context.view_layer.update()
    bench = Bench()
    rig = Rig(root)
    west, east = [Reader(*props, rig, bench) for props in PAIRS]
    separation = math.inf
    count = math.ceil(cycles * PERIOD * fps)
    for i in range(count):
        clock = i / fps
        left = west.inspect(clock)
        right = east.inspect(clock)
        # Disjoint X intervals of every transformed vertex include every face as well.
        separation = min(separation, right - left)
    report = dict(
        samples=count,
        fps=fps,
        cycles=cycles,
        vertices_per_worker=rig.count,
        bench_triangles=bench.count,
        minimum_peer_separation_mm=round(separation, 3),
        readers=[west.report(fps), east.report(fps)],
    )
    print(json.dumps(report, indent=2), flush=True)
    for reader in (west, east):
        assert not reader.hits, reader.hits
        assert not reader.nonhinged_overlaps, reader.nonhinged_overlaps
        assert reader.min_gap > 0.05
        assert reader.reach < 545.0 and reader.min_elbow > 20.0
        assert reader.upper_error < 0.01 and reader.lower_error < 0.01
        assert reader.foot_drift < 0.01
        assert 0.05 < reader.min_mat < 3.0
        assert all(0.05 < reader.tip_gap[ink] < 2.0 for ink in INKS)
        for i in range(cycles):
            segment = reader.active[
                math.ceil(i * PERIOD * fps) : math.ceil((i + 1) * PERIOD * fps)
            ]
            assert all(segment.count(ink) >= max(1, int(0.21 * fps)) for ink in INKS)
    assert separation > 60.0
    assert not any(x and y for x, y in zip(west.active, east.active))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--periods", type=int, default=2)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(
        sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    )
    if args.fps < 8 or args.periods < 1:
        parser.error("Use at least 8 Hz and one complete cycle.")
    result = run(args.fps, args.periods)
    if args.out:
        args.out.write_text(
            json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
