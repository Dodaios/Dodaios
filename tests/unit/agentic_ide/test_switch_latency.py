"""Switching to a workspace that is already open answers at once.

A switch changes one field in memory. Everything else it used to wait for —
the restore point on disk, every window's copy of the announcement, a fresh
clean of every pane's scrollback, one account-store read per pane — made the
grid come forward tens of milliseconds late with six workspaces open, and later
still whenever a checkpoint already held the store. Each test pins one of those
waits as gone, by structure rather than by a clock.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from dodaios import agent_accounts
from dodaios.agentic_ide import recap_engine, resume_store
from dodaios.agentic_ide import session as ide
from dodaios.agentic_ide.screen import ScreenBuffer
from dodaios.agentic_ide.transcript import Transcript
from dodaios.core.bus import EventBus
from tests.fakes.fake_pty_manager import FakePtyManager


@pytest.fixture(autouse=True)
def clean_registry():
    ide.reset_registry()
    yield
    ide.reset_registry()


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> ide.Registry:
    monkeypatch.setattr(ide, "agent_argv", lambda name: (f"/usr/bin/{name}",))
    reg = ide.Registry(pty_manager=FakePtyManager())
    monkeypatch.setattr(ide, "get_registry", lambda: reg)
    from dodaios.ui.web import agentic_ide_routes

    monkeypatch.setattr(agentic_ide_routes, "get_registry", lambda: reg)
    return reg


async def _two(registry: ide.Registry, tmp_path: Path) -> tuple[ide.Session, ide.Session]:
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    one = await registry.start(str(first), [{"agent": "claude"}] * 2, name="One")
    two = await registry.start(str(second), [{"agent": "claude"}] * 2, name="Two")
    return one, two


# --------------------------------------------------------------------------- #
# The restore point                                                           #
# --------------------------------------------------------------------------- #


async def test_a_switch_answers_while_a_checkpoint_holds_the_store(
    registry: ide.Registry, tmp_path: Path
) -> None:
    """The activity sweep's checkpoint must not stand between a click and the grid."""
    one, _two_ws = await _two(registry, tmp_path)

    async with registry._persist_lock:  # noqa: SLF001 - a checkpoint mid-write
        session = await asyncio.wait_for(registry.activate(one.id), timeout=2)

    assert session is one
    assert registry.session is one
    await registry.restore_point_settled()
    stored = resume_store.load()
    assert stored is not None and stored.active_session_id == one.id


async def test_a_burst_of_switches_owes_one_write_of_the_last(
    registry: ide.Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one, two = await _two(registry, tmp_path)
    await registry.restore_point_settled()
    saves: list[str] = []
    real_write = resume_store._write_locked

    def counting_write(snapshot: resume_store.Snapshot, *args: Any) -> None:
        saves.append(snapshot.active_session_id)
        real_write(snapshot, *args)

    monkeypatch.setattr(resume_store, "_write_locked", counting_write)

    async with registry._persist_lock:  # noqa: SLF001 - held so all five queue up
        for target in (one, two, one, two, one):
            await asyncio.wait_for(registry.activate(target.id), timeout=2)
    await registry.restore_point_settled()

    assert saves == [one.id]
    stored = resume_store.load()
    assert stored is not None and stored.active_session_id == one.id


# --------------------------------------------------------------------------- #
# The announcement                                                            #
# --------------------------------------------------------------------------- #


async def _put_active(app: FastAPI, workspace_id: str, answered: asyncio.Event) -> int:
    """Drive the route at the ASGI level, so "answered" means the body was sent."""
    body = json.dumps({"id": workspace_id}).encode()
    delivered = False
    status: list[int] = []

    async def receive() -> dict[str, Any]:
        nonlocal delivered
        if delivered:
            await asyncio.Event().wait()  # the client never hangs up
        delivered = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: Any) -> None:
        if message["type"] == "http.response.start":
            status.append(message["status"])
        elif message["type"] == "http.response.body" and not message.get("more_body"):
            answered.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "PUT",
        "scheme": "http",
        "path": "/api/agentic-ide/workspaces/active",
        "raw_path": b"/api/agentic-ide/workspaces/active",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", b"application/json")],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
        "app": app,
    }
    await app(scope, receive, send)
    return status[0]


