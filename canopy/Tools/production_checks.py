"""Visual and mechanical acceptance for the isolated production rehearsal.

These regions belong to the named, fixed 4K cameras in production_rehearsal.
They check native PNGs or decoded recording frames without altering a pixel.
Only the supplied test commission is suitable for the paper coverage check.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

import numpy as np
from PIL import Image

SIZE = (3840, 2160)
MONITORS = ("cad_lamp", "cad_pavilion", "cad_plane", "print_preview")
SHEETS = ("sheet_8", "sheet_41", "sheet_76")
EDITOR = ("writing_120", "line_120")
# Interior of the display surface, excluding the label, frame and room.
VIEW = (1310, 447, 2220, 1040)
# The sloped output tray. No part of the gallery lies inside this rectangle.
FEED = (1510, 858, 2725, 1458)
BUFFER = (1450, 610, 3130, 1610)
FIRST_FILE = (980, 1300, 2280, 1970)
EDITED_LINE = (1020, 890, 3090, 990)
PATCH_AREA = (1020, 357, 2050, 816)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fingerprint(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def proof_paths(folder, studio, report):
    raw = bool(studio)
    rows = (
        [(p["subject"], p["name"]) for p in report["photos"]]
        if raw
        else [
            (name, f"shot-{i:03}.png")
            for i, (_, name) in enumerate(report["stills"], 1)
        ]
    )
    directory = (studio / "Proofs" if raw else folder).resolve(strict=True)
    table = {}
    for subject, name in rows:
        path = directory / name
        require(
            re.fullmatch(r"[a-z0-9_]+", subject) and subject not in table,
            "Invalid or duplicate studio subject",
        )
        require(
            re.fullmatch(
                r"Canopy-[0-9-]+(?: \([0-9]+\))?\.png" if raw else r"shot-\d{3}\.png",
                name,
            )
            and path.resolve(strict=True).parent == directory
            and path.is_file()
            and not path.is_symlink(),
            "Expected a direct PNG in the private proof directory",
        )
        table[subject] = path
    require(len(set(table.values())) == len(rows), "Repeated source file")
    return table


def region(path, bounds):
    with Image.open(path) as image:
        require(image.size == SIZE and image.format == "PNG", "Expected a UHD PNG")
        return np.asarray(image.crop(bounds).convert("L"), dtype=np.int16)


def editor_transition(diff, saved, body):
    """The short red patch must give way to a full-height C++ window."""

    def red_fraction(rgb):
        red, green, blue = rgb.astype(np.float32).transpose(2, 0, 1)
        return float(((red > 62) & (red > 1.6 * green) & (red > 1.6 * blue)).mean())

    before = red_fraction(diff)
    after = red_fraction(saved)
    ink = float((body.max(axis=2) > 116).mean())
    require(before > 0.06, "Missing changed lines on the original side")
    require(after < before / 3 and ink > 0.012, "Saved file still shows the comparison")
    return {
        "diff_removed": round(before, 6),
        "saved_removed": round(after, 6),
        "saved_body_glyphs": round(ink, 6),
    }


def edited_line(first, last, before, after):
    """Verify new glyphs at line 120 while the context below remains still."""
    context = float((np.abs(first.astype(np.int16) - last) > 26).mean())
    added = float((after > 104).mean() - (before > 104).mean())
    require(context < 0.025, "The replay point still shows a different document")
    require(added > 0.007, "Line 120 did not gain visible glyphs")
    return {"context_change": round(context, 6), "line_glyph_gain": round(added, 6)}


def gutter_symbols(panel):
    """Check the rendered minus and plus shapes at the fixed 4K diff lens."""
    counts = {"removed": 0, "added": 0}
    for kind, left, count in (("removed", 1016, 2), ("added", 2356, 5)):
        for i in range(count):
            top = 384 + 57 * i
            area = panel[top : top + 36, left : left + 24] > 88
            ys, xs = np.nonzero(area)
            require(xs.size > 0, "Missing comparison symbol")
            height, width = int(np.ptp(ys)) + 1, int(np.ptp(xs)) + 1
            # A missing-font box lights up all four corners. A plus has
            # a single central stem, and a minus has no tall edge at all.
            rows, cols = area.sum(axis=1), area.sum(axis=0)
            bar = rows.max() >= 0.62 * width and width >= 10
            if kind == "removed":
                valid = bar and height <= 9
            else:
                stem = np.flatnonzero(cols >= 0.6 * height)
                valid = (
                    bar
                    and height >= 11
                    and 0 < stem.size <= 9
                    and np.ptp(stem) < 9
                    and abs(
                        float(np.mean(stem)) - 0.5 * (int(xs.max()) + int(xs.min()))
                    )
                    < 4.5
                )
            require(valid, f"Unexpected {kind} glyph at diff row {i + 1}")
            counts[kind] += 1
    return counts


def appearance(cameras, sheets, editor):
    result, means = {}, {}
    for name in MONITORS:
        values = cameras[name]
        mean, sigma = float(values.mean()), float(values.std())
        require(
            7 < mean < 247 and sigma > 4, "Missing or flat monitor region in " + name
        )
        means[name] = dict(mean=round(mean, 3), deviation=round(sigma, 3))
    distances = [
        float(np.abs(cameras[a].astype(np.int16) - cameras[b]).mean())
        for i, a in enumerate(MONITORS)
        for b in MONITORS[i + 1 :]
    ]
    require(min(distances) > 1.0, "One monitor repeated the previous work product")
    result["monitor_luma"] = means
    result["minimum_between_monitors"] = round(min(distances), 3)
    areas = [float((sheets[name] > 140).mean()) for name in SHEETS]
    require(
        areas[0] + 0.055 < areas[1] and areas[1] + 0.11 < areas[2],
        "The paper did not advance across the output tray",
    )
    result["tray_light_fraction"] = [round(x, 4) for x in areas]
    first, last = (editor[key].astype(np.int16) for key in EDITOR)
    change = float((np.abs(first - last) > 24).mean())
    require(0.00008 < change < 0.18, "No localized change in the confirmed source view")
    result["editing_region_change"] = round(change, 7)
    return result


def mechanics(rows):
    results = []
    overlap = set.intersection(
        *[{r[1] for r in rows if r[0] == i and 0 < r[2] < 1} for i in range(3)]
    )
    require(len(overlap) > 8, "No concurrent three-axis build")
    for bay in range(3):
        trace = [r for r in rows if r[0] == bay and r[3] is not None]
        require(len(trace) >= 20 and any(r[5] for r in trace), "No observed deposition")
        require(
            all(0 <= prev[2] <= now[2] <= 1 for prev, now in zip(trace, trace[1:])),
            "Observed a backwards print",
        )
        positions = np.asarray([r[3] for r in trace], dtype=float)
        spread = np.ptp(positions, axis=0)
        require(
            positions.shape == (len(trace), 3)
            and np.isfinite(positions).all()
            and min(spread) > 2,
            "Missing tool axis",
        )
        require(max(r[2] for r in trace) > 0.94, "Incomplete motion sample")
        results.append(
            dict(
                bay=bay,
                samples=len(trace),
                depositing=sum(bool(r[5]) for r in trace),
                layers=max(r[6] or 0 for r in trace),
                moves=max(r[7] or 0 for r in trace),
                travel_span_cm=[round(float(v), 3) for v in spread],
            )
        )
    return dict(bays=results, concurrent_samples=len(overlap))


def verify(folder, studio=None, save=None):
    data = json.loads((folder / "production.json").read_bytes())
    stream = json.loads((folder / "report.json").read_bytes())
    require(
        stream.get("synthetic") is True
        and not stream.get("error")
        and tuple(stream["frame_size"]) == SIZE,
        "Expected completed isolated 4K work",
    )
    table = proof_paths(folder, studio, data)
    result = appearance(
        {name: region(table[name], VIEW) for name in MONITORS},
        {name: region(table[name], FEED) for name in SHEETS},
        {name: region(table[name], BUFFER) for name in EDITOR},
    )
    result.update(mechanics(data["machines"]))
    result["physical_line"] = edited_line(
        *(
            region(table[key], rect)
            for rect in (FIRST_FILE, EDITED_LINE)
            for key in EDITOR
        )
    )
    with Image.open(table["diff"]) as diff, Image.open(table["saved_file"]) as saved:
        result["comparison_signs"] = gutter_symbols(np.asarray(diff.convert("L")))
        result["editor_transition"] = editor_transition(
            np.asarray(diff.crop(PATCH_AREA).convert("RGB")),
            np.asarray(saved.crop(PATCH_AREA).convert("RGB")),
            np.asarray(saved.crop(FIRST_FILE).convert("RGB")),
        )
    if studio:
        # A green metadata test is insufficient. Verify the low end of the
        # dark-theme ladder in actual pixels from the fixed editor lens.
        with Image.open(table["line_120"]) as source:
            regions = {}
            for name, rect in {
                "sidebar": (465, 1520, 664, 1600),
                "background": (2990, 1330, 3210, 1740),
            }.items():
                rgb = np.asarray(source.crop(rect).convert("RGB"))
                regions[name] = np.median(rgb, axis=(0, 1)).tolist()
        separation = np.mean(regions["background"]) - np.mean(regions["sidebar"])
        require(
            min(regions["sidebar"]) > 7
            and max(regions["background"]) < 48
            and separation > 2.0,
            "Lost the dark-theme separation between navigation and editor",
        )
        result["desktop_srgb"] = regions
    result.update(
        schema=1,
        synthetic=True,
        frame_size=SIZE,
        native=bool(studio),
        checks=data["checks"],
        images=len(table),
    )
    if save:
        require(bool(studio), "Only direct native proofs belong in Frames")
        require(not save.exists(), "Use a fresh destination")
        for path in table.values():
            with Image.open(path) as image:
                require(image.size == SIZE and image.format == "PNG", "Bad proof")
                image.verify()
        save.mkdir(parents=True)
        result["sha256"] = {}
        for i, (name, path) in enumerate(table.items(), 1):
            target = save / (f"{i:02}-" + name.replace("_", "-") + ".png")
            with path.open("rb") as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst, 2**20)
            sig = fingerprint(path)
            require(fingerprint(target) == sig, "Proof copy changed")
            result["sha256"][target.name] = sig
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--studio", type=Path)
    cli.add_argument("--save", type=Path)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    evidence = verify(args.folder, args.studio, args.save)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as file:
            json.dump(evidence, file, indent=2, allow_nan=False)
    print(json.dumps({k: v for k, v in evidence.items() if k != "sha256"}, indent=2))
