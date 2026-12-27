"""Disk-backed sub-agent transcript readers for Antigravity, OpenCode and Grok Build.

Each reader returns :class:`~dodaios.agent_chat.subagent_transcripts.DiscoveredSubagent`
entries whose ``events`` speak the single agent-chat vocabulary
(``dodaios/agent_chat/events.py``), so the thread folds every CLI's sub-agents
through the same reducer and UI.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.subagent_events import (
    extract_spawn_entries,
    extract_spawn_meta,
    is_spawn_tool,
    parse_launch_receipts,
    parse_swarm_action,
)

if TYPE_CHECKING:
    from dodaios.agent_chat.subagent_transcripts import DiscoveredSubagent

log = logging.getLogger(__name__)

_SAFE_ID: Final = re.compile(r"^[0-9A-Za-z_.-]{4,128}$")
_MAX_DEPTH: Final = 4
_MAX_OUTPUT: Final = 8000
_AGY_MSG_RE: Final = re.compile(
    r"\[Message\][^\n]*?\bsender=([0-9A-Za-z_.-]+)[^\n]*?\bcontent=(.*)",
    re.DOTALL,
)


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _iso_ms(value: Any) -> int:
    if isinstance(value, int | float):
        return int(value * 1000) if 0 < value < 1e11 else int(max(0, value))
    if not isinstance(value, str) or not value:
        return 0
    text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:  # an unparsable timestamp sorts as the oldest
        return 0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return int(parsed.timestamp() * 1000)


def _stamp_event(event: dict[str, Any], stamp: int) -> dict[str, Any]:
    if stamp:
        event["ts_ms"] = stamp
    return event


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:  # a torn or partial JSONL line is skipped
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
    except OSError as exc:
        log.debug("transcript unreadable %s: %s", path.name, exc)
    return rows


def _read_json_dict(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        log.debug("sub-agent metadata unreadable %s: %s", path.name, exc)
        return {}
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------- Antigravity


def agy_roots(account_id: str | None = None) -> list[Path]:
    """Every Antigravity CLI data root (``<gemini-home>/antigravity-cli``) to search."""
    candidates: list[Path] = []
    try:
        from dodaios import agent_accounts

        if account_id:
            candidates.append(agent_accounts.config_dir_for("antigravity", account_id))
        candidates.extend(
            agent_accounts.config_dir_for("antigravity", acct.id)
            for acct in agent_accounts.list_accounts("antigravity")
        )
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        log.debug("antigravity account homes unavailable: %s", type(exc).__name__)
    raw = os.environ.get("GEMINI_HOME", "").strip()
    base = Path(raw).expanduser() if raw else Path.home() / ".gemini"
    candidates.append(base / "antigravity-cli")
    roots: list[Path] = []
    for cand in candidates:
        for probe in (cand, cand / "antigravity-cli", cand / ".gemini" / "antigravity-cli"):
            if (probe / "brain").is_dir() and probe not in roots:
                roots.append(probe)
    return roots


def _agy_transcript_path(roots: list[Path], conv_id: str) -> Path | None:
    if not _SAFE_ID.match(conv_id or ""):
        return None
    for root in roots:
        path = root / "brain" / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
        if path.is_file():
            return path
    return None


def _agy_unwrap_arg(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if stripped and stripped[0] in ('"', "{", "["):
        try:
            return json.loads(stripped)
        except ValueError:  # a plain string starting with a quote or brace stays verbatim
            return value
    return value


def _agy_unwrap_args(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    return {str(k): _agy_unwrap_arg(v) for k, v in raw.items()}


def _agy_call_id(row: dict[str, Any]) -> str:
    return str(row.get("tool_call_id") or row.get("toolCallId") or row.get("call_id") or "")


def _agy_launch(
    call: dict[str, Any], stamp: int, swarm_title: str
) -> tuple[str, list[dict[str, Any]] | None, str]:
    call_id = _agy_call_id(call) or str(call.get("id") or "")
    name = str(call.get("name") or "")
    if not is_spawn_tool(name):
        return call_id, None, swarm_title
    args = _agy_unwrap_args(call.get("args"))
    action, lowered = parse_swarm_action(name, args)
    if action == "title":
        chosen = str(lowered.get("title") or "").strip()
        return call_id, None, chosen or swarm_title
    entries = extract_spawn_entries(name, args, swarm_title=swarm_title)
    if not entries:
        return call_id, None, swarm_title
    for entry in entries:
        entry["started_ms"] = stamp
    return call_id, entries, swarm_title


def _agy_receipt(
    row: dict[str, Any],
    pending: list[tuple[str, list[dict[str, Any]] | None]],
) -> list[tuple[str, dict[str, Any]]]:
    # Only an actual spawn can authorize a child. In particular a command
    # printing a receipt must not attach an unrelated conversation. Older
    # unnumbered logs pair one response with each tool in emission order.
    if not pending:
        return []
    key = _agy_call_id(row)
    index = next((i for i, (cid, _) in enumerate(pending) if cid == key), None) if key else 0
    if index is None:
        return []
    _, entries = pending.pop(index)
    if not entries:
        return []
    valid, children = parse_launch_receipts(str(row.get("content") or ""))
    if not valid:
        return []
    paired: list[tuple[str, dict[str, Any]]] = []
    for pos, child in enumerate(children):
        if not _SAFE_ID.fullmatch(child):
            continue
        meta = dict(entries[pos] if pos < len(entries) else entries[-1])
        paired.append((child, meta))
    return paired


def _agy_parent_spawns(
    rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, tuple[int, str]]]:
    """Read spawned sub-agents and their reply messages from a parent agy transcript."""
    pending: list[tuple[str, list[dict[str, Any]] | None]] = []
    spawns: list[dict[str, Any]] = []
    seen_children: set[str] = set()
    replies: dict[str, tuple[int, str]] = {}
    swarm_title = ""
    for obj in rows:
        kind = str(obj.get("type") or "")
        stamp = _iso_ms(obj.get("created_at"))
        if kind == "PLANNER_RESPONSE":
            for call in obj.get("tool_calls") or ():
                if isinstance(call, dict):
                    cid, entries, swarm_title = _agy_launch(call, stamp, swarm_title)
                    pending.append((cid, entries))
        elif kind == "GENERIC":
            for child_id, meta in _agy_receipt(obj, pending):
                if child_id not in seen_children:
                    seen_children.add(child_id)
                    meta["thread_id"] = child_id
                    meta["started_ms"] = meta.get("started_ms") or stamp
                    spawns.append(meta)
        elif kind == "SYSTEM_MESSAGE":
            match = _AGY_MSG_RE.search(str(obj.get("content") or ""))
            if match:
                sender = match.group(1).strip()
                body = match.group(2).replace("</SYSTEM_MESSAGE>", "").strip()
                replies[sender] = (stamp, body)
    return spawns, replies


def _agy_planner_events(
    row: dict[str, Any], idx: Any, stamp: int, pending_calls: list[str]
) -> tuple[list[dict[str, Any]], str, str]:
    """Fold one agy ``PLANNER_RESPONSE`` row -> ``(events, model, assistant_text)``."""
    events: list[dict[str, Any]] = []
    model = row["model"] if isinstance(row.get("model"), str) else ""
    thinking = str(row.get("thinking") or "").strip()
    if thinking:
        events.append(
            _stamp_event(
                make_event(
                    "reasoning",
                    {"message_id": f"agy-think-{idx}", "text": thinking, "duration_ms": None},
                ),
                stamp,
            )
        )
    text = str(row.get("content") or "").strip()
    if text:
        events.append(
            _stamp_event(
                make_event("assistant_text", {"message_id": f"agy-msg-{idx}", "text": text}),
                stamp,
            )
        )
    for pos, call in enumerate(row.get("tool_calls") or ()):
        if not isinstance(call, dict):
            continue
        call_id = f"agy-call-{idx}-{pos}"
        pending_calls.append(call_id)
        events.append(
            _stamp_event(
                make_event(
                    "tool_call",
                    {
                        "call_id": call_id,
                        "name": str(call.get("name") or "tool"),
                        "input": _agy_unwrap_args(call.get("args")),
                    },
                ),
                stamp,
            )
        )
    return events, model, text


def _agy_initial_prompt(kind: str, row: dict[str, Any]) -> str:
    if kind != "USER_INPUT":
        return ""
    content = row.get("content")
    return content.strip() if isinstance(content, str) else ""


def _agy_child_events(
    rows: list[dict[str, Any]],
    *,
    include_events: bool = True,
) -> tuple[list[dict[str, Any]], str, str, int, int, str, str]:
    """Fold a child agy transcript into events and ``(model, text, start, end, status, prompt)``."""
    events: list[dict[str, Any]] = []
    pending_calls: list[str] = []
    model = ""
    last_text = ""
    prompt = ""
    started_ms = 0
    updated_ms = 0
    last_step: dict[str, Any] = {}
    for row in rows:
        idx = row.get("step_index")
        kind = str(row.get("type") or "")
        stamp = _iso_ms(row.get("created_at"))
        if stamp:
            started_ms = stamp if not started_ms else min(started_ms, stamp)
            updated_ms = max(updated_ms, stamp)
        if idx == 0 and kind in {"SYSTEM_MESSAGE", "USER_INPUT"}:
            prompt = prompt or _agy_initial_prompt(kind, row)
            continue
        last_step = row
        if not include_events:
            if kind == "PLANNER_RESPONSE":
                model = str(row.get("model") or model)
                last_text = str(row.get("content") or "").strip() or last_text
            continue
        if kind == "PLANNER_RESPONSE":
            evs, row_model, row_text = _agy_planner_events(row, idx, stamp, pending_calls)
            events.extend(evs)
            model = row_model or model
            last_text = row_text or last_text
        elif kind == "GENERIC":
            call_id = pending_calls.pop(0) if pending_calls else f"agy-step-{idx}"
            raw_status = str(row.get("status") or "").upper()
            events.append(
                _stamp_event(
                    make_event(
                        "tool_result",
                        {
                            "call_id": call_id,
                            "output": str(row.get("content") or "")[:_MAX_OUTPUT],
                            "is_error": raw_status == "ERROR",
                            "duration_ms": None,
                        },
                    ),
                    stamp,
                )
            )
    return events, model, last_text, started_ms, updated_ms, _agy_step_status(last_step), prompt


def _agy_step_status(last_step: dict[str, Any]) -> str:
    if not last_step:
        return "running"
    raw = str(last_step.get("status") or "").upper()
    if raw == "ERROR":
        return "failed"
    if raw in {"CANCELED", "CANCELLED"}:
        return "stopped"
    if (
        str(last_step.get("type") or "") == "PLANNER_RESPONSE"
        and raw == "DONE"
        and not last_step.get("tool_calls")
    ):
        return "done"
    return "running"


@lru_cache(maxsize=128)
def _agy_index(
    path: Path,
    version: tuple[int, int, int, int],
) -> tuple[list[dict[str, Any]], dict[str, tuple[int, str]], tuple[str, str, int, int, str, str]]:
    """One bounded metadata entry per snapshot. Never retain raw history or tool results."""
    rows = _read_jsonl(path)
    spawns, replies = _agy_parent_spawns(rows)
    _, model, last_text, started, updated, status, prompt = _agy_child_events(
        rows, include_events=False
    )
    return spawns, replies, (model, last_text, started, updated, status, prompt)


def _agy_snapshot(
    path: Path | None,
) -> tuple[list[dict[str, Any]], dict[str, tuple[int, str]], tuple[str, str, int, int, str, str]]:
    if path:
        try:
            stat = path.stat()
        except OSError as exc:
            log.debug("Session snapshot unavailable: %s", type(exc).__name__)
        else:
            return _agy_index(path, (stat.st_ino, stat.st_ctime_ns, stat.st_size, stat.st_mtime_ns))
    return [], {}, ("", "", 0, 0, "running", "")


_SWARM_HINT_STATUS: Final[dict[str, str]] = {
    "killed": "stopped",
    "stopped": "stopped",
    "cancelled": "stopped",
    "canceled": "stopped",
    "done": "done",
    "completed": "done",
    "waiting": "done",
    "errored": "failed",
    "failed": "failed",
    "error": "failed",
}


def _agy_swarm_member(item: Any, title: str) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    cid = str(item.get("conversationId") or item.get("conversation_id") or "").strip()
    if not _SAFE_ID.fullmatch(cid):
        return None
    name = str(item.get("name") or item.get("role") or cid[:12]).strip()
    prompt = str(item.get("brief") or item.get("prompt") or "").strip()
    stamp = _iso_ms(item.get("created_at") or item.get("started_at"))
    return {
        "thread_id": cid,
        "description": name,
        "agent_type": "swarm",
        "prompt": prompt,
        "model": str(item.get("model") or "").strip(),
        "group": title,
        "started_ms": stamp,
        "status_hint": str(item.get("state") or item.get("status") or "").strip(),
    }


def _agy_swarm_file_spawns(roots: list[Path], parent_id: str) -> list[dict[str, Any]]:
    """Read optional ``swarm.json`` / ``members.json`` rosters inside ``brain/<parent_id>/``."""
    out: list[dict[str, Any]] = []
    for root in roots:
        brain = root / "brain" / parent_id
        for rel in ("swarm.json", "members.json", "swarm/members.json", "swarm/swarm.json"):
            candidate = brain / rel
            if not candidate.is_file():
                continue
            data = _read_json_dict(candidate)
            title = str(data.get("title") or data.get("name") or "Swarm").strip()
            members = data.get("members") or data.get("workers")
            if not isinstance(members, list):
                continue
            for item in members:
                parsed = _agy_swarm_member(item, title)
                if parsed is not None:
                    out.append(parsed)
    return out


def _agy_child(
    child_path: Path | None,
    parent_id: str,
    child_id: str,
    info: dict[str, Any],
    reply: tuple[int, str] | None,
    *,
    include_events: bool,
) -> DiscoveredSubagent:
    from dodaios.agent_chat.subagent_transcripts import DiscoveredSubagent

    if include_events and child_path:
        events, model, last_text, started_ms, updated_ms, status, child_prompt = _agy_child_events(
            _read_jsonl(child_path)
        )
    else:
        _, _, (model, last_text, started_ms, updated_ms, status, child_prompt) = _agy_snapshot(
            child_path
        )
        events = []
    summary = last_text
    if reply is not None and reply[0] >= updated_ms:
        status = "done"
        updated_ms = reply[0]
        summary = reply[1] or last_text
    elif not child_path:
        status = _SWARM_HINT_STATUS.get(str(info.get("status_hint") or "").lower(), status)
    fallback_ts = int(info.get("started_ms") or 0)
    return DiscoveredSubagent(
        thread_id=child_id,
        parent_thread_id=parent_id,
        nickname=str(info.get("description") or ""),
        role=str(info.get("agent_type") or ""),
        prompt=str(info.get("prompt") or "") or child_prompt,
        model=model or str(info.get("model") or ""),
        runner="agy-cli",
        started_ms=started_ms or fallback_ts,
        updated_ms=updated_ms or fallback_ts,
        status=status,
        summary=summary,
        events=events,
        group=str(info.get("group") or ""),
    )


def agy_subagents(
    parent_conversation_id: str,
    *,
    roots: list[Path] | None = None,
    include_events: bool = True,
    thread_id: str | None = None,
) -> list[DiscoveredSubagent]:
    """Every Antigravity sub-agent spawned under the conversation, nested included."""
    if not _SAFE_ID.match(parent_conversation_id or ""):
        return []
    search_roots = roots if roots is not None else agy_roots()
    out: list[DiscoveredSubagent] = []
    visited: set[str] = {parent_conversation_id}

    def walk(parent_id: str, parent_path: Path | None, depth: int) -> None:
        if depth > _MAX_DEPTH:
            return
        spawns, replies, _ = _agy_snapshot(parent_path)
        spawns = [*spawns, *_agy_swarm_file_spawns(search_roots, parent_id)]
        if not spawns:
            return
        if thread_id:
            spawns = sorted(spawns, key=lambda row: row.get("thread_id") != thread_id)
        for info in spawns:
            child_id = str(info.get("thread_id") or "")
            if not child_id or child_id in visited:
                continue
            visited.add(child_id)
            child_path = _agy_transcript_path(search_roots, child_id)
            if thread_id and child_id != thread_id:
                walk(child_id, child_path, depth + 1)
                if out:
                    return
                continue
            out.append(
                _agy_child(
                    child_path,
                    parent_id,
                    child_id,
                    info,
                    replies.get(child_id),
                    include_events=include_events,
                )
            )
            if thread_id:
                return
            walk(child_id, child_path, depth + 1)

    walk(parent_conversation_id, _agy_transcript_path(search_roots, parent_conversation_id), 0)
    return out


# ------------------------------------------------------------------ OpenCode


def opencode_db_path(home: Path | None = None) -> Path | None:
    """Newest ``opencode*.db`` under XDG data dir (same convention as OpenCode)."""
    if home is not None:
        root = Path(home).expanduser()
    else:
        raw = os.environ.get("XDG_DATA_HOME", "").strip()
        root = (Path(raw).expanduser() if raw else Path.home() / ".local" / "share") / "opencode"
    try:
        candidates = [p for p in root.glob("opencode*.db") if p.is_file()]
    except OSError as exc:
        log.debug("opencode data dir unreadable: %s", exc)
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime) if candidates else None


def _opencode_tool_part(
    part_id: str, stamp: int, data: dict[str, Any]
) -> tuple[list[dict[str, Any]], bool]:
    call_id = str(data.get("callID") or part_id)
    name = str(data.get("tool") or "tool")
    state = _as_dict(data.get("state"))
    args = _as_dict(state.get("input"))
    status = str(state.get("status") or "")
    events = [
        _stamp_event(
            make_event("tool_call", {"call_id": call_id, "name": name, "input": args}), stamp
        )
    ]
    if status in {"completed", "error"}:
        out_text = str(state.get("output") or state.get("error") or "")[:_MAX_OUTPUT]
        events.append(
            _stamp_event(
                make_event(
                    "tool_result",
                    {
                        "call_id": call_id,
                        "output": out_text,
                        "is_error": status == "error",
                        "duration_ms": None,
                    },
                ),
                stamp,
            )
        )
        return events, False
    return events, status in {"pending", "running"}


def _opencode_part_events(
    part_id: str,
    msg_role: str,
    stamp: int,
    data: dict[str, Any],
) -> tuple[list[dict[str, Any]], str, bool]:
    """Translate one OpenCode ``part`` row -> ``(events, text_if_any, is_running)``."""
    kind = str(data.get("type") or "")
    if msg_role == "user":
        return [], str(data.get("text") or "") if kind == "text" else "", False
    if kind == "tool":
        evs, running = _opencode_tool_part(part_id, stamp, data)
        return evs, "", running
    text = str(data.get("text") or "").strip()
    if not text:
        return [], "", False
    if kind == "reasoning":
        ev = _stamp_event(
            make_event("reasoning", {"message_id": part_id, "text": text, "duration_ms": None}),
            stamp,
        )
        return [ev], "", False
    if kind == "text":
        ev = _stamp_event(
            make_event("assistant_text", {"message_id": part_id, "text": text}), stamp
        )
        return [ev], text, False
    return [], "", False


def _parse_opencode_model(raw: Any) -> str:
    if isinstance(raw, dict):
        return str(raw.get("modelID") or raw.get("id") or "").strip()
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if text.startswith("{") and text.endswith("}"):
        try:
            obj = json.loads(text)
        except ValueError:  # non-JSON model name stays verbatim
            return text
        if isinstance(obj, dict):
            return str(obj.get("modelID") or obj.get("id") or "").strip()
    return text


def _opencode_msg_tokens(mdata: dict[str, Any]) -> int:
    tok = mdata.get("tokens")
    if not isinstance(tok, dict):
        return 0
    total = tok.get("total")
    if isinstance(total, int | float) and not isinstance(total, bool) and total > 0:
        return int(total)
    raw_cache = tok.get("cache")
    cache: dict[str, Any] = raw_cache if isinstance(raw_cache, dict) else {}
    values: tuple[Any, ...] = (
        tok.get("input"),
        tok.get("output"),
        tok.get("reasoning"),
        cache.get("read"),
        cache.get("write"),
    )
    return sum(int(v) for v in values if isinstance(v, int | float) and not isinstance(v, bool))


def _opencode_message_meta(
    con: sqlite3.Connection, sid: Any, init_role: str, init_model: str
) -> tuple[dict[str, str], str, str, dict[str, Any], int]:
    msg_roles: dict[str, str] = {}
    role = init_role
    model = init_model
    last_assistant: dict[str, Any] = {}
    tokens = 0
    for mid, _mcreated, raw in con.execute(
        "SELECT id, time_created, data FROM message WHERE session_id = ? ORDER BY time_created ASC",
        (sid,),
    ):
        try:
            mdata = json.loads(raw) if isinstance(raw, str) else {}
        except ValueError:  # malformed message JSON is skipped
            continue
        if not isinstance(mdata, dict):
            continue
        mrole = str(mdata.get("role") or "")
        msg_roles[str(mid)] = mrole
        if not role and isinstance(mdata.get("agent"), str):
            role = mdata["agent"]
        if not model:
            model = _parse_opencode_model(mdata.get("model"))
        if mrole == "assistant":
            last_assistant = mdata
            tokens += _opencode_msg_tokens(mdata)
    return msg_roles, role, model, last_assistant, tokens


def _opencode_parts(
    con: sqlite3.Connection,
    sid: str,
    include_events: bool,
) -> sqlite3.Cursor:
    if not include_events:
        # Keep binary attachments and command output out of the result set.
        # Rows being written can be malformed, as on the detail path.
        try:
            return con.execute(
                "SELECT id, message_id, time_created, CASE WHEN json_valid(data) THEN "
                "json_object('type', json_extract(data, '$.type'), "
                "'text', CASE WHEN json_extract(data, '$.type') = 'text' "
                "THEN json_extract(data, '$.text') END, "
                "'state', json_object('status', json_extract(data, '$.state.status'))) END "
                "FROM part WHERE session_id = ? ORDER BY time_created ASC",
                (sid,),
            )
        except sqlite3.OperationalError as exc:
            if "no such function" not in str(exc):
                raise
            log.debug("SQLite JSON functions unavailable, using the ordinary part reader")
    return con.execute(
        "SELECT id, message_id, time_created, data FROM part "
        "WHERE session_id = ? ORDER BY time_created ASC",
        (sid,),
    )


def _read_opencode_child(
    con: sqlite3.Connection, row: tuple[Any, ...], *, include_events: bool
) -> DiscoveredSubagent:
    from dodaios.agent_chat.subagent_transcripts import DiscoveredSubagent

    sid, parent_id, title, created, updated, agent_col, model_col = row
    msg_roles, role, model, last_assistant, tokens = _opencode_message_meta(
        con, sid, str(agent_col or ""), _parse_opencode_model(model_col)
    )
    events: list[dict[str, Any]] = []
    prompt = ""
    last_text = ""
    has_running = False
    tool_uses = 0
    for pid, mid, pcreated, raw in _opencode_parts(con, sid, include_events):
        try:
            pdata = json.loads(raw) if isinstance(raw, str) else {}
        except ValueError:  # malformed part JSON is skipped
            continue
        if not isinstance(pdata, dict):
            continue
        mrole = msg_roles.get(str(mid), "assistant")
        if mrole == "user":
            if not prompt and pdata.get("type") == "text":
                prompt = str(pdata.get("text") or "").strip()
            continue
        if pdata.get("type") == "tool":
            tool_uses += 1
        if not include_events:
            if pdata.get("type") == "text":
                last_text = str(pdata.get("text") or "").strip() or last_text
            if pdata.get("type") == "tool":
                state = _as_dict(pdata.get("state"))
                has_running |= state.get("status") in ("pending", "running")
            continue
        evs, txt, running = _opencode_part_events(str(pid), mrole, _iso_ms(pcreated), pdata)
        if txt:
            last_text = txt
        has_running = has_running or running
        events.extend(evs)
    started_ms = _iso_ms(created)
    updated_ms = _iso_ms(updated)
    return DiscoveredSubagent(
        thread_id=str(sid),
        parent_thread_id=str(parent_id),
        nickname=str(title or ""),
        role=role,
        prompt=prompt,
        model=model,
        runner="opencode-cli",
        started_ms=started_ms,
        updated_ms=updated_ms,
        status=_opencode_status(has_running, last_assistant),
        summary=last_text,
        events=events,
        tokens=tokens,
        tool_uses=tool_uses,
        duration_ms=max(0, updated_ms - started_ms) if updated_ms > started_ms else 0,
    )


def _opencode_status(has_running: bool, last_assistant: dict[str, Any]) -> str:
    if has_running or not last_assistant:
        return "running"
    if last_assistant.get("error"):
        return "failed"
    time_info = last_assistant.get("time")
    if (isinstance(time_info, dict) and time_info.get("completed")) or last_assistant.get("finish"):
        return "done"
    return "running"


def opencode_subagents(
    parent_session_id: str,
    *,
    db_path: Path | None = None,
    include_events: bool = True,
    thread_id: str | None = None,
) -> list[DiscoveredSubagent]:
    """Every OpenCode sub-agent session under ``parent_session_id``, nested included."""
    if not _SAFE_ID.match(parent_session_id or ""):
        return []
    db = db_path if db_path is not None else opencode_db_path()
    if db is None or not db.is_file():
        return []
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=1.0)
    except sqlite3.Error as exc:
        log.debug("opencode db unreadable: %s", exc)
        return []
    out: list[DiscoveredSubagent] = []
    visited: set[str] = {parent_session_id}

    def walk(parent_id: str, depth: int) -> None:
        if depth > _MAX_DEPTH:
            return
        try:
            rows = list(
                con.execute(
                    "SELECT id, parent_id, title, time_created, time_updated, agent, model "
                    "FROM session WHERE parent_id = ? ORDER BY time_created ASC",
                    (parent_id,),
                )
            )
        except sqlite3.Error as exc:
            log.debug("opencode session query failed: %s", exc)
            return
        for row in rows:
            cid = str(row[0] or "")
            if not cid or cid in visited:
                continue
            visited.add(cid)
            if not thread_id or cid == thread_id:
                out.append(_read_opencode_child(con, row, include_events=include_events))
            if not thread_id or not out:
                walk(cid, depth + 1)
            if thread_id and out:
                return

    try:
        walk(parent_session_id, 0)
    finally:
        con.close()
    return out


# ---------------------------------------------------------------- Grok Build


def grok_homes(account_id: str | None = None) -> list[Path]:
    """Every ``GROK_HOME`` a thread's sub-agents may live in."""
    homes: list[Path] = []
    try:
        from dodaios import agent_accounts

        if account_id:
            homes.append(agent_accounts.config_dir_for("grok-build", account_id))
        homes.extend(
            agent_accounts.config_dir_for("grok-build", acct.id)
            for acct in agent_accounts.list_accounts("grok-build")
        )
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        log.debug("grok account homes unavailable: %s", type(exc).__name__)
    raw = os.environ.get("GROK_HOME", "").strip()
    if raw:
        homes.append(Path(raw).expanduser())
    homes.append(Path.home() / ".grok")
    unique: list[Path] = []
    for home in homes:
        if home not in unique:
            unique.append(home)
    return unique


