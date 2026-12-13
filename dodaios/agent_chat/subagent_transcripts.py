"""A coding agent's sub-agents, read from the CLI's own session files.

``codex exec --json`` streams the main agent only: a sub-agent's steps never
reach the thread's stream. Codex files each sub-agent as a rollout of its own,
whose first line (``session_meta``) names the thread that spawned it
(``parent_thread_id``) and the line its own work starts at
(``subagent_history_start_ordinal`` — everything before is the parent's context,
copied in). Read from there, a sub-agent's rollout is its conversation: its
words, its thoughts' summaries and its tool calls with their results.

Every event this returns speaks the agent-chat vocabulary
(``dodaios/agent_chat/events.py``), so the thread folds it with the same reducer
as everything else. Nothing here is OS-specific: paths come from ``pathlib`` and
the CLI's own ``CODEX_HOME``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from collections import OrderedDict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat.events import make_event

log = logging.getLogger(__name__)

#: A Codex thread id as it appears in a rollout file name.
_THREAD_ID: Final = re.compile(r"^[0-9a-fA-F-]{16,64}$")
#: How many sub-agent levels are followed below the main agent.
_MAX_DEPTH: Final = 4
#: The most rollout files one lookup opens, so a heavy Codex history stays cheap.
_MAX_FILES: Final = 400
#: The longest tool output a step keeps; the thread shows a preview anyway.
_MAX_OUTPUT: Final = 8000
#: Maximum rollout files held in the incremental parse cache.
_MAX_ROLLOUT_CACHE: Final = 128
#: Maximum rollout header entries cached across polls.
_MAX_HEADER_CACHE: Final = 2048
#: Maximum rollout summary entries cached across polls.
_MAX_SUMMARY_CACHE: Final = 256
#: Bytes read from the head/tail of a rollout in fast summary mode.
_SUMMARY_WINDOW_BYTES: Final = 262_144
#: Raw tool-output lines larger than this skip full JSON decoding (output is truncated anyway).
_LARGE_OUTPUT_BYTES: Final = 65_536
#: Raw byte markers for rollout lines that can affect sub-agent state or steps.
_RELEVANT_LINE_MARKERS: Final = (b'"event_msg"', b'"response_item"', b'"turn_context"')
_LARGE_OUTPUT_MARKERS: Final = (b'"custom_tool_call_output"', b'"function_call_output"')
_CALL_ID_RE: Final = re.compile(rb'"call_id"\s*:\s*"([^"]+)"')
_TIMESTAMP_RE: Final = re.compile(rb'"timestamp"\s*:\s*"([^"]+)"')
_ORDINAL_RE: Final = re.compile(rb'"ordinal"\s*:\s*(\d+)')


@dataclass
class _RolloutCacheEntry:
    size: int
    mtime_ns: int
    offset: int
    start: int
    seen: set[str]
    status: str
    last_text: str
    model: str
    updated_ms: int
    events: list[dict[str, Any]]


@dataclass(slots=True)
class _SummaryCacheEntry:
    size: int
    mtime_ns: int
    status: str
    last_text: str
    model: str
    updated_ms: int


_CACHE_LOCK: Final = threading.Lock()
_HEADER_CACHE: OrderedDict[str, tuple[int, dict[str, Any] | None]] = OrderedDict()
_ROLLOUT_CACHE: OrderedDict[str, _RolloutCacheEntry] = OrderedDict()
_SUMMARY_CACHE: OrderedDict[str, _SummaryCacheEntry] = OrderedDict()


def clear_rollout_cache() -> None:
    """Clear cached rollout headers and incremental parses (for tests)."""
    with _CACHE_LOCK:
        _HEADER_CACHE.clear()
        _ROLLOUT_CACHE.clear()
        _SUMMARY_CACHE.clear()


@dataclass(slots=True)
class DiscoveredSubagent:
    thread_id: str
    parent_thread_id: str
    nickname: str = ""
    role: str = ""
    path: str = ""
    prompt: str = ""
    model: str = ""
    runner: str = ""
    started_ms: int = 0
    updated_ms: int = 0
    status: str = "running"
    summary: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "thread_id": self.thread_id,
            "parent_thread_id": self.parent_thread_id,
            "nickname": self.nickname,
            "role": self.role,
            "path": self.path,
            "prompt": self.prompt,
            "model": self.model,
            "runner": self.runner,
            "started_ms": self.started_ms,
            "updated_ms": self.updated_ms,
            "status": self.status,
            "summary": self.summary,
            "events": self.events,
        }


#: Backwards-compatible alias kept for callers and tests that imported the Codex name.
CodexSubagent = DiscoveredSubagent

#: Coding-agent runners whose sub-agent transcripts can be discovered on disk.
SUBAGENT_DISCOVERY_RUNNERS: Final[frozenset[str]] = frozenset(
    {"codex-cli", "agy-cli", "opencode-cli", "grok-cli"}
)


def supports_subagent_discovery(runner: str) -> bool:
    """Whether ``runner`` writes sub-agent records on disk that Dodaios can discover."""
    return runner in SUBAGENT_DISCOVERY_RUNNERS


def codex_homes(account_id: str | None = None) -> list[Path]:
    """Every CODEX_HOME a thread's sub-agents may live in: its seat's first."""
    homes: list[Path] = []
    try:
        from dodaios import agent_accounts

        if account_id:
            homes.append(agent_accounts.config_dir_for("codex", account_id))  # type: ignore[arg-type]
        homes.extend(
            agent_accounts.config_dir_for("codex", account.id)  # type: ignore[arg-type]
            for account in agent_accounts.list_accounts("codex")  # type: ignore[arg-type]
        )
    except Exception as exc:  # noqa: BLE001 - the default home below still answers; logged
        log.debug("codex account homes unavailable: %s", type(exc).__name__)
    raw = os.environ.get("CODEX_HOME")
    if raw:
        homes.append(Path(raw).expanduser())
    homes.append(Path.home() / ".codex")
    unique: list[Path] = []
    for home in homes:
        if home not in unique:
            unique.append(home)
    return unique


def _ms(value: Any) -> int:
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


def _rollouts_since(homes: Iterable[Path], since_ms: int) -> Iterator[Path]:
    """Rollout files from the day before ``since_ms`` onward, newest day first."""
    start = datetime.fromtimestamp(max(0, since_ms) / 1000, UTC).date() - timedelta(days=1)
    today = datetime.now(UTC).date() + timedelta(days=1)
    days: list[Any] = []
    day = today
    while day >= start and len(days) < 60:
        days.append(day)
        day -= timedelta(days=1)
    opened = 0
    for home in homes:
        for day in days:
            folder = home / "sessions" / f"{day.year:04d}" / f"{day.month:02d}" / f"{day.day:02d}"
            if not folder.is_dir():
                continue
            for path in sorted(folder.glob("rollout-*.jsonl")):
                opened += 1
                if opened > _MAX_FILES:
                    return
                yield path


def _first_line(path: Path) -> dict[str, Any] | None:
    key = str(path)
    try:
        size = path.stat().st_size
    except OSError as exc:
        log.debug("codex rollout unreadable %s: %s", path.name, exc)
        return None
    with _CACHE_LOCK:
        cached = _HEADER_CACHE.get(key)
        if cached is not None and cached[1] is not None and size >= cached[0]:
            _HEADER_CACHE.move_to_end(key)
            return cached[1]
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            line = handle.readline()
    except OSError as exc:
        log.debug("codex rollout unreadable %s: %s", path.name, exc)
        return None
    try:
        obj = json.loads(line)
    except ValueError:  # a non-JSON first line is not a session header
        return None
    meta = obj if isinstance(obj, dict) and obj.get("type") == "session_meta" else None
    if meta is not None:
        with _CACHE_LOCK:
            _HEADER_CACHE[key] = (size, meta)
            _HEADER_CACHE.move_to_end(key)
            while len(_HEADER_CACHE) > _MAX_HEADER_CACHE:
                _HEADER_CACHE.popitem(last=False)
    return meta


def _text_parts(content: Any, *kinds: str) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = [
        str(part.get("text") or "")
        for part in content
        if isinstance(part, dict) and part.get("type") in kinds
    ]
    return "\n".join(part for part in parts if part)


def _arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:  # plain-text tool input is kept as text
            return {"input": raw}
        return parsed if isinstance(parsed, dict) else {"input": parsed}
    return {}


def _call(name: str, args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """A Codex tool as the thread names it: shell commands read like the stream's."""
    if name in {"exec_command", "shell", "shell_command", "local_shell"}:
        command = args.get("cmd", args.get("command", ""))
        if isinstance(command, list):
            command = " ".join(str(part) for part in command)
        return "RunCommand", {"command": str(command)}
    return name, args


