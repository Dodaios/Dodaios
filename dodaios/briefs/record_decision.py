"""Save an explicit, attributable choice from the lead conversation without dispatch."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from dataclasses import asdict
from pathlib import Path
from typing import Any

from dodaios.core.chat_turn import ChatTurn, current_chat_turn
from dodaios.core.protocols import ToolResult

from . import decisions

log = logging.getLogger(__name__)


def _source(service: Any, turn: ChatTurn) -> tuple[str, str]:
    from dodaios.agent_chat.lead import is_lead

    store, sid = service.store, turn.session_id
    boundary = store.latest_turn_event(sid) or {}
    if (
        not is_lead(service, sid)
        or boundary.get("kind") != "turn_started"
        or boundary["payload"].get("turn_id") != turn.turn_id
    ):
        raise ValueError("Only the current lead conversation can save a project decision.")
    before = store.list_events(sid, through_seq=int(boundary["seq"]) - 1, tail=8)
    for event in reversed(before):
        if event["kind"] == "user_message":
            payload = event["payload"]
            words = str(payload.get("typed") or payload.get("text") or "").strip()
            if payload.get("author") or payload.get("origin") or words != turn.user_text.strip():
                break
            return f"ev:{sid}:{event['seq']}", words
        if event["kind"] in {"turn_started", "turn_finished", "agent_message"}:
            break
    raise ValueError("The original message could not be confirmed.")


def _folder(options: dict[str, Any], words: str) -> Path:
    from dodaios.agentic_ide import library

    name = str(options.get("folder") or "").strip()
    folder = Path(name).expanduser()
    if not folder.is_absolute() or ".." in folder.parts or (
        name not in words
        and not any(Path(p.path) == folder and not p.scratch for p in library.list_projects())
    ):
        raise ValueError("Use the full path of a named or registered local project.")
    return folder


def _record(options: dict[str, Any], turn: ChatTurn) -> dict[str, Any]:
    from dodaios.core.redact import redact_secrets
    from dodaios.mcp.agents.context import chat_service

    data = options.get("project_decision")
    if not isinstance(data, dict):
        raise ValueError("Give a project rule and the reason for it.")
    source, words = _source(chat_service(), turn)
    folder = _folder(options, words)
    rule, reason = str(data.get("rule") or "").strip(), str(data.get("reason") or "").strip()
    if not rule or not reason or rule not in words or reason not in words:
        raise ValueError("Quote both the rule and its reason from the person's current message.")
    if redact_secrets(rule) != rule or redact_secrets(reason) != reason:
        raise ValueError("A project decision cannot contain credentials.")
    previous = str(data.get("supersedes") or "")
    if previous and previous not in words:
        raise ValueError("The person must name the decision id to supersede.")
    for item in decisions.entries(folder):
        if item.source_ev == source and item.rule == rule and item.reason == reason:
            return asdict(item)
    return asdict(decisions.record(
        folder, rule=rule, reason=reason, paths=data.get("paths", ()),
        source_ev=source, supersedes=previous,
    ))


async def save(target: str, options: dict[str, Any]) -> ToolResult:
    from dodaios.mcp.agents.context import EcosystemUnavailable

    turn = current_chat_turn.get()
    try:
        if turn is None or not turn.persons_message:
            raise ValueError("A project decision needs a direct message from the person.")
        saved = await asyncio.to_thread(_record, options, turn)
    except ValueError as exc:
        log.info("Project decision refused (%s)", exc)
        reason = str(exc)
    except (OSError, sqlite3.Error, EcosystemUnavailable):
        log.warning("Could not save a project decision", exc_info=True)
        reason = "The project decision could not be stored. No work was started."
    else:
        return ToolResult(True, {
            "target": target, "state": "recorded", "job_id": None,
            "nothing_sent": True, "decision": saved,
        })
    return ToolResult(False, {"target": target, "state": "refused", "job_id": None}, reason)
