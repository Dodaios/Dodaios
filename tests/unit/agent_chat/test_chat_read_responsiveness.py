"""A slow chat history must not stall unrelated desktop requests."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.ui.web.agent_chat_routes import router


def _session(store: AgentChatStore) -> str:
    return store.create_session(provider="fake", model="m", effort="", cwd=".").session_id


def test_session_lookup_uses_committed_data_while_history_is_busy(tmp_path):
    store = AgentChatStore(tmp_path / "chat #1.db")
    sid = _session(store)
    try:
        # Keep the history connection busy, including an uncommitted update.
        # The reader must finish before this thread releases the lock.
        with ThreadPoolExecutor(max_workers=1) as pool, store._lock:
            store._conn.execute("UPDATE agent_chat_sessions SET title = 'pending'")
            assert pool.submit(store.get_session, sid).result(timeout=3).title == ""
            store._conn.commit()
        assert store.get_session(sid).title == "pending"
        store.delete_session(sid)
        assert store.get_session(sid) is None
    finally:
        store.close()
    with pytest.raises(sqlite3.ProgrammingError):
        store.get_session(sid)


class _ObservedStore(AgentChatStore):
    """Record the calling thread without changing query results or timing."""

    def __init__(self) -> None:
        super().__init__()
        self.reads: list[tuple[str, bool]] = []

    def _record(self, operation: str) -> None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            self.reads.append((operation, False))
        else:
            self.reads.append((operation, True))

    def get_session(self, session_id):
        self._record("session")
        return super().get_session(session_id)

    def latest_turn_event(self, session_id):
        self._record("turn")
        return super().latest_turn_event(session_id)

    def list_events(self, session_id, **kwargs):
        self._record("history")
        return super().list_events(session_id, **kwargs)


def test_open_and_poll_read_off_loop_and_load_only_the_requested_history():
    store = _ObservedStore()
    service = AgentChatService(store)
    sid = _session(store)
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = service
    path = f"/api/agent-chat/sessions/{sid}"
    try:
        store.append_event(sid, make_event("turn_started", {"turn_id": "t"}))
        store.append_event(sid, make_event("turn_finished", {"turn_id": "t"}))
        notice = store.append_event(sid, make_event("notice", {"text": "later"}))
        store.reads.clear()
        with TestClient(app) as client:
            for endpoint in ("/subagents", "/context"):
                assert client.get(path + endpoint).status_code == 200
            assert client.get(path + "?tail=1").json()["events"] == [notice]
            with client.websocket_connect(path + "/ws?after=2") as ws:
                assert ws.receive_json()["events"] == [notice]
        # One history read per transport. Reattachment reads only the turn marker.
        assert store.reads.count(("history", False)) == 2
        assert store.reads.count(("turn", False)) == 2
        assert not any(on_loop for _, on_loop in store.reads)
    finally:
        store.close()


@pytest.mark.asyncio
async def test_streamed_receipts_keep_cold_and_warm_session_reads_off_loop():
    store = _ObservedStore()
    service = AgentChatService(store)
    sid = _session(store)
    store.reads.clear()
    try:
        for text in ("first", "second"):
            await service._emit(sid, make_event("assistant_text", {"text": text}))
        assert store.reads
        assert not any(on_loop for _, on_loop in store.reads)
    finally:
        store.close()


def test_turn_lookup_ignores_notices_and_respects_conversation_clears():
    store = AgentChatStore()
    sid = _session(store)
    try:
        assert store.latest_turn_event(sid) is None
        for kind in ("turn_started", "turn_finished"):
            boundary = store.append_event(sid, make_event(kind, {"turn_id": "previous"}))
            store.append_event(sid, make_event("notice", {"text": "later"}))
            assert store.latest_turn_event(sid) == boundary
        store.append_event(sid, make_event("conversation_cleared", {}))
        assert store.latest_turn_event(sid) is None
    finally:
        store.close()


@pytest.mark.asyncio
async def test_reattach_does_not_replace_a_turn_started_during_the_read(monkeypatch):
    store = AgentChatStore()
    service = AgentChatService(store)
    sid = _session(store)
    entered, finish = threading.Event(), threading.Event()

    def delayed_candidate(_sid: str) -> tuple[str, int, dict[str, Any]]:
        entered.set()
        assert finish.wait(3)
        return "old", 123, {"kind": "cloud"}

    monkeypatch.setattr(service, "_reattach_candidate", delayed_candidate)
    opening = asyncio.create_task(service.ensure_remote_reattach(sid))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        newer = service._hold_for_reattach(sid, "new")
        finish.set()
        assert not await opening
        assert service._running[sid] is newer
    finally:
        finish.set()
        await opening
        store.close()
