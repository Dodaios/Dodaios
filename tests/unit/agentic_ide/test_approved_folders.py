"""Only active grants authorize paths provided to chat, Git and IDE routes."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from dodaios.agent_chat import lead_files
from dodaios.agentic_ide import folder_view, library, session, thread_folders
from dodaios.platform.open_path import ChatOpenRejected, prepare_chat_open
from dodaios.ui.web import agent_chat_routes, agentic_ide_git_routes, settings_routes
from dodaios.ui.web.agent_chat_routes.files import _attachment_paths


@pytest.fixture
def folders(tmp_path: Path, monkeypatch):
    project, outside = tmp_path / "work", tmp_path / "work-other"
    for folder in (project, outside):
        folder.mkdir()
        (folder / "report.txt").write_text("ok", encoding="utf-8")
    projects = [SimpleNamespace(path=str(project), archived=False)]

    def connected(*, include_archived=False):
        return [p for p in projects if include_archived or not p.archived]

    monkeypatch.setattr(library, "list_projects", connected)
    monkeypatch.setattr(session, "get_registry", lambda: SimpleNamespace(sessions=[]))
    monkeypatch.setattr(thread_folders, "_picked", set())
    monkeypatch.setattr("dodaios.core.paths.chat_workspace_dir", lambda: tmp_path / "chat")
    return project, outside, projects


def test_projects_can_be_archived_and_native_grants_are_explicit(folders):
    project, outside, projects = folders
    assert thread_folders.allowed_thread_folder(project) == project.resolve()
    assert thread_folders.allowed_thread_folder(outside) is None
    assert thread_folders.allowed_thread_folder("work") is None
    assert thread_folders.allowed_thread_folder(project / ".." / "work-other") is None
    projects[0].archived = True
    assert thread_folders.allowed_thread_folder(project) is None
    thread_folders.remember_picked_folder(str(outside))
    assert thread_folders.allowed_thread_folder(outside) == outside.resolve()
    assert thread_folders.allowed_thread_folder(outside.parent) is None


def test_shared_git_metadata_is_not_a_folder_grant(folders):
    _, outside, _ = folders
    assert folder_view.folder_of(folder_view.view_id(outside)) is None
    with pytest.raises(HTTPException) as denied:
        agent_chat_routes._validate_cwd(str(outside))
    assert denied.value.status_code == 403
    assert not agent_chat_routes._folder_check(str(outside))["ok"]


def test_link_cannot_extend_a_grant(folders, link_test_file):
    project, outside, _ = folders
    linked = project / "alias.txt"
    link_test_file(linked, outside / "report.txt")
    with pytest.raises(ChatOpenRejected):
        prepare_chat_open(str(linked), roots=(project.resolve(),))
    with pytest.raises(HTTPException):
        _attachment_paths(str(linked))


def test_attachment_source_and_recent_file_list_obey_grants(folders):
    project, outside, _ = folders
    accepted = project / "report.txt"
    rejected = outside / "report.txt"
    with pytest.raises(HTTPException) as denied:
        _attachment_paths(str(rejected))
    assert denied.value.status_code == 403
    assert _attachment_paths(str(accepted)) == [str(accepted.resolve())]
    items = lead_files.handed_over([(1, f"[a](<{accepted}>) [b](<{rejected}>)")])
    assert [item["path"] for item in items] == [str(accepted.resolve())]


@pytest.mark.parametrize("opener", ["default", "reveal", "code"])
def test_all_openers_refuse_outside_paths_even_with_a_supplied_cwd(folders, opener):
    project, outside, _ = folders
    app = FastAPI()
    app.include_router(settings_routes.router)
    app.state.native_file_actions = True
    with TestClient(app) as client, patch("dodaios.platform.open_path.open_file") as launch:
        for path, cwd in [
            (str(outside / "report.txt"), str(project)),
            ((outside / "report.txt").as_uri(), str(project)),
            ("report.txt", str(outside)),
            ("../work-other/report.txt", str(project)),
        ]:
            response = client.post(
                "/api/settings/open-path", json={"path": path, "cwd": cwd, "opener": opener}
            )
            assert response.status_code == 404
        launch.assert_not_called()


def test_git_request_cannot_authorize_an_arbitrary_repository(folders):
    _, outside, _ = folders
    app = FastAPI()
    app.include_router(agentic_ide_git_routes.router)
    base = "/api/agentic-ide/git"
    data = {"folder": str(outside)}
    with TestClient(app) as client:
        for route in ("inspect", "changes", "project-scripts"):
            assert client.get(f"{base}/{route}", params=data).status_code == 403
        for route in ("prepare", "fetch", "push", "worktrees/prune"):
            assert client.post(f"{base}/{route}", json=data).status_code == 403


@pytest.mark.asyncio
async def test_a_saved_session_cannot_keep_a_revoked_grant(folders):
    from dodaios.agent_chat.service import AgentChatService
    from dodaios.agent_chat.store import AgentChatStore

    project, _, projects = folders
    service = AgentChatService(
        AgentChatStore(":memory:"), folder_guard=thread_folders.require_chat_folder
    )
    try:
        chat = service.create_session(provider="claude-api", cwd=str(project), surface="agent")
        projects.clear()
        with pytest.raises(PermissionError, match="approved folder"):
            await service.send(chat.session_id, "Check the folder")
    finally:
        service.store.close()


def test_a_subfolder_grant_does_not_authorize_its_parent_checkout(folders, monkeypatch):
    project, _, _ = folders
    monkeypatch.setattr(agentic_ide_git_routes.git_ops, "repo_root", lambda path: project.parent)
    with pytest.raises(HTTPException) as denied:
        agentic_ide_git_routes.inspect_folder(str(project))
    assert denied.value.status_code == 403


@pytest.mark.asyncio
async def test_only_a_completed_native_choice_authorizes_a_chat_folder(folders, monkeypatch):
    from dodaios.agentic_ide import native_picker
    from dodaios.ui.web.agent_chat_routes import files
    from dodaios.ui.web.agent_chat_routes.models import PickFolderBody

    _, outside, _ = folders
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(agent_chat=object())))
    selection = native_picker.PickResult(cancelled=True)
    monkeypatch.setattr(native_picker, "choose_folder", lambda **kwargs: selection)
    body = PickFolderBody(start=str(outside))
    await files.pick_folder(body, request)
    assert thread_folders.allowed_thread_folder(outside) is None
    selection = native_picker.PickResult(path=str(outside))
    await files.pick_folder(body, request)
    assert thread_folders.allowed_thread_folder(outside) == outside.resolve()


def test_default_folder_is_private_even_if_service_returns_home(folders):
    _, outside, _ = folders
    svc = SimpleNamespace(default_cwd=lambda surface: str(outside))
    default = agent_chat_routes.chat_default_folder(svc, "agent")
    assert Path(default) == outside.parent / "chat"
    assert agent_chat_routes._validate_cwd(default) == default
    assert thread_folders.allowed_thread_folder(outside) is None
