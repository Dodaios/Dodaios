"""``POST /api/v1/identity/register`` — admin-only identity creation."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select

from ..auth import get_db, require_admin_token
from ..models import Identity
from ..schemas import RegisterRequest, RegisterResponse

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/identity", tags=["identity"])


@router.post(
    "/register",
    response_model=RegisterResponse,
    dependencies=[Depends(require_admin_token)],
)
def register(request: Request, payload: RegisterRequest) -> RegisterResponse:
    """Registers a new pubkey with the backend.

    Re-registering the *same* pubkey updates ``display_name`` idempotently.
    Attempting to register a second, distinct pubkey on this single-tenant
    backend is rejected with ``409 Conflict`` so the owner identity cannot be
    wedged into a multi-identity 503 state.
    """
    pubkey = payload.pubkey.lower()
    with get_db(request) as session:
        ident = session.get(Identity, pubkey)
        if ident is None:
            existing = session.execute(select(Identity)).scalars().first()
            if existing is not None:
                raise HTTPException(
                    status_code=409,
                    detail="an identity is already registered for this backend",
                )
            ident = Identity(
                pubkey=pubkey,
                display_name=payload.display_name,
            )
            session.add(ident)
        else:
            ident.display_name = payload.display_name
        session.commit()
        session.refresh(ident)
        return RegisterResponse(
            pubkey=ident.pubkey,
            display_name=ident.display_name,
            created_at=ident.created_at,
        )
