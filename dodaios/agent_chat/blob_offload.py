"""Keep large tool output out of the chat database, losslessly.

A tool result can be megabytes. Stored inline it makes ``agent_chat.db`` grow
without bound and every page read drag it through the page cache. Past
``THRESHOLD`` chars a string field is written once, compressed, to a
content-addressed file in ``agent_chat_blobs/`` beside the database; the row
keeps a short head of the text and a reference::

    {"output": "<first PREVIEW_CHARS>", "_blobs": [
        {"path": ["output"], "sha": "<sha256 of the text>", "chars": 683211}]}

Readers that return the whole event call :func:`hydrate`, so they see the
payload they always saw. A view that only needs a preview never calls it and
never touches the file. A blob file that is gone degrades to the preview plus a
visible marker; nothing raises.

Existing rows move the same way, in small resumable batches
(:func:`run_migration`). SQLite reuses the freed pages; the file itself shrinks
only on a manual ``VACUUM`` (see docs/performance.md).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import threading
import zlib
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from dodaios.agent_chat.store import AgentChatStore

log = logging.getLogger(__name__)

THRESHOLD: Final = 64 * 1024
HEAD_CHARS: Final = 2 * 1024
TAIL_CHARS: Final = 2 * 1024
BLOBS_KEY: Final = "_blobs"
ELISION: Final = "\n[... {} chars not shown ...]\n"
MISSING_NOTE: Final = "\n[... full text unavailable: its stored copy is missing]"
BLOB_DIR_NAME: Final = "agent_chat_blobs"
# Event kinds whose payload can hold a large string, and where: a top-level
# field, or a field of the tool call's ``input`` object.
_FIELDS: Final = {"tool_result": ("output",), "tool_call": ("input",)}

# Migration pacing: rows examined and written per transaction, and the pause
# between transactions, so the serving loop and the writer lock stay free.
_WINDOW_ROWS: Final = 400
_WRITE_ROWS: Final = 6
_PAUSE_S: Final = 0.05

# Which rows point at which blob, so deleting a thread frees exactly the files
# nothing else uses. Written in the same transaction as the event.
REFS_SCHEMA: Final = (
    "CREATE TABLE IF NOT EXISTS agent_chat_blob_refs ("
    "sha TEXT NOT NULL, session_id TEXT NOT NULL, seq INTEGER NOT NULL, "
    "PRIMARY KEY (session_id, seq, sha)); "
    "CREATE INDEX IF NOT EXISTS idx_agent_chat_blob_refs_sha ON agent_chat_blob_refs(sha)"
)
_TABLE = (
    "CREATE TABLE IF NOT EXISTS agent_chat_blob_migration ("
    "id INTEGER PRIMARY KEY CHECK (id = 1), last_rowid INTEGER NOT NULL)"
)


class BlobStore:
    """Compressed, content-addressed text files under one folder."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _file(self, sha: str) -> Path:
        return self.root / sha[:2] / f"{sha}.z"

    def exists(self, sha: str) -> bool:
        return self._file(sha).is_file()

    def remove(self, sha: str) -> None:
        try:
            self._file(sha).unlink()
        except FileNotFoundError:
            pass  # already gone: the goal of the call
        except OSError as exc:
            log.warning("chat blob %s not removed: %s", sha[:12], exc)

    def put(self, text: str) -> str:
        data = text.encode("utf-8", "surrogatepass")
        sha = hashlib.sha256(data).hexdigest()
        target = self._file(sha)
        if target.is_file():
            return sha
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(f"{sha}.{os.getpid()}.{threading.get_ident()}.tmp")
        staged.write_bytes(zlib.compress(data, 3))
        os.replace(staged, target)
        return sha

    def get(self, sha: str) -> str | None:
        try:
            return zlib.decompress(self._file(sha).read_bytes()).decode("utf-8", "surrogatepass")
        except (OSError, zlib.error, ValueError) as exc:
            log.warning("chat blob %s unreadable: %s", sha[:12], exc)
            return None


