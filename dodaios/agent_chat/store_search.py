"""Single-pass multi-word session search for :mod:`dodaios.agent_chat.store`."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Any

from dodaios.agent_chat.session_reader import ReadConnection


def fold_text(value: Any) -> str:
    """Caseless form for search (SQLite's ``lower`` only folds ASCII)."""
    return value.casefold() if isinstance(value, str) else ""


def contains_any_needle(value: Any, needles_packed: str) -> int:
    """Return 1 if folded ``value`` contains any unit-separated needle."""
    if not isinstance(value, str) or not value or not needles_packed:
        return 0
    folded = value.casefold()
    return 1 if any(needle in folded for needle in needles_packed.split("\x1f")) else 0


def _snippet(text: str, needle: str, max_chars: int) -> str:
    """One line of ``text`` around the first ``needle`` (already folded)."""
    line = " ".join(text.split())
    at = line.casefold().find(needle)
    if at < 0:
        return line[:max_chars]
    start = max(0, at - max_chars // 3)
    end = min(len(line), start + max_chars)
    start = max(0, min(start, end - max_chars))
    return ("…" if start else "") + line[start:end].strip() + ("…" if end < len(line) else "")


def search_sessions_multi(
    reader: ReadConnection,
    queries: Sequence[str],
    *,
    surface: str,
    limit: int,
    not_a_side_thread_sql: str,
    snippet_chars: int,
) -> dict[str, list[dict[str, Any]]]:
    """Scan the text-message partial index once across all ``queries``."""
    needles = list(
        dict.fromkeys(
            cleaned
            for raw in queries
            if (cleaned := " ".join((raw or "").split()).casefold())
        )
    )
    if not needles:
        return {}
    packed = "\x1f".join(needles)
    with reader.read() as conn:
        conn.create_function("dodaios_contains_any", 2, contains_any_needle, deterministic=True)
        sessions = conn.execute(
            "SELECT session_id, title, cwd, updated_ms FROM agent_chat_sessions "  # noqa: S608
            f"WHERE surface = ? AND {not_a_side_thread_sql}",
            (surface,),
        ).fetchall()
        rows = conn.execute(
            "SELECT e.session_id, e.seq, e.ts_ms, e.kind, "  # noqa: S608
            "json_extract(e.payload, '$.text') AS text "
            "FROM agent_chat_events e JOIN agent_chat_sessions s "
            "ON s.session_id = e.session_id "
            "WHERE s.surface = ? AND e.kind IN "
            "('user_message', 'agent_message', 'assistant_text') "
            "AND e.seq >= s.cleared_seq "
            f"AND s.{not_a_side_thread_sql} "
            "AND dodaios_contains_any(json_extract(e.payload, '$.text'), ?) = 1 "
            "ORDER BY e.seq DESC",
            (surface, packed),
        ).fetchall()
    per_word = _collect_event_hits(rows, needles, snippet_chars)
    return _finalize_hits(sessions, needles, per_word, max(1, int(limit)))


def _collect_event_hits(
    rows: list[sqlite3.Row],
    needles: list[str],
    snippet_chars: int,
) -> dict[str, dict[str, dict[str, Any]]]:
    per_word: dict[str, dict[str, dict[str, Any]]] = {n: {} for n in needles}
    for row in rows:
        raw_text = str(row["text"] or "")
        folded = raw_text.casefold()
        sid = row["session_id"]
        for needle in needles:
            if needle not in folded:
                continue
            hits = per_word[needle]
            hit = hits.get(sid)
            if hit is None:
                hits[sid] = {
                    "session_id": sid,
                    "snippet": _snippet(raw_text, needle, snippet_chars),
                    "seq": int(row["seq"]),
                    "kind": str(row["kind"]),
                    "ts_ms": int(row["ts_ms"]),
                    "matches": 1,
                    "title_match": False,
                }
            else:
                hit["matches"] += 1
    return per_word


def _finalize_hits(
    sessions: list[sqlite3.Row],
    needles: list[str],
    per_word: dict[str, dict[str, dict[str, Any]]],
    cap: int,
) -> dict[str, list[dict[str, Any]]]:
    known = {row["session_id"]: row for row in sessions}
    folded_titles = [
        (row["session_id"], fold_text(row["title"]), int(row["updated_ms"])) for row in sessions
    ]
    results: dict[str, list[dict[str, Any]]] = {}
    for needle in needles:
        hits = per_word[needle]
        for sid, title_folded, updated_ms in folded_titles:
            if needle not in title_folded:
                continue
            hit = hits.setdefault(sid, {
                "session_id": sid, "snippet": "", "seq": 0, "kind": "",
                "ts_ms": updated_ms, "matches": 0, "title_match": True,
            })
            hit["title_match"] = True
        for hit in hits.values():
            row = known[hit["session_id"]]
            hit.update(title=row["title"], cwd=row["cwd"], updated_ms=int(row["updated_ms"]))
        ordered = sorted(hits.values(), key=lambda hit: hit["updated_ms"], reverse=True)
        results[needle] = ordered[:cap]
    return results
