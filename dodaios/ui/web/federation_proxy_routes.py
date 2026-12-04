"""Local proxy to the board federation backend (Phase D).

Background: the frontend runs in the browser and has no access to the
privkey in the credential manager. Instead, frontend components call
these routes; the local Jarvis server signs the calls and forwards
them to the configured backend.

Security constraint: only a whitelist of backend paths is reachable.
Passing arbitrary paths through would undermine the federation
auth model.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from dodaios.board.aggregator import BoardAggregator  # noqa: F401 — keep symbol
from dodaios.board.sync import (
    _KeyringBackend,
    _load_or_create_privkey,
    _resolve_admin_token,
)

try:
    from board_backend.crypto import AUDIENCE_FIELD, canonical_json, sign, signed_audience
except ImportError:
    # `board_backend` is a SEPARATE, optional package (the Board-federation
    # backend). The base app MUST import this module without it (cloud-first:
    # a fresh `pip install .` has no board_backend), so the whole server still
    # boots. The federation routes then return a clear 503 when actually called,
    # instead of crashing the server at import time. ImportError, not only
    # ModuleNotFoundError: an older installed package without endpoint-bound
    # signatures (``signed_audience``) must degrade the same way.
    def _federation_unavailable(*_a: Any, **_k: Any) -> Any:  # type: ignore[misc]
        raise HTTPException(
            status_code=503,
            detail=(
                "Board federation is unavailable — the optional 'board_backend' "
                "package is not installed or is too old."
            ),
        )

    AUDIENCE_FIELD = "aud"
    canonical_json = _federation_unavailable  # type: ignore[assignment]
    sign = _federation_unavailable  # type: ignore[assignment]
    signed_audience = _federation_unavailable  # type: ignore[assignment]

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/board/federation", tags=["board-federation"])


# Whitelist of allowed backend endpoints. The frontend calls the matching
# proxy endpoint, which sends the request on to the backend.
ALLOWED_GET_PATHS = frozenset({
    "/api/v1/me",
    "/api/v1/friends",
    "/api/v1/activities",
    "/api/v1/federation/feed",
})
ALLOWED_POST_PATHS = frozenset({
    "/api/v1/activities",
    "/api/v1/reactions",
    "/api/v1/stories",
})

# PATCH paths have a path parameter — strictly require a 64-char hex pubkey
# with no extra segments, dot-dots, query strings, or fragments.
_ALLOWED_PATCH_PATH_RE = re.compile(r"/api/v1/friends/[0-9a-fA-F]{64}")

_LOOPBACK_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})


def _classify_pair_host(host: str) -> bool:
    """Reject disallowed IP literals and report whether ``host`` is loopback."""
    is_loopback = host in _LOOPBACK_HOSTNAMES
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        log.debug("federation_proxy: pair URL host %r is not an IP literal", host)
        return is_loopback
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.is_link_local or addr.is_unspecified or addr.is_multicast:
        raise HTTPException(
            status_code=400,
            detail="pair url must not point at a link-local or unspecified address",
        )
    return is_loopback or addr.is_loopback


def _validate_pair_url(pair_url: str) -> tuple[str, str]:
    """Validate a friend's pair URL and return ``(origin, token)``.

    Enforces ``https://`` for non-loopback hosts, rejects credentials and
    link-local / unspecified / multicast IP literals (e.g. cloud metadata
    ``169.254.169.254``), and requires a non-empty ``token`` query parameter.
    """
    try:
        parsed = urlsplit(pair_url.strip())
        port = parsed.port
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="invalid pair url") from exc

    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or (port is not None and not 0 < port <= 65535)
    ):
        raise HTTPException(status_code=400, detail="invalid pair url")

    host = parsed.hostname.lower()
    is_loopback = _classify_pair_host(host)
    if parsed.scheme != "https" and not is_loopback:
        raise HTTPException(
            status_code=400,
            detail="pair url must use https:// for non-loopback hosts",
        )

    qs = parse_qs(parsed.query)
    token_list = qs.get("token") or []
    if not token_list or not token_list[0].strip():
        raise HTTPException(status_code=400, detail="pair url has no token")
    token = token_list[0].strip()

    host_part = f"[{host}]" if ":" in host else host
    origin = f"{parsed.scheme}://{host_part}" + (f":{port}" if port is not None else "")
    return origin, token


def _backend_url(request: Request) -> str:
    cfg = request.app.state.config
    url = cfg.board.federation.backend_url
    if not url:
        raise HTTPException(status_code=503, detail="board.federation.backend_url not configured")
    return url.rstrip("/")


def _signed_headers(privkey_hex: str, pubkey_hex: str, payload: dict) -> dict[str, str]:
    sig = sign(payload, privkey_hex=privkey_hex)
    return {
        "Content-Type": "application/json",
        "X-Pubkey": pubkey_hex,
        "X-Jarvis-Sig": sig,
    }


# ----------------------------------------------------------------------
# Status — what do we know about our federation state?
# ----------------------------------------------------------------------

class FederationStatusResponse(BaseModel):
    enabled: bool
    backend_url: str
    pubkey: str | None


@router.get("/status", response_model=FederationStatusResponse)
def status(request: Request) -> FederationStatusResponse:
    cfg = request.app.state.config
    fed = cfg.board.federation
    pubkey: str | None = None
    if fed.enabled:
        try:
            kr = _KeyringBackend()
            _, pubkey = _load_or_create_privkey(kr)
        except Exception:  # noqa: BLE001
            log.exception("could not derive pubkey for status")
    return FederationStatusResponse(
        enabled=fed.enabled,
        backend_url=fed.backend_url,
        pubkey=pubkey,
    )


# ----------------------------------------------------------------------
# Pair — admin-token flow
# ----------------------------------------------------------------------

class PairInitiateProxyResponse(BaseModel):
    token: str
    url: str
    expires_at: str


@router.post("/pair/initiate", response_model=PairInitiateProxyResponse)
async def pair_initiate(request: Request) -> PairInitiateProxyResponse:
    backend = _backend_url(request)
    kr = _KeyringBackend()
    admin = _resolve_admin_token(kr)
    if not admin:
        raise HTTPException(status_code=503, detail="admin token not in keyring")
    async with httpx.AsyncClient(timeout=10.0) as c:
        resp = await c.post(
            f"{backend}/api/v1/pair/initiate",
            json={}, headers={"X-Admin-Token": admin},
        )
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    body = resp.json()
    return PairInitiateProxyResponse(
        token=body["token"],
        url=body["url"],
        expires_at=body["expires_at"],
    )


class PairAcceptProxyRequest(BaseModel):
    pair_url: str             # the URL received from the friend, incl. ?token=...


@router.post("/pair/accept-from-friend")
async def pair_accept_from_friend(
    request: Request, payload: PairAcceptProxyRequest,
) -> dict[str, Any]:
    """We are the friend — we send our pubkey + display name to the
    sender's owner backend.

    We extract the owner base URL and the token from ``pair_url``.
    """
    target_owner_url, token = _validate_pair_url(payload.pair_url)

    kr = _KeyringBackend()
    privkey, pubkey = _load_or_create_privkey(kr)
    cfg = request.app.state.config
    display = cfg.board.federation.display_name or "Dodaios-User"

    own_backend = _backend_url(request)
    body = {
        "token": token,
        "friend_pubkey": pubkey,
        "friend_url": own_backend,
        "friend_display_name": display,
    }
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as c:
        resp = await c.post(f"{target_owner_url}/api/v1/pair/accept", json=body)
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        accept_resp = resp.json()

        # Bidirectional: we now register A as our friend too.
        # That would happen via OUR backend's pair/initiate → A sends an
        # accept back — too complex. Pragma: we add A directly into our
        # own backend via an admin-only "manual add" route that we add
        # here. (Future: A could automatically accept back in a
        # two-phase handshake.)
        admin = _resolve_admin_token(kr)
        if admin:
            await c.post(
                f"{own_backend}/api/v1/pair/initiate",
                json={}, headers={"X-Admin-Token": admin},
            )
            # The initiate token is consumed by the friend, who mirrors this
            # action. For MVP: we return the accept response and the user
            # initiates the second pair step themselves if needed.
        return accept_resp


# ----------------------------------------------------------------------
# Generic GET proxy
# ----------------------------------------------------------------------

@router.get("/get")
async def proxy_get(request: Request,
                    path: str = Query(...),
                    sort: str | None = Query(None)) -> Any:
    if path not in ALLOWED_GET_PATHS:
        raise HTTPException(status_code=400, detail=f"path not allowed: {path}")
    backend = _backend_url(request)
    kr = _KeyringBackend()
    privkey, pubkey = _load_or_create_privkey(kr)
    payload = {"ts_ms": int(time.time() * 1000), AUDIENCE_FIELD: signed_audience("GET", path)}
    body = canonical_json(payload)
    headers = _signed_headers(privkey, pubkey, payload)
    async with httpx.AsyncClient(timeout=10.0) as c:
        params = {"sort": sort} if sort else {}
        resp = await c.request(
            "GET", f"{backend}{path}", content=body, params=params, headers=headers,
        )
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return resp.json()


class ProxyPostRequest(BaseModel):
    path: str
    body: dict[str, Any]


@router.post("/post")
async def proxy_post(request: Request, payload: ProxyPostRequest) -> Any:
    if payload.path not in ALLOWED_POST_PATHS:
        raise HTTPException(status_code=400, detail=f"path not allowed: {payload.path}")
    backend = _backend_url(request)
    kr = _KeyringBackend()
    privkey, pubkey = _load_or_create_privkey(kr)
    # ``aud`` last: the caller's body must never choose which endpoint the
    # signature is valid for.
    full_body = {
        **payload.body,
        "ts_ms": int(time.time() * 1000),
        AUDIENCE_FIELD: signed_audience("POST", payload.path),
    }
    body_bytes = canonical_json(full_body)
    headers = _signed_headers(privkey, pubkey, full_body)
    async with httpx.AsyncClient(timeout=10.0) as c:
        resp = await c.post(f"{backend}{payload.path}", content=body_bytes, headers=headers)
    if resp.status_code not in (200, 201):
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return resp.json()


class ProxyPatchRequest(BaseModel):
    path: str
    body: dict[str, Any]


@router.patch("/patch")
async def proxy_patch(request: Request, payload: ProxyPatchRequest) -> Any:
    if not _ALLOWED_PATCH_PATH_RE.fullmatch(payload.path):
        raise HTTPException(status_code=400, detail=f"path not allowed: {payload.path}")
    backend = _backend_url(request)
    kr = _KeyringBackend()
    privkey, pubkey = _load_or_create_privkey(kr)
    full_body = {
        **payload.body,
        "ts_ms": int(time.time() * 1000),
        AUDIENCE_FIELD: signed_audience("PATCH", payload.path),
    }
    body_bytes = canonical_json(full_body)
    headers = _signed_headers(privkey, pubkey, full_body)
    async with httpx.AsyncClient(timeout=10.0) as c:
        resp = await c.request(
            "PATCH", f"{backend}{payload.path}",
            content=body_bytes, headers=headers,
        )
    if resp.status_code not in (200, 201):
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return resp.json()


# ----------------------------------------------------------------------
# Disconnect — local-only mode
# ----------------------------------------------------------------------

def _persist_federation_disabled() -> bool:
    """Persist ``[board.federation] enabled = false`` via ``config_writer``."""
    from dodaios.core import config_writer
    from dodaios.core.config import clear_config_cache, resolve_config_path

    setter = getattr(config_writer, "set_board_federation_enabled", None)
    if callable(setter):
        setter(False)
        return True

    import tomlkit

    cfg_path = config_writer._ensure_writable_config_path(resolve_config_path())
    with config_writer._WRITE_LOCK:
        doc, had_bom = config_writer._read_doc(cfg_path)
        board_tbl = doc.get("board")
        if board_tbl is None:
            board_tbl = tomlkit.table()
            doc["board"] = board_tbl
        fed_tbl = board_tbl.get("federation")
        if fed_tbl is None:
            fed_tbl = tomlkit.table()
            board_tbl["federation"] = fed_tbl
        fed_tbl["enabled"] = False
        config_writer._write_doc(cfg_path, doc, had_bom)
    clear_config_cache()
    return True


@router.post("/disconnect")
def disconnect(request: Request) -> dict[str, Any]:
    """Sets ``board.federation.enabled = False`` in memory and persists it to
    ``jarvis.toml`` via ``config_writer`` so federation stays off across restarts.
    """
    cfg = request.app.state.config
    cfg.board.federation.enabled = False
    persisted = False
    try:
        persisted = _persist_federation_disabled()
    except OSError as exc:
        log.warning("federation disconnect: failed to persist enabled=false: %s", exc)
    return {"status": "disconnected", "persisted": persisted}
