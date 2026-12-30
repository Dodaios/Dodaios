"""Personal memory vault store (ADR-0044)."""

from __future__ import annotations

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dodaios.memory.secret_guard import contains_secret
from dodaios.memory.vault import MemoryVault, consolidate, episodes, foreign_import, store
from dodaios.notify import reminders


class Clock:
    def __init__(self) -> None:
        self.value = "2026-01-01T09:00:00+00:00"

    def __call__(self) -> str:
        return self.value


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def vault(tmp_path, clock) -> MemoryVault:
    v = MemoryVault(tmp_path / "vault.db", clock=clock)
    yield v
    v.close()


def test_remember_then_same_statement_is_not_duplicated(vault):
    first = vault.remember("I live in Hamburg.", "profile", entities=["Hamburg"])
    again = vault.remember("i live in  hamburg", "profile")
    assert first.action == "added"
    assert again.action == "existing"
    assert again.memory.id == first.memory.id
    assert vault.stats()["current"] == 1


def test_supersede_keeps_history_and_answers_both_now_and_before(vault, clock):
    old = vault.remember("I live in Hamburg.", "profile", entities=["Hamburg"]).memory
    clock.value = "2026-06-01T09:00:00+00:00"
    new = vault.supersede(old.id, "I live in Berlin.", entities=["Berlin"]).memory

    current = vault.list()
    assert [m.text for m in current] == ["I live in Berlin."]
    closed = vault.get(old.id)
    assert closed.valid_to == "2026-06-01T09:00:00+00:00"
    assert closed.expired_at is not None
    assert new.supersedes_id == old.id
    assert [m.text for m in vault.history(new.id)] == ["I live in Hamburg.", "I live in Berlin."]
    assert [m.text for m in vault.about("hamburg")] == ["I live in Hamburg."]


def test_invalidate_closes_without_replacement(vault):
    m = vault.remember("I work at Acme.", "profile", entities=["Acme"]).memory
    assert vault.invalidate(m.id, reason="quit")
    assert vault.list() == []
    assert vault.list(include_closed=True)[0].id == m.id
    assert not vault.invalidate(m.id)


def test_forgotten_words_are_left_in_no_file(tmp_path):
    def copies() -> dict[str, int]:
        return {p.name: p.read_bytes().lower().count(b"canarykayak") for p in tmp_path.iterdir()}

    vault = MemoryVault(tmp_path / "vault.db")
    memory = vault.remember(
        "CANARYKAYAK my locker number is 7731.", "profile", origin="user"
    ).memory
    assert any(copies().values())
    assert vault.forget(memory.id) == 1
    assert not any(copies().values())
    vault.close()
    assert not any(copies().values())


def test_a_reader_elsewhere_delays_the_log_and_not_the_person(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "_LOG_RETRY_S", 0.05)
    vault = MemoryVault(tmp_path / "vault.db")
    memory = vault.remember("CANARYKAYAK is my boat.", "profile", origin="user").memory
    reader = sqlite3.connect(tmp_path / "vault.db")
    reader.execute("BEGIN")
    reader.execute("SELECT * FROM meta").fetchall()
    started = time.monotonic()
    assert vault.forget(memory.id) == 1
    assert time.monotonic() - started < 2
    reader.close()

    def left() -> bool:
        try:
            files = [p.read_bytes().lower() for p in tmp_path.iterdir()]
        except PermissionError:  # Windows: the vault holds a file while it cleans up
            return True
        return any(b"canarykayak" in data for data in files)

    deadline = time.monotonic() + 10
    while left() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not left()
    vault.close()


def test_forgetting_a_selection_cleans_the_files_once(tmp_path, monkeypatch):
    waiting = []

    class Timer:
        def __init__(self, *call):
            waiting.append(call)

        def start(self):
            """Never: only how many wait counts."""

    monkeypatch.setattr(store.threading, "Timer", Timer)
    vault = MemoryVault(tmp_path / "vault.db")
    ids = [vault.remember(f"Boat number {i} is blue.", "profile").memory.id for i in range(20)]
    reader = sqlite3.connect(tmp_path / "vault.db")
    reader.execute("BEGIN")
    reader.execute("SELECT * FROM meta").fetchall()
    ran = []
    vault._db.set_trace_callback(ran.append)
    assert len(vault.forget_many([*ids[:15], ids[0]]).memories) == 15
    assert sum("optimize" in sql or "wal_checkpoint" in sql for sql in ran) == 2
    for one in ids[15:]:
        assert vault.forget(one) == 1
    assert len(waiting) == 1
    reader.close()
    _wait_s, retry, args = waiting[0]
    retry(*args)
    assert (tmp_path / "vault.db-wal").stat().st_size == 0
    vault.close()


