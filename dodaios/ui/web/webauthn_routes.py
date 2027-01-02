"""Authenticated REST routes for owner WebAuthn / Passkey approval verification.

Mounted under ``/api/security/webauthn/*`` with ``require_control_key_or_session``
authentication. All handlers are synchronous ``def`` (SQLite + cryptography run in
FastAPI's threadpool without blocking the shared asyncio event loop).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from dodaios.security.webauthn import (
    WebAuthnChallengeError,
    WebAuthnError,
    WebAuthnReplayError,
    WebAuthnStore,
    WebAuthnVerificationError,
)
from dodaios.ui.web.control_auth import require_control_key_or_session

router = APIRouter(
    prefix="/api/security/webauthn",
    tags=["security"],
    dependencies=[Depends(require_control_key_or_session)],
)


def _get_store(request: Request) -> WebAuthnStore:
    """Return the app's lazy WebAuthnStore (created on first request, not at boot)."""
    existing = getattr(request.app.state, "webauthn_store", None)
    if isinstance(existing, WebAuthnStore):
        return existing
    from dodaios.core.config import DATA_DIR  # noqa: PLC0415

    db_path = Path(DATA_DIR) / "security" / "webauthn.db"
    store = WebAuthnStore(db_path)
    request.app.state.webauthn_store = store
    return store


def _resolve_rp_and_origin(
    request: Request,
    rp_id: str | None,
    origin: str | None,
) -> tuple[str, str]:
    """Derive RP ID and origin from explicit payload or the incoming HTTP request."""
    req_origin = (origin or request.headers.get("origin") or "").strip().rstrip("/")
    if not req_origin:
        scheme = request.url.scheme or "http"
        host = request.headers.get("host") or request.url.netloc or "localhost"
        req_origin = f"{scheme}://{host}"
    resolved_rp_id = (rp_id or "").strip()
    if not resolved_rp_id:
        parsed = urlparse(req_origin)
        resolved_rp_id = parsed.hostname or "localhost"
    return resolved_rp_id, req_origin


class RegisterOptionsBody(BaseModel):
    rp_id: str | None = Field(default=None, max_length=253)
    origin: str | None = Field(default=None, max_length=512)
    rp_name: str = Field(default="Dodaios", min_length=1, max_length=80)
    user_name: str = Field(default="owner", min_length=1, max_length=80)
    user_display_name: str = Field(default="Owner", min_length=1, max_length=80)


class RegisterVerifyBody(BaseModel):
    credential_id: str = Field(min_length=1, max_length=512)
    client_data_json: str = Field(min_length=1, max_length=16384)
    public_key: str = Field(min_length=1, max_length=4096)
    authenticator_data: str | None = Field(default=None, max_length=16384)
    label: str = Field(default="Owner Passkey", max_length=80)
    transports: list[str] = Field(default_factory=list, max_length=8)
    rp_id: str | None = Field(default=None, max_length=253)
    origin: str | None = Field(default=None, max_length=512)


class ChallengeBody(BaseModel):
    action_summary: str = Field(default="", max_length=240)
    rp_id: str | None = Field(default=None, max_length=253)
    origin: str | None = Field(default=None, max_length=512)


class VerifyAssertionBody(BaseModel):
    credential_id: str = Field(min_length=1, max_length=512)
    client_data_json: str = Field(min_length=1, max_length=16384)
    authenticator_data: str = Field(min_length=1, max_length=16384)
    signature: str = Field(min_length=1, max_length=1024)
    rp_id: str | None = Field(default=None, max_length=253)
    origin: str | None = Field(default=None, max_length=512)
    require_user_verification: bool = False


@router.get("/credentials", summary="List registered WebAuthn credentials")
def list_credentials(request: Request) -> dict[str, Any]:
    store = _get_store(request)
    creds = [c.to_public_dict() for c in store.list_credentials()]
    return {"credentials": creds, "count": len(creds)}


@router.post("/register/options", summary="Start WebAuthn passkey registration")
def register_options(body: RegisterOptionsBody, request: Request) -> dict[str, Any]:
    store = _get_store(request)
    rp_id, origin = _resolve_rp_and_origin(request, body.rp_id, body.origin)
    return store.begin_registration(
        rp_id=rp_id,
        rp_name=body.rp_name,
        origin=origin,
        user_name=body.user_name,
        user_display_name=body.user_display_name,
    )


@router.post("/register/verify", status_code=201, summary="Verify and store a WebAuthn passkey")
def register_verify(body: RegisterVerifyBody, request: Request) -> dict[str, Any]:
    store = _get_store(request)
    rp_id, origin = _resolve_rp_and_origin(request, body.rp_id, body.origin)
    try:
        cred = store.complete_registration(
            credential_id=body.credential_id,
            client_data_json_b64=body.client_data_json,
            public_key_b64=body.public_key,
            expected_rp_id=rp_id,
            expected_origin=origin,
            label=body.label,
            authenticator_data_b64=body.authenticator_data,
            transports=body.transports,
        )
    except WebAuthnChallengeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except WebAuthnVerificationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except WebAuthnError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "credential": cred.to_public_dict()}


@router.post("/challenge", summary="Create a single-use WebAuthn approval challenge")
def create_challenge(body: ChallengeBody, request: Request) -> dict[str, Any]:
    store = _get_store(request)
    rp_id, origin = _resolve_rp_and_origin(request, body.rp_id, body.origin)
    return store.begin_challenge(
        rp_id=rp_id,
        origin=origin,
        action_summary=body.action_summary,
    )


@router.post("/verify", summary="Verify a WebAuthn approval assertion")
def verify_assertion(body: VerifyAssertionBody, request: Request) -> dict[str, Any]:
    store = _get_store(request)
    rp_id, origin = _resolve_rp_and_origin(request, body.rp_id, body.origin)
    try:
        result = store.verify_assertion(
            credential_id=body.credential_id,
            client_data_json_b64=body.client_data_json,
            authenticator_data_b64=body.authenticator_data,
            signature_b64=body.signature,
            expected_rp_id=rp_id,
            expected_origin=origin,
            require_user_verification=body.require_user_verification,
        )
    except WebAuthnReplayError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except WebAuthnChallengeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except WebAuthnVerificationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except WebAuthnError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "verified": result.verified,
        "credential_id": result.credential_id,
        "label": result.label,
        "rp_id": result.rp_id,
        "sign_count": result.sign_count,
        "user_verified": result.user_verified,
        "action_summary": result.action_summary,
    }


@router.delete("/credentials/{cred_id}", summary="Remove a registered WebAuthn passkey")
def delete_credential(cred_id: str, request: Request) -> dict[str, Any]:
    store = _get_store(request)
    if not store.delete_credential(cred_id):
        raise HTTPException(status_code=404, detail="unknown credential id")
    return {"ok": True, "deleted": cred_id}


__all__ = ["router"]
