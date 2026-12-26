"""Validate all four editable worlds by reopening them in background Blender."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import bpy

ROOT = Path(__file__).absolute().parent / "Masters"


def verify(path, expected):
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    labels = set(scene.objects.keys())
    data = {
        "district": scene["canopy_variant"],
        "objects": len(scene.objects),
        "crew": scene["canopy_crew"],
        "meshes": len({item.data for item in scene.objects if item.type == "MESH"}),
        "cameras": sum(item.type == "CAMERA" for item in scene.objects),
        "desks": sum(name.startswith("Seat_") for name in labels),
        "landscape_displays": sum(name.startswith("Screen_") for name in labels),
        "portrait_displays": sum(
            name.startswith(("TaskScreen_", "SideScreen_")) for name in labels
        ),
        "proof_readers": len({"ProofWest", "ProofEast"}.intersection(labels)),
        "books": sum(name.startswith("Volume_") for name in labels),
        "external_libraries": len(bpy.data.libraries),
        "external_images": sum(
            img.source == "FILE" and bool(img.filepath) for img in bpy.data.images
        ),
        "packed_images": sum(bool(img.packed_file) for img in bpy.data.images),
        "image_texture_nodes": sum(
            node.type in {"TEX_IMAGE", "TEX_ENVIRONMENT"}
            for mat in bpy.data.materials
            if mat.node_tree
            for node in mat.node_tree.nodes
        ),
        "engine": scene.render.engine,
        "size": [scene.render.resolution_x, scene.render.resolution_y],
        "near_cedars": scene.get("canopy_near_cedars", 0),
        "middle_cedars": scene.get("canopy_middle_cedars", 0),
        "trail_plants": scene.get("canopy_trail_plants", 0),
    }
    print("CANOPY CHECK", json.dumps(data), flush=True)
    assert data["district"] == expected
    if expected == "redwood":
        assert data["near_cedars"] > 0 and data["middle_cedars"] > 0
        plants = [
            obj.data
            for obj in scene.objects
            if obj.type == "MESH" and obj.data.name.endswith(" | Trail")
        ]
        assert len(plants) == data["trail_plants"] >= 4800 and len(set(plants)) == 37
        for name, tag in (("near_cedars", " | Near"), ("middle_cedars", " | Hillside")):
            instances = [
                o.data
                for o in scene.objects
                if o.type == "MESH"
                and o.data.name.startswith("Ridge cedar ")
                and o.data.name.endswith(tag)
            ]
            assert len(instances) == data[name] and len(set(instances)) <= 32
    assert data["objects"] > 3000 and data["meshes"] > 300
    assert data["cameras"] >= 7 and data["crew"] >= 51
    assert data["desks"] == data["landscape_displays"] == 38
    assert data["portrait_displays"] == 76 and data["proof_readers"] == 2
    for seat in range(38):
        for prefix in ("Screen", "TaskScreen", "SideScreen"):
            label = f"{prefix}_{seat:02}"
            assert (
                scene.objects["Atelier display | " + label].parent
                == scene.objects[label]
            )
    assert data["books"] == 72
    assert not any(
        data[k]
        for k in (
            "external_libraries",
            "external_images",
            "packed_images",
            "image_texture_nodes",
        )
    )
    assert data["engine"] == "CYCLES" and data["size"] == [3840, 2160]
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--editions", type=Path)
    args = parser.parse_args(
        sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    )
    checks = [
        verify(
            args.editions / name.lower() / "Canopy.blend"
            if args.editions
            else ROOT / (name + ".blend"),
            name.lower(),
        )
        for name in ("Redwood", "Circuit", "Harbor", "Mesa")
    ]
    if args.out:
        args.out.write_text(json.dumps(checks, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