async def test_the_switch_answers_before_the_other_windows_are_told(
    registry: ide.Registry, tmp_path: Path
) -> None:
    """A window that is slow to take the event must not hold the switch up."""
    from dodaios.ui.web.agentic_ide_routes import router

    one, _two_ws = await _two(registry, tmp_path)
    app = FastAPI()
    app.include_router(router)
    bus = EventBus()
    released = asyncio.Event()
    heard: list[str] = []

    async def slow_window(event: Any) -> None:
        heard.append(type(event).__name__)
        await released.wait()

    bus.subscribe_all(slow_window)
    app.state.bus = bus
    answered = asyncio.Event()

    call = asyncio.create_task(_put_active(app, one.id, answered))
    await asyncio.wait_for(answered.wait(), timeout=2)
    assert registry.session is one

    released.set()
    assert await asyncio.wait_for(call, timeout=2) == 200
    # Still told, in the order a badge and then a grid expect it.
    assert heard == ["AgenticIdeCodingModeChanged", "AgenticIdeWorkspaceChanged"]
    await registry.restore_point_settled()


# --------------------------------------------------------------------------- #
# The state the answer carries                                                #
# --------------------------------------------------------------------------- #


def test_a_still_pane_is_cleaned_once_not_on_every_read(monkeypatch: pytest.MonkeyPatch) -> None:
    walks = 0
    real_history = ScreenBuffer.history

    def counting_history(self: ScreenBuffer) -> list[str]:
        nonlocal walks
        walks += 1
        return real_history(self)

    monkeypatch.setattr(ScreenBuffer, "history", counting_history)
    transcript = Transcript(cols=40, rows=4)
    transcript.feed("first\r\nsecond\r\nthird\r\nfourth\r\nfifth\r\n")

    first = transcript.lines()
    first.append("a caller's own change")
    again = transcript.lines()

    assert walks == 1
    assert again == ["first", "second", "third", "fourth", "fifth"]

    transcript.feed("sixth\r\n")
    assert transcript.lines()[-1] == "sixth"
    transcript.resize(30, 4)
    transcript.lines()
    transcript.clear()
    assert transcript.lines() == []
    assert walks == 4


async def test_a_workspace_state_reads_the_account_store_once_not_per_pane(
    registry: ide.Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seat = agent_accounts.create_account("claude", "Work seat")
    workspace = await registry.start(
        str(tmp_path), [{"agent": "claude", "account": seat.id}] * 8
    )
    assert {t.account for t in workspace.terminals} == {seat.id}
    reads = 0
    real_read = agent_accounts._read_store  # noqa: SLF001

    def counting_read() -> dict[str, Any]:
        nonlocal reads
        reads += 1
        return real_read()

    monkeypatch.setattr(agent_accounts, "_read_store", counting_read)

    payload = workspace.to_dict()

    assert {t["account_label"] for t in payload["terminals"]} == {"Work seat"}
    # One listing of the accounts (a read per platform), whatever the pane count.
    assert reads <= len(agent_accounts.platforms())


async def test_a_workspace_state_does_not_load_the_config_per_pane(
    registry: ide.Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why a pane has no model summary is the recap poll's answer, not the state's."""
    workspace = await registry.start(str(tmp_path), [{"agent": "claude"}] * 6)
    for term in workspace.terminals:
        term.status = "live"
    asked = 0

    def counting_enabled() -> bool:
        nonlocal asked
        asked += 1
        return False

    monkeypatch.setattr(recap_engine, "_enabled", counting_enabled)

    workspace.to_dict()
    assert asked == 0

    # The recap poll still gets its reason.
    assert recap_engine.recap_for(workspace.terminals[0]).reason
    assert asked == 1
