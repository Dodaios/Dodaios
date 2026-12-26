"""REST API for the single official Dodaios pet (docs/pets.md).

Dodaios uses one official pet (``dodaios``) across the app. Legacy pet IDs
stored in older configs or sent by older clients are mapped transparently to
``dodaios``. Creating or deleting pets is disabled.

Endpoints (mounted by the WebServer in ``_build_app()``):

    GET    /api/pets                   → the single official ``dodaios`` pet
                                         with ``active`` and ``active_id``.
    GET    /api/pets/template.png      → the blank sprite-sheet template.
    GET    /api/pets/{id}/sheet.png    → the official ``dodaios`` sprite sheet.
    GET    /api/pets/{id}/acts.png     → the official ``dodaios`` acts sprite sheet.
    PUT    /api/pets/active            → confirm/map active pet to ``dodaios``.
    POST   /api/pets/active            → alias for PUT ``/api/pets/active``.
    POST   /api/pets                   → 405 (single official pet only).
    DELETE /api/pets/{id}              → 405 (single official pet only).

The pet engine (``dodaios.ui.pets``) decodes images with Pillow, so it is
imported inside the handlers: nothing here loads on the boot path (AP-26).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from starlette.responses import Response
from starlette.types import Message, Receive

from dodaios.core.config import normalize_pet_id
from dodaios.core.pet_defaults import DEFAULT_PET_ID
from dodaios.ui.pets.states import PET_STATES

log = logging.getLogger(__name__)

#: Ceiling of a whole request body on this router.
MAX_REQUEST_BYTES = 3 * 1024 * 1024

_TOO_LARGE = "The upload is too large (the sprite sheet may be at most 2 MB)."
_SINGLE_PET_CREATE_MSG = (
    "Dodaios uses a single official pet ('dodaios'); creating custom pets is not supported."
)
_SINGLE_PET_DELETE_MSG = (
    "Dodaios uses a single official pet ('dodaios'); deleting pets is not supported."
)


def _limited_receive(receive: Receive, limit: int) -> Receive:
    """Wrap ``receive`` so a body without ``Content-Length`` stops at ``limit``."""
    seen = 0

    async def counting() -> Message:
        nonlocal seen
        message = await receive()
        if message.get("type") == "http.request":
            seen += len(message.get("body", b""))
            if seen > limit:
                raise HTTPException(status_code=413, detail=_TOO_LARGE)
        return message

    return counting


class _BodyLimitRoute(APIRoute):
    """An ``APIRoute`` that refuses an oversized body before parsing it."""

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def limited(request: Request) -> Response:
            if request.method in ("POST", "PUT", "PATCH"):
                declared = request.headers.get("content-length")
                if declared is None:
                    request = Request(
                        request.scope, _limited_receive(request.receive, MAX_REQUEST_BYTES)
                    )
                else:
                    try:
                        size = int(declared)
                    except ValueError:
                        raise HTTPException(
                            status_code=400, detail="Invalid Content-Length header."
                        ) from None
                    if size > MAX_REQUEST_BYTES:
                        raise HTTPException(status_code=413, detail=_TOO_LARGE)
            return await handler(request)

        return limited


router = APIRouter(prefix="/api/pets", tags=["pets"], route_class=_BodyLimitRoute)

#: A built-in sheet can change with an app update under the same URL, so the
#: browser revalidates it (FileResponse answers with an ETag).
_REVALIDATE_CACHE = {"Cache-Control": "no-cache"}
_NOSNIFF = {"X-Content-Type-Options": "nosniff"}


class ActiveBody(BaseModel):
    pet_id: str = Field(..., min_length=1, max_length=40)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _ui(request: Request) -> Any | None:
    cfg = getattr(request.app.state, "config", None) or getattr(request.app.state, "cfg", None)
    return getattr(cfg, "ui", None)


def _config_path() -> Any:
    """The config file this process loaded (honours ``JARVIS_CONFIG``)."""
    from dodaios.core.config import resolve_config_path

    return resolve_config_path()


def _set_ui_value(request: Request, field: str, value: object) -> None:
    """Best-effort in-memory update so a later read agrees before a restart."""
    ui = _ui(request)
    if ui is None:
        return
    try:
        setattr(ui, field, value)
    except Exception as exc:  # noqa: BLE001 — a frozen model is not an error
        log.debug("in-memory ui.%s update skipped: %s", field, exc)


def _refuse_on_secondary_instance() -> None:
    from dodaios.core.instance import current_instance

    instance = current_instance()
    if not instance.owns_ambient_duties:
        raise HTTPException(
            status_code=409,
            detail=(
                f"The active pet belongs to the default app; the {instance.label} "
                "instance does not change the shared setting. "
                "Change the pet in the regular Dodaios app."
            ),
        )


def _load_official_pet() -> tuple[Any, Path]:
    """Load the official ``dodaios`` pet manifest and its folder."""
    from dodaios.ui.pets import loader
    from dodaios.ui.pets.manifest import PetManifestError

    found = loader.find_pet_dir(DEFAULT_PET_ID)
    if found is None:
        raise HTTPException(status_code=500, detail="Official Dodaios pet is not installed.")
    folder, builtin = found
    try:
        manifest = loader.read_manifest(folder, builtin=builtin)
    except PetManifestError as exc:
        log.error("official pet %r unreadable: %s", DEFAULT_PET_ID, exc)
        raise HTTPException(status_code=500, detail="Official Dodaios pet is unreadable.") from exc
    return manifest, folder


def _pet_json(manifest: Any) -> dict[str, Any]:
    """One pet as the settings page needs it."""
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
    payload: dict[str, Any] = {
        "id": manifest.id,
        "name": manifest.name,
        "description": manifest.description,
        "builtin": bool(manifest.builtin),
        "frame_size": manifest.frame_size,
        "animations": animations,
        "sheet_url": f"/api/pets/{manifest.id}/sheet.png",
    }
    if manifest.acts and manifest.acts_sheet:
        payload["acts"] = {
            act_name: {
                "row": spec.row,
                "frames": spec.frames,
                "fps": spec.fps,
                "loop": spec.loop,
            }
            for act_name, spec in manifest.acts.items()
        }
        payload["acts_sheet_url"] = f"/api/pets/{manifest.id}/acts.png"
    return payload


async def _publish_changed(request: Request, pet_id: str, *, source: str) -> None:
    bus = getattr(request.app.state, "bus", None)
    if bus is None:
        return
    from dodaios.core.events import PetChanged

    try:
        await bus.publish(PetChanged(pet_id=pet_id, source=source))
    except Exception as exc:  # noqa: BLE001 — a bus hiccup must not fail the change
        log.warning("PetChanged publish failed: %s", exc)


async def _select_official_pet(body: ActiveBody, request: Request) -> dict[str, Any]:
    """Accept ``dodaios`` or map any legacy pet ID to ``dodaios``."""
    normalized = normalize_pet_id(body.pet_id)
    if normalized is None:
        raise HTTPException(status_code=400, detail=f"'{body.pet_id.strip()}' is not a pet id.")
    _refuse_on_secondary_instance()

    pet_id = DEFAULT_PET_ID
    _set_ui_value(request, "pet_id", pet_id)
    persisted = False
    try:
        from dodaios.core import config_writer

        await asyncio.to_thread(config_writer.set_pet_id, pet_id, path=_config_path())
        persisted = True
    except Exception as exc:  # noqa: BLE001 — the running app still uses the official pet
        log.warning("pet_id persist failed (kept for this run): %s", exc)

    await _publish_changed(request, pet_id, source="settings")
    return {"ok": True, "active": pet_id, "active_id": pet_id, "persisted": persisted}


# ---------------------------------------------------------------------------
# routes
# ---------------------------------------------------------------------------


@router.get("")
def list_pets(request: Request) -> dict[str, Any]:
    """Return ONLY the single official Dodaios pet."""
    _ = request
    manifest, _folder = _load_official_pet()
    return {
        "active": DEFAULT_PET_ID,
        "active_id": DEFAULT_PET_ID,
        "pets": [_pet_json(manifest)],
    }


_TEMPLATE_PNG = Path(__file__).resolve().parents[1] / "pets" / "template" / "template.png"


@router.get("/template.png", response_model=None)
def pet_template() -> FileResponse:
    """The sprite-sheet template."""
    if not _TEMPLATE_PNG.is_file():
        raise HTTPException(status_code=404, detail="The template is not installed.")
    return FileResponse(
        str(_TEMPLATE_PNG),
        media_type="image/png",
        filename="pet-template.png",
        headers={**_NOSNIFF, **_REVALIDATE_CACHE},
    )


@router.get("/{pet_id}/sheet.png", response_model=None)
def pet_sheet(pet_id: str) -> FileResponse:
    """Serve the official Dodaios pet sprite sheet."""
    normalized = normalize_pet_id(pet_id)
    if normalized != DEFAULT_PET_ID:
        raise HTTPException(status_code=404, detail="Unknown pet.")
    manifest, folder = _load_official_pet()
    return FileResponse(
        str(folder / manifest.sheet),
        media_type="image/png",
        headers={**_NOSNIFF, **_REVALIDATE_CACHE},
    )


@router.get("/{pet_id}/acts.png", response_model=None)
def pet_acts_sheet(pet_id: str) -> FileResponse:
    """Serve the official Dodaios pet acts sprite sheet."""
    normalized = normalize_pet_id(pet_id)
    if normalized != DEFAULT_PET_ID:
        raise HTTPException(status_code=404, detail="Unknown pet.")
    manifest, folder = _load_official_pet()
    if not manifest.acts or not manifest.acts_sheet:
        raise HTTPException(status_code=404, detail="This pet has no acts sheet.")
    acts_path = folder / manifest.acts_sheet
    if not acts_path.is_file():
        raise HTTPException(status_code=404, detail="This pet has no acts sheet.")
    return FileResponse(
        str(acts_path),
        media_type="image/png",
        headers={**_NOSNIFF, **_REVALIDATE_CACHE},
    )


@router.put("/active")
async def put_active(body: ActiveBody, request: Request) -> dict[str, Any]:
    """Select the official Dodaios pet (legacy IDs map to ``dodaios``)."""
    return await _select_official_pet(body, request)


@router.post("/active")
async def post_active(body: ActiveBody, request: Request) -> dict[str, Any]:
    """POST alias for selecting the official Dodaios pet."""
    return await _select_official_pet(body, request)


@router.post("", status_code=405)
def create_pet() -> dict[str, Any]:
    """Custom pet creation is disabled; Dodaios uses a single official pet."""
    raise HTTPException(status_code=405, detail=_SINGLE_PET_CREATE_MSG)


@router.delete("/{pet_id}", openapi_extra={"x-jarvis-dangerous": True})
def delete_pet(pet_id: str) -> dict[str, Any]:
    """Pet deletion is disabled; Dodaios uses a single official pet."""
    _ = pet_id
    raise HTTPException(status_code=405, detail=_SINGLE_PET_DELETE_MSG)
