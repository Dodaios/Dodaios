"""A pane's socket is answered first; bookkeeping that nothing on screen needs follows.

The complaint (maintainer, 2026-12): opening a grid workspace, and going back to
an older one, took long enough to notice; it should feel like a native app. A
pane's WebSocket reads nothing from its viewer — no resize, no keystroke — and
sends no handshake until ``Registry.attach`` returns. Three things were awaited
inside that call although nothing the viewer is shown depends on them:

* the repaint nudge's hold. A re-joined pane whose replay cannot stand alone —
  any agent that printed more than its replay keeps, i.e. worked for a few
  minutes — waited ``REPAINT_NUDGE_S`` with the pane one row short before it
  answered. The replay had gone out before the nudge began.
* the save of every open workspace after a pane started. The saves queue on
  one lock, so a grid of sixteen panes starting together answered its sockets
  one save apart.
* a resumed pane's boot, for a CLI that resumes one pane per account at a
  time (``resume_start_limit``). That boot slot was held inside the
  attach until the CLI painted its input line, so the socket stayed silent
  for up to ``READY_TIMEOUT_S`` and the viewer's first resize was read only
  after the agent had booted at the provisional size.

And a fresh grid starts in waves of cold-start slots, so two things that kept
a slot longer than its pane's boot delayed every pane behind it: a slot outlived
its pane's input line by up to a poll interval, and a plain terminal — whose
shell prompt is no agent's input line — held its slot to the ceiling.

Each test holds the slow thing open and checks that the attach answers anyway —
and that the thing still happens afterwards.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agentic_ide import fleet_actions, resume_store
from dodaios.agentic_ide import session as ide
from tests.fakes.fake_pty_manager import FakePtyManager


@pytest.fixture
def pool(monkeypatch: pytest.MonkeyPatch) -> FakePtyManager:
    monkeypatch.setattr(ide, "agent_argv", lambda name: (f"/usr/bin/{name}",))
    monkeypatch.setattr(ide, "COLD_START_SETTLE_S", 0.0)
    return FakePtyManager()


async def _sink(_text: str) -> None:
    return None


async def _gone(_code: int) -> None:
    return None


async def _attach(registry: ide.Registry, session: ide.Session, term: ide.Terminal) -> None:
    await registry.attach(term.key, 80, 24, _sink, _gone, workspace_id=session.id)


def _count_writes(monkeypatch: pytest.MonkeyPatch) -> list[resume_store.Snapshot]:
    """Every snapshot that actually reached the restore point's file."""
    writes: list[resume_store.Snapshot] = []
    real_write = resume_store._write_locked

    def counting(snapshot: resume_store.Snapshot, *args: Any) -> None:
        writes.append(snapshot)
        real_write(snapshot, *args)

    monkeypatch.setattr(resume_store, "_write_locked", counting)
    return writes


async def _settle(registry: ide.Registry) -> None:
    for task in list(registry._cold_start_holds):
        task.cancel()
    await asyncio.gather(*registry._cold_start_holds, return_exceptions=True)


