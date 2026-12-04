"""Process-local tokens for authenticated UI and mission WebSocket sessions.

Tokens are minted only behind the global Host/Origin/credential boundary, live
in memory, and disappear on restart. Mission sockets keep their narrower
hello-frame check as defense in depth; the main UI session itself is carried in
an HttpOnly cookie managed by :mod:`dodaios.ui.web.surface_security`.
"""
from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from typing import Final

from fastapi import APIRouter
from fastapi.responses import JSONResponse

# Module-global token store: token -> (created_monotonic, optional grant_id).
# Bounded cardinality with LRU eviction and finite TTL; cleared on restart.
_LOCK = threading.Lock()
_TOKENS: OrderedDict[str, tuple[float, str | None]] = OrderedDict()
_TOKEN_BYTES: Final[int] = 32  # 256 bits of entropy
_MAX_TOKENS: int = 4096
_TOKEN_TTL_S: float = 7 * 24 * 3600.0


def _prune_locked(now: float) -> None:
    if _TOKEN_TTL_S <= 0:
        return
    expired = [tok for tok, (created, _grant) in _TOKENS.items() if now - created > _TOKEN_TTL_S]
    for tok in expired:
        del _TOKENS[tok]


def _store_locked(tok: str, *, grant_id: str | None = None) -> None:
    now = time.monotonic()
    _prune_locked(now)
    if tok in _TOKENS:
        _TOKENS.move_to_end(tok)
        _TOKENS[tok] = (now, grant_id)
        return
    while len(_TOKENS) >= _MAX_TOKENS:
        _TOKENS.popitem(last=False)
    _TOKENS[tok] = (now, grant_id)


def issue_token(*, grant_id: str | None = None) -> str:
    """Generates a URL-safe token and stores it as valid."""
    tok = secrets.token_urlsafe(_TOKEN_BYTES)
    with _LOCK:
        _store_locked(tok, grant_id=grant_id)
    return tok


def validate_token(tok: str) -> bool:
    """True if the token is in the store and has not expired."""
    if not tok:
        return False
    now = time.monotonic()
    with _LOCK:
        entry = _TOKENS.get(tok)
        if entry is None:
            return False
        created, _grant_id = entry
        if _TOKEN_TTL_S > 0 and now - created > _TOKEN_TTL_S:
            del _TOKENS[tok]
            return False
        _TOKENS.move_to_end(tok)
        return True


def register_token(tok: str, *, grant_id: str | None = None) -> None:
    """Register an externally-minted token as valid. Idempotent.

    The fast-boot boundary can mint an authenticated HttpOnly session before the
    full app exists. Registering that issued session preserves it at handoff.
    """
    if tok:
        with _LOCK:
            _store_locked(tok, grant_id=grant_id)


def revoke_token(tok: str) -> None:
    """Best-effort removal of the token. Idempotent."""
    with _LOCK:
        _TOKENS.pop(tok, None)


def revoke_grant(grant_id: str) -> int:
    """Invalidate every active session token minted under ``grant_id``."""
    if not grant_id:
        return 0
    with _LOCK:
        stale = [tok for tok, (_created, gid) in _TOKENS.items() if gid == grant_id]
        for tok in stale:
            del _TOKENS[tok]
        return len(stale)


def reset_tokens() -> None:
    """Test hook: clears the store entirely."""
    with _LOCK:
        _TOKENS.clear()


router = APIRouter(prefix="/api/missions/auth", tags=["missions-auth"])


@router.get("/token")
async def get_token() -> JSONResponse:
    """Return a fresh in-memory mission token without allowing caching."""
    return JSONResponse(
        {"token": issue_token()},
        headers={"Cache-Control": "no-store"},
    )
