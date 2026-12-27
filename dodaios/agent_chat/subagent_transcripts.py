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
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO, Final

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.subagent_events import extract_spawn_meta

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
#: Raw byte markers for rollout lines that can affect sub-agent state or steps.
_RELEVANT_LINE_MARKERS: Final = (b'"event_msg"', b'"response_item"', b'"turn_context"')
_STEP_TYPE = re.compile(
    rb'"type"\s*:\s*"(?:function_call|custom_tool_call|web_search_call|reasoning)'
    rb'(?:_output)?"'
)
_TIMESTAMP = re.compile(rb'"timestamp"\s*:\s*"([0-9T:Z.+-]+)"')
_ORDINAL = re.compile(rb'"ordinal"\s*:\s*(\d{1,20})\b')
_ENVELOPE = re.compile(
    rb'^\{"timestamp":"([0-9T:Z.+-]+)","ordinal":([0-9]{1,20}),"type":"(\w+)","payload":\{'
    rb'(?:"type":"(\w+)")?'
)


# The two projections never share partially parsed state. An unchanged full
# entry can also serve a poll without copying its events.
_FileStamp = tuple[int, int, int, int, int]
_CacheKey = tuple[str, str, bool]


def _stamp(stat: os.stat_result) -> _FileStamp:
    # On Windows 3.12, stat and scandir give creation time in st_ctime_ns
    # while fstat can give the last metadata change. Comparing those rejects
    # every append as a replacement, leaving even finished agents "running".
    # Keep POSIX change time and the pre-3.12 Windows fallback.
    change = stat.st_ctime_ns
    if os.name == "nt":
        change = getattr(stat, "st_birthtime_ns", change)
    return stat.st_dev, stat.st_ino, change, stat.st_mtime_ns, stat.st_size


@dataclass
class _RolloutCacheEntry:
    stamp: _FileStamp
    thread_id: str
    offset: int
    start: int
    seen: set[str]
    status: str
    last_text: str
    model: str
    updated_ms: int
    events: list[dict[str, Any]]
    prompt: str = ""
    prompt_encrypted: bool = False
    tail: bytes = b""


_CACHE_LOCK: Final = threading.Lock()
_HEADER_CACHE: OrderedDict[str, tuple[_FileStamp, dict[str, Any]]] = OrderedDict()
_ROLLOUT_CACHE: OrderedDict[_CacheKey, _RolloutCacheEntry] = OrderedDict()


def clear_rollout_cache() -> None:
    """Clear cached rollout headers and incremental parses (for tests)."""
    with _CACHE_LOCK:
        _HEADER_CACHE.clear()
        _ROLLOUT_CACHE.clear()


@dataclass(slots=True)
class DiscoveredSubagent:
    thread_id: str
    parent_thread_id: str
    nickname: str = ""
    role: str = ""
    path: str = ""
    prompt: str = ""
    prompt_encrypted: bool = False
    model: str = ""
    runner: str = ""
    started_ms: int = 0
    updated_ms: int = 0
    status: str = "running"
    summary: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)
    group: str = ""
    tokens: int = 0
    tool_uses: int = 0
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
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
        if self.prompt_encrypted:
            out["prompt_encrypted"] = True
        if self.group:
            out["group"] = self.group
        if self.tokens:
            out["tokens"] = self.tokens
        if self.tool_uses:
            out["tool_uses"] = self.tool_uses
        if self.duration_ms:
            out["duration_ms"] = self.duration_ms
        return out


#: Backwards-compatible alias kept for callers and tests that imported the Codex name.
CodexSubagent = DiscoveredSubagent

from dodaios.agent_chat.subagent_events import SUBAGENT_CAPABILITIES  # noqa: E402

