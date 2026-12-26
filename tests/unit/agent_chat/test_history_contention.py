"""Desktop interactions must stay independent of slow SQLite operations."""

from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.ui.web.agent_chat_routes import router


@pytest.fixture
def store(tmp_path):
    db = AgentChatStore(tmp_path / "chat #2.db")
    try:
        yield db
    finally:
        db.close()


def _create(store, sid="first", surface="agent"):
    store.create_session(
        session_id=sid, provider="fake", model="m", effort="", cwd=".", surface=surface
    )
    store.append_event(sid, make_event("user_message", {"text": "Opening topic"}))
    return store.get_session(sid)


def test_open_and_voice_read_the_committed_chat_while_a_write_is_pending(store):
    row = _create(store)
    sid = row.session_id
    store.set_lead_session_id(sid)
    with ThreadPoolExecutor(max_workers=1) as pool, store._lock:
        store._conn.execute("UPDATE agent_chat_sessions SET title = 'uncommitted'")
        for _ in range(2):  # Cold miss as well as a cache hit.
            assert pool.submit(store.title_is_automatic, row).result(timeout=3)
        assert pool.submit(store.lead_session_id).result(timeout=3) == sid
        assert pool.submit(store.side_thread, sid).result(timeout=3) is None
        assert pool.submit(store.list_sessions).result(timeout=3)[0].title == row.title
        assert pool.submit(store.list_events, sid).result(timeout=3)[0]["seq"] == 1
        assert pool.submit(store.list_events_for_voice_history, sid).result(timeout=3)
        assert pool.submit(store.search_sessions, "topic").result(timeout=3)
        store._conn.commit()
    assert not store.title_is_automatic(store.get_session(sid))


def test_recent_assistant_texts_keep_order_and_limit_while_writer_is_busy(store):
    sid = _create(store).session_id
    for text in ("first", "second", "third"):
        store.append_event(sid, make_event("assistant_text", {"text": text}))
    with ThreadPoolExecutor(max_workers=1) as pool, store._lock:
        rows = pool.submit(store.assistant_texts, sid, limit=2).result(timeout=3)
    assert [text for _, text in rows] == ["third", "second"]


def test_history_and_background_scans_cannot_delay_a_write_or_voice(store):
    row = _create(store)
    sid = row.session_id
    with ThreadPoolExecutor(max_workers=1) as pool, ExitStack() as stack:
        stack.enter_context(store._scans.read())
        stack.enter_context(store._history.read())
        assert pool.submit(store.title_is_automatic, row).result(timeout=3)
        assert pool.submit(store.set_cli_title, sid, "new").result(timeout=3)
        assert pool.submit(store.list_events_for_voice_history, sid).result(timeout=3)
        assert pool.submit(store.get_session, sid).result(timeout=3).cli_title == "new"


def test_title_write_cannot_undo_a_concurrent_manual_rename(store, monkeypatch):
    sid = _create(store).session_id
    original = store.title_is_automatic

    def rename(session):
        result = original(session)
        store.update_session(sid, title="Personal title")
        return result

    monkeypatch.setattr(store, "title_is_automatic", rename)
    assert not store.set_cli_title(sid, "automated")
    assert store.get_session(sid).cli_title == ""


@pytest.mark.parametrize("private", [True, False])
def test_clear_delete_and_reuse_never_restore_a_cached_title(tmp_path, private):
    db = AgentChatStore(":memory:" if private else tmp_path / "chat.db")
    try:
        session = _create(db)
        sid = session.session_id
        assert db.title_is_automatic(session)
        db.append_event(sid, make_event("conversation_cleared", {}))
        db.append_event(sid, make_event("user_message", {"text": "Another title"}))
        assert db.title_is_automatic(db.get_session(sid))
        assert db.delete_session(sid)
        db.create_session(provider="fake", model="m", effort="", cwd=".", session_id=sid)
        db.append_event(sid, make_event("user_message", {"text": "New opening"}))
        assert db.title_is_automatic(db.get_session(sid))
        assert db.search_sessions("opening")
    finally:
        db.close()
    with pytest.raises(sqlite3.ProgrammingError):
        db.list_events(sid)


