"""Verified pull requests kept per chat thread, apart from the event log.

Moved out of ``store.py`` (which stands at its size limit). Reads go through the
pooled read connections; writes take the store's writer lock like every write.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Sequence
from typing import Any

from dodaios.agent_chat import session_reader
from dodaios.agent_chat.events import now_ms

log = logging.getLogger("dodaios.agent_chat.store")


class ThreadPrsMixin:
    """Thread pull requests for :class:`~dodaios.agent_chat.store.AgentChatStore`."""

    _conn: sqlite3.Connection
    _lock: threading.Lock
    _sessions: session_reader.SessionReader

    def list_thread_prs(self, session_id: str) -> list[dict[str, Any]]:
        """Verified pull requests persisted for ``session_id``, newest updated first."""
        with self._sessions.read() as conn:
            rows = conn.execute(
                "SELECT repo, number, url, branch, state, title, additions, deletions, "
                "status_json, updated_ms "
                "FROM agent_chat_thread_prs WHERE session_id = ? "
                "ORDER BY updated_ms DESC, number DESC",
                (session_id,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            parsed: dict[str, Any] = {}
            raw = row["status_json"]
            if raw:
                try:
                    loaded = json.loads(raw)
                    if isinstance(loaded, dict):
                        parsed = loaded
                except (TypeError, ValueError) as exc:
                    log.debug(
                        "agent_chat: corrupt status_json for %s #%s: %s",
                        session_id,
                        row["number"],
                        exc,
                    )
            parsed.setdefault("repo", str(row["repo"]))
            parsed.setdefault("number", int(row["number"]))
            parsed.setdefault("url", str(row["url"]))
            parsed.setdefault("branch", str(row["branch"] or ""))
            parsed.setdefault("state", str(row["state"] or ""))
            parsed.setdefault("title", str(row["title"] or ""))
            parsed.setdefault("additions", int(row["additions"] or 0))
            parsed.setdefault("deletions", int(row["deletions"] or 0))
            parsed["owned"] = True
            parsed["published"] = True
            parsed["others"] = []
            parsed["more"] = 0
            out.append(parsed)
        return out

    @staticmethod
    def _normalize_thread_pr(
        item: Any,
    ) -> tuple[str, int, str, str, str, str, int, int, str] | None:
        """Validate one verified PR dict into its column tuple, or None if invalid."""
        if not isinstance(item, dict) or not item.get("owned") or not item.get("published"):
            return None
        number = item.get("number")
        state = str(item.get("state") or "")
        repo = str(item.get("repo") or "").strip()
        url = str(item.get("url") or "").strip()
        valid_states = {"draft", "open", "queued", "merged", "closed"}
        if (
            not isinstance(number, int)
            or isinstance(number, bool)
            or number <= 0
            or state not in valid_states
            or not repo
            or not url
        ):
            return None
        branch = str(item.get("branch") or "")
        title = str(item.get("title") or "")
        additions = int(item.get("additions") or 0)
        deletions = int(item.get("deletions") or 0)
        flat = {
            **item,
            "repo": repo,
            "number": number,
            "url": url,
            "branch": branch,
            "state": state,
            "title": title,
            "additions": additions,
            "deletions": deletions,
            "owned": True,
            "published": True,
            "others": [],
            "more": 0,
        }
        return (
            repo,
            number,
            url,
            branch,
            state,
            title,
            additions,
            deletions,
            json.dumps(flat, ensure_ascii=False, sort_keys=True),
        )

    def save_thread_prs(self, session_id: str, items: Sequence[dict[str, Any]]) -> None:
        """Persist verified pull request associations for ``session_id``.

        Only verified pull request rows (owned, published, numbered, non-branch)
        are stored. Existing rows are never removed on a partial or failing read,
        and identical rows are skipped so idle polls never write to SQLite.
        """
        cleaned: list[tuple[str, int, str, str, str, str, int, int, str]] = []
        seen: set[tuple[str, int]] = set()
        for item in items:
            row = self._normalize_thread_pr(item)
            if row is None:
                continue
            key = (row[0].casefold(), row[1])
            if key not in seen:
                seen.add(key)
                cleaned.append(row)
        if not cleaned:
            return
        ts_ms = now_ms()
        with self._lock:
            existing_rows = self._conn.execute(
                "SELECT repo, number, url, branch, state, title, additions, deletions "
                "FROM agent_chat_thread_prs WHERE session_id = ?",
                (session_id,),
            ).fetchall()
            existing = {
                (str(r["repo"]).casefold(), int(r["number"])): (
                    str(r["repo"]),
                    str(r["url"]),
                    str(r["branch"] or ""),
                    str(r["state"] or ""),
                    str(r["title"] or ""),
                    int(r["additions"] or 0),
                    int(r["deletions"] or 0),
                )
                for r in existing_rows
            }
            changed = False
            for repo, number, url, branch, state, title, additions, deletions, blob in cleaned:
                prev = existing.get((repo.casefold(), number))
                if prev is not None and prev[1:] == (
                    url,
                    branch,
                    state,
                    title,
                    additions,
                    deletions,
                ):
                    continue
                stored_repo = prev[0] if prev is not None else repo
                self._conn.execute(
                    "INSERT INTO agent_chat_thread_prs "
                    "(session_id, repo, number, url, branch, state, title, additions, deletions, "
                    "status_json, updated_ms) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(session_id, repo, number) DO UPDATE SET "
                    "url = excluded.url, branch = excluded.branch, state = excluded.state, "
                    "title = excluded.title, additions = excluded.additions, "
                    "deletions = excluded.deletions, status_json = excluded.status_json, "
                    "updated_ms = excluded.updated_ms",
                    (
                        session_id,
                        stored_repo,
                        number,
                        url,
                        branch,
                        state,
                        title,
                        additions,
                        deletions,
                        blob,
                        ts_ms,
                    ),
                )
                changed = True
            if changed:
                self._conn.commit()
