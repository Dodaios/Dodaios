"""HTTP contract for creating IDE panes directly on a connected computer.

``POST /terminals`` must tell "omitted" (run where the neighbours run) from an
explicit ``null`` (this machine): collapsing the two sent a new pane of a
remote workspace to the wrong place.

The folder is copied to the computer AFTER the answer: a request that waited
for it held the new-workspace dialog on "Copying the folder..." for minutes.
How the copy ended arrives on the bus instead — ``placed`` with what stayed
here, or ``place_failed`` with the reason, and then nothing is left behind.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agentic_ide import remote
from dodaios.agentic_ide import session as session_mod
from dodaios.agentic_ide.session import Registry
from dodaios.computers import remote_os, remote_terminal
from tests.fakes.fake_pty_manager import FakePtyManager


class RemotePool(FakePtyManager):
    """A computer's pool that answers ``run``; ``missing`` fakes absent CLIs."""

    computer_id = "c_1"

    def __init__(self) -> None:
        super().__init__()
        self.missing = ""

    async def run(self, command: str, *, timeout_s: float = 60.0) -> tuple[int, str, str]:
        return 0, self.missing, ""

    async def host(self) -> remote_os.RemoteHost:
        return remote_os.RemoteHost()


@pytest.fixture
def far(monkeypatch: pytest.MonkeyPatch) -> RemotePool:
    pool = RemotePool()
    monkeypatch.setattr(remote_terminal, "pool_for", lambda computer_id: pool)

    async def push_code(_pool: object, folder: Path) -> remote.Placement:
        return remote.Placement("/home/u/jarvis-workspaces/app-1", "f" * 40, (".env",))

    monkeypatch.setattr(remote, "push_code", push_code)
    return pool


class Bus:
    """Records what the routes announce."""

    def __init__(self) -> None:
        self.events: list[Any] = []

    async def publish(self, event: Any) -> None:
        self.events.append(event)

    def said(self, reason: str, timeout_s: float = 5.0) -> Any:
        """The first announcement for ``reason``, waiting for the background copy."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            for event in self.events:
                if event.reason == reason:
                    return event
            time.sleep(0.01)
        raise AssertionError(f"nothing announced {reason!r}: {[e.reason for e in self.events]}")


@pytest.fixture
def client(
    far: RemotePool, monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[tuple[TestClient, Registry, Bus]]:
    from dodaios.agentic_ide import recents
    from dodaios.ui.web import agentic_ide_routes

    store = tmp_path_factory.mktemp("recents") / "recents.json"
    monkeypatch.setattr(recents, "_store_path", lambda: store)
    monkeypatch.setattr(session_mod, "agent_argv", lambda name: (f"/usr/bin/{name}",))
    registry = Registry(pty_manager=FakePtyManager())
    monkeypatch.setattr(session_mod, "get_registry", lambda: registry)
    monkeypatch.setattr(agentic_ide_routes, "get_registry", lambda: registry)
    app = FastAPI()
    app.include_router(agentic_ide_routes.router)
    bus = Bus()
    app.state.bus = bus
    # One event loop for the whole test, so the copy that runs after an answer
    # keeps running instead of dying with a per-request loop.
    with TestClient(app) as http:
        yield http, registry, bus


def _open(client: TestClient, folder: Path, **extra: Any) -> Any:
    return client.post(
        "/api/agentic-ide/session",
        json={"folder": str(folder), "terminals": [{"agent": "claude"}], **extra},
    )


def test_a_workspace_on_a_computer_answers_before_the_copy_and_says_what_stayed_here(
    client: tuple[TestClient, Registry, Bus], far: RemotePool, tmp_path: Path, monkeypatch: Any
) -> None:
    http, registry, bus = client
    gate = threading.Event()

    async def slow_push(_pool: object, folder: Path) -> remote.Placement:
        # Held until the answer is in: a route that waits for the copy never answers.
        await asyncio.to_thread(gate.wait, 10)
        return remote.Placement("/home/u/jarvis-workspaces/app-1", "f" * 40, (".env",))

    monkeypatch.setattr(remote, "push_code", slow_push)
    response = _open(http, tmp_path, computer_id="c_1")
    copied_before_the_answer = gate.is_set()
    gate.set()

    assert response.status_code == 200, response.text
    assert not copied_before_the_answer
    [workspace] = registry.sessions
    assert workspace.terminals[0].computer_id == "c_1"
    placed = bus.said("placed")
    assert placed.session_id == workspace.id
    assert ".env" in placed.message
    assert workspace.terminals[0].remote_folder == "/home/u/jarvis-workspaces/app-1"
    assert workspace.terminals[0].placing == ""


def test_omitted_follows_the_workspace_and_null_means_this_machine(
    client: tuple[TestClient, Registry, Bus], tmp_path: Path
) -> None:
    http, _registry, bus = client
    workspace_id = _open(http, tmp_path, computer_id="c_1").json()["session"]["id"]
    bus.said("placed")

    followed = http.post("/api/agentic-ide/terminals", json={"workspace_id": workspace_id})
    here = http.post(
        "/api/agentic-ide/terminals", json={"workspace_id": workspace_id, "computer_id": None}
    )

    assert followed.status_code == 200 and here.status_code == 200
    assert followed.json()["terminal"]["computer_id"] == "c_1"
    assert here.json()["terminal"]["computer_id"] == ""


def test_a_server_that_cannot_take_the_panes_says_why_and_keeps_nothing(
    client: tuple[TestClient, Registry, Bus], far: RemotePool, tmp_path: Path
) -> None:
    http, registry, bus = client
    far.missing = "missing:Claude Code\n"

    response = _open(http, tmp_path, computer_id="c_1")

    assert response.status_code == 200, response.text
    failed = bus.said("place_failed")
    assert "not installed" in failed.message
    assert registry.sessions == []


def test_a_pane_added_on_a_computer_that_cannot_take_it_goes_again(
    client: tuple[TestClient, Registry, Bus], far: RemotePool, tmp_path: Path
) -> None:
    http, registry, bus = client
    workspace_id = _open(http, tmp_path).json()["session"]["id"]
    far.missing = "missing:Claude Code\n"

    added = http.post(
        "/api/agentic-ide/terminals", json={"workspace_id": workspace_id, "computer_id": "c_1"}
    )

    assert added.status_code == 200, added.text
    assert "not installed" in bus.said("place_failed").message
    [workspace] = registry.sessions
    assert len(workspace.terminals) == 1, "the pane that could never start is gone"
