"""The sidebar's project tree is answered from memory.

``GET /api/agentic-ide/projects`` is read after every workspace switch, on every
workspace event and on a poll in each open window. It used to parse the whole
resume store (every pane of every remembered workspace) and the project library
on each read, and to ask the disk whether each closed workspace's folder exists,
so one folder on a share that stopped answering made every read, and every
switch waiting on one, as slow as that share.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from dodaios.agentic_ide import file_memo, library, resume_store, session, workspace_catalog
from dodaios.ui.web import agentic_ide_routes as routes
from tests.fakes.fake_pty_manager import FakePtyManager


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> session.Registry:
    monkeypatch.setattr(session, "agent_argv", lambda agent: (f"/usr/bin/{agent}",))
    instance = session.Registry(pty_manager=FakePtyManager())
    monkeypatch.setattr(routes, "get_registry", lambda: instance)
    return instance


@pytest.fixture(autouse=True)
def fresh_presence(monkeypatch: pytest.MonkeyPatch) -> workspace_catalog._FolderPresence:
    presence = workspace_catalog._FolderPresence()
    monkeypatch.setattr(workspace_catalog, "_FOLDERS", presence)
    return presence


def _settle(path: Path) -> None:
    """Age a file's stamp past the window in which a stat cannot be trusted."""
    old = time.time() - file_memo.SETTLED_AFTER_S - 10
    os.utime(path, (old, old))


def _wait_for_checks(presence: workspace_catalog._FolderPresence) -> None:
    deadline = time.monotonic() + 5
    while presence._checking and time.monotonic() < deadline:
        time.sleep(0.005)
    assert not presence._checking


def _rows(graph: dict) -> dict[str, dict]:
    return {w["id"]: w for p in graph["projects"] for w in p["workspaces"]}


async def test_unchanged_store_is_not_parsed_again(registry, tmp_path, monkeypatch, fresh_presence):
    for index in range(3):
        space = await registry.start(str(tmp_path), [{"agent": "claude"}] * 4, name=f"W{index}")
        await registry.end(space.id)
    # Let the first folder check land, so every read below has the same answer.
    workspace_catalog.project_graph(registry)
    _wait_for_checks(fresh_presence)
    workspace_catalog._previous_rows.clear()
    workspace_catalog._STORE.forget()
    parsed: list[object] = []
    real = resume_store.SnapshotWorkspace.from_dict
    monkeypatch.setattr(
        resume_store.SnapshotWorkspace,
        "from_dict",
        staticmethod(lambda data: parsed.append(data) or real(data)),
    )

    first = workspace_catalog.project_graph(registry)
    assert len(parsed) == 3
    for _ in range(5):
        assert workspace_catalog.project_graph(registry) == first
    # The store was written a moment ago, so its bytes were compared rather
    # than trusting the stat; neither way parses an unchanged file again.
    assert len(parsed) == 3

    _settle(resume_store._store_path())
    for _ in range(5):
        assert workspace_catalog.project_graph(registry) == first
    assert len(parsed) == 3


async def test_a_switch_parses_only_the_records_it_rewrote(registry, tmp_path, monkeypatch):
    closed = []
    for index in range(4):
        space = await registry.start(str(tmp_path), [{"agent": "claude"}] * 3, name=f"Old {index}")
        closed.append(space.id)
        await registry.end(space.id)
    first = await registry.start(str(tmp_path), [{"agent": "claude"}], name="First")
    second = await registry.start(str(tmp_path), [{"agent": "codex"}], name="Second")
    workspace_catalog.project_graph(registry)
    # The switch rewrites the store: the open workspaces' stamps move. Written
    # before counting, so only the listing's own parses are counted, not the
    # merge the background writer does.
    await registry.activate(first.id)
    await registry.flush_saves()

    parsed: list[str] = []
    real = resume_store.SnapshotWorkspace.from_dict
    monkeypatch.setattr(
        resume_store.SnapshotWorkspace,
        "from_dict",
        staticmethod(lambda data: parsed.append(data["session_id"]) or real(data)),
    )
    graph = workspace_catalog.project_graph(registry)

    assert set(parsed) <= {first.id, second.id}
    assert graph["active_workspace_id"] == first.id
    assert {i for i, row in _rows(graph).items() if row["status"] == "closed"} == set(closed)


async def test_a_change_to_the_store_is_seen_at_once(registry, tmp_path):
    first = await registry.start(str(tmp_path), [{"agent": "claude"}], name="First")
    second = await registry.start(str(tmp_path), [{"agent": "codex"}], name="Second")
    assert _rows(workspace_catalog.project_graph(registry))[first.id]["status"] == "open"
    await registry.end(first.id)
    rows = _rows(workspace_catalog.project_graph(registry))
    assert rows[first.id]["status"] == "closed"
    assert rows[first.id]["restorable"] is True
    assert rows[second.id]["status"] == "open"
    await registry.remove_workspace(first.id)
    assert first.id not in _rows(workspace_catalog.project_graph(registry))


