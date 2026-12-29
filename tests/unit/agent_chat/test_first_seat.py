"""Setup ends with the first chat on a provider that can answer on this computer."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import default_selection as ds
from dodaios.ui.web.agent_chat_routes import first_seat, router

URL = "/api/agent-chat/lead/first-seat"


class Machine:
    """What is installed, signed in, saved and downloaded on a pretend computer."""

    def __init__(self) -> None:
        self.clis: dict[str, ds.ProviderAuth] = {}
        self.keys: dict[str, str] = {}
        self.local_model = ""


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch) -> Machine:
    box = Machine()

    async def health(_cfg: Any, provider: str) -> SimpleNamespace:
        return SimpleNamespace(status="error" if box.keys[provider] == "refused" else "unknown")

    async def plan(_cfg: Any) -> dict[str, Any]:
        ready = bool(box.local_model)
        return {"server_reachable": ready, "installed": ready, "model": box.local_model}

    monkeypatch.setattr(ds, "_detect_installed", lambda _chat: dict.fromkeys(box.clis, True))
    monkeypatch.setattr(ds, "_runner_ready_for_chat", lambda _row: True)
    monkeypatch.setattr(ds, "probe_auth", lambda cli: box.clis[cli])
    monkeypatch.setattr(ds, "collect_usage", lambda *_a, **_k: {})
    monkeypatch.setattr(ds, "collect_memory_preferences", lambda *_a: {})
    monkeypatch.setattr(ds, "probe_health", lambda *_a, **_k: ds.ProviderHealth(ds.HEALTH_HEALTHY))
    monkeypatch.setattr("dodaios.core.config.get_provider_secret", lambda name: box.keys.get(name))
    monkeypatch.setattr("dodaios.ui.web.provider_routes.provider_health", health)
    monkeypatch.setattr("dodaios.brain.ollama_quickstart.quickstart_plan", plan)
    return box


@pytest.fixture
def svc(tmp_path: Path) -> AgentChatService:
    return AgentChatService(AgentChatStore(":memory:"), default_cwd=lambda: str(tmp_path))


def _signed_in(cli: str) -> ds.ProviderAuth:
    return ds.ProviderAuth(ds.AUTH_SUBSCRIPTION, (f"{cli}:default",), f"{cli}:default", 1)


def _seat(svc: AgentChatService, pick: str = "", model: str = "") -> tuple[str, str, str]:
    asyncio.run(first_seat.seat_unused_lead(svc, None, pick, model))
    lead = svc.lead_session()
    assert lead is not None
    return lead.provider, lead.model, lead.account_id


def test_a_machine_with_only_codex_answers_on_codex(
    svc: AgentChatService, machine: Machine
) -> None:
    # The front page opened the lead before setup: the catalog's first row.
    assert svc.lead_session().provider == "claude-api"
    machine.clis = {"codex": _signed_in("codex")}
    assert _seat(svc) == ("openai-codex", "", "")
    selection = svc.store.chat_selection()
    assert selection is not None and selection.provider == "openai-codex"


def test_a_machine_with_only_a_local_model_answers_on_it(
    svc: AgentChatService, machine: Machine
) -> None:
    machine.local_model = "qwen3:8b"
    assert _seat(svc) == ("ollama", "qwen3:8b", "")


def test_login_comes_before_key_and_key_before_local_model(
    svc: AgentChatService, machine: Machine
) -> None:
    machine.local_model = "qwen3:8b"
    machine.keys = {"openai": "saved"}
    machine.clis = {"opencode": ds.ProviderAuth(ds.AUTH_SELF_MANAGED)}
    assert _seat(svc)[0] == "openai"
    machine.clis["devin"] = ds.ProviderAuth(ds.AUTH_SUBSCRIPTION)
    assert _seat(svc)[0] == "devin"


def test_a_refused_key_is_not_a_seat(svc: AgentChatService, machine: Machine) -> None:
    machine.keys = {"openai": "refused", "gemini": "saved"}
    assert _seat(svc)[0] == "gemini"


def test_the_persons_pick_wins(svc: AgentChatService, machine: Machine) -> None:
    machine.clis = {"claude": _signed_in("claude"), "codex": _signed_in("codex")}
    machine.keys = {"openai": "saved"}
    assert _seat(svc, "codex")[0] == "openai-codex"
    assert _seat(svc, "openai")[0] == "openai"
    assert _seat(svc, "ollama", "qwen3:8b") == ("ollama", "qwen3:8b", "")
    assert _seat(svc, "claude") == ("claude-api", "", "")


def test_a_key_beside_a_signed_out_cli_runs_on_the_key(
    svc: AgentChatService, machine: Machine
) -> None:
    machine.clis = {"claude": ds.ProviderAuth(ds.AUTH_SIGNED_OUT)}
    machine.keys = {"claude-api": "saved"}
    assert _seat(svc, "claude-api") == ("claude-api", "", "api-key")


def test_the_login_that_is_signed_in_is_used(svc: AgentChatService, machine: Machine) -> None:
    machine.clis = {
        "codex": ds.ProviderAuth(ds.AUTH_SUBSCRIPTION, ("codex:work",), "codex:default", 2)
    }
    assert _seat(svc) == ("openai-codex", "", "codex:work")


def test_a_cli_that_keeps_its_login_to_itself_is_the_last_resort(
    svc: AgentChatService, machine: Machine
) -> None:
    machine.clis = {"opencode": ds.ProviderAuth(ds.AUTH_SELF_MANAGED)}
    assert _seat(svc)[0] == "opencode"


def test_a_chat_the_person_wrote_in_keeps_its_provider(
    svc: AgentChatService, machine: Machine
) -> None:
    lead = svc.lead_session()
    message = {"kind": "user_message", "payload": {"text": "Say hi"}}
    svc.store.append_event(lead.session_id, message)
    machine.clis = {"codex": _signed_in("codex")}
    assert _seat(svc, "codex")[0] == "claude-api"
    svc.store.append_event(lead.session_id, {"kind": "conversation_cleared", "payload": {}})
    assert _seat(svc, "codex")[0] == "claude-api"


def test_nothing_usable_changes_nothing(svc: AgentChatService, machine: Machine) -> None:
    machine.clis = {"claude": ds.ProviderAuth(ds.AUTH_SIGNED_OUT)}
    assert asyncio.run(first_seat.seat_unused_lead(svc, None)) is False
    assert svc.store.chat_selection() is None


def test_the_route_takes_the_pick(svc: AgentChatService, machine: Machine) -> None:
    machine.clis = {"codex": _signed_in("codex")}
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = svc
    app.state.config = None
    with TestClient(app) as client:
        assert client.post(URL, json={"provider": "codex"}).json() == {"changed": True}
        assert client.get("/api/agent-chat/lead").json()["provider"] == "openai-codex"


def _state(svc: AgentChatService) -> tuple[str, str]:
    return asyncio.run(first_seat.seat_state(svc, None))


def _turn(svc: AgentChatService, status: str) -> None:
    lead = svc.lead_session()
    for event in (
        {"kind": "user_message", "payload": {"text": "Say hi"}},
        {"kind": "turn_finished", "payload": {"turn_id": "t", "status": status}},
    ):
        svc.store.append_event(lead.session_id, event)


def test_the_state_says_whether_a_first_message_gets_an_answer(
    svc: AgentChatService, machine: Machine
) -> None:
    machine.clis = {"claude": ds.ProviderAuth(ds.AUTH_SIGNED_OUT)}
    assert _state(svc) == ("missing", "")
    assert svc.lead_session().provider == "claude-api"
    assert _state(svc) == ("missing", "")
    machine.keys = {"openai": "saved"}
    assert _state(svc) == ("movable", "")
    assert _seat(svc)[0] == "openai"
    assert _state(svc) == ("ready", "OpenAI")


def test_a_cli_whose_login_nobody_can_check_is_never_called_ready(
    svc: AgentChatService, machine: Machine
) -> None:
    machine.clis = {"opencode": ds.ProviderAuth(ds.AUTH_SELF_MANAGED)}
    assert _seat(svc, "opencode")[0] == "opencode"
    assert _state(svc) == ("unverified", "OpenCode")


def test_a_key_the_seat_does_not_name_needs_a_move(
    svc: AgentChatService, machine: Machine
) -> None:
    # The CLI is there but signed out; the seat still runs it, not the key.
    machine.clis = {"claude": ds.ProviderAuth(ds.AUTH_SIGNED_OUT)}
    machine.keys = {"claude-api": "saved"}
    svc.lead_session()
    assert _state(svc)[0] == "movable"


def test_a_chat_that_only_ever_failed_moves_to_what_was_connected_since(
    svc: AgentChatService, machine: Machine
) -> None:
    _turn(svc, "error")
    assert _state(svc) == ("missing", "")
    machine.clis = {"codex": _signed_in("codex")}
    assert _state(svc)[0] == "movable"
    assert _seat(svc)[0] == "openai-codex"


@pytest.mark.parametrize("status", ["done", "interrupted"])
def test_an_answered_chat_keeps_its_provider(
    svc: AgentChatService, machine: Machine, status: str
) -> None:
    _turn(svc, status)
    _turn(svc, "error")
    machine.clis = {"codex": _signed_in("codex")}
    assert _state(svc)[0] == "ready"
    assert _seat(svc)[0] == "claude-api"


def test_the_route_tells_the_state(svc: AgentChatService, machine: Machine) -> None:
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = svc
    app.state.config = None
    with TestClient(app) as client:
        assert client.get(URL).json() == {"state": "missing", "label": ""}
