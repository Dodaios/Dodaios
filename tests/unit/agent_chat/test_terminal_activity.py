"""Synthetic protocol fixtures and timing for live terminal activity."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.runner_cli.agy import _AgyState, translate_agy_line
from dodaios.agent_chat.runner_cli.codex import _CodexState, translate_codex_line
from dodaios.agent_chat.runner_cli.codex_cloud_ws import _CodexCloudWsClient
from dodaios.agent_chat.runner_cli.cursor import _CursorState, translate_cursor_line
from dodaios.agent_chat.runner_cli.kimi import _KimiState, translate_kimi_line
from dodaios.agent_chat.runner_cli.opencode import _OpenCodeState, translate_opencode_line
from dodaios.agent_chat.terminal_activity import TerminalActivity
from dodaios.agent_runtimes.acp import AcpTurn


class _Sink:
    turn_id = "t"
    session = SimpleNamespace(model="")

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)


def test_kimi_shell_receipts_and_terminal_status() -> None:
    st = _KimiState("t")

    def tool(name: str, cid: str, result: str) -> list[dict[str, Any]]:
        call = {"id": cid, "function": {"name": name, "arguments": "{}"}}
        translate_kimi_line({"role": "assistant", "tool_calls": [call]}, st)
        events = translate_kimi_line({"role": "tool", "tool_call_id": cid, "content": result}, st)
        return [event["payload"] for event in events if event["kind"] == "background_tasks"]

    launch = (
        "task_id: b1\npid: 12\ndescription: Tests\nstatus: running\nautomatic_notification: true\n"
    )
    assert not tool("Read", "read", launch)
    assert not tool("Bash", "ordinary", "log\n" + launch)
    assert tool("Bash", "first", launch) == [
        {
            "turn_id": "t",
            "tasks": [
                {"id": "b1", "text": "Tests", "kind": "shell", "pid": 12, "call_id": "first"}
            ],
        }
    ]
    assert not tool("Bash", "repeat", launch)
    assert len(tool("Bash", "second", launch.replace("b1", "b2"))[0]["tasks"]) == 2
    assert not tool("TaskOutput", "query", "task_id: b1\nstatus: running\n\nstatus: failed")
    end = tool(
        "TaskOutput",
        "finish",
        "retrieval_status: success\ntask_id: b1\nstatus: failed\nexit_code: 3",
    )[0]
    assert end["ended"] == [{"id": "b1", "status": "failed", "exit_code": 3}]
    assert [row["id"] for row in end["tasks"]] == ["b2"]
    assert not tool("Bash", "stale", launch)
    assert (
        tool("TaskStop", "stop", "task_id: b2\nstatus: killed\nreason: stopped")[0]["tasks"] == []
    )


def test_parallel_output_is_redacted_bounded_and_throttled(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.agent_chat import terminal_activity

    now = 1.0
    monkeypatch.setattr(terminal_activity, "time", SimpleNamespace(monotonic=lambda: now))
    stream = TerminalActivity()
    for i in range(40):
        text = "testing\n" * 5000 + "api_key=abcdefghijklmno\n"
        payload = stream.preview("t", str(i), text, delta=True)[0]["payload"]
        assert "abcdefghijklmno" not in payload["output"]
        assert len(payload["output"]) <= 4096
        assert not stream.preview("t", str(i), "tail", delta=True)
    now += 1
    data = stream.preview("t", "1", "end", delta=True, metadata={"percent": 24, "pid": 34})[0][
        "payload"
    ]
    assert data["output"].endswith("tailend")
    assert data["progress"] == 24 and data["pid"] == 34
    assert not stream.preview("t", "bad", "", metadata={"percent": 200, "pid": True})


def test_foreground_command_updates_are_not_detachment_receipts() -> None:
    state = _CodexState("t")
    item = {"type": "command_execution", "id": "c", "command": "test", "cwd": "src"}
    start = translate_codex_line({"type": "item.started", "item": item}, state)
    assert start[0]["payload"]["input"]["cwd"] == "src"
    update = translate_codex_line(
        {"type": "item.updated", "item": dict(item, aggregated_output="one")}, state
    )
    assert [e["kind"] for e in update] == ["tool_output"]
    assert update[0]["payload"]["output"] == "one"
    finish = translate_codex_line(
        {"type": "item.completed", "item": dict(item, exit_code=7)}, state
    )
    assert finish[0]["payload"]["exit_code"] == 7


async def test_cloud_delta_only_for_known_open_items() -> None:
    sink = _Sink()
    client = _CodexCloudWsClient(None, sink, new_thread=True)
    item = {"type": "commandExecution", "id": "c", "command": "test"}
    method = "item/commandExecution/outputDelta"
    delta = {"itemId": "c", "delta": "output\n"}
    await client._handle_notification(method, delta)
    await client._handle_item_started(item)
    await client._handle_notification(method, delta)
    await client._handle_item_completed(dict(item, exitCode=0))
    await client._handle_notification(method, delta)
    assert [e["kind"] for e in sink.events] == ["tool_call", "tool_output", "tool_result"]
    assert sink.events[-1]["payload"]["exit_code"] == 0


async def test_acp_process_receipt_is_not_tool_return_or_exit() -> None:
    sink = _Sink()
    turn = AcpTurn("t", ".", "test")
    await turn._on_tool_update("tool_call", {"toolCallId": "c", "name": "terminal"}, sink)
    await turn._on_tool_update(
        "tool_call_update", {"toolCallId": "c", "rawOutput": "testing"}, sink
    )
    receipt = {"output": "Background process started", "session_id": "p1", "pid": 98}
    await turn._on_tool_update(
        "tool_call_update", {"toolCallId": "c", "status": "completed", "rawOutput": receipt}, sink
    )
    assert [e["kind"] for e in sink.events] == [
        "tool_call",
        "tool_output",
        "tool_result",
        "background_tasks",
    ]
    assert sink.events[-1]["payload"]["tasks"][0]["id"] == "p1"
    result = {"details": {"sessionId": "p1", "status": "exited", "exitCode": 0}}
    await turn._on_tool_update(
        "tool_call",
        {"toolCallId": "p", "name": "process", "status": "completed", "rawOutput": result},
        sink,
    )
    assert sink.events[-1]["payload"]["ended"] == [
        {"id": "p1", "status": "finished", "exit_code": 0}
    ]


def test_shell_progress_across_stream_shapes() -> None:
    agy = translate_agy_line(
        {
            "event": "step_update",
            "step_update": {
                "step_index": 1,
                "state": "ACTIVE",
                "step_type": "tool",
                "tool_name": "run_command",
                "tool_info": {"output": "testing"},
            },
        },
        _AgyState("t"),
    )
    oc = translate_opencode_line(
        {
            "type": "tool_use",
            "part": {
                "tool": "bash",
                "callID": "c",
                "state": {"status": "running", "metadata": {"output": "testing"}},
            },
        },
        _OpenCodeState("t"),
    )
    cursor = translate_cursor_line(
        {
            "type": "tool_call",
            "call_id": "c",
            "subtype": "started",
            "tool_call": {"shellToolCall": {"result": {"success": {"stdout": "testing"}}}},
        },
        _CursorState("t"),
    )
    for events in [agy, oc, cursor]:
        assert [e["kind"] for e in events] == ["tool_call", "tool_output"]
        assert events[-1]["payload"]["output"] == "testing"


def test_detached_list_recovery_and_timeout_are_scoped_by_task() -> None:
    st = _KimiState("t")

    def query(tool: str, cid: str, body: str) -> list[dict[str, Any]]:
        call = {"id": cid, "function": {"name": tool, "arguments": "{}"}}
        translate_kimi_line({"role": "assistant", "tool_calls": [call]}, st)
        items = translate_kimi_line({"role": "tool", "tool_call_id": cid, "content": body}, st)
        return [e["payload"] for e in items if e["kind"] == "background_tasks"]

    active = "task_id: s1\nkind: process\nstatus: running\ndescription: Tests\npid: 42"
    listing = "active_background_tasks: 2\n" + active + "\n---\n" + active.replace("s1", "s2")
    rows = query("TaskList", "l", listing)
    assert len(rows) == 1
    assert [row["id"] for row in rows[0]["tasks"]] == ["s1", "s2"]
    assert "call_id" not in rows[0]["tasks"][0]
    assert not query("TaskList", "l2", "active_background_tasks: 0\nNo background tasks found.")
    preview = "retrieval_status: timeout\n" + active + "\noutput_truncated: true\n\n[output]\n"
    row = query("TaskOutput", "p", preview + "status: failed\nsecret=abcd12345678")[0]["tasks"][0]
    assert row["truncated"] and "abcd12345678" not in row["output"]
    end = query("TaskOutput", "e", "task_id: s1\nstatus: timed_out\n\n[output]\nlast line")[0]
    assert end["ended"] == [{"id": "s1", "status": "timeout", "output": "last line"}]
    assert [row["id"] for row in end["tasks"]] == ["s2"]


def test_preview_preserves_resumption_and_cumulative_clip() -> None:
    stream = TerminalActivity()
    row = stream.preview("t", "c", "test1 " * 500, delta=True, metadata={"status": "paused"})[0]
    assert row["payload"]["status"] == "paused"
    meta = {"status": "running", "stderr": "warning"}
    updated = stream.preview("t", "c", "test2 " * 500, delta=True, metadata=meta)[0]["payload"]
    assert updated["status"] == "running"
    assert updated["stderr"] == "warning"
    assert updated["truncated"] and len(updated["output"]) == 4096
