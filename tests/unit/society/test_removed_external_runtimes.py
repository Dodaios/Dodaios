"""Agents and chats stored while Hermes and OpenClaw ran agents still open."""

from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from dodaios.agent_chat.store import AgentChatStore
from dodaios.society.runtime import SocietyRuntime


async def _with_stored_agent(tmp_path, runtime: str) -> SocietyRuntime:
    """A society database written before the removal, holding one ``runtime`` agent."""
    old = SocietyRuntime(tmp_path, seed_starter_team=False)
    await old.ensure_started()
    await old.roster.create(name="Rune", provider="openrouter", model="m")
    path = old.store.path
    await old.close()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "ALTER TABLE society_agents ADD COLUMN runtime TEXT NOT NULL DEFAULT 'jarvis' "
            "CHECK (runtime IN ('jarvis', 'hermes', 'openclaw'))"
        )
        conn.execute("UPDATE society_agents SET runtime = ? WHERE agent_id = 'rune'", (runtime,))
    return SocietyRuntime(tmp_path, seed_starter_team=False)


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
async def test_a_stored_agent_is_read_and_new_ones_can_still_be_created(tmp_path, runtime) -> None:
    rt = await _with_stored_agent(tmp_path, runtime)
    try:
        await rt.ensure_started()
        rune = await rt.roster.get("rune")
        assert rune is not None and rune.provider == "openrouter"
        scout, created = await rt.roster.create(name="Scout")
        assert created and scout.agent_id == "scout"
    finally:
        await rt.close()


def test_a_stored_chat_keeps_its_messages_and_drops_the_runtimes_conversation(tmp_path) -> None:
    path = tmp_path / "chat.db"
    with closing(AgentChatStore(path)) as store:
        for sid in ("society:rune", "society:plain"):
            store.create_session(
                provider="openrouter", model="m", effort="", cwd=str(tmp_path),
                session_id=sid, surface="society",
            )
            store.update_session(sid, vendor_session="conversation-1")
        store.append_event("society:rune", {"kind": "user_message", "payload": {"text": "hi"}})
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("ALTER TABLE agent_chat_sessions ADD COLUMN runtime TEXT NOT NULL DEFAULT ''")
        conn.execute(
            "UPDATE agent_chat_sessions SET runtime = 'hermes' WHERE session_id = 'society:rune'"
        )

    with closing(AgentChatStore(path)) as store:
        rune = store.get_session("society:rune")
        assert rune is not None and not rune.vendor_session
        assert [e["payload"]["text"] for e in store.list_events("society:rune")] == ["hi"]
        store.update_session("society:rune", vendor_session="conversation-2")
    with closing(AgentChatStore(path)) as store:  # the next start keeps the new conversation
        assert store.get_session("society:rune").vendor_session == "conversation-2"
        assert store.get_session("society:plain").vendor_session == "conversation-1"
