"""A Plan turn stops however the agent reports that it left Plan."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_runtimes.acp import AcpTurn

_MODES = {
    "currentModeId": "accept-edits",
    "availableModes": [{"id": "accept-edits"}, {"id": "plan"}],
}


def _mode(value: str) -> list[dict[str, Any]]:
    return [{
        "id": "mode", "category": "mode", "type": "select", "currentValue": value,
        "options": [{"value": "plan", "name": "Plan"}, {"value": "accept-edits", "name": "Code"}],
    }]


async def _plan_turn(set_mode_reply: dict[str, Any]) -> tuple[AcpTurn, Any, list[dict[str, Any]]]:
    sent: list[dict[str, Any]] = []

    async def write(frame: dict[str, Any]) -> None:
        sent.append(frame)

    async def emit(_event: Any) -> None: ...

    io = SimpleNamespace(write=write, emit=emit)
    turn = AcpTurn(turn_id="t", cwd="/w", prompt_text="hi", mode="plan", auto_deny=True)
    turn.opening_frame()
    await turn.on_message({"id": 1, "result": {"protocolVersion": 1}}, io)
    opened = {"sessionId": "s", "modes": _MODES, "configOptions": _mode("accept-edits")}
    await turn.on_message({"id": 2, "result": opened}, io)
    assert sent[-1]["method"] == "session/set_mode"
    await turn.on_message({"id": sent[-1]["id"], **set_mode_reply}, io)
    return turn, io, sent


@pytest.mark.parametrize("update", [
    {"sessionUpdate": "current_mode_update", "currentModeId": "accept-edits"},
    {"sessionUpdate": "config_option_update", "configOptions": _mode("accept-edits")},
])
def test_an_agent_that_leaves_plan_is_cancelled(update: dict[str, Any]) -> None:
    async def go() -> None:
        turn, io, sent = await _plan_turn({"result": {}})
        assert sent[-1]["method"] == "session/prompt"
        await turn.on_message(
            {"method": "session/update", "params": {"sessionId": "s", "update": update}}, io
        )
        assert sent[-1]["method"] == "session/cancel"
        assert turn.status == "error"

    asyncio.run(go())


def test_a_config_update_that_keeps_plan_stops_nothing() -> None:
    async def go() -> None:
        turn, io, sent = await _plan_turn({"result": {}})
        update = {"sessionUpdate": "config_option_update", "configOptions": _mode("plan")}
        await turn.on_message(
            {"method": "session/update", "params": {"sessionId": "s", "update": update}}, io
        )
        assert sent[-1]["method"] == "session/prompt" and turn.status == "done"

    asyncio.run(go())


@pytest.mark.parametrize("error", [{"code": 1, "message": "no"}, "not allowed"])
def test_any_error_reply_to_set_mode_keeps_the_prompt_back(error: Any) -> None:
    async def go() -> None:
        turn, _io, sent = await _plan_turn({"error": error})
        assert "session/prompt" not in [frame["method"] for frame in sent]
        assert turn.status == "error"

    asyncio.run(go())
