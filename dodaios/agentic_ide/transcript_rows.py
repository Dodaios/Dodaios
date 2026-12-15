"""One record of a Claude or Codex session file, added to an event log.

:mod:`.agent_transcript` owns the event vocabulary and the readers of every
CLI. The two largest records, Claude Code's JSONL and Codex's rollout, are
read here one row at a time, so that a read can stop at the end of the file
and carry on from there when the file has grown
(:mod:`.transcript_resume`). The layouts are the ones the readers in
:mod:`.agent_transcript` were measured against; nothing about them changed
when the loops became functions.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger

# The module, not its names: each of the two imports the other.
from . import agent_transcript as _t
from .transcript_resume import Resumer

if TYPE_CHECKING:
    from .agent_transcript import _EventLog

#: The place and parser state of each record read so far.
RESUMER: Resumer[_EventLog] = Resumer()

#: A kept log is cut back to the turns an answer shows once it holds this many more.
_KEPT_TURNS_SLACK = 20

_INTERRUPTED = frozenset(
    {"[Request interrupted by user]", "[Request interrupted by user for tool use]"}
)


def _log_copy(log: _EventLog) -> _EventLog:
    """An independent copy: finishing it, or a caller changing it, leaves ``log`` alone."""
    clone = copy.copy(log)
    clone.__dict__ = copy.deepcopy(log.__dict__)
    return clone


def _settle(log: _EventLog) -> None:
    """Drop the turns of a kept log that no answer shows (every answer is the last MAX_TURNS)."""
    starts = sum(1 for event in log.events if event["kind"] == "user_message")
    if starts > _t.MAX_TURNS + _KEPT_TURNS_SLACK:
        log.events = _t._last_turns(log.events, _t.MAX_TURNS)


def _resumed(
    path: Path,
    key: tuple[str, bool],
    live: bool,
    feed: Callable[[_EventLog, dict[str, Any]], None],
) -> _EventLog:
    """The finished log of ``path``, parsing only what was added since the last read.

    A record past ``MAX_READ_BYTES`` is read from that far before its end, as
    before, and keeps no place: where such a read starts moves with the file.
    """
    provider = key[0]
    try:
        if path.stat().st_size > _t.MAX_READ_BYTES:
            log = _t._EventLog(provider=provider, live=live)
            for row in _t._rows(path):
                feed(log, row)
        else:
            log = RESUMER.read(
                path,
                key,
                new_log=lambda: _t._EventLog(provider=provider, live=False),
                feed=feed,
                copy_of=_log_copy,
                settle=_settle,
            )
            log.live = live
    except OSError as exc:
        logger.warning("Agent transcript: cannot read {}: {}", path.name, exc)
        log = _t._EventLog(provider=provider, live=live)
    log.finish()
    return log


def resumed_claude(path: Path, live: bool, *, sidechain: bool) -> _EventLog:
    return _resumed(
        path, ("claude", sidechain), live, lambda log, row: claude_row(log, row, sidechain)
    )


def resumed_codex(path: Path, live: bool) -> _EventLog:
    return _resumed(path, ("codex", False), live, codex_row)


# --------------------------------------------------------------------------- #
# Claude Code
# --------------------------------------------------------------------------- #


def _claude_stance(log: _EventLog, kind: str, row: dict[str, Any]) -> bool:
    """The records that are not conversation. ``True`` when ``row`` was one of them."""
    if kind == "permission-mode":
        # The CLI's stance is a fact of the pane, stated by the pane; the
        # chat's composer shows it where it shows the picked mode of a
        # session it runs itself.
        mode = row.get("permissionMode")
        if isinstance(mode, str) and mode:
            log.permission_mode = mode
        return True
    if kind == "mode":
        # `plan` is a stance too, written under its own record kind.
        if row.get("mode") == "plan":
            log.permission_mode = "plan"
        return True
    if kind == "system" and row.get("subtype") == "turn_duration":
        log.close_turn(_t._ts_ms(row.get("timestamp")) or log.last_ms)
        return True
    if kind == "attachment":
        # A message the person typed while a turn ran: the CLI records it
        # here and hands it to the model at its next step (mid-turn
        # steering). Notices queued by the CLI itself carry another origin.
        queued = _t._typed_while_working(row.get("attachment"))
        if queued is not None:
            log.user(
                _t._spoken(str(queued.get("prompt") or "")),
                _t._ts_ms(row.get("timestamp") or queued.get("timestamp")) or log.last_ms,
                queued=True,
            )
        return True
    return False


def _claude_user(log: _EventLog, row: dict[str, Any], content: Any, ts: int) -> None:
    # `isMeta` marks the harness writing in the user's name — command
    # caveats, session notes — which no person typed.
    if row.get("isMeta"):
        return
    if isinstance(content, str):
        if content in _INTERRUPTED:
            log.close_turn(ts, "cancelled")
        else:
            log.user(_t._spoken(content), ts)
        return
    if not isinstance(content, list):
        return
    spoken: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = str(block.get("type") or "")
        if btype == "tool_result":
            log.tool_result(
                str(block.get("tool_use_id") or ""),
                block.get("content"),
                bool(block.get("is_error")),
                ts,
            )
        elif btype == "text":
            spoken.append(str(block.get("text") or ""))
    if not spoken:
        return
    if any(text in _INTERRUPTED for text in spoken):
        log.close_turn(ts, "cancelled")
    else:
        log.user(_t._spoken("\n\n".join(spoken)), ts)


def _claude_blocks(log: _EventLog, content: list[Any], mid: str, row_id: str, ts: int) -> None:
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = str(block.get("type") or "")
        if btype == "thinking":
            log.thinking(str(block.get("thinking") or ""), mid, ts)
        elif btype == "text":
            log.text(str(block.get("text") or ""), row_id, ts)
        elif btype == "tool_use":
            log.tool_call(
                str(block.get("id") or row_id),
                str(block.get("name") or "tool"),
                block.get("input"),
                ts,
            )


def _claude_assistant(
    log: _EventLog, row: dict[str, Any], message: dict[str, Any], content: Any, ts: int
) -> None:
    model = message.get("model")
    if isinstance(model, str) and model:
        log.model = model
    effort = row.get("effort")
    if isinstance(effort, str) and effort:
        log.effort = effort
    mid = str(message.get("id") or row.get("uuid") or "")
    row_id = str(row.get("uuid") or mid)
    if isinstance(content, str):
        log.text(content, row_id, ts)
    elif isinstance(content, list):
        _claude_blocks(log, content, mid, row_id, ts)
    else:
        return
    log.usage(mid, message.get("usage"), ts)
    if message.get("stop_reason") == "end_turn":
        log.close_turn(ts)


def claude_row(log: _EventLog, row: dict[str, Any], sidechain: bool) -> None:
    """One record of a Claude transcript, added to ``log``."""
    # A sidechain is a sub-agent's, not this pane's: only an explicit ``path`` reads one.
    if bool(row.get("isSidechain")) != sidechain:
        return
    kind = str(row.get("type") or "")
    if _claude_stance(log, kind, row) or kind not in ("user", "assistant"):
        return
    message = row.get("message")
    if not isinstance(message, dict):
        return
    ts = _t._ts_ms(row.get("timestamp")) or log.last_ms
    content = message.get("content")
    if kind == "user":
        _claude_user(log, row, content, ts)
    else:
        _claude_assistant(log, row, message, content, ts)


# --------------------------------------------------------------------------- #
# Codex
# --------------------------------------------------------------------------- #


def _codex_usage(log: _EventLog, payload: dict[str, Any], ts: int) -> None:
    info = payload.get("info")
    usage = (
        info.get("last_token_usage") or info.get("total_token_usage")
        if isinstance(info, dict)
        else None
    )
    if not isinstance(usage, dict):
        return
    counted = {
        key: int(usage[key])
        for key in _t._USAGE_KEYS
        if isinstance(usage.get(key), int | float) and not isinstance(usage.get(key), bool)
    }
    log.usage_total(counted, ts)


def _codex_event(log: _EventLog, payload: dict[str, Any], ts: int) -> None:
    ptype = str(payload.get("type") or "")
    if ptype == "task_complete":
        error = payload.get("error")
        if isinstance(error, dict) and error.get("message"):
            log.error = str(error["message"])
            log.close_turn(ts, "error")
        else:
            log.close_turn(ts)
    elif ptype == "turn_aborted":
        log.close_turn(ts, "cancelled")
    elif ptype == "token_count":
        _codex_usage(log, payload, ts)


def _codex_message(log: _EventLog, payload: dict[str, Any], item_id: str, ts: int) -> None:
    role = str(payload.get("role") or "")
    content = payload.get("content")
    texts: list[str] = []
    if isinstance(content, str):
        texts.append(content)
    elif isinstance(content, list):
        texts.extend(
            str(block.get("text") or "")
            for block in content
            if isinstance(block, dict) and str(block.get("type") or "").endswith("text")
        )
    joined = "\n\n".join(t for t in texts if t)
    if role == "user":
        log.user(_t._spoken(joined), ts)
    elif role == "assistant":
        log.text(joined, item_id, ts)
    # `developer` is the harness briefing the model — not conversation.


def _codex_call(log: _EventLog, payload: dict[str, Any], item_id: str, ts: int) -> None:
    # A custom tool (apply_patch) carries its body as `input`, not `arguments`.
    arguments = payload.get("arguments", payload.get("input"))
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except (ValueError, TypeError):
            # Keep the raw string — the timeline prints either shape.
            pass
    log.tool_call(item_id, str(payload.get("name") or payload.get("type") or "tool"), arguments, ts)


def _codex_reasoning(log: _EventLog, payload: dict[str, Any], item_id: str, ts: int) -> None:
    parts: list[str] = []
    for key in ("summary", "content"):
        blocks = payload.get(key)
        if isinstance(blocks, list):
            parts.extend(
                str(block.get("text") or "")
                for block in blocks
                if isinstance(block, dict) and block.get("text")
            )
    log.thinking("\n\n".join(p for p in parts if p), item_id, ts)


def _codex_item(log: _EventLog, payload: dict[str, Any], ts: int) -> None:
    ptype = str(payload.get("type") or "")
    # Tool items have different item IDs for the call and its output. Their
    # shared call_id is the join key (also for custom/code-mode tools). The
    # stand-in id counts events ever emitted, not events kept: a kept log
    # drops old turns and must still name a row as a read of the whole file does.
    item_id = str(payload.get("call_id") or payload.get("id") or f"row-{log._seq}")
    if ptype == "message":
        _codex_message(log, payload, item_id, ts)
    elif ptype in ("function_call", "local_shell_call", "custom_tool_call"):
        _codex_call(log, payload, item_id, ts)
    elif ptype in ("function_call_output", "custom_tool_call_output"):
        output = payload.get("output")
        is_error = isinstance(output, dict) and bool(output.get("is_error") or output.get("error"))
        log.tool_result(item_id, output, is_error, ts)
    elif ptype == "reasoning":
        _codex_reasoning(log, payload, item_id, ts)


def codex_row(log: _EventLog, row: dict[str, Any]) -> None:
    """One record of a Codex rollout, added to ``log``."""
    kind = str(row.get("type") or "")
    payload = row.get("payload")
    if not isinstance(payload, dict):
        return
    ts = _t._ts_ms(row.get("timestamp")) or log.last_ms
    if kind == "turn_context":
        model = payload.get("model")
        if isinstance(model, str) and model:
            log.model = model
    elif kind == "event_msg":
        _codex_event(log, payload, ts)
    elif kind == "response_item":
        _codex_item(log, payload, ts)
