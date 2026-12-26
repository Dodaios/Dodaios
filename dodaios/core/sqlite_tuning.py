"""Shared SQLite connection tuning pragmas for low-latency desktop storage.

Applies WAL journaling, relaxed synchronous commits, bounded page cache,
in-memory temp tables, and memory-mapped reads safely across local file,
read-only, and in-memory SQLite databases.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from typing import Any

from dodaios.core.env_prefix import accepted_names

log = logging.getLogger(__name__)

# Desktop-friendly defaults: 8 MiB negative cache_size (in KiB) and 32 MiB mmap
# cap per tuned connection. Keeps hot B-tree index pages warm while bounding RSS
# across 15+ concurrently open SQLite databases.
DEFAULT_BUSY_TIMEOUT_MS = 5000
DEFAULT_CACHE_SIZE_KIB = -8000
DEFAULT_MMAP_SIZE_BYTES = 33_554_432

ENV_CACHE_SIZE_KIB = "DODAIOS_SQLITE_CACHE_KIB"
ENV_MMAP_SIZE_BYTES = "DODAIOS_SQLITE_MMAP_BYTES"
_CACHE_ENV_NAMES = accepted_names("JARVIS_SQLITE_CACHE_KIB")
_MMAP_ENV_NAMES = accepted_names("JARVIS_SQLITE_MMAP_BYTES")


def _resolve_int_setting(
    explicit: int | None,
    env_names: tuple[str, ...],
    default: int,
    *,
    min_value: int | None = None,
) -> int:
    """Resolve an integer tuning pragma: explicit kwarg > env override > default."""
    if explicit is not None:
        value = int(explicit)
        return max(min_value, value) if min_value is not None else value
    for env_name in env_names:
        raw = os.environ.get(env_name, "").strip()
        if not raw:
            continue
        try:
            parsed = int(raw)
        except ValueError:
            log.debug("sqlite_tuning: ignoring non-integer %s=%r", env_name, raw)
            continue
        if min_value is not None and parsed < min_value:
            log.debug(
                "sqlite_tuning: ignoring out-of-range %s=%d (min %d)",
                env_name,
                parsed,
                min_value,
            )
            continue
        return parsed
    return default


def _is_memory_connection(conn: sqlite3.Connection) -> bool:
    """Return True when *conn* is an in-memory SQLite database."""
    try:
        rows = conn.execute("PRAGMA database_list").fetchall()
    except sqlite3.Error as exc:
        log.debug("sqlite_tuning: failed to inspect database_list: %s", exc)
        return False
    for row in rows:
        if len(row) >= 3 and row[1] == "main":
            filename = str(row[2] or "")
            return filename == "" or filename == ":memory:"
    return False


def _pragmas(
    *,
    readonly: bool,
    wal: bool,
    is_memory: bool,
    cache_size_kib: int | None = None,
    mmap_size_bytes: int | None = None,
) -> tuple[str, ...]:
    """Build the ordered tuple of tuning PRAGMA statements."""
    resolved_cache_kib = _resolve_int_setting(
        cache_size_kib, _CACHE_ENV_NAMES, DEFAULT_CACHE_SIZE_KIB
    )
    stmts: list[str] = [f"PRAGMA busy_timeout={DEFAULT_BUSY_TIMEOUT_MS}"]
    if not readonly and not is_memory:
        if wal:
            stmts.append("PRAGMA journal_mode=WAL")
        stmts.append("PRAGMA synchronous=NORMAL")
    stmts.append(f"PRAGMA cache_size={resolved_cache_kib}")
    stmts.append("PRAGMA temp_store=MEMORY")
    if not is_memory:
        resolved_mmap_bytes = _resolve_int_setting(
            mmap_size_bytes,
            _MMAP_ENV_NAMES,
            DEFAULT_MMAP_SIZE_BYTES,
            min_value=0,
        )
        stmts.append(f"PRAGMA mmap_size={resolved_mmap_bytes}")
    return tuple(stmts)


def tune_connection(
    conn: sqlite3.Connection,
    *,
    readonly: bool = False,
    wal: bool = True,
    foreign_keys: bool | None = None,
    cache_size_kib: int | None = None,
    mmap_size_bytes: int | None = None,
) -> sqlite3.Connection:
    """Apply performance pragmas to a synchronous :class:`sqlite3.Connection`.

    Safe for ``:memory:`` and read-only connections; unsupported pragmas
    (such as ``mmap_size`` on restricted filesystems) are logged at debug level
    and skipped without aborting connection startup.
    """
    is_memory = _is_memory_connection(conn)
    for stmt in _pragmas(
        readonly=readonly,
        wal=wal,
        is_memory=is_memory,
        cache_size_kib=cache_size_kib,
        mmap_size_bytes=mmap_size_bytes,
    ):
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError as exc:
            log.debug("sqlite_tuning: skipped %s (%s)", stmt, exc)
    if foreign_keys is not None:
        fk_stmt = f"PRAGMA foreign_keys={'ON' if foreign_keys else 'OFF'}"
        try:
            conn.execute(fk_stmt)
        except sqlite3.OperationalError as exc:
            log.debug("sqlite_tuning: skipped %s (%s)", fk_stmt, exc)
    return conn


async def tune_async_connection(
    conn: Any,
    *,
    readonly: bool = False,
    wal: bool = True,
    foreign_keys: bool | None = None,
    cache_size_kib: int | None = None,
    mmap_size_bytes: int | None = None,
) -> Any:
    """Apply performance pragmas to an ``aiosqlite.Connection``."""
    is_memory = False
    try:
        async with conn.execute("PRAGMA database_list") as cur:
            rows = await cur.fetchall()
        for row in rows:
            if len(row) >= 3 and row[1] == "main":
                filename = str(row[2] or "")
                is_memory = filename == "" or filename == ":memory:"
                break
    except sqlite3.Error as exc:
        log.debug("sqlite_tuning: failed to inspect async database_list: %s", exc)

    for stmt in _pragmas(
        readonly=readonly,
        wal=wal,
        is_memory=is_memory,
        cache_size_kib=cache_size_kib,
        mmap_size_bytes=mmap_size_bytes,
    ):
        try:
            await conn.execute(stmt)
        except sqlite3.OperationalError as exc:
            log.debug("sqlite_tuning: skipped async %s (%s)", stmt, exc)
    if foreign_keys is not None:
        fk_stmt = f"PRAGMA foreign_keys={'ON' if foreign_keys else 'OFF'}"
        try:
            await conn.execute(fk_stmt)
        except sqlite3.OperationalError as exc:
            log.debug("sqlite_tuning: skipped async %s (%s)", fk_stmt, exc)
    return conn


__all__ = [
    "DEFAULT_BUSY_TIMEOUT_MS",
    "DEFAULT_CACHE_SIZE_KIB",
    "DEFAULT_MMAP_SIZE_BYTES",
    "ENV_CACHE_SIZE_KIB",
    "ENV_MMAP_SIZE_BYTES",
    "tune_async_connection",
    "tune_connection",
]
