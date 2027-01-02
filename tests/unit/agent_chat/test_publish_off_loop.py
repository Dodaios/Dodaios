"""A slow chat-history write never stalls the event loop.

Every streamed event of a running turn ends in an SQLite commit. On a
Windows PC with a full disk one commit took 15 s on the event loop, and the
Dodaios Bar froze mid-dictation with nothing pasted. The write now runs on a
worker thread, and the events of one chat still arrive in the order they were
sent.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore


class _SlowStore(AgentChatStore):
    """A store whose next write waits until the test lets it through."""

    def __init__(self) -> None:
        super().__init__(":memory:")
        self.hold = threading.Event()
        self.hold.set()
        self.writer_threads: list[int] = []
        self.entered = threading.Event()

    def append_event(self, session_id: str, event: dict[str, Any]) -> dict[str, Any]:
        self.writer_threads.append(threading.get_ident())
        self.entered.set()
        if not self.hold.wait(timeout=5):
            raise AssertionError("the test never released the write")
        return super().append_event(session_id, event)


@pytest.mark.asyncio
async def test_a_slow_write_leaves_the_loop_free(tmp_path: Path) -> None:
    store = _SlowStore()
    svc = AgentChatService(store)
    session = svc.create_session(provider="openai-codex", cwd=str(tmp_path))

    store.hold.clear()
    emit = asyncio.create_task(
        svc._emit(session.session_id, make_event("notice", {"text": "slow"}))
    )
    ticks = 0
    for _ in range(20):
        await asyncio.sleep(0.01)
        ticks += 1
    assert ticks == 20
    assert not emit.done()

    store.hold.set()
    await asyncio.wait_for(emit, timeout=5)
    assert threading.get_ident() not in store.writer_threads
    texts = [e["payload"].get("text") for e in store.list_events(session.session_id)]
    assert "slow" in texts


@pytest.mark.asyncio
async def test_one_chats_events_keep_their_order(tmp_path: Path) -> None:
    store = _SlowStore()
    svc = AgentChatService(store)
    session = svc.create_session(provider="openai-codex", cwd=str(tmp_path))
    inbox = svc.subscribe(session.session_id)

    store.hold.clear()
    first = asyncio.create_task(
        svc._emit(session.session_id, make_event("notice", {"text": "first"}))
    )
    await asyncio.sleep(0.02)
    second = asyncio.create_task(
        svc._emit(session.session_id, make_event("notice", {"text": "second"}))
    )
    await asyncio.sleep(0.02)
    store.hold.set()
    await asyncio.wait_for(asyncio.gather(first, second), timeout=5)

    got = [inbox.get_nowait() for _ in range(inbox.qsize())]
    assert [e["payload"]["text"] for e in got] == ["first", "second"]
    assert got[0]["seq"] < got[1]["seq"]


def test_the_chat_database_does_not_wait_for_the_disk_at_each_commit(tmp_path: Path) -> None:
    store = AgentChatStore(tmp_path / "agent_chat.db")
    level = store._conn.execute("PRAGMA synchronous").fetchone()[0]
    assert level == 1  # NORMAL


@pytest.mark.asyncio
async def test_completion_runs_history_and_commit_off_loop_but_delivers_on_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agent_chat import token_efficiency

    store = _SlowStore()
    svc = AgentChatService(store)
    session = svc.create_session(provider="openai-codex", cwd=str(tmp_path))
    sid = session.session_id
    reads = []
    deliveries = []
    monkeypatch.setattr(
        token_efficiency, "annotate_turn_finished",
        lambda _store, _sid, event: reads.append(threading.get_ident()) or event,
    )
    svc._event_listeners = [lambda *_args: deliveries.append(threading.get_ident())]
    event = make_event("turn_finished", {"turn_id": "turn1", "status": "cancelled"})
    await svc._publish_event_off_loop(sid, event)
    await svc._publish_event_off_loop(sid, event)
    assert len(reads) == 1
    assert threading.get_ident() not in reads
    assert threading.get_ident() not in store.writer_threads
    assert deliveries == [threading.get_ident()]
    assert store.turn_terminal(sid, "turn1") is not None


@pytest.mark.asyncio
async def test_cancellation_during_final_commit_keeps_exactly_one_delivery(tmp_path: Path) -> None:
    store = _SlowStore()
    svc = AgentChatService(store)
    sid = svc.create_session(provider="openai-codex", cwd=str(tmp_path)).session_id
    inbox = svc.subscribe(sid)
    store.hold.clear()
    event = make_event("turn_finished", {"turn_id": "turn1", "status": "cancelled"})
    task = asyncio.create_task(svc._publish_event_off_loop(sid, event))
    try:
        assert await asyncio.to_thread(store.entered.wait, 4)
        task.cancel()
    finally:
        store.hold.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    await svc._publish_event_off_loop(sid, event)
    assert inbox.get_nowait()["kind"] == "turn_finished"
    assert inbox.empty()


@pytest.mark.asyncio
async def test_limit_resume_schedules_on_loop_when_completion_persists_off_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agent_chat import limit_resume

    store = _SlowStore()
    svc = AgentChatService(store)
    sid = svc.create_session(provider="openai-codex", cwd=str(tmp_path)).session_id
    loop_thread = threading.get_ident()
    seen: list[tuple[int, str, str]] = []
    done = asyncio.Event()

    async def _fake_consider(_svc: Any, got_sid: str, got_tid: str, got_err: str) -> None:
        seen.append((threading.get_ident(), got_sid, got_tid))
        assert "limit" in got_err
        done.set()

    monkeypatch.setattr(limit_resume, "enabled", lambda: True)
    monkeypatch.setattr(limit_resume, "_consider", _fake_consider)
    event = make_event("turn_finished", {"turn_id": "turn-lim", "error": "rate limit reached"})
    await svc._publish_event_off_loop(sid, event)
    await asyncio.wait_for(done.wait(), timeout=3)
    assert seen == [(loop_thread, sid, "turn-lim")]
