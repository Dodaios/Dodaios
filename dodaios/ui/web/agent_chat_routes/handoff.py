"""Explicit, reviewed checkpoint transfers for existing coding threads."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from dodaios.ui.web import agent_chat_routes as routes

router = APIRouter()
log = logging.getLogger(__name__)
#: The refusal keys the panel explains; anything else answers "unavailable".
_REASONS = {
    key: key
    for key in (
        "brief_failed",
        "missing",
        "environment",
        "offline",
        "busy",
        "permissions",
        "changed",
        "unsafe",
        "size",
        "repository",
        "publish",
        "login",
        "setup",
        "untracked",
        "unavailable",
    )
}
#: Control characters never belong in a file name shown to the person.
_FILE_NAME = re.compile(r"[\x00-\x1f\x7f]")


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal[
        "options", "brief", "preview", "start", "check", "read", "patch", "release", "environments"
    ]
    target: str = Field("", max_length=200)
    text: str = Field("", max_length=4_000_000)
    history: str = Field("", max_length=4_000_000)
    seq: int | None = Field(None, ge=0)
    environment: str = Field("", pattern=r"^[a-zA-Z0-9._~-]{0,160}$")
    id: str = Field("", pattern=r"^(?:[0-9a-f]{32})?$")
    digest: str = Field("", pattern=r"^(?:[0-9a-f]{64})?$")
    confirm: bool = Field(False, strict=True)
    #: False leaves files Git does not track yet out of the export.
    new_files: bool = Field(True, strict=True)


async def _thread(request: Request, sid: str) -> tuple[Any, Any]:
    svc = await routes._async_service(request)
    session = svc.store.get_session(sid)
    if not session or session.surface != "agent":
        raise HTTPException(404, "missing")
    return svc, session


@router.get("/sessions/{session_id}/handoff", openapi_extra={"x-jarvis-readonly": True})
async def get_handoff(request: Request, session_id: str) -> dict[str, Any]:
    """Local receipt only. Opening a thread never contacts a destination."""
    from dodaios.agent_chat.handoff import current

    svc, _ = await _thread(request, session_id)
    return current(svc.store, session_id)


async def _read_target(session: Any, body: Action, job: dict[str, Any]) -> dict[str, Any]:
    from dodaios.agent_chat import handoff, handoff_cloud, handoff_computer
    from dodaios.agent_chat.handoff_workspace import Refused

    choices = await asyncio.to_thread(handoff.destinations, session)
    target = next((v for v in choices if v["target"] == body.target), None)
    if not target:
        raise Refused("missing")
    if body.action == "environments":
        if target["mode"] != "environment":
            raise Refused("environment")
        from dodaios.agent_chat import runner_cli
        from dodaios.agent_chat.runner_cli.cloud import list_cloud_environments

        with runner_cli.cli_catalog_scope(account_id=target["account"], exact_account=True):
            result = await asyncio.to_thread(list_cloud_environments, target["runner"])
        return {"environments": result["environments"]}
    if body.action == "patch" and target["mode"] == "environment":
        if (
            job.get("id") != body.id
            or job["target"] != body.target
            or job["phase"] != "done"
            or not job.get("remote")
        ):
            raise Refused("missing")
        return await handoff_cloud.result_patch(job)
    if not target.get("available", True) or target["mode"] != "computer":
        raise Refused("offline")
    return await handoff_computer.inspect(target["computer"], body.id, patch=body.action == "patch")


async def _work_folder(request: Request, svc: Any, session: Any) -> str:
    """The checkout the thread's work is in.

    A coding agent often works in its own Git worktree beside the folder the
    thread was opened in; exporting that folder would send the wrong files (or
    an unrelated, much larger tree). The branch the thread created or changed
    last wins when it is a worktree of the same repository; otherwise the
    thread's own folder.
    """
    from dodaios.agent_chat.handoff_workspace import same_repository, worktree_root

    base = await asyncio.to_thread(routes.chat_working_folder, svc, session.surface, session.cwd)
    try:
        from dodaios.agentic_ide.session_branches import pane_branch
        from dodaios.ui.web.agentic_ide_git_routes import thread_branch_record

        record = thread_branch_record(request, session.session_id)
        found = await asyncio.to_thread(pane_branch, record)
    except Exception as exc:  # broad-except: branch evidence is optional; the thread folder stays
        log.info("Handoff: the thread's own branch is unknown (%s)", type(exc).__name__)
        return base
    if found is None or not found.folder or found.unproven:
        return base
    root: str = await asyncio.to_thread(worktree_root, found.folder)
    if not root:
        return base
    linked: bool = await asyncio.to_thread(same_repository, root, base)
    return root if linked else base


async def _transfer(
    request: Request, svc: Any, session: Any, body: Action, job: dict[str, Any]
) -> dict[str, Any]:
    from dodaios.agent_chat import handoff
    from dodaios.agent_chat.handoff_workspace import Refused

    sid = session.session_id
    store = svc.store
    if job:
        if body.action == "start" and job["id"] == body.id and job["digest"] == body.digest:
            return job
        raise Refused("busy")
    handoff.idle(svc, session)
    if not session.cwd or not store.last_seq(sid):
        raise Refused("repository")
    folder = await _work_folder(request, svc, session)
    seq = store.last_seq(sid)
    if body.seq is not None and body.seq != seq:
        raise Refused("changed")
    draft, work, prompt = await asyncio.to_thread(
        handoff.prepare,
        session,
        folder,
        seq,
        body.target,
        body.text,
        body.environment,
        body.id if body.action == "start" else "",
        body.new_files,
        body.history,
    )
    if store.last_seq(sid) != seq:
        raise Refused("changed")
    if body.action == "preview":
        return {**draft, **work.describe(), "prompt": prompt}
    if not body.confirm or not body.id or draft["digest"] != body.digest:
        raise Refused("changed")
    return await handoff.start(svc, session, draft, work, prompt)


@router.post(
    "/sessions/{session_id}/handoff",
    summary="Hand a coding chat over to another computer or the cloud",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def post_handoff(request: Request, session_id: str, body: Action) -> Any:
    from dodaios.agent_chat import handoff
    from dodaios.agent_chat.handoff_workspace import Refused

    svc, session = await _thread(request, session_id)
    store = svc.store
    sid = session_id
    try:
        job = handoff.current(store, sid)
        if body.action in {"options", "brief"}:
            from dodaios.agent_chat import handoff_brief
            from dodaios.agent_chat.service import session_runner

            seq = store.last_seq(sid)
            if body.action == "brief":
                if job or body.seq != seq:
                    raise Refused("changed")
                return await handoff_brief.generate(svc, session, seq)
            return {
                "seq": seq,
                "runner": await asyncio.to_thread(session_runner, session),
                "choices": await asyncio.to_thread(handoff.destinations, session),
                **await asyncio.to_thread(handoff_brief.transcript, store, sid),
            }
        if body.action in {"read", "patch", "environments"}:
            return await _read_target(session, body, job)
        if body.action == "release":
            if not body.confirm:
                raise Refused("permissions")
            handoff.release(store, sid, body.id)
            return {}
        if body.action == "check":
            if not job or job["id"] != body.id:
                raise Refused("missing")
            if job["phase"] in {"sending", "verifying"}:
                return job
            return await handoff.refresh(store, sid, job)
        return await _transfer(request, svc, session, body, job)
    except Refused as exc:
        # Only a known, fixed reason key leaves; ``files`` are the project's own
        # relative names the person has to change, never exception text.
        reason = _REASONS.get(str(exc), "unavailable")
        files = [_FILE_NAME.sub("", name)[:300] for name in exc.files if isinstance(name, str)]
        return JSONResponse({"detail": reason, "files": files}, status_code=409)
    except HTTPException:
        raise
    except Exception as exc:  # broad-except: sanitize provider and SSH errors at the HTTP boundary
        log.warning("Handoff action %s unavailable (%s)", body.action, type(exc).__name__)
        raise HTTPException(502, "unavailable") from exc