async def test_a_hung_folder_never_holds_the_listing(
    registry, tmp_path, monkeypatch, fresh_presence
):
    hung = tmp_path / "share"
    hung.mkdir()
    space = await registry.start(str(hung), [{"agent": "claude"}], name="On a share")
    await registry.end(space.id)

    release = threading.Event()
    asked = threading.Event()
    real_is_dir = Path.is_dir

    def is_dir(self: Path, *args, **kwargs) -> bool:
        if str(self) == str(hung):
            asked.set()
            release.wait(10)
        return real_is_dir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_dir", is_dir)
    graphs: list[dict] = []
    # A worker thread, as the route runs; it may wait briefly for a first answer.
    reader = threading.Thread(
        target=lambda: graphs.append(workspace_catalog.project_graph(registry))
    )
    try:
        reader.start()
        reader.join(5)
        answered_while_hung = not reader.is_alive()
        assert asked.is_set()
    finally:
        release.set()
        reader.join(5)
    assert answered_while_hung, "the listing waited for the folder to answer"
    assert _rows(graphs[0])[space.id]["restorable"] is False

    _wait_for_checks(fresh_presence)
    assert _rows(workspace_catalog.project_graph(registry))[space.id]["restorable"] is True


async def test_each_folder_is_checked_once_at_a_time(
    registry, tmp_path, monkeypatch, fresh_presence
):
    monkeypatch.setattr(workspace_catalog, "RECHECK_AFTER_S", 0.0)
    monkeypatch.setattr(workspace_catalog, "FIRST_ANSWER_WAIT_S", 0.0)
    space = await registry.start(str(tmp_path), [{"agent": "claude"}], name="Slow")
    await registry.end(space.id)
    release = threading.Event()
    checks: list[str] = []
    real_is_dir = Path.is_dir

    def is_dir(self: Path, *args, **kwargs) -> bool:
        if str(self) == str(tmp_path):
            checks.append(str(self))
            release.wait(10)
        return real_is_dir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_dir", is_dir)
    try:
        for _ in range(10):
            workspace_catalog.project_graph(registry)
    finally:
        release.set()
    _wait_for_checks(fresh_presence)
    assert checks == [str(tmp_path)]


async def test_a_folder_that_went_away_is_noticed_on_a_later_read(
    registry, tmp_path, monkeypatch, fresh_presence
):
    folder = tmp_path / "repo"
    folder.mkdir()
    space = await registry.start(str(folder), [{"agent": "claude"}], name="Repo")
    await registry.end(space.id)
    # On the event loop a read never waits for a disk: the first check lands
    # in the background and the next read has it.
    workspace_catalog.project_graph(registry)
    _wait_for_checks(fresh_presence)
    assert _rows(workspace_catalog.project_graph(registry))[space.id]["restorable"] is True

    folder.rmdir()
    # Served from the last answer, and checked again once that answer is due.
    monkeypatch.setattr(workspace_catalog, "RECHECK_AFTER_S", 0.0)
    workspace_catalog.project_graph(registry)
    _wait_for_checks(fresh_presence)
    assert _rows(workspace_catalog.project_graph(registry))[space.id]["restorable"] is False


def test_the_project_library_is_parsed_once_per_change(tmp_path, monkeypatch):
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    library.ensure_project(tmp_path / "one", name="One")
    parsed: list[bytes] = []
    real = library._PROJECTS._parse
    monkeypatch.setattr(library._PROJECTS, "_parse", lambda raw: parsed.append(raw) or real(raw))

    for _ in range(4):
        assert [p.name for p in library.list_projects()] == ["One"]
    assert len(parsed) == 1

    library.ensure_project(tmp_path / "two", name="Two")
    assert [p.name for p in library.list_projects()] == ["One", "Two"]
    assert len(parsed) == 2


def test_a_change_that_was_not_saved_does_not_stick(tmp_path, monkeypatch):
    (tmp_path / "one").mkdir()
    project = library.ensure_project(tmp_path / "one", name="One")
    library.list_projects()[0].name = "Changed in memory only"
    assert [p.name for p in library.list_projects()] == ["One"]

    monkeypatch.setattr(library, "_write_json", lambda path, payload: False)
    assert library.update_project(project.id, name="Never saved") is not None
    assert [p.name for p in library.list_projects()] == ["One"]


def test_memo_sees_a_same_size_rewrite_inside_one_timestamp_tick(tmp_path):
    target = tmp_path / "state.json"
    target.write_text('{"a": 1}', encoding="utf-8")
    stamp = target.stat().st_mtime_ns
    memo = file_memo.FileMemo(lambda raw: json.loads(raw))
    assert memo.read(target) == {"a": 1}

    # Same size, same inode, same stamp: only the bytes tell them apart.
    with target.open("r+b") as handle:
        handle.write(b'{"a": 2}')
    os.utime(target, ns=(stamp, stamp))
    assert memo.read(target) == {"a": 2}


def test_memo_trusts_a_settled_stat(tmp_path):
    target = tmp_path / "state.json"
    target.write_text('{"a": 1}', encoding="utf-8")
    _settle(target)
    reads: list[bytes] = []
    memo = file_memo.FileMemo(lambda raw: reads.append(raw) or json.loads(raw))
    for _ in range(3):
        assert memo.read(target) == {"a": 1}
    assert len(reads) == 1
    target.write_text('{"a": 22}', encoding="utf-8")
    assert memo.read(target) == {"a": 22}
    target.unlink()
    with pytest.raises(FileNotFoundError):
        memo.read(target)


async def test_route_answers_the_same_tree(registry, tmp_path):
    project = library.ensure_project(tmp_path, name="Example")
    space = await registry.start(str(tmp_path), [{"agent": "claude"}], project_id=project.id)
    await registry.start(str(tmp_path), [{"agent": "codex"}], project_id=project.id)
    await registry.end(space.id)
    app = FastAPI()
    app.include_router(routes.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/api/agentic-ide/projects")
    assert response.status_code == 200
    assert response.json() == json.loads(json.dumps(workspace_catalog.project_graph(registry)))
