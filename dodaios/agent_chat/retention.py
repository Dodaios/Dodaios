"""Opt-in trimming of old tool output in the chat event log.

``agent_chat_events`` grows with every turn and ``tool_result`` payloads are the
bulk of it (a file read or a command's full output, kept for ever). This module
shortens the ``output`` of tool results older than ``N`` days to a short preview
and a marker that says how much was cut. Nothing else changes: the messages, the
tool calls, the errors and every event's seq and time stay as they were.

Because it rewrites stored history it is **off** by default
(``[memory] chat_tool_output_retention_days = 0``) and only a positive value
turns it on; there is no "delete everything" setting. Values under
:data:`MIN_RETENTION_DAYS` are raised to it so a typo cannot cut yesterday's work.
The sweep runs in a low-priority daemon thread, a few hundred rows per lock hold,
so the chat keeps writing while it works. The file does not shrink (that would
need a ``VACUUM``); the freed pages are reused, which is what stops the growth.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from typing import Any, Final

from dodaios.agent_chat import blob_offload
from dodaios.agent_chat.events import now_ms

log = logging.getLogger(__name__)

#: A shorter window is raised to this, never honoured.
MIN_RETENTION_DAYS: Final[int] = 7
#: Output at or under this many characters is small enough to keep whole.
TRIM_MIN_CHARS: Final[int] = 4_000
#: The head of a trimmed output that stays readable.
KEEP_PREVIEW_CHARS: Final[int] = 400
#: First sweep this long after the chat service starts, then once a day.
FIRST_SWEEP_DELAY_S: Final[float] = 120.0
SWEEP_INTERVAL_S: Final[float] = 24 * 60 * 60.0
_BATCH_ROWS: Final[int] = 200
_PAUSE_BETWEEN_BATCHES_S: Final[float] = 0.05
_DAY_MS: Final[int] = 24 * 60 * 60 * 1000


def trimmed_output(output: str, original_chars: int | None = None) -> str:
    """The preview and marker that replace ``output``."""
    cut = (len(output) if original_chars is None else original_chars) - KEEP_PREVIEW_CHARS
    return f"{output[:KEEP_PREVIEW_CHARS]}\n… [{cut} more characters removed to save space]"


class RetentionStoreMixin:
    """The one SQL step of the sweep, for ``AgentChatStore``."""

    _conn: sqlite3.Connection
    _lock: threading.Lock
    blobs: blob_offload.BlobStore | None

    def trim_tool_outputs(
        self,
        before_ms: int,
        *,
        after_rowid: int = 0,
        limit: int = _BATCH_ROWS,
        dry_run: bool = False,
    ) -> tuple[int, int, int]:
        """Shorten up to ``limit`` old long tool outputs after ``after_rowid``.

        Returns ``(last_rowid_seen, rows_trimmed, characters_removed)``;
        ``last_rowid_seen`` is ``after_rowid`` when nothing is left to look at.
        With ``dry_run`` the counts are the same and nothing is written. Only a
        plain-text ``output`` is cut: structured output (images, files) and
        rows already trimmed are left alone.
        """
        trimmed = removed = 0
        candidates: list[str] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT rowid, session_id, seq, payload FROM agent_chat_events "
                "WHERE rowid > ? AND kind = 'tool_result' AND ts_ms < ? "
                "AND length(payload) > ? ORDER BY rowid LIMIT ?",
                (after_rowid, before_ms, TRIM_MIN_CHARS, limit),
            ).fetchall()
            for row in rows:
                try:
                    payload: Any = json.loads(row["payload"])
                except ValueError:
                    log.debug("retention: tool_result row %s is not JSON; left as is", row["rowid"])
                    continue
                output = payload.get("output") if isinstance(payload, dict) else None
                if (
                    not isinstance(output, str)
                    or len(output) <= TRIM_MIN_CHARS
                    or payload.get("output_trimmed")
                ):
                    continue
                refs = blob_offload.shas(payload)
                original = len(output)
                for ref in payload.get(blob_offload.BLOBS_KEY) or []:
                    if isinstance(ref, dict) and ref.get("path") == ["output"]:
                        original = max(original, int(ref.get("chars") or 0))
                payload["output"] = trimmed_output(output, original)
                payload["output_trimmed"] = original
                payload.pop(blob_offload.BLOBS_KEY, None)
                trimmed += 1
                removed += original - len(payload["output"])
                if not dry_run:
                    self._conn.execute(
                        "UPDATE agent_chat_events SET payload = ? WHERE rowid = ?",
                        (json.dumps(payload, ensure_ascii=False), row["rowid"]),
                    )
                    for sha in refs:
                        self._conn.execute(
                            "DELETE FROM agent_chat_blob_refs "
                            "WHERE session_id = ? AND seq = ? AND sha = ?",
                            (row["session_id"], row["seq"], sha),
                        )
                    candidates.extend(refs)
            if trimmed and not dry_run:
                self._conn.commit()
        if candidates and not dry_run:
            # The retention sweep already runs off the serving loop; remove only
            # files no remaining row references.
            blob_offload.sweep(self, candidates)
        return (int(rows[-1]["rowid"]) if rows else after_rowid), trimmed, removed


def sweep_tool_outputs(
    store: RetentionStoreMixin,
    retention_days: int,
    *,
    stop: threading.Event | None = None,
    dry_run: bool = False,
    pause_s: float = _PAUSE_BETWEEN_BATCHES_S,
) -> dict[str, int]:
    """Trim every tool output older than ``retention_days``; returns the totals.

    ``retention_days <= 0`` does nothing. ``stop`` ends the sweep between batches.
    """
    stats = {"trimmed": 0, "characters_removed": 0}
    if retention_days <= 0:
        return stats
    days = max(int(retention_days), MIN_RETENTION_DAYS)
    before_ms = now_ms() - days * _DAY_MS
    cursor = 0
    while stop is None or not stop.is_set():
        last, trimmed, removed = store.trim_tool_outputs(
            before_ms, after_rowid=cursor, dry_run=dry_run
        )
        if last == cursor:
            break
        cursor = last
        stats["trimmed"] += trimmed
        stats["characters_removed"] += removed
        time.sleep(pause_s)
    if stats["trimmed"]:
        log.info(
            "chat retention: shortened %d tool outputs older than %dd (%.1f MB of text)",
            stats["trimmed"],
            days,
            stats["characters_removed"] / (1024 * 1024),
        )
    return stats


def start_retention(
    store: RetentionStoreMixin,
    retention_days: int,
    *,
    first_delay_s: float = FIRST_SWEEP_DELAY_S,
    interval_s: float = SWEEP_INTERVAL_S,
) -> threading.Event:
    """Run :func:`sweep_tool_outputs` in a daemon thread; set the event to stop it."""
    stop = threading.Event()

    def run() -> None:
        wait = first_delay_s
        while not stop.wait(wait):
            try:
                sweep_tool_outputs(store, retention_days, stop=stop)
            except Exception:  # noqa: BLE001  # broad-except: a failed sweep must never reach the chat
                log.warning("chat retention: sweep failed", exc_info=True)
            wait = interval_s

    threading.Thread(target=run, name="agent-chat-retention", daemon=True).start()
    return stop
