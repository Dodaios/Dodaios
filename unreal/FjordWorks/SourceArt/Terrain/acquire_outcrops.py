"""Repack a single CC0 scan variant per species, preserving material and vertex data."""

import hashlib
import json
from pathlib import Path

from acquire_surfaces import fetch

ASSETS = {
    "fir_sapling": 2,
    "fir_tree_01": 0,
    "pine_tree_01": 0,
    "pine_sapling_small": 0,
    "shrub_02": 0,
    "fern_02": 0,
    "grass_medium_01": 0,
    "rock_face_01": 0,
    "rock_face_02": 0,
    "boulder_01": 0,
    "rock_moss_set_01": 0,
    "coast_land_rocks_02": 0,
    "coastal_cliff_01": 0,
    "coastal_cliff_02": 0,
    "dead_tree_trunk": 0,
}

MAX_STREAM_BYTES = 5 * 1024**2


def checked(entry):
    with fetch(entry["url"]) as response:
        payload = response.read()
    if hashlib.md5(payload, usedforsecurity=False).hexdigest() != entry["md5"]:
        raise ValueError(f"Corrupt scan download: {entry['url']}")
    return payload


def _pick_variant(src, preferred):
    """Pick the preferred variant if all its buffer views are <= 5 MB, else the smallest fitting one."""
    order = [preferred] + [i for i in range(len(src["meshes"])) if i != preferred]
    for idx in order:
        if idx >= len(src["meshes"]):
            continue
        mesh = src["meshes"][idx]
        used = {
            a
            for prim in mesh["primitives"]
            for a in [*prim["attributes"].values(), prim["indices"]]
        }
        view_ids = {src["accessors"][a]["bufferView"] for a in used}
        max_len = max((src["bufferViews"][v]["byteLength"] for v in view_ids), default=0)
        if max_len <= MAX_STREAM_BYTES:
            return idx
    return None


def main():
    directory = Path(__file__).parent / "Scans"
    records = []
    for name, preferred in ASSETS.items():
        with fetch("https://api.polyhaven.com/files/" + name) as response:
            entry = json.load(response)["gltf"]["1k"]["gltf"]
        src = json.loads(checked(entry))
        variant = _pick_variant(src, preferred)
        if variant is None:
            print(f"SKIP {name} (all variants have a stream > 5 MB)")
            continue
        dest = directory / name
        dest.mkdir(exist_ok=True, parents=True)
        node = next((n for n in src["nodes"] if n.get("mesh") == variant), {"mesh": variant})
        node = dict(node)
        node.pop("translation", None)
        mesh = src["meshes"][variant]
        node["mesh"] = 0
        node["name"] = mesh["name"] = "SM_" + name
        used = sorted(
            {
                i
                for prim in mesh["primitives"]
                for i in [*prim["attributes"].values(), prim["indices"]]
            }
        )
        remap = {old: new for new, old in enumerate(used)}
        accessors = [src["accessors"][i] for i in used]
        for prim in mesh["primitives"]:
            prim["indices"] = remap[prim["indices"]]
            prim["attributes"] = {key: remap[i] for key, i in prim["attributes"].items()}
        view_ids = sorted({a["bufferView"] for a in accessors})
        views = [src["bufferViews"][i] for i in view_ids]
        buffer = checked(entry["include"][src["buffers"][0]["uri"]])
        buffers = []
        for i, view in enumerate(views):
            offset = view.get("byteOffset", 0)
            payload = buffer[offset : offset + view["byteLength"]]
            fname = f"stream_{i:02d}.bin"
            (dest / fname).write_bytes(payload)
            buffers.append({"uri": fname, "byteLength": len(payload)})
            view.update({"buffer": i, "byteOffset": 0})
        for accessor in accessors:
            accessor["bufferView"] = view_ids.index(accessor["bufferView"])
        for image in src["images"]:
            path = dest / image["uri"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(checked(entry["include"][image["uri"]]))
        src.update(
            {
                "scenes": [{"nodes": [0]}],
                "scene": 0,
                "nodes": [node],
                "meshes": [mesh],
                "accessors": accessors,
                "bufferViews": views,
                "buffers": buffers,
            }
        )
        (dest / ("SM_" + name + ".gltf")).write_text(
            json.dumps(src, separators=(",", ":")) + "\n", encoding="utf-8"
        )
        records.append(
            {"asset": name, "source": entry["url"], "source_md5": entry["md5"], "variant": variant}
        )
        total_kb = sum(b["byteLength"] for b in buffers) // 1024
        print(f"OK {name} (variant {variant}, {total_kb} KB geometry, {len(src['images'])} textures)")
    (directory / "source.json").write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