def _holders(kind: str, payload: dict[str, Any]) -> list[tuple[list[str], dict[str, Any], str]]:
    """Every (path, container, key) that may hold a large string for this kind."""
    out: list[tuple[list[str], dict[str, Any], str]] = []
    for name in _FIELDS.get(kind, ()):
        value = payload.get(name)
        if isinstance(value, str):
            out.append(([name], payload, name))
        elif isinstance(value, dict):
            out.extend(([name, key], value, key) for key in list(value))
    return out


def preview(text: str) -> str:
    """The head and the tail of ``text``: landing output prints its pull request last."""
    hidden = len(text) - HEAD_CHARS - TAIL_CHARS
    return text[:HEAD_CHARS] + ELISION.format(hidden) + text[-TAIL_CHARS:]


def offload(
    kind: str,
    payload: dict[str, Any],
    blobs: BlobStore,
    keep: dict[str, str] | None = None,
) -> dict[str, Any]:
    """The payload to store: ``payload`` itself when nothing is large, else a copy.

    ``keep`` collects each stored text by sha, for :func:`ensure`.
    """
    refs: list[dict[str, Any]] = []
    out = payload
    for path, container, key in _holders(kind, payload):
        text = container[key]
        if not isinstance(text, str) or len(text) <= THRESHOLD:
            continue
        if out is payload:  # copy on first change, one level deep where needed
            out = {k: dict(v) if isinstance(v, dict) else v for k, v in payload.items()}
        target: dict[str, Any] = out
        for part in path[:-1]:
            target = target[part]
        target[key] = preview(text)
        sha = blobs.put(text)
        if keep is not None:
            keep[sha] = text
        refs.append({"path": path, "sha": sha, "chars": len(text)})
    if refs:
        out[BLOBS_KEY] = refs
    return out


def shas(payload: dict[str, Any]) -> list[str]:
    """The blob shas a stored payload points at."""
    refs = payload.get(BLOBS_KEY)
    return (
        [str(r["sha"]) for r in refs if isinstance(r, dict) and "sha" in r]
        if isinstance(refs, list)
        else []
    )


def record(
    conn: sqlite3.Connection, session_id: str, seq: int, kept: dict[str, str], blobs: BlobStore
) -> None:
    """Note the references of one event (store lock held, same transaction as the event).

    A sweep may have removed a file between the write and this note; the text is
    still at hand, so it is written again.
    """
    for sha, text in kept.items():
        conn.execute(
            "INSERT OR IGNORE INTO agent_chat_blob_refs (sha, session_id, seq) VALUES (?, ?, ?)",
            (sha, session_id, seq),
        )
        if not blobs.exists(sha):
            blobs.put(text)


def sweep(store: AgentChatStore, candidates: list[str]) -> None:
    """Remove the files in ``candidates`` that no event points at any more."""
    blobs = store.blobs
    if blobs is None:
        return
    for sha in candidates:
        with store._lock:
            if (
                store._conn.execute(
                    "SELECT 1 FROM agent_chat_blob_refs WHERE sha = ? LIMIT 1", (sha,)
                ).fetchone()
                is None
            ):
                blobs.remove(sha)


def has_blobs(raw: str | bytes) -> bool:
    """Cheap test on stored JSON text: does it hold a reference?"""
    return (b'"_blobs"' in raw) if isinstance(raw, bytes) else ('"_blobs"' in raw)


def hydrate(payload: dict[str, Any], blobs: BlobStore | None) -> dict[str, Any]:
    """``payload`` with every referenced text restored; the preview and a marker if it is gone."""
    refs = payload.get(BLOBS_KEY)
    if not isinstance(refs, list) or blobs is None:
        return payload
    out = {k: dict(v) if isinstance(v, dict) else v for k, v in payload.items()}
    del out[BLOBS_KEY]
    for ref in refs:
        try:
            path, sha = list(ref["path"]), str(ref["sha"])
            target: Any = out
            for part in path[:-1]:
                target = target[part]
            text = blobs.get(sha)
            target[path[-1]] = text if text is not None else str(target[path[-1]]) + MISSING_NOTE
        except (KeyError, TypeError, IndexError):
            log.warning("chat blob reference unreadable: %r", ref)
    return out


