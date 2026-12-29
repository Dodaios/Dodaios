"""Pinned, archived and flagged threads, and their hand order, as the backend keeps them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import thread_marks
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.ui.web.agent_chat_routes import router

BASE = "/api/agent-chat"


class Rig:
    def __init__(self, tmp_path: Path) -> None:
        self.store = AgentChatStore(tmp_path / "chat.sqlite")
        app = FastAPI()
        app.include_router(router)
        app.state.agent_chat = AgentChatService(self.store, default_cwd=lambda: str(tmp_path))
        self.http = TestClient(app)

    def thread(self, surface: str = "agent") -> str:
        return self.store.create_session(
            provider="claude", model="", effort="", cwd="/shop", title="Old", surface=surface
        ).session_id

    def mark(self, session_id: str, **changes: Any) -> dict[str, Any]:
        answer = self.http.patch(f"{BASE}/sessions/{session_id}/marks", json=changes)
        assert answer.status_code == 200, answer.text
        return answer.json()

    def marks(self) -> dict[str, Any]:
        return self.http.get(f"{BASE}/thread-marks").json()


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    now = [1_000]
    monkeypatch.setattr(thread_marks, "now_ms", lambda: now[0])
    return now


def test_marks_survive_a_restart_and_change_one_at_a_time(rig: Rig, tmp_path: Path):
    thread = rig.thread()
    rig.mark(thread, pinned=True)
    rig.mark(thread, flag="red")

    kept = AgentChatStore(tmp_path / "chat.sqlite").marks.read()

    assert list(kept["pinned"]) == [thread]
    assert kept["flags"] == {thread: "red"}
    assert rig.mark(thread, pinned=False)["flags"] == {thread: "red"}
    assert rig.mark(thread, flag="")["flags"] == {}


def test_pinning_again_keeps_the_place_under_pinned(rig: Rig, clock: list[int]):
    thread = rig.thread()
    rig.mark(thread, pinned=True)
    clock[0] = 2_000

    assert rig.mark(thread, pinned=True)["pinned"] == {thread: 1_000}


def test_archiving_unpins_and_can_be_undone(rig: Rig):
    thread = rig.thread()
    rig.mark(thread, pinned=True, flag="blue")

    marks = rig.mark(thread, archived=True)

    assert (list(marks["archived"]), marks["pinned"], marks["flags"]) == (
        [thread],
        {},
        {thread: "blue"},
    )
    assert rig.mark(thread, archived=False)["archived"] == {}
    assert rig.store.get_session(thread) is not None


def test_a_rename_needs_a_name(rig: Rig):
    thread = rig.thread()
    rig.mark(thread, title="  Fix the\n cart ")
    refused = rig.http.patch(
        f"{BASE}/sessions/{thread}/marks", json={"title": "  ", "pinned": True}
    )

    assert rig.store.get_session(thread).title == "Fix the cart"
    assert refused.status_code == 422
    assert rig.marks()["pinned"] == {}


def test_only_coding_threads_take_marks(rig: Rig):
    for session_id in ("gone", rig.thread(surface="jarvis")):
        answer = rig.http.patch(f"{BASE}/sessions/{session_id}/marks", json={"pinned": True})
        assert answer.status_code == 404
    assert rig.marks()["pinned"] == {}


def test_a_hand_order_covers_every_message_so_far_and_can_be_dropped(rig: Rig, clock: list[int]):
    first, second = rig.thread(), rig.thread()
    rig.store.update_session(first, last_message_ms=9_000)
    rig.store.update_session(second, last_message_ms=500)
    body = {"project_id": "shop", "session_ids": [second, first, second]}

    order = rig.http.put(f"{BASE}/thread-order", json=body).json()["order"]

    assert order == {"shop": {"session_ids": [second, first], "ordered_ms": 9_000}}
    dropped = rig.http.put(f"{BASE}/thread-order", json={**body, "session_ids": []})
    assert dropped.json()["order"] == {}


def test_an_old_profile_fills_gaps_and_overrules_nothing(rig: Rig):
    unknown, unpinned = rig.thread(), rig.thread()
    rig.mark(unpinned, pinned=True)
    rig.mark(unpinned, pinned=False)
    rig.http.put(f"{BASE}/thread-order", json={"project_id": "shop", "session_ids": [unknown]})

    marks = rig.http.post(
        f"{BASE}/thread-marks/adopt",
        json={
            "pinned": {unknown: 5, unpinned: 6, "gone": 7},
            "archived": {},
            "flags": {unknown: "orange"},
            "order": {
                "shop": {"session_ids": [unpinned], "ordered_ms": 1},
                "site": {"session_ids": [unknown], "ordered_ms": 2},
            },
        },
    ).json()

    assert marks["pinned"] == {unknown: 5}
    assert marks["flags"] == {unknown: "orange"}
    assert marks["order"]["shop"]["session_ids"] == [unknown]
    assert marks["order"]["site"] == {"session_ids": [unknown], "ordered_ms": 2}


def test_a_deleted_thread_takes_its_marks_along(rig: Rig):
    thread = rig.thread()
    rig.mark(thread, pinned=True, flag="red")

    rig.store.delete_session(thread)

    assert rig.marks() == {"pinned": {}, "archived": {}, "flags": {}, "order": {}}


def test_every_change_tells_the_open_windows(rig: Rig, monkeypatch: pytest.MonkeyPatch):
    sent: list[str] = []
    monkeypatch.setattr(thread_marks.view_invalidation, "invalidate", sent.append)
    thread = rig.thread()

    rig.mark(thread, title="New")
    rig.http.put(f"{BASE}/thread-order", json={"project_id": "shop", "session_ids": [thread]})

    assert sent == ["thread_marks", "thread_marks"]
