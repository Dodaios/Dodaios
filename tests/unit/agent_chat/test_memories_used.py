"""The memory lines of a turn stay in the chat log."""

from __future__ import annotations

import asyncio

import pytest

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.memories_used import memories_used_event, schedule_memories_used
from dodaios.agent_chat.store import AgentChatStore


def _session(store: AgentChatStore, tmp_path) -> str:
    return store.create_session(
        provider="openai", model="m", effort="low", surface="jarvis", cwd=str(tmp_path)
    ).session_id


def test_memories_used_round_trips_through_the_log(tmp_path):
    store = AgentChatStore(tmp_path / "chat.db")
    try:
        sid = _session(store, tmp_path)
        store.append_event(sid, make_event("user_message", {"text": "When is Lea's birthday?"}))
        store.append_event(sid, memories_used_event("t1", ("- Lea's birthday is on 14 March.",)))
        store.append_event(sid, memories_used_event("t2", ()))
    finally:
        store.close()

    again = AgentChatStore(tmp_path / "chat.db")
    try:
        events = again.list_events(sid)
    finally:
        again.close()
    assert [event["kind"] for event in events] == [
        "user_message",
        "memories_used",
        "memories_used",
    ]
    assert events[1]["payload"] == {
        "turn_id": "t1",
        "lines": ["- Lea's birthday is on 14 March."],
    }
    assert events[2]["payload"]["lines"] == []


@pytest.mark.asyncio
async def test_schedule_stores_the_lines(tmp_path):
    store = AgentChatStore(tmp_path / "chat.db")
    sid = _session(store, tmp_path)

    async def emit(event):
        await asyncio.to_thread(store.append_event, sid, event)

    try:
        schedule_memories_used(emit, "t1", ("- We hiked the Zugspitze.",))
        stored = []
        for _ in range(20):
            stored = store.list_events(sid)
            if stored:
                break
            await asyncio.sleep(0.01)
    finally:
        store.close()
    assert stored and stored[0]["kind"] == "memories_used"
    assert stored[0]["payload"]["lines"] == ["- We hiked the Zugspitze."]
    assert stored[0]["payload"]["turn_id"] == "t1"
