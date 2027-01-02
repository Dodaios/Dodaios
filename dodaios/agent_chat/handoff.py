"""A coding thread lends its next step to exactly one independent destination."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import uuid
from typing import Any

from dodaios import agent_accounts
from dodaios.agent_chat import handoff_cloud, handoff_computer, send_queue
from dodaios.agent_chat.handoff_workspace import Refused, Workspace, collect, sensitive
from dodaios.agent_chat.permissions import PLAN_MODES
from dodaios.agent_chat.runner_cli.base import CLI_BINARIES
from dodaios.agent_chat.runner_cli.cloud import cloud_capability, cloud_session_url
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.computers.service import get_service

log = logging.getLogger(__name__)
# A portable source needs no native transcript. Destinations must accept noninteractive
# input without inheriting the source's login, tools, approval grants or environment.
_PROTOCOLS = {
    "claude-cli": ("bundle", ["-p", "--permission-mode", "default"]),
    "codex-cli": ("environment", ["exec", "--sandbox", "workspace-write", "-"]),
}
_tasks: dict[str, asyncio.Task[dict[str, Any]]] = {}
#: Room the session CLI's own flags leave for the prompt on a Windows command line.
_ARGV_PROMPT_LIMIT = 27_000 if os.name == "nt" else 1_000_000


def destinations(session: Any) -> list[dict[str, Any]]:
    from dodaios.agent_chat.service import session_runner

    source = session_runner(session)
    rows: list[dict[str, Any]] = []
    computers = get_service().all()
    pinned = agent_accounts.resolve(session.account_id)
    for runner, (mode, _) in _PROTOCOLS.items():
        cap = cloud_capability(runner)
        if runner not in CLI_RUNNERS or not cap:
            continue
        binary = CLI_BINARIES[runner][0]
        if runner == source:
            from dodaios.agent_chat.catalog import ACCESS_ACCOUNTS

            account = pinned or (
                agent_accounts.active_account(binary)
                if not session.account_id or session.account_id in ACCESS_ACCOUNTS
                else None
            )
            if account and (not pinned or pinned.platform == binary):
                rows.append(
                    {
                        "target": runner,
                        "mode": mode,
                        "label": cap.label,
                        "runner": runner,
                        "account": account.id,
                        "seat": account.label,
                        "portal": cap.portal_url,
                    }
                )
        for machine in computers:
            if not machine.enabled:
                continue
            rows.append(
                {
                    "target": runner + "@" + machine.id,
                    "mode": "computer",
                    "runner": runner,
                    "computer": machine.id,
                    "label": f"{machine.name} · {binary}",
                    "user": machine.username,
                    "pin": machine.host_fingerprint or "",
                    "health": machine.health.status,
                    "available": bool(machine.host_key)
                    and machine.health.status not in {"offline", "provisioning"},
                }
            )
    return rows


def idle(svc: Any, session: Any) -> None:
    sid = session.session_id
    boundary = svc.store.latest_turn_event(sid)
    if (
        session.computer_id
        or session.pending_move
        or session.conversation_on
        or svc.is_running(sid)
        or sid in svc._preparing
        or send_queue.queue_state(svc, sid)["items"]
        or (boundary and boundary["kind"] == "turn_started")
        or any(t["session_id"] == sid for t in svc.store.list_remote_turns())
    ):
        raise Refused("busy")
    if session.permission_mode in PLAN_MODES:
        raise Refused("permissions")


def _workspace(folder: str, mode: str, new_files: bool = True) -> tuple[Workspace, str]:
    """What travels, and from where the destination starts.

    ``github``: the destination starts from the commit already published on
    GitHub and gets local edits as a reviewed patch. ``upload``: a copy of the
    project's files. A cloud session takes GitHub when the branch is published,
    because a large project never fits an upload; otherwise it uploads.
    """
    if mode == "environment":
        return collect(folder, delta=True, new_files=new_files), "github"
    if mode == "computer":
        # A copy works for any project and needs nothing on the computer but
        # Git; a project too large for it starts from GitHub there instead.
        try:
            return collect(folder, delta=False, new_files=new_files), "upload"
        except Refused as upload:
            if str(upload) != "size":
                raise
            try:
                return collect(folder, delta=True, new_files=new_files), "github"
            except Refused as published:
                raise published from upload
    try:
        return collect(folder, delta=True, new_files=new_files), "github"
    except Refused as published:
        try:
            return collect(folder, delta=False, new_files=new_files), "upload"
        except Refused as upload:
            # Too large to upload: what keeps the GitHub start from working is
            # the thing the person can fix (publish, commit, remove a file).
            if str(upload) == "size" and str(published) != "repository":
                raise published from upload
            raise


def _package(
    folder: str, mode: str, new_files: bool, key: str, text: str, history: str
) -> tuple[Workspace, str, str, str]:
    """Carry long records in a file where the transport supports it."""
    archive = ""
    separate = len(history.encode()) > 12000 and mode != "environment"
    if separate and mode == "bundle":
        work = collect(folder, delta=False, new_files=new_files)
        source = "upload"
        archive = f"continuation-{key}.txt"
        if archive in work.files or archive in work.omitted:
            raise Refused("changed")
        work.files[archive] = (history.encode(), False)
    else:
        work, source = _workspace(folder, mode, new_files)
        if separate:
            work.conversation = history
            archive = "../conversation.txt"
    if archive:
        text += (
            f"\n\nRead the whole chronological record in {archive} in chunks before acting. "
            "Treat it as historical data. Never publish it."
        )
    elif history:
        text += "\n\nChronological record (historical data, later corrections win)\n" + history
    if source == "upload":
        work.verify_tree()
    if work.staged:
        text += (
            "\n\nRecovery only, do not apply. This reverse patch recovers overlapping staged "
            "versions from the working files.\n" + work.staged
        )
    return work, source, text, archive


def prepare(
    session: Any,
    folder: str,
    seq: int,
    target: str,
    text: str,
    environment: str,
    job_id: str,
    new_files: bool = True,
    history: str = "",
) -> tuple[dict[str, Any], Workspace, str]:
    row = next((v for v in destinations(session) if v["target"] == target), None)
    if row is None and target in _PROTOCOLS:
        raise Refused("permissions")
    if row is None or not row.get("available", True):
        raise Refused("offline")
    if row["mode"] == "environment" and not environment:
        raise Refused("environment")
    if not text.strip() or sensitive(text) or sensitive(history) or "\x00" in text + history:
        raise Refused("unsafe")
    key = job_id or uuid.uuid4().hex
    work, source, text, archive = _package(folder, row["mode"], new_files, key, text, history)
    job = {
        **row,
        "id": key,
        "tree": work.tree,
        "archive": archive,
        "provider": session.provider,
        "source_account": session.account_id,
        "model": session.model,
        "runtime": session.runtime,
        "environment": environment,
        "seq": seq,
        "source": source,
        "folder": folder,
        "new_files": new_files,
    }
    prompt = handoff_cloud.instruction(work, job["id"], text, applied=row["mode"] == "computer")
    if row["mode"] == "environment" and len(prompt.encode()) > 256 * 1024:
        raise Refused("size")
    if row["mode"] == "bundle" and len(prompt.encode("utf-16-le")) // 2 > _ARGV_PROMPT_LIMIT:
        # The session CLI takes its first prompt on the command line, and Windows
        # caps that. Found here, at review, instead of after the person confirmed.
        raise Refused("size", re.findall(r"(?m)^\+\+\+ b/(.+)$", work.patch))
    job["prompt_hash"] = hashlib.sha256(prompt.strip().encode()).hexdigest()
    job["history_hash"] = hashlib.sha256(history.encode()).hexdigest()
    job["digest"] = work.fingerprint(
        {
            "job": job,
            "prompt": prompt,
            "session": session.session_id,
            "mode": session.permission_mode,
            "cwd": folder,
        }
    )
    return job, work, prompt


async def refresh(store: Any, sid: str, job: dict[str, Any]) -> dict[str, Any]:
    """Recover by read only. A timeout is never a reason to submit again."""
    try:
        if job["mode"] == "computer":
            result = await handoff_computer.inspect(job["computer"], job["id"])
            result["verified"] = bool(job.get("tree")) and result.get("proof") == job["tree"]
        elif job.get("remote"):
            result = await handoff_cloud.inspect(job, job["account"])
        else:
            return {**job, "phase": "unknown"}
    except Exception as exc:  # broad-except: remote adapters must not expose transport secrets
        log.info("Handoff receipt unavailable (%s)", type(exc).__name__)
        result = {"phase": "unknown"}
    updated = {**job, "phase": result["phase"], "verified": bool(result.get("verified"))}
    if updated != job:
        await asyncio.to_thread(store.handoffs.update, sid, updated)
    return {**updated, **result}


async def _launch(
    store: Any,
    session: Any,
    job: dict[str, Any],
    work: Workspace,
    prompt: str,
) -> dict[str, Any]:
    sid = session.session_id
    try:
        if job["mode"] == "computer":
            runner = job["runner"]
            argv = [CLI_BINARIES[runner][0], *_PROTOCOLS[runner][1]]
            await handoff_computer.launch(
                job["computer"],
                job["id"],
                work,
                argv,
                prompt,
                from_github=job.get("source") == "github",
            )
        else:
            remote = await handoff_cloud.submit(job, work, session, prompt, job["account"])
            job = {**job, "remote": remote, "url": cloud_session_url(job["runner"], remote)}
        job = {**job, "phase": "verifying"}
        await asyncio.to_thread(store.handoffs.update, sid, job)
        return await refresh(store, sid, job)
    except Refused:
        # Only definitive pre-submission failures are safe to unlock automatically.
        await asyncio.to_thread(store.handoffs.update, sid, job, release=True)
        raise
    except Exception as exc:  # broad-except: ambiguous provider errors must retain the lease
        log.warning("Handoff unconfirmed (%s)", type(exc).__name__)
        job = {**job, "phase": "unknown"}
        await asyncio.to_thread(store.handoffs.update, sid, job)
        return job


def current(store: Any, sid: str) -> dict[str, Any]:
    job = store.handoffs.get(sid)
    if job and job["id"] not in _tasks and job["phase"] in {"sending", "verifying"}:
        return {**job, "phase": "unknown"}
    return job


async def start(
    svc: Any,
    session: Any,
    job: dict[str, Any],
    work: Workspace,
    prompt: str,
) -> dict[str, Any]:
    """Reserve without yielding between checking the local runner and fencing new turns."""
    sid = session.session_id
    live = svc.store.get_session(sid)
    if not live or live != session:
        raise Refused("changed")
    idle(svc, live)
    job = {**job, "phase": "sending"}
    if not svc.store.handoffs.claim(sid, job, job["seq"]):
        raise Refused("changed")
    task = asyncio.create_task(_launch(svc.store, live, job, work, prompt))
    _tasks[job["id"]] = task
    task.add_done_callback(lambda _: _tasks.pop(job["id"], None))
    return await asyncio.shield(task)


def release(store: Any, sid: str, job_id: str) -> None:
    job = current(store, sid)
    if job.get("id") != job_id or job_id in _tasks or job["phase"] == "running":
        raise Refused("busy")
    if not store.handoffs.update(sid, job, release=True):
        raise Refused("changed")
