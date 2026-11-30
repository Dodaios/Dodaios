"""The composer can switch a conversation away and back without losing its turns."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import dodaios_harness as harness
from dodaios.agent_chat import runner_cli
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.ui.web.agent_chat_routes import router


async def test_switch_away_and_back_keeps_both_sides_of_the_chat(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "_brain", lambda: None)
    monkeypatch.setattr(harness, "identity_dir", lambda: tmp_path)
    store = AgentChatStore(tmp_path / "chat.db")
    svc = AgentChatService(store, default_cwd=lambda *_: str(tmp_path))
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = svc
    first = svc.create_session(provider="claude-api", model="first", surface="jarvis")
    sid = first.session_id
    url = f"/api/agent-chat/sessions/{sid}"
    store.keep_vendor_session(first, "active-conversation")
    with TestClient(app) as client:
        same = client.patch(url, json={"provider": first.provider, "model": "another"})
        assert same.status_code == 200
        assert store.get_session(sid).vendor_session == "active-conversation"
        for provider, runner in [("openai-codex", "codex-cli"), ("claude-api", "claude-cli")]:
            previous = store.get_session(sid)
            text = f"Answer from {previous.provider}"
            store.append_event(sid, make_event("user_message", {"text": "Which train?"}))
            store.append_event(
                sid, make_event("assistant_text", {"turn_id": provider, "text": text})
            )
            response = client.patch(url, json={"provider": provider, "model": "picked"})
            assert response.status_code == 200
            # A turn that finishes after the switch cannot claim the new provider's session.
            store.keep_vendor_session(previous, "late-id")
            current = store.get_session(sid)
            assert current.provider == provider and not current.vendor_session
            identity = await harness.build_identity(
                session_id=sid,
                turn_id="test",
                user_text="And before?",
                history=store.list_events(sid),
                resume=current.vendor_session,
                with_file=runner == "claude-cli",
            )
            visible = (
                identity.path.read_text(encoding="utf-8")
                if identity.path
                else runner_cli._identity_message(runner, "And before?", identity, None)
            )
            assert "Person: Which train?" in visible
            assert "You: Answer from claude-api" in visible
            assert f"You: {text}" in visible
            store.keep_vendor_session(current, "fresh-id")
    store.close()


@pytest.mark.parametrize("society", [False, True])
async def test_compact_model_gets_recent_conversation_after_a_reset(monkeypatch, society):
    class Brain:
        async def render_surface_prompt(self, **kwargs):
            return "Identity line.\\n" * 3000, ""

    monkeypatch.setattr(harness, "_brain", Brain)
    history = [
        make_event("user_message", {"text": "Older message. " * 1800}),
        make_event("assistant_text", {"turn_id": "one", "text": "The train leaves at noon."}),
    ]
    identity = await harness.build_identity(
        session_id="society:example" if society else "example",
        turn_id="test",
        user_text="When?",
        history=history,
        resume="",
        with_file=False,
        prompt_override="Agent briefing.\\n" * 3000 if society else None,
    )
    assert len(identity.compact) <= harness.COMPACT_MAX_CHARS
    prompt = runner_cli._identity_message("grok-cli", "When?", identity, "")
    assert "You: The train leaves at noon." in prompt