def test_hover_only_returns_complete_small_threads_and_never_reattaches(store, monkeypatch):
    svc = AgentChatService(store)
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = svc
    sid = _create(store).session_id
    _create(store, "home", "jarvis")
    path = f"/api/agent-chat/sessions/{sid}"

    async def unexpected_reattach(_sid):
        pytest.fail("A speculative read reattached a runner")

    monkeypatch.setattr(svc, "ensure_remote_reattach", unexpected_reattach)
    with TestClient(app) as client:
        assert client.get(path + "/preload").json()["events"] == store.list_events(sid)
        assert client.get("/api/agent-chat/sessions/home/preload").json() is None
        for _ in range(127):
            store.append_event(sid, make_event("notice", {"text": "small"}))
        assert len(client.get(path + "/preload").json()["events"]) == 128
        store.append_event(sid, make_event("notice", {"text": "one too many"}))
        assert client.get(path + "/preload").json() is None
        clear = store.append_event(sid, make_event("conversation_cleared", {}))
        assert client.get(path + "/preload").json()["events"] == [clear]
        for _ in range(2):
            store.append_event(sid, make_event("tool_result", {"output": "x" * 280_000}))
        assert client.get(path + "/preload").json() is None
        store.append_event(sid, make_event("tool_result", {"output": "y" * 550_000}))
        assert client.get(path + "/preload").json() is None
        assert len(store.list_events(sid)[-1]["payload"]["output"]) == 550_000


def test_paged_snapshot_is_lossless_subscribes_first_and_preserves_legacy_clients(
    store, monkeypatch
):
    svc = AgentChatService(store)
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = svc
    sid = _create(store).session_id
    path = f"/api/agent-chat/sessions/{sid}/ws"
    store.append_event(sid, make_event("conversation_cleared", {}))
    for _ in range(98):
        store.append_event(sid, make_event("notice", {"text": 'a \\n quoted "word"'}))
    store.append_event(sid, make_event("tool_result", {"output": "x" * 550_000}))
    store.append_event(sid, make_event("assistant_text", {"text": "done"}))
    expected = store.list_events(sid)
    original = store.snapshot_page
    bounds = []

    def read_page(session_id, after, through):
        bounds.append(through)
        return original(session_id, after, through)

    monkeypatch.setattr(store, "snapshot_page", read_page)
    with TestClient(app) as client:
        with client.websocket_connect(path + "?pages=1") as ws:
            received = []
            while True:
                frame = ws.receive_json()
                if frame["type"] == "snapshot":
                    assert frame["session"]["session_id"] == sid
                    assert frame["events"] == []
                    break
                assert frame["type"] == "history"
                received.extend(frame["events"])
            assert received == expected
            assert len(bounds) == 3
            assert set(bounds) == {expected[-1]["seq"]}
            client.portal.call(svc._emit, sid, make_event("notice", {"text": "live"}))
            live = ws.receive_json()
            assert live["type"] == "event"
            assert live["event"]["seq"] == expected[-1]["seq"] + 1
        with client.websocket_connect(path) as ws:
            assert ws.receive_json()["events"] == store.list_events(sid)
        with client.websocket_connect(path + f"?pages=1&after={expected[-1]['seq']}") as ws:
            assert ws.receive_json()["events"] == [live["event"]]
        assert len(bounds) == 3


def test_history_page_uses_the_same_corrupt_payload_fallback_as_history(store):
    sid = _create(store).session_id
    store._conn.execute("UPDATE agent_chat_events SET payload = 'broken'")
    store._conn.commit()
    frame, seq = store.snapshot_page(sid, 0, 1)
    assert seq == 1
    assert json.loads(frame)["events"] == store.list_events(sid)


def test_clear_between_pages_discards_the_incomplete_snapshot(store, monkeypatch):
    svc = AgentChatService(store)
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = svc
    sid = _create(store).session_id
    for _ in range(110):
        store.append_event(sid, make_event("notice", {"text": "old"}))
    original = store.snapshot_page

    def clear_after_first(session_id, after, through):
        page = original(session_id, after, through)
        if not after:
            store.append_event(session_id, make_event("conversation_cleared", {}))
        return page

    monkeypatch.setattr(store, "snapshot_page", clear_after_first)
    path = f"/api/agent-chat/sessions/{sid}/ws"
    with TestClient(app) as client:
        with client.websocket_connect(path + "?pages=1") as ws:
            assert ws.receive_json()["type"] == "history"
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 1013
        with client.websocket_connect(path) as ws:
            events = ws.receive_json()["events"]
            assert [event["kind"] for event in events] == ["conversation_cleared"]
