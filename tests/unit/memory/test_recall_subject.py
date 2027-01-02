"""Per-speaker rows in the recall message log (BL-010 T06, ADR 0006).

A message with no speaker row is the owner's, which is every existing row. A
member's messages are reachable only by asking for that member, so the owner's
search and history never show them and an unknown speaker's turn is not logged.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import pytest_asyncio

from dodaios.memory import RecallStore
from dodaios.memory.vault.models import EVERYONE, NO_PERSONAL, Subject, for_turn

MEMBER = Subject.member("subj_a1b2c3d4")
OTHER = Subject.member("subj_ffffffff")


@pytest_asyncio.fixture
async def store(tmp_path: Path):
    s = RecallStore(tmp_path / "recall.db")
    await s.open()
    yield s
    await s.close()


async def _say(store: RecallStore, text: str, *, subject: Subject | None = None) -> int:
    return await store.record_message(
        trace_id="t", role="user", text=text, thread_id="th", subject=subject
    )


def _texts(rows) -> list[str]:
    return sorted(r["text"] for r in rows)


@pytest.mark.asyncio
async def test_default_is_the_owner_and_reads_hide_a_members_messages(store):
    await _say(store, "owner talks about pineapple")
    await _say(store, "member talks about pineapple", subject=MEMBER)

    assert _texts(await store.recent_messages()) == ["owner talks about pineapple"]
    hits = await store.search_messages("pineapple")
    assert _texts(hits) == ["owner talks about pineapple"]


@pytest.mark.asyncio
async def test_a_member_sees_only_their_own_messages(store):
    await _say(store, "owner talks about pineapple")
    await _say(store, "member talks about pineapple", subject=MEMBER)
    await _say(store, "other talks about pineapple", subject=OTHER)

    assert _texts(await store.recent_messages(subject=MEMBER)) == ["member talks about pineapple"]
    assert _texts(await store.search_messages("pineapple", subject=OTHER)) == [
        "other talks about pineapple"
    ]


@pytest.mark.asyncio
async def test_an_unknown_speaker_is_not_logged_and_reads_nothing(store):
    await _say(store, "owner talks about pineapple")

    assert await _say(store, "who said this", subject=NO_PERSONAL) == 0
    assert await store.recent_messages(subject=NO_PERSONAL) == []
    assert await store.search_messages("pineapple", subject=NO_PERSONAL) == []
    assert _texts(await store.recent_messages()) == ["owner talks about pineapple"]


@pytest.mark.asyncio
async def test_the_running_turn_is_the_default_speaker(store):
    with for_turn(MEMBER):
        await _say(store, "member says hello")
        assert _texts(await store.recent_messages()) == ["member says hello"]
    assert await store.recent_messages() == []
    assert _texts(await store.recent_messages(subject=MEMBER)) == ["member says hello"]


@pytest.mark.asyncio
async def test_everyone_reads_all_but_cannot_write(store):
    await _say(store, "owner line")
    await _say(store, "member line", subject=MEMBER)

    assert _texts(await store.recent_messages(subject=EVERYONE)) == ["member line", "owner line"]
    assert await _say(store, "nobody", subject=EVERYONE) == 0


@pytest.mark.asyncio
async def test_pruning_removes_the_speaker_row_too(store):
    row = await _say(store, "old member line", subject=MEMBER)
    conn = store._require_conn()
    await conn.execute(
        "UPDATE messages SET created_at = datetime('now', '-400 days') WHERE id = ?", (row,)
    )
    assert await store.prune_older_than(30) == 1
    cur = await conn.execute("SELECT COUNT(*) FROM message_speaker")
    assert (await cur.fetchone())[0] == 0
    await cur.close()


@pytest.mark.asyncio
async def test_a_database_from_before_this_change_keeps_every_message_as_the_owner(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.executescript(
        """
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, trace_id TEXT NOT NULL, thread_id TEXT,
            timestamp_ns INTEGER NOT NULL,
            role TEXT NOT NULL CHECK (role IN
                ('user','assistant','system','tool','computer_use','announcement')),
            text TEXT NOT NULL, tool_calls TEXT, reasoning TEXT, provider TEXT, model TEXT,
            tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')));
        INSERT INTO messages(trace_id, timestamp_ns, role, text)
        VALUES ('t', 1, 'user', 'a line from the old days');
        """
    )
    db.commit()
    db.close()
    s = RecallStore(path)
    await s.open()
    try:
        assert _texts(await s.recent_messages()) == ["a line from the old days"]
        assert await s.recent_messages(subject=MEMBER) == []
    finally:
        await s.close()


@pytest.mark.asyncio
async def test_bad_speaker_rows_are_rejected_by_the_database(store):
    row = await _say(store, "member line", subject=MEMBER)
    conn = store._require_conn()
    with pytest.raises(sqlite3.IntegrityError):
        await conn.execute(
            "UPDATE message_speaker SET speaker_ref = '' WHERE message_id = ?", (row,)
        )
