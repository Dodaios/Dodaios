"""What a Claude Code pane waits for, read from its transcript.

Claude Code can end its message while background work it started still runs:
a shell, a monitor or an agent. It wakes by itself when that work finishes, so
the pane is neither at work nor done. It can also sit out one long command.
Both are in the transcript as records, not only as words on the screen:

* a background start is the ``toolUseResult`` of the call that made it
  (``backgroundTaskId``, an async agent's ``agentId``, a monitor's ``taskId``);
* its end is a ``<task-notification>`` that names the task and its status;
* an open call is a ``tool_use`` without its ``tool_result``.
"""

from __future__ import annotations

import re
from typing import Any, Final

from dodaios.agent_chat.thread_state import OpenCommands

from . import agent_transcript

_TASK_ID = re.compile(r"<task-id>\s*([^<\s]+)\s*</task-id>")
_STATUS = re.compile(r"<status>\s*\w+\s*</status>")
#: Tools that end a background task; their result brings no notification.
_STOP_TOOLS: Final[frozenset[str]] = frozenset({"TaskStop", "KillShell"})
_MAX_TASKS: Final[int] = 8


class ClaudeWaits:
    """One transcript's open background tasks and calls, fed row by row."""

    def __init__(self) -> None:
        self._commands = OpenCommands()
        #: task id -> what it does, and when it ends at the latest (0: unknown).
        self._tasks: dict[str, tuple[str, int]] = {}
        #: call id -> what the call said it does.
        self._notes: dict[str, str] = {}

    def feed(self, row: dict[str, Any]) -> None:
        if row.get("isSidechain"):
            return
        kind = row.get("type")
        at_ms = agent_transcript._ts_ms(row.get("timestamp")) or 0
        if kind == "queue-operation":
            self._notice(row.get("content"))
        elif kind == "attachment":
            attachment = row.get("attachment")
            if isinstance(attachment, dict):
                self._notice(attachment.get("prompt"))
        elif kind in ("user", "assistant"):
            message = row.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
            for block in blocks if isinstance(blocks, list) else []:
                if not isinstance(block, dict):
                    continue
                if kind == "assistant":
                    self._agent_block(block, at_ms)
                else:
                    self._user_block(block, row.get("toolUseResult"), at_ms)

    def _agent_block(self, block: dict[str, Any], at_ms: int) -> None:
        if block.get("type") != "tool_use":
            self._commands.spoke()
            return
        call_id = str(block.get("id") or "")
        name = str(block.get("name") or "")
        raw = block.get("input")
        given: dict[str, Any] = raw if isinstance(raw, dict) else {}
        self._notes[call_id] = " ".join(
            str(given.get("description") or given.get("command") or name).split()
        )[:160]
        self._commands.started(call_id, name, given, at_ms)
        if name in _STOP_TOOLS:
            self._tasks.pop(str(given.get("task_id") or given.get("shell_id") or ""), None)

    def _user_block(self, block: dict[str, Any], result: Any, at_ms: int) -> None:
        if block.get("type") != "tool_result":
            if not self._notice(block.get("text")):
                # A new message or an interruption: no older call is sat out.
                self._commands.spoke()
            return
        call_id = str(block.get("tool_use_id") or "")
        note = self._notes.pop(call_id, "")
        self._commands.ended(call_id, at_ms)
        if not isinstance(result, dict):
            return
        timeout = result.get("timeoutMs")
        if result.get("backgroundTaskId"):
            self._tasks[str(result["backgroundTaskId"])] = (note, 0)
        elif result.get("isAsync") and result.get("agentId"):
            self._tasks[str(result["agentId"])] = (note, 0)
        elif result.get("taskId") and isinstance(timeout, int):
            # A monitor. One that is not persistent ends by itself.
            ends = 0 if result.get("persistent") else at_ms + timeout
            self._tasks[str(result["taskId"])] = (note, ends)

    def _notice(self, text: Any) -> bool:
        """Take a task's end from a notification; False when ``text`` is none."""
        if not isinstance(text, str) or "<task-notification>" not in text:
            return False
        # A monitor's event names the task without a status: it goes on.
        if _STATUS.search(text):
            for task_id in _TASK_ID.findall(text):
                self._tasks.pop(task_id, None)
        return True

    def background(self, now_ms: int) -> list[str]:
        """The background tasks that still run."""
        return [
            note or task_id
            for task_id, (note, ends) in self._tasks.items()
            if not ends or ends > now_ms
        ][:_MAX_TASKS]

    def commands(self, now_ms: int) -> list[str]:
        """The long commands the agent sits out."""
        return self._commands.waiting_on(now_ms)
