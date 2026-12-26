"""Freshness checks across both levels of the output listing and HTTP clients."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import aiosqlite
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.missions.standalone_run import MARKER_NAME, write_marker
from dodaios.ui.web import output_index, outputs_routes

SLUG = "mission_abcdef01"
URL = f"/api/outputs/{SLUG}"
FILE = Path("tasks/id/artifacts/files/doc.txt")


def _app(root: Path) -> FastAPI:
    app = FastAPI()
    app.include_router(outputs_routes.router)
    app.state.outputs_root = root
    return app


def _write(root: Path, text: str = "first") -> Path:
    path = root / SLUG / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _cards(client: TestClient) -> list:
    response = client.get("/api/outputs")
    assert response.status_code == 200
    return response.json()["sessions"]


def test_repeated_listing_and_immediate_external_mutations(tmp_path, monkeypatch):
    item = _write(tmp_path)
    scans = []
    count = outputs_routes._count_deliverables

    def counted(folder, view):
        scans.append(folder)
        return count(folder, view)

    monkeypatch.setattr(outputs_routes, "_count_deliverables", counted)
    with TestClient(_app(tmp_path)) as client:
        with monkeypatch.context() as mature:
            # Exercise the warm path outside the coarse directory timestamp window.
            mature.setattr(output_index, "time_ns", lambda: time.time_ns() + 2_000_000_000)
            for _ in range(3):
                assert _cards(client)[0]["artifact_count"] == 1
            assert len(scans) == 1

    with TestClient(_app(tmp_path)) as client:
        assert _cards(client)[0]["artifact_count"] == 1
        nested = item.parent / "sub/project"
        nested.mkdir(parents=True)
        other = nested / "second.md"
        other.write_text("next", encoding="utf-8")
        assert _cards(client)[0]["artifact_count"] == 2
        other.rename(tmp_path / "outside")
        assert _cards(client)[0]["artifact_count"] == 1
        item.unlink()
        assert _cards(client)[0]["artifact_count"] == 0
        run = tmp_path / SLUG
        write_marker(run, kind="chat_media")
        assert _cards(client) == []
        write_marker(run, kind="visualization", title="Visible")
        assert _cards(client)[0]["utterance"] == "Visible"
        write_marker(run, kind="chat_image")
        assert _cards(client) == []
        (run / MARKER_NAME).unlink()
        assert _cards(client)[0]["slug"] == SLUG


def test_concurrent_reads_and_root_precedence(tmp_path):
    primary = tmp_path / "primary"
    primary.mkdir()
    legacy = tmp_path / "legacy"
    _write(legacy)
    app = _app(primary)
    app.state.outputs_roots = (primary, legacy)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=4) as pool:
        assert _cards(client)[0]["artifact_count"] == 1
        (primary / SLUG).mkdir()
        assert all(rows[0]["artifact_count"] == 0 for rows in pool.map(_cards, [client] * 8))
        (primary / SLUG).rmdir()
        assert _cards(client)[0]["artifact_count"] == 1
        app.state.outputs_roots = (primary,)
        assert _cards(client) == []


def test_failed_watch_or_partial_scan_never_publishes_zero(tmp_path, monkeypatch):
    item = _write(tmp_path)
    scan = os.scandir
    blocked = True

    def guarded(path):
        if blocked and isinstance(path, str) and Path(path) == item.parent:
            raise PermissionError("test denial")
        return scan(path)

    monkeypatch.setattr(os, "scandir", guarded)
    with TestClient(_app(tmp_path)) as client:
        assert _cards(client)[0]["artifact_count"] == 0
        blocked = False
        assert _cards(client)[0]["artifact_count"] == 1

    def unavailable(path):
        raise OSError("test signal unavailable")

    monkeypatch.setattr(output_index, "_identity", unavailable)
    with TestClient(_app(tmp_path)) as client:
        assert _cards(client)[0]["artifact_count"] == 1
        item.unlink()
        assert _cards(client)[0]["artifact_count"] == 0


def test_mutation_during_scan_retries_before_publication(tmp_path, monkeypatch):
    item = _write(tmp_path)
    count = outputs_routes._count_deliverables

    def raced(path, view):
        result = count(path, view)
        if item.exists():
            item.unlink()
        return result

    monkeypatch.setattr(outputs_routes, "_count_deliverables", raced)
    with TestClient(_app(tmp_path)) as client:
        assert _cards(client)[0]["artifact_count"] == 0
        assert _cards(client)[0]["artifact_count"] == 0


@pytest.mark.asyncio
async def test_db_versions_cover_external_commits_local_writes_and_rollback(tmp_path):
    db = tmp_path / "missions.db"
    _write(tmp_path)
    schema = Path(outputs_routes.__file__).parents[2] / "missions/missions_schema.sql"
    async with aiosqlite.connect(db, isolation_level=None) as conn:
        await conn.executescript(schema.read_text(encoding="utf-8"))
        await conn.execute(
            "INSERT INTO missions(id,prompt,state,created_ms,updated_ms) "
            "VALUES('abcdef01-0001','Original','RUNNING',1000,2000)"
        )
        app = _app(tmp_path)
        app.state.mission_manager = SimpleNamespace(store=SimpleNamespace(conn=conn))
        with TestClient(app) as client:
            first = _cards(client)[0]
            assert first["status"] == "running"
            await asyncio.sleep(0.01)
            assert _cards(client)[0]["duration_s"] > first["duration_s"]
            await conn.execute("UPDATE missions SET prompt='Written'")
            assert _cards(client)[0]["utterance"] == "Written"
            await conn.execute("BEGIN")
            await conn.execute("UPDATE missions SET prompt='Provisional'")
            assert _cards(client)[0]["utterance"] == "Provisional"
            await conn.rollback()
            assert _cards(client)[0]["utterance"] == "Written"
            other = sqlite3.connect(db, isolation_level=None)
            try:
                other.execute("UPDATE missions SET state='APPROVED'")
            finally:
                other.close()
            assert _cards(client)[0]["status"] == "success"
            app.state.mission_manager = None
            assert _cards(client)[0]["mission_id"] is None


@pytest.mark.parametrize("detail", ["artifacts", "plan"])
def test_validator_requires_a_fresh_permitted_representation(tmp_path, detail, monkeypatch):
    path = _write(tmp_path)
    if detail == "plan":
        path = tmp_path / SLUG / "tasks/id/logs/stream.jsonl"
        path.parent.mkdir()
        path.write_text("first", encoding="utf-8")
    url = f"{URL}/{detail}"
    with TestClient(_app(tmp_path)) as client:
        first = client.get(url)
        assert first.status_code == 200
        assert first.headers["cache-control"] == "private, no-cache"
        header = {"If-None-Match": 'W/' + first.headers["etag"]}
        hit = client.get(url, headers=header)
        assert hit.status_code == 304 and not hit.content
        previous = path.stat()
        path.write_text("other", encoding="utf-8")
        os.utime(path, ns=(previous.st_atime_ns, previous.st_mtime_ns))
        replaced = client.get(url, headers=header)
        assert replaced.status_code == 200
        assert replaced.headers["etag"] != first.headers["etag"]
        assert "other" in replaced.text
        header = {"If-None-Match": replaced.headers["etag"]}
        original = Path.open

        def denied(p, *args, **kwargs):
            if p == path:
                raise PermissionError("test denial")
            return original(p, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "open", denied)
            unreadable = client.get(url, headers=header)
            assert unreadable.status_code == 200 and "other" not in unreadable.text
        path.unlink()
        assert client.get(url, headers=header).status_code == 200
        (tmp_path / SLUG).rename(tmp_path / "gone")
        assert client.get(url, headers=header).status_code == 404

def test_root_replaced_at_same_path(tmp_path):
    root = tmp_path / "runs"
    _write(root)
    with TestClient(_app(root)) as client:
        assert _cards(client)[0]["artifact_count"] == 1
        root.rename(tmp_path / "previous")
        (root / SLUG).mkdir(parents=True)
        assert _cards(client)[0]["artifact_count"] == 0


def test_output_links_never_inherit_cached_visibility(tmp_path):
    root = tmp_path / "runs"
    _write(root)
    with TestClient(_app(root)) as client:
        assert _cards(client)[0]["artifact_count"] == 1
        run = root / SLUG
        outside = tmp_path / "outside"
        run.rename(outside)
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(outside), str(run))
        else:
            run.symlink_to(outside, target_is_directory=True)
        assert _cards(client) == []
        assert client.get(URL + "/artifacts", headers={"If-None-Match": "*"}).status_code == 400
