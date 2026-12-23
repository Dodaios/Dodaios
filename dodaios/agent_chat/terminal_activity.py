"""Per-turn terminal activity from provider receipts and bounded output snapshots."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

from dodaios.agent_chat.activity_recovery import preview_text
from dodaios.agent_chat.events import make_event

_TAIL = 4096
_ID = re.compile(r"[\w.-]{1,160}")
_TERMINAL = {
    "completed": "finished",
    "failed": "failed",
    "timed_out": "timeout",
    "timeout": "timeout",
    "killed": "cancelled",
    "lost": "unknown",
    "exited": "finished",
    "already_exited": "finished",
    "cancelled": "cancelled",
    "canceled": "cancelled",
}


_LIVE = {"paused": "paused", "pending": "queued", "queued": "queued", "waiting": "waiting"}
_TOOL_STATUS = {
    **_LIVE, "timed_out": "timeout", "timeout": "timeout", "cancelled": "cancelled",
    "canceled": "cancelled", "halted": "cancelled", "interrupted": "cancelled",
}


def exit_fields(code: Any) -> dict[str, int]:
    return {"exit_code": code} if type(code) is int else {}


def _preview_text(text: str) -> str:
    # Preserve the label when a credential straddles the visible tail.
    return preview_text(text[-(_TAIL + 1024):], _TAIL)


def terminal_fields(raw: Any) -> dict[str, Any]:
    """Only copy explicitly reported terminal metadata into a tool event."""
    if not isinstance(raw, dict):
        return {}
    fields: dict[str, Any] = {}
    status = _TOOL_STATUS.get(str(raw.get("status", "")).lower())
    if status:
        fields["status"] = status
    if raw.get("truncated") is True:
        fields["truncated"] = True
    stderr = raw.get("stderr")
    if isinstance(stderr, str) and stderr:
        fields["stderr"] = _preview_text(stderr)
        if len(stderr) > _TAIL:
            fields["truncated"] = True
    return fields


def _without_preview(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if k not in ("output", "stderr")}


def task_details(raw: dict[str, Any]) -> dict[str, Any]:
    """Keep process snapshots small because other tasks travel in the same list."""
    fields = terminal_fields(raw)
    if fields.get("status") not in _LIVE:
        fields.pop("status", None)
    if raw.get("status") == "running":
        fields["status"] = "running"
    text = raw.get("output")
    if isinstance(text, str) and text:
        fields["output"] = _preview_text(text)
        if len(text) > _TAIL:
            fields["truncated"] = True
    percent = raw.get("percent")
    if isinstance(percent, int | float) and not isinstance(percent, bool) and 0 <= percent <= 100:
        fields["progress"] = percent
    waiting = raw.get("waiting_for")
    if isinstance(waiting, str) and waiting:
        fields["waiting_for"] = preview_text(waiting, 160)
    return fields


def _preview_metadata(meta: dict[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = {}
    pid = meta.get("pid")
    if type(pid) is int and pid > 0:
        data["pid"] = pid
    cwd = meta.get("cwd")
    if isinstance(cwd, str) and cwd:
        data["cwd"] = preview_text(cwd[:1024], 1024)
    percent = meta.get("percent")
    if (
        isinstance(percent, int | float)
        and not isinstance(percent, bool)
        and 0 <= percent <= 100
    ):
        data["progress"] = percent
    return data


@dataclass
class TerminalActivity:
    """One tracker per translated turn. A tool returning is not evidence of process exit."""

    _active: dict[str, dict[str, Any]] = field(default_factory=dict)
    _ended: set[str] = field(default_factory=set)
    _tails: dict[str, str] = field(default_factory=dict, repr=False)
    _sent: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict)
    _task_sent: dict[str, float] = field(default_factory=dict)

    def preview(
        self,
        turn_id: str,
        call_id: str,
        output: Any,
        *,
        delta: bool = False,
        metadata: Any = None,
    ) -> list[dict[str, Any]]:
        if not call_id:
            return []
        text = output[-(_TAIL + 1024):] if isinstance(output, str) else ""
        if delta:
            text = self._tails[call_id] = (self._tails.get(call_id, "") + text)[-(_TAIL + 1024):]
        meta = metadata if isinstance(metadata, dict) else {}
        data = terminal_fields(meta)
        if len(text) > _TAIL:
            data["truncated"] = True
        data.update(_preview_metadata(meta))
        now = time.monotonic()
        previous = self._sent.get(call_id)
        if str(meta.get("status", "")).lower() in {"running", "in_progress", "active"}:
            if previous and previous[1].get("status") in _LIVE:
                data["status"] = "running"
        if not text and not data:
            return []
        changed = previous and "status" in data and previous[1].get("status") != data["status"]
        if previous and not changed and now - previous[0] < 0.25:
            return []
        data.update(turn_id=turn_id, call_id=call_id)
        if text:
            data["output"] = _preview_text(text)
        if previous and previous[1] == data:
            return []
        self._sent[call_id] = (now, data)
        return [make_event("tool_output", data)]

    def clear(self, call_id: str) -> None:
        self._tails.pop(call_id, None)
        self._sent.pop(call_id, None)

    def receipt(
        self,
        turn_id: str,
        call_id: str,
        task_id: Any,
        status: Any,
        *,
        label: str = "",
        code: Any = None,
        pid: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        if (
            not isinstance(task_id, str)
            or not _ID.fullmatch(task_id)
            or task_id in self._ended
        ):
            return []
        payload: dict[str, Any] = {"turn_id": turn_id}
        details = task_details(metadata or {})
        current = self._active.get(task_id)
        if current is not None and isinstance(status, str) and status in _TERMINAL:
            del self._active[task_id]
            self._ended.add(task_id)
            self._task_sent.pop(task_id, None)
            outcome = _TERMINAL[status]
            if outcome == "finished" and type(code) is int and code != 0:
                outcome = "failed"
            payload["ended"] = [
                {**details, "id": task_id, "status": outcome, **exit_fields(code)}
            ]
        elif not self._live(task_id, str(status), current, label, call_id, pid, details):
            return []
        # Replay retains the last output on unchanged rows. Never duplicate every
        # active process log in each new sibling's durable snapshot.
        payload["tasks"] = [
            row if key == task_id else _without_preview(row) for key, row in self._active.items()
        ]
        return [make_event("background_tasks", payload)]

    def _live(
        self, task_id: str, status: str, current: dict[str, Any] | None, label: str,
        call_id: str, pid: Any, details: dict[str, Any],
    ) -> bool:
        if status != "running" and status not in _LIVE:
            return False
        if not current and not label:
            return False
        row: dict[str, Any] = dict(current) if current else {
            "id": task_id, "kind": "shell", "text": preview_text(label[:200], 200),
            **({"call_id": call_id} if call_id else {}),
        }
        row.update(details)
        if status in _LIVE:
            row["status"] = _LIVE[status]
        else:
            row.pop("status", None)
            row.pop("waiting_for", None)
        if type(pid) is int and pid > 0:
            row["pid"] = pid
        if row == current:
            return False
        now = time.monotonic()
        if current and row.get("status") == current.get("status"):
            if now - self._task_sent.get(task_id, -1.0) < 0.25:
                return False
            self._task_sent[task_id] = now
        self._active[task_id] = row
        return True

    def process_result(
        self,
        turn_id: str,
        call_id: str,
        name: str,
        raw: Any,
        label: str,
    ) -> list[dict[str, Any]]:
        """Native terminal and process tools expose session handles, not OS process IDs."""
        if name not in {"terminal", "exec", "process", "process_manage", "execute"}:
            return []
        if isinstance(raw, str) and raw.startswith("{") and len(raw) <= 65536:
            try:
                raw = json.loads(raw)
            except (ValueError, RecursionError):
                return []  # Plain command output is not a structured receipt.
        if not isinstance(raw, dict):
            return []
        details = raw.get("details")
        info = details if isinstance(details, dict) else raw
        status = info.get("status")
        task_id = info.get("session_id") or info.get("sessionId")
        if info.get("yielded_session_id"):
            task_id, status = info["yielded_session_id"], "running"
        elif info.get("output") == "Background process started":
            status = "running"
        return self.receipt(
            turn_id,
            call_id,
            task_id,
            status,
            label=label if name not in {"process", "process_manage"} else "",
            code=info.get("exit_code", info.get("exitCode")),
            pid=info.get("pid"),
            metadata=info if name in {"process", "process_manage"} else None,
        )
