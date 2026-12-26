"""An ACP agent's ``plan`` update reaches the thread as a list call.

ACP agents report their to-do list as a session update (``sessionUpdate:
"plan"`` with all ``entries``) instead of a tool call. The thread draws the
list as a checklist from a call's input, so each changed list is told as one.
"""

from __future__ import annotations

import asyncio
from typing import Any

from dodaios.agent_chat.events import PLAN_TOOL
from dodaios.agent_runtimes.acp import AcpTurn


class _IO:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def write(self, frame: dict[str, Any]) -> None:
        pass

    async def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    async def ask(self, call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
        return "deny"


def _update(update: dict[str, Any]) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {"sessionId": "s", "update": update},
    }


def _plan(*entries: tuple[str, str]) -> dict[str, Any]:
    return _update(
        {
            "sessionUpdate": "plan",
            "entries": [
                {"content": content, "priority": "medium", "status": status}
                for content, status in entries
            ],
        }
    )


def _text(text: str) -> dict[str, Any]:
    return _update(
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}
    )


def _run(*frames: dict[str, Any]) -> list[dict[str, Any]]:
    turn = AcpTurn(turn_id="t7", cwd=".", prompt_text="hi")
    io = _IO()

    async def go() -> None:
        for frame in frames:
            await turn.on_message(frame, io)

    asyncio.run(go())
    return io.events


def test_a_plan_update_is_told_as_a_list_call():
    events = _run(_plan(("Read the code", "in_progress"), ("Fix the bug", "pending")))
    assert [event["kind"] for event in events] == ["tool_call", "tool_result"]
    call = events[0]["payload"]
    assert call["name"] == PLAN_TOOL
    assert call["call_id"] == "plan-t7-1"
    assert call["input"] == {
        "plan": [
            {"step": "Read the code", "status": "in_progress"},
            {"step": "Fix the bug", "status": "pending"},
        ]
    }
    assert events[1]["payload"]["call_id"] == "plan-t7-1"
    assert not events[1]["payload"]["is_error"]


def test_only_a_changed_list_is_told_again():
    events = _run(
        _plan(("Read the code", "in_progress")),
        _plan(("Read the code", "in_progress")),
        _plan(("Read the code", "completed")),
        _plan(),
    )
    calls = [event["payload"] for event in events if event["kind"] == "tool_call"]
    assert [call["call_id"] for call in calls] == ["plan-t7-1", "plan-t7-2"]
    assert calls[1]["input"]["plan"] == [{"step": "Read the code", "status": "completed"}]


def test_words_written_before_the_list_stay_before_it():
    events = _run(_text("I will plan this first."), _plan(("Read the code", "pending")))
    kinds = [event["kind"] for event in events if event["kind"] != "text_delta"]
    assert kinds == ["assistant_text", "tool_call", "tool_result"]


def test_a_turn_run_twice_tells_its_lists_under_new_ids():
    # The same turn on a second process (a model switch, a recovery) counted
    # its lists from 1 again; the thread kept the first run's checklist.
    ids = []
    for tag in ("aaaaaa", "bbbbbb"):
        turn = AcpTurn(turn_id="t7", cwd=".", prompt_text="hi")
        turn.run = tag
        io = _IO()
        asyncio.run(turn.on_message(_plan(("Read the code", "pending")), io))
        ids += [e["payload"]["call_id"] for e in io.events if e["kind"] == "tool_call"]
    assert ids == ["plan-t7-aaaaaa-1", "plan-t7-bbbbbb-1"]


class _RecordingIO(_IO):
    def __init__(self) -> None:
        super().__init__()
        self.written: list[dict[str, Any]] = []

    async def write(self, frame: dict[str, Any]) -> None:
        self.written.append(frame)


def test_session_info_update_records_native_title_live_and_during_replay():
    seen: list[str] = []
    turn = AcpTurn(turn_id="t8", cwd=".", prompt_text="fix it", on_title=seen.append)
    io = _RecordingIO()

    async def go() -> None:
        # Simulate replay during session/load: titles must still be captured.
        turn._replaying = True  # noqa: SLF001 - test exercises replay path directly
        await turn.on_message(
            _update({"sessionUpdate": "session_info_update", "title": "Fix Login Alignment"}), io
        )
        turn._replaying = False  # noqa: SLF001
        await turn.on_message(
            _update({"sessionUpdate": "session_info_update", "title": "Fix Login Alignment"}), io
        )
        await turn.on_message(
            _update({"sessionUpdate": "session_info_update", "title": "  Renamed   Topic  "}), io
        )

    asyncio.run(go())
    assert turn.cli_title == "Renamed Topic"
    assert seen == ["Fix Login Alignment", "Renamed Topic"]


def test_acp_setup_sets_model_and_thought_level_and_snaps_narrow_ladders():
    turn = AcpTurn(
        turn_id="t9",
        cwd=".",
        prompt_text="check",
        model="gemini-4-carbon",
        effort="xhigh",
        mode="plan",
    )
    io = _RecordingIO()
    session_result = {
        "sessionId": "sid-1",
        "modes": {
            "currentModeId": "default",
            "availableModes": [{"id": "default"}, {"id": "plan"}],
        },
        "configOptions": [
            {
                "id": "model",
                "category": "model",
                "currentValue": "gemini-4-neon",
                "options": [
                    {"value": "gemini-4-neon", "name": "Gemini 4 Neon"},
                    {"value": "gemini-4-carbon", "name": "Gemini 4 Carbon"},
                ],
            },
            {
                "id": "thought_level",
                "category": "thought_level",
                "currentValue": "medium",
                "options": [
                    {"value": "low", "name": "Low"},
                    {"value": "medium", "name": "Medium"},
                    {"value": "high", "name": "High"},
                ],
            },
        ],
    }

    async def go() -> None:
        await turn.on_message({"jsonrpc": "2.0", "id": 2, "result": session_result}, io)
        assert io.written[-1]["method"] == "session/set_config_option"
        assert io.written[-1]["params"] == {
            "sessionId": "sid-1",
            "configId": "model",
            "value": "gemini-4-carbon",
        }
        await turn.on_message({"jsonrpc": "2.0", "id": io.written[-1]["id"], "result": {}}, io)
        assert io.written[-1]["method"] == "session/set_config_option"
        assert io.written[-1]["params"] == {
            "sessionId": "sid-1",
            "configId": "thought_level",
            "value": "high",
        }
        await turn.on_message({"jsonrpc": "2.0", "id": io.written[-1]["id"], "result": {}}, io)
        assert io.written[-1]["method"] == "session/set_mode"
        assert io.written[-1]["params"] == {"sessionId": "sid-1", "modeId": "plan"}
        await turn.on_message({"jsonrpc": "2.0", "id": io.written[-1]["id"], "result": {}}, io)
        assert io.written[-1]["method"] == "session/prompt"

    asyncio.run(go())


def test_acp_tool_call_reads_top_level_name_and_args():
    events = _run(
        _update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "c1",
                "name": "read_file",
                "args": {"Path": "/repo/app.py"},
                "status": "in_progress",
                "kind": "read",
                "title": "File app.py",
            }
        )
    )
    assert len(events) == 1
    assert events[0]["kind"] == "tool_call"
    assert events[0]["payload"]["name"] == "read_file"
    assert events[0]["payload"]["input"] == {"Path": "/repo/app.py"}
    assert events[0]["payload"]["summary"] == "File app.py"
