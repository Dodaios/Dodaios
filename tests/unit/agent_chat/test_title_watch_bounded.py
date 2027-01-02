"""The mid-turn disk title watcher stops on its own (ADR-0049, item 4).

It used to poll a thread's record every 15 s for the whole turn; with twenty
long turns that was background work growing with the number of agents. It now
stops once a title is kept, or after a bounded number of reads that found
nothing — the turn-end read still looks once more.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.agent_chat.runner_cli import titles


def _tracker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reads: list[str], answer):
    from dodaios.agent_chat import runner_cli as rc
    from dodaios.agent_chat.events import make_event
    from dodaios.agent_chat.runner_api import TurnHandle
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.agentic_ide import cli_title as _cli_title

    store = AgentChatStore(tmp_path / "chat.sqlite")
    session = store.create_session(
        provider="opencode",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="auto",
        surface="agent",
    )
    store.append_event(session.session_id, make_event("user_message", {"text": "Audit auth"}))
    fresh = store.get_session(session.session_id)
    assert fresh is not None

    monkeypatch.setattr(titles, "_MID_TURN_DISK_POLL_DELAYS_S", (0.001, 0.001))
    monkeypatch.setattr(titles, "_MID_TURN_DISK_POLL_STEADY_S", 0.001)
    monkeypatch.setattr(titles, "_MID_TURN_DISK_MAX_READS", 5)

    def fake_read(agent: str, sid: str, account_id: str = "") -> str:
        reads.append(sid)
        return answer(len(reads))

    monkeypatch.setattr(_cli_title, "read_session_title_now", fake_read)

    async def emit(_ev: dict[str, object]) -> None:
        return None

    async def ask(*_a: object, **_k: object) -> str:
        return "allow"

    handle = TurnHandle(
        session=fresh,
        turn_id="t-bounded",
        emit=emit,
        request_approval=ask,
        cancel=asyncio.Event(),
        history=[],
        control_service=SimpleNamespace(store=store),
    )
    plan = rc.CliPlan(
        argv=["opencode"], env={}, stdin_text=None, shape="opencode", vendor_session=None
    )
    return titles._CliTitleTracker(
        handle,
        fresh,
        plan,
        "opencode-cli",
        title_prompt="Audit auth",
        is_identity=False,
        local=True,
    )


async def test_the_watcher_stops_after_a_bounded_number_of_misses(tmp_path, monkeypatch) -> None:
    reads: list[str] = []
    tracker = _tracker(tmp_path, monkeypatch, reads, lambda _n: "")
    tracker.note_vendor_session("oc-sess-1")
    task = tracker.disk_task
    assert task is not None
    try:
        await asyncio.wait_for(task, timeout=2.0)  # ends by itself, not by cancel
    finally:
        tracker.cancel()
        titles.clear_title_settled(tracker.session.session_id)
    assert len(reads) == 5
    assert tracker.kept[0] == ""


async def test_the_watcher_clears_title_pending_when_misses_exhaust(tmp_path, monkeypatch) -> None:
    reads: list[str] = []
    emitted: list[dict[str, object]] = []
    tracker = _tracker(tmp_path, monkeypatch, reads, lambda _n: "")

    async def capture(ev: dict[str, object]) -> None:
        emitted.append(ev)

    tracker.handle.emit = capture  # type: ignore[misc]
    tracker.note_vendor_session("oc-sess-exhaust")
    task = tracker.disk_task
    assert task is not None
    try:
        await asyncio.wait_for(task, timeout=2.0)
        assert titles.is_title_settled(tracker.session.session_id) is True
        assert any(
            ev.get("kind") == "session_updated" and ev.get("payload") == {"title_pending": False}
            for ev in emitted
        )
    finally:
        tracker.cancel()
        titles.clear_title_settled(tracker.session.session_id)


async def test_the_watcher_stops_once_a_title_is_kept(tmp_path, monkeypatch) -> None:
    reads: list[str] = []
    tracker = _tracker(
        tmp_path, monkeypatch, reads, lambda n: "Auth Audit Summary" if n >= 2 else ""
    )
    tracker.note_vendor_session("oc-sess-2")
    task = tracker.disk_task
    assert task is not None
    try:
        await asyncio.wait_for(task, timeout=2.0)
    finally:
        tracker.cancel()
    assert len(reads) == 2
    assert tracker.kept[0] == "Auth Audit Summary"


def test_the_default_bound_is_about_five_minutes_of_steady_polling() -> None:
    steady = titles._MID_TURN_DISK_MAX_READS - len(titles._MID_TURN_DISK_POLL_DELAYS_S)
    assert 240 <= steady * titles._MID_TURN_DISK_POLL_STEADY_S <= 360
