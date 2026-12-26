"""A context handover out of a provider-cloud thread lands where the new agent can run.

A provider cloud runs only its own provider's agent: a Claude cloud session
cannot host a Codex turn. Handing a cloud thread to another agent used to keep
the thread on ``cloud`` (in place) — the next turn then failed with "Provider
cloud execution is not supported" — or silently dropped the cloud repository
(new thread). Now the thread moves to the target agent's own cloud, or back to
this computer when that agent has none.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import thread_commands
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli.cloud import handover_placement
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.thread_sessions import handover_placement as thread_placement
from dodaios.agentic_ide import github_clone
from dodaios.ui.web import agent_chat_routes


@pytest.mark.parametrize(
    ("computer_id", "source", "target", "expected"),
    [
        # Into another agent's own cloud: that cloud, without the old environment.
        ("cloud", "claude-cli", "codex-cli", "cloud"),
        ("cloud:env_1", "codex-cli", "claude-cli", "cloud"),
        ("cloud", "codex-cli", "devin-cli", "cloud"),
        # An agent with no cloud of its own runs on this computer.
        ("cloud", "claude-cli", "agy-cli", ""),
        ("cloud:env_1", "claude-cli", "opencode-cli", ""),
        ("cloud", "codex-cli", "api", ""),
        # Same agent (another model): stays exactly where it is.
        ("cloud:env_1", "claude-cli", "claude-cli", "cloud:env_1"),
        # Not a cloud thread: the machine never changes.
        ("", "claude-cli", "codex-cli", ""),
        ("ssh-box", "claude-cli", "agy-cli", "ssh-box"),
    ],
)
def test_handover_placement(computer_id, source, target, expected):
    assert handover_placement(computer_id, source, target) == expected


def _turn(text: str = "Fix the login redirect") -> list[dict]:
    return [
        make_event("user_message", {"text": text}),
        make_event("turn_started", {"turn_id": "t1", "provider": "claude-api", "model": "m"}),
        make_event("assistant_text", {"turn_id": "t1", "text": "Done."}),
        make_event("turn_finished", {"turn_id": "t1", "status": "done"}),
    ]


@pytest.fixture
def client(tmp_path, monkeypatch, approved_chat_folder):
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    app = FastAPI()
    app.include_router(agent_chat_routes.router)
    app.state.agent_chat = AgentChatService(AgentChatStore(tmp_path / "chat.db"))
    return TestClient(app), app.state.agent_chat


def _cloud_thread(svc, cwd: str):
    src = svc.store.create_session(
        provider="claude-api",
        model="claude-fable-5-2",
        effort="",
        cwd=cwd,
        title="Cloud work",
        surface="agent",
        computer_id="cloud",
        cloud_repo="octo/app",
        cloud_branch="main",
    )
    svc.store.update_session(src.session_id, vendor_session="session_01abc")
    for event in _turn():
        svc.store.append_event(src.session_id, event)
    return src


def test_new_thread_on_an_agent_with_its_own_cloud_stays_in_the_cloud(client, tmp_path):
    http, svc = client
    src = _cloud_thread(svc, str(tmp_path))

    res = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/handover",
        json={"provider": "openai-codex", "mode": "new_thread", "send_now": False},
    )

    assert res.status_code == 201, res.text
    body = res.json()
    assert body["computer_id"] == "cloud"
    assert body["cloud_repo"] == "octo/app"
    assert body["cloud_branch"] == "main"
    assert not body["vendor_session"]


def test_new_thread_on_an_agent_without_a_cloud_runs_on_this_computer(client, tmp_path):
    http, svc = client
    src = _cloud_thread(svc, str(tmp_path))

    res = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/handover",
        json={"provider": "antigravity", "mode": "new_thread", "send_now": False},
    )

    assert res.status_code == 201, res.text
    body = res.json()
    assert body["computer_id"] == ""
    assert body["cloud_repo"] == ""
    assert body["cwd"] == str(tmp_path)


def test_in_place_handover_moves_the_thread_off_a_cloud_the_agent_cannot_use(client, tmp_path):
    http, svc = client
    src = _cloud_thread(svc, str(tmp_path))

    res = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/handover",
        json={"provider": "antigravity", "mode": "in_place", "send_now": False},
    )

    assert res.status_code == 201, res.text
    updated = svc.store.get_session(src.session_id)
    assert updated is not None
    assert updated.provider == "antigravity"
    assert updated.computer_id == ""
    assert not updated.vendor_session
    patches = [e for e in svc.store.list_events(src.session_id) if e["kind"] == "session_updated"]
    assert patches and patches[-1]["payload"]["computer_id"] == ""


def test_in_place_handover_to_another_cloud_agent_keeps_the_cloud(client, tmp_path):
    http, svc = client
    src = _cloud_thread(svc, str(tmp_path))
    svc.store.update_session(src.session_id, computer_id="cloud:env_claude")

    res = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/handover",
        json={"provider": "openai-codex", "mode": "in_place", "send_now": False},
    )

    assert res.status_code == 201, res.text
    updated = svc.store.get_session(src.session_id)
    assert updated is not None and updated.computer_id == "cloud"
    assert updated.cloud_repo == "octo/app"


def test_leaving_the_cloud_opens_the_repository_folder_on_this_computer(tmp_path, monkeypatch):
    store = AgentChatStore(tmp_path / "chat.db")
    svc = AgentChatService(store, default_cwd=lambda *_: str(tmp_path))
    clone = tmp_path / "clones" / "app"
    clone.mkdir(parents=True)
    monkeypatch.setattr(github_clone, "linked_folders", lambda: {"octo/app": str(clone)})
    src = _cloud_thread(svc, str(tmp_path / "gone"))

    assert thread_placement(src, "claude-cli", "agy-cli") == ("", str(clone))
    # Staying in a cloud never touches the folder.
    assert thread_placement(src, "claude-cli", "codex-cli") == ("cloud", str(tmp_path / "gone"))
    store.close()


@pytest.mark.asyncio
async def test_slash_handover_moves_a_cloud_thread_to_this_computer(tmp_path):
    store = AgentChatStore(tmp_path / "chat.db")
    svc = AgentChatService(store, default_cwd=lambda *_: str(tmp_path))
    src = _cloud_thread(svc, str(tmp_path))

    outcome = await thread_commands.execute(svc, src, "claude-cli", "/handover gemini-4-neon")

    assert outcome.handled is True
    updated = store.get_session(src.session_id)
    assert updated is not None
    assert updated.provider == "antigravity"
    assert updated.computer_id == ""
    store.close()