def _step_events(obj: dict[str, Any], seen: set[str]) -> list[dict[str, Any]]:
    payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
    kind = str(payload.get("type") or "")
    item_id = str(payload.get("id") or payload.get("call_id") or "")
    out: list[dict[str, Any]] = []
    if kind == "message" and payload.get("role") == "assistant":
        text = _text_parts(payload.get("content"), "output_text", "text")
        if text.strip():
            out.append(make_event("assistant_text", {"message_id": item_id, "text": text}))
    elif kind == "reasoning":
        summary = _text_parts(payload.get("summary"), "summary_text")
        if summary.strip():
            out.append(
                make_event(
                    "reasoning", {"message_id": item_id, "text": summary, "duration_ms": None}
                )
            )
    elif kind in {"function_call", "custom_tool_call"}:
        call_id = str(payload.get("call_id") or item_id)
        if not call_id or call_id in seen:
            return out
        seen.add(call_id)
        raw_name = str(payload.get("name") or "tool")
        args = (
            _arguments(payload.get("arguments"))
            if kind == "function_call"
            else {"patch" if raw_name == "apply_patch" else "input": payload.get("input")}
        )
        name, args = _call(raw_name, args)
        out.append(make_event("tool_call", {"call_id": call_id, "name": name, "input": args}))
    elif kind in {"function_call_output", "custom_tool_call_output"}:
        output = payload.get("output")
        text = (
            output
            if isinstance(output, str)
            else _text_parts(output, "input_text", "output_text", "text")
        )
        if isinstance(output, dict):
            text = str(output.get("content") or output.get("output") or "")
        out.append(
            make_event(
                "tool_result",
                {
                    "call_id": str(payload.get("call_id") or ""),
                    "output": text[:_MAX_OUTPUT],
                    "is_error": False,
                    "duration_ms": None,
                },
            )
        )
    elif kind == "web_search_call":
        action = payload.get("action") if isinstance(payload.get("action"), dict) else {}
        out.append(
            make_event(
                "tool_call",
                {
                    "call_id": item_id,
                    "name": "WebSearch",
                    "input": {"query": str(action.get("query") or "")},
                },
            )
        )
        out.append(
            make_event("tool_result", {"call_id": item_id, "output": "done", "is_error": False})
        )
    stamp = _ms(obj.get("timestamp"))
    for event in out:
        if stamp:
            event["ts_ms"] = stamp
    return out


