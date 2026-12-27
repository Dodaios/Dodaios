"""Disk-backed sub-agent transcript readers for Claude Code, GLM, and Kimi Code.

Claude Code and GLM write each delegated sub-agent (standard ``Agent``/``Task``,
Ultra Code dynamic workflow step, or Agent Teams teammate) under
``<claude-home>/projects/*/<session-id>/subagents/agent-*.jsonl`` and team
rosters under ``<claude-home>/teams/*/config.json``.

Kimi Code writes each sub-agent under
``<kimi-home>/sessions/*/<session-id>/agents/<agent-id>/wire.jsonl`` (skipping
``main``). Both flat (v1.4) and wrapped (v1.1) wire records are supported.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from dodaios.agent_chat.events import make_event

if TYPE_CHECKING:
    from dodaios.agent_chat.subagent_transcripts import DiscoveredSubagent

log = logging.getLogger(__name__)

_SAFE_ID: Final = re.compile(r"^[0-9A-Za-z_.-]{1,128}$")
_MAX_OUTPUT: Final = 8000
_CLAUDE_USAGE_KEYS: Final = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)


def _pick(obj: dict[str, Any], *keys: str) -> str:
    for key in keys:
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _iso_ms(value: Any) -> int:
    if isinstance(value, int | float):
        return int(value * 1000) if 0 < value < 1e11 else int(max(0, value))
    if not isinstance(value, str) or not value:
        return 0
    text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:  # unparsable timestamp sorts oldest
        return 0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return int(parsed.timestamp() * 1000)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:  # torn/partial JSONL line is skipped
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
    except OSError as exc:
        log.debug("sub-agent log unreadable %s: %s", path.name, exc)
    return rows


def _stamp(event: dict[str, Any], ts_ms: int) -> dict[str, Any]:
    if ts_ms:
        event["ts_ms"] = ts_ms
    return event


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
        return "\n".join(p for p in parts if p)
    return ""


def _dedupe_paths(homes: list[Path]) -> list[Path]:
    unique: list[Path] = []
    for home in homes:
        if home not in unique:
            unique.append(home)
    return unique


def _update_bounds(meta: dict[str, Any], ts: int) -> None:
    if not ts:
        return
    meta["started_ms"] = ts if not meta["started_ms"] else min(meta["started_ms"], ts)
    meta["updated_ms"] = max(meta["updated_ms"], ts)


# ------------------------------------------------------------ Claude Code / GLM


def claude_homes(account_id: str | None = None) -> list[Path]:
    """Every ``CLAUDE_CONFIG_DIR`` a Claude Code or GLM thread's sub-agents may live in."""
    homes: list[Path] = []
    try:
        from dodaios import agent_accounts

        if account_id:
            homes.append(agent_accounts.config_dir_for("claude", account_id))
        homes.extend(
            agent_accounts.config_dir_for("claude", acct.id)
            for acct in agent_accounts.list_accounts("claude")
        )
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        log.debug("claude account homes unavailable: %s", type(exc).__name__)
    raw = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    if raw:
        homes.append(Path(raw).expanduser())
    homes.append(Path.home() / ".claude")
    return _dedupe_paths(homes)