def _grok_call_args(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
        except ValueError:  # plain-text tool input is kept as text
            return {"input": raw_args}
        return parsed if isinstance(parsed, dict) else {"input": parsed}
    return {}


def _grok_assistant_events(row: dict[str, Any], index: int) -> tuple[list[dict[str, Any]], str]:
    events: list[dict[str, Any]] = []
    content = row.get("content")
    if isinstance(content, list):
        text = "\n".join(
            str(b.get("text") or "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        )
    else:
        text = content if isinstance(content, str) else ""
    cleaned = text.strip()
    if cleaned:
        events.append(
            make_event("assistant_text", {"message_id": f"grok-{index}", "text": cleaned})
        )
    for pos, call in enumerate(row.get("tool_calls") or ()):
        if not isinstance(call, dict):
            continue
        fn_raw = call.get("function")
        fn: dict[str, Any] = fn_raw if isinstance(fn_raw, dict) else call
        call_id = str(call.get("id") or f"grok-call-{index}-{pos}")
        args = _grok_call_args(fn.get("arguments") or fn.get("input"))
        events.append(
            make_event(
                "tool_call",
                {"call_id": call_id, "name": str(fn.get("name") or "tool"), "input": args},
            )
        )
    return events, cleaned


def _grok_history_events(
    path: Path,
    started_ms: int,
) -> tuple[list[dict[str, Any]], str]:
    """Fold a Grok sub-agent's ``chat_history.jsonl`` into agent-chat events."""
    events: list[dict[str, Any]] = []
    last_text = ""
    for index, row in enumerate(_read_jsonl(path)):
        # Reads of the same recording must produce the same event times.
        stamp = _iso_ms(row.get("timestamp") or row.get("created_at")) or started_ms
        rtype = str(row.get("type") or row.get("role") or "")
        if rtype == "assistant":
            evs, text = _grok_assistant_events(row, index)
            events.extend(_stamp_event(event, stamp) for event in evs)
            last_text = text or last_text
        elif rtype == "tool":
            call_id = str(row.get("tool_call_id") or row.get("call_id") or "")
            if not call_id:
                continue
            raw_out = row.get("content")
            out_text = (
                raw_out if isinstance(raw_out, str) else json.dumps(raw_out, ensure_ascii=False)
            )
            events.append(
                make_event(
                    "tool_result",
                    {
                        "call_id": call_id,
                        "output": out_text[:_MAX_OUTPUT],
                        "is_error": bool(row.get("is_error")),
                        "duration_ms": None,
                    },
                )
            )
            _stamp_event(events[-1], stamp)
    return events, last_text


def _find_grok_session_dir(homes: list[Path], session_id: str) -> Path | None:
    if not _SAFE_ID.match(session_id or ""):
        return None
    for home in homes:
        root = home / "sessions"
        if not root.is_dir():
            continue
        found = next((p for p in root.glob(f"*/{session_id}") if p.is_dir()), None)
        if found is not None:
            return found
    return None


def _read_grok_subagent(
    entry: Path,
    parent_dir: Path,
    parent_id: str,
    child_id: str,
    meta: dict[str, Any],
    *,
    include_events: bool,
) -> DiscoveredSubagent:
    from dodaios.agent_chat.subagent_transcripts import DiscoveredSubagent

    output_file = entry / "output.json"
    output_data = _read_json_dict(output_file) if output_file.is_file() else {}
    child_dir = parent_dir.parent / child_id
    summary_data = _read_json_dict(child_dir / "summary.json") if child_dir.is_dir() else {}
    started_ms = _iso_ms(summary_data.get("created_at")) or int(entry.stat().st_mtime * 1000)
    updated_ms = _iso_ms(summary_data.get("updated_at")) or started_ms
    history = child_dir / "chat_history.jsonl"
    events, last_text = (
        _grok_history_events(history, started_ms)
        if include_events and history.is_file()
        else ([], "")
    )
    status = (
        ("failed" if output_data.get("error") else "done") if output_file.is_file() else "running"
    )
    summary = str(output_data.get("output") or output_data.get("error") or last_text)
    dur_secs = output_data.get("duration_secs")
    duration_ms = (
        int(float(dur_secs) * 1000)
        if isinstance(dur_secs, int | float) and not isinstance(dur_secs, bool) and dur_secs > 0
        else (max(0, updated_ms - started_ms) if updated_ms > started_ms else 0)
    )
    return DiscoveredSubagent(
        thread_id=child_id,
        parent_thread_id=parent_id,
        nickname=str(meta.get("description") or summary_data.get("session_summary") or ""),
        role=str(meta.get("subagent_type") or ""),
        prompt=str(extract_spawn_meta(meta)["prompt"]),
        model=str(summary_data.get("current_model_id") or ""),
        runner="grok-cli",
        started_ms=started_ms,
        updated_ms=updated_ms,
        status=status,
        summary=summary,
        events=events,
        duration_ms=duration_ms,
    )


def grok_subagents(
    parent_session_id: str,
    *,
    homes: list[Path] | None = None,
    include_events: bool = True,
    thread_id: str | None = None,
) -> list[DiscoveredSubagent]:
    """Every Grok Build sub-agent under ``parent_session_id``, nested included."""
    if not _SAFE_ID.match(parent_session_id or ""):
        return []
    search_homes = homes if homes is not None else grok_homes()
    out: list[DiscoveredSubagent] = []
    visited: set[str] = {parent_session_id}

    def walk(parent_id: str, depth: int) -> None:
        if depth > _MAX_DEPTH:
            return
        parent_dir = _find_grok_session_dir(search_homes, parent_id)
        sub_root = (parent_dir / "subagents") if parent_dir is not None else None
        if parent_dir is None or sub_root is None or not sub_root.is_dir():
            return
        for entry in sorted(sub_root.iterdir(), key=lambda p: p.name):
            if not entry.is_dir():
                continue
            meta = _read_json_dict(entry / "meta.json")
            child_id = str(
                meta.get("child_session_id") or meta.get("subagent_id") or entry.name
            ).strip()
            if not _SAFE_ID.fullmatch(child_id) or child_id in visited:
                continue
            visited.add(child_id)
            if not thread_id or child_id == thread_id:
                out.append(
                    _read_grok_subagent(
                        entry, parent_dir, parent_id, child_id, meta, include_events=include_events
                    )
                )
            if not thread_id or not out:
                walk(child_id, depth + 1)
            if thread_id and out:
                return

    walk(parent_session_id, 0)
    return out
