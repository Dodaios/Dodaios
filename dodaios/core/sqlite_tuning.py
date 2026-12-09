"""Shared SQLite connection tuning pragmas for low-latency desktop storage.

Applies WAL journaling, relaxed synchronous commits, bounded page cache,
in-memory temp tables, and memory-mapped reads safely across local file,
read-only, and in-memory SQLite databases.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

log = logging.getLogger(__name__)

# 32 MiB negative cache_size (in KiB) and 256 MiB mmap cap per tuned connection.
DEFAULT_BUSY_TIMEOUT_MS = 5000
DEFAULT_CACHE_SIZE_KIB = -32000
DEFAULT_MMAP_SIZE_BYTES = 268435456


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


def _pragmas(*, readonly: bool, wal: bool, is_memory: bool) -> tuple[str, ...]:
    """Build the ordered tuple of tuning PRAGMA statements."""
    stmts: list[str] = [f"PRAGMA busy_timeout={DEFAULT_BUSY_TIMEOUT_MS}"]
    if not readonly and not is_memory:
        if wal:
            stmts.append("PRAGMA journal_mode=WAL")
        stmts.append("PRAGMA synchronous=NORMAL")
    stmts.append(f"PRAGMA cache_size={DEFAULT_CACHE_SIZE_KIB}")
    stmts.append("PRAGMA temp_store=MEMORY")
    if not is_memory:
        stmts.append(f"PRAGMA mmap_size={DEFAULT_MMAP_SIZE_BYTES}")
    return tuple(stmts)


def tune_connection(
    conn: sqlite3.Connection,
    *,
    readonly: bool = False,
    wal: bool = True,
    foreign_keys: bool | None = None,
) -> sqlite3.Connection:
    """Apply performance pragmas to a synchronous :class:`sqlite3.Connection`.

    Safe for ``:memory:`` and read-only connections; unsupported pragmas
    (such as ``mmap_size`` on restricted filesystems) are logged at debug level
    and skipped without aborting connection startup.
    """
    is_memory = _is_memory_connection(conn)
    for stmt in _pragmas(readonly=readonly, wal=wal, is_memory=is_memory):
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

    for stmt in _pragmas(readonly=readonly, wal=wal, is_memory=is_memory):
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
    "tune_async_connection",
    "tune_connection",
]
