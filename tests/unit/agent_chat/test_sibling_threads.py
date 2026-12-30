"""One first message for several models, each in a worktree of its own."""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import service
from dodaios.agent_chat.catalog import API_KEY_ACCOUNT
from dodaios.agent_chat.mid_thread_switch import switch_session_runner
from dodaios.agent_chat.permissions import ladder_key, mode_after_plan, permission_modes
from dodaios.agent_chat.service import AgentChatService, resolve_runner
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import drops, thread_folders
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.route_safety import ASSISTANT_CALL_HEADER
from dodaios.ui.web import agentic_ide_git_routes as git_routes
from dodaios.ui.web.agent_chat_routes import router

NEW_WORKTREE = partial(git_routes.PrepareRequest, mode="new_worktree", branch="", base="")


def git(folder: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args],
        cwd=folder,
        check=True,
        capture_output=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = (tmp_path / "shop").resolve()
    folder.mkdir()
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.email", "test@example.com")
    git(folder, "config", "user.name", "Test")
    (folder / "app.py").write_text("one\n", encoding="utf-8")
    git(folder, "add", "app.py")
    git(folder, "commit", "-q", "-m", "init")
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [folder])
    return folder


class Chat:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.service = AgentChatService(
            AgentChatStore(tmp_path / "db.sqlite"), default_cwd=lambda: str(tmp_path)
        )
        self.sent: list[tuple[str, str, Any]] = []
        self.refuse: Exception | None = None

        async def send(session_id: str, text: str, attachments: Any = None, **_: Any) -> str:
            if self.refuse is not None:
                row = self.service.store.get_session(session_id)
                assert row is not None
                (Path(row.cwd) / "setup.log").write_text("left by the setup", encoding="utf-8")
                raise self.refuse
            self.sent.append((session_id, text, attachments))
            return f"turn-{len(self.sent)}"

        monkeypatch.setattr(self.service, "send", send)
        # Claude runs through its CLI here, whatever this machine has installed.
        monkeypatch.setattr(service, "_claude_cli_installed", lambda: True)
        app = FastAPI()
        app.include_router(router)
        app.state.agent_chat = self.service
        self.http = TestClient(app, raise_server_exceptions=False)

    def first(self, **more: Any) -> str:
        seat = {"provider": "claude-api", "model": "claude-opus-5-6", "surface": "agent", **more}
        return self.service.create_session(**seat).session_id

    def ask(self, session_id: str, folder: Path, provider: str, **more: Any) -> Any:
        body = {"provider": provider, "folder": str(folder), "text": "Fix the login", **more}
        return self.http.post(f"/api/agent-chat/sessions/{session_id}/siblings", json=body)


@pytest.fixture
def chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Chat]:
    made = Chat(tmp_path, monkeypatch)
    with made.http:  # one event loop for all requests, as in the app
        yield made


def test_each_model_gets_the_message_in_a_worktree_of_its_own(chat: Chat, repo: Path) -> None:
    git(repo, "branch", "next")
    git(repo, "commit", "-q", "--allow-empty", "-m", "only on main")
    first = chat.first(effort="high")
    file = {"name": "login.png", "reference": "@login.png"}

    def ask(model: str) -> dict[str, Any]:
        answer = chat.ask(first, repo, "openai-codex", model=model, base="next", attachments=[file])
        assert answer.status_code == 201, answer.text
        return answer.json()

    with ThreadPoolExecutor(3) as pool:
        made = list(pool.map(ask, ["gpt-a", "gpt-b", "gpt-c"]))

    folders = {row["cwd"] for row in made}
    assert len(folders) == 3 and str(repo) not in folders
    for row, model in zip(made, ["gpt-a", "gpt-b", "gpt-c"], strict=True):
        assert (row["model"], row["effort"], row["running"]) == (model, "high", True)
        assert git(Path(row["cwd"]), "rev-parse", "HEAD") == git(repo, "rev-parse", "next")
    assert sorted(chat.sent) == sorted((row["session_id"], "Fix the login", [file]) for row in made)


