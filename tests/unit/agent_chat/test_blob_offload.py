"""Large tool output is stored in blob files and read back unchanged."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from pathlib import Path

import pytest

from dodaios.agent_chat import blob_offload as bo
from dodaios.agent_chat.store import AgentChatStore

BIG = "line of tool output caf\u00e9 \u00fc \U0001f600\n" * 6000  # well past the threshold


def _open(s: AgentChatStore) -> None:
    s.create_session(provider="p", model="m", effort="", cwd=".", session_id="s1", title="t")


@pytest.fixture
def store(tmp_path: Path):
    s = AgentChatStore(tmp_path / "with space" / "agent_chat.db")
    _open(s)
    yield s
    s.close()


def _raw(store: AgentChatStore, seq: int) -> dict:
    row = store._conn.execute(
        "SELECT payload FROM agent_chat_events WHERE session_id='s1' AND seq=?", (seq,)
    ).fetchone()
    return json.loads(row["payload"])


def _result(text: str) -> dict:
    return {"kind": "tool_result", "payload": {"call_id": "c1", "name": "Bash", "output": text}}


def test_write_offloads_and_read_is_identical(store: AgentChatStore) -> None:
    assert len(BIG) > bo.THRESHOLD
    out = store.append_event("s1", _result(BIG))
    assert out["payload"]["output"] == BIG  # what is published stays whole
    stored = _raw(store, out["seq"])
    assert len(stored["output"]) == bo.PREVIEW_CHARS and stored["_blobs"][0]["chars"] == len(BIG)
    (event,) = store.list_events("s1")
    assert event["payload"] == {"call_id": "c1", "name": "Bash", "output": BIG}
    assert store.list_events_of("s1", ["tool_result"])[0]["payload"].get("output") is None
    page, _ = store.snapshot_page("s1", 0, out["seq"])
    assert json.loads(page)["events"][0]["payload"]["output"] == BIG


def test_small_output_and_other_kinds_stay_inline(store: AgentChatStore) -> None:
    store.append_event("s1", _result("short"))
    store.append_event("s1", {"kind": "user_message", "payload": {"text": BIG}})
    assert "_blobs" not in _raw(store, 1) and "_blobs" not in _raw(store, 2)


def test_tool_call_input_string_offloaded(store: AgentChatStore) -> None:
    call = {
        "kind": "tool_call",
        "payload": {"call_id": "c", "input": {"content": BIG, "path": "a"}},
    }
    store.append_event("s1", call)
    assert _raw(store, 1)["input"]["content"] != BIG
    assert store.list_events("s1")[0]["payload"] == call["payload"]


def test_database_shrinks_and_preview_read_skips_blob(
    store: AgentChatStore, tmp_path: Path
) -> None:
    for _ in range(5):
        store.append_event("s1", _result(BIG))
    size = store._conn.execute("SELECT SUM(length(payload)) FROM agent_chat_events").fetchone()[0]
    assert size < 5 * bo.PREVIEW_CHARS * 4
    assert (
        len(list((tmp_path / "with space" / bo.BLOB_DIR_NAME).rglob("*.z"))) == 1
    )  # same text, one file
    rows = store._conn.execute("SELECT seq, ts_ms, kind, payload FROM agent_chat_events").fetchall()
    preview = store._decode_event_rows(rows, hydrate=False)[0]["payload"]
    assert preview["output"] == BIG[: bo.PREVIEW_CHARS] and "_blobs" in preview


def test_missing_blob_degrades_to_preview_with_marker(store: AgentChatStore) -> None:
    store.append_event("s1", _result(BIG))
    for f in store.blobs.root.rglob("*.z"):
        f.unlink()
    out = store.list_events("s1")[0]["payload"]["output"]
    assert out.startswith(BIG[:100]) and out.endswith(bo.MISSING_NOTE)
    page, _ = store.snapshot_page("s1", 0, 1)
    assert bo.MISSING_NOTE.strip() in json.loads(page)["events"][0]["payload"]["output"]


def test_corrupt_blob_degrades(store: AgentChatStore) -> None:
    store.append_event("s1", _result(BIG))
    for f in store.blobs.root.rglob("*.z"):
        f.write_bytes(b"not zlib")
    assert store.list_events("s1")[0]["payload"]["output"].endswith(bo.MISSING_NOTE)


def test_memory_store_never_offloads() -> None:
    s = AgentChatStore()
    _open(s)
    s.append_event("s1", _result(BIG))
    assert s.blobs is None and s.list_events("s1")[0]["payload"]["output"] == BIG


def _old_rows(store: AgentChatStore, n: int) -> None:
    """Rows as an older build wrote them: the full text inline."""
    store.create_session(provider="p", model="m", effort="", cwd=".", session_id="s2")
    for i in range(n):
        text = f"{i} " + BIG
        store._conn.execute(
            "INSERT INTO agent_chat_events VALUES ('s2', ?, 1, 'tool_result', ?)",
            (i + 1, json.dumps({"call_id": str(i), "output": text})),
        )
        store._conn.execute(  # a small row between, which stays as it is
            "INSERT INTO agent_chat_events VALUES ('s2', ?, 1, 'notice', '{}')", (1000 + i,)
        )
    store._conn.commit()


def test_migration_batches_resume_and_keep_content(store: AgentChatStore) -> None:
    _old_rows(store, 20)
    assert bo.migrate_step(store)  # one batch moves at most _WRITE_ROWS rows
    left = store._conn.execute(
        "SELECT COUNT(*) FROM agent_chat_events WHERE length(payload) > ?", (bo.THRESHOLD,)
    ).fetchone()[0]
    assert 0 < left < 20
    # a new process: the cursor is in the database, the next call continues
    reopened = AgentChatStore(store._path)
    try:
        asyncio.run(bo.run_migration(reopened, pause_s=0))
        assert not bo.migrate_step(reopened)
        assert (
            reopened._conn.execute(
                "SELECT COUNT(*) FROM agent_chat_events WHERE length(payload) > ?", (bo.THRESHOLD,)
            ).fetchone()[0]
            == 0
        )
        events = reopened.list_events("s2")
        outs = [e["payload"]["output"] for e in events if e["kind"] == "tool_result"]
        assert outs == [f"{i} " + BIG for i in range(20)]
    finally:
        reopened.close()


def test_migration_picks_up_rows_appended_after_it_finished(store: AgentChatStore) -> None:
    _old_rows(store, 2)
    asyncio.run(bo.run_migration(store, pause_s=0))
    store._conn.execute(
        "INSERT INTO agent_chat_events VALUES ('s2', 99, 1, 'tool_result', ?)",
        (json.dumps({"output": BIG}),),
    )
    store._conn.commit()
    asyncio.run(bo.run_migration(store, pause_s=0))
    assert _count_big(store) == 0


def _count_big(store: AgentChatStore) -> int:
    return store._conn.execute(
        "SELECT COUNT(*) FROM agent_chat_events WHERE length(payload) > ?", (bo.THRESHOLD,)
    ).fetchone()[0]


def test_readers_do_not_wait_for_a_migration_batch(store: AgentChatStore) -> None:
    _old_rows(store, 12)
    other = sqlite3.connect(store._path)
    other.row_factory = sqlite3.Row
    bo.migrate_step(store)
    start = time.perf_counter()
    assert other.execute("SELECT COUNT(*) FROM agent_chat_events").fetchone()[0] > 0
    assert time.perf_counter() - start < 1
    other.close()