def _index_team_config(cfg: Path, session_id: str, members: dict[str, dict[str, str]]) -> None:
    try:
        data = json.loads(cfg.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        log.debug("claude team config unreadable %s: %s", cfg.name, type(exc).__name__)
        return
    if not isinstance(data, dict) or str(data.get("leadSessionId") or "") != session_id:
        return
    team_name = _pick(data, "name") or cfg.parent.name
    for member in data.get("members") or ():
        if not isinstance(member, dict):
            continue
        entry = {
            "group": team_name,
            "nickname": _pick(member, "name"),
            "role": _pick(member, "agentType") or "in_process_teammate",
            "model": _pick(member, "model"),
        }
        for key in (_pick(member, "agentId"), _pick(member, "name")):
            if key:
                members[key] = entry


def _claude_team_members(homes: list[Path], session_id: str) -> dict[str, dict[str, str]]:
    """Map agent id/name -> team metadata from ``<home>/teams/*/config.json``."""
    members: dict[str, dict[str, str]] = {}
    for home in homes:
        teams_dir = home / "teams"
        if not teams_dir.is_dir():
            continue
        for cfg in sorted(teams_dir.glob("*/config.json")):
            _index_team_config(cfg, session_id, members)
    return members


def _claude_usage_sum(usage: Any) -> int:
    if not isinstance(usage, dict):
        return 0
    return sum(
        int(usage[k])
        for k in _CLAUDE_USAGE_KEYS
        if isinstance(usage.get(k), int | float) and not isinstance(usage.get(k), bool)
    )


def _claude_assistant_blocks(
    blocks: list[Any], msg_id: str, stamp: int, include_events: bool
) -> tuple[list[dict[str, Any]], str, int]:
    events: list[dict[str, Any]] = []
    text_parts: list[str] = []
    tools = 0
    for pos, block in enumerate(blocks):
        if not isinstance(block, dict):
            continue
        btype = str(block.get("type") or "")
        if btype == "tool_use":
            tools += 1
            if include_events:
                cid = str(block.get("id") or f"{msg_id}-tool-{pos}")
                raw_in = block.get("input")
                events.append(
                    _stamp(
                        make_event(
                            "tool_call",
                            {
                                "call_id": cid,
                                "name": str(block.get("name") or "tool"),
                                "input": raw_in if isinstance(raw_in, dict) else {},
                            },
                        ),
                        stamp,
                    )
                )
        elif btype == "thinking" and include_events:
            thought = str(block.get("thinking") or "").strip()
            if thought:
                events.append(
                    _stamp(
                        make_event(
                            "reasoning",
                            {
                                "message_id": f"{msg_id}-think-{pos}",
                                "text": thought,
                                "duration_ms": None,
                            },
                        ),
                        stamp,
                    )
                )
        elif btype == "text":
            chunk = str(block.get("text") or "").strip()
            if chunk:
                text_parts.append(chunk)
    joined = "\n".join(text_parts).strip()
    if joined and include_events:
        events.append(
            _stamp(make_event("assistant_text", {"message_id": msg_id, "text": joined}), stamp)
        )
    return events, joined, tools


def _claude_user_blocks(
    blocks: list[Any], stamp: int, include_events: bool
) -> list[dict[str, Any]]:
    if not include_events:
        return []
    events: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") != "tool_result":
            continue
        cid = str(block.get("tool_use_id") or "")
        if not cid:
            continue
        out_text = _content_text(block.get("content"))[:_MAX_OUTPUT]
        events.append(
            _stamp(
                make_event(
                    "tool_result",
                    {
                        "call_id": cid,
                        "output": out_text,
                        "is_error": bool(block.get("is_error")),
                        "duration_ms": None,
                    },
                ),
                stamp,
            )
        )
    return events


def _claude_note_row_meta(row: dict[str, Any], meta: dict[str, Any]) -> None:
    if not meta["agent_id"]:
        meta["agent_id"] = _pick(row, "agentId")
    if not meta["nickname"]:
        meta["nickname"] = _pick(row, "description", "slug", "agentName")
    if not meta["role"]:
        meta["role"] = _pick(row, "subagentType", "agentType")
    if not meta["group"]:
        meta["group"] = _pick(row, "phase", "teamName", "workflowId")


def _claude_apply_assistant(
    row: dict[str, Any],
    msg: dict[str, Any],
    idx: int,
    ts: int,
    meta: dict[str, Any],
    include_events: bool,
) -> tuple[list[dict[str, Any]], bool, bool]:
    model = _pick(msg, "model")
    if model and not model.startswith("<"):
        meta["model"] = model
    meta["tokens"] += _claude_usage_sum(msg.get("usage"))
    content = msg.get("content")
    if isinstance(content, list):
        blocks = content
    elif isinstance(content, str):
        blocks = [{"type": "text", "text": content}]
    else:
        blocks = []
    evs, text, tools = _claude_assistant_blocks(
        blocks, str(msg.get("id") or f"claude-sub-{idx}"), ts, include_events
    )
    meta["tool_uses"] += tools
    if text:
        meta["summary"] = text
    return evs, tools > 0, bool(row.get("isApiErrorMessage"))


def _claude_apply_user(
    content: Any, ts: int, meta: dict[str, Any], include_events: bool
) -> tuple[list[dict[str, Any]], bool]:
    if isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content
    ):
        return _claude_user_blocks(content, ts, include_events), True
    text = _content_text(content).strip()
    if text and not meta["prompt"]:
        meta["prompt"] = text
    return [], False