@pytest.mark.parametrize(
    ("first", "provider", "expected", "said"),
    [
        ({"permission_mode": "default"}, "claude-api", ("default", ""), False),
        ({"permission_mode": "default"}, "openai-codex", ("approve-for-me", ""), False),
        # This CLI cannot ask back in a chat: the person is told before sending.
        ({"permission_mode": "default"}, "antigravity", ("accept-edits", ""), True),
        # Named like modes that hold back, but in a chat Grok runs every tool and
        # nothing holds Kimi to its plan.
        ({"permission_mode": "default"}, "grok-build", ("default", ""), True),
        ({"permission_mode": "plan"}, "kimi", ("plan", ""), True),
        ({"permission_mode": "bypassPermissions"}, "grok-build", ("bypassPermissions", ""), False),
        ({"permission_mode": "auto"}, "openai-codex", ("auto", ""), False),
        ({"permission_mode": "bypassPermissions"}, "openai-codex", ("full-access", ""), False),
        (
            {"permission_mode": "plan", "build_mode": "default"},
            "openai-codex",
            ("plan", "approve-for-me"),
            False,
        ),
        # The plan itself is held to, but what it is built in cannot ask.
        (
            {"permission_mode": "plan", "build_mode": "default"},
            "antigravity",
            ("plan", "accept-edits"),
            True,
        ),
        # On its API key "auto" is full access, not the CLI's cautious step.
        (
            {"permission_mode": "auto", "account_id": API_KEY_ACCOUNT},
            "openai-codex",
            ("full-access", ""),
            False,
        ),
        (
            {"permission_mode": "ask", "account_id": API_KEY_ACCOUNT},
            "claude-api",
            ("ask", ""),
            False,
        ),
    ],
)
def test_a_sibling_gets_the_closest_access_and_the_person_hears_when_it_is_more(
    chat: Chat,
    repo: Path,
    first: dict[str, str],
    provider: str,
    expected: tuple[str, str],
    said: bool,
) -> None:
    row = chat.ask(chat.first(**first), repo, provider).json()
    assert (row["permission_mode"], row["build_mode"]) == expected
    account = first.get("account_id", "")
    asked = {"source": "claude-api", "mode": first["permission_mode"], "provider": [provider]}
    asked |= {"account": account, "build": first.get("build_mode", "")}
    told = chat.http.get("/api/agent-chat/sibling-access", params=asked).json()[provider]
    seat = account if provider == "claude-api" else ""
    ladder = ladder_key("agent", resolve_runner(provider, surface="agent", account_id=seat))
    shown = [expected[0]]
    if expected[0] == "plan":  # what the plan is built in is part of the access
        shown.append(mode_after_plan(ladder, *expected))
    modes = [next(row for row in permission_modes(ladder) if row.id == mode) for mode in shown]
    assert told == {
        "label": " · ".join(mode.label for mode in modes),
        "description": "\n".join(mode.description for mode in modes),
        "modes": [mode.to_dict() for mode in modes],
        "more": said,
    }


def test_a_sibling_that_got_more_says_so_and_keeps_the_pick(chat: Chat, repo: Path) -> None:
    """Grok calls its mode "ask" too, but runs every tool in a chat."""
    first = chat.first(permission_mode="default")
    for provider, more in (("grok-build", True), ("kimi", True), ("openai-codex", False)):
        sid = chat.ask(first, repo, provider).json()["session_id"]
        events = chat.service.store.list_events(sid)
        assert any(ev["payload"].get("kind") == "access_raised" for ev in events) is more, provider
        switch_session_runner(chat.service, sid, runner="claude-api")
        back = chat.service.store.get_session(sid)
        assert back is not None and back.permission_mode == "default", provider


def test_the_subscription_goes_along_only_within_one_provider(chat: Chat, repo: Path) -> None:
    first = chat.first(account_id="claude:work")
    assert chat.ask(first, repo, "claude-api").json()["account_id"] == "claude:work"
    assert chat.ask(first, repo, "openai-codex").json()["account_id"] == ""


