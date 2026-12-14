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

from dodaios.agent_chat import side_threads
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore, ChatSelection
from dodaios.agentic_ide.file_editing import read_text_file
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


def test_title_checks_read_the_committed_opener_without_the_history_lock(tmp_path):
    store = AgentChatStore(tmp_path / "chat.db")
    sid = _session(store)
    try:
        store.append_event(sid, make_event("user_message", {"text": "first"}))
        session = store.get_session(sid)
        with ThreadPoolExecutor(max_workers=1) as pool, store._lock:
            store._conn.execute("DELETE FROM agent_chat_events WHERE session_id = ?", (sid,))
            assert pool.submit(store.title_is_automatic, session).result(timeout=3)
            store._conn.rollback()
        renamed = store.update_session(sid, title="Personal title")
        # A warm title check should need neither the reader nor the writer.
        with ThreadPoolExecutor(max_workers=1) as pool, store._lock, store._sessions._lock:
            assert not pool.submit(store.title_is_automatic, renamed).result(timeout=3)
        assert not store.set_cli_title(sid, "Generated")
        store.append_event(sid, make_event("conversation_cleared"))
        store.append_event(sid, make_event("user_message", {"text": "second"}))
        current = store.get_session(sid)
        assert current.title == "Personal title"
        assert not store.title_is_automatic(current)
        assert store.title_is_automatic(store.update_session(sid, title="second"))
    finally:
        store.close()


@pytest.mark.parametrize("memory", [False, True])
def test_delayed_title_lookup_does_not_cache_a_deleted_sessions_opener(
    tmp_path, monkeypatch, memory
):
    store = AgentChatStore(":memory:" if memory else tmp_path / "chat.db")
    sid = _session(store)
    entered, release = threading.Event(), threading.Event()
    decode = store._decode_opening

    def delayed(row):
        entered.set()
        assert release.wait(5)
        return decode(row)

    try:
        store.append_event(sid, make_event("user_message", {"text": "old"}))
        monkeypatch.setattr(store, "_decode_opening", delayed)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(store.title_is_automatic, store.get_session(sid))
            try:
                assert entered.wait(3)
                store.delete_session(sid)
                store.create_session(session_id=sid, provider="fake", model="m", effort="", cwd=".")
                store.append_event(sid, make_event("user_message", {"text": "new"}))
            finally:
                release.set()
            assert pending.result(timeout=3)
        assert store.title_is_automatic(store.get_session(sid))
        assert not store.title_is_automatic(store.update_session(sid, title="old"))
        store.append_event(sid, make_event("conversation_cleared"))
        assert store.get_session(sid).title == "old"
    finally:
        store.close()


@pytest.mark.parametrize("change", ["rename", "clear", "recreate", "duplicate"])
def test_native_title_commit_checks_the_snapshot_again(monkeypatch, change):
    store = AgentChatStore()
    sid = _session(store)
    automatic = store.title_is_automatic
    opener = make_event("user_message", {"text": "first"})

    def change_after_read(session):
        was_automatic = automatic(session)
        if change == "rename":
            store.update_session(sid, title="Manual")
        elif change == "clear":
            store.append_event(sid, make_event("conversation_cleared"))
            store.append_event(sid, opener)
        elif change == "recreate":
            store.delete_session(sid)
            monkeypatch.setattr("dodaios.agent_chat.store.now_ms", lambda: session.created_ms + 1)
            store.create_session(session_id=sid, provider="fake", model="m", effort="", cwd=".")
            store.append_event(sid, opener)
        else:
            store.update_session(sid, cli_title="Generated")
        return was_automatic

    try:
        store.append_event(sid, opener)
        monkeypatch.setattr(store, "title_is_automatic", change_after_read)
        assert not store.set_cli_title(sid, "Generated")
        current = store.get_session(sid)
        assert current.cli_title == ("Generated" if change == "duplicate" else "")
        assert current.title == ("Manual" if change == "rename" else "first")
    finally:
        store.close()


def test_lead_and_side_lookups_see_only_committed_rows_during_a_write(tmp_path):
    store = AgentChatStore(tmp_path / "chat.db")
    try:
        assert store.lead_session_id() is None
        store.set_lead_session_id("before")
        store.save_side_thread("side", "before", "question")
        with ThreadPoolExecutor(max_workers=1) as pool, store._lock:
            store._conn.execute("UPDATE jarvis_lead_session SET session_id = 'after'")
            store._conn.execute("UPDATE agent_chat_side_threads SET status = 'done'")
            assert pool.submit(store.lead_session_id).result(timeout=3) == "before"
            assert pool.submit(store.side_thread, "side").result(timeout=3)["status"] == "running"
            store._conn.commit()
        assert store.lead_session_id() == "after"
        assert store.side_thread("side")["status"] == "done"
    finally:
        store.close()


