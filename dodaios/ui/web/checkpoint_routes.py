"""Per-turn git checkpoint listing and revert routes for agent-chat sessions."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from dodaios.agent_chat.app_service import service_from_state
from dodaios.agent_chat.events import make_event
from dodaios.agentic_ide.git_ops import GitError
from dodaios.agentic_ide.turn_checkpoints import (
    checkpoint_ref_for,
    diff_checkpoint_to_head,
    get_turn_checkpoint_diff,
    list_checkpoints,
    restore_checkpoint,
)

router = APIRouter(prefix="/api/agent-chat", tags=["agent-chat-checkpoints"])


class RevertCheckpointBody(BaseModel):
    """Request body for reverting a coding thread to a saved turn checkpoint."""

    turn_id: str = Field(..., min_length=1, description="The turn ID whose checkpoint to restore.")
    restore_code: bool = Field(
        default=True,
        description="When true, also restore workspace files to the checkpoint snapshot.",
    )


def _require_service(request: Request) -> Any:
    svc = service_from_state(request.app.state)
    if svc is None:
        raise HTTPException(status_code=503, detail="agent chat service unavailable")
    return svc


@router.get(
    "/sessions/{session_id}/checkpoints",
    summary="List per-turn git checkpoints for a chat session",
    description=(
        "Returns saved turn checkpoints for the session's workspace along with the "
        "list of files that would change if restored."
    ),
)
def list_session_checkpoints(session_id: str, request: Request) -> dict[str, Any]:
    svc = _require_service(request)
    session = svc.store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    cwd = str(getattr(session, "cwd", "") or "").strip()
    if not cwd:
        return {"session_id": session_id, "checkpoints": []}
    checkpoints = list_checkpoints(cwd, session_id)
    rows: list[dict[str, Any]] = []
    for cp in checkpoints:
        files_to_restore = diff_checkpoint_to_head(cwd, cp.ref)
        rows.append(
            {
                **cp.to_dict(),
                "files_to_restore": files_to_restore,
                "files_to_restore_count": len(files_to_restore),
            }
        )
    return {"session_id": session_id, "checkpoints": rows}


@router.get(
    "/sessions/{session_id}/checkpoints/{turn_id}/diff",
    summary="Get the turn-scoped git diff for a saved turn checkpoint",
    description=(
        "Returns the files changed and unified diff introduced by a single turn "
        "compared to the previous checkpoint in the session (or its parent commit)."
    ),
)
def get_session_checkpoint_diff(
    session_id: str,
    turn_id: str,
    request: Request,
) -> dict[str, Any]:
    svc = _require_service(request)
    session = svc.store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    cwd = str(getattr(session, "cwd", "") or "").strip()
    if not cwd:
        raise HTTPException(status_code=400, detail="session has no working folder")
    try:
        diff = get_turn_checkpoint_diff(cwd, session_id, turn_id)
    except GitError as exc:
        status_code = 404 if exc.code == "not_found" else 400
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    return diff.to_dict()


@router.post(
    "/sessions/{session_id}/checkpoints/revert",
    summary="Revert a chat session to a saved turn checkpoint",
    description=(
        "Optionally restores workspace files to the checkpoint snapshot (saving a "
        "pre-revert safety ref first) and records a checkpoint_reverted event."
    ),
    openapi_extra={"x-jarvis-dangerous": True},
)
async def revert_session_checkpoint(
    session_id: str,
    body: RevertCheckpointBody,
    request: Request,
) -> dict[str, Any]:
    svc = await asyncio.to_thread(_require_service, request)
    session = svc.store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    if svc.is_running(session_id):
        raise HTTPException(status_code=409, detail="cannot revert while a turn is running")

    ref = checkpoint_ref_for(session_id, body.turn_id)
    safety_ref: str | None = None
    files_restored: list[str] = []

    if body.restore_code:
        cwd = str(getattr(session, "cwd", "") or "").strip()
        if not cwd:
            raise HTTPException(status_code=400, detail="session has no working folder")
        try:
            result = await asyncio.to_thread(
                restore_checkpoint, cwd, ref, create_safety_ref=True
            )
        except GitError as exc:
            status_code = 404 if exc.code == "not_found" else 400
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
        safety_ref = result.safety_ref
        files_restored = result.files_restored

    payload = {
        "turn_id": body.turn_id,
        "ref": ref,
        "restore_code": body.restore_code,
        "safety_ref": safety_ref,
        "files_restored": files_restored,
        "restored_count": len(files_restored),
    }
    await svc._emit(session_id, make_event("checkpoint_reverted", payload))
    return {"ok": True, "session_id": session_id, **payload}


__all__ = ["RevertCheckpointBody", "router"]
