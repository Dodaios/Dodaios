"""Portable context handover across coding-agent runners, models, routes, and slash commands."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import (
    context_handover,
    provider_failover,
    runner_api,
    runner_cli,
    thread_commands,
    typeahead,
)
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli.drive import _Outcome
from dodaios.agent_chat.runner_cli.plans import _PLANNERS
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_runtimes import RUNNER_RUNTIMES
from dodaios.ui.web import agent_chat_routes


def _sample_turn_events(
    turn_id: str,
    *,
    provider: str = "claude-api",
    model: str = "claude-fable-5-2",
    runner: str = "claude-cli",
    user: str = "Fix the login redirect bug",
    assistant: str = "Updated auth.py and verified tests pass.",
    edited: str = "src/auth.py",
    command: str = "pytest tests/test_auth.py",
    cmd_output: str = "12 passed",
    cmd_error: bool = False,
    status: str = "done",
) -> list[dict[str, Any]]:
    call_edit = f"call-edit-{turn_id}"
    call_cmd = f"call-cmd-{turn_id}"
    return [
        make_event("user_message", {"text": user}),
        make_event(
            "turn_started",
            {"turn_id": turn_id, "provider": provider, "model": model, "runner": runner},
        ),
        make_event(
            "tool_call",
            {
                "turn_id": turn_id,
                "call_id": call_edit,
                "name": "Edit",
                "input": {"file_path": edited},
                "summary": edited,
            },
        ),
        make_event(
            "tool_result",
            {"turn_id": turn_id, "call_id": call_edit, "output": "ok", "is_error": False},
        ),
        make_event(
            "tool_call",
            {
                "turn_id": turn_id,
                "call_id": call_cmd,
                "name": "Bash",
                "input": {"command": command},
                "summary": command,
            },
        ),
        make_event(
            "tool_result",
            {
                "turn_id": turn_id,
                "call_id": call_cmd,
                "output": cmd_output,
                "is_error": cmd_error,
            },
        ),
        make_event(
            "assistant_text", {"turn_id": turn_id, "message_id": f"m-{turn_id}", "text": assistant}
        ),
        make_event("turn_finished", {"turn_id": turn_id, "status": status}),
    ]


# ------------------------------------------------------------ core engine


def test_build_handover_empty_returns_none():
    assert (
        context_handover.build_handover(
            [],
            to_provider="antigravity",
            to_model="gemini-4-neon",
            runner="agy-cli",
            active_prompt="Next step",
        )
        is None
    )


def test_build_handover_transfers_short_conversation_intact():
    events = _sample_turn_events("t1") + _sample_turn_events(
        "t2",
        user="Add regression coverage for expired tokens",
        assistant="Added test_expired_token in tests/test_auth.py.",
        edited="tests/test_auth.py",
    )
    packet = context_handover.build_handover(
        events,
        to_provider="antigravity",
        to_model="gemini-4-neon",
        runner="agy-cli",
        active_prompt="Now refactor the session store",
        cwd="/repo/app",
        session_id="sess-1",
    )
    assert packet is not None
    assert packet.reason == "provider_switch"
    assert packet.from_provider == "claude-api"
    assert packet.from_model == "claude-fable-5-2"
    assert packet.from_label == "Claude Fable 5.2"
    assert packet.to_label == "Gemini 4 Neon"
    assert packet.turns_included == 2
    assert packet.turns_total == 2
    assert packet.omitted_turns == 0
    assert "Fix the login redirect bug" in packet.block
    assert "Add regression coverage for expired tokens" in packet.block
    assert "src/auth.py" in packet.block
    assert "tests/test_auth.py" in packet.block
    assert "pytest tests/test_auth.py" in packet.block
    combined = packet.apply("Now refactor the session store")
    assert combined.startswith(context_handover.HANDOVER_OPEN)
    assert combined.endswith("\n\nNow refactor the session store")


def test_build_handover_budgets_long_history_keeps_first_and_newest_and_writes_overflow(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "dodaios.core.private_tmp.private_temp_folder",
        lambda name: tmp_path,
    )
    events: list[dict[str, Any]] = []
    for idx in range(1, 15):
        events.extend(
            _sample_turn_events(
                f"t{idx}",
                user=f"Turn {idx} request: " + ("context details " * 80),
                assistant=f"Turn {idx} response: " + ("work log " * 80),
                edited=f"src/file_{idx}.py",
            )
        )
    newest_prompt = "Do not truncate this newest prompt even when history is huge."
    packet = context_handover.build_handover(
        events,
        to_provider="antigravity",
        to_model="gemini-4-neon",
        runner="agy-cli",
        active_prompt=newest_prompt,
        session_id="long-sess",
        cap_tokens=1_200,
        local=True,
    )
    assert packet is not None
    assert packet.omitted_turns > 0
    assert packet.turns_total == 14
    assert "Turn 1 request:" in packet.block
    assert "Turn 14 response:" in packet.block
    assert "omitted to fit budget" in packet.block
    assert "src/file_7.py" in packet.block  # thread-wide edited file preserved despite omission
    assert packet.transcript_path and Path(packet.transcript_path).is_file()
    assert packet.transcript_path in packet.block
    combined = packet.apply(newest_prompt)
    assert combined.endswith(newest_prompt)


def test_build_handover_remote_omits_local_temp_path():
    events: list[dict[str, Any]] = []
    for idx in range(1, 12):
        events.extend(
            _sample_turn_events(
                f"t{idx}",
                user=f"Step {idx}: " + ("x" * 1200),
                assistant=f"Done {idx}: " + ("y" * 1200),
            )
        )
    packet = context_handover.build_handover(
        events,
        to_provider="antigravity",
        to_model="gemini-4-neon",
        runner="agy-cli",
        active_prompt="Continue remotely",
        session_id="remote-sess",
        cap_tokens=1_024,
        local=False,
    )
    assert packet is not None
    assert packet.omitted_turns > 0
    assert packet.transcript_path == ""
    assert "saved at" not in packet.block


def test_runner_capability_covers_all_planners_acp_and_api():
    all_runners = set(_PLANNERS) | set(RUNNER_RUNTIMES) | {"api", "brain"}
    for runner in sorted(all_runners):
        cap = context_handover.capability_for_runner(runner)
        assert cap["supported"] is True
        expected_mode = "compact" if runner in context_handover.ARGV_PROMPT_RUNNERS else "full"
        assert cap["mode"] == expected_mode
        assert cap["max_tokens"] >= 1_024


def test_argv_runner_respects_compact_cap():
    events: list[dict[str, Any]] = []
    for idx in range(1, 12):
        events.extend(
            _sample_turn_events(
                f"t{idx}",
                user=f"Step {idx}: " + ("a" * 2000),
                assistant=f"Reply {idx}: " + ("b" * 2000),
            )
        )
    packet = context_handover.build_handover(
        events,
        to_provider="grok-build",
        to_model="grok-4",
        runner="grok-cli",
        active_prompt="Continue on Grok",
        local=False,
    )
    assert packet is not None
    assert len(packet.block) <= context_handover.ARGV_HANDOVER_MAX_CHARS + 500


def test_token_cap_env_clamps_bounds(monkeypatch):
    monkeypatch.setenv(context_handover.TOKEN_CAP_ENV, "200")
    assert context_handover.token_cap() == context_handover.MIN_TOKEN_CAP
    monkeypatch.setenv(context_handover.TOKEN_CAP_ENV, "999999")
    assert context_handover.token_cap() == context_handover.MAX_TOKEN_CAP
    monkeypatch.setenv(context_handover.TOKEN_CAP_ENV, "not-a-number")
    assert context_handover.token_cap() == context_handover.DEFAULT_TOKEN_CAP


# ------------------------------------------------------------ runner integration


@pytest.mark.asyncio
async def test_cli_turn_injects_handover_on_provider_switch_and_not_on_resume(
    tmp_path, monkeypatch
):
    store = AgentChatStore(tmp_path / "chat.db")
    session = store.create_session(
        provider="antigravity",
        model="gemini-4-neon",
        effort="high",
        cwd=str(tmp_path),
        surface="agent",
    )
    history = _sample_turn_events("t1", provider="claude-api", model="claude-fable-5-2")
    emitted: list[dict[str, Any]] = []
    captured: list[tuple[str, str | None]] = []

    async def fake_run_cli_once(handle, user_text, runner, resume, *, identity=None, bridge=None):
        captured.append((user_text, resume))
        return _Outcome("done", None, {}, None, "agy-conv-1")

    monkeypatch.setattr(runner_cli, "_run_cli_once", fake_run_cli_once)

    async def emit(ev: dict[str, Any]) -> None:
        emitted.append(ev)

    async def ask(*_args: Any) -> str:
        return "allow"

    handle = runner_api.TurnHandle(
        session=session,
        turn_id="t2",
        emit=emit,
        request_approval=ask,
        cancel=asyncio.Event(),
        history=history,
    )
    vendor = await runner_cli.run_cli_turn(handle, "Now add tests for auth", "agy-cli")
    assert vendor == "agy-conv-1"
    assert len(captured) == 1
    sent_prompt, sent_resume = captured[0]
    assert sent_resume is None
    assert context_handover.HANDOVER_OPEN in sent_prompt
    assert "Claude Fable 5.2" in sent_prompt
    assert "Gemini 4 Neon" in sent_prompt
    assert "Fix the login redirect bug" in sent_prompt
    assert sent_prompt.endswith("Now add tests for auth")
    handover_notices = [
        ev
        for ev in emitted
        if ev["kind"] == "notice"
        and ev["payload"].get("kind") == context_handover.HANDOVER_NOTICE_KIND
    ]
    assert len(handover_notices) == 1
    assert handover_notices[0]["payload"]["from_provider"] == "claude-api"
    assert handover_notices[0]["payload"]["to_provider"] == "antigravity"

    # Turn 3 resumes the new Antigravity conversation natively -> no repeated handover.
    resumed_session = store.update_session(session.session_id, vendor_session="agy-conv-1")
    assert resumed_session is not None
    emitted.clear()
    captured.clear()
    handle3 = runner_api.TurnHandle(
        session=resumed_session,
        turn_id="t3",
        emit=emit,
        request_approval=ask,
        cancel=asyncio.Event(),
        history=history,
    )
    await runner_cli.run_cli_turn(handle3, "Run ruff too", "agy-cli")
    assert len(captured) == 1
    assert captured[0][1] == "agy-conv-1"
    assert context_handover.HANDOVER_OPEN not in captured[0][0]
    assert not any(
        ev["kind"] == "notice"
        and ev["payload"].get("kind") == context_handover.HANDOVER_NOTICE_KIND
        for ev in emitted
    )
    store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("computer", ["", "cloud"])
async def test_cli_turn_hands_over_context_when_resume_is_lost(tmp_path, monkeypatch, computer):
    store = AgentChatStore(tmp_path / "chat.db")
    session = store.create_session(
        provider="openai-codex",
        model="gpt-5.6-sol",
        effort="",
        cwd=str(tmp_path),
        surface="agent",
        computer_id=computer,
    )
    session = store.update_session(session.session_id, vendor_session="dead-session-id")
    assert session is not None
    history = _sample_turn_events(
        "t1", provider="openai-codex", model="gpt-5.6-sol", runner="codex-cli"
    )
    emitted: list[dict[str, Any]] = []
    calls: list[tuple[str, str | None]] = []

    async def fake_run_cli_once(handle, user_text, runner, resume, *, identity=None, bridge=None):
        calls.append((user_text, resume))
        if resume:
            return _Outcome("error", "session not found", {}, None, None)
        return _Outcome("done", None, {}, None, "fresh-codex-id")

    monkeypatch.setattr(runner_cli, "_run_cli_once", fake_run_cli_once)

    async def emit(ev: dict[str, Any]) -> None:
        emitted.append(ev)

    async def ask(*_args: Any) -> str:
        return "allow"

    handle = runner_api.TurnHandle(
        session=session,
        turn_id="t2",
        emit=emit,
        request_approval=ask,
        cancel=asyncio.Event(),
        history=history,
    )
    vendor = await runner_cli.run_cli_turn(handle, "Keep going", "codex-cli")
    if computer == "cloud":
        assert [resume for _, resume in calls] == ["dead-session-id"]
        assert emitted[-1]["payload"]["status"] == "error"
        assert store.get_session(session.session_id).vendor_session == "dead-session-id"
        store.close()
        return
    assert vendor == "fresh-codex-id"
    assert len(calls) == 2
    assert calls[0][1] == "dead-session-id"
    assert context_handover.HANDOVER_OPEN not in calls[0][0]
    assert calls[1][1] is None
    assert context_handover.HANDOVER_OPEN in calls[1][0]
    assert calls[1][0].endswith("Keep going")
    notices = [
        ev
        for ev in emitted
        if ev["kind"] == "notice"
        and ev["payload"].get("kind") == context_handover.HANDOVER_NOTICE_KIND
    ]
    assert len(notices) == 1
    assert notices[0]["payload"]["reason"] == "resume_lost"
    store.close()


def test_runner_api_flattens_foreign_cli_tools_but_keeps_native_api_tools():
    cli_events = _sample_turn_events(
        "t1", provider="claude-api", model="claude-fable-5-2", runner="claude-cli"
    )
    api_events = _sample_turn_events("t2", provider="gemini", model="gemini-4-neon", runner="api")
    messages = runner_api.messages_from_events(
        cli_events + api_events,
        target_provider="gemini",
        target_runner="api",
    )
    # Foreign Claude CLI tool calls become readable text rather than raw `tool_use` blocks.
    roles = [m.role for m in messages]
    assert "user" in roles
    # Only the native Gemini API turn emits role="tool" messages (2 calls in t2).
    tool_msgs = [m for m in messages if m.role == "tool"]
    assert len(tool_msgs) == 2
    assert all(m.tool_call_id and m.tool_call_id.endswith("t2") for m in tool_msgs)
    # The foreign turn's activity is preserved in text.
    assistant_texts = [
        m.content for m in messages if m.role == "assistant" and isinstance(m.content, str)
    ]
    assert any(
        "Earlier agent called Edit" in txt and "src/auth.py" in txt for txt in assistant_texts
    )


# ------------------------------------------------------------ routes & slash command


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    app = FastAPI()
    app.include_router(agent_chat_routes.router)
    app.state.agent_chat = AgentChatService(AgentChatStore(tmp_path / "chat.db"))
    return TestClient(app), app.state.agent_chat


def test_handover_route_in_place_and_new_thread(client):
    http, svc = client
    src = svc.store.create_session(
        provider="claude-api",
        model="claude-fable-5-2",
        effort="high",
        cwd="",
        title="Auth refactor",
        surface="agent",
    )
    svc.store.update_session(src.session_id, vendor_session="11111111-2222-3333-4444-555555555555")
    for ev in _sample_turn_events("t1"):
        svc.store.append_event(src.session_id, ev)

    # 1. Hand over to a new thread on Antigravity / Gemini 4 Neon.
    res = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/handover",
        json={
            "provider": "antigravity",
            "model": "gemini-4-neon",
            "effort": "xhigh",
            "mode": "new_thread",
            "title": "Auth refactor (handover)",
            "send_now": False,
        },
    )
    assert res.status_code == 201
    created = res.json()
    assert created["session_id"] != src.session_id
    assert created["provider"] == "antigravity"
    assert created["model"] == "gemini-4-neon"
    assert not created["vendor_session"]
    # Source thread stays intact.
    source_after = svc.store.get_session(src.session_id)
    assert source_after is not None and source_after.provider == "claude-api"
    # Completed turns were copied into the new thread.
    copied_kinds = [e["kind"] for e in svc.store.list_events(created["session_id"])]
    assert "user_message" in copied_kinds and "turn_finished" in copied_kinds

    # 2. Hand over in place (same thread, clearing vendor_session).
    in_place = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/handover",
        json={
            "provider": "antigravity",
            "model": "gemini-4-neon",
            "mode": "in_place",
            "send_now": False,
        },
    )
    assert in_place.status_code == 201
    updated = svc.store.get_session(src.session_id)
    assert updated is not None
    assert updated.provider == "antigravity"
    assert updated.model == "gemini-4-neon"
    assert not updated.vendor_session


def test_patch_provider_refuses_while_running_and_emits_cleared_vendor_session(client, monkeypatch):
    http, svc = client
    src = svc.store.create_session(
        provider="claude-api", model="claude-fable-5-2", effort="", cwd="", surface="agent"
    )
    svc.store.update_session(src.session_id, vendor_session="conv-1")

    monkeypatch.setattr(svc, "is_running", lambda sid: sid == src.session_id)
    blocked = http.patch(
        f"/api/agent-chat/sessions/{src.session_id}",
        json={"provider": "antigravity", "model": "gemini-4-neon"},
    )
    assert blocked.status_code == 409

    monkeypatch.setattr(svc, "is_running", lambda _sid: False)
    ok = http.patch(
        f"/api/agent-chat/sessions/{src.session_id}",
        json={"provider": "antigravity", "model": "gemini-4-neon"},
    )
    assert ok.status_code == 200
    assert ok.json()["vendor_session"] == ""
    updates = [e for e in svc.store.list_events(src.session_id) if e["kind"] == "session_updated"]
    assert updates and updates[-1]["payload"]["vendor_session"] == ""


def test_explicit_provider_pick_retries_a_cached_exhausted_subscription(
    client, monkeypatch, tmp_path
):
    http, svc = client
    monkeypatch.setattr(provider_failover, "_state_path", lambda: tmp_path / "failover.json")
    provider_failover.reset(clear_disk=True)
    provider_failover.mark_exhausted("claude", None)
    assert provider_failover.is_exhausted("claude")
    src = svc.store.create_session(
        provider="openai-codex", model="gpt-6-sol", effort="", cwd="", surface="agent"
    )

    result = http.patch(
        f"/api/agent-chat/sessions/{src.session_id}",
        json={"provider": "claude-api", "model": "claude-opus-5-6"},
    )

    assert result.status_code == 200
    assert result.json()["provider"] == "claude-api"
    assert not provider_failover.is_exhausted("claude")


def test_new_thread_model_pick_retries_a_cached_exhausted_subscription(
    client, monkeypatch, tmp_path
):
    http, _svc = client
    monkeypatch.setattr(provider_failover, "_state_path", lambda: tmp_path / "failover.json")
    provider_failover.reset(clear_disk=True)
    provider_failover.mark_exhausted("claude", None)

    result = http.post(
        "/api/agent-chat/sessions",
        json={"surface": "agent", "provider": "claude-api", "model": "claude-opus-5-6"},
    )

    assert result.status_code == 201
    assert not provider_failover.is_exhausted("claude")


def test_catalog_advertises_context_handover_for_every_provider(client):
    http, _svc = client
    res = http.get("/api/agent-chat/catalog?surface=agent")
    assert res.status_code == 200
    body = res.json()
    assert body["context_handover"] is True
    assert body["providers"]
    for row in body["providers"]:
        cap = row["context_handover"]
        assert cap["supported"] is True
        assert cap["mode"] in ("full", "compact")


@pytest.mark.asyncio
async def test_slash_handover_works_on_claude_and_codex_and_appears_in_typeahead(tmp_path):
    store = AgentChatStore(tmp_path / "chat.db")
    svc = AgentChatService(store, default_cwd=lambda *_: str(tmp_path))
    session = svc.create_session(provider="claude-api", model="claude-fable-5-2", surface="agent")
    store.update_session(session.session_id, vendor_session="claude-conv-1")

    assert thread_commands.handles(session, "claude-cli", "/handover gemini-4-neon")
    assert thread_commands.handles(session, "codex-cli", "/handoff claude-fable-5-2")

    outcome = await thread_commands.execute(svc, session, "claude-cli", "/handover gemini-4-neon")
    assert outcome.handled is True and outcome.prompt is None
    updated = store.get_session(session.session_id)
    assert updated is not None
    assert updated.provider == "antigravity"
    assert updated.model == "gemini-4-neon"
    assert not updated.vendor_session

    # Bare /handover arms fresh handover on the current seat.
    store.update_session(session.session_id, vendor_session="agy-conv-9")
    refreshed = store.get_session(session.session_id)
    assert refreshed is not None
    fresh = await thread_commands.execute(svc, refreshed, "agy-cli", "/handover")
    assert fresh.handled is True and fresh.prompt is None
    assert not store.get_session(session.session_id).vendor_session

    # Advertised in `/` typeahead for both Claude-native and non-Claude runners.
    for runner in ("claude-cli", "codex-cli", "agy-cli", "grok-cli", "opencode-cli"):
        result = typeahead.suggest(
            runner=runner, surface="agent", trigger="/", cwd=str(tmp_path), query="handover"
        )
        assert any(item["value"] == "handover" for item in result["items"]), runner
    store.close()
