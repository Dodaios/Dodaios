"""`dodaios actions`: the app-action pair for an agent whose CLI reads no tool server."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from dodaios.agent_chat.app_tools import TOOLS_URL_ENV, TURN_KEY_ENV
from dodaios.cli_ctl.__main__ import app
from dodaios.cli_ctl.client import ASSISTANT, ASSISTANT_CALLER_ENV, CHAT_SESSION_ENV
from dodaios.cli_ctl.reserved import RESERVED_CONTROL_NAMES
from dodaios.core.control_key import turn_key

runner = CliRunner()
PATH = "/api/control/mcp/"


@pytest.fixture(autouse=True)
def _outside_a_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (TURN_KEY_ENV, TOOLS_URL_ENV, ASSISTANT_CALLER_ENV, CHAT_SESSION_ENV):
        monkeypatch.delenv(name, raising=False)


def _reply(text: str, *, failed: bool = False) -> tuple[int, dict]:
    result = {"content": [{"type": "text", "text": text}], "isError": failed}
    return 200, {"jsonrpc": "2.0", "id": 1, "result": result}


def test_actions_is_routed_to_the_control_cli() -> None:
    assert "actions" in RESERVED_CONTROL_NAMES


def test_find_prints_what_the_tool_found(capture_api) -> None:
    capture_api["routes"][("POST", PATH)] = _reply('{"actions": [{"action_id": "a1"}]}')
    result = runner.invoke(app, ["actions", "find", "rename", "chat"])
    assert result.exit_code == 0 and json.loads(result.output) == {"actions": [{"action_id": "a1"}]}
    [call] = capture_api["calls"]
    assert call["body"]["params"] == {
        "name": "find-app-action", "arguments": {"query": "rename chat"},
    }


def test_run_outside_a_thread_needs_yes_because_no_card_can_be_answered(capture_api) -> None:
    capture_api["routes"][("POST", PATH)] = _reply('{"ok": true}')
    refused = runner.invoke(app, ["actions", "run", "a1"])
    assert refused.exit_code == 1 and capture_api["calls"] == []
    preview = runner.invoke(app, ["actions", "run", "a1", "--dry-run"])
    assert preview.exit_code == 0 and capture_api["calls"] == []
    allowed = runner.invoke(app, ["actions", "run", "a1", "--yes", "--params", '{"x": 1}'])
    assert allowed.exit_code == 0
    assert capture_api["calls"][0]["body"]["params"] == {
        "name": "run-app-action", "arguments": {"action_id": "a1", "params": {"x": 1}},
    }


@pytest.mark.parametrize("opened_by_the_assistant", [False, True])
def test_run_in_a_thread_leaves_the_question_to_its_card(
    capture_api, monkeypatch, opened_by_the_assistant: bool
) -> None:
    """Also in a thread that carries the mark of an agent: its tools are that thread's."""
    monkeypatch.setenv(TURN_KEY_ENV, turn_key("made-up", "thread1", "turn1"))
    if opened_by_the_assistant:
        monkeypatch.setenv(ASSISTANT_CALLER_ENV, ASSISTANT)
    capture_api["routes"][("POST", PATH)] = _reply("Tool failed: declined", failed=True)
    result = runner.invoke(app, ["actions", "run", "a1", "--params", "-"], input='{"x": 1}')
    assert len(capture_api["calls"]) == 1 and result.exit_code == 1


def test_a_refused_or_empty_answer_is_an_error(capture_api) -> None:
    for payload in ({"error": {"message": "bad request"}}, {"ok": True}):
        capture_api["routes"][("POST", PATH)] = (200, payload)
        assert runner.invoke(app, ["actions", "find", "x"]).exit_code == 1
    assert runner.invoke(app, ["actions", "run", "a1", "--yes", "--params", "{"]).exit_code == 2


def test_the_assistants_own_cli_tool_still_cannot_use_it(capture_api, monkeypatch) -> None:
    monkeypatch.setenv(ASSISTANT_CALLER_ENV, ASSISTANT)
    assert runner.invoke(app, ["actions", "run", "a1", "--yes"]).exit_code == 1
    assert capture_api["calls"] == []
