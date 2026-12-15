"""First paint is independent of full replay and cannot advance its cursor."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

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


def _app(service):
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = service
    return app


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
    app = _app(service)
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


@pytest.mark.parametrize("query", ["?pages=1&recent=1", "", "?after=1"])
def test_clear_before_history_refreshes_the_final_session(store, monkeypatch, query):
    sid = populate(store)
    store.update_session(sid, vendor_session="old")
    service = AgentChatService(store)

    async def clear_on_reattach(session_id):
        await service.clear_conversation(session_id, name="New conversation")

    monkeypatch.setattr(service, "ensure_remote_reattach", clear_on_reattach)
    with TestClient(_app(service)) as client:
        with client.websocket_connect(f"/api/agent-chat/sessions/{sid}/ws{query}") as ws:
            if "recent=1" in query:
                assert ws.receive_json()["type"] == "recent"
            frame = ws.receive_json()
            events = frame["events"]
            if frame["type"] == "history":
                frame = ws.receive_json()
            assert frame["type"] == "snapshot"
            kinds = [event["kind"] for event in events]
            assert kinds == ["conversation_cleared", "session_updated"]
            session = frame["session"]
            assert session["cleared_seq"] == events[0]["seq"]
            assert session["title"] == "New conversation"
            assert session["vendor_session"] == ""
            assert session["preview"] == ""


def test_clear_after_last_page_requires_a_fresh_snapshot(store, monkeypatch):
    sid = populate(store)
    original = store.snapshot_page
    through = store.last_seq(sid)

    def clear_after_last(session_id, after, through):
        page = original(session_id, after, through)
        if page[1] == through:
            store.append_event(session_id, make_event("conversation_cleared", {}))
        return page

    monkeypatch.setattr(store, "snapshot_page", clear_after_last)
    path = f"/api/agent-chat/sessions/{sid}/ws"
    with TestClient(_app(AgentChatService(store))) as client:
        with client.websocket_connect(path + "?pages=1") as ws:
            received = 0
            while received < through:
                frame = ws.receive_json()
                assert frame["type"] == "history"
                received = frame["events"][-1]["seq"]
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 1013
        with client.websocket_connect(path) as ws:
            frame = ws.receive_json()
            assert [event["kind"] for event in frame["events"]] == ["conversation_cleared"]
            assert frame["session"]["cleared_seq"] == frame["events"][0]["seq"]


def test_deleted_conversation_cannot_publish_a_snapshot(store, monkeypatch):
    sid = populate(store)
    service = AgentChatService(store)

    async def delete_on_reattach(session_id):
        store.delete_session(session_id)

    monkeypatch.setattr(service, "ensure_remote_reattach", delete_on_reattach)
    with TestClient(_app(service)) as client:
        with client.websocket_connect(f"/api/agent-chat/sessions/{sid}/ws?pages=1") as ws:
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4404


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
