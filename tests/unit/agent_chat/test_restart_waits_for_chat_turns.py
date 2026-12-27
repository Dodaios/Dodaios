"""An app restart that loads new code waits for what it would end: a chat turn, a round."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from dodaios.agent_chat import service as service_mod
from dodaios.agent_chat import turn_host_client
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore


@pytest.fixture
def chat(tmp_path, monkeypatch):
    service = AgentChatService(AgentChatStore(":memory:"))
    monkeypatch.setattr(turn_host_client, "_client", SimpleNamespace(connected=True, host_pid=42))
    state = {"pid": 42, "proto": turn_host_client.PROTOCOL_VERSION, "port": 1, "token": "test"}
    monkeypatch.setattr(turn_host_client, "_read_state", lambda path: state)
    monkeypatch.setattr(turn_host_client, "_host_alive", lambda state: True)
    monkeypatch.setattr(turn_host_client, "live_turn_ids", lambda: {"hosted"})
    yield service
    service.store.close()


def _working(
    service: AgentChatService, surface: str, tmp_path, *, provider: str = "claude-api"
) -> str:
    """A session on ``surface`` whose turn is running."""
    session = service.store.create_session(
        provider=provider, model="m", effort="", cwd=str(tmp_path), surface=surface
    )
    hosted = surface == "agent" or (surface == "jarvis" and provider == "antigravity")
    run = service_mod._Running("hosted" if hosted else "local", asyncio.Event())
    run.setup_task = None
    service._running[session.session_id] = run
    return session.session_id


async def test_a_thread_turn_in_the_turn_host_survives_a_restart(chat, tmp_path, monkeypatch):
    monkeypatch.setattr(turn_host_client, "host_available", lambda: True)
    _working(chat, "agent", tmp_path)
    assert chat.turns_a_restart_would_end() == []


async def test_a_lead_cli_turn_in_the_turn_host_survives_a_restart(chat, tmp_path, monkeypatch):
    monkeypatch.setattr(turn_host_client, "host_available", lambda: True)
    _working(chat, "jarvis", tmp_path, provider="antigravity")
    assert chat.turns_a_restart_would_end() == []


async def test_the_front_page_chat_and_a_created_agent_lose_their_turn(
    chat, tmp_path, monkeypatch
):
    monkeypatch.setattr(turn_host_client, "host_available", lambda: True)
    _working(chat, "agent", tmp_path)
    _working(chat, "jarvis", tmp_path, provider="antigravity")
    lead_brain = _working(chat, "jarvis", tmp_path, provider="openai")
    member = _working(chat, "society", tmp_path)
    assert chat.turns_a_restart_would_end() == [lead_brain, member]


async def test_without_a_turn_host_a_thread_turn_runs_in_this_process(
    chat, tmp_path, monkeypatch
):
    monkeypatch.setattr(turn_host_client, "host_available", lambda: False)
    thread = _working(chat, "agent", tmp_path)
    assert chat.turns_a_restart_would_end() == [thread]


async def test_auto_restart_waits_if_the_next_app_cannot_find_the_same_host(
    chat, tmp_path, monkeypatch
):
    monkeypatch.setattr(turn_host_client, "host_available", lambda: True)
    thread = _working(chat, "agent", tmp_path)
    assert chat.turns_a_restart_would_end() == []
    monkeypatch.setattr(turn_host_client, "_host_alive", lambda state: False)
    assert chat.turns_a_restart_would_end() == [thread]
    monkeypatch.setattr(turn_host_client, "_host_alive", lambda state: True)
    monkeypatch.setattr(turn_host_client._client, "host_pid", 43)
    assert chat.turns_a_restart_would_end() == [thread]
    monkeypatch.setattr(turn_host_client, "_client", None)
    assert chat.turns_a_restart_would_end() == [thread]


async def test_a_finished_turn_holds_nothing_back(chat, tmp_path, monkeypatch):
    monkeypatch.setattr(turn_host_client, "host_available", lambda: True)
    lead = _working(chat, "jarvis", tmp_path)
    chat._running.pop(lead)
    assert chat.turns_a_restart_would_end() == []


def _follower_idle(monkeypatch, state) -> bool:
    """What the server tells the follower of main: may the app restart now?"""
    from dodaios.core import main_follow
    from dodaios.ui.web.server import WebServer

    seen: dict = {}
    monkeypatch.setattr(main_follow, "start_follower", lambda **kwargs: seen.update(kwargs))
    server = WebServer.__new__(WebServer)
    server.app = SimpleNamespace(state=state)
    server.cfg = SimpleNamespace(agentic_ide=SimpleNamespace(follow_main=True))
    server._start_main_follower()
    return bool(seen["idle"]())


def test_following_main_restarts_only_when_no_chat_turn_would_be_lost(monkeypatch):
    busy = SimpleNamespace(turns_a_restart_would_end=lambda: ["lead"])
    quiet = SimpleNamespace(turns_a_restart_would_end=lambda: [])

    assert not _follower_idle(monkeypatch, SimpleNamespace(agent_chat=busy))
    assert _follower_idle(monkeypatch, SimpleNamespace(agent_chat=quiet))
    # No window ever opened a chat: the service was never built and runs nothing.
    assert _follower_idle(monkeypatch, SimpleNamespace(agent_chat=None))


def test_following_main_waits_for_a_running_learning_round(monkeypatch):
    running = SimpleNamespace(holds_restart=lambda: True)
    over = SimpleNamespace(holds_restart=lambda: False)

    assert not _follower_idle(monkeypatch, SimpleNamespace(self_improvement=running))
    assert _follower_idle(monkeypatch, SimpleNamespace(self_improvement=over))
    # The loop could not start in this app: there is no round to wait for.
    assert _follower_idle(monkeypatch, SimpleNamespace(self_improvement=None))
