"""Voice profiles: encrypted at rest, key outside SQL, erasure that sticks."""

from __future__ import annotations

import base64
import logging
import shutil
import sqlite3
import struct
from pathlib import Path

import pytest

from dodaios.speech.voice_profiles import (
    DIMENSIONS,
    ProfileConflict,
    VoiceProfileStore,
)
from tests.fakes.fake_secret_store import FakeSecretStore

MODEL = "wespeaker-en-voxceleb-resnet34-lm"
VECTOR = tuple((i % 17) / 64 + 0.125 for i in range(DIMENSIONS))


@pytest.fixture
def secrets() -> FakeSecretStore:
    return FakeSecretStore()


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "voice.sqlite3"


@pytest.fixture
def store(db: Path, secrets: FakeSecretStore) -> VoiceProfileStore:
    return VoiceProfileStore(db, secrets)


def enroll(store: VoiceProfileStore, subject: str = "owner", scope: str = "home") -> str:
    return store.enroll(
        scope=scope,
        subject_ref=subject,
        model_version=MODEL,
        consent_version="v1",
        vector=VECTOR,
    )


def _rows(db: Path, sql: str) -> list[tuple]:
    with sqlite3.connect(db) as conn:
        return conn.execute(sql).fetchall()


def test_an_enrolled_profile_reads_back_its_vector(store: VoiceProfileStore) -> None:
    profile_id = enroll(store)

    (template,) = store.templates("home", MODEL)

    assert template.profile_id == profile_id
    assert template.subject_ref == "owner"
    assert template.vector == VECTOR


def test_the_vector_is_only_ciphertext_and_the_key_is_not_in_sql(
    store: VoiceProfileStore, secrets: FakeSecretStore, db: Path
) -> None:
    enroll(store)
    (key_b64,) = secrets.values.values()
    raw = db.read_bytes()

    assert base64.b64decode(key_b64) not in raw
    assert key_b64.encode() not in raw
    assert struct.pack("<4f", *VECTOR[:4]) not in raw
    ((algorithm, dims, nonce_len),) = _rows(
        db, "SELECT algorithm, dimensions, length(nonce) FROM voice_template"
    )
    assert (algorithm, dims, nonce_len) == ("AES-256-GCM", DIMENSIONS, 12)


def test_a_refused_key_write_leaves_no_profile(db: Path) -> None:
    store = VoiceProfileStore(db, FakeSecretStore(refuse=True))

    with pytest.raises(RuntimeError):
        enroll(store)

    assert _rows(db, "SELECT count(*) FROM voice_profile") == [(0,)]


@pytest.mark.parametrize(
    "vector",
    [VECTOR[:-1], (*VECTOR[:-1], float("nan")), (0.0,) * DIMENSIONS],
    ids=["short", "nan", "zero"],
)
def test_an_unusable_vector_is_refused_before_anything_is_stored(
    store: VoiceProfileStore, secrets: FakeSecretStore, db: Path, vector: tuple[float, ...]
) -> None:
    with pytest.raises(ValueError):
        store.enroll(
            scope="home", subject_ref="owner", model_version=MODEL,
            consent_version="v1", vector=vector,
        )

    assert secrets.values == {}
    assert _rows(db, "SELECT count(*) FROM voice_profile") == [(0,)]


@pytest.mark.parametrize("subject", ["", "x" * 65])
def test_a_subject_outside_its_bounds_is_refused(
    store: VoiceProfileStore, secrets: FakeSecretStore, subject: str
) -> None:
    with pytest.raises(ValueError):
        enroll(store, subject)

    assert secrets.values == {}


def test_one_active_profile_per_speaker_and_model(
    store: VoiceProfileStore, secrets: FakeSecretStore
) -> None:
    enroll(store)

    with pytest.raises(ProfileConflict):
        enroll(store)

    assert len(secrets.values) == 1
    assert len(store.templates("home", MODEL)) == 1


