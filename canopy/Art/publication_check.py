"""Numerical check of the four publication cameras and their eight surfaces.

Run python -B Art/publication_check.py [--scene Saved/Scene] [--out report.json].
Uses the exported Apex triangles, station anchors, native camera parameters and
the print shader's UV transform. No renderer, Blender session or profile is used.
Rectangles are left, top, right, bottom in normalized coordinates. The check
covers fully revealed plates, not intermediate print animation or occlusion.
"""

from __future__ import annotations

import argparse
import ast
from itertools import product
import json
import math
from pathlib import Path
import re
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "Art"))
import shot_check as shot  # noqa: E402

NUMBER = r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)[fF]?"
STEP = 0.5
APEX = (0.05, 0.08, 0.95, 0.92)
IMPORT = (0.07, 0.11, 0.93, 0.89)
SURFACES = {
    "ModelScreen",
    "PrintScreen",
    "PlotterPage",
    "DesignPage",
    "Delivery",
    "Gallery_00",
    "Gallery_01",
    "Gallery_02",
}


def compact(text):
    return re.sub(r"\s+", "", re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.S))


def literal(path, name):
    """Read data literals without importing the engine's material builder."""
    for stmt in ast.parse(path.read_text(encoding="utf-8-sig")).body:
        if isinstance(stmt, ast.Assign) and any(
            isinstance(key, ast.Name) and key.id == name for key in stmt.targets
        ):
            return ast.literal_eval(stmt.value)
    raise ValueError(f"Missing {name} in {path.name}")


def one(src, pattern):
    matches = list(re.finditer(pattern, src))
    if len(matches) != 1:
        raise ValueError(
            f"Expected one native expression matching {pattern}, found {len(matches)}"
        )
    return matches[0].groups()


def values(src, expression):
    """Each # stands for one numeric literal, the rest must match the source."""
    pattern = NUMBER.join(map(re.escape, compact(expression).split("#")))
    return tuple(map(float, one(src, pattern)))


def rotation(degrees):
    angle = math.radians(degrees)
    c, s = math.cos(angle), math.sin(angle)
    return np.array(((c, -s, 0), (s, c, 0), (0, 0, 1)))


def cameras(cpp):
    """Parse the actual capture offsets, horizontal FOVs and oscillation limits."""
    for expr in (
        "Focus.Offset=Locations[I];",
        "Focus.Fov=Angles[I];",
        "Camera->FOVAngle=Angles[I];",
        "Cam.Offset.RotateAngleAxis(Phase,V::UpVector)",
        "Target+Delta,(-Delta).Rotation()",
    ):
        if expr not in cpp:
            raise ValueError(f"Native camera expression changed: {expr}")
    (offsets,) = one(cpp, r"Locations\[\]=\{([^;]+)\};")
    (angles,) = one(cpp, r"Angles\[\]=\{([^;]+)\};")
    positions = [values(row, "{#,#,#}") for row in re.findall(r"\{[^{}]+\}", offsets)]
    fovs = [float(a.rstrip("fF")) for a in angles.rstrip(",").split(",")]
    sweeps = re.findall(
        r"Expose\((\d+),FMath::Sin\(Seconds\*" + NUMBER + r"\)\*" + NUMBER + r"\);", cpp
    )
    if (
        len(positions) != 4
        or len(fovs) != 4
        or not sweeps
        or len(sweeps) != len(re.findall(r"Expose\(\d+,", cpp))
    ):
        raise ValueError("Unrecognised capture array or yaw expression")
    turns = {int(i): abs(float(angle)) for i, _, angle in sweeps}
    if len(turns) != len(sweeps) or not turns.keys() <= set(range(4)):
        raise ValueError("Duplicate or unknown moving camera")
    numerator, denominator = values(cpp, "InitCustomFormat(W, W * # / #,")
    if not math.isclose(denominator / numerator, shot.ASPECT):
        raise ValueError("Capture aspect changed, update the projection model")
    return [
        (v, fov, turns.get(i, 0.0)) for i, (v, fov) in enumerate(zip(positions, fovs))
    ]


def subjects(scene, cpp, world, marks):
    hero = shot.at(marks, "HeroModel")
    mark = 'Desks->Marks.FindChecked(TEXT("HeroModel"))'
    offset = values(cpp, mark + ".Location.GetLocation() + V(#, #, #);")
    (original,) = values(world, f"Hero = Draw.Place(Apex, ModelAt({mark}, #));")
    (angle,) = values(
        world, "ModelAt(const Fixture& Mark, double Scale, double Turn = #,"
    )
    shift, height = values(world, "Centered ? 0. : # * Scale, #)));")
    scale, yaw = values(
        world, f"Hero = Draw.Place(Model, ModelAt({mark}, #, #, Centered));"
    )
    faces, _ = shot.native(scene / "apex.cny")
    vertices = np.unique(faces["p"].reshape(-1, 3), axis=0).astype(float)
    # Apply World.cpp's model transform in UE centimetres before mirroring Y
    # for the right-handed metre convention used by shot_check.View.
    placed = (vertices * original + (0.0, shift * original, height)) @ rotation(angle).T
    car = hero + placed * shot.CONVERT
    target = hero + np.array(offset) * shot.CONVERT

    # The importer uniformly scales up to one limiting dimension. Include
    # flat sheets, needle-like solids and full boxes along each principal axis.
    limits = np.array(literal(ROOT / "station" / "objects.py", "_FIT"))
    ratios = (0.0, 1e-5, 0.01, 0.1, 0.25, 0.5, 1.0)
    dims = (
        np.array(
            [v for v in product(ratios, repeat=3) if max(v) == 1 and v.count(0.0) < 2]
        )
        * limits
    )
    # FBox is world-axis aligned after placement. Centering cancels translation.
    extents = (dims @ np.abs(rotation(yaw)).T) * scale * 0.5
    corners = extents[:, None, :] * np.array(list(product((-1.0, 1.0), repeat=3)))
    return car, target, corners


