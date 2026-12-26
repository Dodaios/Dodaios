"""Opt-in quit transfer settings and read-only inspection of placed agents."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field


def placement_listener(request: Request) -> Any:
    """What a workspace whose panes are set up on a computer says once that is done.

    The copy runs after the response (``Registry.start(on_placed=...)``), so
    the window that asked is no longer waiting on anything: this tells every
    window. ``placed`` wakes the panes that wait on the copy, ``place_failed``
    carries the sentence why they never will (the panes are gone by then).
    """
    from dodaios.agentic_ide.session import workspace_changed_event

    bus = getattr(request.app.state, "bus", None)

    async def _placed(session: Any, error: str | None) -> None:
        if bus is None:
            return
        if error is None:
            notices = [t.notice for t in session.terminals if t.notice and t.computer_id]
            reason, message = "placed", notices[0] if notices else ""
        else:
            reason, message = "place_failed", error
        try:
            await bus.publish(
                workspace_changed_event(
                    session, reason, source_layer="agentic_ide_routes", message=message
                )
            )
        except Exception as exc:  # broad-except: notification is not the work
            logging.getLogger(__name__).debug("AgenticIdeWorkspaceChanged publish failed: %s", exc)

    return _placed


class RemoteCopyRequest(BaseModel):
    workspace_id: str = Field(default="", max_length=128)
    pane: str = Field(default="", max_length=256)
    session_id: str = Field(default="", max_length=128)
    computer_id: str = Field(min_length=1, max_length=128)
    mode: Literal["list", "file", "changes"] = "list"
    path: str = Field(default="", max_length=2048)


async def remote_copy(request: Request, body: RemoteCopyRequest) -> dict[str, Any]:
    import asyncssh

    from dodaios.agent_chat.runner_cli.cloud import is_cloud_target
    from dodaios.agentic_ide.remote import remote_folder_of
    from dodaios.agentic_ide.remote_inspect import inspect_copy
    from dodaios.agentic_ide.session import get_registry
    from dodaios.computers.remote_terminal import pool_for
    from dodaios.computers.service import ComputerError, get_service
    from dodaios.computers.ssh import SshError

    if is_cloud_target(body.computer_id) or bool(body.session_id) == bool(body.workspace_id):
        raise HTTPException(400, "Choose one SSH thread or pane.")
    snapshot = ""
    thread_folder = None
    if body.session_id:
        from dodaios.ui.web.agent_chat_routes.helpers import _async_service

        service = await _async_service(request)
        thread = await asyncio.to_thread(service.store.get_session, body.session_id)
        if (
            not thread
            or thread.surface != "agent"
            or not thread.cwd
            or thread.computer_id != body.computer_id
        ):
            raise HTTPException(409, "This thread no longer runs there.")
        thread_folder = Path(thread.cwd)
    else:
        workspace = get_registry().get(body.workspace_id)
        term = workspace.find(body.pane) if workspace and body.pane else None
        if (
            not term
            or term.placing
            or term.computer_id != body.computer_id
            or not term.remote_folder
        ):
            raise HTTPException(409, "This pane no longer runs there.")
        folder = term.remote_folder
        snapshot = term.offload_snapshot or ""
    try:
        if not get_service().get(body.computer_id).enabled:
            raise HTTPException(409, "This computer is switched off.")
        pool = pool_for(body.computer_id)
        if thread_folder is not None:
            folder = await remote_folder_of(pool, thread_folder, thread_id=body.session_id)
        return await inspect_copy(pool, folder, body.mode, body.path, snapshot)
    except (ValueError, ComputerError) as exc:
        raise HTTPException(409, "This remote copy cannot be read.") from exc
    except (OSError, asyncssh.Error, SshError) as exc:
        logging.getLogger(__name__).info("Remote inspection failed: %s", type(exc).__name__)
        raise HTTPException(502, "Cannot read the remote copy. Check the connection.") from exc


class OffloadOnQuitRequest(BaseModel):
    computer_id: str | None = Field(
        default=None, description="Computer to move running panes to on quit; null turns it off."
    )


def get_offload_on_quit() -> dict:
    from dodaios.agentic_ide import offload_on_quit

    return {"computer_id": offload_on_quit.target(), "last_run": offload_on_quit.last_run()}


def put_offload_on_quit(req: OffloadOnQuitRequest) -> dict:
    """Opt in (a computer id) or out (null) of keeping agents working after quit."""
    from dodaios.agentic_ide import offload_on_quit
    from dodaios.computers.service import ComputerError, get_service

    if req.computer_id:
        try:
            chosen = get_service().get(req.computer_id)
        except ComputerError as exc:
            raise HTTPException(status_code=404, detail=exc.message) from exc
        if chosen.facts and chosen.facts.os_id == "windows":
            raise HTTPException(409, "Windows cannot keep these terminals running after quit.")
        if chosen.health.status == "provisioning":
            raise HTTPException(409, "This computer is still being prepared.")
        if not chosen.enabled:
            raise HTTPException(
                status_code=409, detail="This computer is switched off. Switch it on first."
            )
    offload_on_quit.set_target(req.computer_id)
    return {"computer_id": offload_on_quit.target(), "last_run": offload_on_quit.last_run()}


def register(router: APIRouter) -> None:
    """Use the main IDE router for both eager and deferred server construction."""
    router.post("/remote-copy", summary="Browse a remote checkout and its changes")(remote_copy)
    router.get("/offload-on-quit", summary="Where running panes move on quit")(get_offload_on_quit)
    router.put("/offload-on-quit", summary="Select a computer for running panes on quit")(
        put_offload_on_quit
    )
