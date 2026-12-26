"""Locate and read the manifests belonging to one staged marketplace upload."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException

_MANIFEST_NAMES = {"plugin.json": "plugin", "mcp.json": "mcp"}


def locate_plugin_manifests(staged_root: Path) -> dict[str, Path]:
    """Finds ``plugin.json`` (and its optional ``mcp.json``) in a staged upload.

    A plugin here is a manifest, not a code package, so the upload may be a
    bare pair of files, a folder holding them, or a repository ZIP with them a
    few levels down. A single ``plugin.json`` anywhere names the plugin; more
    than one means the upload holds a catalog, which is refused with the paths
    listed rather than guessed at.
    """
    found: dict[str, list[Path]] = {"plugin": [], "mcp": []}
    for path in sorted(staged_root.rglob("*")):
        if not path.is_file():
            continue
        kind = _MANIFEST_NAMES.get(path.name.lower())
        if kind:
            found[kind].append(path)

    if not found["plugin"]:
        raise HTTPException(status_code=400, detail="No plugin.json found in the upload.")
    if len(found["plugin"]) > 1:
        listed = ", ".join(
            str(path.relative_to(staged_root)).replace("\\", "/") for path in found["plugin"][:5]
        )
        suffix = ", ..." if len(found["plugin"]) > 5 else ""
        raise HTTPException(
            status_code=400,
            detail=(
                f"The upload holds {len(found['plugin'])} plugins "
                f"({listed}{suffix}). Upload one plugin at a time."
            ),
        )

    manifest = found["plugin"][0]
    out = {"plugin": manifest}
    # Only an mcp.json sitting BESIDE the manifest belongs to it. One from a
    # different folder would silently graft another plugin's server onto this
    # one — the kind of mix-up that shows up much later as a wrong tool call.
    sibling = manifest.parent / "mcp.json"
    for candidate in found["mcp"]:
        if candidate == sibling:
            out["mcp"] = candidate
            break
    return out


def read_manifest(path: Path) -> dict[str, Any]:
    try:
        parsed = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail=f"{path.name} could not be read: {exc}"
        ) from exc
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail=f"{path.name} must be a JSON object.")
    return parsed
