"""What a Claude Code pane waits for: the records of its transcript decide.

The rows have the shape Claude Code writes: the start of a background task is
the result of the call that made it, its end is a ``<task-notification>``.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.thread_state import LONG_COMMAND_MS
from dodaios.agentic_ide import task_state
from dodaios.agentic_ide.claude_waits import ClaudeWaits

T0 = 1_790_000_000.0


def _row(kind: str, content: Any, at: float = T0, **fields: Any) -> dict[str, Any]:
    return {
        "type": kind,
        "timestamp": datetime.fromtimestamp(at, UTC).isoformat(),
        "message": {"role": kind, "content": content},
        **fields,
    }


def _use(call_id: str, name: str = "Bash", at: float = T0, **given: Any) -> dict[str, Any]:
    block = {"type": "tool_use", "id": call_id, "name": name, "input": given}
    return _row("assistant", [block], at)


def _result(call_id: str, at: float = T0, **result: Any) -> dict[str, Any]:
    block = {"type": "tool_result", "tool_use_id": call_id, "content": "ok"}
    return _row("user", [block], at, toolUseResult=result)


def _notice(task_id: str, status: str = "") -> str:
    said = f"<status>{status}</status>" if status else "<event>one line</event>"
    return f"<task-notification>\n<task-id>{task_id}</task-id>\n{said}\n</task-notification>"


def _fed(*rows: dict[str, Any]) -> ClaudeWaits:
    waits = ClaudeWaits()
    for row in rows:
        waits.feed(row)
    return waits


def _ms(at: float) -> int:
    return int(at * 1000)


SHELL = (
    _use("c1", command="pytest", description="Run the full test suite"),
    _result("c1", backgroundTaskId="b1"),
)


def test_a_background_shell_runs_until_its_notification_names_a_status() -> None:
    assert _fed(*SHELL).background(_ms(T0)) == ["Run the full test suite"]
    event = {"type": "queue-operation", "operation": "enqueue", "content": _notice("b1")}
    assert _fed(*SHELL, event).background(_ms(T0)) == ["Run the full test suite"]


@pytest.mark.parametrize("status", ["completed", "failed", "stopped", "killed"])
@pytest.mark.parametrize("carrier", ["queue", "user", "attachment"])
def test_every_record_of_a_task_end_counts(status: str, carrier: str) -> None:
    text = _notice("b1", status)
    row = {
        "queue": {"type": "queue-operation", "operation": "enqueue", "content": text},
        "user": _row("user", text),
        "attachment": {
            "type": "attachment",
            "attachment": {"type": "queued_command", "prompt": text},
        },
    }[carrier]
    assert _fed(*SHELL, row).background(_ms(T0)) == []


def test_a_stopped_task_and_an_agents_own_rows_are_left_out() -> None:
    assert _fed(*SHELL, _use("c2", "TaskStop", task_id="b1")).background(_ms(T0)) == []
    inner = [{**row, "isSidechain": True} for row in SHELL]
    assert _fed(*inner).background(_ms(T0)) == []


def test_an_agent_and_a_monitor_are_background_tasks_too() -> None:
    rows = (
        _use("c1", "Agent", description="Review the change", prompt="x"),
        _result("c1", isAsync=True, status="async_launched", agentId="a1"),
        _use("c2", "Monitor", command="while true; do :; done", description="Watch the queue"),
        _result("c2", taskId="m1", timeoutMs=60_000, persistent=False),
        # A to-do entry has a task id as well, and runs nothing.
        _use("c3", "TaskUpdate", taskId="1"),
        _result("c3", success=True, taskId="1"),
    )
    waits = _fed(*rows)
    assert waits.background(_ms(T0)) == ["Review the change", "Watch the queue"]
    # A monitor ends at its time limit without a notification.
    assert waits.background(_ms(T0 + 60)) == ["Review the change"]


def test_a_long_command_is_waited_for_until_it_returns() -> None:
    long = T0 + LONG_COMMAND_MS / 1000
    build = _use("c1", command="npm run build")
    assert _fed(build).commands(_ms(T0 + 1)) == []
    assert _fed(build).commands(_ms(long)) == ["npm run build"]
    assert _fed(build, _result("c1")).commands(_ms(long)) == []
    # The person interrupted it and wrote something else.
    assert _fed(build, _row("user", "Stop, use vite.")).commands(_ms(long)) == []


@pytest.fixture()
def pane(tmp_path, monkeypatch):
    task_state.reset()
    path = tmp_path / "transcript.jsonl"
    monkeypatch.setattr(task_state.agent_transcript, "_claude_file", lambda *_: path)
    term = SimpleNamespace(
        agent="claude", account=None, resume=SimpleNamespace(id="session"),
        process_generation=1, last_submit_at=time.time() - 300, pty_id="pty",
    )  # fmt: skip
    registry = SimpleNamespace(sessions=[SimpleNamespace(id="workspace", terminals=[term])])
    yield term, registry, path
    task_state.reset()


async def _told(pane, rows: list[dict[str, Any]], activity: str) -> list[str]:
    term, registry, path = pane
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    await task_state.refresh(registry)
    return task_state.waiting_on(term, activity)


@pytest.mark.asyncio
async def test_a_pane_waits_for_its_background_work_once_its_message_ended(pane) -> None:
    at = time.time() - 60
    started = [
        _use("c1", at=at, command="pytest", description="Run the full test suite"),
        _result("c1", at=at + 1, backgroundTaskId="b1"),
    ]
    # While the agent goes on beside the task, it works.
    assert await _told(pane, started, "working") == []
    ended = _row("assistant", [{"type": "text", "text": "I wait for the tests."}], at + 2)
    ended["message"]["stop_reason"] = "end_turn"
    assert await _told(pane, [*started, ended], "waiting") == ["Run the full test suite"]
    # A question on the screen counts for more.
    assert task_state.waiting_on(pane[0], "asking") == []
    done = {"type": "queue-operation", "content": _notice("b1", "completed")}
    assert await _told(pane, [*started, ended, done], "waiting") == []


@pytest.mark.asyncio
async def test_a_pane_at_work_waits_for_one_long_command(pane) -> None:
    rows = [_use("c1", at=time.time() - 60, command="npm run build")]
    assert await _told(pane, rows, "working") == ["npm run build"]


def test_a_pane_without_a_readable_record_waits_for_nothing(pane) -> None:
    assert task_state.waiting_on(pane[0], "working") == []
