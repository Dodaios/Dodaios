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
        runners = {"claude-api": "claude-cli", "openai-codex": "codex-cli"}
        for provider in ["openai-codex", "claude-api"]:
            previous = store.get_session(sid)
            answerer = previous.provider
            turn_id = f"turn-{answerer}"
            store.append_event(sid, make_event("user_message", {"text": "Which train?"}))
            store.append_event(
                sid,
                make_event(
                    "turn_started",
                    {
                        "turn_id": turn_id,
                        "runner": runners[answerer],
                        "provider": answerer,
                        "account_id": "",
                    },
                ),
            )
            store.append_event(
                sid,
                make_event(
                    "assistant_text",
                    {"turn_id": turn_id, "text": f"Answer from {answerer}"},
                ),
            )
            store.append_event(
                sid, make_event("turn_finished", {"turn_id": turn_id, "status": "done"})
            )
            response = client.patch(url, json={"provider": provider, "model": "picked"})
            assert response.status_code == 200
            # A turn that finishes after the switch cannot claim the new provider's session.
            store.keep_vendor_session(previous, "late-id")
            current = store.get_session(sid)
            # Each provider keeps its own conversation: coming back to one that
            # had a session restores it; a provider never seen starts empty.
            assert current.provider == provider
            restored = "active-conversation" if provider == "claude-api" else ""
            assert current.vendor_session == restored
            account = current.account_id or ""
            identity = await harness.build_identity(
                session_id=sid,
                turn_id="test",
                user_text="And before?",
                history=store.list_events(sid),
                resume=current.vendor_session,
                with_file=runners[provider] == "claude-cli",
                provider=provider,
                account_id=account,
                synced_seq=store.get_provider_synced_seq(sid, provider, account),
            )
            seen = identity.text + "\n" + identity.catchup
            if provider == "openai-codex":
                # A seat that never ran gets the whole transcript.
                assert "Which train?" in seen
                assert "You: Answer from claude-api" in seen
            else:
                # The restored seat's own session already holds its side; the
                # catch-up carries only what it missed while away.
                assert "Which train?" in identity.catchup
                assert "Agent: Answer from openai-codex" in identity.catchup
                assert "Answer from claude-api" not in identity.catchup
            store.keep_vendor_session(current, "fresh-id")
    store.close()


@pytest.mark.parametrize("society", [False, True])
async def test_compact_model_gets_recent_conversation_after_a_reset(monkeypatch, society):
    class Brain:
        async def render_surface_prompt(self, **kwargs):
            return "Identity line.\n" * 3000, ""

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
        prompt_override="Agent briefing.\n" * 3000 if society else None,
    )
    assert len(identity.compact) <= harness.COMPACT_MAX_CHARS
    prompt = runner_cli._identity_message("grok-cli", "When?", identity, "")
    assert "You: The train leaves at noon." in prompt
