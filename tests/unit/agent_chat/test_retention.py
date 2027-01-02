"""Opt-in trimming of old tool output (``dodaios.agent_chat.retention``)."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from dodaios.agent_chat import retention
from dodaios.agent_chat.events import now_ms
from dodaios.agent_chat.store import AgentChatStore

DAY_MS = 24 * 60 * 60 * 1000
BIG = "x" * 20_000


def _store(tmp_path: Path) -> tuple[AgentChatStore, str]:
    store = AgentChatStore(tmp_path / "chat.sqlite")
    session = store.create_session(
        provider="claude-cli", model="", effort="", cwd=str(tmp_path), surface="agent"
    )
    return store, session.session_id


def _result(store: AgentChatStore, sid: str, *, age_days: int, output: Any, **extra: Any) -> int:
    event = store.append_event(
        sid,
        {
            "kind": "tool_result",
            "ts_ms": now_ms() - age_days * DAY_MS,
            "payload": {
                "turn_id": "t",
                "call_id": "c",
                "output": output,
                "is_error": False,
                **extra,
            },
        },
    )
    return int(event["seq"])


def _output(store: AgentChatStore, sid: str, seq: int) -> Any:
    event = next(e for e in store.list_events(sid) if e["seq"] == seq)
    return event["payload"]


def test_old_long_output_keeps_a_preview_and_says_how_much_was_cut(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    old = _result(store, sid, age_days=60, output=BIG)

    stats = retention.sweep_tool_outputs(store, 30, pause_s=0)

    payload = _output(store, sid, old)
    assert stats["trimmed"] == 1
    assert payload["output"].startswith("x" * retention.KEEP_PREVIEW_CHARS)
    assert "19600 more characters removed" in payload["output"]
    assert payload["output_trimmed"] == len(BIG)
    assert payload["call_id"] == "c" and payload["is_error"] is False


def test_recent_short_structured_and_other_events_are_left_alone(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    recent = _result(store, sid, age_days=2, output=BIG)
    short = _result(store, sid, age_days=60, output="ok")
    structured = _result(store, sid, age_days=60, output=[{"type": "image", "data": BIG}])
    message = store.append_event(
        sid, {"kind": "assistant_text", "ts_ms": now_ms() - 60 * DAY_MS, "payload": {"text": BIG}}
    )

    stats = retention.sweep_tool_outputs(store, 30, pause_s=0)

    assert stats["trimmed"] == 0
    assert _output(store, sid, recent)["output"] == BIG
    assert _output(store, sid, short)["output"] == "ok"
    assert _output(store, sid, structured)["output"][0]["data"] == BIG
    assert _output(store, sid, message["seq"])["text"] == BIG


def test_a_second_sweep_has_nothing_left_to_cut(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    _result(store, sid, age_days=60, output=BIG)

    assert retention.sweep_tool_outputs(store, 30, pause_s=0)["trimmed"] == 1
    assert retention.sweep_tool_outputs(store, 30, pause_s=0)["trimmed"] == 0


def test_zero_days_is_off_and_a_short_window_is_raised(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    three_days = _result(store, sid, age_days=3, output=BIG)
    ten_days = _result(store, sid, age_days=10, output=BIG)

    assert retention.sweep_tool_outputs(store, 0, pause_s=0)["trimmed"] == 0
    assert retention.sweep_tool_outputs(store, 1, pause_s=0)["trimmed"] == 1

    assert _output(store, sid, three_days)["output"] == BIG  # 1 day became 7
    assert "output_trimmed" in _output(store, sid, ten_days)


def test_dry_run_counts_without_writing(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    old = _result(store, sid, age_days=60, output=BIG)

    stats = retention.sweep_tool_outputs(store, 30, dry_run=True, pause_s=0)

    assert stats["trimmed"] == 1 and stats["characters_removed"] > 19_000
    assert _output(store, sid, old)["output"] == BIG


def test_many_rows_are_trimmed_across_batches(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    seqs = [_result(store, sid, age_days=60, output=BIG) for _ in range(5)]

    cursor, trimmed = 0, 0
    before = now_ms() - 30 * DAY_MS
    while True:
        last, n, _ = store.trim_tool_outputs(before, after_rowid=cursor, limit=2)
        if last == cursor:
            break
        cursor, trimmed = last, trimmed + n

    assert trimmed == 5
    assert all("output_trimmed" in _output(store, sid, s) for s in seqs)


def test_retention_trims_an_offloaded_output_and_frees_its_blob(tmp_path: Path) -> None:
    from dodaios.agent_chat import blob_offload as bo

    store, sid = _store(tmp_path)
    big = "y" * (bo.THRESHOLD + 10_000)
    old = _result(store, sid, age_days=60, output=big)
    assert len(list(store.blobs.root.rglob("*.z"))) == 1

    stats = retention.sweep_tool_outputs(store, 30, pause_s=0)

    payload = _output(store, sid, old)
    assert stats["trimmed"] == 1
    assert payload["output_trimmed"] == len(big)
    assert payload["output"] != big and len(payload["output"]) < 500
    assert "_blobs" not in payload
    assert not list(store.blobs.root.rglob("*.z"))


def test_stop_ends_the_sweep_before_it_starts(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    old = _result(store, sid, age_days=60, output=BIG)
    stop = threading.Event()
    stop.set()

    assert retention.sweep_tool_outputs(store, 30, stop=stop, pause_s=0)["trimmed"] == 0
    assert _output(store, sid, old)["output"] == BIG


def test_start_retention_runs_one_sweep_in_the_background(tmp_path: Path) -> None:
    store, sid = _store(tmp_path)
    old = _result(store, sid, age_days=60, output=BIG)

    stop = retention.start_retention(store, 30, first_delay_s=0.01, interval_s=3600)
    try:
        for _ in range(200):
            if "output_trimmed" in _output(store, sid, old):
                break
            threading.Event().wait(0.02)
    finally:
        stop.set()

    assert "output_trimmed" in _output(store, sid, old)
