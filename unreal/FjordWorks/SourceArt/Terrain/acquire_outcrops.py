"""Repack a single CC0 scan variant per species, preserving material and vertex data."""

import hashlib
import json
from pathlib import Path

from acquire_surfaces import fetch

ASSETS = {"fir_sapling": 2, "rock_face_01": 0, "boulder_01": 0}


def checked(entry):
    with fetch(entry["url"]) as response:
        payload = response.read()
    if hashlib.md5(payload, usedforsecurity=False).hexdigest() != entry["md5"]:
        raise ValueError(f"Corrupt scan download: {entry['url']}")
    return payload


def main():
    directory = Path(__file__).parent / "Scans"
    records = []
    for name, variant in ASSETS.items():
        dest = directory / name
        dest.mkdir(exist_ok=True, parents=True)
        with fetch("https://api.polyhaven.com/files/" + name) as response:
            entry = json.load(response)["gltf"]["1k"]["gltf"]
        src = json.loads(checked(entry))
        node = next(n for n in src["nodes"] if n.get("mesh") == variant)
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
            if len(payload) > 5 * 1024**2:
                raise ValueError("Selected variant needs another level of detail")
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
    (directory / "source.json").write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