def _parse_claude_subagent_rows(
    rows: list[dict[str, Any]], *, include_events: bool
) -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    meta: dict[str, Any] = {
        "agent_id": "",
        "nickname": "",
        "role": "",
        "group": "",
        "prompt": "",
        "model": "",
        "started_ms": 0,
        "updated_ms": 0,
        "summary": "",
        "status": "running",
        "tokens": 0,
        "tool_uses": 0,
    }
    saw_pending_tool = False
    saw_error = False
    for idx, row in enumerate(rows):
        ts = _iso_ms(row.get("timestamp"))
        _update_bounds(meta, ts)
        _claude_note_row_meta(row, meta)
        rtype = str(row.get("type") or "")
        raw_msg = row.get("message")
        msg: dict[str, Any] = raw_msg if isinstance(raw_msg, dict) else {}
        if rtype == "user":
            evs, cleared_tool = _claude_apply_user(msg.get("content"), ts, meta, include_events)
            events.extend(evs)
            if cleared_tool:
                saw_pending_tool = False
        elif rtype == "assistant":
            evs, saw_pending_tool, err = _claude_apply_assistant(
                row, msg, idx, ts, meta, include_events
            )
            events.extend(evs)
            saw_error = saw_error or err
    if saw_error:
        meta["status"] = "failed"
    elif meta["summary"] and not saw_pending_tool:
        meta["status"] = "done"
    meta["events"] = events
    return meta


@lru_cache(maxsize=128)
def _claude_subagent_summary(path: Path, version: tuple[int, int, int, int]) -> dict[str, Any]:
    del version
    return _parse_claude_subagent_rows(_read_jsonl(path), include_events=False)


def _read_claude_subagent_file(
    path: Path,
    parent_id: str,
    runner: str,
    team_members: dict[str, dict[str, str]],
    *,
    include_events: bool,
) -> DiscoveredSubagent | None:
    from dodaios.agent_chat.subagent_transcripts import DiscoveredSubagent

    try:
        st = path.stat()
    except OSError as exc:
        log.debug("claude subagent file vanished %s: %s", path.name, type(exc).__name__)
        return None
    version = (st.st_ino, st.st_ctime_ns, st.st_size, st.st_mtime_ns)
    parsed = (
        _parse_claude_subagent_rows(_read_jsonl(path), include_events=True)
        if include_events
        else _claude_subagent_summary(path, version)
    )
    child_id = _pick(parsed, "agent_id") or path.stem.removeprefix("agent-")
    if not _SAFE_ID.fullmatch(child_id):
        return None
    team = team_members.get(child_id) or team_members.get(str(parsed["nickname"])) or {}
    started_ms = int(parsed["started_ms"] or int(st.st_mtime * 1000))
    updated_ms = int(parsed["updated_ms"] or started_ms)
    return DiscoveredSubagent(
        thread_id=child_id,
        parent_thread_id=parent_id,
        nickname=_pick(parsed, "nickname") or team.get("nickname", "") or child_id,
        role=_pick(parsed, "role") or team.get("role", ""),
        prompt=str(parsed["prompt"]),
        model=_pick(parsed, "model") or team.get("model", ""),
        runner=runner,
        started_ms=started_ms,
        updated_ms=updated_ms,
        status=str(parsed["status"]),
        summary=str(parsed["summary"]),
        events=list(parsed["events"]) if include_events else [],
        group=_pick(parsed, "group") or team.get("group", ""),
        tokens=int(parsed["tokens"]),
        tool_uses=int(parsed["tool_uses"]),
        duration_ms=max(0, updated_ms - started_ms),
    )


