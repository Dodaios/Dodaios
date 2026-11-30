"""Legacy call transcript copies can be collapsed without hiding typed messages."""

from types import SimpleNamespace

from dodaios.agent_chat.archived_speech import mark_archived_speech


def test_only_the_confirmed_pair_belongs_in_the_recap():
    def event(event_kind, seq, **payload):
        return {"kind": event_kind, "ts_ms": 1000 + seq, "seq": seq, "payload": payload}

    events = [
        event("user_message", 1, text="Same words"),
        event("user_message", 2, text="Same words"),
        event("turn_started", 3, runner="voice", turn_id="v"),
        event("assistant_text", 4, turn_id="v", text="Spoken answer"),
        event("turn_finished", 5, turn_id="v"),
        event("user_message", 6, text="Another typed message"),
        event("notice", 7, kind="call_recap", duration_s=21, call_id="c"),
    ]
    archive = SimpleNamespace(
        get_turns=lambda _: [SimpleNamespace(user_text="Same words", jarvis_text="Spoken answer")]
    )
    visible = [
        e["seq"]
        for e in mark_archived_speech(events, archive)
        if not e["payload"].get("voice_transcript")
    ]
    assert visible == [1, 6, 7]
    assert not any(e["payload"].get("voice_transcript") for e in events)
