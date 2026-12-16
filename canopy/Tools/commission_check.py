"""Compare finished rehearsal products against the exact Blender deliveries."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile

from PIL import Image

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT))
from station.objects import import_model  # noqa: E402


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(assets, stages):
    receipts = []
    for stage in stages:
        state = json.loads((stage / "Workshop.json").read_bytes())
        if state["completed"] != 3 or state["printed"] != 3:
            raise ValueError("The rehearsal needs three finished products of each kind")
        jobs = {}
        for collection in ("finished", "gallery"):
            entries = state[collection]
            if len(entries) != 3 or any(entry["fraction"] != 1 for entry in entries):
                raise ValueError("Unfinished product")
            jobs[collection] = {entry["id"] for entry in entries}
        receipts.append(jobs)

    report = {"stages": len(stages), "models": {}, "sheets": {}}
    with tempfile.TemporaryDirectory() as work:
        for name in ("Solstice", "Fernhouse", "Skimmer"):
            src = assets / (name + ".glb")
            raw = src.read_bytes()
            uid = hashlib.sha256(b"glb\0" + raw).hexdigest()[:24]
            target = Path(work) / (uid + ".cny")
            details = import_model(raw, "glb", target)
            expected = digest(target)
            for stage, jobs in zip(stages, receipts, strict=True):
                if (
                    uid not in jobs["finished"]
                    or digest(stage / "Models" / target.name) != expected
                ):
                    raise ValueError(f"Display mesh mismatch for {name}")
            report["models"][name] = {
                "glb_sha256": digest(src),
                "mesh_sha256": expected,
                "triangles": details["triangles"],
            }

    for name in ("Redwood", "Fernhouse", "Skimmer"):
        src = assets / (name + ".png")
        with Image.open(src) as opened:
            if opened.format != "PNG" or opened.size != (3840, 2160):
                raise ValueError(f"Unexpected print size for {name}")
            # These proofs have no orientation metadata or transparency.
            rgba = opened.convert("RGBA")
            if rgba.getchannel("A").getextrema() != (255, 255):
                raise ValueError("Expected opaque print stock")
            result = hashlib.sha256(struct.pack("<4sII", b"CPI1", *opened.size))
            for y in range(0, opened.height, 128):
                strip = rgba.crop((0, y, opened.width, min(y + 128, opened.height)))
                result.update(strip.tobytes("raw", "BGRA"))
        expected = result.hexdigest()
        uid = expected[:24]
        for stage, jobs in zip(stages, receipts, strict=True):
            if (
                uid not in jobs["gallery"]
                or digest(stage / "Prints" / (uid + ".cpi")) != expected
            ):
                raise ValueError(f"Gallery pixel mismatch for {name}")
        report["sheets"][name] = {"png_sha256": digest(src), "stock_sha256": expected}
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("assets", type=Path)
    cli.add_argument("stages", nargs="+", type=Path)
    cli.add_argument("--out", type=Path, required=True)
    config = cli.parse_args()
    evidence = verify(config.assets, config.stages)
    with config.out.open("x", encoding="utf-8") as file:
        json.dump(evidence, file, indent=2)
        file.write("\n")
    print(
        f"Checked three imported meshes and three full-size prints in {len(config.stages)} studios"
    )
