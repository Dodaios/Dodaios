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
PREVIEW_CHARS: Final = 4 * 1024
BLOBS_KEY: Final = "_blobs"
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


def offload(kind: str, payload: dict[str, Any], blobs: BlobStore) -> dict[str, Any]:
    """The payload to store: ``payload`` itself when nothing is large, else a copy."""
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
        target[key] = text[:PREVIEW_CHARS]
        refs.append({"path": path, "sha": blobs.put(text), "chars": len(text)})
    if refs:
        out[BLOBS_KEY] = refs
    return out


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
            "SELECT rowid, kind, payload FROM agent_chat_events WHERE rowid > ? AND rowid <= ? "
            "AND kind IN ('tool_result', 'tool_call') AND length(CAST(payload AS BLOB)) > ? "
            "ORDER BY rowid LIMIT ?",
            (done, end, THRESHOLD, _WRITE_ROWS),
        ).fetchall()
    if len(rows) == _WRITE_ROWS:  # a full batch: resume right after its last row
        end = rows[-1][0]
    updates: list[tuple[str, int]] = []
    for rowid, kind, raw in rows:
        try:
            payload = json.loads(raw)
        except ValueError:
            log.warning("chat blob migration skipped an unreadable row (rowid %s)", rowid)
            continue
        if isinstance(payload, dict) and BLOBS_KEY not in payload:
            moved = offload(kind, payload, blobs)
            if moved is not payload:
                updates.append((json.dumps(moved, ensure_ascii=False), rowid))
    with store._lock:  # one short transaction: the rows and the cursor together
        store._conn.execute(_TABLE)
        store._conn.executemany("UPDATE agent_chat_events SET payload = ? WHERE rowid = ?", updates)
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
