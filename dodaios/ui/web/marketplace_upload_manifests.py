"""Locate, read and describe the manifests belonging to one staged marketplace upload."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from dodaios.marketplace.catalog_data import load_catalog

#: What ``source`` a self-uploaded plugin carries. Deliberately not
#: "community": it never passed through the registry, so claiming that origin
#: would put a badge on the card naming a review nobody did.
LOCAL_PLUGIN_SOURCE = "local"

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


def describe_staged_plugin(staged_root: Path) -> dict[str, Any]:
    """What this upload would install — validated, but nothing written.

    Returns collision problems instead of raising, so the dialog can show
    every blocker at once. A manifest that does not convert at all is a
    different matter: there is nothing left to describe, so it comes back as
    the single problem it is.
    """
    from dodaios.marketplace.agent_plugins_loader import AgentPluginError, convert_manifest
    from dodaios.marketplace.community_install import keeps_sign_in, seed_plugin_ids

    manifests = locate_plugin_manifests(staged_root)
    plugin_json = read_manifest(manifests["plugin"])
    mcp_json = read_manifest(manifests["mcp"]) if "mcp" in manifests else None

    try:
        # publisher/version/source_url stay unset on purpose. On the community
        # path they come from the registry index so a manifest cannot claim
        # someone else's identity; a local upload has no such witness, and
        # letting the file name its own publisher would invent exactly the
        # authority that check exists to deny.
        spec = convert_manifest(plugin_json, mcp_json)
    except AgentPluginError as exc:
        # The dialog shows this as the single blocking problem — see docstring.
        return {
            "plugin": None,
            "problems": [str(exc)],
            "has_mcp": mcp_json is not None,
            "ready": False,
        }

    problems: list[str] = []
    replaces: str | None = None
    if spec.id in seed_plugin_ids():
        problems.append(f"'{spec.id}' is a built-in plugin id and cannot be uploaded.")
    else:
        existing = load_catalog().by_id(spec.id)
        if existing is not None and not keeps_sign_in(
            existing, spec.model_copy(update={"source": LOCAL_PLUGIN_SOURCE})
        ):
            replaces = existing.display_name
        if existing is not None and existing.source not in (
            "community",
            LOCAL_PLUGIN_SOURCE,
        ):
            problems.append(f"'{spec.id}' already exists in the local catalog.")

    return {
        "plugin": {
            "id": spec.id,
            "display_name": spec.display_name,
            "description": spec.description,
            "category": spec.category,
            "auth_mode": spec.auth.mode,
            "longevity": spec.longevity,
        },
        "problems": problems,
        # Another plugin of this name that would go, and its sign-in with it.
        "replaces": replaces,
        "has_mcp": mcp_json is not None,
        "ready": not problems,
    }
