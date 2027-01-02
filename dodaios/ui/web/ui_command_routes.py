"""Show or arrange something in the app window from outside it (``/api/ui/open``, ``/layout``).

What a click does inside the window (which page is open, whether the sidebar is
folded) lives in the window alone. These two routes hand the same thing to every
open window over ``/ws``, so an agent can do it for the person. Values are
absolute, never a toggle: two windows end up the same, and asking twice does no
harm. A detached single-page window has nothing to arrange: it ignores both
(``lib/uiCommands.ts``) and does not count as an open window (``?solo=1`` on its socket).
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from dodaios.core.events import Event, NavigateSidebar, UiCommand
from dodaios.plugins.tool.navigate import KNOWN

router = APIRouter(prefix="/api/ui", tags=["ui"])

_SOURCE = "ui.web.ui_command_routes"

_FOLDED = "Ids of projects and chat groups in the sidebar's list."

PageId = Annotated[str, Field(json_schema_extra={"enum": sorted(KNOWN)})]
Shown = Literal["shown", "hidden"]
SettingsGroup = Literal["languages", "app", "voice", "volume", "audio-devices", "wake-word"]
SidePanel = Literal[
    "closed",
    "browser",
    "agents",
    "changes",
    "files",
    "search",
    "git",
    "skills",
    "chat",
    "subscriptions",
    "resources",
    "debug",
    "pull-request",
]
PageLayout = Literal[
    "single", "columns-2", "rows-2", "main-stack", "stack-main", "columns-3", "grid-4"
]


class UiOpenBody(BaseModel, extra="forbid"):
    """Exactly one thing to show; ``beside`` only says where."""

    page: PageId | None = Field(default=None, description="A page's id.")
    chat: str | None = Field(
        default=None, max_length=200, description="A chat's id, from GET /api/agent-chat/sessions."
    )
    workspace: str | None = Field(
        default=None,
        max_length=200,
        description="A terminal workspace's id, from GET /api/agentic-ide/workspaces.",
    )
    settings: SettingsGroup | None = Field(default=None, description="A group in Settings.")
    file: str | None = Field(
        default=None, max_length=4096, description="A file's absolute path, for the side panel."
    )
    new_chat_in: str | None = Field(
        default=None,
        max_length=200,
        description="A project's id: opens an empty new chat in it, nothing is sent.",
    )
    beside: bool = Field(
        default=False, description="With page or a coding chat: next to what is open now."
    )


class UiLayoutBody(BaseModel, extra="forbid"):
    """Only the fields that are sent change."""

    sidebar: Shown | None = Field(default=None, description="The sidebar with the chats.")
    fold: list[str] | None = Field(default=None, max_length=200, description=_FOLDED)
    unfold: list[str] | None = Field(default=None, max_length=200, description=_FOLDED)
    side_panel: SidePanel | None = Field(
        default=None, description="The coding view's side panel: closed, or the tab to show."
    )
    side_panel_size: Literal["normal", "full"] | None = Field(
        default=None, description="full covers the whole coding view."
    )
    ide_view: Literal["chat", "grid"] | None = Field(
        default=None, description="The coding view as one chat or as the terminal grid."
    )
    terminal_drawer: Shown | None = Field(
        default=None, description="The terminal under the open coding chat."
    )
    thread_overview: Shown | None = Field(
        default=None, description="The overview card beside the open coding chat."
    )
    assistant_panel: Shown | None = Field(
        default=None, description="The panel beside the assistant's chat."
    )
    pages: PageLayout | None = Field(
        default=None, description="How many pages share the window, and how."
    )
    zoom_percent: int | None = Field(
        default=None,
        ge=25,
        le=300,
        description="The desktop window's zoom. A browser tab has only the browser's own, "
        "which this does not change.",
    )


def _chat_surface(request: Request, chat: str) -> str:
    """Which part of the window a chat belongs to; 404 when it has none."""
    from .agent_chat_routes import _service

    session = _service(request).store.get_session(chat)
    surface = str(getattr(session, "surface", "") or "")
    if surface not in ("agent", "jarvis"):
        raise HTTPException(status_code=404, detail="No chat with this id can be shown.")
    return surface


async def _tell_windows(request: Request, event: Event) -> dict[str, Any]:
    clients = getattr(request.app.state, "ws_clients", {}).values()
    windows = sum(client.query_params.get("solo") != "1" for client in clients)
    bus = getattr(request.app.state, "bus", None)
    if not windows or bus is None:
        raise HTTPException(status_code=409, detail="No app window is open to show this in.")
    await bus.publish(event)
    return {"ok": True, "windows": windows}


@router.post(
    "/open",
    operation_id="open_in_app_window",
    summary="Open a chat, a new chat, a page, a workspace, a file or a settings section",
)
async def open_in_app_window(body: UiOpenBody, request: Request) -> dict[str, Any]:
    """In the app window. A file opens in the side panel."""
    target = body.model_dump(exclude_none=True, exclude={"beside"})
    if len(target) != 1:
        raise HTTPException(
            status_code=422,
            detail="Name exactly one of page, chat, workspace, settings, file, new_chat_in.",
        )
    if body.page is not None and body.page not in KNOWN:
        raise HTTPException(
            status_code=422, detail=f"No such page. Pages: {', '.join(sorted(KNOWN))}."
        )
    surface = await asyncio.to_thread(_chat_surface, request, body.chat) if body.chat else ""
    if body.beside and not (body.page or surface == "agent"):
        raise HTTPException(
            status_code=422, detail="Only a page or a coding chat can stand beside another."
        )
    event: Event
    if body.page and not body.beside:
        event = NavigateSidebar(source_layer=_SOURCE, section=body.page)
    elif body.chat and not body.beside:
        section, kind = ("agentic-ide", "thread") if surface == "agent" else ("chats", "chat")
        event = NavigateSidebar(
            source_layer=_SOURCE, section=section, target=kind, target_id=body.chat
        )
    else:
        event = UiCommand(source_layer=_SOURCE, kind="open", args={**target, "beside": body.beside})
    return await _tell_windows(request, event)


@router.post(
    "/layout",
    operation_id="arrange_app_window",
    summary=(
        "Collapse or show the sidebar, fold a project or chat group in it, open or close the "
        "side panel (changes, git, files, browser), split view, zoom"
    ),
)
async def arrange_app_window(body: UiLayoutBody, request: Request) -> dict[str, Any]:
    """Arrange the app window: panels, terminal drawer, chat or grid layout, pages side by side."""
    args = body.model_dump(exclude_none=True)
    if not args:
        raise HTTPException(status_code=422, detail="Name at least one thing to arrange.")
    return await _tell_windows(request, UiCommand(source_layer=_SOURCE, kind="layout", args=args))