def fit_parameters(cpp):
    if "Range=FMath::Max(Range,Span/Tan-P.X);" not in cpp:
        raise ValueError("Imported camera fit changed")
    (floor,) = values(cpp, "double Range = #;")
    width, ratio, height = values(
        cpp, "Max(FMath::Abs(P.Y) / #, FMath::Abs(P.Z) / (# * #))"
    )
    (far,) = values(cpp, "Camera->MaxViewDistanceOverride = #;")
    limit, pad = values(
        cpp, "MaxViewDistanceOverride = FMath::Max(#, Range + Extent.Size() + #);"
    )
    return floor / 100, width, ratio * height, far / 100, limit / 100, pad / 100


def bounds(uv):
    return np.r_[uv.min(axis=0), uv.max(axis=0)]


def distances(rect, safe):
    return (np.asarray(rect) - safe) * [1, 1, -1, -1]


def sweep(camera, points, target, boxes, fit):
    offset, fov, turn = camera
    floor, width, height, far, limit, pad = fit
    phases = np.unique(np.r_[np.arange(-turn, turn, STEP), -turn, 0.0, turn])
    samples = {"apex": [], "imports": []}
    depths, clearances, ranges = [], [], []
    radii = np.linalg.norm(boxes[:, 0], axis=1)
    for phase in phases:
        eye = target + (rotation(phase) @ offset) * shot.CONVERT
        view = shot.View((eye, target, fov))
        samples["apex"].append(bounds(view.uv(points)))
        # Native Aim.UnrotateVector orders components forward/right/up.
        # The QA view uses right/up/forward instead.
        right, up, forward = np.moveaxis(boxes @ view.basis, -1, 0)
        span = np.maximum(np.abs(right) / width, np.abs(up) / height)
        distance = np.maximum(floor, (span / view.tx - forward).max(axis=1))
        # Uniformly rescale each box around the target to reuse the independent
        # perspective projection at this pose for all camera distances at once.
        eye_range = np.linalg.norm(eye - target)
        equivalent = target + boxes * (eye_range / distance)[:, None, None]
        samples["imports"].append(bounds(view.uv(equivalent.reshape(-1, 3))))
        car_depth = (points - eye) @ view.forward
        box_depth = distance[:, None] + forward
        depths.append(
            (
                min(car_depth.min(), box_depth.min()),
                max(car_depth.max(), box_depth.max()),
            )
        )
        cutoff = np.maximum(limit, distance + radii + pad)
        clearances.append(
            min(
                far - np.linalg.norm(points - eye, axis=1).max(),
                (cutoff - distance - radii).min(),
            )
        )
        ranges.extend((distance.min(), distance.max()))
    result = {
        "offset_cm": offset,
        "horizontal_fov": fov,
        "yaw_limit": turn,
        "samples": len(phases),
        "nearest_m": min(d[0] for d in depths),
        "farthest_m": max(d[1] for d in depths),
        "far_clearance_m": min(clearances),
        "import_range_m": [min(ranges), max(ranges)],
    }
    for key, rects in samples.items():
        by_edge = np.array(rects).T
        indices = [
            np.argmin(col) if i < 2 else np.argmax(col) for i, col in enumerate(by_edge)
        ]
        result[key] = by_edge[np.arange(4), indices].tolist()
        result[key + "_yaw"] = phases[indices].tolist()
    return result


def materials(shader):
    left, right = values(shader, "margin=step(uv.x,#)+step(#,uv.x);")
    (top,) = values(shader, "top=step(uv.y,#);")
    (bottom,) = values(shader, "bar=step(#,uv.y);")
    cut, print_scale, start, gallery_scale, screen_scale = values(
        shader, "float scale = Edition >= # ? # : (Edition > # ? # : #);"
    )
    split, print_v, other_v = values(shader, "float centerV = Edition >= # ? # : #;")
    u, factor, n, d, minimum, bias = values(
        shader,
        "float2 sheet = (uv-float2(#,centerV))*float2(#,(#/#)/max(Aspect,#))/scale+#;",
    )
    if "Texture2DSample(Plate,PlateSampler,sheet)" not in shader:
        raise ValueError("Publication sample coordinates changed")

    def transform(edition, aspect):
        scale = (
            print_scale
            if edition >= cut
            else gallery_scale
            if edition > start
            else screen_scale
        )
        center = (u, print_v if edition >= split else other_v)
        # Invert the shader's paper-to-source lookup to place the subject.
        stretch = np.array([scale / factor, scale * max(aspect, minimum) * d / n])
        if np.any(stretch <= 0.0) or not math.isclose(
            aspect * stretch[0] / stretch[1], shot.ASPECT, rel_tol=1e-6
        ):
            raise ValueError("Distorted publication aspect ratio")
        return center, stretch, bias

    return (left, top, right, bottom), transform


