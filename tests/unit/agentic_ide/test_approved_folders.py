"""Only active grants authorize paths provided to chat, Git and IDE routes."""

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from dodaios.agent_chat import attachments as chat_attachments
from dodaios.agent_chat import lead_files
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import drops, folder_view, library, session, thread_folders
from dodaios.platform.approved_paths import approved_path
from dodaios.platform.open_path import ChatOpenRejected, prepare_chat_open
from dodaios.ui.web import agent_chat_routes, agentic_ide_git_routes, settings_routes
from dodaios.ui.web.agent_chat_routes import router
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


CANARY = "CANARY-OUTSIDE-7731"


def _link(path: Path, target: Path) -> None:
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as exc:  # Windows without the symlink privilege
        pytest.skip(f"no symlinks here: {exc}")


@pytest.fixture()
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    root = tmp_path.resolve()
    project, outside = root / "repo" / "app", root / "private"
    project.mkdir(parents=True)
    outside.mkdir()
    (outside / "id_rsa").write_text(CANARY, encoding="utf-8")
    monkeypatch.setattr(library, "_projects_path", lambda: root / "projects.json")
    monkeypatch.setattr(thread_folders, "_picked", set())
    monkeypatch.setattr("dodaios.core.paths.chat_workspace_dir", lambda: root / "chat")
    monkeypatch.setattr(
        "dodaios.agentic_ide.session.get_registry",
        lambda: type("Registry", (), {"sessions": [], "get": lambda self, _id: None})(),
    )
    library.ensure_project(project)
    return project, outside


def test_a_project_folder_replaced_by_a_link_loses_its_grant(world: tuple[Path, Path]) -> None:
    project, outside = world
    secret = outside / "id_rsa"
    assert approved_path(project, thread_folders.approved_chat_roots()) == project
    assert approved_path(secret, thread_folders.approved_chat_roots()) is None
    project.rmdir()
    _link(project, outside)  # what `git pull` does when upstream turns the folder into a link
    assert outside not in thread_folders.approved_chat_roots()
    assert approved_path(secret, thread_folders.approved_chat_roots()) is None


def test_a_file_swapped_after_the_check_is_not_copied_in(
    world: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project, outside = world
    report = project / "report.txt"
    report.write_text("fine", encoding="utf-8")
    ingest = chat_attachments.ingest

    async def swap_then_ingest(*args, **kwargs):
        report.unlink()
        _link(report, outside / "id_rsa")
        return await ingest(*args, **kwargs)

    monkeypatch.setattr(chat_attachments, "ingest", swap_then_ingest)
    app = FastAPI()
    app.state.agent_chat = AgentChatService(
        AgentChatStore(str(tmp_path / "chat.db")), folder_guard=thread_folders.require_chat_folder
    )
    app.include_router(router)
    response = TestClient(app).post(
        "/api/agent-chat/attachments", data={"paths": str(report), "cwd": str(project)}
    )
    assert CANARY not in response.text
    copies = [p for p in (project / ".jarvis").rglob("*") if p.is_file()]
    assert not any(CANARY in p.read_text(encoding="utf-8") for p in copies)


@pytest.mark.parametrize("step", ["within_workspace", "_open_resolved"])
def test_a_picture_swapped_after_the_check_is_not_shown(
    world: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, step: str
) -> None:
    project, outside = world
    picture = project / "pic.png"
    picture.write_bytes(b"fine")
    original = getattr(drops, step)

    def then_swap(*args):
        result = original(*args)
        try:
            picture.unlink()
        except PermissionError:  # Windows keeps an open file where it is
            return result
        _link(picture, outside / "id_rsa")
        return result

    monkeypatch.setattr(drops, step, then_swap)
    app = FastAPI()
    app.include_router(router)
    response = TestClient(app).get(
        "/api/agent-chat/attachments/file", params={"cwd": str(project), "reference": "pic.png"}
    )
    # Before the file is open there is nothing to show. After that it is the one that was checked.
    assert (response.status_code, response.content == b"fine") in ((404, False), (200, True))
    assert CANARY not in response.text


@pytest.mark.skipif(os.open not in os.supports_dir_fd, reason="opened by its whole path here")
def test_a_folder_that_is_a_link_only_while_the_file_is_opened_is_not_followed(
    world: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, outside = world
    _link(project / "sub", outside)
    # A second process swaps the folder back for the moment somebody looks at the path.
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: self)
    with pytest.raises(OSError):
        drops.read_for_analysis(project / "sub" / "id_rsa")
    with pytest.raises(drops.DropError):
        drops.store(project, [("id_rsa", project / "sub" / "id_rsa")])


@pytest.fixture(params=["project", "workspace"])
def connected(request, tmp_path, monkeypatch):
    folder, outside = tmp_path / "proj", tmp_path / "outside"
    folder.mkdir()
    outside.mkdir()
    sessions = []
    monkeypatch.setattr(library, "_projects_path", lambda: tmp_path / "projects.json")
    monkeypatch.setattr(session, "get_registry", lambda: SimpleNamespace(sessions=sessions))
    monkeypatch.setattr(thread_folders, "_picked", set())
    monkeypatch.setattr("dodaios.core.paths.chat_workspace_dir", lambda: tmp_path / "chat")
    if request.param == "project":
        library.ensure_project(folder)
    else:
        sessions.append(SimpleNamespace(folder=str(folder)))
    return folder, outside


def test_a_folder_replaced_by_a_link_grants_nothing(connected):
    folder, outside = connected
    assert thread_folders.allowed_thread_folder(folder) == folder.resolve()
    assert thread_folders.allowed_thread_folder(outside) is None

    folder.rename(folder.with_name("moved"))
    try:
        folder.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this account may not create links")

    assert thread_folders.allowed_thread_folder(outside) is None
    with pytest.raises(PermissionError):
        thread_folders.require_chat_folder(str(outside))


def test_a_worktree_under_a_linked_home_keeps_its_access(world, tmp_path, monkeypatch):
    """The workspace is filed under its project, whose id is not the id of its own folder."""
    project, outside = world
    home = tmp_path / "home"
    _link(home, project.parent)
    worktree = project.with_name("app-fix")
    worktree.mkdir()
    opened = home / "app-fix"
    space = SimpleNamespace(
        folder=str(opened),
        project_id=library.project_id_for(project),
        folder_id=library.project_id_for(opened),
    )
    monkeypatch.setattr(session, "get_registry", lambda: SimpleNamespace(sessions=[space]))
    assert thread_folders.allowed_thread_folder(worktree) == worktree

    worktree.rmdir()
    _link(worktree, outside)
    assert thread_folders.allowed_thread_folder(outside) is None
