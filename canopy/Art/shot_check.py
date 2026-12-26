"""CPU-only swept-vehicle and composition checks for the fixed 16:9 studio shots.

Run blender -b --factory-startup --python-exit-code 1 --python Art/shot_check.py.
The CNY and daylight checks also work under Python with NumPy. Blender adds
posed worker and print visibility rays. No rendering or scene saves are needed.
Optional arguments after -- are --scene <library directory>, --near <metres>
and --out <report.json>. Rectangles are left, top, right, bottom in frame units.

The tug test covers continuous travel. Occlusion fractions are sampled rays,
not pixel areas. They include the default car, opaque south station fixtures,
tools and other workers at that station. They exclude self-occlusion, the
building shell, shading, free-camera movement and camera transitions.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "Tools"))
import meshcheck  # noqa: E402

CONVERT = np.array([0.01, -0.01, 0.01])
ASPECT = 16 / 9
# Travel in metres, as driven by PressMotion.h. The end positions bound
# the frustum, and the intermediate stops sample the moving line of sight.
SCANNER_X = np.linspace(-1.86, 1.86, 77)
DELIVERY_X = np.linspace(0.0, 1.80, 13)
# Original shots are diagnostic only. Gate the actual live poses from Film.cpp.
BASELINE = {
    "model": ((-17.46, -21.25, 1.835), (-14.42, -18.36, 1.553), 71.51),
    "proofing": ((9.06, -22.23, 2.84), (12.40, -16.77, 1.19), 68.3),
    "plotter": ((20.1, -21.65, 2.21), (22.84, -17.57, 1.32), 59.0),
}


def native(path):
    audit = meshcheck.Audit()
    faces = meshcheck.read_faces(path, audit)
    if audit.errors:
        raise ValueError(audit.errors)
    return faces, audit.placements


def positions(path):
    return meshcheck.decode_header(path)[0]["anchors"]


def at(anchors, key, x=0.0, y=0.0, z=0.0):
    t = meshcheck.matrix(anchors[key]["t"])
    return (t[:3, 3] + t[:3, :3] @ np.array([x, y, z])) * CONVERT


def film_shots():
    src = (HERE.parent / "Source" / "Canopy" / "Film.cpp").read_text(
        encoding="utf-8-sig"
    )
    pattern = (
        r'Name\s*==\s*TEXT\("([a-z]+)"\)\)\s*Destination\s*=\s*Shot\(\s*'
        r"Point\(([-.\d,\s]+)\),\s*Point\(([-.\d,\s]+)\),\s*([.\d]+)\s*\)"
    )
    result = {
        name: (
            tuple(map(float, eye.split(","))),
            tuple(map(float, target.split(","))),
            float(fov),
        )
        for name, eye, target, fov in re.findall(pattern, src)
    }
    missing = BASELINE.keys() - result.keys()
    if missing:
        raise ValueError(f"Missing presets in Film.cpp: {sorted(missing)}")
    return result


def presets(scene):
    result = film_shots()
    review = positions(scene / "review.cny")
    result["review"] = (at(review, "WebEye"), at(review, "WebAim"), 52.5)
    return result


class View:
    def __init__(self, pose):
        self.eye = np.array(pose[0], float)
        self.aim = np.array(pose[1], float)
        delta = self.aim - self.eye
        if not np.linalg.norm(delta[:2]) or not 0 < pose[2] < 180:
            raise ValueError(f"Invalid studio camera: {pose}")
        self.forward = delta / np.linalg.norm(delta)
        side = np.cross(self.forward, [0.0, 0.0, 1.0])
        self.side = side / np.linalg.norm(side)
        self.up = np.cross(self.side, self.forward)
        self.basis = np.stack((self.side, self.up, self.forward), axis=1)
        self.fov = float(pose[2])
        self.tx = math.tan(math.radians(self.fov) * 0.5)
        self.ty = self.tx / ASPECT

    def uv(self, points):
        p = (points - self.eye) @ self.basis
        if (p[:, 2] <= 0).any():
            raise ValueError("Subject extends behind the camera")
        return p[:, :2] / p[:, 2:] / (2 * np.array((self.tx, -self.ty))) + 0.5

    def rect(self, points):
        uv = self.uv(points)
        return np.concatenate([uv.min(axis=0), uv.max(axis=0)]).round(5).tolist()

    def planes(self, near):
        planes = [(self.forward, -near)]
        for sign in (-1, 1):
            planes.extend(
                (
                    (self.tx * self.forward + sign * self.side, 0.0),
                    (self.ty * self.forward + sign * self.up, 0.0),
                )
            )
        return planes


def closest_yz(triangles, yz):
    """Minimum distance to azimuth-independent swept surfaces, including edges."""
    p = triangles[:, :, 1:] - yz
    q = np.roll(p, 1, axis=1)
    v = q - p
    lengths = (v * v).sum(axis=2)
    f = np.clip(-(p * v).sum(axis=2) / np.maximum(lengths, 1e-18), 0.0, 1.0)
    near = p + f[:, :, None] * v
    cross = p[:, :, 0] * q[:, :, 1] - q[:, :, 0] * p[:, :, 1]
    inside = ((cross.min(axis=1) >= 0) | (cross.max(axis=1) <= 0)) & (
        abs(cross.sum(axis=1)) > 1.0e-10
    )
    if np.any(inside):
        return 0.0
    return float(np.sqrt((near * near).sum(axis=2).min()))


class Sweep:
    """A fixed-orientation carriage translating in X, including a spinning-wheel guard."""

    def __init__(self, scene):
        path = scene / "tug.cny"
        marks = positions(path)
        rail = np.stack([at(marks, f"Van_{i:03d}") for i in range(129)])
        if not np.allclose(rail[:, 1:], rail[0, 1:], rtol=0, atol=1e-6) or not np.all(
            np.diff(rail[:, 0]) > 0
        ):
            raise ValueError("The tug path must be a straight increasing X segment")
        self.lo, self.hi = rail[0, 0], rail[-1, 0]
        if abs(self.hi - self.lo - 54.0) > 1e-5:
            raise ValueError("Expected the complete 54 m tug route")
        raw, placement = native(path)
        offset = np.array([0, *rail[0, 1:]])
        triangles = raw["p"] * CONVERT + offset
        spin = np.array([item.motion.startswith("tire") for item in placement])[
            raw["instance"]
        ]
        self.rigid = triangles[~spin]
        # All rotations are about Y. Bound the rotating castings by the full
        # radius in X and Z rather than relying on one tire tread sample.
        wheel = []
        for index in np.unique(raw["instance"][spin]):
            tag = placement[index].motion.removeprefix("tire_")
            axle = at(marks, "Axle_" + tag) + offset
            vertices = triangles[raw["instance"] == index].reshape(-1, 3)
            radius = np.linalg.norm((vertices - axle)[:, (0, 2)], axis=1).max()
            wheel.extend(
                (axle[0] + x, y, axle[2] + z)
                for x in (-radius, radius)
                for y in (vertices[:, 1].min(), vertices[:, 1].max())
                for z in (-radius, radius)
            )
        self.wheels = np.array(wheel)
        self.cloud = np.vstack([self.rigid.reshape(-1, 3), self.wheels])
        self.low = self.cloud.min(axis=0)
        self.high = self.cloud.max(axis=0)

    def margin(self, view, overscan=1.0):
        """A separating plane for the entire sweep, without any temporal sampling.

        The outer bottom ray is the common tangent to the view cone in YZ.
        Positive clearance means even the convex hull of all vehicle positions
        lies outside. Negative clearance alone does not establish visibility.
        """
        side = 1 if view.forward[0] >= 0 else -1
        ray = view.forward + overscan * (view.tx * side * view.side - view.ty * view.up)
        n = np.array([-ray[2], ray[1]])
        if np.linalg.norm(n) < 1.0e-10:
            return None
        n /= np.linalg.norm(n)
        if (
            min(
                np.dot(
                    (
                        view.forward
                        + overscan * (i * view.tx * view.side + j * view.ty * view.up)
                    )[1:],
                    n,
                )
                for i in (-1, 1)
                for j in (-1, 1)
            )
            < -1e-10
        ):
            return None
        return float(view.eye[1:] @ n - (self.cloud[:, 1:] * n).sum(axis=1).max())

    def separation(self, view, overscan=1.0):
        # A finite aisle can also sit entirely beyond one side of the image.
        # Test all translated vertices against each side independently.
        certificates = [self.margin(view, overscan)]
        for direction, tangent in ((view.side, view.tx), (view.up, view.ty)):
            for sign in (-1, 1):
                n = view.forward * tangent * overscan + sign * direction
                n /= np.linalg.norm(n)
                shift = max(self.lo * n[0], self.hi * n[0])
                certificates.append(
                    float(view.eye @ n - (self.cloud * n).sum(axis=1).max() - shift)
                )
        return max(v for v in certificates if v is not None)

    def eye_clearance(self, view):
        """YZ is exact where every longitudinal slice passes the eye, else a lower bound."""
        yz = view.eye[1:]
        gap = closest_yz(self.rigid, yz)
        low = self.wheels.min(axis=0)[1:]
        high = self.wheels.max(axis=0)[1:]
        wheel = float(np.linalg.norm(np.maximum(np.maximum(low - yz, yz - high), 0.0)))
        return min(gap, wheel)

    def witness(self, view, near):
        """Solve the admissible translation interval of every rigid vertex analytically."""
        p = self.rigid.reshape(-1, 3) - view.eye
        low = np.full(len(p), self.lo)
        high = np.full(len(p), self.hi)
        for normal, bias in view.planes(near):
            v = (p * normal).sum(axis=1) + bias
            if normal[0] > 1.0e-10:
                np.maximum(low, -v / normal[0], out=low)
            elif normal[0] < -1.0e-10:
                np.minimum(high, -v / normal[0], out=high)
            else:
                high[v < 0] = -np.inf
        valid = high >= low
        if not valid.any():
            return None
        return [round(float(low[valid].min()), 4), round(float(high[valid].max()), 4)]

    def check(self, view, near):
        margin = self.separation(view)
        widened = self.separation(view, 1.02)
        clear = margin > 0
        eye = self.eye_clearance(view)
        near_corner = near * math.sqrt(1 + view.tx**2 + view.ty**2)
        witness = None if clear else self.witness(view, near)
        verdict = (
            "excluded" if clear else ("in_frustum" if witness else "not_certified")
        )
        return {
            "eye_clearance_lower_bound_m": round(eye, 5),
            "near_corner_radius_m": round(near_corner, 5),
            "near_plane_clear": bool(eye > near_corner),
            "verdict": verdict,
            "separating_margin_m": round(margin, 5),
            "overscan_2pct_margin_m": round(widened, 5),
            "vertex_entry_exit_x_m": witness,
        }


def desktop_clearance(stations, sweep):
    """Bound each preset eye-to-subject segment, not the distant background."""
    margin = math.inf
    for i in range(38):
        name = f"Screen_{i:02d}"
        for a, b in (
            ((0, 53, 3.1), (0, 0, 0)),
            ((65, 56, 25), (0, 28, -30)),
            ((75, 8, 59), (0, 85, 23)),
            ((93, 153, 77), (0, 39, -3)),
        ):
            margin = min(
                margin,
                at(stations, name, *a)[1] - sweep.high[1],
                at(stations, name, *b)[1] - sweep.high[1],
            )
    return round(float(margin), 4)


def daylight_glare(view, point, normal):
    """Geometric mirror alignment for daytime sun alone, without shading or occlusion."""
    toward = view.eye - point
    toward /= np.linalg.norm(toward)
    reflected = normal * (2 * normal.dot(toward)) - toward
    hours = np.linspace(6.0, 18.0, 721)
    elevation = np.deg2rad(np.maximum(6.0, 69 * np.sin((hours - 6) * math.pi / 12)))
    heading = np.deg2rad(131 + (hours + 7.5) % 24 * 15)
    sun = np.stack(
        (
            -np.cos(heading) * np.cos(elevation),
            np.sin(heading) * np.cos(elevation),
            np.sin(elevation),
        ),
        axis=1,
    )
    return round(math.degrees(math.acos(min(1.0, float((sun @ reflected).max())))), 3)


def panel(marks, key):
    """Publication.cpp lays each active surface 0.16 cm in front of its anchor."""
    w, h = marks[key]["w"], marks[key]["h"]
    return np.array(
        [at(marks, key, x * w, 0.16, z * h) for x in (-50, 50) for z in (-50, 50)]
    )


def grid(rect):
    a, b, c, _ = rect
    return np.array(
        [
            a + x * (c - a) + y * (b - a)
            for x in np.linspace(0, 1, 21)
            for y in np.linspace(0, 1, 13)
        ]
    )


def patches(triangles, width, depth, count):
    """Identify both upward triangles per ink chip by the authored edge lengths."""
    lengths = np.linalg.norm(np.roll(triangles, 1, axis=1) - triangles, axis=2)
    a, b, c = triangles.transpose(1, 0, 2)
    keep = np.cross(b - a, c - a)[:, 2] > 0
    for edge in (width, depth):
        keep &= np.isclose(lengths, edge, atol=0.00002).any(axis=1)
    if keep.sum() != 2 * count:
        raise ValueError(f"Expected {count} ink chips, found {keep.sum()} top faces")
    return triangles[keep]


class Studio:
    """Use the exported station meshes for both framing and occlusion."""

    def __init__(self, scene):
        self.marks = positions(scene / "stations.cny")
        self.marks.update(positions(scene / "instruments.cny"))
        faces, _ = native(scene / "apex.cny")
        pts = faces["p"] * CONVERT
        # World.cpp: the default car has a quarter turn and a small origin correction.
        car = (
            at(self.marks, "HeroModel")
            + pts[:, :, [1, 0, 2]] * [0.635, -0.635, 0.635]
            + [-0.19978 * 0.635, 0, 0.00075]
        )
        rows, placements = native(scene / "stations.cny")
        points = rows["p"] * CONVERT

        def mesh(*names):
            mask = np.array([item.name in names for item in placements])
            triangles = points[mask[rows["instance"]]]
            if not len(triangles):
                raise ValueError(f"Missing station geometry: {names}")
            return triangles

        # Actual chip dimensions from stations_press.contact and stations_print.swatches.
        charts = patches(
            mesh("Colour matching island"), 0.492 * 0.088, 0.386 * 0.208, 80
        )
        fan = patches(mesh("Prepress | desk"), 0.047, 0.046, 48)
        screens = {
            "model": {"screen": panel(self.marks, "ModelScreen")},
            "proofing": {
                "screen": panel(self.marks, "PrintScreen"),
                "design_page": panel(self.marks, "DesignPage"),
            },
            "plotter": {"plotter_page": panel(self.marks, "PlotterPage")},
        }
        self.rays = {
            key: {name: grid(p) for name, p in group.items()}
            for key, group in screens.items()
        }
        self.rays["proofing"].update(charts=charts.mean(axis=1), fan=fan.mean(axis=1))
        panels = [
            p[[0, 1, 2, 2, 1, 3]].reshape(-1, 3, 3)
            for group in screens.values()
            for p in group.values()
        ]
        tools, tool_parts = native(scene / "instruments.cny")
        is_gauge = np.array([part.name == "Tolerance gauge" for part in tool_parts])[
            tools["instance"]
        ]
        self.gauge = tools["p"][is_gauge] * CONVERT
        if not len(self.gauge):
            raise ValueError("Missing witness gauge")
        self.frames = screens
        self.frames["model"].update(
            car=car.reshape(-1, 3), gauge=self.gauge.reshape(-1, 3)
        )
        self.frames["proofing"].update(
            charts=charts.reshape(-1, 3), fan=fan.reshape(-1, 3)
        )
        # The frustum is convex. Testing both ends covers every scanner position.
        head = mesh("Scan carriage").reshape(-1, 3)
        self.frames["plotter"].update(
            printer=mesh("Giclee press").reshape(-1, 3),
            tray=mesh("Outfeed table | legs", "Outfeed table | media").reshape(-1, 3),
            scanner=np.vstack([head + [x, 0, 0] for x in SCANNER_X[[0, -1]]]),
        )
        # Test the scan head's front status strip every 5 cm or less as it
        # crosses the rail (stations_print.scan_head and PressMotion.h).
        strip = at(self.marks, "Scanner", 0, 14.55, 4.9)
        self.rays["plotter"]["scanner_strip"] = np.array(
            [strip + [x, 0, 0] for x in SCANNER_X]
        )
        if "bpy" in sys.modules:
            # Only the south work cells can intersect these short sight lines.
            opaque = (points[:, :, 1].min(axis=1) < -12) & (
                rows["kind"] != meshcheck.KINDS.index("glass")
            )
            moving = np.array(
                [
                    item.name in ("Scan carriage", "Outbox carriage")
                    for item in placements
                ]
            )[rows["instance"]]
            self.scanner = mesh("Scan carriage")
            self.cart = mesh("Outbox carriage")
            self.fixed = np.vstack(
                [
                    points[opaque & ~moving],
                    car,
                    tools["p"][~is_gauge] * CONVERT,
                    *panels,
                ]
            )
            self.blockers = np.vstack([self.fixed, self.scanner, self.cart])

    def framing(self, subject, view):
        result = {
            "eye": view.eye.tolist(),
            "aim": view.aim.tolist(),
            "horizontal_fov": view.fov,
            "full_frame_lens_mm": round(18.0 / view.tx, 4),
        }
        for name, points in self.frames[subject].items():
            result[name + "_rect"] = view.rect(points)
        if subject == "model":
            monitor = self.frames[subject]["screen"].mean(axis=0)
            up = np.array([0.0, 0.0, 1.0])
            result.update(
                monitor_sun_min_deg=daylight_glare(
                    view, monitor, np.array([0.0, -1.0, 0.0])
                ),
                bench_sun_min_deg=daylight_glare(
                    view, np.array([-14.35, -19.58, 0.972]), up
                ),
                keyboard_sun_min_deg=daylight_glare(
                    view, np.array([-16.24, -19.63, 0.762]), up
                ),
            )
        return result


def spatial(points, triangles=None):
    from mathutils.bvhtree import BVHTree

    if triangles is None:
        points = points.reshape(-1, 3)
        triangles = np.arange(len(points)).reshape(-1, 3)
    return BVHTree.FromPolygons(points.tolist(), triangles.tolist(), all_triangles=True)


def visible_mask(view, points, blockers, travel=0.0):
    """Test rays against meshes translated in X, leaving the camera projection fixed."""
    from mathutils import Vector

    origin = Vector(view.eye)
    eye = origin - Vector((travel, 0, 0))
    uv = view.uv(points)
    visible = ((uv >= 0.0) & (uv <= 1.0)).all(axis=1)
    for i in np.flatnonzero(visible):
        ray = Vector(points[i]) - origin
        direction = ray.normalized()
        # Stop just short of the target surface, including on thin ink patches.
        visible[i] = all(
            tree.ray_cast(eye, direction, ray.length - 0.0002)[0] is None
            for tree in blockers
        )
    return visible


def coverage(view, points, blockers):
    """Count in-frame rays that reach the target before any opaque obstruction."""
    return int(visible_mask(view, points, blockers).sum())


def press_visibility(view, targets, fixed, scanner, cart):
    """A nozzle can cover only its own pass. Every point must become visible."""
    page, strip = targets["plotter_page"], targets["scanner_strip"]
    clear = visible_mask(view, page, fixed)
    indicator = visible_mask(view, strip, fixed)
    for offset in DELIVERY_X:
        clear &= visible_mask(view, page, [cart], offset)
        indicator &= visible_mask(view, strip, [cart], offset)
    seen = np.zeros(len(page), dtype=bool)
    minimum = len(page)
    # Grid rows run from the free edge back to the slot. The 25 cm row
    # spacing exceeds the 16.7 cm swath, so only the last row is in process.
    dry = clear.reshape(-1, 13)[:, :-1].copy()
    for i, offset in enumerate(SCANNER_X):
        active = clear & visible_mask(view, page, [scanner], offset)
        seen |= active
        dry &= active.reshape(-1, 13)[:, :-1]
        minimum = min(minimum, int(active.sum()))
        indicator[i] &= visible_mask(view, strip[i : i + 1], [scanner], offset)[0]
    return {
        "plotter_page": {
            "samples": len(page),
            "clear": int(seen.sum()),
            "minimum_at_once": minimum,
        },
        "dry_print": {"samples": dry.size, "clear": int(dry.sum())},
        "scanner_strip": {"samples": len(strip), "clear": int(indicator.sum())},
    }


def read_mesh(mesh):
    mesh.calc_loop_triangles()
    vertices = np.empty(3 * len(mesh.vertices), dtype=np.float32)
    mesh.vertices.foreach_get("co", vertices)
    faces = np.empty(3 * len(mesh.loop_triangles), dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", faces)
    return vertices.reshape(-1, 3), faces.reshape(-1, 3)


class Worker:
    """Reuse a single posed hierarchy. Each pose has a separate peer occlusion tree."""

    def __init__(self, members, marks, number, mode, finish, mount):
        self.seed = number * 1.0199
        self.mode = mode
        matrix = meshcheck.matrix(marks[mount]["t"])
        self.base = matrix[:3, 3] * CONVERT
        # Mirror Unreal's Y axis on both sides of the local rotation.
        flip = np.diag([1, -1, 1])
        self.rotation = flip @ matrix[:3, :3] @ flip
        head = next(
            ob
            for ob in members
            if "cp_head" in ob.parent
            and any(finish in mat.name for mat in ob.data.materials)
        )
        self.badge = head.parent["cp_head"]
        self.meshes = []
        indices = []
        start = 0
        for ob in members:
            if "cp_head" in ob.parent and ob != head:
                continue
            vertices, faces = read_mesh(ob.data)
            indices.append(faces + start)
            start += len(vertices)
            joint = ob.parent.get("cp_joint", "")
            part = None
            if ob == head:
                part = "badge"
            elif joint.startswith(
                ("index", "middle", "thumb", "little", "ring", "wrist")
            ):
                part = "left" if joint.endswith("_l") else "right"
            count = 127 if ob == head else 9
            samples = np.linspace(0, len(vertices) - 1, count, dtype=int)
            self.meshes.append((ob, vertices, part, samples, joint))
        self.faces = np.vstack(indices)

    def pose(self, root, seconds):
        import bpy
        import robots

        robots.pose(root, self.mode, seconds, self.seed, self.badge)
        bpy.context.view_layer.update()
        points = []
        groups = {"badge": [], "left": [], "right": []}
        pointer = {"Match": "index_tip_l", "Compare": "index_tip_r"}.get(self.mode)
        for ob, vertices, part, samples, joint in self.meshes:
            transform = np.asarray(ob.matrix_world)
            local = vertices @ transform[:3, :3].T + transform[:3, 3]
            world = local @ self.rotation.T + self.base
            points.append(world)
            if part:
                groups[part].append(world[samples])
            if joint == pointer:
                groups["pointing_tip"] = [world[samples]]
        cloud = {name: np.vstack(p) for name, p in groups.items()}
        return cloud, spatial(np.vstack(points), self.faces)


def visibility(studio, views):
    """Sample one full proofing cycle, excluding a worker's own mesh from its rays."""
    import bpy
    import robots

    if not bpy.app.background:
        raise RuntimeError("Run the worker pass in background Blender")
    tree = spatial(studio.blockers)
    fixed = spatial(studio.fixed)
    scanner, cart = spatial(studio.scanner), spatial(studio.cart)
    gauge = spatial(studio.gauge)
    gauge_samples = studio.gauge.mean(axis=1)[::11]
    root = robots.build()
    bpy.context.view_layer.update()
    members = [o for o in root.children_recursive if o.type == "MESH"]
    # Team.cpp actor numbers select the runtime phase. The badge material also
    # identifies the head in master.py, independent of object name suffixes.
    crew = {
        "model": {
            "inspector": (38, "Inspect", "Burnt tangerine", "Inspector"),
            "witness": (41, "Tool", "Lilac glass enamel", "Witness"),
        },
        "proofing": {
            "matcher": (50, "Match", "Cobalt glaze", "ProofWest"),
            "comparer": (51, "Compare", "Lilac glass enamel", "ProofEast"),
            "press": (40, "Print", "Lilac glass enamel", "Printer"),
        },
        "plotter": {},
    }
    frames = 24
    period = math.tau / 0.531
    result = {}
    for subject, roles in crew.items():
        keys = (subject, "observed_" + subject)
        workers = {
            name: Worker(members, studio.marks, *params)
            for name, params in roles.items()
        }
        for key in keys:
            if subject == "plotter":
                rays = press_visibility(
                    views[key], studio.rays[subject], [fixed, gauge], scanner, cart
                )
            else:
                rays = {
                    name: {
                        "samples": len(p),
                        "clear": coverage(views[key], p, [tree, gauge]),
                    }
                    for name, p in studio.rays[subject].items()
                }
            result[key] = {"surfaces": rays, "workers": {}}
        if not workers:
            continue
        for i in range(frames):
            poses = {
                name: worker.pose(root, i * period / frames)
                for name, worker in workers.items()
            }
            for key in keys:
                view = views[key]
                for name, (cloud, _) in poses.items():
                    peers = [
                        other for whom, (_, other) in poses.items() if whom != name
                    ]
                    stats = result[key]["workers"].setdefault(name, {})
                    for part, vertices in cloud.items():
                        clear = coverage(view, vertices, [tree, gauge, *peers]) / len(
                            vertices
                        )
                        stats.setdefault(part, []).append(clear)
                    if name == "witness":
                        # The held gauge itself conceals fingers. Measure visibility
                        # of its silhouette separately, keeping it in the hand rays.
                        clear = coverage(view, gauge_samples, [tree, *peers]) / len(
                            gauge_samples
                        )
                        stats.setdefault("gauge", []).append(clear)
                if subject == "proofing":
                    # The readers intentionally touch the chips. Test the line past
                    # the foreground operator separately from that intentional overlap.
                    charts = studio.rays[subject]["charts"]
                    count = coverage(view, charts, [tree, poses["press"][1]])
                    result[key].setdefault("charts_past_operator", []).append(count)
        for key in keys:
            row = result[key]
            if "charts_past_operator" in row:
                row["min_charts_past_operator"] = min(row.pop("charts_past_operator"))
            for stats in row["workers"].values():
                stats["hands"] = np.mean([stats["left"], stats["right"]], axis=0)
                for part, fractions in stats.items():
                    stats[part] = {
                        "clear_fraction": round(float(np.mean(fractions)), 4),
                        "minimum_frame": round(float(min(fractions)), 4),
                    }
    return {"pose_count": frames, "period_s": round(period, 5), "shots": result}


