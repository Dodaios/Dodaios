"""One first message for several models, each in a worktree of its own."""

from __future__ import annotations

import subprocess
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import service
from dodaios.agent_chat.catalog import API_KEY_ACCOUNT
from dodaios.agent_chat.permissions import ladder_key, mode_after_plan, permission_modes
from dodaios.agent_chat.service import AgentChatService, resolve_runner
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import thread_folders
from dodaios.agentic_ide.drops import dereference
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.ui.web import agentic_ide_git_routes as git_routes
from dodaios.ui.web.agent_chat_routes import router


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
        "more": said,
    }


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
    files = [*upload.json()["attachments"], {"name": "notes.txt", "reference": "@notes.txt"}]
    worktree = git_routes.prepare_checkout(
        git_routes.PrepareRequest(folder=str(repo), mode="new_worktree", branch="", base="")
    )["folder"]
    first = chat.first(cwd=worktree)
    message = {"text": "What is wrong here?", "attachments": files}
    assert (
        chat.http.post(f"/api/agent-chat/sessions/{first}/messages", json=message).status_code
        == 202
    )
    sibling = chat.ask(first, repo, "openai-codex", attachments=files).json()

    path = dereference(files[0]["reference"])
    for folder in (Path(worktree), Path(sibling["cwd"])):
        assert (folder / path).read_bytes() == picture
        assert (folder / "notes.txt").read_text(encoding="utf-8") == "not tracked by git"
        assert git(folder, "status", "--porcelain") == "?? notes.txt"  # the drop hides itself


@pytest.mark.parametrize("reference", ["@../secret.txt", "@link.txt", "@gone.png", ""])
def test_only_a_file_of_the_project_is_brought_along(
    chat: Chat, repo: Path, tmp_path: Path, reference: str
) -> None:
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    try:
        (repo / "link.txt").symlink_to(tmp_path / "secret.txt")
    except OSError:
        pytest.skip("links need a privilege here")
    row = chat.ask(chat.first(), repo, "openai-codex", attachments=[{"reference": reference}])
    assert row.status_code == 201
    assert sorted(path.name for path in Path(row.json()["cwd"]).iterdir()) == [".git", "app.py"]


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
