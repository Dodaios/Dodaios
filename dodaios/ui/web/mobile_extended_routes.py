"""Extended Phone Companion routes: opt-in capabilities, resumable transfers, brain switch.

Mounted on :mod:`dodaios.ui.web.mobile_routes`'s router via
:func:`build_extended_router`. Every phone-facing endpoint fails closed (403)
unless the paired V1 device explicitly holds the required opt-in capability.
Capability grants are desktop-only and off-edge (ADR-0045).
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from dodaios.mobile.devices import PairedDevice, PairingError, get_devices
from dodaios.mobile.transfers import (
    DEFAULT_CHUNK_BYTES,
    MAX_CHUNK_BYTES,
    MAX_TRANSFER_BYTES,
    TransferError,
    get_transfer_store,
)
from dodaios.ui.web.control_auth import ADMIN_OFF_EDGE_DETAIL, is_edge_forwarded

log = logging.getLogger(__name__)

_MODEL_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_SWITCH_ERROR_STATUS = {
    "unknown_tier": 400,
    "unknown_provider": 404,
    "not_switchable": 409,
    "missing_credential": 409,
    "unavailable": 503,
    "switch_not_applied": 409,
}


def _json(value: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(value, status_code=status, headers={"Cache-Control": "no-store"})


def _require_capability(device: PairedDevice, capability: str) -> None:
    if not device.has_capability(capability):
        log.info(
            "mobile.authz.denied device=%s capability=%s",
            device.id,
            capability,
        )
        raise HTTPException(
            403,
            f"This phone does not have the '{capability}' permission. "
            "Enable it in Settings → Phone on the desktop.",
        )


def _transfer_error_response(exc: TransferError) -> JSONResponse:
    payload: dict[str, Any] = {"detail": str(exc)}
    if exc.expected_offset is not None:
        payload["expected_offset"] = exc.expected_offset
    return _json(payload, status=exc.status)


def _parse_byte_range(header: str, total: int) -> tuple[int, int] | None:
    """Parse a single ``Range: bytes=start-end`` header, or return ``None`` if invalid."""
    match = _RANGE_RE.fullmatch(header.strip())
    if not match or total <= 0:
        return None
    raw_start, raw_end = match.groups()
    if not raw_start and not raw_end:
        return None
    if not raw_start:
        suffix = int(raw_end)
        if suffix <= 0:
            return None
        start = max(0, total - suffix)
        return start, total - 1
    start = int(raw_start)
    end = int(raw_end) if raw_end else total - 1
    if start >= total or end < start:
        return None
    return start, min(end, total - 1)


def _clean_model_name(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = _MODEL_CTRL_RE.sub("", raw).strip()
    if not cleaned:
        return None
    if len(cleaned) > 120:
        raise HTTPException(422, "Model name is too long.")
    return cleaned


def _brain_snapshot(request: Request) -> dict[str, Any]:
    """Secret-free list of switchable configured brain providers and active model."""
    from dodaios.brain.app_control import is_credential_present
    from dodaios.core.config import load_config
    from dodaios.ui.web.provider_spec import PROVIDERS

    brain = getattr(request.app.state, "brain", None)
    cfg = getattr(request.app.state, "config", None) or load_config()
    active_provider = str(
        getattr(brain, "active_provider", None)
        or getattr(getattr(cfg, "brain", None), "active_provider", None)
        or ""
    )
    active_model = str(getattr(brain, "active_model", None) or "")
    available: set[str] = set()
    if brain is not None and hasattr(brain, "available_providers"):
        try:
            available = set(brain.available_providers())
        except (AttributeError, RuntimeError, TypeError) as exc:
            log.warning("mobile.brain: failed to read available providers: %s", exc)
            available = set()

    providers_cfg = getattr(getattr(cfg, "brain", None), "providers", None) or {}
    providers: list[dict[str, Any]] = []
    for spec in PROVIDERS:
        if spec.tier != "brain" or not spec.brain_switchable or spec.hidden:
            continue
        if available and spec.id not in available:
            continue
        entry = providers_cfg.get(spec.id)
        entry_model = str(getattr(entry, "model", None) or "") if entry is not None else ""
        if not active_model and spec.id == active_provider and entry_model:
            active_model = entry_model
        try:
            configured = bool(is_credential_present(spec))
        except (OSError, RuntimeError, ValueError) as exc:
            log.warning("mobile.brain: credential check failed for %s: %s", spec.id, exc)
            configured = False
        if not configured and entry is not None and getattr(entry, "enabled", False):
            configured = spec.id == active_provider
        models: list[str] = []
        if entry_model:
            models.append(entry_model)
        if spec.recommended_model and spec.recommended_model not in models:
            models.append(spec.recommended_model)
        providers.append(
            {
                "id": spec.id,
                "label": spec.label,
                "configured": configured,
                "active": spec.id == active_provider,
                "model": entry_model,
                "models": models[:20],
            }
        )
    return {
        "available": brain is not None and hasattr(brain, "switch"),
        "active_provider": active_provider,
        "active_model": active_model,
        "providers": providers,
    }


async def _read_bounded_body(request: Request, limit: int) -> bytes:
    """Read request bytes while aborting immediately once *limit* is exceeded."""
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > limit:
                raise HTTPException(413, f"Chunk exceeds {limit} bytes.")
        except ValueError as exc:
            raise HTTPException(400, "Invalid Content-Length header.") from exc
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise HTTPException(413, f"Chunk exceeds {limit} bytes.")
        chunks.append(chunk)
    return b"".join(chunks)


class CapabilitiesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capabilities: dict[str, bool] = Field(min_length=1)


class TransferCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(min_length=1, max_length=240)
    total_bytes: int = Field(gt=0, le=MAX_TRANSFER_BYTES)
    sha256: str = Field(min_length=64, max_length=64)
    mime_type: str = Field(default="application/octet-stream", max_length=120)
    chunk_size: int = Field(default=DEFAULT_CHUNK_BYTES, ge=64 * 1024, le=MAX_CHUNK_BYTES)


class MobileBrainSwitchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(min_length=1, max_length=80)
    model: str | None = Field(default=None, max_length=120)
    persist: bool = False


def build_extended_router(require_device: Callable[..., PairedDevice]) -> APIRouter:
    """Build extended phone companion routes bound to *require_device*."""
    router = APIRouter(tags=["mobile"])

    # -------------------------------- desktop capability toggle (off-edge)

    @router.patch(
        "/api/mobile/devices/{device_id}/capabilities",
        operation_id="mobile_device_capabilities",
    )
    def update_device_capabilities(
        device_id: str,
        body: CapabilitiesBody,
        request: Request,
    ) -> JSONResponse:
        if is_edge_forwarded(request):
            raise HTTPException(403, ADMIN_OFF_EDGE_DETAIL)
        try:
            device = get_devices().set_opt_in_capabilities(device_id, body.capabilities)
        except PairingError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        log.info(
            "mobile.capabilities.updated device=%s capabilities=%s",
            device.id,
            sorted(device.capabilities),
        )
        return _json(device.public())

    # ------------------------------------------- resumable file transfers

    @router.post("/api/mobile/app/transfers", operation_id="mobile_transfer_create")
    async def phone_transfer_create(
        body: TransferCreateBody,
        device: PairedDevice = Depends(require_device),  # noqa: B008
    ) -> JSONResponse:
        _require_capability(device, "files.transfer")
        try:
            record = await asyncio.to_thread(
                get_transfer_store().create,
                device.id,
                filename=body.filename,
                total_bytes=body.total_bytes,
                sha256=body.sha256,
                mime_type=body.mime_type,
                chunk_size=body.chunk_size,
            )
        except TransferError as exc:
            return _transfer_error_response(exc)
        log.info(
            "mobile.transfer.created device=%s transfer=%s bytes=%d",
            device.id,
            record.id,
            record.total_bytes,
        )
        return _json(record.public(), status=201)

    @router.get("/api/mobile/app/transfers", operation_id="mobile_transfer_list")
    async def phone_transfer_list(
        device: PairedDevice = Depends(require_device),  # noqa: B008
    ) -> JSONResponse:
        _require_capability(device, "files.transfer")
        items = await asyncio.to_thread(get_transfer_store().list_for_device, device.id)
        return _json({"transfers": [item.public() for item in items]})

    @router.get("/api/mobile/app/transfers/{transfer_id}", operation_id="mobile_transfer_get")
    async def phone_transfer_get(
        transfer_id: str,
        device: PairedDevice = Depends(require_device),  # noqa: B008
    ) -> JSONResponse:
        _require_capability(device, "files.transfer")
        try:
            record = await asyncio.to_thread(get_transfer_store().get, device.id, transfer_id)
        except TransferError as exc:
            return _transfer_error_response(exc)
        return _json(record.public())

    @router.put(
        "/api/mobile/app/transfers/{transfer_id}/chunk",
        operation_id="mobile_transfer_chunk",
    )
    async def phone_transfer_chunk(
        transfer_id: str,
        request: Request,
        offset: int | None = Query(default=None, ge=0),
        device: PairedDevice = Depends(require_device),  # noqa: B008
    ) -> JSONResponse:
        _require_capability(device, "files.transfer")
        raw_offset = request.headers.get("x-upload-offset")
        if raw_offset is not None:
            try:
                effective_offset = int(raw_offset.strip())
            except ValueError as exc:
                raise HTTPException(422, "X-Upload-Offset must be an integer.") from exc
        elif offset is not None:
            effective_offset = offset
        else:
            raise HTTPException(422, "Missing X-Upload-Offset header or offset query parameter.")
        data = await _read_bounded_body(request, MAX_CHUNK_BYTES)
        try:
            record = await asyncio.to_thread(
                get_transfer_store().write_chunk,
                device.id,
                transfer_id,
                offset=effective_offset,
                data=data,
            )
        except TransferError as exc:
            return _transfer_error_response(exc)
        return _json(record.public())

    @router.post(
        "/api/mobile/app/transfers/{transfer_id}/complete",
        operation_id="mobile_transfer_complete",
    )
    async def phone_transfer_complete(
        transfer_id: str,
        device: PairedDevice = Depends(require_device),  # noqa: B008
    ) -> JSONResponse:
        _require_capability(device, "files.transfer")
        try:
            record = await asyncio.to_thread(get_transfer_store().complete, device.id, transfer_id)
        except TransferError as exc:
            return _transfer_error_response(exc)
        log.info(
            "mobile.transfer.completed device=%s transfer=%s bytes=%d",
            device.id,
            record.id,
            record.total_bytes,
        )
        return _json(record.public())

    @router.get(
        "/api/mobile/app/transfers/{transfer_id}/download",
        operation_id="mobile_transfer_download",
    )
    async def phone_transfer_download(
        transfer_id: str,
        request: Request,
        device: PairedDevice = Depends(require_device),  # noqa: B008
    ) -> Response:
        _require_capability(device, "files.transfer")
        try:
            record, bin_path = await asyncio.to_thread(
                get_transfer_store().open_download, device.id, transfer_id
            )
        except TransferError as exc:
            return _transfer_error_response(exc)
        total = bin_path.stat().st_size
        encoded_name = quote(record.filename, safe="")
        base_headers = {
            "Accept-Ranges": "bytes",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
        }
        range_header = request.headers.get("range")
        if range_header:
            parsed = _parse_byte_range(range_header, total)
            if parsed is None:
                return Response(
                    status_code=416,
                    headers={**base_headers, "Content-Range": f"bytes */{total}"},
                )
            start, end = parsed
            length = end - start + 1

            def _read_slice() -> bytes:
                with bin_path.open("rb") as handle:
                    handle.seek(start)
                    return handle.read(length)

            payload = await asyncio.to_thread(_read_slice)
            return Response(
                content=payload,
                status_code=206,
                media_type=record.mime_type,
                headers={
                    **base_headers,
                    "Content-Range": f"bytes {start}-{end}/{total}",
                    "Content-Length": str(length),
                },
            )
        payload = await asyncio.to_thread(bin_path.read_bytes)
        return Response(
            content=payload,
            status_code=200,
            media_type=record.mime_type,
            headers={**base_headers, "Content-Length": str(total)},
        )

    @router.delete(
        "/api/mobile/app/transfers/{transfer_id}",
        operation_id="mobile_transfer_delete",
    )
    async def phone_transfer_delete(
        transfer_id: str,
        device: PairedDevice = Depends(require_device),  # noqa: B008
    ) -> JSONResponse:
        _require_capability(device, "files.transfer")
        try:
            removed = await asyncio.to_thread(get_transfer_store().delete, device.id, transfer_id)
        except TransferError as exc:
            return _transfer_error_response(exc)
        if not removed:
            raise HTTPException(404, "Transfer not found.")
        log.info("mobile.transfer.deleted device=%s transfer=%s", device.id, transfer_id)
        return _json({"deleted": True})

    # ---------------------------------------- remote brain / model switch

    @router.get("/api/mobile/app/brain", operation_id="mobile_brain_get")
    async def phone_brain_get(
        request: Request,
        device: PairedDevice = Depends(require_device),  # noqa: B008
    ) -> JSONResponse:
        _require_capability(device, "brain.switch")
        return _json(await asyncio.to_thread(_brain_snapshot, request))

    @router.put("/api/mobile/app/brain", operation_id="mobile_brain_switch")
    async def phone_brain_switch(
        body: MobileBrainSwitchBody,
        request: Request,
        device: PairedDevice = Depends(require_device),  # noqa: B008
    ) -> JSONResponse:
        _require_capability(device, "brain.switch")
        brain = getattr(request.app.state, "brain", None)
        if brain is None or not hasattr(brain, "switch"):
            raise HTTPException(503, "Brain is still starting up or unavailable.")

        from dodaios.brain.app_control import apply_provider_switch
        from dodaios.core.config import load_config

        provider = body.provider.strip()
        model = _clean_model_name(body.model)
        cfg = getattr(request.app.state, "config", None) or load_config()
        result = await apply_provider_switch(
            "brain",
            provider,
            cfg=cfg,
            persist=body.persist,
            manager=brain,
        )
        if not result.get("ok"):
            log.info(
                "mobile.brain.switch device=%s provider=%s model=%s persist=%s ok=false kind=%s",
                device.id,
                provider,
                model or "",
                body.persist,
                result.get("error_kind"),
            )
            raise HTTPException(
                _SWITCH_ERROR_STATUS.get(str(result.get("error_kind")), 409),
                str(result.get("error") or "Switch failed."),
            )

        persisted = bool(result.get("persisted"))
        applied_live = bool(result.get("applied_live"))
        if model:
            set_model = getattr(brain, "set_model", None)
            if callable(set_model):
                maybe = set_model(model)
                if asyncio.iscoroutine(maybe):
                    await maybe
                applied_live = True
            if body.persist:
                from dodaios.core.config_writer import set_brain_provider_model

                await asyncio.to_thread(set_brain_provider_model, provider, model=model)
                persisted = True

        active_model = model or str(getattr(brain, "active_model", None) or "")
        log.info(
            "mobile.brain.switch device=%s provider=%s model=%s persist=%s ok=true",
            device.id,
            provider,
            active_model,
            body.persist,
        )
        return _json(
            {
                "ok": True,
                "provider": str(result.get("new_provider") or provider),
                "model": active_model,
                "persisted": persisted,
                "applied_live": applied_live,
            }
        )

    return router


__all__ = ["build_extended_router"]
