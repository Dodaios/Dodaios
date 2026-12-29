"""What a tool row shows when the ACP agent sent no input for the call."""

from __future__ import annotations

import asyncio
from typing import Any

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


def _tool_start(update: dict) -> list[dict]:
    turn = AcpTurn(turn_id="t", cwd=".", prompt_text="hi")
    io = _IO()
    frame = {
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {"sessionId": "s", "update": {"sessionUpdate": "tool_call", **update}},
    }
    asyncio.run(turn.on_message(frame, io))
    return [e["payload"] for e in io.events if e.get("kind") == "tool_call"]


def test_a_file_tool_without_input_names_its_file_from_the_location():
    calls = _tool_start({
        "toolCallId": "tc", "title": "write_file: qa_note.txt", "kind": "edit",
        "locations": [{"path": "C:/work/qa_note.txt"}],
    })
    assert calls[0]["name"] == "write_file"
    assert calls[0]["input"] == {"path": "C:/work/qa_note.txt"}


def test_a_tool_with_its_own_input_keeps_it():
    calls = _tool_start({
        "toolCallId": "tc", "title": "tool_search", "kind": "other",
        "rawInput": {"query": "gmail"}, "locations": [{"path": "C:/x"}],
    })
    assert calls[0]["input"] == {"query": "gmail"}