async def test_a_rejoin_answers_before_its_repaint_nudge_is_put_back(
    pool: FakePtyManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shrink goes out at once; the restore does not hold the viewer."""
    monkeypatch.setattr(ide, "REPAINT_NUDGE_S", 0.2)
    registry = ide.Registry(pty_manager=pool)
    session = await registry.start(str(tmp_path), [{"agent": "claude"}])
    term = session.terminals[0]
    await _attach(registry, session, term)
    pty = term.pty_id
    term.replay.limit = 64
    await pool.emit(pty, "the first rows of a long session")
    await pool.emit(pty, "and a great deal more output " * 10)
    assert term.replay.truncated, "this needs a replay that cannot rebuild the screen alone"
    registry.detach(term.key, session.id)
    pool.resizes.clear()

    await _attach(registry, session, term)

    sizes = [(cols, rows) for tid, cols, rows in pool.resizes if tid == pty]
    assert sizes == [(80, 23)], "the attach waited for the nudge to be put back"
    await asyncio.gather(*registry._repaint_checks)
    sizes = [(cols, rows) for tid, cols, rows in pool.resizes if tid == pty]
    assert sizes == [(80, 23), (80, 24)], "the pane must still end at its real size"
    await _settle(registry)


async def test_a_nudge_cut_short_still_puts_the_size_back(
    pool: FakePtyManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repaint task stopped mid-nudge must not leave the pane a row short."""
    monkeypatch.setattr(ide, "REPAINT_NUDGE_S", 5.0)
    registry = ide.Registry(pty_manager=pool)
    session = await registry.start(str(tmp_path), [{"agent": "claude"}])
    term = session.terminals[0]
    await _attach(registry, session, term)
    pool.resizes.clear()

    registry._nudge_repaint(term, 80, 24)
    await asyncio.sleep(0)
    for task in list(registry._repaint_checks):
        task.cancel()
    await asyncio.gather(*registry._repaint_checks, return_exceptions=True)

    assert [(cols, rows) for _tid, cols, rows in pool.resizes] == [(80, 23), (80, 24)]
    await _settle(registry)


async def test_starting_panes_answer_before_the_workspaces_are_saved(
    pool: FakePtyManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A whole grid starting together answers at once, and is saved once."""
    monkeypatch.setattr(ide, "COLD_START_LIMIT", 16)
    registry = ide.Registry(pty_manager=pool)
    session = await registry.start(str(tmp_path), [{"agent": "claude"} for _ in range(8)])
    await registry.flush_saves()
    saves = _count_writes(monkeypatch)

    # Another writer holds the save lock for as long as this takes. Before,
    # every attach queued on it before answering its socket.
    async with registry._persist_lock:
        await asyncio.wait_for(
            asyncio.gather(*(_attach(registry, session, term) for term in session.terminals)),
            timeout=2.0,
        )
        assert all(term.status == "live" for term in session.terminals)
        assert saves == []

    await registry.flush_saves()
    assert len(saves) == 1, f"{len(saves)} saves for one burst of starting panes"
    stored = resume_store.load()
    assert stored is not None
    saved = next(w for w in stored.workspaces if w.session_id == session.id)
    assert {t.history_id for t in saved.terminals} == {
        term.history_id for term in session.terminals
    }
    await _settle(registry)


def test_the_pane_socket_says_ready_before_the_save_lands(
    pool: FakePtyManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through the real route: the handshake does not wait for the disk."""
    from dodaios.ui.web import agentic_ide_routes

    registry = ide.Registry(pty_manager=pool)
    monkeypatch.setattr(agentic_ide_routes, "get_registry", lambda: registry)
    monkeypatch.setattr(agentic_ide_routes, "credentials_valid", lambda _scope: True)
    app = FastAPI()
    app.include_router(agentic_ide_routes.router)
    landed = threading.Event()
    outcome: dict[str, bool] = {}

    def slow_write(_snapshot: resume_store.Snapshot, *_args: Any) -> None:
        # Held until the test has its handshake, or given up on after 5 s —
        # which is what the old order, saving before answering, came to.
        outcome["released"] = landed.wait(timeout=5.0)

    with TestClient(app) as client:
        session = client.portal.call(registry.start, str(tmp_path), [{"agent": "claude"}])
        client.portal.call(registry.flush_saves)
        monkeypatch.setattr(resume_store, "_write_locked", slow_write)
        path = f"/api/agentic-ide/pty/T1?workspace={session.id}&cols=120&rows=40"
        with client.websocket_connect(path) as socket:
            while socket.receive_json().get("t") != "ready":
                continue
            landed.set()
        client.portal.call(registry.flush_saves)
        client.portal.call(_settle, registry)

    assert outcome == {"released": True}, "the socket answered only after the save"


async def test_a_reader_sees_a_started_pane_at_once(
    pool: FakePtyManager, tmp_path: Path
) -> None:
    """The save is written behind the answer, but never hidden from a reader."""
    registry = ide.Registry(pty_manager=pool)
    session = await registry.start(str(tmp_path), [{"agent": "claude"}])

    await _attach(registry, session, session.terminals[0])

    stored = resume_store.load()
    assert stored is not None
    saved = next(w for w in stored.workspaces if w.session_id == session.id)
    assert [t.history_id for t in saved.terminals] == [session.terminals[0].history_id]
    await _settle(registry)


async def test_a_pane_started_after_a_save_was_written_is_saved_too(
    pool: FakePtyManager, tmp_path: Path
) -> None:
    """Sharing a save must never mean missing one."""
    registry = ide.Registry(pty_manager=pool)
    session = await registry.start(str(tmp_path), [{"agent": "claude"}, {"agent": "claude"}])
    first, second = session.terminals

    await _attach(registry, session, first)
    await registry.flush_saves()
    await _attach(registry, session, second)
    await registry.flush_saves()

    stored = resume_store.load()
    assert stored is not None
    saved = next(w for w in stored.workspaces if w.session_id == session.id)
    assert {t.history_id for t in saved.terminals} == {first.history_id, second.history_id}
    assert all(term.status == "live" for term in session.terminals)
    await _settle(registry)


async def test_a_pane_behind_an_account_boot_slot_answers_before_its_cli_has_booted(
    pool: FakePtyManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The account's boot slot gates the NEXT pane, not this pane's viewer."""
    monkeypatch.setattr(ide, "COLD_START_HOLD_MAX_S", 0.0)
    monkeypatch.setattr(fleet_actions, "READY_POLL_S", 0.01)
    monkeypatch.setattr(fleet_actions, "READY_TIMEOUT_S", 30.0)
    monkeypatch.setattr(ide, "has_conversation", lambda *_args, **_kwargs: True)
    registry = ide.Registry(pty_manager=pool)
    session = await registry.start(
        str(tmp_path), [{"agent": "codex", "name": "Cody"}, {"agent": "codex", "name": "Cole"}]
    )
    for index, term in enumerate(session.terminals):
        term.resume = ide.ResumeHandle(kind="codex_rollout", id=f"resume-{index}", captured_at=0.0)
    first, second = session.terminals

    await asyncio.wait_for(_attach(registry, session, first), timeout=2.0)
    assert first.status == "live" and first.resumed

    # The gate itself is unchanged: the second resume waits for the first.
    starting = asyncio.create_task(_attach(registry, session, second))
    await asyncio.sleep(0.05)
    assert len(pool.spawns) == 1, "the next resume started before the first had booted"
    await pool.emit(first.pty_id, "\x1b[2J\x1b[H› Ask Codex anything\x1b[1;3H\x1b[?25h")
    await asyncio.wait_for(starting, timeout=2.0)
    assert len(pool.spawns) == 2
    await pool.emit(second.pty_id, "\x1b[2J\x1b[H› Ask Codex anything\x1b[1;3H\x1b[?25h")
    await _settle(registry)


async def test_a_slot_is_handed_on_when_the_input_line_appears_not_at_the_next_look(
    pool: FakePtyManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next pane of a starting grid follows the first one's input line at once."""
    monkeypatch.setattr(ide, "COLD_START_LIMIT", 1)
    monkeypatch.setattr(ide, "COLD_START_HOLD_MAX_S", 30.0)
    # Far longer than anything below waits: only the output can wake the hold.
    monkeypatch.setattr(fleet_actions, "READY_POLL_S", 10.0)
    registry = ide.Registry(pty_manager=pool)
    session = await registry.start(str(tmp_path), [{"agent": "claude"}, {"agent": "claude"}])
    first, second = session.terminals

    await _attach(registry, session, first)
    starting = asyncio.create_task(_attach(registry, session, second))
    await asyncio.sleep(0.05)
    assert len(pool.spawns) == 1, "the second pane started before the first had loaded"

    await pool.emit(first.pty_id, "\x1b[2J\x1b[H❯ \x1b[?25h")
    await asyncio.wait_for(starting, timeout=2.0)
    assert len(pool.spawns) == 2
    await _settle(registry)


async def test_plain_terminals_neither_wait_for_nor_hold_a_cold_start_slot(
    pool: FakePtyManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shell's prompt is no agent's input line; it held its slot to the ceiling."""
    monkeypatch.setattr(ide, "COLD_START_LIMIT", 1)
    monkeypatch.setattr(ide, "COLD_START_HOLD_MAX_S", 30.0)
    registry = ide.Registry(pty_manager=pool)
    session = await registry.start(
        str(tmp_path),
        [{"agent": "shell"}, {"agent": "shell"}, {"agent": "shell"}, {"agent": "claude"}],
    )

    await asyncio.wait_for(
        asyncio.gather(*(_attach(registry, session, term) for term in session.terminals)),
        timeout=2.0,
    )
    for term in session.terminals[:3]:
        await pool.emit(term.pty_id, "user@host:~/project$ ")

    assert len(pool.spawns) == 4, "a coding agent waited behind plain terminals"
    assert len(registry._cold_start_holds) == 1, "only the coding agent's start is gated"
    await _settle(registry)