def claude_subagents(
    parent_session_id: str,
    *,
    homes: list[Path] | None = None,
    runner: str = "claude-cli",
    include_events: bool = True,
    thread_id: str | None = None,
) -> list[DiscoveredSubagent]:
    """Read Claude Code / GLM sub-agent JSONL logs under ``<home>/projects/*/<sid>/subagents/``."""
    if not _SAFE_ID.fullmatch(parent_session_id or ""):
        return []
    search_homes = homes if homes is not None else claude_homes()
    team_members = _claude_team_members(search_homes, parent_session_id)
    files: list[Path] = []
    for home in search_homes:
        projects = home / "projects"
        if projects.is_dir():
            files.extend(sorted(projects.glob(f"*/{parent_session_id}/subagents/*.jsonl")))
    out: list[DiscoveredSubagent] = []
    seen: set[str] = set()
    for path in files:
        agent = _read_claude_subagent_file(
            path, parent_session_id, runner, team_members, include_events=include_events
        )
        if agent is None or agent.thread_id in seen:
            continue
        seen.add(agent.thread_id)
        if thread_id and agent.thread_id != thread_id:
            continue
        out.append(agent)
        if thread_id:
            return out
    return out


# ------------------------------------------------------------------ Kimi Code


def kimi_homes(account_id: str | None = None) -> list[Path]:
    """Every Kimi Code root (``~/.kimi-code`` / ``$KIMI_SHARE_DIR``) to search."""
    homes: list[Path] = []
    try:
        from dodaios import agent_accounts

        if account_id:
            homes.append(agent_accounts.config_dir_for("kimi", account_id))
        homes.extend(
            agent_accounts.config_dir_for("kimi", acct.id)
            for acct in agent_accounts.list_accounts("kimi")
        )
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        log.debug("kimi account homes unavailable: %s", type(exc).__name__)
    for var in ("KIMI_SHARE_DIR", "KIMI_HOME"):
        raw = os.environ.get(var, "").strip()
        if raw:
            homes.append(Path(raw).expanduser())
    homes.extend((Path.home() / ".kimi-code", Path.home() / ".kimi"))
    return _dedupe_paths(homes)


def _kimi_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            log.debug("kimi tool args non-json: %s", type(exc).__name__)
            return {"input": raw}
        return parsed if isinstance(parsed, dict) else {"input": parsed}
    return {}


def _kimi_tokens(obj: dict[str, Any]) -> int:
    usage = obj.get("token_usage") or obj.get("usage")
    if not isinstance(usage, dict):
        return 0
    total = usage.get("total_tokens")
    if isinstance(total, int | float) and not isinstance(total, bool):
        return int(total)
    keys = (
        "input_other",
        "input_cache_read",
        "input_cache_creation",
        "output",
        "input_tokens",
        "output_tokens",
    )
    return sum(
        int(usage[k])
        for k in keys
        if isinstance(usage.get(k), int | float) and not isinstance(usage.get(k), bool)
    )


def _kimi_tool_call_event(call: dict[str, Any], fallback_id: str, ts: int) -> dict[str, Any]:
    raw_fn = call.get("function")
    fn: dict[str, Any] = raw_fn if isinstance(raw_fn, dict) else call
    cid = str(call.get("id") or fallback_id)
    args = _kimi_args(fn.get("arguments") or fn.get("input"))
    payload = {"call_id": cid, "name": str(fn.get("name") or "tool"), "input": args}
    return _stamp(make_event("tool_call", payload), ts)


def _kimi_flat_assistant(
    row: dict[str, Any], idx: int, ts: int, meta: dict[str, Any], include_events: bool
) -> tuple[list[dict[str, Any]], bool]:
    events: list[dict[str, Any]] = []
    model = _pick(row, "model")
    if model:
        meta["model"] = model
    meta["tokens"] += _kimi_tokens(row)
    text = _content_text(row.get("content")).strip()
    if text:
        meta["summary"] = text
        if include_events:
            ev = make_event("assistant_text", {"message_id": f"kimi-{idx}", "text": text})
            events.append(_stamp(ev, ts))
    calls = row.get("tool_calls") or ()
    for pos, call in enumerate(calls):
        if not isinstance(call, dict):
            continue
        meta["tool_uses"] += 1
        if include_events:
            events.append(_kimi_tool_call_event(call, f"kimi-call-{idx}-{pos}", ts))
    return events, bool(calls)


