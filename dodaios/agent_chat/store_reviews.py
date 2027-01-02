"""Reverse lookup of the coding threads verified for a GitHub pull request."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dodaios.agent_chat.session_reader import cleared_seq

if TYPE_CHECKING:
    from dodaios.agent_chat.store import AgentChatStore


def review_index(store: AgentChatStore, offset: int, limit: int, search: str) -> dict[str, Any]:
    """Page all coding threads independently of GitHub, including delegated team work."""
    with store._lock:
        rows = store._conn.execute(
            "SELECT session_id, title, cli_title, preview, provider, model, cwd, updated_ms, "
            "created_ms, computer_id, started_by FROM agent_chat_sessions "
            "WHERE surface='agent' AND (?='' OR instr(dodaios_fold("
            "title || ' ' || cli_title || ' ' || provider || ' ' || model || ' ' || cwd), "
            "dodaios_fold(?))>0) ORDER BY updated_ms DESC, session_id LIMIT ? OFFSET ?",
            (search, search, limit + 1, offset),
        ).fetchall()
        cards = {r["session_id"]: {**dict(r), "pulls": []} for r in rows[:limit]}
        if cards:
            marks = ",".join("?" * len(cards))
            links = store._conn.execute(
                "SELECT session_id, repo, number, state, branch FROM agent_chat_thread_prs "  # noqa: S608
                f"WHERE session_id IN ({marks}) ORDER BY updated_ms DESC",
                tuple(cards),
            ).fetchall()
            for link in links:
                cards[link["session_id"]]["pulls"].append(dict(link))
    return {"sessions": list(cards.values()), "more": len(rows) > limit}


def review_threads(
    store: AgentChatStore, pulls: dict[tuple[str, int], int], *, investigate: bool = False
) -> list[dict[str, Any]]:
    """Look up verified PRs and the provider active at creation, across runners.

    Only the selected PR also checks recent call receipts in active threads.
    Never infer an author from the current model or a branch name.
    """
    from dodaios.agentic_ide.session_pull_requests import mentions

    found: list[dict[str, Any]] = []
    if not pulls:
        return found
    numbers = sorted({number for _, number in pulls})
    with store._lock:
        # Only the asked numbers: the full table under the store lock stalls every chat.
        rows = store._conn.execute(
            "SELECT p.repo, p.number, s.session_id, s.title FROM agent_chat_thread_prs p "
            "JOIN agent_chat_sessions s USING(session_id) WHERE s.surface='agent' "
            "AND p.number IN (SELECT value FROM json_each(?))",
            (json.dumps(numbers),),
        ).fetchall()
    for row in rows:
        key = (row["repo"].casefold(), row["number"])
        if key in pulls:
            found.append(dict(row))
    if investigate and not found and len(pulls) == 1:
        (((repo, number), at),) = pulls.items()
        with store._lock:
            candidates = store._conn.execute(
                "SELECT session_id, title, created_ms FROM agent_chat_sessions "
                "WHERE surface='agent' AND created_ms<=? AND updated_ms>=? "
                "ORDER BY created_ms DESC LIMIT 20",
                (at + 5000, at - 5000),
            ).fetchall()
        for session in candidates:
            with store._scans.read() as conn:
                calls = conn.execute(
                    "SELECT seq, ts_ms, kind, payload FROM agent_chat_events "
                    "WHERE session_id=? AND seq>? AND ts_ms BETWEEN ? AND ? "
                    "AND (kind='tool_call' OR (kind='tool_result' "
                    "AND (instr(lower(payload),?)>0 OR instr(payload,'\"_blobs\"')>0))) "
                    "ORDER BY seq DESC LIMIT 300",
                    (
                        session["session_id"],
                        cleared_seq(conn, session["session_id"]),
                        at - 3600000,
                        at + 60000,
                        f"github.com/{repo}/pull/{number}",
                    ),
                ).fetchall()
            named = mentions(
                store._decode_event_rows(calls[::-1]), not_before=session["created_ms"] / 1000
            )
            if any(
                m.repo.casefold() == repo and m.number == number and m.covers(at / 1000)
                for m in named
            ):
                found.append(
                    {
                        "repo": repo,
                        "number": number,
                        "session_id": session["session_id"],
                        "title": session["title"],
                    }
                )
    for item in found:
        at = pulls[(item["repo"].casefold(), item["number"])]
        with store._lock:
            turn = store._conn.execute(
                "SELECT seq, ts_ms, kind, payload FROM agent_chat_events "
                "WHERE session_id=? AND kind IN ('turn_started','turn_finished') "
                "AND ts_ms<=? ORDER BY seq DESC LIMIT 1",
                (item["session_id"], at + 999),
            ).fetchone()
        if turn and turn["kind"] == "turn_started":
            payload = store._decode_event_rows([turn])[0]["payload"]
            item["provider"] = payload.get("provider", "")
            item["model"] = payload.get("model", "")
    return found
