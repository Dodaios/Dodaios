"""Chat store reads never wait on the writer or each other; targeted reads match full ones."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import turn_prompts
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.turn_errors import APP_RESTARTED


@pytest.fixture
def store(tmp_path: Path):
    db = AgentChatStore(tmp_path / "agent_chat.db")
    try:
        yield db
    finally:
        db.close()


def _session(store: AgentChatStore, sid: str = "s1") -> str:
    store.create_session(
        session_id=sid, provider="fake", model="m", effort="", cwd=".", surface="agent"
    )
    return sid


def _max_seq(store: AgentChatStore, sid: str) -> int:
    with store._lock:
        row = store._conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM agent_chat_events WHERE session_id = ?", (sid,)
        ).fetchone()
    return int(row[0])


def test_lookups_finish_while_the_writer_holds_its_lock_mid_transaction(store):
    sid = _session(store)
    store.set_permission_override(sid, "plan")
    store.set_thread_owner(sid, owner_session="lead", owner_agent="jarvis")
    store.save_queued_message("q1", sid, {"text": "later"})
    store.replace_approval_memory(sid, "tools", ["Read"])
    store.save_parked_work(sid, "t0", {"request": "wait"})
    store.save_side_thread("side", sid, "aside")
    store.save_remote_turn(sid, "t0", "cloud", {"a": 1})
    store.save_thread_prs(
        sid,
        [{"owned": True, "published": True, "number": 7, "state": "open",
          "repo": "o/r", "url": "https://example.invalid/7"}],
    )
    store.append_event(sid, make_event("user_message", {"text": "go"}))
    store.append_event(sid, make_event("assistant_text", {"turn_id": "t0", "text": "done"}))
    finished = store.append_event(sid, make_event("turn_finished", {"turn_id": "t0"}))
    reads = {
        "permission_override": lambda: store.permission_override(sid),
        "thread_owner": lambda: store.thread_owner(sid)["owner_session"],
        "thread_owners": lambda: len(store.thread_owners("lead")),
        "turn_terminal": lambda: store.turn_terminal(sid, "t0")["seq"],
        "turn_has_text_before": lambda: store.turn_has_text_before(sid, "t0", finished["seq"]),
        "queued_message": lambda: store.queued_message("q1")["text"],
        "approval_memory": lambda: store.approval_memory(),
        "parked_work": lambda: len(store.parked_work()),
        "side_threads": lambda: len(store.side_threads(sid)),
        "recent_user_messages": lambda: len(store.recent_user_messages(sid)),
        "get_remote_turn": lambda: store.get_remote_turn(sid, "t0")["state"],
        "list_remote_turns": lambda: len(store.list_remote_turns()),
        "list_thread_prs": lambda: store.list_thread_prs(sid)[0]["number"],
        "sessions_on": lambda: [s.session_id for s in store.sessions_on("agent", "fake")],
    }
    with ThreadPoolExecutor(max_workers=4) as pool, store._lock:
        # A write in flight on the writer connection: readers see the last commit.
        store._conn.execute(
            "UPDATE agent_chat_permission_overrides SET mode = 'uncommitted' WHERE session_id = ?",
            (sid,),
        )
        results = {name: pool.submit(read).result(timeout=3) for name, read in reads.items()}
        store._conn.rollback()
    assert results == {
        "permission_override": "plan",
        "thread_owner": "lead",
        "thread_owners": 1,
        "turn_terminal": finished["seq"],
        "turn_has_text_before": True,
        "queued_message": "later",
        "approval_memory": [(sid, "tools", "Read")],
        "parked_work": 1,
        "side_threads": 1,
        "recent_user_messages": 1,
        "get_remote_turn": {"a": 1},
        "list_remote_turns": 1,
        "list_thread_prs": 7,
        "sessions_on": [sid],
    }


def test_readers_of_one_kind_do_not_wait_for_each_other(store):
    sid = _session(store)
    store.append_event(sid, make_event("user_message", {"text": "hello"}))
    with ThreadPoolExecutor(max_workers=2) as pool:
        # A long sidebar read holds a session reader; the click's lookup still answers.
        with store._sessions.read(), store._history.read():
            assert pool.submit(store.get_session, sid).result(timeout=3).session_id == sid
            assert pool.submit(store.list_events, sid).result(timeout=3)[0]["seq"] == 1
            assert pool.submit(store.permission_override, sid).result(timeout=3) == ""


def test_a_write_is_visible_to_the_next_read_on_any_thread(store):
    sid = _session(store)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for mode in ("plan", "bypass", "ask"):
            store.set_permission_override(sid, mode)
            assert {pool.submit(store.permission_override, sid).result() for _ in range(8)} == {
                mode
            }


def test_the_read_pool_keeps_a_few_connections_and_closes_with_the_store(tmp_path):
    db = AgentChatStore(tmp_path / "pool.db")
    sid = _session(db)
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: db.get_session(sid), range(64)))
    assert 1 <= len(db._sessions._idle) <= 4
    db.close()
    assert db._sessions._idle == []


def test_next_seq_counter_matches_the_log_across_restarts(tmp_path):
    path = tmp_path / "agent_chat.db"
    db = AgentChatStore(path)
    sid = _session(db)
    other = _session(db, "s2")
    for i in range(5):
        db.append_event(sid, make_event("notice", {"i": i}))
    db.append_event(other, make_event("notice", {}))
    assert _max_seq(db, sid) == 5
    db.close()

    again = AgentChatStore(path)
    try:
        stored = again.append_event(sid, make_event("notice", {"i": 5}))
        assert stored["seq"] == 6 == _max_seq(again, sid)
        assert again.append_event(other, make_event("notice", {}))["seq"] == 2
        # A deleted session starts over at 1, as MAX(seq) + 1 always did.
        assert again.delete_session(sid)
        _session(again)
        assert again.append_event(sid, make_event("notice", {}))["seq"] == 1
        assert [e["seq"] for e in again.list_events(other)] == [1, 2]
    finally:
        again.close()


def test_reopening_a_restarted_turn_reuses_the_seq_it_freed(store):
    sid = _session(store)
    store.append_event(sid, make_event("turn_started", {"turn_id": "t1"}))
    store.append_event(
        sid,
        make_event(
            "turn_finished",
            {"turn_id": "t1", "status": "error", "error": APP_RESTARTED},
        ),
    )
    assert store.reopen_restarted_turn(sid, "t1")
    assert store.append_event(sid, make_event("notice", {}))["seq"] == 2 == _max_seq(store, sid)


def test_a_failed_insert_forgets_the_counter(store):
    sid = _session(store)
    store.append_event(sid, make_event("notice", {}))
    store._next_seq[sid] = 1  # out of step: the insert collides with seq 1

    with pytest.raises(Exception, match="UNIQUE"):
        store.append_event(sid, make_event("notice", {}))
    store._conn.rollback()
    assert sid not in store._next_seq
    assert store.append_event(sid, make_event("notice", {}))["seq"] == 2


def test_started_by_still_needs_the_first_message_after_a_restart(tmp_path):
    path = tmp_path / "agent_chat.db"
    lead = {"agent_id": "jarvis", "name": "Jarvis"}
    db = AgentChatStore(path)
    person, agent = _session(db, "person"), _session(db, "agent")
    db.append_event(person, make_event("user_message", {"text": "mine"}))
    db.append_event(agent, make_event("notice", {}))
    db.close()
    again = AgentChatStore(path)
    try:
        again.append_event(person, make_event("user_message", {"text": "x", "author": lead}))
        again.append_event(agent, make_event("user_message", {"text": "y", "author": lead}))
        again.append_event(agent, make_event("user_message", {"text": "z", "author": lead}))
        assert again.get_session(person).started_by == ""
        assert again.get_session(agent).started_by == "jarvis"
    finally:
        again.close()


def test_a_title_read_from_before_a_delete_is_never_cached(store):
    reader = store._sessions
    started = reader.generation
    reader.forget("gone")
    reader.remember(("gone", 0), ("Old", "Old"), started)
    assert reader.cached(("gone", 0)) is None
    reader.remember(("gone", 0), ("New", "New"), reader.generation)
    assert reader.cached(("gone", 0)) == ("New", "New")


# ----------------------------------------------------------- targeted reads


def _history(store: AgentChatStore, sid: str) -> None:
    ask = {
        "turn_id": "t1",
        "question_id": "q1",
        "deferred": True,
        "questions": [{"question": "Which?", "options": [{"label": "A"}, {"label": "B"}]}],
    }
    events: list[tuple[str, dict[str, Any]]] = [
        ("user_message", {"text": "old"}),
        ("question_required", {**ask, "question_id": "q0"}),
        ("conversation_cleared", {}),
        ("user_message", {"text": "start"}),
        ("turn_started", {"turn_id": "t1"}),
        ("assistant_text", {"turn_id": "t1", "text": "plan text"}),
        ("tool_result", {"turn_id": "t1", "call_id": "c", "output": "x" * 5000}),
        ("plan_ready", {"turn_id": "t1", "build_mode": "auto"}),
        ("turn_finished", {"turn_id": "t1", "status": "done"}),
        ("question_required", ask),
        ("question_progress", {"question_id": "q1", "answers": [None]}),
        ("question_progress", {"question_id": 1, "answers": []}),
        ("question_progress", {"question_id": ["q1"], "answers": []}),
        ("agent_message", {"message_id": "m1", "text": "hi"}),
        ("agent_message_status", {"message_id": "m1", "status": "read"}),
        ("agent_message_status", {"message_id": "m2", "status": "read"}),
        ("notice", {"kind": "message_queued"}),
    ]
    for kind, payload in events:
        store.append_event(sid, make_event(kind, payload))
    # A damaged row degrades to an empty payload in every reader.
    seq = store.append_event(sid, make_event("question_resolved", {"question_id": "q1"}))["seq"]
    with store._lock:
        store._conn.execute(
            "UPDATE agent_chat_events SET payload = '{broken' WHERE session_id = ? AND seq = ?",
            (sid, seq),
        )
        store._conn.commit()


@pytest.mark.parametrize("path", ["file", "memory"])
def test_targeted_reads_equal_the_filtered_full_history(tmp_path, path):
    db = AgentChatStore(tmp_path / "chat.db" if path == "file" else ":memory:")
    try:
        sid = _session(db)
        _history(db, sid)
        full = db.list_events(sid)
        assert json.dumps(full).count("plan text") == 1

        kinds = ("question_required", "question_resolved", "question_progress")
        matched = db.list_events_matching(
            sid, kinds, field="question_id", value="q1", every=("turn_started",)
        )
        assert matched == [
            e
            for e in full
            if e["kind"] == "turn_started"
            or (e["kind"] in kinds and e["payload"].get("question_id") == "q1")
        ]
        for qid in ("q0", "q1", "missing"):
            narrow = db.list_events_matching(
                sid, kinds, field="question_id", value=qid, every=("turn_started",)
            )
            assert turn_prompts.open_ask(narrow, qid) == turn_prompts.open_ask(full, qid)
        assert turn_prompts.open_ask(full, "q1") is not None

        plan_kinds = ("plan_ready", "plan_resolved", "assistant_text", "turn_finished")
        plan = db.list_events_matching(
            sid, plan_kinds, field="turn_id", value="t1", every=("turn_started",)
        )
        assert turn_prompts.open_plan(plan, "t1") == turn_prompts.open_plan(full, "t1")
        assert turn_prompts.turn_reply(plan, "t1") == turn_prompts.turn_reply(full, "t1")
        assert turn_prompts.open_plan(full, "t1") is not None

        assert db.incoming_message(sid, "m1") == {
            "message_id": "m1", "text": "hi", "status": "read"
        }
        assert db.incoming_message(sid, "m2") is None

        latest = db.latest_turn_event(sid)
        boundary = next(
            e for e in reversed(full) if e["kind"] in {"turn_started", "turn_finished"}
        )
        assert latest == boundary

        finished = [e for e in full if e["kind"] == "turn_finished"]
        assert db.list_events_of(sid, ("turn_finished",)) == finished
        relevant = [e for e in full if e["kind"] in {"agent_message", "notice"}]
        assert db.list_events_of(sid, ("agent_message", "notice")) == relevant
        assert db.last_seq(sid) == full[-1]["seq"]
        with pytest.raises(ValueError, match="payload key"):
            db.list_events_matching(sid, kinds, field="a') OR 1=1 --", value="x")
    finally:
        db.close()