def _kimi_flat_row(
    row: dict[str, Any], idx: int, ts: int, meta: dict[str, Any], include_events: bool
) -> tuple[list[dict[str, Any]], bool]:
    role = (_pick(row, "role", "type")).lower()
    if role == "user":
        text = _content_text(row.get("content")).strip()
        if text and not meta["prompt"]:
            meta["prompt"] = text
        return [], False
    if role == "assistant":
        return _kimi_flat_assistant(row, idx, ts, meta, include_events)
    if role == "tool" and include_events:
        cid = _pick(row, "tool_call_id", "call_id") or f"kimi-res-{idx}"
        ev = _stamp(
            make_event(
                "tool_result",
                {
                    "call_id": cid,
                    "output": _content_text(row.get("content"))[:_MAX_OUTPUT],
                    "is_error": bool(row.get("is_error")),
                    "duration_ms": None,
                },
            ),
            ts,
        )
        return [ev], False
    return [], False


def _kimi_wrapped_content(
    payload: dict[str, Any], idx: int, ts: int, meta: dict[str, Any], include_events: bool
) -> list[dict[str, Any]]:
    ptype = str(payload.get("type") or "").lower()
    text = _pick(payload, "text", "think")
    if not text:
        return []
    if ptype == "text":
        meta["summary"] = text
        if include_events:
            ev = make_event("assistant_text", {"message_id": f"kimi-w-{idx}", "text": text})
            return [_stamp(ev, ts)]
    elif ptype == "think" and include_events:
        ev = make_event(
            "reasoning",
            {"message_id": f"kimi-t-{idx}", "text": text, "duration_ms": None},
        )
        return [_stamp(ev, ts)]
    return []


def _kimi_wrapped_result(payload: dict[str, Any], idx: int, ts: int) -> dict[str, Any]:
    cid = str(payload.get("tool_call_id") or f"kimi-wr-{idx}")
    ret = payload.get("return_value")
    out_val = ret.get("output") if isinstance(ret, dict) else ret
    is_err = bool(ret.get("is_error")) if isinstance(ret, dict) else bool(payload.get("is_error"))
    return _stamp(
        make_event(
            "tool_result",
            {
                "call_id": cid,
                "output": _content_text(out_val)[:_MAX_OUTPUT],
                "is_error": is_err,
                "duration_ms": None,
            },
        ),
        ts,
    )


def _kimi_wrapped_row(
    message: dict[str, Any], idx: int, ts: int, meta: dict[str, Any], include_events: bool
) -> tuple[list[dict[str, Any]], bool]:
    mtype = str(message.get("type") or "")
    raw_payload = message.get("payload")
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
    if mtype == "TurnBegin":
        user_in = _content_text(payload.get("user_input")).strip()
        if user_in and not meta["prompt"]:
            meta["prompt"] = user_in
    elif mtype == "StatusUpdate":
        meta["tokens"] += _kimi_tokens(payload)
        model = _pick(payload, "model")
        if model:
            meta["model"] = model
    elif mtype == "ContentPart":
        return _kimi_wrapped_content(payload, idx, ts, meta, include_events), False
    elif mtype == "ToolCall":
        meta["tool_uses"] += 1
        evs = [_kimi_tool_call_event(payload, f"kimi-wc-{idx}", ts)] if include_events else []
        return evs, True
    elif mtype == "ToolResult" and include_events:
        return [_kimi_wrapped_result(payload, idx, ts)], False
    return [], False


def _kimi_note_metadata(row: dict[str, Any], meta: dict[str, Any]) -> None:
    if not meta["nickname"]:
        meta["nickname"] = _pick(row, "description", "name")
    if not meta["role"]:
        meta["role"] = _pick(row, "agent_type", "role")
    if not meta["model"]:
        meta["model"] = _pick(row, "model")