def test_forget_purges_every_version_and_blocks_inferred_rewrite(vault):
    old = vault.remember("My ex is called Sam.", "relationship", entities=["Sam"]).memory
    new = vault.supersede(old.id, "My ex Sam moved to Paris.").memory

    assert vault.forget(new.id) == 2
    assert vault.get(old.id) is None and vault.get(new.id) is None
    assert vault.search("Sam") == []
    assert vault.entities() == []
    assert all("Sam" not in str(row["detail"]) for row in vault.audit_log())
    assert len(vault.tombstones()) == 2

    blocked = vault.remember("My ex Sam moved to Paris.", "relationship", origin="inferred")
    assert blocked.action == "blocked"
    # The user saying it again is their choice.
    assert vault.remember("My ex Sam moved to Paris.", "relationship").action == "added"


def test_secrets_are_refused(vault):
    fake_key = "sk-" + "proj-" + "abcdefghijklmnopqrstuvwxyz0123456789ABCD"
    result = vault.remember(f"My OpenAI key is {fake_key}")
    assert result.action == "refused"
    assert vault.stats()["current"] == 0


def test_ephemeral_memory_expires(vault, clock):
    vault.remember(
        "I have a dentist appointment tomorrow.",
        "ephemeral",
        valid_to="2026-01-02T23:59:59+00:00",
    )
    assert len(vault.list()) == 1
    clock.value = "2026-01-03T00:00:00+00:00"
    assert vault.list() == []
    with pytest.raises(ValueError):
        vault.remember("Something short-lived.", "ephemeral")


def test_search_ranks_entity_matches_and_hides_closed_rows(vault):
    vault.remember("Viktoria is my sister.", "relationship", entities=["Viktoria"])
    vault.remember("I had dinner with friends in San Francisco.", "episode")
    old = vault.remember("My favourite food is sushi.", "preference").memory
    vault.supersede(old.id, "My favourite food is ramen.")

    hits = vault.search("who is viktoria")
    assert hits[0].memory.text == "Viktoria is my sister."
    assert [h.memory.text for h in vault.search("favourite food")] == [
        "My favourite food is ramen."
    ]
    assert len(vault.search("favourite food", include_closed=True)) == 2
    assert vault.search("   ") == []
    assert vault.search('"unbalanced') == []


def test_search_ignores_accents(vault):
    vault.remember("My favourite place is the Café de Flore.", "preference")
    assert vault.search("cafe")[0].memory.text == "My favourite place is the Café de Flore."


def test_profile_block_order_budget_and_exclusions(vault):
    vault.remember("Name: Ruben.", "profile")
    vault.remember("Prefers short answers.", "preference")
    vault.remember("Never send emails without asking.", "procedural")
    vault.remember("Went hiking last Sunday.", "episode")
    vault.remember("Has a chronic illness.", "profile", sensitivity="sensitive")
    vault.remember("Wife is called Lea.", "relationship", pinned=True)

    block = vault.profile_block()
    assert block.index("Pinned:") < block.index("About the user:") < block.index("Preferences:")
    assert "Went hiking" not in block
    assert "chronic" not in block
    assert block.count("Wife is called Lea.") == 1

    small = vault.profile_block(max_chars=40)
    assert len(small) <= 40
    assert small.startswith("Pinned:")


def test_scope_keeps_projects_apart(vault):
    vault.remember("Uses tabs.", "preference", scope="project:a")
    vault.remember("Uses spaces.", "preference", scope="project:b")
    vault.remember("Likes dark mode.", "preference")
    texts = {m.text for m in vault.list(scope="project:a")}
    assert texts == {"Uses tabs.", "Likes dark mode."}