#: Coding-agent runners whose sub-agent transcripts can be discovered on disk.
SUBAGENT_DISCOVERY_RUNNERS: Final[frozenset[str]] = frozenset(
    runner for runner, cap in SUBAGENT_CAPABILITIES.items() if cap.get("disk_discovery")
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
            homes.append(agent_accounts.config_dir_for("codex", account_id))
        homes.extend(
            agent_accounts.config_dir_for("codex", account.id)
            for account in agent_accounts.list_accounts("codex")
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


def _rollouts_since(homes: Iterable[Path], since_ms: int) -> Iterator[tuple[Path, os.stat_result]]:
    """Reuse directory metadata where the OS supplies it, newest files first."""
    start = datetime.fromtimestamp(max(0, since_ms) / 1000, UTC).date() - timedelta(days=1)
    today = datetime.now(UTC).date() + timedelta(days=1)
    opened = 0
    for home in homes:
        for delta in range(min(60, (today - start).days + 1)):
            day = today - timedelta(days=delta)
            folder = home / "sessions" / day.strftime("%Y/%m/%d")
            try:
                with os.scandir(folder) as entries:
                    matches = [
                        e
                        for e in entries
                        if e.name.startswith("rollout-") and e.name.endswith(".jsonl")
                    ]
            except FileNotFoundError:
                continue  # Most days have no directory.
            except OSError as exc:
                log.debug("Session folder unavailable: %s", type(exc).__name__)
                continue
            for entry in sorted(matches, key=lambda e: e.name, reverse=True):
                if opened >= _MAX_FILES:
                    return
                try:
                    stat = entry.stat()
                except OSError as exc:
                    log.debug("Session file unavailable: %s", type(exc).__name__)
                    continue
                opened += 1
                yield Path(entry.path), stat


def _first_line(path: Path, stat: os.stat_result) -> dict[str, Any] | None:
    key = str(path)
    stamp = _stamp(stat)
    with _CACHE_LOCK:
        cached = _HEADER_CACHE.get(key)
        if cached is not None and stamp == cached[0]:
            _HEADER_CACHE.move_to_end(key)
            return cached[1]
    try:
        with path.open("rb") as handle:
            line = handle.readline()
    except OSError as exc:
        log.debug("Session header unavailable: %s", type(exc).__name__)
        return None
    if not line.endswith(b"\n"):
        return None
    try:
        obj = json.loads(line.decode("utf-8", errors="replace"))
    except ValueError:  # a non-JSON first line is not a session header
        return None
    if not isinstance(obj, dict) or obj.get("type") != "session_meta":
        return None
    # Do not keep full instructions from unrelated sessions in the LRU.
    payload = obj.get("payload")
    if not isinstance(payload, dict):
        return None
    parent, nickname, role, agent_path = _codex_subagent_meta(payload)
    obj = {
        "type": "session_meta",
        "timestamp": obj.get("timestamp"),
        "_version": stamp[2:],
        "payload": {
            "id": payload.get("id"),
            "timestamp": payload.get("timestamp"),
            "agent_nickname": nickname,
            "agent_role": role,
            "agent_path": agent_path,
            "parent_thread_id": parent,
            "subagent_history_start_ordinal": payload.get("subagent_history_start_ordinal"),
            "subagent_prompt": _spawn_prompt(payload) if parent else "",
        },
    }
    with _CACHE_LOCK:
        _HEADER_CACHE[key] = (stamp, obj)
        _HEADER_CACHE.move_to_end(key)
        while len(_HEADER_CACHE) > _MAX_HEADER_CACHE:
            _HEADER_CACHE.popitem(last=False)
    return obj


@lru_cache(maxsize=1)
def _header_readers() -> ThreadPoolExecutor:
    # First-time opens can wait on storage. Share a small bound across all
    # discovery requests and leave the main chat's worker pool available.
    return ThreadPoolExecutor(max_workers=4, thread_name_prefix="subagent-header")


def _headers(
    files: list[tuple[Path, os.stat_result]],
) -> Iterator[tuple[Path, dict[str, Any]]]:
    missing: list[tuple[Path, os.stat_result]] = []
    headers: dict[Path, dict[str, Any]] = {}
    with _CACHE_LOCK:
        for path, stat in files:
            entry = _HEADER_CACHE.get(str(path))
            if entry is not None and entry[0] == _stamp(stat):
                _HEADER_CACHE.move_to_end(str(path))
                headers[path] = entry[1]
            else:
                missing.append((path, stat))
    results: Iterator[dict[str, Any] | None]
    if len(missing) < 8:
        results = (_first_line(path, stat) for path, stat in missing)
    else:
        results = _header_readers().map(
            _first_line, (p for p, _ in missing), (s for _, s in missing)
        )
    for (path, _), meta in zip(missing, results, strict=True):
        if meta:
            headers[path] = meta
    # Always prefer the active account, including when a secondary copy was
    # already cached and the active account's file has just changed.
    for path, _ in files:
        if path in headers:
            yield path, headers[path]


def _direct_child(
    files: Iterable[tuple[Path, os.stat_result]],
    parent: str,
    target: str,
) -> tuple[Path, dict[str, Any]] | None:
    """Verify every parent edge before opening a selected transcript.

    The file name is only a hint. Headers establish identity and ancestry.
    A nonstandard file name falls back to the normal bounded tree walk.
    """
    available = iter(files)
    checked: list[tuple[Path, os.stat_result]] = []
    child_id = target
    selected: tuple[Path, dict[str, Any]] | None = None
    for _ in range(_MAX_DEPTH):
        if not child_id or child_id == parent:
            break
        suffix = f"-{child_id}.jsonl"
        candidate = next((f for f in checked if f[0].name.endswith(suffix)), None)
        if candidate is None:
            for entry in available:
                checked.append(entry)
                if entry[0].name.endswith(suffix):
                    candidate = entry
                    break
        if candidate is None:
            return None
        meta = _first_line(*candidate)
        payload = meta.get("payload") if meta else None
        if not meta or not isinstance(payload, dict) or payload.get("id") != child_id:
            return None
        selected = selected or (candidate[0], meta)
        child_id = _codex_subagent_meta(payload)[0]
        if child_id == parent:
            return selected
    return None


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
    raw_payload = obj.get("payload")
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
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
        raw_action = payload.get("action")
        action: dict[str, Any] = raw_action if isinstance(raw_action, dict) else {}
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
    key: _CacheKey, start: int, stamp: _FileStamp, thread_id: str
) -> _RolloutCacheEntry | None:
    with _CACHE_LOCK:
        if not key[2]:
            full = _ROLLOUT_CACHE.get((key[0], key[1], True))
            if full and (full.stamp, full.start, full.thread_id) == (stamp, start, thread_id):
                return full
        hit = _ROLLOUT_CACHE.get(key)
        if hit is None or hit.start != start or hit.thread_id != thread_id:
            return None
        _ROLLOUT_CACHE.move_to_end(key)
        if hit.stamp == stamp:
            return hit
        # A growing transcript can resume. A truncation, in-place rewrite
        # of equal size or replacement at the same path must start over.
        if stamp[:2] == hit.stamp[:2] and stamp[-1] > hit.stamp[-1]:
            return hit
        return None


def _store_rollout_cache(key: _CacheKey, entry: _RolloutCacheEntry) -> None:
    with _CACHE_LOCK:
        _ROLLOUT_CACHE[key] = entry
        _ROLLOUT_CACHE.move_to_end(key)
        while len(_ROLLOUT_CACHE) > _MAX_ROLLOUT_CACHE:
            _ROLLOUT_CACHE.popitem(last=False)


def _spawn_prompt(payload: dict[str, Any]) -> str:
    """Only explicit launch fields can supply a task without a history boundary."""
    source = payload.get("source")
    sub = source.get("subagent") if isinstance(source, dict) else None
    spawn = sub.get("thread_spawn") if isinstance(sub, dict) else None
    if isinstance(spawn, dict):
        fields = {k: spawn.get(k) for k in ("prompt", "message", "task", "items")}
        prompt = extract_spawn_meta(fields)["prompt"]
        if prompt:
            return str(prompt)
    for key in ("subagent_prompt", "agent_prompt"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


_AGENT_MESSAGE_PAYLOAD_RE: Final = re.compile(r"(?:^|\n)Payload:\s*\r?\n?", re.IGNORECASE)


def _agent_message_assignment(payload: dict[str, Any]) -> tuple[str, bool]:
    """Extract the task prompt or encrypted-payload flag from a Codex ``agent_message``."""
    content = payload.get("content")
    has_encrypted = False
    texts: list[str] = []
    if isinstance(content, str):
        texts.append(content)
    elif isinstance(content, list):
        for part in content:
            if not isinstance(part, dict):
                continue
            ptype = part.get("type")
            if ptype == "encrypted_content":
                has_encrypted = True
            elif ptype in ("input_text", "text") and isinstance(part.get("text"), str):
                texts.append(part["text"])
    combined = "\n".join(t for t in texts if t).strip()
    match = _AGENT_MESSAGE_PAYLOAD_RE.search(combined)
    if match:
        body = combined[match.end() :].strip()
        if body:
            return body, False
        if has_encrypted:
            return "", True
        return "", False
    if has_encrypted and not combined:
        return "", True
    if combined and not combined.startswith("Message Type:"):
        return combined, False
    return "", has_encrypted


def _assignment(obj: dict[str, Any]) -> str:
    payload = obj.get("payload")
    if not isinstance(payload, dict):
        return ""
    if obj.get("type") == "event_msg" and payload.get("type") == "user_message":
        text = payload.get("message")
        return text.strip() if isinstance(text, str) else ""
    if obj.get("type") == "response_item" and payload.get("role") == "user":
        return _text_parts(payload.get("content"), "input_text", "text").strip()
    return ""


def _apply_lifecycle(obj: dict[str, Any], state: _RolloutCacheEntry) -> None:
    raw_event = obj.get("payload")
    event: dict[str, Any] = raw_event if isinstance(raw_event, dict) else {}
    etype = str(event.get("type") or "")
    if etype == "task_started":
        state.status = "running"
        state.last_text = ""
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


def _apply_rollout_prompt(obj: dict[str, Any], state: _RolloutCacheEntry) -> None:
    if state.prompt:
        return
    raw_payload = obj.get("payload")
    if (
        obj.get("type") == "response_item"
        and isinstance(raw_payload, dict)
        and raw_payload.get("type") == "agent_message"
    ):
        prompt_text, encrypted = _agent_message_assignment(raw_payload)
        if prompt_text:
            state.prompt = prompt_text
            state.prompt_encrypted = False
        elif encrypted:
            state.prompt_encrypted = True
    elif state.start > 0:
        found = _assignment(obj)
        if found:
            state.prompt = found
            state.prompt_encrypted = False


def _apply_rollout_record(
    obj: dict[str, Any], state: _RolloutCacheEntry, include_events: bool
) -> None:
    ordinal = obj.get("ordinal")
    if state.start > 0 and (not isinstance(ordinal, int) or ordinal < state.start):
        return
    _apply_rollout_prompt(obj, state)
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
        _apply_lifecycle(obj, state)
        return
    if obj_type != "response_item":
        return
    if not include_events:
        message = obj.get("payload")
        if isinstance(message, dict) and message.get("role") == "assistant":
            text = _text_parts(message.get("content"), "output_text", "text")
            if text.strip():
                state.last_text = text
        return
    for step in _step_events(obj, state.seen):
        if step["kind"] == "assistant_text":
            state.last_text = str(step["payload"]["text"])
        state.events.append(step)


def _new_state(
    stamp: _FileStamp, start: int, agent: DiscoveredSubagent, cached: _RolloutCacheEntry | None
) -> _RolloutCacheEntry:
    return _RolloutCacheEntry(
        stamp=stamp,
        thread_id=agent.thread_id,
        offset=cached.offset if cached else 0,
        start=start,
        seen=set(cached.seen) if cached else set(),
        status=cached.status if cached else "running",
        last_text=cached.last_text if cached else "",
        model=cached.model if cached else "",
        updated_ms=cached.updated_ms if cached else 0,
        events=list(cached.events) if cached else [],
        prompt=cached.prompt if cached else agent.prompt,
        prompt_encrypted=cached.prompt_encrypted if cached else agent.prompt_encrypted,
    )


def _seek_child(handle: BinaryIO, start: int, size: int) -> int:
    """Find the exact launch record near the tail of a fork with copied history.

    Only the writer's canonical outer envelope is a seek hint. Leave the
    ordinal check in the reducer in place, including on the fallback path.
    A missing boundary, alternate encoding or long child costs a normal read.
    """
    first = handle.tell()
    if start <= 1 or size - first < 256 * 1024:
        return first
    needle = b',"ordinal":' + str(start).encode("ascii") + b',"type":'
    end = size
    floor = max(first, size - 16 * 1024 * 1024)
    while end > floor:
        begin = max(floor, end - 128 * 1024)
        handle.seek(begin)
        chunk = handle.read(min(size - begin, end - begin + 256))
        pos = chunk.find(needle)
        while pos >= 0:
            line = chunk.rfind(b"\n", 0, pos) + 1
            if line or begin == first:
                match = _ENVELOPE.match(chunk[line : line + 256])
                if match and int(match[2]) == start:
                    return handle.seek(begin + line)
            pos = chunk.find(needle, pos + 1)
        end = begin
    return handle.seek(first)


def _read_rollout(
    path: Path,
    agent: DiscoveredSubagent,
    start: int,
    include_events: bool,
    version: tuple[int, int, int] | None,
) -> _RolloutCacheEntry | None:
    stat = path.stat()
    key = (str(path), agent.parent_thread_id, include_events)
    stamp = _stamp(stat)
    if version is not None and version != stamp[2:]:
        return None  # The tree and the file snapshot no longer agree. Poll again.
    cached = _lookup_rollout_cache(key, start, stamp, agent.thread_id)
    if cached and cached.stamp == stamp:
        return cached
    with path.open("rb", buffering=128 * 1024) as handle:
        if _stamp(os.fstat(handle.fileno()))[2:] != stamp[2:]:
            return None  # A writer replaced the path between stat and open.
        if cached:
            # Guard against a writer replacing the file in place between polls.
            handle.seek(cached.offset - len(cached.tail))
            if handle.read(len(cached.tail)) != cached.tail:
                handle.seek(0)
                cached = None
        state = _new_state(stamp, start, agent, cached)
        if not state.offset:
            if not handle.readline().endswith(b"\n"):
                return None
            state.offset = _seek_child(handle, start, stat.st_size)
        while state.offset < stat.st_size:
            raw_line = handle.readline(stat.st_size - state.offset)
            if not raw_line.endswith(b"\n"):
                break  # Only consume complete records, including after an append.
            state.offset += len(raw_line)
            if not include_events and _skip_step(raw_line, state):
                continue
            if not any(marker in raw_line for marker in _RELEVANT_LINE_MARKERS):
                continue
            try:
                obj = json.loads(raw_line.decode("utf-8", errors="replace"))
            except ValueError:  # malformed JSON cannot provide an event
                continue
            if isinstance(obj, dict):
                _apply_rollout_record(obj, state, include_events)
        handle.seek(max(0, state.offset - 128))
        state.tail = handle.read(min(128, state.offset))
    _store_rollout_cache(key, state)
    return state


def _needs_response_item(payload: bytes, state: _RolloutCacheEntry) -> bool:
    if payload == b"message":
        return True
    return payload == b"agent_message" and not state.prompt and not state.prompt_encrypted


def _skip_step(raw: bytes, state: _RolloutCacheEntry) -> bool:
    """Only take the timestamp of a large tool result when refreshing the sidebar."""
    envelope = _ENVELOPE.match(raw)
    if envelope:
        if int(envelope[2]) < state.start:
            return True
        kind, payload = envelope[3], envelope[4]
        if kind == b"turn_context" or payload is None:
            return False
        if kind == b"event_msg" and payload in {
            b"task_started", b"task_complete", b"turn_aborted", b"error", b"user_message",
        }:
            return False
        if kind == b"response_item" and _needs_response_item(payload, state):
            return False
        if kind in (b"event_msg", b"response_item"):
            state.updated_ms = max(state.updated_ms, _ms(envelope[1].decode("ascii")))
        return True
    if len(raw) < 4096:
        return False
    head = raw[:512]
    if b'"response_item"' not in head or not _STEP_TYPE.search(head):
        return False
    if state.start > 0:
        ordinal = _ORDINAL.search(head) or _ORDINAL.search(raw[-128:])
        if not ordinal:
            return False
        if int(ordinal[1]) < state.start:
            return True
    stamp = _TIMESTAMP.search(head)
    if not stamp:
        return False
    state.updated_ms = max(state.updated_ms, _ms(stamp[1].decode("ascii")))
    return True


def read_codex_subagent(
    path: Path, meta: dict[str, Any], *, include_events: bool = True
) -> DiscoveredSubagent:
    """Read only the requested projection, sharing the same lifecycle reducer."""
    raw_payload = meta.get("payload")
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
    parent_id, nickname, role, agent_path = _codex_subagent_meta(payload)
    agent = DiscoveredSubagent(
        thread_id=str(payload.get("id") or ""),
        parent_thread_id=parent_id,
        nickname=nickname,
        role=role,
        path=agent_path,
        prompt=_spawn_prompt(payload),
        runner="codex-cli",
        started_ms=_ms(payload.get("timestamp")) or _ms(meta.get("timestamp")),
    )
    try:
        start = int(payload.get("subagent_history_start_ordinal") or 0)
    except (TypeError, ValueError):
        return agent  # No trustworthy boundary for inherited context.
    try:
        state = _read_rollout(path, agent, start, include_events, meta.get("_version"))
    except OSError as exc:
        log.debug("Session steps unavailable: %s", type(exc).__name__)
        return agent
    if state:
        agent.model = state.model
        agent.updated_ms = state.updated_ms
        agent.status = state.status
        agent.summary = state.last_text
        agent.prompt = state.prompt
        agent.prompt_encrypted = state.prompt_encrypted and not state.prompt
        if include_events:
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
    roots = homes if homes is not None else codex_homes()
    if thread_id:
        selected = _direct_child(_rollouts_since(roots, since_ms), parent_thread_id, thread_id)
        if selected:
            return [read_codex_subagent(*selected, include_events=include_events)]
    files = list(_rollouts_since(roots, since_ms))
    children: dict[str, list[tuple[Path, dict[str, Any]]]] = {}
    indexed: set[str] = set()
    for path, meta in _headers(files):
        payload = meta["payload"]
        child_id = str(payload.get("id") or "")
        if not child_id or child_id in indexed:
            continue
        indexed.add(child_id)
        parent = payload["parent_thread_id"]
        if parent:
            children.setdefault(parent, []).append((path, meta))
    out: list[DiscoveredSubagent] = []

    visited = {parent_thread_id}

    def walk(parent: str, depth: int) -> None:
        if depth > _MAX_DEPTH:
            return
        for path, meta in sorted(children.get(parent, []), key=lambda row: row[0].name):
            child = str(meta["payload"]["id"])
            if child in visited:
                continue
            visited.add(child)
            if not thread_id or child == thread_id:
                out.append(read_codex_subagent(path, meta, include_events=include_events))
            if not thread_id or not out:
                walk(child, depth + 1)
            if thread_id and out:
                return

    walk(parent_thread_id, 0)
    return out


def _known_summaries(
    homes: list[Path], parent: str, since: int, targets: tuple[str, ...]
) -> list[DiscoveredSubagent]:
    """Resolve recent launches in one directory walk while discovery fills older rows.

    This is supplemental. Leave nonstandard names and nested launches to
    the full tree walk. A matching filename alone never establishes parentage.
    """
    pending = {key for key in targets if _THREAD_ID.fullmatch(key)}
    found: dict[str, DiscoveredSubagent] = {}
    for path, stat in _rollouts_since(homes, since):
        if not pending:
            break
        key = next((key for key in pending if path.name.endswith(f"-{key}.jsonl")), None)
        if key is None:
            continue
        pending.remove(key)
        meta = _first_line(path, stat)
        if not meta or meta["payload"]["id"] != key:
            continue
        if meta["payload"]["parent_thread_id"] == parent:
            found[key] = read_codex_subagent(path, meta, include_events=False)
    return [found[key] for key in targets if key in found]


def discover_subagents(
    runner: str,
    vendor_session: str,
    *,
    since_ms: int = 0,
    account_id: str | None = None,
    include_events: bool = True,
    thread_id: str | None = None,
    known_threads: tuple[str, ...] = (),
) -> list[DiscoveredSubagent]:
    """Discover sub-agents filed on disk for ``runner`` under ``vendor_session``."""
    if not vendor_session or not supports_subagent_discovery(runner):
        return []
    if known_threads:
        # Runners without a direct index already have their single summary
        # read in flight. Never start another traversal for a speculative read.
        if runner != "codex-cli" or not _THREAD_ID.fullmatch(vendor_session):
            return []
        return _known_summaries(codex_homes(account_id), vendor_session, since_ms, known_threads)
    if runner == "codex-cli":
        return codex_subagents(
            vendor_session,
            since_ms=since_ms,
            homes=codex_homes(account_id or None),
            include_events=include_events,
            thread_id=thread_id,
        )
    from dodaios.agent_chat import subagent_discovery

    if runner == "agy-cli":
        return subagent_discovery.agy_subagents(
            vendor_session,
            roots=subagent_discovery.agy_roots(account_id or None),
            include_events=include_events,
            thread_id=thread_id,
        )
    if runner == "opencode-cli":
        return subagent_discovery.opencode_subagents(
            vendor_session, include_events=include_events, thread_id=thread_id
        )
    if runner in {"claude-cli", "glm-cli"}:
        from dodaios.agent_chat import subagent_discovery_extra

        return subagent_discovery_extra.claude_subagents(
            vendor_session,
            homes=subagent_discovery_extra.claude_homes(account_id or None),
            runner=runner,
            include_events=include_events,
            thread_id=thread_id,
        )
    if runner == "kimi-cli":
        from dodaios.agent_chat import subagent_discovery_extra

        return subagent_discovery_extra.kimi_subagents(
            vendor_session,
            homes=subagent_discovery_extra.kimi_homes(account_id or None),
            include_events=include_events,
            thread_id=thread_id,
        )
    if runner == "grok-cli":
        return subagent_discovery.grok_subagents(
            vendor_session,
            homes=subagent_discovery.grok_homes(account_id or None),
            include_events=include_events,
            thread_id=thread_id,
        )
    return []