def _codex_subagent_meta(payload: dict[str, Any]) -> tuple[str, str, str, str]:
    """Extract ``(parent_id, nickname, role, agent_path)`` from flat or nested Codex meta."""
    parent = str(payload.get("parent_thread_id") or "")
    nickname = str(payload.get("agent_nickname") or "")
    role = str(payload.get("agent_role") or "")
    agent_path = str(payload.get("agent_path") or "")
    if parent:
        if payload.get("thread_source") not in (None, "subagent"):
            return "", "", "", ""
        return parent, nickname, role, agent_path
    source = payload.get("source")
    if isinstance(source, dict):
        sub = source.get("subagent")
        spawn = sub.get("thread_spawn") if isinstance(sub, dict) else None
        if isinstance(spawn, dict):
            return (
                str(spawn.get("parent_thread_id") or ""),
                nickname or str(spawn.get("agent_nickname") or ""),
                role or str(spawn.get("agent_role") or ""),
                agent_path or str(spawn.get("agent_path") or ""),
            )
    return "", "", "", ""


def _lookup_rollout_cache(
    key: str, start: int, stat: os.stat_result
) -> tuple[bool, _RolloutCacheEntry | None]:
    """Return ``(exact_hit, cached_entry)`` for a rollout file."""
    with _CACHE_LOCK:
        hit = _ROLLOUT_CACHE.get(key)
        if hit is None or hit.start != start:
            return False, None
        _ROLLOUT_CACHE.move_to_end(key)
        if hit.size == stat.st_size and hit.mtime_ns == stat.st_mtime_ns:
            return True, hit
        if stat.st_size >= hit.offset:
            return False, hit
        return False, None


def _store_rollout_cache(key: str, entry: _RolloutCacheEntry) -> None:
    with _CACHE_LOCK:
        _ROLLOUT_CACHE[key] = entry
        _ROLLOUT_CACHE.move_to_end(key)
        while len(_ROLLOUT_CACHE) > _MAX_ROLLOUT_CACHE:
            _ROLLOUT_CACHE.popitem(last=False)


