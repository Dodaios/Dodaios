"""First paint is independent of full replay and cannot advance its cursor."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.ui.web.agent_chat_routes import router
from dodaios.ui.web.agent_chat_routes.files import _recent_frame


@pytest.fixture
def store(tmp_path):
    db = AgentChatStore(tmp_path / "test #1.db")
    try:
        yield db
    finally:
        db.close()


def populate(store, surface="agent"):
    sid = store.create_session(
        provider="fake", model="m", effort="", cwd=".", surface=surface
    ).session_id
    for i in range(11):
        turn = str(i)
        store.append_event(sid, make_event("user_message", {"text": f"message {i}"}))
        store.append_event(sid, make_event("turn_started", {"turn_id": turn}))
        for _ in range(8):
            store.append_event(
                sid, make_event("tool_result", {"turn_id": turn, "output": "large" * 1000})
            )
        store.append_event(
            sid, make_event("assistant_text", {"text": f"reply {i}", "turn_id": turn})
        )
        store.append_event(sid, make_event("turn_finished", {"turn_id": turn, "status": "done"}))
    return sid


def test_preload_uses_index_before_reading_any_tool_payload(store):
    sid = populate(store)
    statements = []
    with store._opening.read() as conn:
        conn.set_trace_callback(statements.append)
    assert store.preload_events(sid) is None
    assert not any("payload" in query.lower() for query in statements)
    with ThreadPoolExecutor(1) as pool, store._history.read(), store._lock:
        rows = pool.submit(store.recent_chat_events, sid).result(timeout=3)
    assert len(rows) == 12
    assert rows[-1]["payload"]["text"] == "reply 10"
    assert {row["kind"] for row in rows} == {"user_message", "assistant_text"}


@pytest.mark.parametrize("surface", ["agent", "jarvis", "society"])
def test_first_display_does_not_wait_for_replay_or_drop_records(store, surface, monkeypatch):
    sid = populate(store, surface)
    expected = store.list_events(sid)
    service = AgentChatService(store)
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = service
    path = f"/api/agent-chat/sessions/{sid}/ws"
    release = Event()
    entered = Event()
    method = "snapshot_page" if surface == "agent" else "list_events"
    original = getattr(store, method)

    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(store, method, slow)
    with TestClient(app) as client:
        with client.websocket_connect(path + "?pages=1&recent=1") as ws:
            try:
                first = ws.receive_json()
                assert first["type"] == "recent"
                assert first["events"][-1] == expected[-2]
                assert entered.wait(3)
            finally:
                release.set()
            records = []
            while True:
                frame = ws.receive_json()
                records.extend(frame["events"])
                if frame["type"] == "snapshot":
                    break
                assert frame["type"] == "history"
            assert records == expected
        with client.websocket_connect(path + "?after=115&pages=1&recent=1") as ws:
            frame = ws.receive_json()
            assert frame["type"] == "snapshot"
            assert frame["events"] == expected[115:]
        with client.websocket_connect(path) as ws:
            frame = ws.receive_json()
            assert frame["type"] == "snapshot"
            assert frame["events"] == expected


def test_first_display_respects_clear_size_and_private_turn_boundaries(store):
    sid = populate(store)
    store.append_event(
        sid, make_event("user_message", {"text": "background", "origin": "background"})
    )
    store.append_event(
        sid, make_event("assistant_text", {"text": "internal", "turn_id": "private"})
    )
    assert _recent_frame(store, sid) == ""
    store.append_event(sid, make_event("user_message", {"text": "current"}))
    store.append_event(
        sid, make_event("assistant_text", {"agent_id": "nested", "text": "internal"})
    )
    events = json.loads(_recent_frame(store, sid))["events"]
    assert [event["payload"]["text"] for event in events] == ["current"]
    store.append_event(sid, make_event("user_message", {"text": "x" * 132000}))
    assert not store.recent_chat_events(sid)
    store.append_event(sid, make_event("conversation_cleared", {}))
    store.append_event(sid, make_event("user_message", {"text": "new"}))
    assert _recent_frame(store, sid) == ""


def test_legacy_voice_question_waits_for_the_annotated_home_history(store):
    sid = populate(store, "jarvis")
    store.append_event(sid, make_event("user_message", {"text": "spoken question"}))
    store.append_event(sid, make_event("turn_started", {"turn_id": "v", "runner": "voice"}))
    store.append_event(sid, make_event("assistant_text", {"text": "spoken reply", "turn_id": "v"}))
    store.append_event(sid, make_event("turn_finished", {"turn_id": "v"}))
    assert _recent_frame(store, sid) == ""
    # No permanent suppression. The next unambiguous text window can be drawn.
    for i in range(12):
        store.append_event(sid, make_event("user_message", {"text": f"typed {i}"}))
    assert "typed 11" in _recent_frame(store, sid)
