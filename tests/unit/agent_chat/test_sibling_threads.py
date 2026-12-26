"""One first message for several models, each in a worktree of its own."""

from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import service
from dodaios.agent_chat.catalog import API_KEY_ACCOUNT
from dodaios.agent_chat.permissions import ladder_key, permission_modes
from dodaios.agent_chat.service import AgentChatService, resolve_runner
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import thread_folders
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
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
                raise self.refuse
            self.sent.append((session_id, text, attachments))
            return f"turn-{len(self.sent)}"

        monkeypatch.setattr(self.service, "send", send)
        # Claude runs through its CLI here, whatever this machine has installed.
        monkeypatch.setattr(service, "_claude_cli_installed", lambda: True)
        app = FastAPI()
        app.include_router(router)
        app.state.agent_chat = self.service
        self.http = TestClient(app)

    def first(self, **more: Any) -> str:
        seat = {"provider": "claude-api", "model": "claude-opus-5-6", "surface": "agent", **more}
        return self.service.create_session(**seat).session_id

    def ask(self, session_id: str, folder: Path, provider: str, **more: Any) -> Any:
        body = {"provider": provider, "folder": str(folder), "text": "Fix the login", **more}
        return self.http.post(f"/api/agent-chat/sessions/{session_id}/siblings", json=body)


@pytest.fixture
def chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Chat:
    return Chat(tmp_path, monkeypatch)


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
        ({"permission_mode": "auto"}, "openai-codex", ("auto", ""), False),
        ({"permission_mode": "bypassPermissions"}, "openai-codex", ("full-access", ""), False),
        (
            {"permission_mode": "plan", "build_mode": "default"},
            "openai-codex",
            ("plan", "approve-for-me"),
            False,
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
    asked["account"] = account
    told = chat.http.get("/api/agent-chat/sibling-access", params=asked).json()[provider]
    seat = account if provider == "claude-api" else ""
    ladder = ladder_key("agent", resolve_runner(provider, surface="agent", account_id=seat))
    label = next(mode.label for mode in permission_modes(ladder) if mode.id == expected[0])
    assert told == {"label": label, "more": said}


def test_the_subscription_goes_along_only_within_one_provider(chat: Chat, repo: Path) -> None:
    first = chat.first(account_id="claude:work")
    assert chat.ask(first, repo, "claude-api").json()["account_id"] == "claude:work"
    assert chat.ask(first, repo, "openai-codex").json()["account_id"] == ""


def test_a_message_that_does_not_go_out_leaves_nothing_behind(chat: Chat, repo: Path) -> None:
    first = chat.first()
    chat.refuse = ValueError("Codex is not signed in")
    answer = chat.ask(first, repo, "openai-codex")
    assert (answer.status_code, answer.json()["detail"]) == (400, "Codex is not signed in")
    assert [row.session_id for row in chat.service.store.list_sessions()] == [first]
    assert git(repo, "worktree", "list").count("\n") == 0
    assert git(repo, "branch", "--format=%(refname:short)") == "main"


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
