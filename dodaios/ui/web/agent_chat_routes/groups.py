"""Thread groups: the named bundles a project's threads can stand in (sidebar only)."""

from __future__ import annotations

from pathlib import PurePath
from typing import Any

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Request,
)
from pydantic import BaseModel, Field

from dodaios.agent_chat.thread_groups import (
    ICONS,
    NAME_MAX,
    GroupColor,
    GroupNameTakenError,
    GroupNotFoundError,
    ThreadGroupStore,
    ThreadsNotFoundError,
)
from dodaios.ui.web import agent_chat_routes as _r

router = APIRouter()

#: How a route describes a list of chats to an agent.
SESSION_IDS = "Chat session ids, as GET /api/agent-chat/sessions lists them."


class CreateThreadGroupBody(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX, description="The group's name.")
    project_id: str = Field(
        default="",
        max_length=64,
        description="The project the group stands in; empty takes the first chat's project.",
    )
    color: GroupColor | None = Field(
        default=None, description="Icon colour; left out, one the project does not use yet."
    )
    icon: str = Field(
        default="",
        max_length=40,
        description="The icon that fits the task best, or one emoji. Empty takes the first.",
        json_schema_extra={"enum": list(ICONS)},
    )
    session_ids: list[str] = Field(default_factory=list, max_length=500, description=SESSION_IDS)


class UpdateThreadGroupBody(BaseModel):
    name: str | None = Field(default=None, max_length=NAME_MAX, description="The new name.")
    color: GroupColor | None = Field(default=None, description="The new icon colour.")
    icon: str | None = Field(
        default=None,
        max_length=40,
        description="The new icon, or one emoji.",
        json_schema_extra={"enum": list(ICONS)},
    )


class ThreadGroupOrderBody(BaseModel):
    project_id: str = Field(min_length=1, max_length=64)
    group_ids: list[str] = Field(
        max_length=500, description="The project's group ids, first to last."
    )


class ThreadGroupMembersBody(BaseModel):
    session_ids: list[str] = Field(min_length=1, max_length=500, description=SESSION_IDS)


def _groups(request: Request) -> ThreadGroupStore:
    store: ThreadGroupStore = _r._service(request).store.groups
    return store


def _refusal(exc: Exception) -> HTTPException:
    if isinstance(exc, GroupNotFoundError | ThreadsNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    return HTTPException(
        status_code=409 if isinstance(exc, GroupNameTakenError) else 422, detail=str(exc)
    )


def _project_for(request: Request, body: CreateThreadGroupBody) -> str:
    """The named project, or the one whose folder holds the first chat's folder."""
    from dodaios.agentic_ide import workspace_catalog
    from dodaios.agentic_ide.session import get_registry

    projects = workspace_catalog.project_graph(get_registry())["projects"]
    if body.project_id:
        if any(project["id"] == body.project_id for project in projects):
            return body.project_id
        raise HTTPException(status_code=404, detail="No such project")
    first = body.session_ids[0] if body.session_ids else ""
    session = _r._service(request).store.get_session(first) if first else None
    if session is not None:
        cwd = PurePath(session.cwd)
        holding = [p for p in projects if p["path"] and cwd.is_relative_to(p["path"])]
        if holding:
            return str(max(holding, key=lambda p: len(p["path"]))["id"])
    raise HTTPException(
        status_code=422,
        detail="Name the project_id: it does not follow from the chats "
        "(GET /api/agentic-ide/projects lists the projects).",
    )


@router.get(
    "/thread-groups",
    summary="List the chat groups in the sidebar with the chats in each",
    openapi_extra={"x-jarvis-readonly": True},
)
def list_thread_groups(
    request: Request, project_id: str = Query("", max_length=64)
) -> dict[str, Any]:
    """Every group, or one project's, in sidebar order. A group only sorts the sidebar."""
    return {"groups": [group.to_dict() for group in _groups(request).list_groups(project_id)]}


@router.post(
    "/thread-groups",
    status_code=201,
    summary="Group chats: create a chat group with chats in it",
)
def create_thread_group(body: CreateThreadGroupBody, request: Request) -> dict[str, Any]:
    """It bundles them under a name in the sidebar. No folder is created."""
    project_id = _project_for(request, body)
    try:
        group = _groups(request).create(
            project_id,
            body.name,
            color=body.color,
            icon=body.icon,
            session_ids=body.session_ids,
        )
    except (LookupError, ValueError) as exc:
        raise _refusal(exc) from exc
    return group.to_dict()


@router.put("/thread-groups/order", summary="Reorder a project's chat groups")
def reorder_thread_groups(body: ThreadGroupOrderBody, request: Request) -> dict[str, Any]:
    """Groups left out keep their order behind the named ones."""
    try:
        groups = _groups(request).reorder(body.project_id, body.group_ids)
    except LookupError as exc:
        raise _refusal(exc) from exc
    return {"groups": [group.to_dict() for group in groups]}


@router.patch(
    "/thread-groups/{group_id}", summary="Rename a chat group, or change its icon or colour"
)
def update_thread_group(
    group_id: str, body: UpdateThreadGroupBody, request: Request
) -> dict[str, Any]:
    """A field left out stays as it is."""
    try:
        return (
            _groups(request)
            .update(group_id, name=body.name, color=body.color, icon=body.icon)
            .to_dict()
        )
    except (LookupError, ValueError) as exc:
        raise _refusal(exc) from exc


@router.delete("/thread-groups/{group_id}", summary="Dissolve a chat group and keep its chats")
def delete_thread_group(group_id: str, request: Request) -> dict[str, Any]:
    """The chats stay in their project; only the group goes."""
    try:
        _groups(request).delete(group_id)
    except LookupError as exc:
        raise _refusal(exc) from exc
    return {"removed": True}


@router.post("/thread-groups/{group_id}/chats", summary="Move chats into a chat group")
def add_to_thread_group(
    group_id: str, body: ThreadGroupMembersBody, request: Request
) -> dict[str, Any]:
    """A chat stands in one group at most, so it leaves the one it was in."""
    try:
        return _groups(request).add(group_id, body.session_ids).to_dict()
    except LookupError as exc:
        raise _refusal(exc) from exc


@router.post(
    "/thread-groups/{group_id}/chats/remove",
    summary="Take chats out of a chat group",
    openapi_extra={"x-jarvis-dangerous": True},
)
def remove_from_thread_group(
    group_id: str, body: ThreadGroupMembersBody, request: Request
) -> dict[str, Any]:
    """The chats stay in their project, outside any group."""
    try:
        return _groups(request).remove(group_id, body.session_ids).to_dict()
    except LookupError as exc:
        raise _refusal(exc) from exc
