"""Per-turn git checkpoint listing and revert routes for agent-chat sessions."""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, HTTPException, Request
from loguru import logger
from pydantic import AliasChoices, BaseModel, Field

from dodaios.agent_chat.app_service import service_from_state
from dodaios.agent_chat.events import make_event
from dodaios.agentic_ide.git_ops import GitError
from dodaios.agentic_ide.turn_checkpoints import (
    checkpoint_ref_for,
    diff_checkpoint_to_head,
    get_turn_checkpoint_diff,
    left_out_files,
    list_checkpoints,
    restore_checkpoint,
)
from dodaios.core.git_safe import printable

if TYPE_CHECKING:
    from dodaios.agentic_ide.change_history import History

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
        "compared to its start. Older comparisons are approximate (exact=false)."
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
    not_restored: list[str] = []

    if body.restore_code:
        cwd = str(getattr(session, "cwd", "") or "").strip()
        if not cwd:
            raise HTTPException(status_code=400, detail="session has no working folder")
        try:
            result = await asyncio.to_thread(restore_checkpoint, cwd, ref, create_safety_ref=True)
        except GitError as exc:
            status_code = 404 if exc.code == "not_found" else 400
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
        safety_ref = result.safety_ref
        files_restored = result.files_restored
        not_restored = result.not_restored

    payload = {
        "turn_id": body.turn_id,
        "ref": ref,
        "restore_code": body.restore_code,
        "safety_ref": safety_ref,
        "files_restored": files_restored,
        "restored_count": len(files_restored),
        "not_restored": not_restored,
    }
    await svc._emit(session_id, make_event("checkpoint_reverted", payload))
    return {"ok": True, "session_id": session_id, **payload}


class Selection(BaseModel, extra="forbid"):
    source: str = Field(default="turn", max_length=40)
    selected: list[str] = Field(min_length=1, max_length=8000)
    decisions: dict[str, str] = Field(default_factory=dict, max_length=8000)
    state: str = Field(default="", pattern=r"^(?:[a-f0-9]{64})?$")


class ApplySelection(Selection):
    # Not called a token: the app-action catalog leaves out whatever carries one.
    preview_id: str = Field(
        pattern=r"^[a-f0-9]{64}$",
        validation_alias=AliasChoices("preview_id", "token"),
        description="The token the preview returned for the same selection.",
    )


@contextmanager
def _changes(
    request: Request, session_id: str, turn_id: str, source: str, *, writing: bool = False
) -> Iterator[History]:
    from dodaios.agentic_ide.change_history import history
    from dodaios.agentic_ide.turn_changes import ChangeError

    svc = _require_service(request)
    session = svc.store.get_session(session_id)
    if not session or session.surface != "agent" or session.computer_id or not session.cwd:
        raise HTTPException(404, "history")
    if writing and svc.is_running(session_id):
        raise HTTPException(409, "busy")
    if writing and session.permission_mode in ("plan", "read-only"):
        raise HTTPException(403, "readonly")
    try:
        events = svc.store.list_events_matching(
            session_id, ["checkpoint_created"], field="turn_id", value=turn_id
        )
        if len(events) != 1:
            raise ChangeError("history")
        yield history(session.cwd, session_id, turn_id, events[0]["payload"], source)
    except ChangeError as exc:
        raise HTTPException(409, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, "readonly") from exc
    except (OSError, ValueError, GitError, subprocess.SubprocessError) as exc:
        raise HTTPException(409, "unsupported") from exc


_CHANGES = "/sessions/{session_id}/checkpoints/{turn_id}/changes"


@router.get(_CHANGES)
def turn_changes(
    session_id: str, turn_id: str, request: Request, source: str = "turn"
) -> dict[str, Any]:
    """Selectable changes and durable operations for this exact chat turn."""
    from dodaios.agentic_ide.turn_changes import describe

    with _changes(request, session_id, turn_id, source) as book:
        return {
            "files": describe(book.changes),
            "actions": book.actions,
            "redo": book.redo,
            "left_out": printable(left_out_files(book.root, book.commit)),
        }


@router.post(_CHANGES + "/preview")
def preview_changes(
    session_id: str, turn_id: str, body: Selection, request: Request
) -> dict[str, Any]:
    """Calculate an inverse without touching the worktree, index, history or refs."""
    from dodaios.agentic_ide.selective_undo import plan

    with _changes(request, session_id, turn_id, body.source) as book:
        return plan(book, body.selected, body.decisions, body.state).response()


def _apply_changes(
    session_id: str, turn_id: str, body: ApplySelection, request: Request
) -> dict[str, Any]:
    """Emit only a reference to the saved operation, never file contents or decisions."""
    from dodaios.agentic_ide.selective_undo import plan

    with _changes(request, session_id, turn_id, body.source, writing=True) as book:
        review = plan(book, body.selected, body.decisions, body.state)
        action = review.apply(book, body.token)
        return {
            "kind": "turn_edit",
            "turn_id": turn_id,
            "action": action,
            "redo": not book.redo,
            "count": len(review.updates),
            "file": review.updates[0].path if len(review.updates) == 1 else "",
        }


@router.post(_CHANGES + "/apply", openapi_extra={"x-jarvis-dangerous": True})
async def apply_changes(
    session_id: str, turn_id: str, body: ApplySelection, request: Request
) -> dict[str, str]:
    """Rebuild the signed preview and persist its inverse for the next review."""
    svc = await asyncio.to_thread(_require_service, request)
    notice = await asyncio.to_thread(_apply_changes, session_id, turn_id, body, request)
    try:
        await svc.post_notice(session_id, notice)
    except Exception:  # broad-except: the edit is already durable and must not be retried
        logger.exception("Could not post the time machine entry for turn {}", turn_id)
    return {"action": notice["action"]}


@router.get(
    "/sessions/{session_id}/turns/{turn_id}/file-diff",
    summary="How a finished turn changed one of its files",
)
def turn_file_change(
    session_id: str, turn_id: str, folder: str, path: str, request: Request
) -> dict[str, Any]:
    """The diff behind one row of the changed-files card (a ``turn_files`` entry)."""
    from dodaios.agentic_ide.turn_files import turn_file_diff

    svc = _require_service(request)
    session = svc.store.get_session(session_id)
    events = (
        svc.store.list_events_matching(
            session_id, ["turn_files"], field="turn_id", value=turn_id
        )
        if session is not None
        else []
    )
    for item in events[-1]["payload"].get("files") or [] if events else []:
        if item.get("folder") == folder and item.get("path") == path:
            diff = turn_file_diff(session.cwd, item)
            if diff is not None:
                return asdict(diff)
    raise HTTPException(status_code=404, detail="This change is no longer available.")


__all__ = ["RevertCheckpointBody", "router"]
