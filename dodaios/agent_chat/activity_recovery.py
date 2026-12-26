"""A bounded checkpoint of open tool previews, separate from the durable chat log."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from typing import Any

from dodaios.core.redact import redact_secrets

# The stream already throttles to four previews per second. A crash may lose
# the most recent burst. A reconnect sees it, and an orderly close flushes it.
_INTERVAL = 2.0
_MAX_ROWS = 128
_MAX_TAIL = 4096
_Key = tuple[str, str, str, str]
_Event = dict[str, Any]
_SECRET = re.compile(
    r"""(?i)(?:bearer\s+|(?:password|token|secret|api[_-]?key)["']?(?:\s*[:=]\s*|\s+)["']?)[^\s"']+"""
)
_USERINFO = re.compile(r"(?i)(https?://)[^/\s@]+@")


def preview_text(value: str, limit: int) -> str:
    masked = _USERINFO.sub(r"\1[redacted]@", _SECRET.sub("[redacted]", value))
    return redact_secrets(masked)[-limit:]


def clean_preview(event: _Event) -> _Event | None:
    """Only store the public preview fields. Never serialize raw provider metadata."""
    raw = event["payload"]
    fields: dict[str, Any] = {}
    for key in ("turn_id", "agent_id", "call_id"):
        value = raw.get(key)
        if key == "agent_id" and not value:
            continue
        if not isinstance(value, str) or not value or len(value) > 256:
            return None
        fields[key] = value
    for key in ("output", "stderr", "cwd"):
        value = raw.get(key)
        if isinstance(value, str):
            limit = 1024 if key == "cwd" else _MAX_TAIL
            fields[key] = preview_text(value, limit)
            if len(value) > limit:
                fields["truncated"] = True
    if raw.get("truncated") is True:
        fields["truncated"] = True
    if raw.get("status") in ("running", "paused", "waiting", "queued", "timeout", "cancelled"):
        fields["status"] = raw["status"]
    pid = raw.get("pid")
    if type(pid) is int and pid > 0:
        fields["pid"] = pid
    progress = raw.get("progress")
    if type(progress) in (int, float) and 0 <= progress <= 100:
        fields["progress"] = progress
    return {"kind": "tool_output", "seq": 0, "ts_ms": event["ts_ms"], "payload": fields}


def _key(session_id: str, event: _Event) -> _Key:
    data = event["payload"]
    return session_id, data["turn_id"], data.get("agent_id", ""), data["call_id"]


class ActivityRecovery:
    """Accessed only while the store's writer lock is held."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.pending: dict[_Key, tuple[float, _Event]] = {}
        self.ready = bool(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_chat_previews'"
            ).fetchone()
        )

    def _open(self, key: _Key, ms: int) -> bool:
        # The primary key walks backwards to the matching call or its turn
        # boundary. Only a new checkpoint needs this lookup.
        sid, turn, agent, call = key
        row = self.conn.execute(
            "SELECT kind, ts_ms FROM agent_chat_events WHERE session_id=? AND ("
            "kind='conversation_cleared' OR (kind IN "
            "('turn_started','turn_finished','tool_call','tool_result') "
            "AND json_extract(payload,'$.turn_id')=? AND (kind IN "
            "('turn_started','turn_finished') OR "
            "(json_extract(payload,'$.call_id')=? AND "
            "coalesce(json_extract(payload,'$.agent_id'),'')=?)))) "
            "ORDER BY seq DESC LIMIT 1",
            (sid, turn, call, agent),
        ).fetchone()
        return row is not None and row[0] == "tool_call" and row[1] <= ms

    def _write(self, key: _Key, event: _Event) -> None:
        self.conn.execute(
            "INSERT INTO agent_chat_previews VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(session_id,turn_id,agent_id,call_id) DO UPDATE SET "
            "ts_ms=excluded.ts_ms, payload=excluded.payload WHERE excluded.ts_ms>=ts_ms",
            (*key, event["ts_ms"], json.dumps(event["payload"], ensure_ascii=False)),
        )

    def save(self, sid: str, event: _Event) -> bool:
        key = _key(sid, event)
        cached = self.pending.get(key)
        now = time.monotonic()
        if cached:
            deadline, previous = cached
            if previous["ts_ms"] > event["ts_ms"]:
                return False
            if deadline > now:
                self.pending[key] = deadline, event
                return True
        elif not self._open(key, event["ts_ms"]):
            return False
        with self.conn:
            if not self.ready:
                self.conn.execute(
                    "CREATE TABLE IF NOT EXISTS agent_chat_previews (session_id TEXT, "
                    "turn_id TEXT, "
                    "agent_id TEXT, call_id TEXT, ts_ms INTEGER, payload TEXT, "
                    "PRIMARY KEY(session_id,turn_id,agent_id,call_id))"
                )
                self.ready = True
            if not cached:
                old = self.conn.execute(
                    "SELECT ts_ms FROM agent_chat_previews WHERE session_id=? AND turn_id=? "
                    "AND agent_id=? AND call_id=?",
                    key,
                ).fetchone()
                if old and old[0] > event["ts_ms"]:
                    return False
            self._write(key, event)
            if not cached:
                self.conn.execute(
                    "DELETE FROM agent_chat_previews WHERE rowid IN (SELECT rowid "
                    "FROM agent_chat_previews "
                    "WHERE session_id=? ORDER BY ts_ms DESC, rowid DESC LIMIT -1 OFFSET ?)",
                    (sid, _MAX_ROWS),
                )
        if not cached and len(self.pending) >= _MAX_ROWS:
            del self.pending[next(iter(self.pending))]
        self.pending[key] = now + _INTERVAL, event
        return True

    def discard(self, sid: str, kind: str, payload: _Event) -> None:
        """Remove previews in the same commit that settles their call or turn."""
        if not self.ready:
            return
        prefix: tuple[str, ...] = (sid,)
        if kind == "tool_result":
            prefix = (
                sid,
                payload.get("turn_id", ""),
                payload.get("agent_id") or "",
                payload.get("call_id", ""),
            )
            self.conn.execute(
                "DELETE FROM agent_chat_previews WHERE session_id=? AND turn_id=? AND "
                "agent_id=? AND call_id=?",
                prefix,
            )
        elif kind == "turn_finished":
            prefix = (sid, payload.get("turn_id", ""))
            self.conn.execute(
                "DELETE FROM agent_chat_previews WHERE session_id=? AND turn_id=?", prefix
            )
        else:
            self.conn.execute("DELETE FROM agent_chat_previews WHERE session_id=?", prefix)
        if kind == "tool_result":
            self.pending.pop((prefix[0], prefix[1], prefix[2], prefix[3]), None)
            return
        for key in list(self.pending):
            if key[: len(prefix)] == prefix:
                del self.pending[key]

    def read(self, sid: str) -> list[_Event]:
        if not self.ready:
            return []
        rows = self.conn.execute(
            "SELECT ts_ms, payload FROM agent_chat_previews WHERE session_id=? ORDER BY ts_ms",
            (sid,),
        )
        events = []
        for ms, payload in rows:
            event = {"seq": 0, "kind": "tool_output", "ts_ms": ms, "payload": json.loads(payload)}
            cached = self.pending.get(_key(sid, event))
            events.append(cached[1] if cached and cached[1]["ts_ms"] >= ms else event)
        return events

    def flush(self) -> None:
        with self.conn:
            for key, (_, event) in self.pending.items():
                self.conn.execute(
                    "UPDATE agent_chat_previews SET ts_ms=?, payload=? WHERE "
                    "session_id=? AND turn_id=? "
                    "AND agent_id=? AND call_id=? AND ts_ms<=?",
                    (event["ts_ms"], json.dumps(event["payload"]), *key, event["ts_ms"]),
                )
