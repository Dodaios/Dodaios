"""Identify transcript copies made before voice imports carried their call ID."""

from __future__ import annotations

from typing import Any


def mark_archived_speech(events: list[dict[str, Any]], store: Any) -> list[dict[str, Any]]:
    """Annotate the display copy only. Old typed messages have no source marker.

    A legacy assistant turn has an explicit voice runner. Its preceding user
    line does not, so require the recorded question AND answer in the same
    call before classifying it. Calls without recaps keep their old history.
    """
    if store is None:
        return events
    starts = [
        (index, event)
        for index, event in enumerate(events)
        if event["kind"] == "turn_started"
        and event["payload"].get("runner") == "voice"
        and not event["payload"].get("voice_transcript")
    ]
    if not starts:
        return events
    answers = {
        event["payload"].get("turn_id"): event["payload"].get("text", "").strip()
        for event in events
        if event["kind"] == "assistant_text"
    }
    calls: dict[str, dict[str, Any]] = {}
    for event in events:
        p = event["payload"]
        if event["kind"] == "notice" and p.get("kind") == "call_recap" and p.get("call_id"):
            calls.setdefault(p["call_id"], event)
    by_turn, by_seq = _source_calls(events, store, starts, answers, calls)
    if not by_turn:
        return events
    result = []
    for event in events:
        payload = event["payload"]
        source = by_seq.get(event["seq"]) or by_turn.get(payload.get("turn_id", ""))
        result.append(
            {**event, "payload": {**payload, "voice_transcript": source}} if source else event
        )
    return result


def _source_calls(
    events: list[dict[str, Any]],
    store: Any,
    starts: list[tuple[int, dict[str, Any]]],
    answers: dict[str, str],
    calls: dict[str, dict[str, Any]],
) -> tuple[dict[str, str], dict[int, str]]:
    by_turn: dict[str, str] = {}
    by_seq: dict[int, str] = {}
    for call_id, recap in calls.items():
        end = recap["ts_ms"]
        # Durations are stored in whole seconds. The pending notice is posted
        # just after hangup, so allow for rounding and recorder delivery.
        begin = end - (recap["payload"].get("duration_s", 0) + 2) * 1000
        candidates = [(i, e) for i, e in starts if begin <= e["ts_ms"] <= end]
        if not candidates:
            continue
        recorded = {
            (row.user_text.strip(), row.jarvis_text.strip()) for row in store.get_turns(call_id)
        }
        replies = {reply for _, reply in recorded if reply}
        for index, start in candidates:
            turn = start["payload"]["turn_id"]
            answer = answers.get(turn)
            if answer not in replies:
                continue
            by_turn[turn] = call_id
            if index:
                prior = events[index - 1]
                data = prior["payload"]
                if (
                    prior["kind"] == "user_message"
                    and set(data) == {"text"}
                    and (data["text"].strip(), answer) in recorded
                ):
                    by_seq[prior["seq"]] = call_id
    return by_turn, by_seq
