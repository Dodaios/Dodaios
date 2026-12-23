"""Per-turn terminal activity from provider receipts and bounded output snapshots."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

from dodaios.agent_chat.events import make_event
from dodaios.core.redact import redact_secrets

_TAIL = 4096
_ID = re.compile(r"[\w.-]{1,160}")
_TERMINAL = {
    "completed": "finished",
    "failed": "failed",
    "timed_out": "failed",
    "killed": "cancelled",
    "lost": "unknown",
    "exited": "finished",
    "already_exited": "finished",
    "cancelled": "cancelled",
    "canceled": "cancelled",
}


def exit_fields(code: Any) -> dict[str, int]:
    return {"exit_code": code} if type(code) is int else {}


@dataclass
class TerminalActivity:
    """One tracker per translated turn. A tool returning is not evidence of process exit."""

    _active: dict[str, dict[str, Any]] = field(default_factory=dict)
    _ended: set[str] = field(default_factory=set)
    _tails: dict[str, str] = field(default_factory=dict, repr=False)
    _sent: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict)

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
        text = output[-_TAIL:] if isinstance(output, str) else ""
        if delta:
            text = self._tails[call_id] = (self._tails.get(call_id, "") + text)[-_TAIL:]
        meta = metadata if isinstance(metadata, dict) else {}
        data: dict[str, Any] = {}
        pid = meta.get("pid")
        if type(pid) is int and pid > 0:
            data["pid"] = pid
        cwd = meta.get("cwd")
        if isinstance(cwd, str) and cwd:
            data["cwd"] = redact_secrets(cwd[:1024])
        percent = meta.get("percent")
        if (
            isinstance(percent, int | float)
            and not isinstance(percent, bool)
            and 0 <= percent <= 100
        ):
            data["progress"] = percent
        if not text and not data:
            return []
        now = time.monotonic()
        previous = self._sent.get(call_id)
        if previous and now - previous[0] < 0.25:
            return []
        data.update(turn_id=turn_id, call_id=call_id, output=redact_secrets(text)[-_TAIL:])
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
    ) -> list[dict[str, Any]]:
        if (
            not call_id
            or not isinstance(task_id, str)
            or not _ID.fullmatch(task_id)
            or task_id in self._ended
        ):
            return []
        payload: dict[str, Any] = {"turn_id": turn_id}
        if status == "running" and label and task_id not in self._active:
            row: dict[str, Any] = {
                "id": task_id,
                "kind": "shell",
                "text": redact_secrets(label[:200]),
                "call_id": call_id,
            }
            if type(pid) is int and pid > 0:
                row["pid"] = pid
            self._active[task_id] = row
        elif task_id in self._active and isinstance(status, str) and status in _TERMINAL:
            del self._active[task_id]
            self._ended.add(task_id)
            outcome = _TERMINAL[status]
            if outcome == "finished" and type(code) is int and code != 0:
                outcome = "failed"
            payload["ended"] = [{"id": task_id, "status": outcome, **exit_fields(code)}]
        else:
            return []
        payload["tasks"] = list(self._active.values())
        return [make_event("background_tasks", payload)]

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
        )
