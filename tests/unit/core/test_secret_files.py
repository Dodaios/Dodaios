"""Neither a file route nor an attachment hands out a file in which the app keeps a secret."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import attachments
from dodaios.agentic_ide import folder_view, thread_folders
from dodaios.agentic_ide.secret_paths import is_secret_name
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.secret_files import is_own_secret_file, own_secret_files
from dodaios.safety.command_limits import command_limits, names_a_key_file
from dodaios.ui.web import agentic_ide_git_routes, agentic_ide_routes, agentic_ide_scm_routes

SECRET = "MADE-UP-SECRET"  # noqa: S105 - a fixture
KEPT = (
    "credentials.json",
    "credentials.json.unreadable-1767225600",
    ".control_api_key",
    ".control_api_key.env-seed",
    "mobile/vapid.json",
    "agentic_ide/pty_host.json",
    "agentic_ide/pty_host.dev.json",
    "agent_chat/turn_host.json",
    "agent_chat/turn_host.dev.json",
)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A connected folder that has the app's data folder inside."""
    root = tmp_path.resolve()
    data = root / "data"
    for folder in ("mobile", "agentic_ide", "agent_chat"):
        (data / folder).mkdir(parents=True)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(data))
    monkeypatch.setattr("dodaios.core.paths.user_data_dir", lambda: data)
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [root])
    for name in (*KEPT, "notes.json"):
        (data / name).write_text(SECRET, encoding="utf-8")
    return root


@pytest.mark.parametrize("route", ["file", "file-preview", "text-file"])
@pytest.mark.parametrize("name", KEPT)
def test_a_file_route_refuses_the_apps_own_secret(home: Path, route: str, name: str) -> None:
    app = FastAPI()
    app.include_router(agentic_ide_routes.router)
    url = f"/api/agentic-ide/workspaces/{folder_view.view_id(home)}/{route}"
    client = TestClient(app)

    refused = client.get(url, params={"path": f"data/{name}"})
    assert refused.status_code == 403 and SECRET not in refused.text
    assert SECRET in client.get(url, params={"path": "data/notes.json"}).text


def test_no_other_way_in_the_folder_gives_one_out(home: Path) -> None:
    """The text search, the change views, copying and moving; the folder around them as well."""
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    git += ["-c", "commit.gpgsign=false", "-C", str(home)]
    for told in (
        ["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "empty"],
        ["checkout", "-q", "-b", "side"],
    ):
        subprocess.run([*git, *told], check=True, creationflags=NO_WINDOW_CREATIONFLAGS)
    app = FastAPI()
    app.include_router(agentic_ide_routes.router)
    app.include_router(agentic_ide_scm_routes.router)
    app.include_router(agentic_ide_git_routes.router)
    base = f"/api/agentic-ide/workspaces/{folder_view.view_id(home)}"
    client = TestClient(app)

    found = client.get(f"{base}/search", params={"q": SECRET}).json()
    assert [hit["path"] for hit in found["results"]] == ["data/notes.json"]
    assert SECRET in client.get(f"{base}/diff", params={"path": "data/notes.json"}).text
    for name in KEPT:
        body = {"query": SECRET, "replacement": "", "paths": [f"data/{name}"]}
        assert not client.post(f"{base}/search/replace", json=body).json()["replacements"]
        diff = client.get(f"{base}/diff", params={"path": f"data/{name}"})
        assert diff.status_code == 400 and SECRET not in diff.text
    for told in (["add", "-A", "."], ["commit", "-q", "-m", "all of it"]):
        subprocess.run([*git, *told], check=True, creationflags=NO_WINDOW_CREATIONFLAGS)
    (home / "data" / KEPT[0]).unlink()  # still in the commit
    for name in (*KEPT, "notes.json"):
        asked = {"workspace_id": folder_view.view_id(home), "commit": "HEAD"}
        old = client.get(
            "/api/agentic-ide/git/scm/commit/file", params={**asked, "path": f"data/{name}"}
        )
        assert (SECRET in old.text) == (name == "notes.json"), old.text
    compared = {"workspace_id": folder_view.view_id(home), "branch": "side", "base": "main"}
    for path in (*(f"data/{name}" for name in KEPT), "data", "data/cred*", ".", "data/notes.json"):
        branch = client.get(
            "/api/agentic-ide/git/branch/diff", params={**compared, "path": path}
        )
        assert (SECRET in branch.text) == (path == "data/notes.json"), branch.text
    for path in (f"data/{KEPT[0]}", "data"):  # deleted since, and the folder around it
        assert SECRET not in client.get(f"{base}/diff", params={"path": path}).text, path
    (home / "data" / KEPT[0]).write_text(SECRET, encoding="utf-8")
    for source in (*(f"data/{name}" for name in KEPT), "data/mobile", "data"):
        for how in ("copy", "move"):
            body = {"source": source, "destination": "out"}
            assert client.post(f"{base}/entries/{how}", json=body).status_code == 409, (how, source)
    body = {"source": "data/notes.json", "destination": "out"}
    assert client.post(f"{base}/entries/copy", json=body).status_code == 200


async def test_an_attachment_never_carries_the_apps_own_secret(home: Path) -> None:
    key = home / "data" / "mobile" / "vapid.json"
    project = home / "project"
    project.mkdir()

    with pytest.raises(attachments.AttachmentError, match="holds a secret"):
        await attachments.ingest(project, paths=[str(key)])
    assert not [p for p in project.rglob("*") if p.is_file() and SECRET in p.read_text("utf-8")]

    (inside,) = await attachments.ingest(home, paths=[str(key)])  # named, but not read
    assert SECRET not in str(inside.to_dict())
    (note,) = await attachments.ingest(project, paths=[str(home / "data" / "notes.json")])
    assert SECRET in str(note.to_dict())


@pytest.mark.skipif(os.name == "nt", reason="links need a privilege on Windows")
def test_a_link_to_a_secret_is_the_secret(home: Path) -> None:
    (home / "a.json").symlink_to(home / "data" / "credentials.json")
    os.link(home / "data" / "credentials.json", home / "b.json")
    assert is_own_secret_file(home / "a.json") and is_own_secret_file(home / "b.json")
    assert not is_own_secret_file(home / "data" / "notes.json")


def test_a_copy_of_the_folder_leaves_each_of_them_here(home: Path) -> None:
    assert {own.relative_to(home / "data").as_posix() for own in own_secret_files()} == set(KEPT)
    for own in own_secret_files():
        assert is_secret_name(own.relative_to(home).as_posix()), own.name


def test_a_command_that_shows_one_of_them_needs_the_person(home: Path) -> None:
    for own in own_secret_files():
        assert names_a_key_file(own.as_posix()), own.name
        assert "credentials" in command_limits(f"cat {own.as_posix()}"), own.name
