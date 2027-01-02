"""A coding agent's long shell line is judged off the loop (ADR-0049).

A script of a few kilobytes takes a tenth of a second and more to read. Checked by the
thread that reads it, not by a clock.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.safety import command_limits
from tests.unit.agent_chat.test_cli_ask_enforced import _look, _turn
from tests.unit.agent_chat.test_turn_prompts import _can_use

#: It names a route of the app, so nothing of it is remembered: every reading counts.
SCRIPT = "python3 - <<'EOF'\n" + "url = base + '/api/tasks'\n" * 60 + "EOF"


@pytest.fixture
def read_on(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The names of the threads that read a long line."""
    names: list[str] = []
    read = command_limits._limits

    def noted(command: str, *rest: Any) -> set[str]:
        if len(command) > 1000:
            names.append(threading.current_thread().name)
        return read(command, *rest)

    monkeypatch.setattr(command_limits, "_limits", noted)
    return names


@pytest.mark.parametrize("ask", [_look, _can_use])
def test_a_question_of_claude_code_is_judged_off_the_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, read_on: list[str], ask: Any
) -> None:
    """What it asks before a call, and what it asks the person."""
    question = ask("Bash", {"command": SCRIPT})
    answers, asked = _turn(monkeypatch, tmp_path, [question], decision="allow_always")
    assert len(answers) == 1 and asked == (["Bash"] if ask is _can_use else [])
    assert read_on and threading.current_thread().name not in read_on


@pytest.mark.parametrize("switched", [False, True])
async def test_the_card_of_a_long_line_is_judged_off_the_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read_on: list[str], switched: bool
) -> None:
    """A switch to Bypass while it is read counts: then there is no card."""
    service = AgentChatService(AgentChatStore(":memory:"))
    session = service.create_session(
        provider="claude-api", cwd=str(tmp_path), permission_mode="default", surface="agent"
    )
    chat, loop = session.session_id, asyncio.get_running_loop()
    reading, go_on = asyncio.Event(), threading.Event()
    read = command_limits.command_limits

    def waits(*line: str) -> frozenset[str]:
        loop.call_soon_threadsafe(reading.set)
        go_on.wait(1)
        return read(*line)

    for module in ("safety.action_policy", "trust.hard_limits"):
        monkeypatch.setattr(f"dodaios.{module}.command_limits", waits)
    shown = service.subscribe(chat)
    asking = asyncio.create_task(
        service._ask(chat, "t1", "c1", "Bash", {"command": SCRIPT}, "a script")
    )
    await asyncio.wait_for(reading.wait(), 20)
    if switched:
        service.store.update_session(chat, permission_mode="bypassPermissions")
    go_on.set()
    if not switched:
        card = await asyncio.wait_for(shown.get(), 20)
        assert card["kind"] == "approval_required" and card["payload"]["rule"]
        service.resolve_approval(chat, card["payload"]["approval_id"], "allow_always")
    assert await asyncio.wait_for(asking, 20) == ("allow" if switched else "allow_always")
    assert shown.empty() is switched and not service.pending_approvals(chat)
    assert read_on and threading.current_thread().name not in read_on
