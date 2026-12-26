"""Unit tests for shared SQLite desktop memory/latency tuning pragmas."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import aiosqlite
import pytest

from dodaios.core import sqlite_tuning
from dodaios.core.sqlite_tuning import (
    DEFAULT_BUSY_TIMEOUT_MS,
    DEFAULT_CACHE_SIZE_KIB,
    DEFAULT_MMAP_SIZE_BYTES,
    ENV_CACHE_SIZE_KIB,
    ENV_MMAP_SIZE_BYTES,
    tune_async_connection,
    tune_connection,
)


@pytest.fixture(autouse=True)
def _clear_sqlite_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        ENV_CACHE_SIZE_KIB,
        ENV_MMAP_SIZE_BYTES,
        "JARVIS_SQLITE_CACHE_KIB",
        "JARVIS_SQLITE_MMAP_BYTES",
    ):
        monkeypatch.delenv(name, raising=False)


def _pragma_value(conn: sqlite3.Connection, pragma: str) -> object:
    row = conn.execute(f"PRAGMA {pragma}").fetchone()
    assert row is not None
    return row[0]


def test_desktop_friendly_defaults() -> None:
    """Defaults bound cache and mmap memory across 15+ concurrently open DBs."""
    assert DEFAULT_BUSY_TIMEOUT_MS == 5000
    assert DEFAULT_CACHE_SIZE_KIB == -8000
    assert DEFAULT_MMAP_SIZE_BYTES == 33_554_432


def test_tune_connection_applies_desktop_pragmas_on_file_db(tmp_path: Path) -> None:
    db_path = tmp_path / "sample.db"
    conn = sqlite3.connect(db_path)
    try:
        returned = tune_connection(conn)
        assert returned is conn
        assert str(_pragma_value(conn, "journal_mode")).lower() == "wal"
        assert _pragma_value(conn, "synchronous") == 1  # NORMAL
        assert _pragma_value(conn, "cache_size") == -8000
        assert _pragma_value(conn, "temp_store") == 2  # MEMORY
        assert _pragma_value(conn, "mmap_size") == 33_554_432
        assert _pragma_value(conn, "busy_timeout") == 5000
    finally:
        conn.close()


def test_tune_connection_respects_wal_false_and_foreign_keys(tmp_path: Path) -> None:
    db_path = tmp_path / "no_wal.db"
    conn = sqlite3.connect(db_path)
    try:
        tune_connection(conn, wal=False, foreign_keys=True)
        assert str(_pragma_value(conn, "journal_mode")).lower() != "wal"
        assert _pragma_value(conn, "foreign_keys") == 1

        tune_connection(conn, wal=False, foreign_keys=False)
        assert _pragma_value(conn, "foreign_keys") == 0
    finally:
        conn.close()


def test_tune_connection_memory_db_skips_wal_and_mmap() -> None:
    conn = sqlite3.connect(":memory:")
    try:
        tune_connection(conn, foreign_keys=True)
        assert str(_pragma_value(conn, "journal_mode")).lower() == "memory"
        assert _pragma_value(conn, "cache_size") == -8000
        assert _pragma_value(conn, "temp_store") == 2
        assert _pragma_value(conn, "busy_timeout") == 5000
        assert _pragma_value(conn, "foreign_keys") == 1
    finally:
        conn.close()


def test_tune_connection_readonly_uri_db(tmp_path: Path) -> None:
    db_path = tmp_path / "ro.db"
    init_conn = sqlite3.connect(db_path)
    init_conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY)")
    init_conn.commit()
    init_conn.close()

    conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
    try:
        tune_connection(conn, readonly=True)
        assert _pragma_value(conn, "cache_size") == -8000
        assert _pragma_value(conn, "temp_store") == 2
        assert _pragma_value(conn, "mmap_size") == 33_554_432
        assert _pragma_value(conn, "busy_timeout") == 5000
    finally:
        conn.close()


def test_env_overrides_and_explicit_kwargs_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "override.db"
    monkeypatch.setenv(ENV_CACHE_SIZE_KIB, "-16000")
    monkeypatch.setenv(ENV_MMAP_SIZE_BYTES, "67108864")

    conn = sqlite3.connect(db_path)
    try:
        tune_connection(conn)
        assert _pragma_value(conn, "cache_size") == -16000
        assert _pragma_value(conn, "mmap_size") == 67_108_864

        # Explicit kwargs win over env vars, including mmap_size_bytes=0.
        tune_connection(conn, cache_size_kib=-4000, mmap_size_bytes=0)
        assert _pragma_value(conn, "cache_size") == -4000
        assert _pragma_value(conn, "mmap_size") == 0
    finally:
        conn.close()


def test_adopted_jarvis_env_override_and_dodaios_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pre-launch DODAIOS_* vars adopted to JARVIS_* still reach sqlite_tuning."""
    db_path = tmp_path / "adopted.db"
    monkeypatch.setenv("JARVIS_SQLITE_CACHE_KIB", "-12000")
    monkeypatch.setenv("JARVIS_SQLITE_MMAP_BYTES", "16777216")

    conn = sqlite3.connect(db_path)
    try:
        tune_connection(conn)
        assert _pragma_value(conn, "cache_size") == -12000
        assert _pragma_value(conn, "mmap_size") == 16_777_216

        # DODAIOS_* wins if both spellings are present at runtime.
        monkeypatch.setenv(ENV_CACHE_SIZE_KIB, "-20000")
        monkeypatch.setenv(ENV_MMAP_SIZE_BYTES, "0")
        tune_connection(conn)
        assert _pragma_value(conn, "cache_size") == -20000
        assert _pragma_value(conn, "mmap_size") == 0
    finally:
        conn.close()