def validate(report):
    """Check only the three close-ups. The aisle belongs in some wider shots."""
    for subject in BASELINE:
        data = report["shots"][subject]
        if data["overscan_2pct_margin_m"] <= 0 or not data["near_plane_clear"]:
            raise AssertionError(f"Tug clearance failed for {subject}: {data}")
        for key, rect in report["framing"][subject].items():
            if key.endswith("_rect") and (min(rect) < 0.025 or max(rect) > 0.975):
                raise AssertionError(f"Unsafe {subject} {key}: {rect}")
    if "visibility" not in report:
        return
    shots = report["visibility"]["shots"]
    for subject in BASELINE:
        row = shots[subject]
        original = shots["observed_" + subject]
        for name, sample in row["surfaces"].items():
            # Fanned cards partly cover one another, unlike side-by-side charts.
            minimum = (
                original["surfaces"][name]["clear"]
                if name == "fan"
                else sample["samples"]
            )
            if sample["clear"] < minimum:
                raise AssertionError(f"Obstructed {subject} {name}: {sample}")
            if (
                name == "plotter_page"
                and sample["minimum_at_once"] < 0.985 * sample["samples"]
            ):
                raise AssertionError(f"Excess printhead occlusion: {sample}")
        for name, stats in row["workers"].items():
            if stats["badge"]["minimum_frame"] < 0.95:
                raise AssertionError(f"Obstructed {name} badge: {stats}")
            baseline = original["workers"][name]["hands"]["clear_fraction"]
            if stats["hands"]["clear_fraction"] < baseline - 0.005:
                raise AssertionError(f"Reduced {name} hand visibility: {stats}")
            if "gauge" in stats and stats["gauge"]["minimum_frame"] < 0.9:
                raise AssertionError(f"Obstructed {name} gauge: {stats}")
            if "gauge" not in stats and stats["hands"]["minimum_frame"] < 0.1:
                raise AssertionError(f"Obstructed {name} hands: {stats}")
            if "pointing_tip" in stats and stats["pointing_tip"]["minimum_frame"] < 0.2:
                raise AssertionError(f"Hidden {name} gesture: {stats}")
    proof = shots["proofing"]
    if proof["min_charts_past_operator"] != proof["surfaces"]["charts"]["samples"]:
        raise AssertionError("Foreground operator obstructs the proof charts")


