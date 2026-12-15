"""Saving the restore point never holds up a grid action.

Every workspace change records the workspaces so they can be offered back
after a restart. That record used to be written inside the request: read and
merge the file, write it, through the shared thread pool, mostly while holding
the registry lock. Switching a workspace waited for the disk, and opening one
with a dozen panes wrote the file once per pane.

These pin the replacement: a change is captured at once and written a moment
later, off the event loop, one write per burst; readers in this process see it
immediately; the orderings the synchronous save guaranteed still hold; and
shutdown writes whatever is still waiting.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dodaios.agentic_ide import resume_store
from dodaios.agentic_ide import session as ide
from tests.fakes.fake_pty_manager import FakePtyManager


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> ide.Registry:
    monkeypatch.setattr(ide, "agent_argv", lambda name: (f"/usr/bin/{name}",))
    # The fake pool draws no input line, so the cold-start gate would hold
    # every slot to its ceiling; staggering boots is not what is tested here.
    monkeypatch.setattr(ide, "COLD_START_SETTLE_S", 0.0)
    monkeypatch.setattr(ide, "COLD_START_HOLD_MAX_S", 0.0)
    return ide.Registry(pty_manager=FakePtyManager())


@pytest.fixture
def writes(monkeypatch: pytest.MonkeyPatch) -> list[resume_store.Snapshot]:
    """Every snapshot that actually reached the file, in order."""
    seen: list[resume_store.Snapshot] = []
    write = resume_store._write_locked

    def counting(snapshot: resume_store.Snapshot, *args: Any) -> None:
        seen.append(snapshot)
        write(snapshot, *args)

    monkeypatch.setattr(resume_store, "_write_locked", counting)
    return seen


async def _noop(_text: str) -> None:
    return None


async def _noop_exit(_code: int) -> None:
    return None


def _on_disk() -> str:
    path = resume_store._store_path()
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _folder(tmp_path: Path, name: str) -> str:
    path = tmp_path / name
    path.mkdir()
    return str(path)


async def test_a_grid_action_answers_while_the_disk_is_still_writing(
    registry: ide.Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stalled write (a busy disk, a virus scanner) must not stall the grid."""
    monkeypatch.setattr(ide, "RESUME_SAVE_DELAY_S", 0.0)
    first = await registry.start(_folder(tmp_path, "one"), [{"agent": "claude"}])
    second = await registry.start(_folder(tmp_path, "two"), [{"agent": "claude"}])
    await registry.flush_saves()

    writing, release = threading.Event(), threading.Event()
    write = resume_store._write_locked

    def stalled(snapshot: resume_store.Snapshot, *args: Any) -> None:
        writing.set()
        release.wait(10)
        write(snapshot, *args)

    monkeypatch.setattr(resume_store, "_write_locked", stalled)
    try:
        await registry.rename(first.id, "Stalls the disk")
        for _ in range(1000):
            if writing.is_set():
                break
            await asyncio.sleep(0.005)
        assert writing.is_set(), "the background write started"

        # The write is stuck; every one of these must still answer.
        async def actions() -> None:
            await registry.activate(first.id)
            await registry.rename(second.id, "Renamed meanwhile")
            await registry.reorder_workspaces([second.id, first.id])
            await registry.activate(second.id)

        await asyncio.wait_for(actions(), timeout=5.0)
        assert not release.is_set(), "they answered while the write was still blocked"
    finally:
        release.set()
    await registry.flush_saves()
    saved = resume_store.load()
    assert saved is not None
    assert [w.name for w in saved.last_session()] == ["Renamed meanwhile", "Stalls the disk"]
    assert saved.active_session_id == second.id


