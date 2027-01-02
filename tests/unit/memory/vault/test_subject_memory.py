"""Per-speaker memory in the vault store (BL-010 T06, ADR 0006).

A NULL subject is the owner, which is every existing row. A member's rows are
reachable only by asking for that member; every older caller asks for the
owner by default, so a member's row cannot leak to it.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from dodaios.memory.vault import MemoryVault
from dodaios.memory.vault.models import NO_PERSONAL, OWNER, Memory, Subject

MEMBER = Subject.member("subj_a1b2c3d4")
OTHER = Subject.member("subj_ffffffff")


@pytest.fixture
def vault(tmp_path):
    v = MemoryVault(tmp_path / "vault.db")
    yield v
    v.close()


def _texts(memories) -> list[str]:
    return sorted(m.text for m in memories)


def test_default_write_is_the_owner_and_default_reads_see_only_the_owner(vault):
    vault.remember("Gabriel lives in Curitiba", "profile")
    vault.remember("Ana likes oat milk", "preference", subject=MEMBER)

    assert _texts(vault.list()) == ["Gabriel lives in Curitiba"]
    assert _texts(vault.list(subject=OWNER)) == ["Gabriel lives in Curitiba"]
    assert [m.subject_ref for m in vault.list()] == [None]


def test_a_member_reads_only_their_own_rows(vault):
    vault.remember("Gabriel lives in Curitiba", "profile")
    vault.remember("Ana likes oat milk", "preference", subject=MEMBER)
    vault.remember("Bia likes tea", "preference", subject=OTHER)

    assert _texts(vault.list(subject=MEMBER)) == ["Ana likes oat milk"]
    assert _texts(vault.list(subject=OTHER)) == ["Bia likes tea"]


def test_unknown_speaker_reads_and_writes_no_personal_memory(vault):
    vault.remember("Gabriel lives in Curitiba", "profile")

    assert vault.list(subject=NO_PERSONAL) == []
    assert vault.search("Curitiba", subject=NO_PERSONAL) == []
    assert vault.profile_selection(subject=NO_PERSONAL) == []
    refused = vault.remember("Someone likes jazz", "preference", subject=NO_PERSONAL)
    assert refused.action == "refused"
    assert _texts(vault.list()) == ["Gabriel lives in Curitiba"]


def test_search_is_partitioned_by_subject_for_words_and_identifiers(vault):
    vault.remember("The router password hint is ticket ABC-1234", "reference")
    vault.remember("Ana keeps ticket ABC-1234 in a drawer", "reference", subject=MEMBER)

    owner_hits = [h.memory.text for h in vault.search("ticket ABC-1234")]
    member_hits = [h.memory.text for h in vault.search("ticket ABC-1234", subject=MEMBER)]
    assert owner_hits == ["The router password hint is ticket ABC-1234"]
    assert member_hits == ["Ana keeps ticket ABC-1234 in a drawer"]
    assert vault.search("drawer") == []


def test_profile_selection_is_partitioned_by_subject(vault):
    vault.remember("Gabriel lives in Curitiba", "profile")
    vault.remember("Ana lives in Recife", "profile", subject=MEMBER)

    owner = [m.text for _, ms in vault.profile_selection() for m in ms]
    member = [m.text for _, ms in vault.profile_selection(subject=MEMBER) for m in ms]
    assert owner == ["Gabriel lives in Curitiba"]
    assert member == ["Ana lives in Recife"]
    assert "Ana" in vault.profile_block(subject=MEMBER)
    assert "Ana" not in vault.profile_block()


def test_entity_upcoming_and_expiring_reads_are_partitioned(vault):
    soon = (datetime.now(UTC) + timedelta(hours=5)).isoformat(timespec="seconds")
    vault.remember("Gabriel visits Lisbon", "project", entities=["Lisbon"], due_at="2026-01-05")
    vault.remember(
        "Ana visits Lisbon",
        "project",
        entities=["Lisbon"],
        due_at="2026-01-05",
        subject=MEMBER,
    )
    vault.remember("Ana has a temp note", "ephemeral", valid_to=soon, subject=MEMBER)

    assert _texts(vault.about("Lisbon")) == ["Gabriel visits Lisbon"]
    assert _texts(vault.about("Lisbon", subject=MEMBER)) == ["Ana visits Lisbon"]
    assert _texts(vault.upcoming(days=30)) == ["Gabriel visits Lisbon"]
    assert _texts(vault.upcoming(days=30, subject=MEMBER)) == ["Ana visits Lisbon"]
    assert vault.list_expiring(within_hours=48) == []
    assert _texts(vault.list_expiring(within_hours=48, subject=MEMBER)) == ["Ana has a temp note"]


def test_the_same_sentence_is_kept_per_subject_not_merged(vault):
    owner = vault.remember("Prefers short answers", "preference")
    member = vault.remember("Prefers short answers", "preference", subject=MEMBER)
    again = vault.remember("Prefers short answers", "preference", subject=MEMBER)

    assert owner.action == "added" and member.action == "added"
    assert owner.memory.id != member.memory.id
    assert again.action == "existing" and again.memory.id == member.memory.id
    assert member.memory.subject_ref == MEMBER.ref


def test_the_same_sentence_in_another_scope_is_not_found_across_subjects(vault):
    vault.remember("Works night shifts", "profile", scope="work")
    member = vault.remember("Works night shifts", "profile", subject=MEMBER)
    assert member.action == "added"


def test_a_new_version_keeps_the_subject_of_the_row_it_replaces(vault):
    first = vault.remember("Ana lives in Recife", "profile", subject=MEMBER)
    second = vault.supersede(first.memory.id, "Ana lives in Olinda")

    assert second.memory.subject_ref == MEMBER.ref
    assert _texts(vault.list(subject=MEMBER)) == ["Ana lives in Olinda"]
    assert vault.list() == []


def test_a_subject_reference_must_be_a_short_nonempty_token():
    with pytest.raises(ValueError):
        Subject.member("")
    with pytest.raises(ValueError):
        Subject.member("x" * 65)
    assert Subject.member("x" * 64).ref == "x" * 64


def test_subject_round_trips_through_the_memory_dict():
    memory = Memory(
        id="m1",
        content_hash="h",
        kind="profile",
        text="t",
        recorded_at="2026-01-01T00:00:00+00:00",
        origin="user",
        subject_ref=MEMBER.ref,
    )
    assert Memory.from_dict(memory.to_dict()).subject_ref == MEMBER.ref
    assert Memory.from_dict({**memory.to_dict(), "subject_ref": None}).subject_ref is None


def test_an_older_vault_file_is_upgraded_in_place_and_replay_is_harmless(tmp_path):
    path = tmp_path / "vault.db"
    with MemoryVault(path) as v:
        v.remember("Gabriel lives in Curitiba", "profile")
    raw = sqlite3.connect(path)
    raw.execute("DROP INDEX IF EXISTS memory_by_subject")
    raw.execute("ALTER TABLE memory DROP COLUMN subject_ref")
    raw.commit()
    raw.close()

    with MemoryVault(path) as v:
        assert _texts(v.list()) == ["Gabriel lives in Curitiba"]
        assert v.list()[0].subject_ref is None
        v.remember("Ana likes tea", "preference", subject=MEMBER)
    with MemoryVault(path) as again:
        assert _texts(again.list(subject=MEMBER)) == ["Ana likes tea"]


def test_the_database_rejects_a_bad_subject_reference_even_when_bypassed(vault):
    vault.remember("Ana likes tea", "preference", subject=MEMBER)
    with pytest.raises(sqlite3.IntegrityError):
        vault._db.execute("UPDATE memory SET subject_ref = ''")


def test_everyone_reads_every_row_but_never_writes(vault):
    from dodaios.memory.vault.models import EVERYONE

    vault.remember("Gabriel lives in Curitiba", "profile")
    vault.remember("Ana likes oat milk", "preference", subject=MEMBER)

    assert _texts(vault.list(subject=EVERYONE)) == [
        "Ana likes oat milk",
        "Gabriel lives in Curitiba",
    ]
    assert vault.remember("x is y", "profile", subject=EVERYONE).action == "refused"


def test_a_backup_keeps_a_members_rows_and_restores_them_to_the_same_subject(tmp_path):
    from dodaios.memory.vault.portable import export_zip_bytes, import_bundle

    with MemoryVault(tmp_path / "a.db") as src:
        src.remember("Prefers short answers", "preference")
        src.remember("Prefers short answers", "preference", subject=MEMBER)
        bundle = export_zip_bytes(src)
    with MemoryVault(tmp_path / "b.db") as dst:
        import_bundle(dst, bundle)
        assert _texts(dst.list()) == ["Prefers short answers"]
        assert _texts(dst.list(subject=MEMBER)) == ["Prefers short answers"]
        assert dst.list()[0].id != dst.list(subject=MEMBER)[0].id


def test_the_readable_export_is_only_the_owners(tmp_path):
    import io
    import zipfile

    from dodaios.memory.vault.portable import everything_zip_bytes

    with MemoryVault(tmp_path / "a.db") as src:
        src.remember("Gabriel lives in Curitiba", "profile")
        src.remember("Ana lives in Recife", "profile", subject=MEMBER)
        archive = zipfile.ZipFile(io.BytesIO(everything_zip_bytes(src)))
        text = " ".join(
            archive.read(n).decode("utf-8", "replace")
            for n in archive.namelist()
            if n.startswith("readable/") or n == "memories.json"
        )
    assert "Curitiba" in text
    assert "Recife" not in text


def test_the_shared_export_reader_leaves_out_a_members_rows(tmp_path):
    from dodaios.memory.vault.shared_export import ReadOnlyVault

    path = tmp_path / "vault.db"
    with MemoryVault(path) as v:
        v.remember("Gabriel lives in Curitiba", "profile")
        v.remember("Ana lives in Recife", "profile", subject=MEMBER)
    with ReadOnlyVault(path) as ro:
        assert [m.text for m in ro.list()] == ["Gabriel lives in Curitiba"]


# -- the turn's subject (T06 part 2) -------------------------------------------


def test_without_a_turn_everything_is_the_owner(vault):
    from dodaios.memory.vault.models import turn_subject

    assert turn_subject() == OWNER
    vault.remember("Gabriel lives in Curitiba", "profile")
    assert _texts(vault.list()) == ["Gabriel lives in Curitiba"]


def test_a_member_turn_reads_and_writes_as_that_member_without_naming_it(vault):
    from dodaios.memory.vault.models import for_turn

    vault.remember("Gabriel lives in Curitiba", "profile")
    with for_turn(MEMBER):
        vault.remember("Ana lives in Recife", "profile")
        assert _texts(vault.list()) == ["Ana lives in Recife"]
        assert [h.memory.text for h in vault.search("Recife")] == ["Ana lives in Recife"]
        assert vault.search("Curitiba") == []
        assert "Ana" in vault.profile_block() and "Gabriel" not in vault.profile_block()
    assert _texts(vault.list()) == ["Gabriel lives in Curitiba"]
    assert _texts(vault.list(subject=MEMBER)) == ["Ana lives in Recife"]


def test_an_unknown_speaker_turn_reads_nothing_and_stores_nothing(vault):
    from dodaios.memory.vault.models import for_turn

    vault.remember("Gabriel lives in Curitiba", "profile")
    with for_turn(NO_PERSONAL):
        assert vault.list() == []
        assert vault.search("Curitiba") == []
        assert vault.remember("Someone likes jazz", "preference").action == "refused"
    assert _texts(vault.list()) == ["Gabriel lives in Curitiba"]


def test_an_explicit_subject_beats_the_turn(vault):
    from dodaios.memory.vault.models import for_turn

    vault.remember("Gabriel lives in Curitiba", "profile")
    with for_turn(MEMBER):
        assert _texts(vault.list(subject=OWNER)) == ["Gabriel lives in Curitiba"]


def test_the_turn_is_restored_after_an_error_and_cannot_be_everyone(vault):
    from dodaios.memory.vault.models import EVERYONE, for_turn, turn_subject

    with pytest.raises(RuntimeError), for_turn(MEMBER):
        raise RuntimeError("boom")
    assert turn_subject() == OWNER
    with pytest.raises(ValueError), for_turn(EVERYONE):
        pass
    assert turn_subject() == OWNER


def test_tasks_and_to_thread_inherit_the_turn_but_a_bare_thread_does_not(vault):
    import asyncio
    import threading

    from dodaios.memory.vault.models import for_turn, turn_subject

    seen: dict[str, Subject] = {}

    async def run() -> None:
        with for_turn(MEMBER):

            async def child() -> None:
                seen["task"] = turn_subject()

            await asyncio.create_task(child())
            seen["to_thread"] = await asyncio.to_thread(turn_subject)
            bare = threading.Thread(target=lambda: seen.__setitem__("thread", turn_subject()))
            bare.start()
            bare.join()

    asyncio.run(run())
    assert seen == {"task": MEMBER, "to_thread": MEMBER, "thread": OWNER}