@pytest.mark.asyncio
async def test_busy_admission_does_not_block_an_unrelated_file_response(tmp_path, monkeypatch):
    # In memory even a one-row read needs the writer lock. Keep it until the
    # loop delivers an unrelated response, with a safety release on regression.
    store = AgentChatStore()
    svc = AgentChatService(store)
    sid = _session(store)
    store.set_lead_session_id(sid)
    entered, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    read = store.lead_session_id
    (tmp_path / "sample.txt").write_text("answer", encoding="utf-8")

    def blocked_read():
        loop.call_soon_threadsafe(entered.set)
        return read()

    def hold_writer():
        with store._lock:
            loop.call_soon_threadsafe(locked.set)
            return release.wait(5)

    locked = asyncio.Event()
    monkeypatch.setattr(store, "lead_session_id", blocked_read)
    try:
        assert not await side_threads.takes(svc, sid)
        await asyncio.sleep(0)
        assert not entered.is_set()  # An idle chat never asks for the lead.
        running = True

        def working(_sid):
            assert asyncio.get_running_loop() is loop
            return running

        monkeypatch.setattr(svc, "is_running", working)
        holder = asyncio.create_task(asyncio.to_thread(hold_writer))
        await asyncio.wait_for(locked.wait(), 3)
        check = asyncio.create_task(side_threads.takes(svc, sid))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            file = await asyncio.to_thread(read_text_file, tmp_path, "sample.txt")
            assert file.text == "answer"
            assert not holder.done() and not check.done()
            running = False
        finally:
            release.set()
            assert await holder
            assert not await check  # The old turn finished while the read was pending.
    finally:
        release.set()
        store.close()


@pytest.mark.asyncio
async def test_a_queued_chat_pick_cannot_replace_a_newer_explicit_choice(monkeypatch):
    store = AgentChatStore()
    original = store._save_selection
    entered, release = threading.Event(), threading.Event()
    older, newer = ChatSelection("fake", "first"), ChatSelection("fake", "second")

    def delayed(selection, order):
        if selection == older:
            entered.set()
            assert release.wait(5)
        original(selection, order)

    monkeypatch.setattr(store, "_save_selection", delayed)
    queued = asyncio.create_task(store.save_chat_selection_async(older))
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        store.save_chat_selection(newer)
        release.set()
        await queued
        assert store.chat_selection() == newer
    finally:
        release.set()
        await queued
        store.close()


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

    def turn_terminal(self, session_id, turn_id):
        self._record("terminal")
        return super().turn_terminal(session_id, turn_id)

    def list_events(self, session_id, **kwargs):
        self._record("history")
        return super().list_events(session_id, **kwargs)


@pytest.mark.asyncio
async def test_controls_open_and_finish_without_replaying_the_transcript():
    store = _ObservedStore()
    service = AgentChatService(store)
    sid = _session(store)
    controls = service.controls
    try:
        store.append_event(sid, make_event("turn_finished", {"turn_id": "t", "status": "done"}))
        store.reads.clear()
        assert await controls.user_message(sid, "question") is not None
        await controls.turn_completed(sid, "t", "question", True, False)
        assert controls.store.get(sid).last_status == "done"
        assert ("terminal", False) in store.reads
        assert not any(name == "history" or on_loop for name, on_loop in store.reads)
    finally:
        store.close()


@pytest.mark.asyncio
async def test_slow_completion_cannot_overwrite_a_later_control_change(monkeypatch):
    store = AgentChatStore()
    service = AgentChatService(store)
    sid = _session(store)
    controls = service.controls
    store.append_event(sid, make_event("turn_finished", {"turn_id": "old", "status": "done"}))
    await controls.user_message(sid, "first")
    entered, release = threading.Event(), threading.Event()
    save = controls.store.save_if_current

    def delayed(state):
        entered.set()
        assert release.wait(5)
        return save(state)

    monkeypatch.setattr(controls.store, "save_if_current", delayed)
    completion = asyncio.create_task(controls.turn_completed(sid, "old", "first", True, False))
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        newer = controls.store.get(sid)
        newer.last_request = "second"
        controls.store.save(newer)
        release.set()
        await completion
        assert controls.store.get(sid) == newer
    finally:
        release.set()
        await completion
        store.close()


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
