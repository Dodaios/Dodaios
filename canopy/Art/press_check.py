"""CPU-only audit of the print worker at the authored Printer floor marker.

blender -b --factory-startup --python-exit-code 1 --python Art/press_check.py
Optional arguments after -- are --fps 60, --seconds 90, --out report.json.
Use --full-cycle for all Print motion phases over 200*pi seconds.
All coordinates are in millimetres relative to Printer. No files are baked.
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
from mathutils import Matrix

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import master  # noqa: E402
import master_relief  # noqa: E402
import robots  # noqa: E402
import stations  # noqa: E402
from proof_check import Rig, geometry, spatial  # noqa: E402

SEED = 40 * 1.0199  # Team.cpp places Printer after 38 seats, Inspector and Maker.
# Publication::Mount places each procedural quad .16 cm along Unreal local +Y.
# Blender's matching direction is local -Y, rotated upwards for the page.
MEDIA_OFFSET = 1.6


def quad(mark, origin, offset):
    x, z = mark["cp_width"] * 500, mark["cp_height"] * 500
    points = np.array(
        [[-x, -offset, z], [x, -offset, z], [x, -offset, -z], [-x, -offset, -z]]
    )
    frame = np.array(origin @ mark.matrix_world)
    vertices = points @ frame[:3, :3].T + 1000 * frame[:3, 3]
    return vertices, np.array([[0, 1, 2], [0, 2, 3]])


class Surface:
    def __init__(self, name, vertices, faces):
        self.name = name
        self.tree = spatial(vertices, faces)
        self.lo = vertices.min(axis=0)
        self.hi = vertices.max(axis=0)
        self.count = len(faces)


def workshop():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = False
    # Use the same fitted assembly as the master so the relief includes each
    # printed shape and layer in its actual position on the page and monitor.
    apex, _ = master.build_layer("apex", "Inspection")
    stations.build()
    master.inspection(apex)
    master_relief.build(bpy.context.scene.collection)
    root = robots.build()
    bpy.context.view_layer.update()
    scene = bpy.context.scene.objects
    origin = scene["Printer"].matrix_world.inverted()
    page = scene["DesignPage"]

    def mesh(name):
        ob = scene[name]
        return geometry(ob, origin @ ob.matrix_world)

    surfaces = [
        Surface("page", *quad(page, origin, MEDIA_OFFSET)),
        Surface("marker", *quad(page, origin, 0)),
        Surface("screen", *quad(scene["PrintScreen"], origin, MEDIA_OFFSET)),
        Surface("page_relief", *mesh("Edition | DesignPage")),
        Surface("screen_relief", *mesh("Atelier display | PrintScreen")),
    ]
    # Split off tall equipment beside the page for a tight broad phase.
    # A triangle crossing either boundary belongs to the centre section.
    vertices, faces = mesh("Prepress | desk")
    x = vertices[faces, 0]
    left, right = x.max(axis=1) < -450, x.min(axis=1) > 450
    for name, mask in (("desk", ~(left | right)), ("west", left), ("east", right)):
        selected, indices = np.unique(faces[mask], return_inverse=True)
        surfaces.append(Surface(name, vertices[selected], indices.reshape(-1, 3)))
    return Rig(root), surfaces


class Audit:
    def __init__(self, rig, surfaces):
        self.rig = rig
        self.surfaces = surfaces
        by_name = {s.name: s for s in surfaces}
        self.page = by_name["page"]
        self.marker = by_name["marker"]
        self.relief = by_name["page_relief"]
        self.lows = np.stack([s.lo for s in surfaces])
        self.highs = np.stack([s.hi for s in surfaces])
        self.minima = {}
        self.hits = Counter()
        self.tests = 0
        self.separation = np.full(len(surfaces), np.inf)
        self.max_reach = 0
        self.min_flex = 180.0
        self.elbows = {}
        self.max_elbow_step = 0.0
        self.min_hand = math.inf

    def measure_tip(self, key, seconds, points, z):
        self.min_hand = min(self.min_hand, z)
        # The face test also catches crossings between vertices at page edges.
        best = self.minima[key][0] if key in self.minima else math.inf
        if z >= best:
            return
        inside = (
            (points[:2] >= self.page.lo[:2, None])
            & (points[:2] <= self.page.hi[:2, None])
        ).all(axis=0)
        heights = np.where(inside, points[2], np.inf)
        i = heights.argmin()
        if heights[i] < best:
            self.minima[key] = (heights[i], seconds, points[:, i].copy())

    def inspect(self, seconds):
        frames = self.rig.frames("Print", seconds, SEED, Matrix.Identity(4))
        hits = set()
        for side in ("_l", "_r"):
            a, b, c = (
                frames[j + side].translation for j in ("shoulder", "elbow", "wrist")
            )
            self.max_reach = max(self.max_reach, (c - a).length)
            self.min_flex = min(self.min_flex, math.degrees((b - a).angle(c - b)))
            if side in self.elbows:
                self.max_elbow_step = max(
                    self.max_elbow_step, (b - self.elbows[side]).length
                )
            self.elbows[side] = b.copy()
        for key, local, faces in self.rig.parts:
            frame = np.asarray(frames[key])
            points = frame[:3, :3] @ local.T + frame[:3, 3:4]
            lo, hi = points.min(axis=1), points.max(axis=1)
            if "tip" in key:
                self.measure_tip(key, seconds, points, lo[2])
            # A positive separating interval on any axis excludes all faces.
            # Keep its size as a conservative bound on the actual clearance.
            gaps = np.maximum(lo - self.highs, self.lows - hi).max(axis=1)
            np.minimum(self.separation, gaps, out=self.separation)
            candidates = np.flatnonzero(gaps <= 0)
            if len(candidates):
                tree = spatial(points.T, faces)
                for i in candidates:
                    surface = self.surfaces[i]
                    self.tests += 1
                    if tree.overlap(surface.tree):
                        hits.add(key + " / " + surface.name)
        self.hits.update(sorted(hits))

    def report(self, fps, seconds, count):
        page_z = self.page.hi[2]
        return dict(
            marker="Printer",
            seed=round(SEED, 6),
            fps=fps,
            seconds=seconds,
            samples=count,
            worker_vertices=self.rig.count,
            triangles={s.name: s.count for s in self.surfaces},
            page_xyz_bounds_mm=[
                self.page.lo.round(3).tolist(),
                self.page.hi.round(3).tolist(),
            ],
            page_marker_z_mm=round(self.marker.hi[2], 3),
            relief_max_z_mm=round(self.relief.hi[2], 3),
            separation_lower_bounds_mm={
                s.name: round(max(0.0, gap), 3)
                for s, gap in zip(self.surfaces, self.separation)
            },
            min_finger_z_mm=round(self.min_hand, 3),
            max_reach_mm=round(self.max_reach, 3),
            min_elbow_flex_degrees=round(self.min_flex, 3),
            max_elbow_step_mm=round(self.max_elbow_step, 3),
            page_clearances={
                key: dict(
                    gap_mm=round(z - page_z, 3),
                    seconds=round(t, 5),
                    xyz_mm=xyz.round(3).tolist(),
                )
                for key, (z, t, xyz) in sorted(self.minima.items())
            },
            triangle_mesh_tests=self.tests,
            intersecting_frames=dict(self.hits),
        )


def run(fps, seconds):
    audit = Audit(*workshop())
    count = math.ceil(fps * seconds) + 1
    for i in range(count):
        audit.inspect(min(i / fps, seconds))
    return audit.report(fps, seconds, count)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fps", type=int, default=60)
    span = parser.add_mutually_exclusive_group()
    span.add_argument("--seconds", type=float, default=90.0)
    # All trigonometric rates used by Print are multiples of 0.01 radians/s.
    span.add_argument(
        "--full-cycle", action="store_const", const=200 * math.pi, dest="seconds"
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(
        sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    )
    if args.fps < 30 or not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error("Use at least 30 Hz and a positive duration.")
    result = run(args.fps, args.seconds)
    report = json.dumps(result, indent=2, allow_nan=False)
    print(report, flush=True)
    if args.out:
        args.out.write_text(report + "\n", encoding="utf-8")
    assert not result["intersecting_frames"], result["intersecting_frames"]
    assert result["page_clearances"], "No fingertips reached the design page"
    assert all(v["gap_mm"] > 0 for v in result["page_clearances"].values())
