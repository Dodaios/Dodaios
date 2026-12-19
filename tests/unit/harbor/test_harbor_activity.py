"""Check the read-only projection with synthetic runner events."""

import json
import sqlite3

from Harbor.harbor_activity import artifacts, fold, snapshot


def project(events, now=500):
    return fold(
        ("session", "Build", "provider", "", 0, ""),
        [(i, kind, json.dumps(body)) for i, (kind, body) in enumerate(events)],
        now,
    )


def test_files_and_privacy():
    assert artifacts({"Path": r"C:\private\main.py"}) == ["main.py"]
    assert artifacts({"command": "type src/page.tsx"}) == ["page.tsx"]
    assert artifacts({"patch": "*** Update File: lib/ui.css"}) == ["ui.css"]
    state = project(
        [
            ("turn_started", {"runner": "custom"}),
            ("agent_message", {"message_id": "m", "sender_name": "A", "text": "private"}),
            ("agent_message_status", {"message_id": "m", "status": "delivered"}),
            ("tool_call", {"name": "write", "input": {"path": "private/a.py", "text": "private"}}),
        ]
    )
    assert state["files"] == [("a.py", "write")]
    assert state["messages"] == [["A", "delivered"]]
    assert "private" not in json.dumps(state)


def test_lifecycle():
    start = [("turn_started", {}), ("subagent_started", {"agent_id": 1, "description": "Review"})]
    assert project(start)["children"] == ["Review"]
    assert project(start, 700_000)["state"] == "stale"
    assert project([*start, ("approval_required", {})])["state"] == "waiting"
    end = project([*start, ("subagent_finished", {"agent_id": 1}), ("turn_finished", {})])
    assert not end["children"]
    assert end["state"] == "rest"


def test_read_only_snapshot(tmp_path):
    path = tmp_path / "events.db"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE agent_chat_sessions (
          session_id, title, provider, runtime, updated_ms, forked_from, surface, cleared_seq
        );
        CREATE TABLE agent_chat_events (session_id, seq, ts_ms, kind, payload);
        INSERT INTO agent_chat_sessions VALUES ('s','Demo','any','',1,'','agent',1);
        INSERT INTO agent_chat_events VALUES ('s',1,1,'turn_started','{}');
    """)
    db.close()
    original = path.read_bytes()
    assert snapshot(path)[0]["state"] == "rest"
    assert path.read_bytes() == original


def test_stable_desks():
    from Harbor.harbor import arrange

    rows = [dict(id=i, state="active") for i in range(7)]
    assert arrange(rows[:6], list(reversed(rows))) == rows[:6]
    assert arrange(rows[:6], rows[1:]) == [rows[6], *rows[1:6]]


def test_long_turn(tmp_path):
    import time

    path = tmp_path / "long.db"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE agent_chat_sessions (
          session_id, title, provider, runtime, updated_ms, forked_from, surface, cleared_seq
        );
        CREATE TABLE agent_chat_events (session_id, seq, ts_ms, kind, payload);
        INSERT INTO agent_chat_sessions VALUES ('s','Demo','any','',1,'','agent',0);
        INSERT INTO agent_chat_events VALUES ('s',1,1,'turn_started','{}');
    """)
    db.executemany(
        "INSERT INTO agent_chat_events VALUES ('s',?,?,'tool_call','{}')",
        [(n, int(time.time() * 1000)) for n in range(2, 120)],
    )
    db.commit()
    db.close()
    assert snapshot(path)[0]["state"] == "active"


def test_frame_stream_closes_on_partial_header():
    import socket
    import struct

    from Harbor import harbor

    previous = harbor.image
    try:
        reader, writer = socket.socketpair()
        with reader, writer:
            writer.sendall(struct.pack("<I", 3) + b"jpg" + b"x")
            writer.shutdown(socket.SHUT_WR)
            harbor.receive_frames(reader)
            assert harbor.image == b"jpg"
    finally:
        harbor.image = previous