@pytest.mark.parametrize("inside", ["", "web"])
@pytest.mark.parametrize(
    ("error", "status"),
    [(ValueError("Codex is not signed in"), 400), (RuntimeError("the disk is full"), 500)],
)
def test_a_message_that_does_not_go_out_leaves_nothing_behind(
    chat: Chat, repo: Path, inside: str, error: Exception, status: int
) -> None:
    (repo / "web").mkdir()
    (repo / "web" / "page.html").write_text("page", encoding="utf-8")
    git(repo, "add", "web")
    git(repo, "commit", "-q", "-m", "web")
    first = chat.first()
    chat.refuse = error
    answer = chat.ask(first, repo / inside, "openai-codex")
    assert answer.status_code == status
    assert status == 500 or answer.json()["detail"] == str(error)
    assert [row.session_id for row in chat.service.store.list_sessions()] == [first]
    assert git(repo, "worktree", "list").count("\n") == 0
    assert git(repo, "branch", "--format=%(refname:short)") == "main"


def test_an_attached_picture_reaches_every_worktree(chat: Chat, repo: Path) -> None:
    """The files are attached while the composer still points at the project's checkout."""
    picture = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    upload = chat.http.post(
        "/api/agent-chat/attachments",
        data={"cwd": str(repo), "provider": "claude-api", "surface": "agent"},
        files={"files": ("login.png", picture, "image/png")},
    )
    assert upload.status_code == 200, upload.text
    (repo / "notes.txt").write_text("not tracked by git", encoding="utf-8")
    files = [
        *upload.json()["attachments"],
        {**upload.json()["attachments"][0], "name": "notes.txt", "reference": "@notes.txt"},
    ]
    worktree = git_routes.prepare_checkout(NEW_WORKTREE(folder=str(repo)))["folder"]
    first = chat.first(cwd=worktree)
    message = {"text": "What is wrong here?", "attachments": files}
    assert (
        chat.http.post(f"/api/agent-chat/sessions/{first}/messages", json=message).status_code
        == 202
    )
    sibling = chat.ask(first, repo, "openai-codex", attachments=files).json()

    path = drops.dereference(files[0]["reference"])
    for folder in (Path(worktree), Path(sibling["cwd"])):
        assert (folder / path).read_bytes() == picture
        assert (folder / "notes.txt").read_text(encoding="utf-8") == "not tracked by git"
        assert git(folder, "status", "--porcelain") == "?? notes.txt"  # the drop hides itself


def test_the_file_that_was_attached_is_the_one_that_arrives(chat: Chat, repo: Path) -> None:
    """The project is a worktree itself, and the main checkout has a file of the same name."""
    project = repo / ".worktrees" / "feature"
    git(repo, "worktree", "add", "-q", "-b", "feature", str(project))
    (repo / "keys.txt").write_text("main", encoding="utf-8")
    (project / "keys.txt").write_text("feature", encoding="utf-8")
    keys = {"name": "keys.txt", "reference": "@keys.txt"}
    first = chat.first()
    row = chat.ask(first, project, "openai-codex", attachments=[{**keys, "folder": str(project)}])
    assert (Path(row.json()["cwd"]) / "keys.txt").read_text(encoding="utf-8") == "feature"
    # Without the folder it was attached in, nothing is guessed.
    row = chat.ask(first, project, "openai-codex", attachments=[keys])
    assert not (Path(row.json()["cwd"]) / "keys.txt").exists()


def test_a_copy_that_breaks_off_is_said_and_leaves_no_half_file(
    chat: Chat, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / "notes.txt").write_text("a long note", encoding="utf-8")
    worktree = Path(git_routes.prepared_checkout(NEW_WORKTREE(folder=str(repo))).folder)

    def breaks_off(_source: Any, target: Any, _size: int) -> None:
        target.write(b"a lo")
        raise OSError("No space left on device")

    monkeypatch.setattr(drops.shutil, "copyfileobj", breaks_off)
    message = {"text": "Read it", "attachments": [{"reference": "@notes.txt", "folder": str(repo)}]}
    first = chat.first(cwd=str(worktree))
    answer = chat.http.post(f"/api/agent-chat/sessions/{first}/messages", json=message)
    assert answer.status_code == 409 and "No space left" in answer.json()["detail"]
    assert not (worktree / "notes.txt").exists() and chat.sent == []


