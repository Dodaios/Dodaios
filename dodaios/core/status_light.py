"""The status light: "N running, M need you" as one small, glanceable summary.

A pure fold over what the work board, the jobs ledger, the attention list and
the seat-health record already know. Nothing here reads a provider, speaks or
notifies: it only shapes rows for the app's top bar, where the person looks
when they choose to.

Each row carries a ``link`` the app follows when it is clicked: either an
agent chat card (``agent_id`` with an optional ``session_id`` / ``ref_id``) or
a ``section`` of the app (the Agentic IDE for a coding pane, the board for a
mission).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Final

from dodaios.core.redact import redact_secrets

#: Coding-agent states that mean a person has to act (see workspace status).
_PANE_NEEDS_YOU: Final[frozenset[str]] = frozenset({"needs_input", "needs_attention"})
_PANE_BUSY: Final[str] = "busy"
#: Missions that wait on the person rather than run.
_MISSION_NEEDS_YOU: Final[frozenset[str]] = frozenset({"WAITING_CAPACITY"})
#: Rows per list: the light is a glance, the board and the inbox hold the rest.
MAX_ROWS: Final[int] = 25
_TITLE_CHARS: Final[int] = 160


def _text(value: Any, limit: int = _TITLE_CHARS) -> str:
    return " ".join(str(value or "").split())[:limit]


def _from_board(
    board: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], set[str]]:
    """(running, needs_you, mission ids) read from the compact board sections."""
    running: list[dict[str, Any]] = []
    needs: list[dict[str, Any]] = []
    missions: set[str] = set()
    coding = board.get("coding_agents")
    if isinstance(coding, Mapping):
        for workspace in coding.get("workspaces") or []:
            if not isinstance(workspace, Mapping):
                continue
            for agent in workspace.get("agents") or []:
                if not isinstance(agent, Mapping):
                    continue
                state = str(agent.get("state") or "")
                name = _text(agent.get("title") or agent.get("name") or agent.get("cli"), 80)
                where = _text(workspace.get("workspace"), 60)
                pane = _text(agent.get("name"), 80)
                workspace_id = _text(workspace.get("workspace_id"), 120)
                row = {
                    "kind": "pane",
                    "id": _text(agent.get("terminal_id"), 120),
                    "title": f"{name} ({where})" if where else name,
                    # Who waits and where, apart: the app draws the CLI's mark
                    # and words the line itself instead of showing "T2 (api)".
                    "agent": _text(agent.get("cli"), 60),
                    "name": name,
                    "workspace": where,
                    "link": {
                        "section": "agentic-ide",
                        **(
                            {"workspace_id": workspace_id, "pane": pane}
                            if workspace_id and pane
                            else {}
                        ),
                    },
                }
                if state in _PANE_NEEDS_YOU:
                    needs.append({**row, "state": state})
                elif state == _PANE_BUSY:
                    running.append({**row, "state": state})
    team = board.get("team")
    if isinstance(team, Mapping):
        for member in team.get("working") or []:
            if isinstance(member, Mapping):
                agent_id = _text(member.get("agent_id") or member.get("id"), 120)
                running.append(
                    {
                        "kind": "team",
                        "id": agent_id,
                        "title": _text(member.get("name") or agent_id, 80),
                        "state": "working",
                        "link": {"agent_id": agent_id} if agent_id else {"section": "agents"},
                    }
                )
    rows = board.get("missions")
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        mission_id = _text(row.get("mission_id"), 120)
        missions.add(mission_id)
        item = {
            "kind": "mission",
            "id": mission_id,
            "title": _text(row.get("request")) or mission_id,
            "state": str(row.get("state") or ""),
            "link": {"section": "board"},
        }
        (needs if item["state"] in _MISSION_NEEDS_YOU else running).append(item)
    tasks = board.get("tasks")
    for row in tasks if isinstance(tasks, list) else []:
        if isinstance(row, Mapping):
            running.append(
                {
                    "kind": "task",
                    "id": _text(row.get("task_id"), 120),
                    "title": _text(row.get("title")),
                    "state": str(row.get("state") or "running"),
                    "link": {"section": "agents"},
                }
            )
    return running, needs, missions


def _connect(card: Mapping[str, Any]) -> dict[str, Any]:
    """The service a Connect card asks for, as ``{"connect": {...}}``; empty for any other card.

    ``kind`` is ``plugin`` or ``cli``, ``id`` the plugin id or the CLI's name,
    ``label`` its readable name and ``why`` what the agent does once it is connected.
    """
    detail = card.get("detail")
    if not isinstance(detail, Mapping) or not detail.get("connect") or not detail.get("service"):
        return {}
    return {
        "connect": {
            "kind": _text(detail.get("connect"), 20),
            "id": _text(detail.get("service"), 120),
            "label": _text(detail.get("label") or detail.get("service"), 120),
            "why": _text(detail.get("why")),
        }
    }


def _finding(f: Mapping[str, Any]) -> dict[str, Any]:
    """One watchdog finding as a row; a failing provider also says which one and how.

    ``provider`` is the provider's readable name when the caller put one in the
    evidence (``provider_label``), else its id; ``provider_id`` is always the id
    (the app picks the logo by it); ``modality`` and ``status`` let the list say
    "Realtime · model not available" instead of the raw sentence.
    """
    row: dict[str, Any] = {
        "id": _text(f.get("key"), 120),
        "kind": _text(f.get("kind"), 60),
        "title": _text(f.get("title")),
    }
    evidence = f.get("evidence")
    if isinstance(evidence, Mapping):
        provider = _text(evidence.get("provider_label") or evidence.get("provider"), 80)
        if provider:
            row["provider"] = provider
            row["provider_id"] = _text(evidence.get("provider"), 80)
            row["modality"] = _text(evidence.get("modality"), 40)
            row["status"] = _text(evidence.get("status"), 40)
    return row


def _job_activity_rows(
    jobs: Iterable[Any], mission_ids: set[str],
    dependencies: Mapping[str, list[str]], parent_jobs: Mapping[str, str],
    progress: Mapping[str, str],
    dependency_states: Mapping[str, Mapping[str, str]] | None = None,
) -> list[dict[str, Any]]:
    rows = []
    for job in jobs:
        if str(getattr(job, "ref", "") or "") in mission_ids:
            continue
        rows.append({
            "kind": "job", "id": job.id, "job_id": job.id,
            "parent_job_id": parent_jobs.get(job.id, ""),
            "dependencies": dependencies.get(job.id, []),
            "dependency_states": dict((dependency_states or {}).get(job.id, {})),
            "runner": (getattr(job, "meta", {}) or {}).get("runner", ""),
            "progress": progress.get(job.id, ""),
            "error": _text(redact_secrets(str(getattr(job, "error", "") or "")), 400),
            "title": _text(job.title) or job.kind, "state": job.state,
            "link": {"section": "agents"},
        })
    return rows


def _append_browser_activity(
    browsers: Iterable[Mapping[str, Any]],
    running: list[dict[str, Any]],
    needs_you: list[dict[str, Any]],
) -> None:
    """Add browser activity and takeover requests to their Workspace lists."""
    for browser in browsers:
        link = {"agent_id": str(browser.get("agent_id") or "")}
        if browser.get("request_id"):
            needs_you.append(
                {
                    "kind": "browser_takeover",
                    "id": str(browser["request_id"]),
                    "title": _text(browser.get("reason")),
                    "agent_name": _text(browser.get("title"), 80),
                    "state": "waiting",
                    "link": link,
                }
            )
        elif browser.get("running"):
            running.append(
                {
                    "kind": "browser",
                    "id": link["agent_id"],
                    "title": _text(browser.get("title")),
                    "state": "working",
                    "link": link,
                }
            )


def build_status_light(
    *,
    board: Mapping[str, Any] | None = None,
    jobs: Iterable[Any] = (),
    recent_jobs: Iterable[Any] = (),
    attention: Iterable[Mapping[str, Any]] = (),
    seats: Iterable[Any] = (),
    findings: Iterable[Mapping[str, Any]] = (),
    prepared: Iterable[Mapping[str, Any]] = (),
    browsers: Iterable[Mapping[str, Any]] = (),
    dependencies: Mapping[str, list[str]] | None = None,
    parent_jobs: Mapping[str, str] | None = None,
    progress: Mapping[str, str] | None = None,
    dependency_states: Mapping[str, Mapping[str, str]] | None = None,
) -> dict[str, Any]:
    """Fold the sources into ``{running, needs_you, trouble, counts, tone}``.

    ``jobs`` are open ledger jobs; one that a board mission already shows (same
    ``ref``) is not listed twice. ``attention`` is the per-agent cards list; a
    card may carry the ``agent_name`` the person knows its agent by, and a
    Connect card says which service it asks for (``connect``).
    ``seats`` are :class:`~dodaios.brain.seat_health.SeatVerdict` values.
    ``findings`` are the watchdog's open findings (``key``, ``kind``, ``title``).
    ``prepared`` are drafts and fixes made in advance that wait for the person; they are
    counted and listed apart from "needs you" and never raise the tone.
    ``browsers`` are the agents' live browsers (``agent_id``, ``running``,
    ``request_id``, ``reason``): a task running in one is a running row, an open
    takeover request is a needs-you row; both open that agent's browser view.
    """
    running, board_needs, mission_ids = _from_board(board or {})
    running.extend(_job_activity_rows(
        jobs, mission_ids, dependencies or {}, parent_jobs or {}, progress or {},
    ))
    job_history = _job_activity_rows(
        recent_jobs, set(), dependencies or {}, parent_jobs or {}, progress or {},
        dependency_states or {},
    )
    needs_you = [
        {
            "kind": str(card.get("kind") or ""),
            "id": str(card.get("ref_id") or ""),
            "title": _text(card.get("summary")),
            "agent_name": _text(card.get("agent_name"), 80),
            **_connect(card),
            "state": "waiting",
            "since_ms": int(card.get("since_ms") or 0),
            "link": {
                "agent_id": str(card.get("agent_id") or ""),
                "session_id": str(card.get("session_id") or ""),
                "ref_id": str(card.get("ref_id") or ""),
            },
        }
        for card in attention
    ] + board_needs
    _append_browser_activity(browsers, running, needs_you)
    trouble = [
        {
            "provider": seat.provider,
            "account": seat.account,
            "class": seat.cls,
            "reason": seat.reason(),
            "blocked": bool(seat.blocked),
        }
        for seat in seats
    ]
    stuck = [_finding(f) for f in findings]
    waiting = [
        {
            "id": _text(p.get("id"), 120),
            "kind": _text(p.get("kind"), 60),
            "title": _text(p.get("title")),
            "thread_key": _text(p.get("thread_key"), 200),
            "link": {"section": "agents"},
        }
        for p in prepared
    ]
    return {
        "counts": {
            "running": len(running),
            "needs_you": len(needs_you),
            "prepared": len(waiting),
        },
        "running": running[:MAX_ROWS],
        "jobs": job_history[:MAX_ROWS],
        "needs_you": needs_you[:MAX_ROWS],
        "trouble": trouble[:MAX_ROWS],
        "findings": stuck[:MAX_ROWS],
        "prepared": waiting[:MAX_ROWS],
        "tone": "warn" if trouble or stuck else "calm",
    }
