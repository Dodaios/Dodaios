"""POST /api/settings/open-path opens a chat file link on the desktop."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.ui.web.settings_routes import router


@pytest.fixture(autouse=True)
def _approved_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dodaios.agentic_ide.thread_folders._known_roots", lambda: [tmp_path])


def _client(native: bool) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.state.native_file_actions = native
    return TestClient(app)


def test_open_path_calls_open_file(tmp_path: Path) -> None:
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"video")
    with patch("dodaios.platform.open_path.open_file", return_value=True) as opened:
        response = _client(True).post("/api/settings/open-path", json={"path": str(target)})
    assert response.status_code == 200
    assert response.json() == {"opened": True}
    opened.assert_called_once_with(target.resolve())


def test_open_path_is_absent_without_native_file_actions(tmp_path: Path) -> None:
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"video")
    with patch("dodaios.platform.open_path.open_file") as opened:
        response = _client(False).post("/api/settings/open-path", json={"path": str(target)})
    assert response.status_code == 404
    opened.assert_not_called()


def test_open_path_refuses_a_program(tmp_path: Path) -> None:
    target = tmp_path / "run.exe"
    target.write_bytes(b"nope")
    with patch("dodaios.platform.open_path.open_file") as opened:
        response = _client(True).post("/api/settings/open-path", json={"path": str(target)})
    assert response.status_code == 400
    assert response.json()["detail"] == "refused-program"
    opened.assert_not_called()


def test_open_path_reports_a_missing_file(tmp_path: Path) -> None:
    response = _client(True).post(
        "/api/settings/open-path", json={"path": str(tmp_path / "gone.mp4")}
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "not-found"


def test_open_path_resolves_relative_path_with_cwd(tmp_path: Path) -> None:
    sub = tmp_path / "src"
    sub.mkdir()
    target = sub / "app.ts"
    target.write_text("export {};\n", encoding="utf-8")
    with patch("dodaios.platform.open_path.open_file", return_value=True) as opened:
        response = _client(True).post(
            "/api/settings/open-path", json={"path": "src/app.ts", "cwd": str(tmp_path)}
        )
    assert response.status_code == 200
    assert response.json() == {"opened": True}
    opened.assert_called_once_with(target.resolve())


def test_open_path_reveal_calls_reveal_in_folder(tmp_path: Path) -> None:
    target = tmp_path / "script.ps1"
    target.write_text("Write-Host hi\n", encoding="utf-8")
    with patch("dodaios.platform.open_path.reveal_in_folder", return_value=True) as revealed:
        response = _client(True).post(
            "/api/settings/open-path", json={"path": str(target), "opener": "reveal"}
        )
    assert response.status_code == 200
    assert response.json() == {"opened": True}
    revealed.assert_called_once_with(target.resolve())


def test_open_path_editor_calls_open_file_with(tmp_path: Path) -> None:
    target = tmp_path / "notes.md"
    target.write_text("# hi\n", encoding="utf-8")
    with (
        patch(
            "dodaios.ui.web.outputs_routes._resolve_opener",
            return_value=("executable", "/usr/bin/code"),
        ),
        patch("dodaios.platform.open_path.open_file_with", return_value=True) as opened,
    ):
        response = _client(True).post(
            "/api/settings/open-path", json={"path": str(target), "opener": "code"}
        )
    assert response.status_code == 200
    assert response.json() == {"opened": True}
    opened.assert_called_once_with(target.resolve(), "executable", "/usr/bin/code")


def test_open_path_rejects_unknown_and_uninstalled_editor(tmp_path: Path) -> None:
    target = tmp_path / "notes.md"
    target.write_text("# hi\n", encoding="utf-8")
    unknown = _client(True).post(
        "/api/settings/open-path", json={"path": str(target), "opener": "rm-rf"}
    )
    assert unknown.status_code == 400
    assert unknown.json()["detail"] == "unknown-opener"

    with patch("dodaios.ui.web.outputs_routes._resolve_opener", return_value=None):
        missing = _client(True).post(
            "/api/settings/open-path", json={"path": str(target), "opener": "cursor"}
        )
    assert missing.status_code == 409
    assert missing.json()["detail"] == "editor-not-installed"


def test_file_launchers_lists_featured_editors(tmp_path: Path) -> None:
    assert _client(False).get("/api/settings/file-launchers").json() == {
        "file_manager": False,
        "editors": [],
    }
    openers = [
        {"id": "default", "label": "System default app"},
        {"id": "code", "label": "VS Code"},
    ]
    with patch("dodaios.ui.web.outputs_routes._available_openers", return_value=openers):
        response = _client(True).get("/api/settings/file-launchers")
    assert response.status_code == 200
    assert response.json() == {
        "file_manager": True,
        "editors": [
            {"id": "code", "label": "VS Code", "installed": True},
            {"id": "cursor", "label": "Cursor", "installed": False},
        ],
    }


def test_relative_chat_link_cannot_leave_its_working_folder(tmp_path: Path) -> None:
    work = tmp_path / "project"
    work.mkdir()
    (tmp_path / "outside.txt").write_text("outside", encoding="utf-8")
    with patch("dodaios.platform.open_path.open_file") as opened:
        response = _client(True).post(
            "/api/settings/open-path", json={"path": "../outside.txt", "cwd": str(work)}
        )
    assert response.status_code == 404
    opened.assert_not_called()


def test_chat_working_folder_refuses_network_locations_before_lookup() -> None:
    from dodaios.platform import open_path

    with patch("dodaios.platform.approved_paths.approved_path", return_value=None) as lookup:
        for folder in ("//server/share", r"\\server\share", "file://server/share"):
            assert open_path._existing_in_cwd("report.txt", folder, ()) is None
        lookup.assert_not_called()


def test_open_path_resolves_nested_bare_filename_for_all_openers(tmp_path: Path) -> None:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    target = workflows / "release-cut.yml"
    target.write_text("name: release\n", encoding="utf-8")

    with patch("dodaios.platform.open_path.reveal_in_folder", return_value=True) as revealed:
        res = _client(True).post(
            "/api/settings/open-path",
            json={"path": "release-cut.yml", "cwd": str(tmp_path), "opener": "reveal"},
        )
    assert res.status_code == 200
    assert res.json() == {"opened": True}
    revealed.assert_called_once_with(target.resolve())

    with patch("dodaios.platform.open_path.open_file", return_value=True) as opened:
        res = _client(True).post(
            "/api/settings/open-path",
            json={"path": "release-cut.yml", "cwd": str(tmp_path)},
        )
    assert res.status_code == 200
    assert res.json() == {"opened": True}
    opened.assert_called_once_with(target.resolve())

    for editor_id, exe in (("code", "/usr/bin/code"), ("cursor", "/usr/bin/cursor")):
        with (
            patch(
                "dodaios.ui.web.outputs_routes._resolve_opener",
                return_value=("executable", exe),
            ),
            patch("dodaios.platform.open_path.open_file_with", return_value=True) as opened_with,
        ):
            res = _client(True).post(
                "/api/settings/open-path",
                json={"path": "release-cut.yml", "cwd": str(tmp_path), "opener": editor_id},
            )
        assert res.status_code == 200
        assert res.json() == {"opened": True}
        opened_with.assert_called_once_with(target.resolve(), "executable", exe)


def test_resolve_path_returns_real_nested_path_and_open_policy(tmp_path: Path) -> None:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    yml = workflows / "release-cut.yml"
    yml.write_text("name: release\n", encoding="utf-8")
    script = tmp_path / "scripts" / "deploy.py"
    script.parent.mkdir()
    script.write_text("print('hi')\n", encoding="utf-8")

    res_yml = _client(True).post(
        "/api/settings/resolve-path",
        json={"path": "release-cut.yml", "cwd": str(tmp_path)},
    )
    assert res_yml.status_code == 200
    assert res_yml.json() == {
        "path": str(yml.resolve()),
        "can_open_default": True,
        "is_dir": False,
    }

    res_py = _client(True).post(
        "/api/settings/resolve-path",
        json={"path": "deploy.py", "cwd": str(tmp_path)},
    )
    assert res_py.status_code == 200
    assert res_py.json() == {
        "path": str(script.resolve()),
        "can_open_default": False,
        "is_dir": False,
    }

    res_dir = _client(True).post(
        "/api/settings/resolve-path",
        json={"path": "workflows/", "cwd": str(tmp_path)},
    )
    assert res_dir.status_code == 200
    assert res_dir.json() == {
        "path": str(workflows.resolve()),
        "can_open_default": True,
        "is_dir": True,
    }

    assert (
        _client(False)
        .post("/api/settings/resolve-path", json={"path": "release-cut.yml", "cwd": str(tmp_path)})
        .status_code
        == 404
    )
    assert (
        _client(True)
        .post("/api/settings/resolve-path", json={"path": "missing.yml", "cwd": str(tmp_path)})
        .status_code
        == 404
    )
