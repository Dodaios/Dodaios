"""Tests for F6: Seamless mid-thread runner/model switching."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import provider_failover
from dodaios.agent_chat.context_handover import HANDOVER_CLOSE, HANDOVER_OPEN
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.mid_thread_switch import (
    RUNNER_SWITCHED_EVENT,
    switch_session_runner,
)
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.agent_chat.runner_cli.turn import _prepare_handover_prompt
from dodaios.agent_chat.service import AgentChatService, NoSuchSession, SessionBusy
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_runtimes import RUNNER_RUNTIMES
from dodaios.ui.web.agent_chat_switch_routes import router as switch_router


def _make_service(tmp_path: Path) -> AgentChatService:
    store = AgentChatStore(tmp_path / "agent_chat.db")
    return AgentChatService(store=store)


def _seed_conversation(
    service: AgentChatService, session_id: str, *, provider: str, model: str, runner: str
) -> None:
    service.store.append_event(
        session_id,
        make_event(
            "user_message",
            {"text": "Refactor the auth middleware to support JWT refresh."},
        ),
    )
    service.store.append_event(
        session_id,
        make_event(
            "turn_started",
            {"turn_id": "t-1", "provider": provider, "model": model, "runner": runner},
        ),
    )
    service.store.append_event(
        session_id,
        make_event(
            "assistant_text",
            {
                "turn_id": "t-1",
                "message_id": "m-1",
                "text": "Updated auth.py with refresh token rotation.",
            },
        ),
    )
    service.store.append_event(
        session_id,
        make_event("turn_finished", {"turn_id": "t-1", "status": "done", "duration_ms": 1200}),
    )


def test_cross_family_switch_preserves_session_clears_vendor_and_builds_handover(
    tmp_path: Path,
) -> None:
    svc = _make_service(tmp_path)
    cwd = str(tmp_path / "repo")
    session = svc.create_session(
        provider="openai-codex",
        model="gpt-5-codex",
        cwd=cwd,
        surface="agent",
    )
    svc.store.update_session(session.session_id, vendor_session="codex-native-123")
    svc.store.set_cli_title(session.session_id, "JWT Refresh Investigation")
    _seed_conversation(
        svc,
        session.session_id,
        provider="openai-codex",
        model="gpt-5-codex",
        runner="codex-cli",
    )

    result = switch_session_runner(
        svc,
        session.session_id,
        runner="agy-cli",
        model="gemini-3-pro",
    )

    assert result.session_id == session.session_id
    assert result.from_runner == "codex-cli"
    assert result.to_runner == "agy-cli"
    assert result.from_model == "gpt-5-codex"
    assert result.to_model == "gemini-3-pro"
    assert result.cleared_vendor_session is True
    assert result.carried_messages == 2
    assert HANDOVER_OPEN in result.pending_handover
    assert HANDOVER_CLOSE in result.pending_handover
    assert "JWT refresh" in result.pending_handover

    reloaded = svc.store.get_session(session.session_id)
    assert reloaded is not None
    assert reloaded.session_id == session.session_id
    assert reloaded.cwd == cwd
    assert reloaded.provider == "antigravity"
    assert reloaded.model == "gemini-3-pro"
    assert reloaded.vendor_session == ""
    assert reloaded.cli_title == "JWT Refresh Investigation"
    assert reloaded.pending_handover == result.pending_handover

    events = svc.store.list_events(session.session_id)
    session_updates = [ev for ev in events if ev["kind"] == "session_updated"]
    assert session_updates[-1]["payload"]["cli_title"] == "JWT Refresh Investigation"
    switched = [ev for ev in events if ev["kind"] == RUNNER_SWITCHED_EVENT]
    assert len(switched) == 1
    assert switched[0]["payload"]["from_runner"] == "codex-cli"
    assert switched[0]["payload"]["to_runner"] == "agy-cli"
    assert switched[0]["payload"]["from_model"] == "gpt-5-codex"
    assert switched[0]["payload"]["to_model"] == "gemini-3-pro"
    assert switched[0]["payload"]["carried_messages"] == 2
    # Original timeline events remain intact
    assert any(ev["kind"] == "user_message" for ev in events)
    assert any(ev["kind"] == "assistant_text" for ev in events)


def test_same_family_model_switch_keeps_vendor_session(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    session = svc.create_session(
        provider="openai-codex",
        model="gpt-5-codex",
        cwd=str(tmp_path),
        surface="agent",
    )
    svc.store.update_session(session.session_id, vendor_session="codex-native-999")

    result = switch_session_runner(
        svc,
        session.session_id,
        runner="codex-cli",
        model="gpt-5.2-codex",
    )

    assert result.cleared_vendor_session is False
    assert result.from_runner == "codex-cli"
    assert result.to_runner == "codex-cli"
    assert result.to_model == "gpt-5.2-codex"
    reloaded = svc.store.get_session(session.session_id)
    assert reloaded is not None
    assert reloaded.vendor_session == "codex-native-999"
    assert reloaded.model == "gpt-5.2-codex"


def test_supports_all_cli_runners_and_acp_runtimes(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    session = svc.create_session(
        provider="openai-codex",
        model="",
        cwd=str(tmp_path),
        surface="agent",
    )

    for runner_id in sorted(CLI_RUNNERS):
        res = switch_session_runner(svc, session.session_id, runner=runner_id, model="m-test")
        assert res.to_runner == runner_id
        assert res.to_model == "m-test"

    for acp_runner, runtime_name in sorted(RUNNER_RUNTIMES.items()):
        res = switch_session_runner(svc, session.session_id, runner=acp_runner, model="acp-model")
        assert res.to_runner == acp_runner
        reloaded = svc.store.get_session(session.session_id)
        assert reloaded is not None
        assert reloaded.runtime == runtime_name
        assert reloaded.model == "acp-model"


def test_pending_handover_is_injected_into_next_cli_turn_prompt(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    session = svc.create_session(
        provider="openai-codex",
        model="gpt-5-codex",
        cwd=str(tmp_path),
        surface="agent",
    )
    _seed_conversation(
        svc,
        session.session_id,
        provider="openai-codex",
        model="gpt-5-codex",
        runner="codex-cli",
    )
    switch_session_runner(svc, session.session_id, runner="agy-cli", model="gemini-3-pro")
    updated = svc.store.get_session(session.session_id)
    assert updated is not None
    assert updated.pending_handover

    async def _noop_emit(_: dict[str, Any]) -> None:
        return None

    async def _noop_ask(*_: Any) -> str:
        return "allow"

    handle = TurnHandle(
        session=updated,
        turn_id="t-2",
        emit=_noop_emit,
        request_approval=_noop_ask,
        cancel=asyncio.Event(),
        history=svc.store.list_events(session.session_id),
    )
    prompt = asyncio.run(
        _prepare_handover_prompt(
            handle,
            "Now add unit tests for token expiry.",
            "agy-cli",
            resume=None,
            identity=False,
        )
    )
    assert HANDOVER_OPEN in prompt
    assert "JWT refresh" in prompt
    assert prompt.endswith("Now add unit tests for token expiry.")


def test_switch_errors_not_found_busy_and_invalid_runner(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    with pytest.raises(NoSuchSession):
        switch_session_runner(svc, "missing-id", runner="codex-cli")

    session = svc.create_session(provider="openai-codex", cwd=str(tmp_path), surface="agent")
    with pytest.raises(ValueError, match="Unsupported runner"):
        switch_session_runner(svc, session.session_id, runner="nonexistent-cli")

    svc.is_running = lambda sid: sid == session.session_id  # type: ignore[method-assign]
    with pytest.raises(SessionBusy):
        switch_session_runner(svc, session.session_id, runner="agy-cli")


def test_http_switch_runner_route(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    session = svc.create_session(
        provider="openai-codex",
        model="gpt-5-codex",
        cwd=str(tmp_path),
        surface="agent",
    )
    _seed_conversation(
        svc,
        session.session_id,
        provider="openai-codex",
        model="gpt-5-codex",
        runner="codex-cli",
    )

    app = FastAPI()
    app.state.agent_chat = svc
    app.include_router(switch_router)
    client = TestClient(app)

    resp = client.post(
        f"/api/agent-chat/sessions/{session.session_id}/switch-runner",
        json={"runner": "agy-cli", "model": "gemini-3-pro"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["session_id"] == session.session_id
    assert body["from_runner"] == "codex-cli"
    assert body["to_runner"] == "agy-cli"
    assert body["to_model"] == "gemini-3-pro"

    missing = client.post(
        "/api/agent-chat/sessions/does-not-exist/switch-runner",
        json={"runner": "agy-cli", "model": ""},
    )
    assert missing.status_code == 404

    invalid = client.post(
        f"/api/agent-chat/sessions/{session.session_id}/switch-runner",
        json={"runner": "bogus-runner", "model": ""},
    )
    assert invalid.status_code == 400


def test_http_switch_runner_retries_cached_exhausted_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(provider_failover, "_state_path", lambda: tmp_path / "failover.json")
    provider_failover.reset(clear_disk=True)
    provider_failover.mark_exhausted("claude", None)
    svc = _make_service(tmp_path)
    session = svc.create_session(
        provider="openai-codex", model="gpt-6-sol", cwd=str(tmp_path), surface="agent"
    )
    app = FastAPI()
    app.state.agent_chat = svc
    app.include_router(switch_router)

    response = TestClient(app).post(
        f"/api/agent-chat/sessions/{session.session_id}/switch-runner",
        json={"runner": "claude-cli", "model": "claude-opus-5-6"},
    )

    assert response.status_code == 200
    assert not provider_failover.is_exhausted("claude")