def test_revoking_erases_template_and_key_and_leaves_a_tombstone(
    store: VoiceProfileStore, secrets: FakeSecretStore, db: Path
) -> None:
    profile_id = enroll(store)
    seen: list[list[str]] = []
    store.on_revoke(lambda pid: seen.append([t.profile_id for t in store.templates("home", MODEL)]))

    assert store.revoke("home", profile_id) is True

    assert seen == [[]]
    assert store.templates("home", MODEL) == []
    assert secrets.values == {}
    assert _rows(db, "SELECT count(*) FROM voice_template") == [(0,)]
    assert _rows(db, "SELECT state FROM voice_profile") == [("REVOKED",)]
    assert store.tombstones("home") == {profile_id}


def test_revoking_again_is_a_harmless_replay(store: VoiceProfileStore) -> None:
    profile_id = enroll(store)
    store.revoke("home", profile_id)
    calls: list[str] = []
    store.on_revoke(calls.append)

    assert store.revoke("home", profile_id) is False
    assert store.tombstones("home") == {profile_id}
    assert calls == []


def test_revoking_one_speaker_keeps_the_others(store: VoiceProfileStore) -> None:
    owner = enroll(store, "owner")
    member = enroll(store, "member-1")

    store.revoke("home", member)

    assert [t.profile_id for t in store.templates("home", MODEL)] == [owner]


def test_reenrolling_after_revocation_gets_a_new_profile(store: VoiceProfileStore) -> None:
    first = enroll(store)
    store.revoke("home", first)

    second = enroll(store)

    assert second != first
    assert [t.profile_id for t in store.templates("home", MODEL)] == [second]


def test_another_scope_can_neither_read_nor_revoke(store: VoiceProfileStore) -> None:
    profile_id = enroll(store)

    assert store.templates("elsewhere", MODEL) == []
    assert store.revoke("elsewhere", profile_id) is False
    assert len(store.templates("home", MODEL)) == 1


def test_a_restored_old_database_cannot_bring_a_profile_back(
    store: VoiceProfileStore, secrets: FakeSecretStore, db: Path, tmp_path: Path
) -> None:
    profile_id = enroll(store)
    backup = tmp_path / "backup.sqlite3"
    shutil.copyfile(db, backup)
    store.revoke("home", profile_id)

    shutil.copyfile(backup, db)
    restored = VoiceProfileStore(db, secrets)

    assert restored.templates("home", MODEL) == []
    assert restored.tombstones("home") == {profile_id}
    assert _rows(db, "SELECT state FROM voice_profile") == [("REVOKED",)]


def test_tombstones_from_outside_are_applied(
    store: VoiceProfileStore, secrets: FakeSecretStore
) -> None:
    profile_id = enroll(store)
    keep = enroll(store, "member-1")

    assert store.reconcile("home", {profile_id, "unknown"}) == 1

    assert [t.profile_id for t in store.templates("home", MODEL)] == [keep]
    assert len(secrets.values) == 1
    assert store.tombstones("home") >= {profile_id}


@pytest.mark.parametrize(
    "tamper",
    [
        "UPDATE voice_profile SET model_version = 'other'",
        "UPDATE voice_profile SET subject_ref = 'someone-else'",
        "UPDATE voice_template SET ciphertext = zeroblob(length(ciphertext))",
    ],
    ids=["model", "subject", "ciphertext"],
)
def test_a_tampered_row_is_never_used(
    store: VoiceProfileStore, db: Path, tamper: str
) -> None:
    enroll(store)
    with sqlite3.connect(db) as conn:
        conn.execute(tamper)

    assert store.templates("home", MODEL) == []
    assert store.templates("home", "other") == []


def test_logs_carry_no_vector_or_key(
    store: VoiceProfileStore, secrets: FakeSecretStore, db: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    profile_id = enroll(store)
    keys = list(secrets.values.values())
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE voice_template SET ciphertext = zeroblob(length(ciphertext))")
    store.templates("home", MODEL)
    store.revoke("home", profile_id)

    text = caplog.text
    assert profile_id in text
    for value in VECTOR[:8]:
        assert repr(value) not in text
    assert keys and not any(key in text for key in keys)
