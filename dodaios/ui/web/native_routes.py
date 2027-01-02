"""Pairing and grant routes of the native Nelson companion (BL-010 T15).

``router`` (challenge, devices, revoke, listener) sits on the desktop app
behind the owner's session like any desktop route. ``phone_router`` (redeem,
refresh) is served only by the native HTTPS listener on the local network,
which serves nothing else: those routes authenticate inside the handler with a
one-use challenge or the phone's own token and device-key proof. A PWA phone
token is never accepted here, and a native token is accepted nowhere else.
"""

from __future__ import annotations

import logging
import ssl
import threading
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from dodaios.core.nelson_receipts import ReceiptLedger
from dodaios.core.paths import user_data_dir
from dodaios.mobile import native_session
from dodaios.mobile.native_grants import Grant, NativeGrantError, NativeGrantStore

log = logging.getLogger("dodaios.ui.web.native_routes")

router = APIRouter(tags=["nelson-native"])
phone_router = APIRouter(tags=["nelson-native-phone"])

_STORE: NativeGrantStore | None = None
_STORE_LOCK = threading.Lock()


def get_native_grants() -> NativeGrantStore:
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            _STORE = NativeGrantStore(user_data_dir() / "nelson" / "native_grants.sqlite3")
        return _STORE


def set_native_grants(store: NativeGrantStore | None) -> None:
    """Test hook: swap the process-wide store."""
    global _STORE
    with _STORE_LOCK:
        _STORE = store


_RECEIPTS: ReceiptLedger | None = None
_PORT: native_session.TurnPort | None = None


def get_native_receipts() -> ReceiptLedger:
    """The receipt ledger; the first use in a process ends any work a crash left active."""
    global _RECEIPTS
    with _STORE_LOCK:
        if _RECEIPTS is None:
            ledger = ReceiptLedger(user_data_dir() / "nelson" / "native_receipts.sqlite3")
            ledger.recover()
            _RECEIPTS = ledger
        return _RECEIPTS


def set_native_receipts(ledger: ReceiptLedger | None) -> None:
    """Test hook: swap the process-wide receipt ledger."""
    global _RECEIPTS
    with _STORE_LOCK:
        _RECEIPTS = ledger


def set_turn_port(port: native_session.TurnPort | None) -> None:
    """What the phone's turns reach; set when the owner turns the listener on."""
    global _PORT
    _PORT = port


def _server_context() -> tuple[ssl.SSLContext, str]:
    from dodaios.mobile import native_tls
    from dodaios.society.credentials import OsSecrets

    return native_tls.server_context(user_data_dir() / "nelson", OsSecrets())


def _listener() -> Any:
    from dodaios.ui.web import native_listener

    return native_listener


