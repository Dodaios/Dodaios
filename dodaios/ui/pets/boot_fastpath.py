"""Stdlib-only pet reads for the serve-first fast-boot window.

``BootSplash`` shows the active pet (animation included) while the backend is
warming, so ``GET /api/pets`` and the pet's media/sheet files must answer
during warm-up instead of being held behind ``self._ready``. This module
answers those read-only endpoints as a raw ASGI handler with ZERO heavy
imports (no FastAPI, Pydantic, Pillow, or ``dodaios.core.config``), mirroring
``dodaios.setup.onboarding_fastpath``.

Write routes (PUT/POST/DELETE) return ``False`` and stay held for the real
FastAPI ``pets_routes`` once ``set_app`` runs.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tomllib
from pathlib import Path
from typing import Any

from dodaios.core.instance import instance_data_dir
from dodaios.core.pet_defaults import DEFAULT_PET_ID
from dodaios.ui.pets.manifest import (
    BUILTIN_ID_RE,
    USER_ID_RE,
    PetManifest,
    PetManifestError,
    parse_manifest,
)
from dodaios.ui.pets.motion import (
    DEFAULT_ONE_SHOT_MAX_MS,
    MOTION_GESTURES,
    MotionManifest,
    is_motion_data,
    parse_motion_manifest,
)
from dodaios.ui.pets.states import PET_STATES

log = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_BUILTIN_DIR = Path(__file__).resolve().parent / "builtin"
_MANIFEST_NAME = "pet.json"
_EXPRESSIVENESS_LEVELS = ("calm", "normal", "lively")
_MEDIA_TYPES = {".png": "image/png", ".mp4": "video/mp4", ".webm": "video/webm"}
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")

# Test overrides (kept None in production).
_DATA_DIR_OVERRIDE: Path | None = None
_CONFIG_PATH_OVERRIDE: Path | None = None
_BUILTIN_DIR_OVERRIDE: Path | None = None


def _data_dir() -> Path:
    if _DATA_DIR_OVERRIDE is not None:
        return _DATA_DIR_OVERRIDE
    env_dir = os.environ.get("JARVIS_DATA_DIR", "").strip()
    return Path(env_dir) if env_dir else instance_data_dir(_PROJECT_ROOT)


def _builtin_dir() -> Path:
    return _BUILTIN_DIR_OVERRIDE if _BUILTIN_DIR_OVERRIDE is not None else _BUILTIN_DIR


def _config_path() -> Path:
    if _CONFIG_PATH_OVERRIDE is not None:
        return _CONFIG_PATH_OVERRIDE
    env_cfg = os.environ.get("JARVIS_CONFIG", "").strip()
    if env_cfg:
        return Path(env_cfg)
    primary = _PROJECT_ROOT / "dodaios.toml"
    return primary if primary.is_file() else (_PROJECT_ROOT / "jarvis.toml")


def _normalize_pet_id(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    if BUILTIN_ID_RE.match(cleaned) or USER_ID_RE.match(cleaned):
        return cleaned
    return None


def _read_ui_prefs() -> tuple[str, str, bool]:
    """Read ``(pet_id, expressiveness, app_icon)`` from ``[ui]`` without heavy imports."""
    path = _config_path()
    try:
        table = tomllib.loads(path.read_text(encoding="utf-8-sig")).get("ui", {})
    except (OSError, tomllib.TOMLDecodeError) as exc:
        log.debug("boot pets fastpath: config %s unreadable: %s", path, exc)
        return DEFAULT_PET_ID, "normal", False
    if not isinstance(table, dict):
        return DEFAULT_PET_ID, "normal", False
    pet_id = _normalize_pet_id(table.get("pet_id")) or DEFAULT_PET_ID
    expr = str(table.get("pet_expressiveness", "normal"))
    if expr not in _EXPRESSIVENESS_LEVELS:
        expr = "normal"
    app_icon = bool(table.get("pet_app_icon", False))
    return pet_id, expr, app_icon


def _read_manifest(folder: Path, *, builtin: bool) -> PetManifest | MotionManifest | None:
    manifest_file = folder / _MANIFEST_NAME
    if not manifest_file.is_file():
        return None
    try:
        data = json.loads(manifest_file.read_text(encoding="utf-8"))
        if is_motion_data(data):
            manifest: PetManifest | MotionManifest = parse_motion_manifest(data, builtin=builtin)
        else:
            manifest = parse_manifest(data, builtin=builtin)
        if manifest.id != folder.name:
            return None
        return manifest
    except (OSError, ValueError, PetManifestError) as exc:
        log.debug("boot pets fastpath: skipping %s: %s", folder, exc)
        return None


def _find_pet_dir(pet_id: str) -> tuple[Path, bool] | None:
    if USER_ID_RE.match(pet_id):
        folder = _data_dir() / "pets" / pet_id
        return (folder, False) if folder.is_dir() else None
    if BUILTIN_ID_RE.match(pet_id):
        folder = _builtin_dir() / pet_id
        return (folder, True) if folder.is_dir() else None
    return None


def _list_pet_entries() -> list[tuple[Path, PetManifest | MotionManifest]]:
    entries: list[tuple[Path, PetManifest | MotionManifest]] = []
    for root, builtin in ((_builtin_dir(), True), (_data_dir() / "pets", False)):
        if not root.is_dir():
            continue
        for folder in sorted(root.iterdir()):
            if not folder.is_dir():
                continue
            manifest = _read_manifest(folder, builtin=builtin)
            if manifest is not None:
                entries.append((folder, manifest))
    return entries


def motion_pet_json(folder: Path | None, manifest: MotionManifest) -> dict[str, Any]:
    """Serialize a motion pet manifest to the ``GET /api/pets`` JSON shape."""
    revision = 0
    if folder is not None:
        try:
            revision = (folder / _MANIFEST_NAME).stat().st_mtime_ns
        except OSError as exc:
            log.debug("boot pets fastpath: stat failed for %s: %s", folder, exc)

    def clip_json(spec: Any, *, loop: bool, max_ms: int | None, from_state: str) -> dict[str, Any]:
        framing = spec.framing or manifest.framing
        return {
            "clip": spec.file,
            "label": manifest.label_for(spec.file),
            "url": f"/api/pets/{manifest.id}/media/{spec.file}?v={revision}",
            "loop": loop,
            "max_ms": max_ms,
            "from": from_state,
            **framing.to_json(),
        }

    states = {
        state: clip_json(spec, loop=spec.loop, max_ms=spec.max_ms, from_state=resolved)
        for state in PET_STATES
        for resolved, spec in (manifest.spec_for(state),)
    }
    gestures = {
        name: clip_json(spec, loop=False, max_ms=spec.max_ms, from_state=name)
        for name in MOTION_GESTURES
        if (spec := manifest.gestures.get(name)) is not None
    }
    idle_variants = [
        {
            "clip": file,
            "label": manifest.label_for(file),
            "url": f"/api/pets/{manifest.id}/media/{file}?v={revision}",
            "loop": False,
            "max_ms": DEFAULT_ONE_SHOT_MAX_MS,
            "from": "idle",
            **manifest.framing.to_json(),
        }
        for file in manifest.idle_variants
    ]
    return {
        "id": manifest.id,
        "name": manifest.name,
        "description": manifest.description,
        "builtin": False,
        "kind": "motion",
        "frame_size": 0,
        "animations": {},
        "sheet_url": "",
        "motion": {
            "poster_url": f"/api/pets/{manifest.id}/media/{manifest.poster}?v={revision}",
            "frame": manifest.frame,
            "min_motion_px": manifest.min_motion_px,
            **manifest.framing.to_json(),
            "states": states,
            **({"gestures": gestures} if gestures else {}),
            **({"idle_variants": idle_variants} if idle_variants else {}),
        },
    }


def pet_json(folder: Path | None, manifest: PetManifest | MotionManifest) -> dict[str, Any]:
    """Serialize any pet manifest (sprite or motion) to the ``GET /api/pets`` shape."""
    if isinstance(manifest, MotionManifest):
        return motion_pet_json(folder, manifest)
    animations: dict[str, dict[str, Any]] = {}
    for state in PET_STATES:
        _resolved, spec = manifest.spec_for(state)
        animations[state] = {
            "row": spec.row,
            "frames": spec.frames,
            "fps": spec.fps,
            "loop": spec.loop,
            "accent_frames": int(getattr(spec, "accent_frames", 0)),
            "accent_every": int(getattr(spec, "accent_every", 1)),
        }
    return {
        "id": manifest.id,
        "name": manifest.name,
        "description": manifest.description,
        "builtin": bool(manifest.builtin),
        "kind": "sprite",
        "frame_size": manifest.frame_size,
        "animations": animations,
        "sheet_url": f"/api/pets/{manifest.id}/sheet.png",
    }


def _allowed_media_names(manifest: PetManifest | MotionManifest) -> set[str]:
    if isinstance(manifest, MotionManifest):
        names = {manifest.poster, *manifest.idle_variants}
        names.update(spec.file for spec in manifest.motions.values())
        names.update(spec.file for spec in manifest.gestures.values())
        return names
    names = {manifest.sheet}
    if manifest.acts_sheet:
        names.add(manifest.acts_sheet)
    return names


def _resolve_media_file(
    pet_id: str, name: str, *, sheet_only: bool
) -> tuple[Path, str, bool] | None:
    normalized = _normalize_pet_id(pet_id)
    if not normalized:
        return None
    found = _find_pet_dir(normalized)
    if found is None:
        return None
    folder, builtin = found
    manifest = _read_manifest(folder, builtin=builtin)
    if manifest is None:
        return None
    if sheet_only:
        if isinstance(manifest, MotionManifest):
            return None
        target_name = manifest.sheet
    else:
        if name not in _allowed_media_names(manifest):
            return None
        target_name = name
    media_type = _MEDIA_TYPES.get(Path(target_name).suffix.lower())
    if media_type is None:
        return None
    candidate = (folder / target_name).resolve()
    try:
        candidate.relative_to(folder.resolve())
    except ValueError as exc:
        log.debug("boot pets fastpath: rejected path outside %s: %s", folder, exc)
        return None
    if not candidate.is_file():
        return None
    return candidate, media_type, builtin


def _parse_range(scope: dict, total: int) -> tuple[int, int] | None:
    for raw_k, raw_v in scope.get("headers") or ():
        if raw_k.lower() != b"range":
            continue
        match = _RANGE_RE.match(raw_v.decode("latin-1").strip())
        if not match or total <= 0:
            return None
        start_s, end_s = match.groups()
        if start_s == "" and end_s == "":
            return None
        if start_s == "":
            suffix = min(int(end_s), total)
            return total - suffix, total - 1
        start = int(start_s)
        end = int(end_s) if end_s else total - 1
        if start >= total or start > end:
            return None
        return start, min(end, total - 1)
    return None


async def _send_json(send: Any, payload: dict[str, Any], *, head: bool) -> None:
    body = json.dumps(payload).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": b"" if head else body})


async def _send_file(
    scope: dict, send: Any, path: Path, media_type: str, *, builtin: bool, head: bool
) -> None:
    data = await asyncio.to_thread(path.read_bytes)
    total = len(data)
    byte_range = _parse_range(scope, total)
    cache = b"no-cache" if builtin else b"public, max-age=31536000, immutable"
    headers = [
        (b"content-type", media_type.encode("ascii")),
        (b"accept-ranges", b"bytes"),
        (b"x-content-type-options", b"nosniff"),
        (b"cache-control", cache),
    ]
    if byte_range is not None:
        start, end = byte_range
        chunk = data[start : end + 1]
        headers.append((b"content-range", f"bytes {start}-{end}/{total}".encode("ascii")))
        headers.append((b"content-length", str(len(chunk)).encode("ascii")))
        status = 206
    else:
        chunk = data
        headers.append((b"content-length", str(total).encode("ascii")))
        status = 200
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": b"" if head else chunk})


async def _send_404(send: Any) -> None:
    body = b'{"detail":"Not Found"}'
    await send(
        {
            "type": "http.response.start",
            "status": 404,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def handle(scope: dict, _receive: Any, send: Any) -> bool:
    """Answer read-only ``/api/pets`` requests during warm-up.

    Returns ``True`` if the request was handled, ``False`` to fall through to
    the hold/real app.
    """
    method = str(scope.get("method", "GET") or "GET").upper()
    if method not in ("GET", "HEAD"):
        return False
    head = method == "HEAD"
    path = str(scope.get("path", ""))
    if path in ("/api/pets", "/api/pets/"):
        entries = _list_pet_entries()
        configured, expr, app_icon = _read_ui_prefs()
        known = {m.id for _, m in entries}
        active = configured if configured in known else DEFAULT_PET_ID
        payload = {
            "active": active,
            "pets": [pet_json(folder, m) for folder, m in entries],
            "expressiveness": expr,
            "app_icon": app_icon,
        }
        await _send_json(send, payload, head=head)
        return True
    if not path.startswith("/api/pets/"):
        return False
    parts = path[len("/api/pets/") :].split("/")
    if len(parts) == 2 and parts[1] == "sheet.png":
        resolved = _resolve_media_file(parts[0], "sheet.png", sheet_only=True)
    elif len(parts) == 3 and parts[1] == "media":
        resolved = _resolve_media_file(parts[0], parts[2], sheet_only=False)
    else:
        return False
    if resolved is None:
        await _send_404(send)
        return True
    file_path, media_type, builtin = resolved
    await _send_file(scope, send, file_path, media_type, builtin=builtin, head=head)
    return True