async def test_opening_a_workspace_and_connecting_its_panes_is_one_write(
    registry: ide.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    writes: list[resume_store.Snapshot],
) -> None:
    """Thirteen saves (the workspace, then each of twelve panes) used to be thirteen writes."""
    monkeypatch.setattr(ide, "RESUME_SAVE_DELAY_S", 60.0)
    session = await registry.start(_folder(tmp_path, "repo"), [{"agent": "claude"}] * 12)
    await asyncio.gather(
        *(
            registry.attach(t.key, 120, 40, _noop, _noop_exit, workspace_id=session.id)
            for t in session.terminals
        )
    )
    await registry.add_terminal(workspace_id=session.id, anchor="T1", direction="down")
    await registry.set_layout_weights(ide.layout_tree.to_dict(session.layout))
    assert writes == [], "nothing is written while the request is answered"

    await registry.flush_saves()

    assert len(writes) == 1
    saved = resume_store.load()
    assert saved is not None and saved.terminal_count == 13
    # Every connected pane's conversation made it; the unconnected split has none yet.
    assert sum(t.resume is not None for t in saved.workspaces[0].terminals) == 12


async def test_a_change_reaches_the_disk_by_itself(
    registry: ide.Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Crash safety: nobody has to read or quit for the file to catch up."""
    monkeypatch.setattr(ide, "RESUME_SAVE_DELAY_S", 0.01)
    workspace = await registry.start(_folder(tmp_path, "repo"), [{"agent": "claude"}])
    await registry.rename(workspace.id, "Written in the background")

    for _ in range(500):
        if "Written in the background" in _on_disk():
            break
        await asyncio.sleep(0.01)
    assert "Written in the background" in _on_disk()
    for _ in range(100):
        if registry._save_task is None:
            break
        await asyncio.sleep(0.01)
    assert registry._save_task is None, "the writer stops once nothing is due"


async def test_a_reader_sees_a_change_before_it_is_written(
    registry: ide.Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sidebar, the offer and reopening read the store; none of them may lag."""
    monkeypatch.setattr(ide, "RESUME_SAVE_DELAY_S", 60.0)
    workspace = await registry.start(_folder(tmp_path, "repo"), [{"agent": "claude"}])
    await registry.rename(workspace.id, "Not on disk yet")
    assert "Not on disk yet" not in _on_disk()

    saved = resume_store.load()
    assert saved is not None and saved.workspaces[0].name == "Not on disk yet"


async def test_a_workspace_closed_right_after_a_change_keeps_that_change(
    registry: ide.Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The state is captured at the change, not at the write.

    Closing is not activity and writes nothing of its own, so a write that
    looked at the workspaces only when it ran would find this one gone and its
    last change — or, for a brand-new workspace, the whole record — would never
    reach the file. And both stay in the last session: closing a tab must not
    shrink what a restart offers.
    """
    monkeypatch.setattr(ide, "RESUME_SAVE_DELAY_S", 60.0)
    keep = await registry.start(_folder(tmp_path, "keep"), [{"agent": "claude"}])
    brief = await registry.start(_folder(tmp_path, "brief"), [{"agent": "claude"}])
    await registry.rename(brief.id, "Renamed, then closed")
    await registry.end(brief.id)

    await registry.flush_saves()
    saved = resume_store.load()
    assert saved is not None
    assert {w.session_id: w.name for w in saved.workspaces}[brief.id] == "Renamed, then closed"
    assert {w.session_id for w in saved.last_session()} == {keep.id, brief.id}

    # The next change is activity: only what is still open is the last session.
    # (Saves less than a millisecond apart count as one; see _SAME_SAVE_EPSILON.)
    await asyncio.sleep(0.01)
    await registry.activate(keep.id)
    await registry.flush_saves()
    saved = resume_store.load()
    assert saved is not None
    assert [w.session_id for w in saved.last_session()] == [keep.id]
    assert brief.id in {w.session_id for w in saved.workspaces}


async def test_a_staged_save_cannot_bring_a_removed_workspace_back(
    registry: ide.Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ide, "RESUME_SAVE_DELAY_S", 60.0)
    doomed = await registry.start(_folder(tmp_path, "doomed"), [{"agent": "claude"}])
    other = await registry.start(_folder(tmp_path, "other"), [{"agent": "claude"}])
    await registry.rename(doomed.id, "Staged while open")

    assert await registry.remove_workspace(doomed.id)
    await registry.rename(other.id, "Still open")
    await registry.flush_saves()

    saved = resume_store.load()
    assert saved is not None
    assert {w.session_id for w in saved.workspaces} == {other.id}


async def test_starting_fresh_drops_saves_that_were_still_waiting(
    registry: ide.Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """They would have been on disk already, and withdrawn with the rest."""
    monkeypatch.setattr(ide, "RESUME_SAVE_DELAY_S", 60.0)
    await registry.start(_folder(tmp_path, "repo"), [{"agent": "claude"}])

    assert resume_store.clear() is True
    await registry.flush_saves()

    assert resume_store.load() is None


async def test_shutdown_writes_what_is_still_waiting(
    registry: ide.Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ide, "RESUME_SAVE_DELAY_S", 60.0)
    monkeypatch.setattr(ide, "_REGISTRY", registry)
    workspace = await registry.start(_folder(tmp_path, "repo"), [{"agent": "claude"}])
    await registry.rename(workspace.id, "Changed just before quitting")
    waiting = registry._save_task
    await asyncio.sleep(0)  # the writer is in its delay now
    assert waiting is not None and "Changed just before quitting" not in _on_disk()

    await ide.flush_pending_saves()

    assert "Changed just before quitting" in _on_disk()
    for _ in range(10):
        if waiting.done():
            break
        await asyncio.sleep(0)
    assert waiting.cancelled(), "no idle writer is left pending through shutdown"
    assert registry._save_task is None


async def test_shutdown_without_a_registry_creates_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ide, "_REGISTRY", None)
    await ide.flush_pending_saves()
    assert ide._REGISTRY is None


async def test_a_conversation_id_reported_by_the_hook_is_written_with_the_burst(
    registry: ide.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    writes: list[resume_store.Snapshot],
) -> None:
    """Each save used to adopt hook-reported ids first; the writer still does."""
    from dodaios.agentic_ide import pane_sessions

    monkeypatch.setattr(ide, "RESUME_SAVE_DELAY_S", 60.0)
    workspace = await registry.start(_folder(tmp_path, "repo"), [{"agent": "claude"}])
    pane = workspace.terminals[0]
    monkeypatch.setattr(
        pane_sessions,
        "latest_session",
        lambda pane_id: ("from-the-hook", 5.0) if pane_id == pane.history_id else None,
    )
    await registry.rename(workspace.id, "Burst")
    await registry.flush_saves()

    assert len(writes) == 1
    saved = resume_store.load()
    assert saved is not None and saved.workspaces[0].terminals[0].resume is not None
    assert saved.workspaces[0].terminals[0].resume.id == "from-the-hook"


def _saved(at: float, *spaces: resume_store.SnapshotWorkspace) -> resume_store.Snapshot:
    """A registry save made at ``at`` with ``spaces`` open (explicit stamps, no clock)."""
    return resume_store.Snapshot(
        saved_at=at, workspaces=[replace(space, saved_at=at) for space in spaces]
    )


def test_a_save_that_covers_the_one_before_replaces_it(
    tmp_path: Path, writes: list[resume_store.Snapshot]
) -> None:
    """Same open workspaces (or more): the newer save alone is written."""
    one, two = (
        resume_store.SnapshotWorkspace(
            session_id=f"ide_{name}",
            folder=str(tmp_path),
            terminals=[resume_store.SnapshotTerminal(key="t1", name="T1", agent="claude")],
        )
        for name in ("one", "two")
    )
    resume_store.stage(_saved(100.0, one))
    resume_store.stage(_saved(101.0, one, two))
    resume_store.flush()
    assert len(writes) == 1

    # One fewer open: the earlier save is applied first, so the closed one keeps
    # the record it had and is no longer part of the last session.
    resume_store.stage(_saved(102.0, one, two))
    resume_store.stage(_saved(103.0, one))
    resume_store.flush()
    assert len(writes) == 2
    saved = resume_store.load()
    assert saved is not None
    assert [w.session_id for w in saved.last_session()] == ["ide_one"]
    assert {w.session_id: w.saved_at for w in saved.workspaces} == {
        "ide_one": 103.0,
        "ide_two": 102.0,
    }