def hydrate_json(raw: str, blobs: BlobStore | None) -> str:
    """The same for one event's JSON text (the WebSocket history page)."""
    if blobs is None or not has_blobs(raw):
        return raw
    event = json.loads(raw)
    payload = event.get("payload")
    if isinstance(payload, dict):
        event["payload"] = hydrate(payload, blobs)
    return json.dumps(event, ensure_ascii=False, separators=(",", ":"))


def migrate_step(store: AgentChatStore) -> bool:
    """Move one small batch of oversized rows; ``False`` once every row was seen."""
    blobs = store.blobs
    if blobs is None:
        return False
    with store._scans.read() as conn:
        done = _cursor(conn)
        top = conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM agent_chat_events").fetchone()[0]
        if done >= top:
            return False
        end = min(done + _WINDOW_ROWS, top)
        rows = conn.execute(
            "SELECT rowid, kind, payload, session_id, seq FROM agent_chat_events "
            "WHERE rowid > ? AND rowid <= ? "
            "AND kind IN ('tool_result', 'tool_call') AND length(CAST(payload AS BLOB)) > ? "
            "ORDER BY rowid LIMIT ?",
            (done, end, THRESHOLD, _WRITE_ROWS),
        ).fetchall()
    if len(rows) == _WRITE_ROWS:  # a full batch: resume right after its last row
        end = rows[-1][0]
    moves: list[tuple[str, int, str, int, dict[str, str], str]] = []
    for rowid, kind, raw, session_id, seq in rows:
        try:
            payload = json.loads(raw)
        except ValueError:
            log.warning("chat blob migration skipped an unreadable row (rowid %s)", rowid)
            continue
        if isinstance(payload, dict) and BLOBS_KEY not in payload:
            kept: dict[str, str] = {}
            moved = offload(kind, payload, blobs, kept)
            if moved is not payload:
                moves.append(
                    (raw, rowid, session_id, seq, kept, json.dumps(moved, ensure_ascii=False))
                )
    with store._lock:  # one short transaction: the rows and the cursor together
        store._conn.execute(_TABLE)
        for raw, rowid, session_id, seq, kept, encoded in moves:
            current = store._conn.execute(
                "SELECT payload FROM agent_chat_events WHERE rowid = ?", (rowid,)
            ).fetchone()
            # The fork's retention sweep may have trimmed this row after the
            # unlocked read; never resurrect text another writer already cut.
            if current is None or current[0] != raw:
                continue
            record(store._conn, session_id, seq, kept, blobs)
            store._conn.execute(
                "UPDATE agent_chat_events SET payload = ? WHERE rowid = ?", (encoded, rowid)
            )
        store._conn.execute(
            "INSERT INTO agent_chat_blob_migration (id, last_rowid) VALUES (1, ?) "
            "ON CONFLICT(id) DO UPDATE SET last_rowid = excluded.last_rowid",
            (end,),
        )
        store._conn.commit()
    return True


def _cursor(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT last_rowid FROM agent_chat_blob_migration WHERE id = 1")
        found = row.fetchone()
    except sqlite3.OperationalError:  # the table does not exist before the first batch
        return 0
    return int(found[0]) if found else 0


async def run_migration(store: AgentChatStore, *, pause_s: float = _PAUSE_S) -> None:
    """Move every old oversized row, a batch at a time, off the event loop."""
    moved = 0
    try:
        while await asyncio.to_thread(migrate_step, store):
            moved += 1
            await asyncio.sleep(pause_s)
    except sqlite3.Error:
        log.exception("chat blob migration stopped; it resumes at the next start")
        return
    if moved:
        log.info("chat blob migration finished (%d batches)", moved)