def run(scene, near=0.10):
    source = ROOT / "Source" / "Canopy"
    cpp = compact((source / "Publication.cpp").read_text(encoding="utf-8-sig"))
    world = compact((source / "World.cpp").read_text(encoding="utf-8-sig"))
    shader = compact(literal(ROOT / "Tools" / "surfaces.py", "ILLUSTRATION"))
    trim, transform = materials(shader)
    (coverage_cm,) = values(shader, "float coverage=1.-step(#,depth);")
    if 'SetScalarParameterValue(TEXT("Aspect"),float(A/B))' not in cpp:
        raise ValueError("Native plate aspect binding changed")
    marks = shot.positions(scene / "stations.cny")
    car, target, boxes = subjects(scene, cpp, world, marks)
    fit = fit_parameters(cpp)
    lenses = [sweep(cam, car, target, boxes, fit) for cam in cameras(cpp)]
    errors = []
    for i, lens in enumerate(lenses):
        for key, safe in (("apex", APEX), ("imports", IMPORT)):
            if distances(lens[key], safe).min() < -1e-9:
                errors.append(f"Lens {i} {key} outside camera safety margins")
        if (
            lens["nearest_m"] <= near
            or lens["far_clearance_m"] <= 0
            or lens["farthest_m"] >= coverage_cm / 100
        ):
            errors.append(f"Lens {i} depth clipping")

    mounts = re.findall(r'Mount\(TEXT\("(\w+)"\),(\d+),(true|false),(\d+)\);', cpp)
    if len(mounts) != len(SURFACES) or {row[0] for row in mounts} != SURFACES:
        raise ValueError("Unexpected publication surfaces")
    proof_w, proof_h = values(
        cpp, "A = bProof ? # : F.W * .5, B = bProof ? # : F.H * .5;"
    )
    surfaces = {}
    for name, lens, paper, edition in mounts:
        mark = marks[name]
        w, h = (
            (proof_w / 50, proof_h / 50)
            if name == "Delivery"
            else (mark["w"], mark["h"])
        )
        center, stretch, bias = transform(int(edition), w / h)
        data = {
            "lens": int(lens),
            "edition": int(edition),
            "paper": paper == "true",
            "size_m": [w, h],
            "center": center,
            "scale": stretch.tolist(),
        }
        for key in ("apex", "imports"):
            rect = np.array(lenses[int(lens)][key]).reshape(2, 2)
            printed = ((rect - bias) * stretch + center).ravel()
            margin = distances(printed, trim)
            data[key] = printed.tolist()
            data[key + "_trim_clearance_mm"] = (margin * [w, h, w, h] * 1000).tolist()
            if margin.min() <= 0:
                errors.append(f"{name} clips {key} at the printed trim")
        surfaces[name] = data
    return {
        "vertices": len(car),
        "import_boxes": len(boxes),
        "yaw_step": STEP,
        "near_m": near,
        "depth_cutoff_m": coverage_cm / 100,
        "poses": sum(x["samples"] for x in lenses),
        "import_fits": len(boxes) * sum(x["samples"] for x in lenses),
        "apex_safe": APEX,
        "imports_safe": IMPORT,
        "lenses": lenses,
        "trim": trim,
        "surfaces": surfaces,
        "errors": errors,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, default=ROOT / "Saved" / "Scene")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--near", type=float, default=0.10)
    args = parser.parse_args()
    if not 0 < args.near < math.inf:
        parser.error("--near must be positive and finite")
    report = run(args.scene, args.near)
    if args.out:
        args.out.write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
    print(
        f"{report['vertices']} vertices, {report['import_boxes']} transformed boxes per yaw"
    )
    for i, lens in enumerate(report["lenses"]):
        print(
            f"Lens {i}, {lens['samples']} poses, nearest {lens['nearest_m']:.4f} m, "
            f"Apex {np.round(lens['apex'], 5)}, imports {np.round(lens['imports'], 5)}"
        )
    for name, page in report["surfaces"].items():
        gaps = [min(page[key + "_trim_clearance_mm"]) for key in ("apex", "imports")]
        print(
            f"{name}: trim clearance {gaps[0]:.2f} mm (Apex), {gaps[1]:.2f} mm (imports)"
        )
    if report["errors"]:
        raise SystemExit("\n".join(report["errors"]))
    print("All publication cameras and plates clear the requested margins.")


if __name__ == "__main__":
    main()
