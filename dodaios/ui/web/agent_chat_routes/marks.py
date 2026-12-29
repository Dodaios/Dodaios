"""The sidebar's marks: pinned, archived and flagged threads, their names and hand order."""

from __future__ import annotations

from typing import Any

from fastapi import (
    APIRouter,
    HTTPException,
    Request,
)
from pydantic import BaseModel, Field

from dodaios.agent_chat.thread_marks import ThreadFlag, ThreadMarkStore
from dodaios.ui.web import agent_chat_routes as _r
from dodaios.ui.web.agent_chat_routes.groups import SESSION_IDS

router = APIRouter()


class ThreadMarksBody(BaseModel):
    title: str | None = Field(default=None, max_length=120, description="The chat's new name.")
    pinned: bool | None = Field(default=None, description="Keep it under Pinned, or let it go.")
    archived: bool | None = Field(
        default=None, description="Move it out of the list, or bring it back."
    )
    flag: ThreadFlag | None = Field(default=None, description="Its flag; empty takes it off.")


class ThreadOrderBody(BaseModel):
    project_id: str = Field(min_length=1, max_length=64)
    session_ids: list[str] = Field(
        max_length=5000,
        description=f"First to last. Empty sorts by recent activity again. {SESSION_IDS}",
    )


class StoredOrder(BaseModel):
    session_ids: list[str] = Field(max_length=5000)
    ordered_ms: int = 0


class AdoptMarksBody(BaseModel):
    """What one browser profile kept in its own storage."""

    pinned: dict[str, int] = Field(default_factory=dict, max_length=5000)
    archived: dict[str, int] = Field(default_factory=dict, max_length=5000)
    flags: dict[str, ThreadFlag] = Field(default_factory=dict, max_length=5000)
    order: dict[str, StoredOrder] = Field(default_factory=dict, max_length=1000)


def _marks(request: Request) -> ThreadMarkStore:
    store: ThreadMarkStore = _r._service(request).store.marks
    return store


@router.get(
    "/thread-marks",
    summary="Which chats are pinned, archived or flagged, and which projects are ordered by hand",
    openapi_extra={"x-jarvis-readonly": True},
)
def get_thread_marks(request: Request) -> dict[str, Any]:
    """Chat ids with when they were pinned or archived, flags, and hand order by project."""
    return _marks(request).read()


@router.patch(
    "/sessions/{session_id}/marks", summary="Pin, archive, flag or rename a chat in the sidebar"
)
def mark_thread(session_id: str, body: ThreadMarksBody, request: Request) -> dict[str, Any]:
    """A field left out stays as it is. Archiving deletes nothing; it can be undone."""
    svc = _r._service(request)
    session = svc.store.get_session(session_id)
    if session is None or session.surface != "agent":
        raise HTTPException(status_code=404, detail="session not found")
    if body.title is not None:
        title = " ".join(body.title.split())
        if not title:
            raise HTTPException(status_code=422, detail="a chat needs a name")
        svc.store.update_session(session_id, title=title)
    _marks(request).mark(session_id, pinned=body.pinned, archived=body.archived, flag=body.flag)
    return _marks(request).read()


@router.put("/thread-order", summary="Put a project's chats in an order by hand")
def order_threads(body: ThreadOrderBody, request: Request) -> dict[str, Any]:
    """The sidebar keeps it until a chat gets a new message, which moves that chat up."""
    _marks(request).set_order(body.project_id, body.session_ids)
    return _marks(request).read()


@router.post(
    "/thread-marks/adopt",
    summary="Take over the marks a browser profile kept itself",
    # The window's own one-time move of its old storage, not something to ask for.
    openapi_extra={"x-jarvis-exclude": True},
)
def adopt_thread_marks(body: AdoptMarksBody, request: Request) -> dict[str, Any]:
    """Only for chats nothing is stored about yet."""
    _marks(request).adopt(
        pinned=body.pinned,
        archived=body.archived,
        flags=body.flags,
        order={
            project_id: (row.session_ids, row.ordered_ms) for project_id, row in body.order.items()
        },
    )
    return _marks(request).read()