def _apply_rollout_record(obj: dict[str, Any], state: _RolloutCacheEntry) -> None:
    ordinal = obj.get("ordinal")
    if isinstance(ordinal, int) and ordinal < state.start:
        return
    state.updated_ms = max(state.updated_ms, _ms(obj.get("timestamp")))
    obj_type = obj.get("type")
    if obj_type == "turn_context":
        raw_ctx = obj.get("payload")
        ctx: dict[str, Any] = raw_ctx if isinstance(raw_ctx, dict) else {}
        ctx_model = str(ctx.get("model") or "").strip()
        if ctx_model:
            state.model = ctx_model
        return
    if obj_type == "event_msg":
        raw_event = obj.get("payload")
        event: dict[str, Any] = raw_event if isinstance(raw_event, dict) else {}
        etype = str(event.get("type") or "")
        if etype == "task_started":
            state.status = "running"
        elif etype == "task_complete":
            state.status = "done"
            message = event.get("last_agent_message")
            if isinstance(message, str) and message.strip():
                state.last_text = message
        elif etype == "turn_aborted":
            state.status = "stopped"
        elif etype == "error":
            state.status = "failed"
            state.last_text = str(event.get("message") or state.last_text)
        return
    if obj_type != "response_item":
        return
    for step in _step_events(obj, state.seen):
        if step["kind"] == "assistant_text":
            state.last_text = str(step["payload"]["text"])
        state.events.append(step)


def _fast_large_tool_result(raw_line: bytes, state: _RolloutCacheEntry) -> bool:
    """Fast-path huge tool-output lines (e.g. base64 screenshots) without full JSON decoding."""
    if len(raw_line) <= _LARGE_OUTPUT_BYTES:
        return False
    head = raw_line[:1024]
    if not any(marker in head for marker in _LARGE_OUTPUT_MARKERS):
        return False
    ord_match = _ORDINAL_RE.search(head)
    if ord_match and int(ord_match.group(1)) < state.start:
        return True
    call_match = _CALL_ID_RE.search(head)
    if not call_match:
        return False
    ts_match = _TIMESTAMP_RE.search(head)
    stamp = _ms(ts_match.group(1).decode("utf-8", errors="replace")) if ts_match else 0
    if stamp:
        state.updated_ms = max(state.updated_ms, stamp)
    event = make_event(
        "tool_result",
        {
            "call_id": call_match.group(1).decode("utf-8", errors="replace"),
            "output": "(large tool output)",
            "is_error": False,
            "duration_ms": None,
        },
    )
    if stamp:
        event["ts_ms"] = stamp
    state.events.append(event)
    return True


def _parse_rollout_tail(path: Path, state: _RolloutCacheEntry) -> bool:
    """Incrementally parse newly appended complete JSONL lines from ``state.offset``."""
    try:
        handle = path.open("rb")
    except OSError as exc:
        log.debug("codex rollout unreadable %s: %s", path.name, exc)
        return False
    with handle:
        if state.offset > 0:
            handle.seek(state.offset)
        else:
            first = handle.readline()
            if not first.endswith(b"\n"):
                return False
            state.offset = handle.tell()
        while True:
            raw_line = handle.readline()
            if not raw_line or not raw_line.endswith(b"\n"):
                # Stop at EOF or a partial line still being flushed by the CLI.
                break
            state.offset += len(raw_line)
            if not raw_line.strip():
                continue
            if not any(marker in raw_line for marker in _RELEVANT_LINE_MARKERS):
                continue
            if _fast_large_tool_result(raw_line, state):
                continue
            try:
                obj = json.loads(raw_line.decode("utf-8", errors="replace"))
            except ValueError:  # a torn or partial transcript line is skipped
                continue
            if isinstance(obj, dict):
                _apply_rollout_record(obj, state)
    return True


def _apply_summary_event_msg(obj: dict[str, Any], state: _SummaryCacheEntry) -> None:
    state.updated_ms = max(state.updated_ms, _ms(obj.get("timestamp")))
    raw_event = obj.get("payload")
    if not isinstance(raw_event, dict):
        return
    etype = str(raw_event.get("type") or "")
    if etype == "task_started":
        state.status = "running"
    elif etype == "task_complete":
        state.status = "done"
        message = raw_event.get("last_agent_message")
        if isinstance(message, str) and message.strip():
            state.last_text = message
    elif etype == "turn_aborted":
        state.status = "stopped"
    elif etype == "error":
        state.status = "failed"
        state.last_text = str(raw_event.get("message") or state.last_text)