def test_validation(vault):
    with pytest.raises(ValueError):
        vault.remember("", "profile")
    with pytest.raises(ValueError):
        vault.remember("x", "diary")
    with pytest.raises(ValueError):
        vault.remember("x", "profile", origin="robot")
    with pytest.raises(KeyError):
        vault.supersede("mem_missing", "y")


def test_pin_and_usage_counters(vault):
    m = vault.remember("Drinks coffee black.", "preference").memory
    assert vault.pin(m.id)
    vault.mark_used([m.id, m.id])
    got = vault.get(m.id)
    assert got.pinned and got.use_count == 2 and got.last_used_at


def test_reopen_keeps_data(tmp_path, clock):
    path = tmp_path / "vault.db"
    with MemoryVault(path, clock=clock) as v:
        v.remember("Born in 1990.", "profile")
        vault_id = v.vault_id
    with MemoryVault(path, clock=clock) as v:
        assert v.vault_id == vault_id
        assert v.list()[0].text == "Born in 1990."


def test_profile_block_prioritizes_user_preferences_and_reserves_budget(vault, clock):
    indexes = {r["name"] for r in vault._db.execute("PRAGMA index_list(memory)")}
    assert "memory_active_kind" in indexes

    # Even if an old inferred preference has a higher use_count, an explicit
    # user preference outranks it in the always-on profile block.
    inferred = vault.remember(
        "Likes formal email openings.", "preference", origin="inferred"
    ).memory
    vault.mark_used([inferred.id, inferred.id, inferred.id])
    clock.value = "2026-02-01T09:00:00+00:00"
    vault.remember("Prefers short replies without emojis.", "preference", origin="user")

    # Fill profile facts beyond half the budget; preferences must still fit.
    for i in range(10):
        vault.remember(
            f"Profile detail number {i} with extra biographical background text.",
            "profile",
            origin="inferred",
        )

    block = vault.profile_block(max_chars=400)
    assert "Preferences:" in block
    assert "Prefers short replies without emojis." in block
    if "Likes formal email openings." in block:
        assert block.index("Prefers short replies without emojis.") < block.index(
            "Likes formal email openings."
        )


def _tables_with(vault: MemoryVault, word: str) -> list[str]:
    tables = ("memory", "memory_fts", "entity", "audit", "meta")
    return [
        t
        for t in tables
        if any(word in str(tuple(r)) for r in vault._db.execute(f"SELECT * FROM {t}"))  # noqa: S608
    ]


def test_forget_erases_what_was_merged_into_it_and_every_same_sentence(vault, clock):
    texts = [f"The user sees Dr Quillfeather {day}" for day in ("weekly", "on Mondays")]
    group = [vault.remember(t, "relationship", origin="inferred").memory for t in texts]
    merged = "The user sees Dr Quillfeather every Monday"
    assert consolidate.apply(vault, [group], [{"ids": [m.id for m in group], "text": merged}])
    [current] = vault.list()
    vault.invalidate(vault.remember(merged, "profile").memory.id)

    saved = vault.forget_many([current.id])
    assert len(saved.memories) == 4

    assert vault.search("Quillfeather", include_closed=True) == []
    assert _tables_with(vault, "Quillfeather") == []
    assert vault.restore(saved) == 4, "the short undo brings all of it back"


def test_forget_scrubs_a_waiting_conversation_summary(vault):
    memory = vault.remember("The user sees Dr Quillfeather on Mondays", "relationship").memory
    episodes.enqueue(vault, "lead", 7, "They see Dr Quillfeather on Mondays. They bought a desk.")
    episodes.enqueue(vault, "lead", 9, "They see Dr Quillfeather on Mondays.")
    waiting = vault.get_meta(episodes.QUEUE_KEY)
    erased = vault.forget_many([memory.id])
    assert _tables_with(vault, "Quillfeather") == []
    assert "They bought a desk." in str(vault.get_meta(episodes.QUEUE_KEY))
    vault.restore(erased)
    assert vault.get_meta(episodes.QUEUE_KEY).count("Quillfeather") == waiting.count("Quillfeather")


def test_one_long_word_does_not_make_two_sentences_the_same(vault):
    memory = vault.remember(
        "The user is working on the presentation for Stuttgart", "project"
    ).memory
    waiting = "They booked a flight to Stuttgart. The presentation of the kitchen was nice."
    episodes.enqueue(vault, "lead", 7, waiting)
    vault.forget(memory.id)
    assert waiting in str(vault.get_meta(episodes.QUEUE_KEY))


