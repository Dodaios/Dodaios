"""Unit tests for dodaios.ui.web.dist_freshness and its diagnostic/health wiring."""

from __future__ import annotations

import os
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.ui.web import diagnostics_routes, dist_freshness


def _set_mtime(path: Path, stamp: float) -> None:
    os.utime(path, (stamp, stamp))


def test_missing_dist_index_returns_missing(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "App.tsx").write_text("export {};\n", encoding="utf-8")

    result = dist_freshness.check_dist_freshness(
        src_dir=src, dist_index=tmp_path / "dist" / "index.html"
    )
    assert result.status == "missing"
    assert result.dist_mtime is None


def test_fresh_when_dist_is_newer_than_all_sources(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "components").mkdir(parents=True)
    f1 = src / "main.tsx"
    f2 = src / "components" / "App.tsx"
    f1.write_text("a\n", encoding="utf-8")
    f2.write_text("b\n", encoding="utf-8")
    dist_index = tmp_path / "dist" / "index.html"
    dist_index.parent.mkdir()
    dist_index.write_text("<html></html>", encoding="utf-8")

    now = time.time()
    _set_mtime(f1, now - 100)
    _set_mtime(f2, now - 50)
    _set_mtime(dist_index, now - 10)

    result = dist_freshness.check_dist_freshness(src_dir=src, dist_index=dist_index)
    assert result.status == "fresh"
    assert result.newest_source == "components/App.tsx"


def test_stale_when_any_source_is_newer_than_dist(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "nested").mkdir(parents=True)
    old_file = src / "old.ts"
    new_file = src / "nested" / "fresh.ts"
    old_file.write_text("a\n", encoding="utf-8")
    new_file.write_text("b\n", encoding="utf-8")
    dist_index = tmp_path / "dist" / "index.html"
    dist_index.parent.mkdir()
    dist_index.write_text("<html></html>", encoding="utf-8")

    now = time.time()
    _set_mtime(old_file, now - 120)
    _set_mtime(dist_index, now - 60)
    _set_mtime(new_file, now - 5)

    result = dist_freshness.check_dist_freshness(
        src_dir=src, dist_index=dist_index, short_circuit=True
    )
    assert result.status == "stale"
    assert result.newest_source == "nested/fresh.ts"
    # Never leaks host absolute path.
    assert str(tmp_path) not in result.newest_source


def test_packaged_wheel_without_frontend_src_fails_open_as_fresh(tmp_path: Path) -> None:
    dist_index = tmp_path / "dist" / "index.html"
    dist_index.parent.mkdir()
    dist_index.write_text("<html></html>", encoding="utf-8")

    result = dist_freshness.check_dist_freshness(
        src_dir=tmp_path / "missing_src", dist_index=dist_index
    )
    assert result.status == "fresh"
    assert result.reason == "packaged_without_source"


def test_freshness_check_is_fast_and_cacheable(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "src"
    src.mkdir()
    for i in range(50):
        (src / f"mod_{i}.ts").write_text(f"export const x{i} = {i};\n", encoding="utf-8")
    dist_index = tmp_path / "dist" / "index.html"
    dist_index.parent.mkdir()
    dist_index.write_text("<html></html>", encoding="utf-8")

    monkeypatch.setattr(dist_freshness, "DEFAULT_SRC_DIR", src)
    monkeypatch.setattr(dist_freshness, "DEFAULT_DIST_INDEX", dist_index)
    dist_freshness.clear_cache()

    first = dist_freshness.cached_dist_freshness(ttl_s=10.0)
    t0 = time.perf_counter()
    second = dist_freshness.cached_dist_freshness(ttl_s=10.0)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert second == first
    assert elapsed_ms < 10.0


def test_diagnostics_route_exposes_dist_freshness(tmp_path: Path, monkeypatch) -> None:
    dist_index = tmp_path / "dist" / "index.html"
    dist_index.parent.mkdir()
    dist_index.write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(dist_freshness, "DEFAULT_SRC_DIR", tmp_path / "no_src")
    monkeypatch.setattr(dist_freshness, "DEFAULT_DIST_INDEX", dist_index)

    app = FastAPI()
    app.include_router(diagnostics_routes.router)
    client = TestClient(app)

    resp = client.get("/api/diagnostics/dist-freshness")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "fresh"
    assert body["reason"] == "packaged_without_source"