def run(scene, near):
    sweep = Sweep(scene)
    shots = presets(scene)
    shots.update(("observed_" + name, pose) for name, pose in BASELINE.items())
    views = {name: View(pose) for name, pose in shots.items()}
    studio = Studio(scene)
    report = {
        "travel_x_m": [float(sweep.lo), float(sweep.hi)],
        "near_m": near,
        "tug_min": sweep.low.tolist(),
        "tug_max": sweep.high.tolist(),
        "desk_sightline_clearance_m": desktop_clearance(studio.marks, sweep),
        "shots": {},
        "framing": {},
    }
    for name, view in views.items():
        data = sweep.check(view, near)
        report["shots"][name] = data
        print(
            name,
            data["verdict"],
            "2% overscan margin (m)",
            data["overscan_2pct_margin_m"],
            flush=True,
        )
        subject = name.removeprefix("observed_")
        if subject in BASELINE:
            report["framing"][name] = studio.framing(subject, view)
    if "bpy" in sys.modules:
        report["visibility"] = visibility(studio, views)
        for key, row in report["visibility"]["shots"].items():
            print(key, row, flush=True)
    return report


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--scene", type=Path, default=HERE.parent / "Saved" / "Scene")
    args.add_argument("--out", type=Path)
    args.add_argument("--near", type=float, default=0.10)
    flags = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    opts = args.parse_args(flags)
    if not 0 < opts.near < math.inf:
        args.error("--near must be positive and finite")
    results = run(opts.scene, opts.near)
    if opts.out:
        opts.out.write_text(
            json.dumps(results, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
    validate(results)
