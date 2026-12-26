"""How a Codex turn ended is Codex's word, not the last tool call's.

A thread that had finished its work read "Failed after 102m" because one look
at the desktop window had timed out near the end (2026-11-30).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import runner_cli
from tests.unit.agent_chat.test_ide_cli_seats import _fake_cli, _turn

_THREAD = "0199d1f0-5a3e-7c21-9b1f-2f4f5f0c7a11"
_TIMED_OUT = {
    "type": "item.completed",
    "item": {
        "id": "item_0",
        "type": "mcp_tool_call",
        "server": "node_repl",
        "tool": "js",
        "arguments": {"code": "look()"},
        "result": {"content": [{"type": "text", "text": "request timed out"}]},
        "status": "failed",
    },
}
_ANSWER = {
    "type": "item.completed",
    "item": {"id": "item_1", "type": "agent_message", "text": "It is in main."},
}


def _run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *lines: dict[str, Any], exit_code: int = 0
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    argv = _fake_cli([{"type": "thread.started", "thread_id": _THREAD}, *lines], exit_code)
    # An empty home: the turn's end also looks there for pictures Codex made.
    env = {**os.environ, "CODEX_HOME": str(tmp_path / "codex-home")}
    plan = runner_cli.CliPlan(argv, env, None, "codex", None)
    _vendor, events = _turn(monkeypatch, tmp_path, "codex-cli", plan, "openai-codex")
    return events, next(ev["payload"] for ev in events if ev["kind"] == "turn_finished")


def test_a_completed_turn_is_done_although_its_last_tool_call_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events, finished = _run(
        monkeypatch, tmp_path, _TIMED_OUT, _ANSWER, {"type": "turn.completed", "usage": {}}
    )
    assert (finished["status"], finished["error"]) == ("done", None)
    # The call itself still says that it failed.
    results = [ev["payload"] for ev in events if ev["kind"] == "tool_result"]
    assert [r["is_error"] for r in results] == [True]
    assert "request timed out" in results[0]["output"]


def test_a_turn_codex_calls_failed_stays_failed_with_codexs_reason(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _events, finished = _run(
        monkeypatch,
        tmp_path,
        _TIMED_OUT,
        {"type": "turn.failed", "error": {"message": "stream disconnected"}},
        exit_code=1,
    )
    assert finished["status"] == "error"
    assert finished["error"] == "stream disconnected"


def test_a_codex_process_that_died_after_a_failed_call_is_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _events, finished = _run(monkeypatch, tmp_path, _TIMED_OUT, exit_code=1)
    assert finished["status"] == "error"
    assert "request timed out" in finished["error"]


def test_only_the_turn_result_settles_a_live_process() -> None:
    state = runner_cli._CodexState(turn_id="turn")
    for event in (
        {"type": "turn.started"},
        _TIMED_OUT,
        _ANSWER,
        {"type": "error", "message": "retry"},
    ):
        runner_cli.translate_codex_line(event, state)
        assert not runner_cli._answer_settled(state)

    runner_cli.translate_codex_line({"type": "turn.completed"}, state)
    assert runner_cli._answer_settled(state)
    runner_cli.translate_codex_line({"type": "turn.started"}, state)
    assert not runner_cli._answer_settled(state)