def test_invalid_env_overrides_fall_back_to_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_CACHE_SIZE_KIB, "not-an-int")
    monkeypatch.setenv(ENV_MMAP_SIZE_BYTES, "-12345")

    db_path = tmp_path / "invalid_env.db"
    conn = sqlite3.connect(db_path)
    try:
        tune_connection(conn)
        assert _pragma_value(conn, "cache_size") == DEFAULT_CACHE_SIZE_KIB
        assert _pragma_value(conn, "mmap_size") == DEFAULT_MMAP_SIZE_BYTES
    finally:
        conn.close()


def test_pragmas_helper_order_and_memory_exclusion() -> None:
    file_stmts = sqlite_tuning._pragmas(readonly=False, wal=True, is_memory=False)
    assert file_stmts == (
        "PRAGMA busy_timeout=5000",
        "PRAGMA journal_mode=WAL",
        "PRAGMA synchronous=NORMAL",
        "PRAGMA cache_size=-8000",
        "PRAGMA temp_store=MEMORY",
        "PRAGMA mmap_size=33554432",
    )

    mem_stmts = sqlite_tuning._pragmas(readonly=False, wal=True, is_memory=True)
    assert mem_stmts == (
        "PRAGMA busy_timeout=5000",
        "PRAGMA cache_size=-8000",
        "PRAGMA temp_store=MEMORY",
    )


@pytest.mark.asyncio
async def test_tune_async_connection_applies_defaults_and_overrides(tmp_path: Path) -> None:
    db_path = tmp_path / "async.db"
    async with aiosqlite.connect(db_path) as conn:
        returned = await tune_async_connection(conn, foreign_keys=True)
        assert returned is conn

        async with conn.execute("PRAGMA journal_mode") as cur:
            row = await cur.fetchone()
            assert row is not None and str(row[0]).lower() == "wal"
        async with conn.execute("PRAGMA cache_size") as cur:
            row = await cur.fetchone()
            assert row is not None and row[0] == -8000
        async with conn.execute("PRAGMA mmap_size") as cur:
            row = await cur.fetchone()
            assert row is not None and row[0] == 33_554_432
        async with conn.execute("PRAGMA foreign_keys") as cur:
            row = await cur.fetchone()
            assert row is not None and row[0] == 1

        await tune_async_connection(conn, cache_size_kib=-2000, mmap_size_bytes=8_388_608)
        async with conn.execute("PRAGMA cache_size") as cur:
            row = await cur.fetchone()
            assert row is not None and row[0] == -2000
        async with conn.execute("PRAGMA mmap_size") as cur:
            row = await cur.fetchone()
            assert row is not None and row[0] == 8_388_608