def _scan_summary_chunk(chunk: bytes, *, find_model: bool, state: _SummaryCacheEntry) -> None:
    """Inspect a head/tail byte window for model and terminal/live status."""
    for raw_line in chunk.splitlines():
        if find_model and not state.model and b'"turn_context"' in raw_line:
            try:
                obj = json.loads(raw_line.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            raw_ctx = obj.get("payload") if isinstance(obj, dict) else None
            if isinstance(raw_ctx, dict) and obj.get("type") == "turn_context":
                state.model = str(raw_ctx.get("model") or "").strip()
            continue
        if b'"event_msg"' not in raw_line:
            continue
        try:
            obj = json.loads(raw_line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "event_msg":
            _apply_summary_event_msg(obj, state)


def read_codex_subagent_summary(path: Path, meta: dict[str, Any]) -> DiscoveredSubagent:
    """Fast head+tail summary of a Codex sub-agent (status, model, last message, no events)."""
    raw_payload = meta.get("payload")
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
    parent_id, nickname, role, agent_path = _codex_subagent_meta(payload)
    agent = DiscoveredSubagent(
        thread_id=str(payload.get("id") or ""),
        parent_thread_id=parent_id,
        nickname=nickname,
        role=role,
        path=agent_path,
        runner="codex-cli",
        started_ms=_ms(payload.get("timestamp")) or _ms(meta.get("timestamp")),
    )
    try:
        stat = path.stat()
    except OSError as exc:
        log.debug("codex rollout unreadable %s: %s", path.name, exc)
        return agent

    key = str(path)
    with _CACHE_LOCK:
        full_hit = _ROLLOUT_CACHE.get(key)
        if (
            full_hit is not None
            and full_hit.size == stat.st_size
            and full_hit.mtime_ns == stat.st_mtime_ns
        ):
            agent.model = full_hit.model
            agent.updated_ms = full_hit.updated_ms
            agent.status = full_hit.status
            agent.summary = full_hit.last_text
            return agent
        sum_hit = _SUMMARY_CACHE.get(key)
        if (
            sum_hit is not None
            and sum_hit.size == stat.st_size
            and sum_hit.mtime_ns == stat.st_mtime_ns
        ):
            _SUMMARY_CACHE.move_to_end(key)
            agent.model = sum_hit.model
            agent.updated_ms = sum_hit.updated_ms
            agent.status = sum_hit.status
            agent.summary = sum_hit.last_text
            return agent

    summary = _SummaryCacheEntry(
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        status="running",
        last_text="",
        model="",
        updated_ms=agent.started_ms,
    )
    try:
        with path.open("rb") as handle:
            head = handle.read(min(stat.st_size, _SUMMARY_WINDOW_BYTES))
            _scan_summary_chunk(head, find_model=True, state=summary)
            if stat.st_size > _SUMMARY_WINDOW_BYTES:
                handle.seek(max(0, stat.st_size - _SUMMARY_WINDOW_BYTES))
                tail = handle.read()
                _scan_summary_chunk(tail, find_model=False, state=summary)
    except OSError as exc:
        log.debug("codex rollout unreadable %s: %s", path.name, exc)
        return agent

    with _CACHE_LOCK:
        _SUMMARY_CACHE[key] = summary
        _SUMMARY_CACHE.move_to_end(key)
        while len(_SUMMARY_CACHE) > _MAX_SUMMARY_CACHE:
            _SUMMARY_CACHE.popitem(last=False)

    agent.model = summary.model
    agent.updated_ms = summary.updated_ms
    agent.status = summary.status
    agent.summary = summary.last_text
    return agent


def read_codex_subagent(path: Path, meta: dict[str, Any]) -> DiscoveredSubagent:
    """One sub-agent's own conversation and how it stands, from its rollout."""
    raw_payload = meta.get("payload")
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
    parent_id, nickname, role, agent_path = _codex_subagent_meta(payload)
    agent = DiscoveredSubagent(
        thread_id=str(payload.get("id") or ""),
        parent_thread_id=parent_id,
        nickname=nickname,
        role=role,
        path=agent_path,
        runner="codex-cli",
        started_ms=_ms(payload.get("timestamp")) or _ms(meta.get("timestamp")),
    )
    try:
        start = int(payload.get("subagent_history_start_ordinal") or 0)
    except (TypeError, ValueError):  # a missing or bad ordinal means read from the start
        start = 0
    try:
        stat = path.stat()
    except OSError as exc:
        log.debug("codex rollout unreadable %s: %s", path.name, exc)
        return agent

    key = str(path)
    exact_hit, cached = _lookup_rollout_cache(key, start, stat)
    if exact_hit and cached is not None:
        agent.model = cached.model
        agent.updated_ms = cached.updated_ms
        agent.status = cached.status
        agent.summary = cached.last_text
        agent.events = list(cached.events)
        return agent

    state = _RolloutCacheEntry(
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        offset=cached.offset if cached is not None else 0,
        start=start,
        seen=set(cached.seen) if cached is not None else set(),
        status=cached.status if cached is not None else "running",
        last_text=cached.last_text if cached is not None else "",
        model=cached.model if cached is not None else "",
        updated_ms=cached.updated_ms if cached is not None else 0,
        events=list(cached.events) if cached is not None else [],
    )
    if not _parse_rollout_tail(path, state):
        return agent

    _store_rollout_cache(key, state)
    agent.model = state.model
    agent.updated_ms = state.updated_ms
    agent.status = state.status
    agent.summary = state.last_text
    agent.events = list(state.events)
    return agent


def codex_subagents(
    parent_thread_id: str,
    *,
    since_ms: int,
    homes: list[Path] | None = None,
    include_events: bool = True,
    thread_id: str | None = None,
) -> list[DiscoveredSubagent]:
    """Every sub-agent below ``parent_thread_id``, nested ones after their parent."""
    if not _THREAD_ID.match(parent_thread_id or ""):
        return []
    target = (thread_id or "").strip()
    children: dict[str, list[tuple[Path, dict[str, Any]]]] = {}
    for path in _rollouts_since(homes if homes is not None else codex_homes(), since_ms):
        meta = _first_line(path)
        payload = meta.get("payload") if meta and isinstance(meta.get("payload"), dict) else None
        if not payload or not payload.get("id"):
            continue
        parent, _, _, _ = _codex_subagent_meta(payload)
        if parent:
            children.setdefault(parent, []).append((path, meta))  # type: ignore[arg-type]
    out: list[DiscoveredSubagent] = []
    reader = read_codex_subagent if include_events else read_codex_subagent_summary

    def walk(tid: str, depth: int) -> None:
        if depth > _MAX_DEPTH:
            return
        for path, meta in sorted(children.get(tid, []), key=lambda row: row[0].name):
            raw_payload = meta.get("payload")
            child_id = str(raw_payload.get("id") or "") if isinstance(raw_payload, dict) else ""
            if target and child_id != target:
                walk(child_id, depth + 1)
                continue
            agent = reader(path, meta)
            out.append(agent)
            if not target:
                walk(agent.thread_id, depth + 1)

    walk(parent_thread_id, 0)
    return out


def discover_subagents(
    runner: str,
    vendor_session: str,
    *,
    since_ms: int = 0,
    account_id: str | None = None,
    include_events: bool = True,
    thread_id: str | None = None,
) -> list[DiscoveredSubagent]:
    """Discover sub-agents filed on disk for ``runner`` under ``vendor_session``."""
    if not vendor_session or not supports_subagent_discovery(runner):
        return []
    if runner == "codex-cli":
        return codex_subagents(
            vendor_session,
            since_ms=since_ms,
            homes=codex_homes(account_id or None),
            include_events=include_events,
            thread_id=thread_id,
        )
    from dodaios.agent_chat import subagent_discovery

    agents: list[DiscoveredSubagent] = []
    if runner == "agy-cli":
        agents = subagent_discovery.agy_subagents(
            vendor_session, roots=subagent_discovery.agy_roots(account_id or None)
        )
    elif runner == "opencode-cli":
        agents = subagent_discovery.opencode_subagents(vendor_session)
    elif runner == "grok-cli":
        agents = subagent_discovery.grok_subagents(
            vendor_session, homes=subagent_discovery.grok_homes(account_id or None)
        )
    target = (thread_id or "").strip()
    if target:
        agents = [agent for agent in agents if agent.thread_id == target]
    if not include_events:
        for agent in agents:
            agent.events = []
    return agents