def test_forget_takes_the_sentence_out_of_another_memorys_quote(vault):
    said = "My doctor is Quillfeather and I drive a Skoda"
    learned = {"origin": "inferred", "source": {"evidence": "My doctor is Quillfeather"}}
    doctor = vault.remember("The user's doctor is Quillfeather", **learned).memory
    car = vault.remember("The user drives a Skoda", source={"evidence": said, "via": "x"}).memory
    vault.invalidate(vault.remember("The user drives a Fiat").memory.id, reason=said)
    erased = vault.forget_many([doctor.id])
    assert vault.get(car.id).source == {"evidence": "[withheld]", "via": "x"}
    assert _tables_with(vault, "Quillfeather") == []
    vault.restore(erased)
    assert vault.get(car.id).source["evidence"] == said


def test_forgetting_a_task_leaves_an_open_reminder_with_the_same_words(vault, clock):
    tomorrow = datetime.fromisoformat(vault.now()) + timedelta(days=1)
    task = reminders.create_task(vault, "Call mum").memory
    reminder = reminders.create_reminder(vault, "Call mum", tomorrow).memory
    assert vault.forget(task.id) == 1
    reminders.mark_done(vault, reminder.id)
    again = reminders.create_reminder(vault, "Call mum", tomorrow + timedelta(days=1)).memory
    assert vault.forget(reminder.id) == 1
    assert [row["id"] for row in reminders.list_due(vault)] == [again.id]


def test_a_large_selection_is_forgotten_in_one_sweep(vault, monkeypatch):
    sweeps = []
    monkeypatch.setattr(vault, "_sweep_files", lambda: sweeps.append(1))
    ids = [vault.remember(f"Note {n} about subject {n * 7}").memory.id for n in range(30)]
    assert len(vault.forget_many(ids).memories) == 30
    assert len(sweeps) == 1


def test_forget_leaves_no_bytes_in_the_files(vault):
    memory = vault.remember("The user sees Dr Quillfeather", "relationship").memory
    vault.remember("The user lives in Berlin", "profile")
    vault.forget(memory.id)
    files = [vault.path, Path(f"{vault.path}-wal")]
    left = [f.name for f in files if f.exists() and b"quillfeather" in f.read_bytes().lower()]
    assert left == []
    assert vault._db.execute("PRAGMA secure_delete").fetchone()[0] == 1


def test_a_forgotten_sentence_stays_forgotten_under_every_kind(vault):
    text = "The user prefers tea over coffee"
    vault.forget(vault.remember(text, "preference").memory.id)
    assert vault.remember(text, "profile", origin="inferred").action == "blocked"
    assert vault.remember(text, "profile", asked=False).action == "blocked"
    other = vault.remember("The user drinks water", "profile").memory
    assert vault.supersede(other.id, text, origin="inferred").action == "blocked"
    # Saving it again is the user's choice, and it lifts every tombstone of it.
    assert vault.remember(text, "profile").action == "added"
    assert vault.tombstones() == []


@pytest.mark.parametrize("read", ["saying", "get", "list", "search", "history", "get_meta"])
def test_a_read_waits_for_the_lock_that_closing_takes(vault, read):
    """The learning loop reads in threads of its own. A file that is closed meanwhile takes the
    whole process down."""
    args = {"saying": ["I like tea"], "search": ["tea"], "list": []}.get(read, ["an id"])
    with ThreadPoolExecutor(1) as pool:
        with vault.exclusive():
            reading = pool.submit(getattr(vault, read), *args)
            with pytest.raises(TimeoutError):
                reading.result(timeout=0.2)
        assert not reading.result(timeout=5)


def test_a_header_line_is_refused_before_its_line_breaks_go(vault):
    header = "Header for my home server:\nAuthorization: dXNlcjpwYXNzd29yZA12"
    assert contains_secret(header)
    assert vault.remember(header).action == "refused"
    old = vault.remember("The user runs a home server.").memory
    assert vault.supersede(old.id, header).action == "refused"
    assert foreign_import.save(vault, [{"text": header}])["refused"] == 1