def _parse_kimi_wire(rows: list[dict[str, Any]], *, include_events: bool) -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    meta: dict[str, Any] = {
        "nickname": "",
        "role": "",
        "prompt": "",
        "model": "",
        "started_ms": 0,
        "updated_ms": 0,
        "summary": "",
        "status": "running",
        "tokens": 0,
        "tool_uses": 0,
    }
    pending_tool = False
    for idx, row in enumerate(rows):
        ts = _iso_ms(row.get("timestamp") or row.get("created_at"))
        _update_bounds(meta, ts)
        if row.get("type") == "metadata":
            _kimi_note_metadata(row, meta)
            continue
        wrapped = row.get("message")
        if isinstance(wrapped, dict) and "type" in wrapped:
            evs, pending_tool = _kimi_wrapped_row(wrapped, idx, ts, meta, include_events)
        else:
            evs, pending_tool = _kimi_flat_row(row, idx, ts, meta, include_events)
        events.extend(evs)
    if meta["summary"] and not pending_tool:
        meta["status"] = "done"
    meta["events"] = events
    return meta


@lru_cache(maxsize=128)
def _kimi_wire_summary(path: Path, version: tuple[int, int, int, int]) -> dict[str, Any]:
    del version
    return _parse_kimi_wire(_read_jsonl(path), include_events=False)


def _find_kimi_session_dir(homes: list[Path], session_id: str) -> Path | None:
    if not _SAFE_ID.fullmatch(session_id or ""):
        return None
    for home in homes:
        root = home / "sessions"
        if not root.is_dir():
            continue
        found = next((p for p in root.glob(f"*/{session_id}") if p.is_dir()), None)
        if found is not None:
            return found
    return None


def _read_kimi_subagent(
    entry: Path, parent_session_id: str, *, include_events: bool
) -> DiscoveredSubagent | None:
    from dodaios.agent_chat.subagent_transcripts import DiscoveredSubagent

    cid = entry.name.strip()
    wire = entry / "wire.jsonl"
    if not _SAFE_ID.fullmatch(cid) or not wire.is_file():
        return None
    try:
        st = wire.stat()
    except OSError as exc:
        log.debug("kimi wire file unavailable %s: %s", cid, type(exc).__name__)
        return None
    version = (st.st_ino, st.st_ctime_ns, st.st_size, st.st_mtime_ns)
    parsed = (
        _parse_kimi_wire(_read_jsonl(wire), include_events=True)
        if include_events
        else _kimi_wire_summary(wire, version)
    )
    started_ms = int(parsed["started_ms"] or int(st.st_mtime * 1000))
    updated_ms = int(parsed["updated_ms"] or started_ms)
    return DiscoveredSubagent(
        thread_id=cid,
        parent_thread_id=parent_session_id,
        nickname=_pick(parsed, "nickname") or cid,
        role=str(parsed["role"]),
        prompt=str(parsed["prompt"]),
        model=str(parsed["model"]),
        runner="kimi-cli",
        started_ms=started_ms,
        updated_ms=updated_ms,
        status=str(parsed["status"]),
        summary=str(parsed["summary"]),
        events=list(parsed["events"]) if include_events else [],
        tokens=int(parsed["tokens"]),
        tool_uses=int(parsed["tool_uses"]),
        duration_ms=max(0, updated_ms - started_ms),
    )


def kimi_subagents(
    parent_session_id: str,
    *,
    homes: list[Path] | None = None,
    include_events: bool = True,
    thread_id: str | None = None,
) -> list[DiscoveredSubagent]:
    """Read Kimi Code per-agent ``agents/<id>/wire.jsonl`` sub-agent transcripts."""
    search_homes = homes if homes is not None else kimi_homes()
    session_dir = _find_kimi_session_dir(search_homes, parent_session_id)
    agents_dir = (session_dir / "agents") if session_dir is not None else None
    if agents_dir is None or not agents_dir.is_dir():
        return []
    out: list[DiscoveredSubagent] = []
    for entry in sorted(agents_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_dir() or entry.name == "main":
            continue
        if thread_id and entry.name.strip() != thread_id:
            continue
        agent = _read_kimi_subagent(entry, parent_session_id, include_events=include_events)
        if agent is None:
            continue
        out.append(agent)
        if thread_id:
            return out
    return out
