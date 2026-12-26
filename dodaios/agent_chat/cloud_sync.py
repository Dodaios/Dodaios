"""Mirror external provider turns into the open chat's durable event stream."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import uuid
from typing import Any

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli.cloud_history import Event, RemotePrompt, read_prompts

log = logging.getLogger(__name__)
_POLL_SECONDS = 10


def missing_events(
    session: Any, runner: str, prompts: list[RemotePrompt], history: list[Event]
) -> list[Event]:
    """Match original submissions in order. Imported turns retain the provider identity."""
    known = set()
    local = []
    for event in history:
        payload = event["payload"]
        if payload.get("cloud_event"):
            known.add(payload["cloud_event"])
        elif event["kind"] == "user_message":
            local.append(str(payload.get("text") or "").strip())

    events = []
    for prompt in prompts:
        if not prompt.text:
            continue
        identity = f"{session.session_id}/{session.vendor_session}/{prompt.key}"
        tid = uuid.uuid5(uuid.NAMESPACE_URL, identity).hex
        if (
            f"{tid}/user_message/0" not in known
            and local
            and local[0]
            and (local[0] == prompt.text or (len(local[0]) >= 12 and local[0] in prompt.text))
        ):
            local.pop(0)
            continue
        blocks = [
            make_event("user_message", {"text": prompt.text}),
            make_event(
                "turn_started",
                {
                    "runner": runner,
                    "provider": session.provider,
                    "model": session.model,
                    "effort": session.effort,
                },
            ),
            *prompt.events,
        ]
        if prompt.status:
            blocks.append(make_event("turn_finished", {"status": prompt.status}))
        counts: dict[str, int] = {}
        for block in blocks:
            kind = block["kind"]
            index = counts.get(kind, 0)
            counts[kind] = index + 1
            key = f"{tid}/{kind}/{index}"
            if key not in known:
                known.add(key)
                events.append(
                    make_event(kind, {**block["payload"], "turn_id": tid, "cloud_event": key})
                )
    return events


def _identity(session: Any) -> tuple[Any, ...]:
    return (
        session.vendor_session,
        session.account_id,
        session.computer_id,
        session.provider,
        session.runtime,
        session.cleared_seq,
    )


async def sync_once(service: Any, session: Any, runner: str, cursor: int) -> int:
    from dodaios.agent_chat.runner_cli.base import ACCOUNT_OVERRIDE
    from dodaios.agent_chat.service import _redact_credentials

    sid = session.session_id
    before = await asyncio.to_thread(service.store.last_seq, sid)
    token = ACCOUNT_OVERRIDE.set(session.account_id or "")
    try:
        prompts, latest = await read_prompts(runner, session.vendor_session, cursor)
    finally:
        ACCOUNT_OVERRIDE.reset(token)
    if not prompts:
        return latest

    def collect() -> list[Event]:
        return missing_events(session, runner, prompts, service.store.list_events(sid))

    events = await asyncio.to_thread(collect)
    owner = await service._event_vault_owner(sid)
    if owner:
        events = [await _redact_credentials(sid, event, owner) for event in events]
    # Historical receipts must not execute media imports, approvals or local completion hooks.
    async with service._publish_lock(sid):
        current = await asyncio.to_thread(service.store.get_session, sid)
        if (
            current is None
            or await asyncio.to_thread(service.store.last_seq, sid) != before
            or _identity(current) != _identity(session)
            or service.is_running(sid)
            or sid in service._preparing
        ):
            return 0
        for event in events:
            stored = await asyncio.to_thread(service.store.append_event, sid, event)
            service._deliver_event(sid, stored)
    return latest


async def _watch(service: Any, sid: str, wake: asyncio.Event) -> None:
    from dodaios.agent_chat.remote_turn_resume import is_recoverable_cloud_session
    from dodaios.agent_chat.runner_cli.cloud import is_cloud_target
    from dodaios.agent_chat.service import session_runner

    cursor = 0
    previous = None
    while True:
        wake.clear()
        try:
            session = await asyncio.to_thread(service.store.get_session, sid)
            if not session or not is_cloud_target(session.computer_id):
                return
            runner = session_runner(session)
            if _identity(session) != previous:
                previous = _identity(session)
                cursor = 0
            if session.vendor_session and not is_recoverable_cloud_session(session, runner):
                return
            if (
                session.vendor_session
                and not service.is_running(sid)
                and sid not in service._preparing
            ):
                cursor = await sync_once(service, session, runner, cursor)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, ImportError, sqlite3.Error):
            log.debug("Cloud transcript read failed for %s", sid, exc_info=True)
        if not service._subscribers.get(sid):
            return
        try:
            await asyncio.wait_for(wake.wait(), _POLL_SECONDS)
        except TimeoutError:
            log.debug("Cloud transcript poll interval elapsed for %s", sid)
            if not service._subscribers.get(sid):
                return


def watch_open_chat(service: Any, sid: str, force: bool) -> None:
    if not force and not service._subscribers.get(sid):
        return
    watches = service.__dict__.setdefault("_cloud_watches", {})
    existing = watches.get(sid)
    if existing and not existing[0].done():
        if force:
            existing[1].set()
        return
    wake = asyncio.Event()
    task = asyncio.create_task(_watch(service, sid, wake), name=f"cloud-history-{sid[:8]}")
    watches[sid] = (task, wake)
    service._remote_reattach_tasks.add(task)

    def done(finished: asyncio.Task[None]) -> None:
        service._remote_reattach_tasks.discard(finished)
        if watches.get(sid) == (finished, wake):
            watches.pop(sid)

    task.add_done_callback(done)