def _error(code: str, status: int, message: str = "") -> JSONResponse:
    return JSONResponse(
        {"code": code, "message": (message or code.replace("_", " "))[:256],
         "trace_id": str(uuid.uuid4())},
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


def invalid_input() -> JSONResponse:
    return _error("invalid_input", 400)


def _ok(value: object) -> JSONResponse:
    return JSONResponse(value, headers={"Cache-Control": "no-store"})


def _idempotency(key: str | None) -> str | None:
    try:
        return str(uuid.UUID(key or ""))
    except ValueError:  # not a UUID: the caller answers 400 idempotency_key_required
        return None


def _local_https(request: Request) -> bool:
    # Imported here: mobile_routes mounts this module's owner router.
    from dodaios.ui.web.mobile_routes import _client_is_private

    return request.url.scheme == "https" and _client_is_private(request)


def _bearer(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() or None if scheme.lower() == "bearer" else None


class ScopeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scopes: list[str] = Field(max_length=4)
    session_ids: list[str] = Field(max_length=20)
    subject: str | None = Field(default=None, max_length=64)


class Redeem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_id: str = Field(max_length=64)
    challenge: str = Field(max_length=512)
    device_public_key: str = Field(max_length=2048)
    proof: str = Field(max_length=2048)


class TurnBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: uuid.UUID
    operation_id: uuid.UUID
    generation: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=8000)


class StopBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: uuid.UUID
    generation: int = Field(ge=0)


class Refresh(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: str = Field(max_length=64)
    proof: str = Field(max_length=2048)


IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]


@router.post("/api/nelson/native/pair/challenge", operation_id="createNativeChallenge")
def create_challenge(body: ScopeRequest, idempotency_key: IdempotencyKey = None) -> JSONResponse:
    key = _idempotency(idempotency_key)
    if key is None:
        return _error("idempotency_key_required", 400)
    listener = _listener().current()
    if listener is None:
        return _error("listener_off", 503, "The phone companion's local HTTPS listener is off.")
    try:
        issued = get_native_grants().issue_challenge(
            scopes=body.scopes, session_ids=body.session_ids, subject=body.subject,
            idempotency_key=key, origin=listener.origin, certificate_sha256=listener.sha256,
        )
    except NativeGrantError as exc:
        return _error(exc.code, exc.status)
    return _ok(issued)


@phone_router.post("/api/nelson/native/pair/redeem", operation_id="redeemNativeChallenge")
def redeem_challenge(
    request: Request, body: Redeem, idempotency_key: IdempotencyKey = None
) -> JSONResponse:
    if not _local_https(request):
        return _error("local_https_required", 403)
    if _idempotency(idempotency_key) is None:
        return _error("idempotency_key_required", 400)
    try:
        grant, token = get_native_grants().redeem(
            challenge_id=body.challenge_id, challenge=body.challenge,
            device_public_key=body.device_public_key, proof=body.proof,
        )
    except NativeGrantError as exc:
        log.info("Native pairing refused: %s", exc.code)
        return _error(exc.code, exc.status)
    return _ok({"device_id": grant.device_id, "access_token": token,
                "expires_ms": grant.expires_ms, "scopes": list(grant.scopes)})


@phone_router.post("/api/nelson/native/token/refresh", operation_id="refreshNativeCredential")
def refresh_token(request: Request, body: Refresh) -> JSONResponse:
    if not _local_https(request):
        return _error("local_https_required", 403)
    try:
        grant, token = get_native_grants().refresh(_bearer(request), body.device_id, body.proof)
    except NativeGrantError as exc:
        log.info("Native token refresh refused: %s", exc.code)
        return _error(exc.code, exc.status)
    return _ok({"device_id": grant.device_id, "access_token": token,
                "expires_ms": grant.expires_ms, "scopes": list(grant.scopes)})


def _phone_grant(request: Request) -> Grant:
    """Local HTTPS, then a live native token; nothing else is looked at before these."""
    if not _local_https(request):
        raise NativeGrantError("local_https_required", 403)
    grant = get_native_grants().authenticate(_bearer(request))
    if grant is None:
        raise NativeGrantError("unauthenticated", 401)
    return grant


def _turn_port() -> native_session.TurnPort:
    if _PORT is None or not _PORT.ready():
        raise NativeGrantError("native_unavailable", 503)
    return _PORT


@phone_router.get("/api/nelson/native/session", operation_id="getNativeSession")
async def native_session_info(request: Request) -> JSONResponse:
    try:
        grant = _phone_grant(request)
        return _ok(await native_session.read_session(get_native_receipts(), grant))
    except NativeGrantError as exc:
        return _error(exc.code, exc.status)


@phone_router.post("/api/nelson/native/turn", operation_id="submitNativeTurn")
async def native_turn(
    request: Request, body: TurnBody, idempotency_key: IdempotencyKey = None
) -> JSONResponse:
    try:
        grant = _phone_grant(request)
        if _idempotency(idempotency_key) is None:
            raise NativeGrantError("idempotency_key_required", 400)
        receipt = await native_session.submit_turn(
            get_native_receipts(), _turn_port(), grant,
            session_id=str(body.session_id), operation_id=str(body.operation_id),
            generation=body.generation, text=body.text,
        )
    except NativeGrantError as exc:
        return _error(exc.code, exc.status)
    return _ok(receipt.public())


@phone_router.post("/api/nelson/native/stop", operation_id="cancelNativeSession")
async def native_stop(
    request: Request, body: StopBody, idempotency_key: IdempotencyKey = None
) -> JSONResponse:
    try:
        grant = _phone_grant(request)
        key = _idempotency(idempotency_key)
        if key is None:
            raise NativeGrantError("idempotency_key_required", 400)
        receipt = await native_session.stop(
            get_native_receipts(), _turn_port(), grant,
            session_id=str(body.session_id), operation_id=key, generation=body.generation,
        )
    except NativeGrantError as exc:
        return _error(exc.code, exc.status)
    return _ok(receipt.public())


@phone_router.get("/api/nelson/native/operations/{operation_id}", operation_id="getNativeOperation")
async def native_operation(request: Request, operation_id: str) -> JSONResponse:
    try:
        grant = _phone_grant(request)
        receipt = (
            await native_session.read_receipt(get_native_receipts(), grant, operation_id)
            if _idempotency(operation_id) is not None else None
        )
    except NativeGrantError as exc:
        return _error(exc.code, exc.status)
    if receipt is None:
        return _error("not_found", 404)
    return _ok(receipt.public())


@router.get("/api/nelson/native/devices", operation_id="listNativeDevices")
def list_devices() -> JSONResponse:
    return _ok({"devices": [grant.public() for grant in get_native_grants().devices()]})


@router.delete("/api/nelson/native/devices/{device_id}", operation_id="revokeNativeDevice")
def revoke_device(device_id: str, idempotency_key: IdempotencyKey = None) -> JSONResponse:
    if _idempotency(idempotency_key) is None:
        return _error("idempotency_key_required", 400)
    store = get_native_grants()
    if not store.revoke(device_id) and device_id not in {g.device_id for g in store.devices()}:
        return _error("not_found", 404)
    return _ok({"revoked": True})


class ListenerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


def _listener_status() -> JSONResponse:
    listener = _listener().current()
    return _ok({
        "enabled": listener is not None,
        "origin": listener.origin if listener is not None else None,
        "certificate_sha256": listener.sha256 if listener is not None else None,
    })


@router.get("/api/nelson/native/listener", operation_id="getNativeListener")
def listener_status() -> JSONResponse:
    return _listener_status()


@router.put("/api/nelson/native/listener", operation_id="setNativeListener")
async def set_listener(request: Request, body: ListenerBody) -> JSONResponse:
    """Turn the local HTTPS listener on or off; it is off again after a restart."""
    module = _listener()
    if not body.enabled:
        await module.disable()
        set_turn_port(None)
        return _listener_status()
    from dodaios.ui.web.mobile_routes import lan_addresses

    try:
        await module.enable(lan_addresses, _server_context)
    except LookupError:
        return _error("no_local_network", 503, "This computer has no private network address.")
    except (OSError, RuntimeError, ValueError) as exc:
        log.warning("Native companion listener did not start: %s", exc)
        return _error("listener_failed", 503, "The phone companion listener could not start.")
    set_turn_port(native_session.ChatServiceTurnPort(request.app.state))
    return _listener_status()


__all__ = [
    "get_native_grants",
    "get_native_receipts",
    "phone_router",
    "router",
    "set_native_grants",
    "set_native_receipts",
    "set_turn_port",
]
