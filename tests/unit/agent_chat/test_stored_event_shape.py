"""The observer and history panes must agree about a turn's first completion."""

from contextlib import closing

from dodaios.agent_chat.store import AgentChatStore


def test_terminal_and_history_keep_the_same_event_coordinates(tmp_path):
    with closing(AgentChatStore(tmp_path / "agent_chat.db")) as store:
        session = store.create_session(provider="test", model="", effort="", cwd=str(tmp_path))
        sid = session.session_id
        assert store.turn_terminal(sid, "a") is None
        for kind, status in (("turn_started", "running"), ("turn_finished", "done")):
            store.append_event(
                sid,
                {
                    "kind": kind,
                    "ts_ms": 1712345678000,
                    "payload": {"turn_id": "a", "status": status},
                },
            )
        expected = {
            "seq": 2,
            "ts_ms": 1712345678000,
            "kind": "turn_finished",
            "payload": {"turn_id": "a", "status": "done"},
        }
        assert store.turn_terminal(sid, "a") == expected
        assert store.latest_turn_event(sid) == expected
        assert store.list_events(sid)[-1] == expected


def test_damaged_history_payload_keeps_the_record_identity(tmp_path):
    rows = [{"seq": "7", "ts_ms": "101", "kind": "notice", "payload": "{"}]
    for database in (":memory:", tmp_path / "agent_chat.db"):
        with closing(AgentChatStore(database)) as store:
            for hydrate in (False, True):
                assert store._decode_event_rows(rows, hydrate=hydrate) == [
                    {"seq": 7, "ts_ms": 101, "kind": "notice", "payload": {}}
                ]