@pytest.fixture
def secret(tmp_path: Path) -> Path:
    outside = tmp_path / "private"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    try:
        (tmp_path / "probe").symlink_to(outside)
    except OSError:
        pytest.skip("links need a privilege here")
    return outside


@pytest.mark.parametrize("reference", ["@../private/secret.txt", "@gone.png", "", "@.git/config"])
def test_only_a_file_of_the_folder_is_brought_along(chat: Chat, repo: Path, reference: str) -> None:
    item = {"reference": reference, "folder": str(repo)}
    row = chat.ask(chat.first(), repo, "openai-codex", attachments=[item])
    assert row.status_code == (409 if ".git" in reference else 201)
    assert not chat.sent or sorted(path.name for path in Path(row.json()["cwd"]).iterdir()) == [
        ".git",
        "app.py",
    ]


@pytest.mark.parametrize("folder", ["private", "other"])
def test_nothing_comes_from_a_folder_of_another_project(
    chat: Chat, repo: Path, secret: Path, folder: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = secret if folder == "private" else secret.parent / "other"
    if folder == "other":  # connected, but a repository of its own
        source.mkdir()
        git(source, "init", "-q")
        (source / "secret.txt").write_text("secret", encoding="utf-8")
        monkeypatch.setattr(thread_folders, "_known_roots", lambda: [repo, source])
    item = {"reference": "@secret.txt", "folder": str(source)}
    row = chat.ask(chat.first(), repo, "openai-codex", attachments=[item])
    assert not (Path(row.json()["cwd"]) / "secret.txt").exists()


def test_the_apps_own_key_is_not_brought_along(
    chat: Chat, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app's data folder can lie in the project: its key files stay where they are."""
    monkeypatch.setattr("dodaios.core.paths.user_data_dir", lambda: repo / "data")
    key = repo / "data" / "mobile" / "vapid.json"
    key.parent.mkdir(parents=True)
    key.write_text("made up", encoding="utf-8")
    item = {"reference": "@data/mobile/vapid.json", "folder": str(repo)}
    answer = chat.ask(chat.first(), repo, "openai-codex", attachments=[item])
    assert answer.status_code == 409 and "secret of the app" in answer.json()["detail"]
    assert chat.sent == []


def test_no_link_leads_a_copy_in_or_out(chat: Chat, repo: Path, secret: Path) -> None:
    first = chat.first()
    (repo / "out.txt").symlink_to(secret / "secret.txt")
    reading = {"reference": "@out.txt", "folder": str(repo)}
    assert chat.ask(first, repo, "openai-codex", attachments=[reading]).status_code == 409
    # A branch that has the places the copies go to as links leading outside.
    git(repo, "switch", "-q", "-c", "crafted")
    (repo / "notes.txt").symlink_to(secret / "new.txt")
    (repo / "deep").symlink_to(secret / "made")
    git(repo, "add", "notes.txt", "deep")
    git(repo, "commit", "-q", "-m", "links")
    git(repo, "switch", "-q", "main")
    (repo / "deep").mkdir()
    for name in ("notes.txt", "deep/file.txt"):
        (repo / name).write_text("mine", encoding="utf-8")
        writing = {"reference": f"@{name}", "folder": str(repo)}
        answer = chat.ask(first, repo, "openai-codex", base="crafted", attachments=[writing])
        assert answer.status_code == 409
    assert [path.name for path in secret.iterdir()] == ["secret.txt"]
    assert git(repo, "worktree", "list").count("\n") == 0


def test_a_failed_start_never_takes_somebody_elses_worktree(
    chat: Chat, repo: Path, secret: Path
) -> None:
    """The project is a folder that the branch has as a link into another worktree."""
    theirs = repo / ".worktrees" / "theirs"
    (repo / "web").mkdir()
    (repo / "web" / "page.html").write_text("page", encoding="utf-8")
    git(repo, "add", "web")
    git(repo, "commit", "-q", "-m", "web")
    git(repo, "worktree", "add", "-q", "-b", "theirs", str(theirs))
    (theirs / "web" / "unsaved.txt").write_text("their work", encoding="utf-8")
    git(repo, "switch", "-q", "-c", "crafted")
    git(repo, "rm", "-q", "-r", "web")
    (repo / "web").symlink_to(Path("..") / "theirs" / "web")
    git(repo, "add", "web")
    git(repo, "commit", "-q", "-m", "link")
    git(repo, "switch", "-q", "main")
    chat.refuse = ValueError("not signed in")
    chat.ask(chat.first(), repo / "web", "openai-codex", base="crafted")
    assert (theirs / "web" / "unsaved.txt").read_text(encoding="utf-8") == "their work"
    assert git(repo, "worktree", "list").count("\n") == 1


def test_every_worktree_gets_the_projects_setup(chat: Chat, repo: Path) -> None:
    """A sibling's worktree is set up like one made with the "New worktree" switch."""
    (repo / "dodaios.json").write_text(
        json.dumps({"setup": ["git config --worktree setup.ran yes"]}), encoding="utf-8"
    )
    git(repo, "config", "extensions.worktreeConfig", "true")
    git(repo, "add", "dodaios.json")
    git(repo, "commit", "-q", "-m", "setup")
    switched = git_routes.prepare_checkout(NEW_WORKTREE(folder=str(repo)))["folder"]
    sibling = chat.ask(chat.first(), repo, "openai-codex").json()["cwd"]
    for folder in (switched, sibling):
        assert git(Path(folder), "config", "--worktree", "setup.ran") == "yes"
    # Only the person starts a repository's own scripts.
    chat.http.headers[ASSISTANT_CALL_HEADER] = "1"
    asked = chat.ask(chat.first(), repo, "openai-codex").json()["cwd"]
    assert "setup.ran" not in git(Path(asked), "config", "--list")


def test_a_thread_on_another_computer_gets_no_local_file(chat: Chat, repo: Path) -> None:
    (repo / "notes.txt").write_text("mine", encoding="utf-8")
    worktree = git_routes.prepare_checkout(NEW_WORKTREE(folder=str(repo)))["folder"]
    away = chat.first(cwd=worktree, computer_id="build-box")
    message = {"text": "Read it", "attachments": [{"reference": "@notes.txt", "folder": str(repo)}]}
    chat.http.post(f"/api/agent-chat/sessions/{away}/messages", json=message)
    assert not (Path(worktree) / "notes.txt").exists()


def test_worktrees_are_made_one_at_a_time(
    chat: Chat, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    running: list[int] = []
    most: list[int] = []
    prepare = git_routes.prepared_checkout

    def slow(wanted: Any, **more: Any) -> Any:
        running.append(1)
        most.append(len(running))
        time.sleep(0.1)
        try:
            return prepare(wanted, **more)
        finally:
            running.pop()

    monkeypatch.setattr(git_routes, "prepared_checkout", slow)
    first = chat.first()
    with ThreadPoolExecutor(3) as pool:
        asked = [pool.submit(chat.ask, first, repo, "openai-codex") for _ in range(3)]
        assert [one.result().status_code for one in asked] == [201, 201, 201]
    assert most == [1, 1, 1]


def test_what_cannot_have_a_sibling_is_refused_before_anything_is_made(
    chat: Chat, repo: Path, tmp_path: Path
) -> None:
    first = chat.first()
    outside = tmp_path / "private"
    outside.mkdir()
    assert chat.ask("gone", repo, "openai-codex").status_code == 404
    assert chat.ask(first, repo, "no-such-agent").status_code == 400
    assert chat.ask(first, outside, "openai-codex").status_code == 403
    assert chat.ask(first, repo, "openai-codex", base="no-such-branch").status_code >= 400
    assert chat.ask(chat.first(computer_id="build-box"), repo, "openai-codex").status_code == 400
    assert git(repo, "worktree", "list").count("\n") == 0
    assert chat.sent == []
