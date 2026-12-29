"""What the app saves is a new file inside Downloads, whatever lies there already."""

from __future__ import annotations

import base64
import os
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.platform import user_dirs
from dodaios.ui.web import downloads_routes, sessions_routes


@pytest.fixture
def downloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "Downloads"
    folder.mkdir()
    monkeypatch.setattr(user_dirs, "downloads_dir", lambda: folder)
    return folder


def _save(name: str, data: bytes) -> dict[str, str]:
    app = FastAPI()
    app.state.native_file_actions = True
    app.include_router(downloads_routes.router)
    body = {"filename": name, "content_b64": base64.b64encode(data).decode()}
    response = TestClient(app).post("/api/downloads/save", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_save_does_not_follow_a_dangling_link(downloads: Path, tmp_path: Path) -> None:
    planted = tmp_path / "planted.txt"
    (downloads / "report.txt").write_text("old", encoding="utf-8")
    try:
        (downloads / "report-1.txt").symlink_to(planted)
    except OSError:
        pytest.skip("this account may not create symlinks")
    saved = _save("report.txt", b"new")
    assert not planted.exists()
    assert not os.path.islink(saved["saved_path"])
    assert Path(saved["saved_path"]).read_bytes() == b"new"


def test_two_saves_in_one_second_keep_both(
    downloads: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Frozen(sessions_routes.datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[no-untyped-def,override]
            return cls(2026, 1, 1)

    monkeypatch.setattr(sessions_routes, "datetime", _Frozen, raising=False)
    (downloads / "n.txt").touch()
    for i in range(1, 1000):
        (downloads / f"n-{i}.txt").touch()
    first = _save("n.txt", b"first")
    second = _save("n.txt", b"second")
    assert first["saved_path"] != second["saved_path"]
    assert Path(first["saved_path"]).read_bytes() == b"first"
