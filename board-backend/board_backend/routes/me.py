"""``GET /api/v1/me``, ``GET /api/v1/me/export`` (GDPR Art. 15/20),
and ``DELETE /api/v1/identity`` (GDPR Art. 17 owner erasure)."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, or_, select

from ..auth import SignedAuth, get_db, require_signed_request
from ..models import ActivityItem, Friend, Identity, PairToken, PushLog, Reaction
from ..schemas import (
    ExportActivityItem,
    ExportIdentityItem,
    ExportPushLogItem,
    ExportReactionItem,
    FriendItem,
    MeExportResponse,
    MeResponse,
    OwnerDeleteAck,
)

router = APIRouter(prefix="/api/v1", tags=["me"])


def _parse_payload(raw: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


@router.get("/me", response_model=MeResponse)
def me(
    request: Request,
    auth: SignedAuth = Depends(require_signed_request),  # noqa: B008
) -> MeResponse:
    with get_db(request) as session:
        ident = session.get(Identity, auth.identity.pubkey)
        assert ident is not None  # the auth dep already checked this
        push_count = session.scalar(
            select(func.count(PushLog.id)).where(PushLog.pubkey == ident.pubkey),
        ) or 0
        return MeResponse(
            pubkey=ident.pubkey,
            display_name=ident.display_name,
            created_at=ident.created_at,
            last_sync_at=ident.last_sync_at,
            push_count=push_count,
        )


@router.get("/me/export", response_model=MeExportResponse)
def export_me(
    request: Request,
    auth: SignedAuth = Depends(require_signed_request),  # noqa: B008
) -> MeExportResponse:
    """GDPR Art. 15 / Art. 20: machine-readable export of all owner data."""
    with get_db(request) as session:
        ident = session.get(Identity, auth.identity.pubkey)
        if ident is None:
            raise HTTPException(status_code=404, detail="identity not found")

        push_logs = session.execute(
            select(PushLog)
            .where(PushLog.pubkey == ident.pubkey)
            .order_by(PushLog.received_at.asc())
        ).scalars().all()

        friends = session.execute(
            select(Friend)
            .where(Friend.owner_pubkey == ident.pubkey)
            .order_by(Friend.paired_at.asc())
        ).scalars().all()

        activities = session.execute(
            select(ActivityItem)
            .where(ActivityItem.author_pubkey == ident.pubkey)
            .order_by(ActivityItem.created_at.asc())
        ).scalars().all()

        activity_ids = [a.id for a in activities]
        if activity_ids:
            reaction_filter = or_(
                Reaction.reactor_pubkey == ident.pubkey,
                Reaction.item_id.in_(activity_ids),
            )
        else:
            reaction_filter = Reaction.reactor_pubkey == ident.pubkey
        reactions = session.execute(
            select(Reaction)
            .where(reaction_filter)
            .order_by(Reaction.created_at.asc())
        ).scalars().all()

        return MeExportResponse(
            exported_at=datetime.now(UTC),
            identity=ExportIdentityItem(
                pubkey=ident.pubkey,
                display_name=ident.display_name,
                bio=ident.bio,
                created_at=ident.created_at,
                last_sync_at=ident.last_sync_at,
            ),
            push_log=[
                ExportPushLogItem(
                    id=row.id,
                    received_at=row.received_at,
                    daily_stats_count=row.daily_stats_count,
                    achievements_count=row.achievements_count,
                    payload_ts_ms=row.payload_ts_ms,
                )
                for row in push_logs
            ],
            friends=[
                FriendItem(
                    pubkey=f.friend_pubkey,
                    url=f.friend_url,
                    display_name=f.friend_display_name,
                    paired_at=f.paired_at,
                    last_pull_at=f.last_pull_at,
                    pull_interval_s=f.pull_interval_s,
                )
                for f in friends
            ],
            activities=[
                ExportActivityItem(
                    id=a.id,
                    kind=a.kind,
                    payload=_parse_payload(a.payload),
                    created_at=a.created_at,
                    visibility=a.visibility,
                    expires_at=a.expires_at,
                )
                for a in activities
            ],
            reactions=[
                ExportReactionItem(
                    id=r.id,
                    item_id=r.item_id,
                    reactor_pubkey=r.reactor_pubkey,
                    reaction=r.reaction,
                    created_at=r.created_at,
                )
                for r in reactions
            ],
        )


@router.delete("/identity", response_model=OwnerDeleteAck)
def delete_owner_identity(
    request: Request,
    auth: SignedAuth = Depends(require_signed_request),  # noqa: B008
) -> OwnerDeleteAck:
    """GDPR Art. 17: full cascading erasure of the authenticated owner."""
    pubkey = auth.identity.pubkey
    with get_db(request) as session:
        ident = session.get(Identity, pubkey)
        if ident is None:
            raise HTTPException(status_code=404, detail="identity not found")

        activities = session.execute(
            select(ActivityItem).where(ActivityItem.author_pubkey == pubkey)
        ).scalars().all()
        activity_ids = [a.id for a in activities]

        if activity_ids:
            reaction_filter = or_(
                Reaction.reactor_pubkey == pubkey,
                Reaction.item_id.in_(activity_ids),
            )
        else:
            reaction_filter = Reaction.reactor_pubkey == pubkey
        reactions = session.execute(
            select(Reaction).where(reaction_filter)
        ).scalars().all()
        for r in reactions:
            session.delete(r)

        for a in activities:
            session.delete(a)

        friends = session.execute(
            select(Friend).where(Friend.owner_pubkey == pubkey)
        ).scalars().all()
        for f in friends:
            session.delete(f)

        pair_tokens = session.execute(
            select(PairToken).where(PairToken.owner_pubkey == pubkey)
        ).scalars().all()
        for tok in pair_tokens:
            session.delete(tok)

        push_logs = session.execute(
            select(PushLog).where(PushLog.pubkey == pubkey)
        ).scalars().all()
        for row in push_logs:
            session.delete(row)

        session.flush()
        session.delete(ident)
        session.commit()

    puller = getattr(request.app.state, "federation_puller", None)
    if puller is not None:
        puller.friends_changed()

    return OwnerDeleteAck(
        deleted=True,
        pubkey=pubkey,
        deleted_push_logs=len(push_logs),
        deleted_friends=len(friends),
        deleted_pair_tokens=len(pair_tokens),
        deleted_activities=len(activities),
        deleted_reactions=len(reactions),
    )
