"""REST-API for the Outputs view (`/api/outputs`).

Lists the per-mission work directories across the canonical and retained legacy
output roots, optionally enriched with mission status from the Phase-6
`missions.db`. Read-only.

Why a thin filesystem endpoint and not a frontend rewrite to `/api/missions`:
the Outputs view was built around the on-disk work directory layout (slug,
mascot-style utterance preview, "open in Explorer"). Missions are a logical
abstraction one level deeper (the `tasks/<mission_id>/workspace/` subdir).
Keeping the dir listing as the primary index lets users open the worktree
even when the mission row is gone (DB pruned, recovery cleanup).
"""

from __future__ import annotations

import asyncio
import codecs
import hashlib
import html
import json
import logging
import mimetypes
import os
import re
import stat as stat_flags
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import Any, Final, Literal, get_args
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response

from dodaios.artifacts.report import SLUG_INFIX as REPORT_SLUG_INFIX
from dodaios.artifacts.report import restyle_if_dated
from dodaios.missions.controller.deliverable_paths import (
    is_nondeliverable_scratch,
)
from dodaios.missions.standalone_run import is_chat_attachment
from dodaios.missions.standalone_run import marker_label as standalone_marker_label
from dodaios.missions.standalone_run import read_marker as read_standalone_marker
from dodaios.missions.state_machine import MissionState, is_terminal
from dodaios.missions.stream_evidence import clean_request_body
from dodaios.nodes.model import SLUG_INFIX as NODE_SLUG_INFIX
from dodaios.platform import detect_platform
from dodaios.ui.web.artifact_view import (
    ARTIFACT_PAGE_CSP,
    PAGE_LINKS_SCRIPT,
    STAYS_HERE,
    VIEW_HEADER_CSP,
    leave_page,
    render_artifact_html,
)
from dodaios.ui.web.mission_graph import build_mission_graph, render_mission_graph_html
from dodaios.ui.web.output_index import ArchiveEntry, ArchiveIndex, Snapshot, database_revision
from dodaios.ui.web.run_plan import StreamPlanCache, build_run_plan

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/outputs", tags=["outputs"])


_SLUG_RE = re.compile(r"^(?P<ts>\d{8}T\d{6})__(?P<utterance>.+?)__(?P<short>[0-9a-f]{6,16})$")

# 2026-05-16: Mission-Manager also creates persistent state directories named
# `mission_<8-char-hex>` (the short-prefix of the UUID). These are NOT the
# worktree slug-dirs but they survive longer (worktree dirs get cleaned up
# after each task; mission state dirs persist). The outputs view should list
# both forms. The persistent dir uses the task-id as the "short" and has no
# embedded utterance or timestamp.
_MISSION_DIR_RE = re.compile(r"^mission_(?P<short>[0-9a-f-]{6,40})$")

OUTPUT_STATUSES: Final[tuple[str, ...]] = (
    "running",
    "success",
    "error",
    "cancelled",
    "unknown",
)
OutputStatus = Literal["running", "success", "error", "cancelled", "unknown"]
if set(get_args(OutputStatus)) != set(OUTPUT_STATUSES):
    raise RuntimeError("OutputStatus drifted from OUTPUT_STATUSES")

# A retained file makes these review outcomes recoverable, but does not sign
# them as successful. Execution, setup, safety, and timeout failures remain
# visibly failed even when they happened to leave a partial file behind.
_REVIEWABLE_FAILURE_REASONS: Final[frozenset[str]] = frozenset(
    {
        "critic_loop_exhausted",
        "critic_unavailable",
        "review_time_budget_exhausted",
    }
)


class OutputSummary(BaseModel):
    """Typed read model for one archived mission output."""

    slug: str
    utterance: str | None = None
    status: OutputStatus = "unknown"
    mission_id: str | None = None
    summary: str | None = None
    started_at: float | None = None
    completed_at: float | None = None
    duration_s: float | None = None
    github_url: str | None = None
    error: str | None = None
    terminal_reason: str | None = None
    terminal_event: str | None = None
    artifact_count: int = 0
    has_partial_output: bool = False
    needs_review: bool = False
    active_child_id: str | None = None
    active_child_slug: str | None = None
    # Parked for capacity (MissionState.WAITING_CAPACITY): ``status`` stays
    # "running" (not landed yet); this tells the UI to offer the decision
    # between waiting, a per-mission paid approval, and cancelling.
    waiting_capacity: bool = False


class OutputsResponse(BaseModel):
    """Response model for the Outputs list."""

    sessions: list[OutputSummary]


def _outputs_root(request: Request) -> Path:
    """Resolve the mission outputs directory.

    Bootstrap stashed the path on `app.state.outputs_root` in
    `_init_mission_stack` (see `server.py:_init_mission_stack`). Falls back to
    the resolver (prefers ``jarvis-agent-outputs/``, falls back to legacy
    ``sub-agents-outputs/`` if only that exists) when the stashed path is absent.
    """
    cached = getattr(request.app.state, "outputs_root", None)
    if cached is not None:
        return Path(cached)
    from dodaios.core.paths import resolve_outputs_root

    here = Path(__file__).resolve()
    repo_root = here.parent.parent.parent.parent
    return resolve_outputs_root(repo_root)


def _outputs_roots(request: Request) -> tuple[Path, ...]:
    """Return output roots in read precedence order.

    The mission stack writes to one canonical root but exposes all compatible
    read roots on app state so retained pre-rename sessions remain visible.
    Route-only test apps and partial boots keep the historical single-root
    behavior.
    """
    cached = getattr(request.app.state, "outputs_roots", None)
    if cached:
        return tuple(Path(root) for root in cached)
    return (_outputs_root(request),)


def _resolve_output_dir(request: Request, slug: str) -> Path:
    """Resolve a session directory across all readable roots, safely."""
    invalid_slug = False
    for candidate_root in _outputs_roots(request):
        root = candidate_root.resolve()
        target = (root / slug).resolve()
        if not target.is_relative_to(root):
            invalid_slug = True
            continue
        if target.is_dir():
            return target
    if invalid_slug:
        raise HTTPException(status_code=400, detail="invalid slug")
    raise HTTPException(status_code=404, detail=f"unknown slug: {slug}")


def _parse_slug(name: str) -> dict[str, Any]:
    """Pull started_at + utterance + short_id out of the directory name.

    Two patterns are recognised:
      * Worktree slug: `<YYYYmmddTHHMMSS>__<slug>__<short-hex>` — carries
        timestamp + utterance preview + short id.
      * Persistent mission dir: `mission_<short-hex>` — only the short id;
        timestamp comes from mtime, utterance must be fetched from the DB.

    Anything else returns `{started_at: None, utterance: None, short: None}`.
    """
    m = _SLUG_RE.match(name)
    if m:
        ts = m.group("ts")
        try:
            from datetime import datetime

            dt = datetime.strptime(ts, "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
            started_at: float | None = dt.timestamp()
        except ValueError:  # no parseable timestamp means no start time
            started_at = None
        rough = m.group("utterance").replace("-", " ").strip()
        utterance = rough[:1].upper() + rough[1:] if rough else None
        return {
            "started_at": started_at,
            "utterance": utterance,
            "short": m.group("short"),
        }

    m2 = _MISSION_DIR_RE.match(name)
    if m2:
        return {
            "started_at": None,
            "utterance": None,
            "short": m2.group("short"),
        }

    return {"started_at": None, "utterance": None, "short": None}


def _task_ids_in(dir_path: Path) -> list[str]:
    """Returns the names that live under ``<dir>/tasks/``.

    Names are either ``Step.task_id[:13]`` (Controller-style, fresh
    UUIDv7 per step — NOT mission_id) or slugified task labels
    (``01__refactor-router``, worktree-style). Kept for introspection /
    debugging only — the Outputs view derives mission-status from the
    dir-name prefix instead (see ``_mission_id_prefix_for_dir``).
    """
    tasks = dir_path / "tasks"
    if not tasks.is_dir():
        return []
    try:
        return [child.name for child in tasks.iterdir() if child.is_dir()]
    except OSError as exc:
        logger.debug("outputs: tasks-listing failed for %s: %s", dir_path, exc)
        return []


def _mission_id_prefix_for_dir(dir_name: str) -> str | None:
    """Returns the ``missions.id`` LIKE-prefix for an outputs directory.

    Only persistent ``mission_<short>`` dirs carry a recoverable
    mission-id prefix in their name (``ControllerOrchestrator``
    encodes ``mission_id[:13]`` into the dir-name at
    ``orchestrator.py:231``). Returns ``None`` for worktree slug-style
    dirs (``<ts>__<utterance>__<short>``) because their ``short`` token
    is an unrelated ``uuid.uuid4().hex[:8]`` minted in
    ``WorktreeManager.create`` (worktree.py:105) and has no mapping back
    to a mission_id.
    """
    m = _MISSION_DIR_RE.match(dir_name)
    if m is None:
        return None
    short = m.group("short")
    # 6 chars is the floor at which a LIKE-prefix is selective enough for
    # the missions table — matches the guard in ``_mission_status_lookup``.
    if len(short) < 6:
        return None
    return short


async def _fetch_rows(conn: Any, sql: str, params: tuple[Any, ...]) -> list[Any]:
    """Use the same cursor contract for the mission store and archive readers."""
    cursor = await conn.execute(sql, params)
    try:
        return await cursor.fetchall()
    finally:
        await cursor.close()


@dataclass
class _Enrichment:
    complete: bool = True


async def _mission_status_lookup(
    request: Request, prefixes: list[str], health: _Enrichment
) -> dict[str, dict[str, Any]]:
    """Map mission-id-prefix → {state, cost_usd, updated_ms, prompt} from missions.db.

    2026-05-18 (Audit-3 H1 fix): pre-2026-05-18 this function was called
    with the names of ``tasks/<task_id>/`` subdirectories under each output
    dir. Those names are ``Step.task_id`` UUID prefixes — a FRESH UUIDv7
    minted per worker step in ``Controller._run_task_with_critic_loop``
    (orchestrator.py:1073) — **not** the mission_id. The Mission-Manager
    persists ``mission_id`` (the orchestrator-level UUID) in
    ``missions.id``, so ``WHERE id LIKE '<task_id_prefix>%'`` never matched
    and the Outputs view rendered every ``mission_<short>/`` directory as
    ``status="unknown"`` even when the DB row was sitting right there.

    The correct prefix source is the directory-name itself: persistent
    mission dirs are named ``mission_<mission_id[:13]>`` (see
    ``ControllerOrchestrator._run_mission``, orchestrator.py:231), so
    the dir's ``short`` group from ``_MISSION_DIR_RE`` IS the mission-id
    prefix. Callers now pass those prefixes here.

    Worktree slug dirs ``<ts>__<utterance>__<short>`` embed a random
    ``uuid.uuid4().hex[:8]`` from ``WorktreeManager.create`` — that token
    is decoupled from any mission UUID by design, so no DB enrichment is
    possible for them; the caller passes a ``None``-style empty list for
    that case and the view falls back to the on-disk metadata.

    Returns ``{}`` on missing manager or DB error. Best-effort enrichment —
    the Outputs view stays functional even if Phase-6 isn't booted.
    """
    if not prefixes:
        return {}
    mgr = getattr(request.app.state, "mission_manager", None)
    if mgr is None:
        return {}
    # Group by prefix width so both legacy and current directories can
    # resolve the same mission. SQLite LIKE was ASCII case-insensitive.
    widths: dict[int, list[str]] = {}
    for prefix in dict.fromkeys(prefixes):
        if len(prefix) >= 6:
            widths.setdefault(len(prefix), []).append(prefix)

    out: dict[str, dict[str, Any]] = {}
    for width, group in widths.items():
        for offset in range(0, len(group), 256):
            batch = group[offset : offset + 256]
            params = ",".join("?" for _ in batch)
            # Rank identifiers only. Fetch large prompts just for the winners.
            try:
                rows = await _fetch_rows(
                    mgr.store.conn,
                    f"""
                    WITH ranked AS (
                        SELECT id, lower(substr(id, 1, ?1)) AS prefix,
                               row_number() OVER (
                                   PARTITION BY lower(substr(id, 1, ?1))
                                   ORDER BY updated_ms DESC
                               ) AS priority
                        FROM missions
                        WHERE lower(substr(id, 1, ?1)) IN ({params})
                    )
                    SELECT m.id, m.state, m.cost_usd, m.updated_ms, m.created_ms,
                           m.prompt, m.language, ranked.prefix
                    FROM ranked JOIN missions m ON m.id = ranked.id
                    WHERE ranked.priority = 1
                    """,  # noqa: S608 - only parameter placeholders are generated
                    (width, *batch),
                )
            except Exception as exc:  # noqa: BLE001 - optional enrichment
                health.complete = False
                logger.debug("outputs: mission batch lookup failed: %s", exc)
                continue
            for row in rows:
                record = {
                    "state": row[1],
                    "cost_usd": float(row[2] or 0.0),
                    "updated_ms": int(row[3] or 0),
                    "created_ms": int(row[4] or 0),
                    "prompt": row[5],
                    "language": row[6],
                    "full_id": row[0],
                }
                out[row[7]] = out.setdefault(row[0], record)

    records = {record["full_id"]: record for record in out.values()}
    ids = list(records)
    for offset in range(0, len(ids), 64):
        batch = ids[offset : offset + 64]
        try:
            events = await _fetch_rows(
                mgr.store.conn,
                " UNION ALL ".join([_RECENT_OUTCOMES] * len(batch)) + " ORDER BY seq DESC",
                tuple(batch),
            )
        except Exception as exc:  # noqa: BLE001 - older stores may lack events
            health.complete = False
            logger.debug("outputs: terminal event lookup failed: %s", exc)
            continue
        grouped: dict[str, list[tuple[str, str]]] = {}
        for mid, event_type, payload, _seq in events:
            grouped.setdefault(mid, []).append((event_type, payload))
        for mid, history in grouped.items():
            record = records[mid]
            record.update(_terminal_outcome_details(history, str(record["language"] or "en")))
    return out


# Each arm uses the (mission_id, seq) index and retains the per-run limit.
# A global LIMIT would let one noisy mission hide another's terminal event.
_RECENT_OUTCOMES = """
    SELECT * FROM (
        SELECT mission_id, event_type, payload_json, seq FROM mission_events
        WHERE mission_id = ?
          AND event_type IN (
              'MissionApproved', 'MissionFailed', 'MissionCancelled',
              'MissionTimedOut', 'MissionStateChanged'
          )
        ORDER BY seq DESC LIMIT 50
    )
"""


def _terminal_outcome_details(
    rows: list[tuple[str, str]], output_language: str
) -> dict[str, Any]:
    """Prefer a canonical outcome to a transition, newest first in each case."""
    transition_fallback: dict[str, Any] = {}
    for event_type, payload_json in rows:
        try:
            payload = json.loads(payload_json or "{}")
        except (ValueError, TypeError):  # a corrupt event row is skipped; the run renders
            continue
        if not isinstance(payload, dict):
            continue
        event_type = str(event_type)
        if event_type == "MissionApproved":
            language = output_language.lower().split("-", 1)[0]
            # de/en have their own field; every other language reads the
            # dispatch-language summary (es/pt missions) when one exists.
            preferred_summary = {
                "de": payload.get("summary_de"),
                "en": payload.get("summary_en"),
            }.get(language, payload.get("summary_local"))
            return {
                "terminal_event": event_type,
                "terminal_reason": None,
                "terminal_summary": (
                    preferred_summary or payload.get("summary_en") or payload.get("summary_de")
                ),
            }
        if event_type in ("MissionFailed", "MissionCancelled"):
            return {
                "terminal_event": event_type,
                "terminal_reason": payload.get("reason"),
                "terminal_summary": None,
            }
        if event_type == "MissionTimedOut":
            return {
                "terminal_event": event_type,
                "terminal_reason": "mission_timed_out",
                "terminal_summary": None,
            }
        if (
            not transition_fallback
            and event_type == "MissionStateChanged"
            and str(payload.get("to_state")) in _TERMINAL_STATE_VALUES
        ):
            transition_fallback = {
                "terminal_event": event_type,
                "terminal_reason": payload.get("reason"),
                "terminal_summary": None,
            }
    return transition_fallback


_STATE_TO_STATUS: dict[str, str] = {
    "PENDING": "running",
    "PLANNING": "running",
    "RUNNING": "running",
    # MissionState (state_machine.py) — real DB labels
    "CRITIQUING": "running",
    "LOOPING": "running",
    # Parked for capacity: not landed yet, resumes from its checkpoint.
    "WAITING_CAPACITY": "running",
    # Legacy aliases kept for back-compat with older missions on disk
    "CRITIC_REVIEW": "running",
    "AWAITING_CORRECTION": "running",
    "APPROVED": "success",
    "FAILED": "error",
    # Deliberate user action, not a failure — gets its own badge in the UI.
    "CANCELLED": "cancelled",
    "TIMED_OUT": "error",
    "ESCALATED": "error",
    "ORCHESTRATOR_CRASH": "error",
}


# Terminal mission-state *values* (string form). A re-run child counts as a
# "live" continuation only while its state is NOT in this set. Single source of
# truth = the state machine (mirrors ``missions_routes._TERMINAL_STATE_VALUES``).
_TERMINAL_STATE_VALUES: frozenset[str] = frozenset(s.value for s in MissionState if is_terminal(s))


async def _live_continuation_map(request: Request, health: _Enrichment) -> dict[str, str]:
    """Map a terminal parent-mission-id → its still-running re-run child id.

    The Outputs "Continue"/"Restart" buttons re-dispatch a terminal mission's
    prompt as a NEW mission linked back via ``parent_mission_id`` (stored only
    in the child's ``MissionDispatched`` event payload — the ``missions`` header
    has no parent column). A terminal source card stays re-runnable forever, so
    without this signal it keeps offering "Continue" even after it has already
    been continued and that child is actively running. The user then sees a
    cancelled card sitting next to its own live continuation — both showing the
    identical stored prompt — and cannot tell whether "the mission" is running
    (forensic 2026-06-28, missions 019f0fa6 → 019f0fac).

    Returns ``{parent_id: child_id}`` for every parent whose NEWEST re-run child
    is still non-terminal (live). Best-effort: ``{}`` on a missing manager, an
    absent ``mission_events`` table, or any DB error — the Outputs view stays
    functional (mirrors ``_mission_status_lookup``). This is the read-side twin
    of the rerun endpoint's own ``find_child_missions`` liveness guard.
    """
    mgr = getattr(request.app.state, "mission_manager", None)
    if mgr is None:
        return {}
    try:
        cur = await mgr.store.conn.execute(
            """
            SELECT e.mission_id, m.state, e.payload_json
            FROM mission_events e
            JOIN missions m ON m.id = e.mission_id
            WHERE e.event_type = 'MissionDispatched'
            ORDER BY m.created_ms DESC
            """
        )
        rows = await cur.fetchall()
        await cur.close()
    except Exception as exc:  # noqa: BLE001
        health.complete = False
        logger.debug("outputs: continuation lookup failed: %s", exc)
        return {}

    out: dict[str, str] = {}
    for child_id, child_state, payload_json in rows:
        if str(child_state) in _TERMINAL_STATE_VALUES:
            continue  # only a LIVE child resolves the run/not-run ambiguity
        try:
            payload = json.loads(payload_json or "{}")
            parent = payload.get("parent_mission_id") if isinstance(payload, dict) else None
        except (ValueError, TypeError):  # a corrupt payload names no parent
            parent = None
        if not parent:
            continue
        # Rows are newest-first; keep the first (newest) live child per parent.
        out.setdefault(str(parent), str(child_id))
    return out


def _enrich_mission_summary(
    summary: dict[str, Any], mission_row: dict[str, Any], continuation: dict[str, str]
) -> None:
    status = _STATE_TO_STATUS.get(str(mission_row["state"]), "unknown")
    summary["status"] = status
    summary["waiting_capacity"] = (
        str(mission_row["state"]) == MissionState.WAITING_CAPACITY.value
    )
    summary["mission_id"] = mission_row.get("full_id")
    full_id = mission_row.get("full_id")
    child_id = continuation.get(str(full_id)) if full_id else None
    if child_id:
        summary["active_child_id"] = child_id
        summary["active_child_slug"] = f"mission_{child_id[:13]}"
    # The stored prompt leads with the standing quality directive the
    # dispatcher prepends ("Deliver a complete, polished, …"); every
    # card and graph node would show that boilerplate instead of the
    # user's actual ask. `clean_request_body` exists precisely for
    # UI previews — see its docstring in stream_evidence.py.
    summary["utterance"] = (
        summary["utterance"]
        or clean_request_body(str(mission_row.get("prompt") or ""))
        or None
    )
    summary["summary"] = mission_row.get("terminal_summary")
    summary["terminal_reason"] = mission_row.get("terminal_reason")
    summary["terminal_event"] = mission_row.get("terminal_event")
    if status == "error":
        summary["error"] = mission_row.get("terminal_reason")
    # Running missions tick wall-clock from created_ms: right after
    # dispatch created_ms == updated_ms, so updated-minus-created
    # rendered a frozen "RUNNING 0.0s" until the next mission event
    # (live mission 019eae15-5a31). The frontend polls every 3 s,
    # so now-minus-created ticks without a client-side timer. A
    # still-running mission also has no completion timestamp —
    # the card then falls back to started_at for its time label.
    running = status == "running"
    if mission_row["updated_ms"] and not running:
        summary["completed_at"] = mission_row["updated_ms"] / 1000.0
    if mission_row["created_ms"]:
        end_ms = time.time() * 1000.0 if running else mission_row["updated_ms"]
        if end_ms:
            summary["duration_s"] = max(
                0.0,
                (end_ms - mission_row["created_ms"]) / 1000.0,
            )


@dataclass(frozen=True)
class _Listing:
    revision: tuple[Any, ...]
    entries: list[ArchiveEntry]
    response: OutputsResponse
    ticking: dict[int, int]

    def current(self) -> OutputsResponse:
        sessions = list(self.response.sessions)
        for pos, created_ms in self.ticking.items():
            elapsed = max(0.0, time.time() - created_ms / 1000.0)
            sessions[pos] = sessions[pos].model_copy(update={"duration_s": elapsed})
        return OutputsResponse.model_construct(sessions=sessions)


@router.get("", response_model=OutputsResponse)
async def list_outputs(request: Request) -> OutputsResponse:
    """List output directories newest-first.

    Each entry mirrors `OutputSummary` in `useOutputs.ts`:
        {slug, utterance, status, mission_id?, summary?, started_at?,
         completed_at?, duration_s?, github_url?, error?}

    `mission_id` is the full missions.id when the dir resolved to a DB row
    (None otherwise) — the frontend needs it to POST
    `/api/missions/{id}/cancel` for the hold-to-abort affordance.
    """
    index = getattr(request.app.state, "archive_index", None)
    if index is None:
        index = request.app.state.archive_index = ArchiveIndex()
    entries = await asyncio.to_thread(index.read, _outputs_roots(request), _scan_outputs)
    manager = getattr(request.app.state, "mission_manager", None)
    revision = await database_revision(manager)
    saved: _Listing | None = getattr(request.app.state, "output_listing", None)
    if saved is not None and saved.revision == revision and saved.entries == entries:
        return saved.current()

    health = _Enrichment()
    ticking: dict[int, int] = {}
    sessions: list[dict[str, Any]] = []
    mission_status = await _mission_status_lookup(
        request, [item.prefix for item in entries if item.prefix is not None], health
    )
    # Resolve, in one pass, which terminal missions already have a still-running
    # re-run child — so a "Continue"/"Restart" card can be shown as live instead
    # of lying with an idle, re-runnable affordance (forensic 2026-06-28).
    continuation = await _live_continuation_map(request, health)

    for item in entries:
        entry = item.path
        standalone = item.marker
        parsed = _parse_slug(entry.name)
        if standalone is not None:
            # The run finished the moment the directory existed: there is no
            # worker, no review, and nothing that can still change. Saying
            # "unknown" would put a question mark on a file that is right there.
            summary_status_override: str | None = "success"
            standalone_label = standalone_marker_label(standalone)
            if standalone_label:
                parsed["utterance"] = standalone_label
        else:
            summary_status_override = None
        # Persistent mission_* dirs have no timestamp in the slug — fall back
        # to mtime so the sidebar still sorts newest-first sensibly.
        if parsed["started_at"] is None:
            parsed["started_at"] = item.mtime
        prefix = item.prefix
        # Look up by the mission-id prefix encoded in the dir-name. For
        # worktree slug-style dirs this is ``None`` and the row stays
        # unenriched — matches the legacy behaviour for those dirs.
        mission_row: dict[str, Any] | None = (
            mission_status.get(prefix) if prefix is not None else None
        )

        summary: dict[str, Any] = {
            "slug": entry.name,
            "utterance": parsed["utterance"],
            "status": summary_status_override or "unknown",
            "mission_id": None,
            "started_at": parsed["started_at"],
            "completed_at": None,
            "duration_s": None,
            "github_url": None,
            "error": None,
            "terminal_reason": None,
            "terminal_event": None,
            "artifact_count": 0,
            "has_partial_output": False,
            "needs_review": False,
            # When this (terminal) mission has already been continued/restarted
            # and that re-run is still live, the full id + slug of the running
            # child — so the UI shows "running", not a redundant "Continue".
            "active_child_id": None,
            "active_child_slug": None,
        }
        if mission_row is not None:
            _enrich_mission_summary(summary, mission_row, continuation)
            if summary["status"] == "running" and mission_row["created_ms"]:
                ticking[len(sessions)] = mission_row["created_ms"]
        artifact_count = item.count
        summary["artifact_count"] = artifact_count
        summary["has_partial_output"] = artifact_count > 0 and summary["status"] in (
            "error",
            "cancelled",
        )
        terminal_reason = str(summary.get("terminal_reason") or "")
        reason_key = terminal_reason.split(":", 1)[0]
        summary["needs_review"] = (
            artifact_count > 0
            and summary["status"] == "error"
            and reason_key in _REVIEWABLE_FAILURE_REASONS
        )
        sessions.append(summary)

    response = OutputsResponse.model_validate({"sessions": sessions})
    if revision is not None and health.complete and revision == await database_revision(manager):
        request.app.state.output_listing = _Listing(revision, entries, response, ticking)
    return response


def _archive_directory(entry: os.DirEntry[str]) -> bool:
    if not entry.is_dir(follow_symlinks=False):
        return False
    return os.name != "nt" or not (
        entry.stat(follow_symlinks=False).st_file_attributes
        & stat_flags.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _root_entries(
    roots: tuple[Path, ...], view: Snapshot
) -> dict[str, os.DirEntry[str]]:
    """Select the canonical copy of each directory across readable roots."""
    entries_by_name: dict[str, os.DirEntry[str]] = {}
    read_errors: list[OSError] = []
    readable_root_found = False
    for root in roots:
        if not root.is_dir():
            continue
        try:
            with os.scandir(root) as children:
                root_entries = [item for item in children if _archive_directory(item)]
        except OSError as exc:
            logger.warning("outputs: listdir failed for %s: %s", root, exc)
            view.discard()
            read_errors.append(exc)
            continue
        readable_root_found = True
        for entry in root_entries:
            # Roots are ordered canonical-first. A duplicate slug therefore
            # resolves to the current canonical copy on every detail endpoint.
            entries_by_name.setdefault(entry.name, entry)

    if not readable_root_found and read_errors:
        error = read_errors[0]
        raise HTTPException(500, detail=f"Outputs root not readable: {error}") from error

    return entries_by_name


def _scan_outputs(roots: tuple[Path, ...], view: Snapshot) -> list[ArchiveEntry]:
    """One disk worker per listing. Never do marker or stat I/O on the loop."""
    entries_by_name = _root_entries(roots, view)
    results = []
    for name in sorted(entries_by_name, reverse=True):
        entry = entries_by_name[name]
        previous = view.entries.get(entry.path)
        try:
            mtime = entry.stat().st_mtime
        except OSError:  # an unreadable folder keeps no start time
            mtime = None
        if previous is not None and previous.mtime == mtime and entry.path in view.unmarked:
            results.append(previous)
            continue
        path = Path(entry.path)
        prefix = _mission_id_prefix_for_dir(name)
        marker = None if view.marker_absent(path) else read_standalone_marker(path)
        # Worktrees duplicate their persistent sibling unless marked as
        # standalone. Chat media is served by URL only, never listed.
        if (prefix is None and marker is None) or is_chat_attachment(marker or {}):
            continue
        count = previous.count if previous is not None else _count_deliverables(path, view)
        item = ArchiveEntry(path, prefix, marker, mtime, count)
        if marker is None:
            view.entries[entry.path] = item
        results.append(item)
    return results


def _deliverables(
    root: Path, view: Snapshot | None = None
) -> Iterator[tuple[os.DirEntry[str], tuple[str, ...]]]:
    """Walk only tasks/*/artifacts/files, without following directory links.

    Prune before descending and still check each file against the shared
    allowlist. Keep a single directory open even on deeply nested projects.
    """
    required = ("tasks", None, "artifacts", "files")
    pending: list[tuple[str, tuple[str, ...]]] = [(str(root), ())]
    while pending:
        folder, parts = pending.pop()
        children = []
        depth = len(parts)
        try:
            if view is not None:
                view.observe(folder)
            with os.scandir(folder) as entries:
                for entry in entries:
                    if depth < 4 and required[depth] not in (None, entry.name):
                        continue
                    rel = (*parts, entry.name)
                    if _archive_directory(entry):
                        # Append a leaf so directory-only filters apply too.
                        if depth >= 4 and is_nondeliverable_scratch("/".join(rel[4:]) + "/file"):
                            continue
                        children.append((entry.path, rel))
                    elif depth >= 4 and entry.is_file(follow_symlinks=False):
                        if _is_deliverable_relpath(rel):
                            yield entry, rel
        except OSError as exc:
            if view is not None:
                view.discard()
            if not parts:
                raise
            logger.debug("outputs: cannot scan %s: %s", folder, exc)
        pending.extend(reversed(children))


def _count_deliverables(session_dir: Path, view: Snapshot) -> int:
    try:
        return sum(1 for _ in _deliverables(session_dir, view))
    except OSError as exc:
        logger.debug("outputs: cannot count %s: %s", session_dir, exc)
        return 0


def _count_before_delete(session_dir: Path) -> int:
    """Keep the original conservative deletion check, including linked files."""
    count = 0
    try:
        for child in session_dir.glob("tasks/*/artifacts/files/**/*"):
            if not child.is_file():
                continue
            try:
                rel_parts = child.relative_to(session_dir).parts
            except ValueError:  # a path outside the session is no deliverable
                continue
            if _is_deliverable_relpath(rel_parts):
                count += 1
    except OSError as exc:
        logger.debug("outputs: deliverable count failed for %s: %s", session_dir, exc)
    return count


@router.get("/capabilities")
def outputs_capabilities(request: Request) -> dict[str, Any]:
    """Report whether native file actions (reveal / open-with-default-app) work here.

    True only on a local desktop run (set by the launcher); False on a headless VPS
    where opening a file would target the *server's* desktop, not the user's. The
    frontend hides the native buttons when this is False; the routes 404 too.
    """
    native = bool(getattr(request.app.state, "native_file_actions", False))
    return {
        "native_file_actions": native,
        "platform": detect_platform(),
        # A page can be shared as a PDF or a picture only where a headless
        # Chromium-family browser can draw it (artifact_share.export_page).
        "page_export": _page_export_available(),
    }


_PAGE_EXPORT_CACHE: dict[str, bool] = {}


def _page_export_available() -> bool:
    if "ok" not in _PAGE_EXPORT_CACHE:
        from dodaios.ui.web import artifact_share  # noqa: PLC0415 — only on demand

        _PAGE_EXPORT_CACHE["ok"] = artifact_share.find_export_browser() is not None
    return _PAGE_EXPORT_CACHE["ok"]


def _revalidate(request: Request, data: dict[str, Any]) -> Response:
    """Compare only after access and fresh reads. Never share across credentials."""
    response = JSONResponse(data)
    tag = '"' + hashlib.sha256(response.body).hexdigest() + '"'
    headers = {
        "ETag": tag,
        "Cache-Control": "private, no-cache",
        "Vary": "Authorization, Cookie",
    }
    validators = request.headers.getlist("if-none-match")
    if any(
        item.strip().removeprefix("W/") in ("*", tag)
        for value in validators
        for item in value.split(",")
    ):
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return response


@router.get("/{slug}/plan", response_model=dict[str, Any])
async def get_output_plan(slug: str, request: Request) -> Response:
    """Return the run's reconstructed step timeline (plan + steps).

    The steps are not a separate store — they are read on demand from the
    worker transcripts the mission archived under ``tasks/*/logs/stream.jsonl``
    (see :mod:`dodaios.ui.web.run_plan`), so every run ever archived has its
    timeline without a migration. A run with no readable stream still returns
    ``{plan: null, steps: []}`` — the former stub's contract — which consumers
    render as "no step data available".

    Off the event loop for the same reason the artifact counts are: the parse
    is bounded but still a filesystem read of potentially many MB.
    """
    session_dir = _resolve_output_dir(request, slug)
    utterance = _parse_slug(session_dir.name)["utterance"]
    cache = getattr(request.app.state, "stream_plan_cache", None)
    if cache is None:
        cache = request.app.state.stream_plan_cache = StreamPlanCache()
    data = await asyncio.to_thread(build_run_plan, session_dir, utterance=utterance, cache=cache)
    return _revalidate(request, data)


def _collect_graph_files(session_dir: Path) -> list[dict[str, Any]]:
    """The deliverable paths + sizes the mission map draws — no previews.

    Same allowlist and listing cap as ``list_output_artifacts``; kept separate
    because the graph never needs file contents, and reading 200 previews for
    a page that shows none of them would be pure disk tax.
    """
    files: list[dict[str, Any]] = []
    try:
        for item, rel_parts in _deliverables(session_dir):
            try:
                stat = item.stat(follow_symlinks=False)
            except OSError:
                # A file can disappear mid-walk; skip it, the graph still
                # draws the rest.
                continue
            files.append({"path": "/".join(rel_parts), "size": stat.st_size})
            if len(files) >= _ARTIFACT_MAX_LISTING:
                break
    except OSError as exc:
        logger.warning("outputs: graph walk failed for %s: %s", session_dir, exc)
    return files


@router.get("/{slug}/graph")
async def get_output_graph(slug: str, request: Request) -> HTMLResponse:
    """Render the mission archive as an n8n-style node-graph HTML page.

    One self-contained, brand-themed document (mission → steps → deliverables,
    connected by tracks) built from three archive reads: the deliverable walk,
    the reconstructed step timeline (:func:`build_run_plan`, for per-step
    tool-call counts), and — when the dir name carries a mission-id prefix —
    the missions DB for status/summary/duration. All filesystem work runs off
    the event loop; DB enrichment is best-effort exactly like the list view.

    Served under the same no-script CSP as ``/view``: the page carries zero
    JavaScript (layout is computed server-side), so worker-authored strings
    baked into it can never execute in the app origin.
    """
    session_dir = _resolve_output_dir(request, slug)
    parsed = _parse_slug(session_dir.name)

    prefix = _mission_id_prefix_for_dir(session_dir.name)
    lookup = await _mission_status_lookup(request, [prefix] if prefix else [], _Enrichment())
    row = lookup.get(prefix) if prefix else None

    status = "unknown"
    summary: str | None = None
    duration_s: float | None = None
    utterance = parsed["utterance"]
    if row is not None:
        status = _STATE_TO_STATUS.get(str(row["state"]), "unknown")
        utterance = utterance or row.get("prompt")
        summary = row.get("terminal_summary")
        # Same wall-clock rule as the list view: a running mission ticks from
        # created_ms to now; a settled one froze at updated_ms.
        running = status == "running"
        if row["created_ms"]:
            end_ms = time.time() * 1000.0 if running else row["updated_ms"]
            if end_ms:
                duration_s = max(0.0, (end_ms - row["created_ms"]) / 1000.0)

    files = await asyncio.to_thread(_collect_graph_files, session_dir)
    task_ids = await asyncio.to_thread(_task_ids_in, session_dir)
    plan = await asyncio.to_thread(build_run_plan, session_dir, utterance=utterance)

    data = build_mission_graph(
        session_dir.name,
        utterance=utterance,
        status=status,
        summary=summary,
        duration_s=duration_s,
        task_ids=task_ids,
        files=files,
        plan_steps=plan.get("steps", []),
    )
    return HTMLResponse(
        render_mission_graph_html(data),
        headers={
            "Content-Security-Policy": VIEW_HEADER_CSP,
            "X-Content-Type-Options": "nosniff",
        },
    )


# Soft size limits for the artifact preview endpoint — full bytes are
# served by `{slug}/files/{path}/raw`; the listing endpoint inlines only a
# short preview so the UI sidebar doesn't have to fetch each file.
_ARTIFACT_PREVIEW_BYTES: int = 4096
_ARTIFACT_MAX_LISTING: int = 200
# A page states its ``<title>`` in its head; this much of the file is read to
# find it, whatever the page weighs.
_HTML_TITLE_HEAD_BYTES: int = 16 * 1024
_HTML_TITLE_RE: Final = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_HTML_TITLE_MAX_CHARS: int = 200

# Cap the /view render path so a huge artifact can't block the event loop on the
# synchronous read or spike memory while rendering. Larger files use /download.
_VIEW_MAX_BYTES: int = 2 * 1_048_576

# Inline downloads that skip the sandboxing CSP: formats the browser renders
# with a plugin viewer, which a sandboxed document refuses to load. Nothing
# else belongs here (see download_output_artifact).
_INLINE_PLUGIN_TYPES: Final = frozenset({"application/pdf"})


def _is_deliverable_relpath(rel_parts: tuple[str, ...]) -> bool:
    """True iff a mission-relative path is a genuine worker deliverable.

    Genuine deliverables live under ``tasks/<task_id>/artifacts/files/<rel>`` —
    the only subtree :meth:`ControllerOrchestrator._archive_task_artifacts`
    writes real worker output into (orchestrator.py:1218), and the exact subtree
    :func:`deliver_to_user_folder` mirrors to the user's Downloads. This is an
    **allowlist**, not a denylist: a future tool that seeds new state into the
    mission run_dir can never silently leak back into the Outputs view.

    Everything outside that subtree is internal scaffolding the user must never
    see as an "output":

      * ``claude_config/``   — the isolated ``CLAUDE_CONFIG_DIR`` seeded by
        :func:`build_worker_env` (sessions, settings.json, policy-limits.json,
        projects/*.jsonl, .claude.json, .last-cleanup, backups/). Live report
        2026-05-30: a trivial "make an HTML file" mission showed 10+ of these.
      * ``.codex/``          — ``CODEX_HOME``.
      * ``openclaw_state/``  — the Jarvis-Agent worker state dir (legacy
        on-disk directory name).
      * ``tasks/*/artifacts/diff*.patch`` and ``tasks/*/logs/*`` — forensic
        worker diffs + subprocess logs (kept on disk + reachable via the
        "open in Explorer" button, but not a deliverable).
      * ``reflections.md``   — episodic critic memory at the mission root.
    """
    # Shortest valid deliverable: tasks/<id>/artifacts/files/<name> (5 parts).
    if len(rel_parts) < 5:
        return False
    if not (rel_parts[0] == "tasks" and rel_parts[2] == "artifacts" and rel_parts[3] == "files"):
        return False
    # Defence-in-depth (2026-06-21): hide tool-scratch the archive's --ignored
    # union may have re-imported on a PRE-FIX mission — a browser/QA worker's
    # gitignored Chrome user-data profiles (mission_019eeb34-bb67: 199 cache
    # blobs buried 2 real deliverables here). Shares the orchestrator's archive
    # predicate (single source of truth, anti-drift). ``rel_parts[4:]`` is the
    # path BELOW ``tasks/<id>/artifacts/files/`` — the deliverable-relative part.
    return not is_nondeliverable_scratch("/".join(rel_parts[4:]))


def _resolve_artifact_target(request: Request, slug: str, path: str) -> Path:
    """Resolve + allowlist-validate an artifact file path, or raise HTTPException.

    Mirrors the sandbox of the `/raw` handler: the slug stays inside the outputs
    root, the resolved file stays inside the session dir, and the relative path is
    a genuine deliverable (tasks/<id>/artifacts/files/**). Raises 404 (never 403,
    never confirming a scaffolding file exists) on any violation. Used by the
    download/view/reveal/open-native routes.
    """
    base = _resolve_output_dir(request, slug)
    target = (base / path).resolve()
    try:
        rel_parts = target.relative_to(base).parts
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=f"unknown file: {path}") from exc
    if not _is_deliverable_relpath(rel_parts):
        raise HTTPException(status_code=404, detail=f"unknown file: {path}")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"unknown file: {path}")
    return target


def _html_title(path: Path) -> str | None:
    """Return an HTML deliverable's own ``<title>``, or None.

    The Artifacts library names a page by its title. The listing's text
    preview only covers small files, and a real report or dashboard is far
    larger than that, so the head of the file is read here regardless of its
    size. Entities are unescaped; an empty or missing title is None.
    """
    try:
        with path.open("rb") as handle:
            head = handle.read(_HTML_TITLE_HEAD_BYTES)
    except OSError:  # an unreadable page is simply listed under its filename
        return None
    match = _HTML_TITLE_RE.search(head.decode("utf-8", errors="replace"))
    if match is None:
        return None
    title = " ".join(html.unescape(match.group(1)).split())
    return title[:_HTML_TITLE_MAX_CHARS] or None


def _is_text_filename(name: str) -> bool:
    """Heuristic — file extensions whose contents are safe to inline-preview."""
    lower = name.lower()
    return (
        lower.endswith(
            (
                ".md",
                ".txt",
                ".json",
                ".jsonl",
                ".yaml",
                ".yml",
                ".toml",
                ".log",
                ".patch",
                ".diff",
                ".py",
                ".ts",
                ".tsx",
                ".js",
                ".jsx",
                ".html",
                ".css",
                ".csv",
                ".env",
                ".cfg",
                ".ini",
                ".sh",
                ".ps1",
            )
        )
        or "." not in lower
    )


@router.get("/{slug}/artifacts", name="list_output_artifacts", response_model=dict[str, Any])
async def output_artifacts_response(slug: str, request: Request) -> Response:
    """Revalidate previews for HTTP clients. The node library uses the plain data."""
    return _revalidate(request, await list_output_artifacts(slug, request))


async def list_output_artifacts(slug: str, request: Request) -> dict[str, Any]:
    """List a mission's genuine deliverables — the files the worker wrote.

    Only the canonical deliverable subtree is surfaced:

        <mission_dir>/tasks/<task_id>/artifacts/files/<rel-path>

    This is exactly what :meth:`ControllerOrchestrator._archive_task_artifacts`
    extracts from the final diff (orchestrator.py:1218) and what
    :func:`deliver_to_user_folder` mirrors to the user's Downloads — so the
    Outputs view and the Downloads folder now agree on "what is an output".

    Deliberately EXCLUDED (internal scaffolding, see `_is_deliverable_relpath`):
    the isolated ``claude_config/`` (CLAUDE_CONFIG_DIR), ``.codex/`` (CODEX_HOME),
    ``openclaw_state/``, the forensic ``diff*.patch`` / ``logs/`` buckets, and
    ``reflections.md``. They stay on disk and remain reachable via the
    "open in Explorer" button; they are just not "results".

    Returned shape:
        {
          "files": [
            {"path": "tasks/019e3288/artifacts/files/HelloBot.html",
             "size": 1237, "mtime": 1778963665.0, "is_text": true,
             "preview": "<html>...\\n...",
             "title": "Hello Bot"},
            ...
          ]
        }

    ``title`` is an HTML file's own ``<title>`` (None for every other file, and
    for a page that states none).
    """
    target = _resolve_output_dir(request, slug)

    return await asyncio.to_thread(_list_artifacts, target)


def _list_artifacts(target: Path) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    try:
        for item, rel_parts in _deliverables(target):
            child = Path(item.path)
            try:
                stat = item.stat(follow_symlinks=False)
            except OSError:  # a file that vanished mid-listing is skipped
                continue
            rel = "/".join(rel_parts)
            entry: dict[str, Any] = {
                "path": rel,
                "size": stat.st_size,
                "mtime": stat.st_mtime,
                "is_text": _is_text_filename(child.name),
                "preview": None,
                "title": (
                    _html_title(child) if child.suffix.lower() in (".html", ".htm") else None
                ),
            }
            if entry["is_text"] and stat.st_size <= _ARTIFACT_PREVIEW_BYTES * 4:
                try:
                    preview = child.read_text(encoding="utf-8", errors="replace")
                    if len(preview) > _ARTIFACT_PREVIEW_BYTES:
                        preview = preview[:_ARTIFACT_PREVIEW_BYTES] + "\n…"
                    entry["preview"] = preview
                except OSError:  # an unreadable file just shows no preview
                    pass
            files.append(entry)
            if len(files) >= _ARTIFACT_MAX_LISTING:
                break
    except OSError as exc:
        logger.warning("outputs: artifact scan failed for %s: %s", target, exc)
        raise HTTPException(status_code=500, detail=f"artifact listing failed: {exc}") from exc

    files.sort(key=lambda f: f["mtime"], reverse=True)
    return {"files": files}


@router.get("/{slug}/files/{path:path}/raw")
async def get_output_artifact_raw(slug: str, path: str, request: Request) -> dict[str, Any]:
    """Return the full UTF-8 decoded contents of a single artifact file.

    Sandboxed to `<outputs_root>/<slug>/`. Returns JSON `{path, size,
    text, truncated}`. Binary files are flagged via `is_text=false` in the
    listing endpoint; calling this on a non-text file returns a base64
    placeholder rather than raw bytes (UI can't render anyway).
    """
    base = _resolve_output_dir(request, slug)
    target = (base / path).resolve()
    try:
        rel_parts = target.relative_to(base).parts
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="path escapes session dir") from exc
    # Defense-in-depth: serve ONLY genuine deliverables, mirroring the listing
    # endpoint's `_is_deliverable_relpath` allowlist. The listing no longer
    # surfaces claude_config/.codex/diff/log paths, so the UI never links to
    # them — but a crafted or stale path must not be able to fetch the isolated
    # CLAUDE_CONFIG_DIR's session / .claude.json contents either. 404 (not 403)
    # so the endpoint doesn't confirm the scaffolding file even exists.
    if not _is_deliverable_relpath(rel_parts):
        raise HTTPException(status_code=404, detail=f"unknown file: {path}")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"unknown file: {path}")

    try:
        size = target.stat().st_size
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"stat failed: {exc}") from exc

    # 1 MiB hard ceiling on inline text fetch — anything bigger should be
    # opened on the desktop (the UI offers that path).
    max_inline = 1_048_576
    truncated = size > max_inline
    try:
        if _is_text_filename(target.name):
            text = target.read_text(encoding="utf-8", errors="replace")[:max_inline]
        else:
            text = f"<binary file, {size} bytes — open on desktop>"
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"read failed: {exc}") from exc
    return {
        "path": path,
        "size": size,
        "text": text,
        "truncated": truncated,
    }


@router.get("/{slug}/files/{path:path}/download")
async def download_output_artifact(
    slug: str, path: str, request: Request, disposition: str = "attachment", preview: str = ""
) -> Response:
    """Serve a single artifact file for download or inline viewing.

    ``disposition=attachment`` (default) → browser saves to Downloads;
    ``disposition=inline`` → browser renders natively (PDF/HTML/image/text).
    Inline chat tiles may request a bounded raster copy with preview=chat.
    Otherwise stream the original (no 1 MiB inline ceiling). Apply the deliverable
    allowlist in ``_resolve_artifact_target``.
    """
    if disposition not in ("attachment", "inline"):
        disposition = "attachment"
    target = await asyncio.to_thread(_resolve_artifact_target, request, slug, path)
    media_type, _ = mimetypes.guess_type(target.name)
    headers = {"X-Content-Type-Options": "nosniff"}
    # Chat media archives are content-addressed (SHA-256 of scope + bytes), so
    # once written they are immutable and can be served straight from browser cache.
    if slug.startswith("chat-media-"):
        headers["Cache-Control"] = "private, max-age=31536000, immutable"
    # A worker-written file rendered inline lives in the app origin, so every
    # inline response gets the sandboxing no-script CSP the /view route uses.
    # A list of "active" types is a trap: XHTML, XML with an XHTML namespace
    # and future formats all run script too. The one exception is PDF: the
    # browser's PDF viewer is a plugin, plugins never load in a sandboxed
    # document, and the viewer renders out of the app origin anyway.
    if disposition == "inline" and media_type not in _INLINE_PLUGIN_TYPES:
        headers["Content-Security-Policy"] = VIEW_HEADER_CSP
    if disposition == "inline" and preview == "chat" and "range" not in request.headers:
        from dodaios.ui.web.chat_thumbnail import thumbnail

        small = await thumbnail(slug, target)
        if small is not None:
            data, mime = small
            headers["Cache-Control"] = "private, max-age=31536000, immutable"
            headers["Content-Disposition"] = "inline"
            return Response(data, media_type=mime, headers=headers)
    return FileResponse(
        target,
        media_type=media_type or "application/octet-stream",
        filename=target.name,
        content_disposition_type=disposition,
        headers=headers,
    )


# GET and HEAD: the Artifacts section probes this route with a HEAD request
# before framing the page (an older backend without the route falls back to the
# no-script inline download). FastAPI registers only GET for ``@router.get``, so
# the probe used to answer 405 on every backend and the fallback ALWAYS won —
# the page's own scripts never ran. FileResponse sends headers only for HEAD.
# Two registrations, not one ``methods=["GET", "HEAD"]`` route: FastAPI gives
# both methods of a single route the same operationId, which makes the
# published OpenAPI document invalid for client generators.
@router.get("/{slug}/files/{path:path}/page")
@router.head("/{slug}/files/{path:path}/page", include_in_schema=False)
async def serve_artifact_page(slug: str, path: str, request: Request) -> Response:
    """Serve an HTML deliverable as an ARTIFACT PAGE — scripts run, nothing is loaded.

    The Artifacts section frames the file from here inside an iframe with
    ``sandbox="allow-scripts"`` (no ``allow-same-origin``): the page's own
    JavaScript runs, so a dashboard filters and a chart draws, while the
    opaque origin plus :data:`ARTIFACT_PAGE_CSP` keep it from the app, the
    user's files and loads from the network (``STAYS_HERE`` has what is left).
    Only ``.html``/``.htm`` are served this way; everything else keeps the
    inline-download path and its no-script policy.
    """
    target = _resolve_artifact_target(request, slug, path)
    if target.suffix.lower() not in (".html", ".htm"):
        raise HTTPException(status_code=415, detail="only an HTML deliverable is an artifact page")
    if REPORT_SLUG_INFIX in slug:
        # A report written before the current page look is laid out again from
        # its own Markdown the first time it is opened; nothing else is touched.
        await asyncio.to_thread(restyle_if_dated, target)
    policy = ARTIFACT_PAGE_CSP
    if NODE_SLUG_INFIX in slug:
        # A clip's page plays its videos from this server's /clip-media/.
        from dodaios.ui.web.clip_routes import clip_page_csp

        policy = clip_page_csp(request)
    try:
        page = await asyncio.to_thread(target.read_bytes)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"read failed: {exc}") from exc
    utf16 = {codecs.BOM_UTF16_LE: "utf-16-le", codecs.BOM_UTF16_BE: "utf-16-be"}
    return HTMLResponse(
        page + PAGE_LINKS_SCRIPT.encode(utf16.get(page[:2], "utf-8")),
        headers={
            **STAYS_HERE,
            "Content-Disposition": f"inline; filename*=utf-8''{quote(target.name)}",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": policy,
            # A page is edited by revision, not cached across versions: the
            # same filename can hold a newer page a minute later.
            "Cache-Control": "no-store",
        },
    )


@router.get("/leave", include_in_schema=False)
def leave_artifact_page(
    request: Request, to: str = Query(pattern=r"(?i)^https?://\S+$"), key: str = ""
) -> HTMLResponse:
    """The way out for a web link in an artifact page that has a tab of its own."""
    return leave_page(request, to, key)


@router.get("/{slug}/files/{path:path}/view")
async def view_output_artifact(slug: str, path: str, request: Request) -> HTMLResponse:
    """Render a text/markdown artifact as a standalone styled HTML page.

    Markdown is rendered to HTML; other text is shown escaped in <pre>. Carries a
    strict no-script CSP so artifact content can't execute JS in the app origin.
    The frontend only routes text/markdown here (binaries use /download?inline).
    """
    target = _resolve_artifact_target(request, slug, path)
    try:
        size = target.stat().st_size
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"stat failed: {exc}") from exc
    if size > _VIEW_MAX_BYTES:
        raise HTTPException(
            status_code=413,
            detail="file too large for browser view — use download",
        )
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"read failed: {exc}") from exc
    return HTMLResponse(
        # `?theme=` is what the Artifacts stage appends so the page follows
        # the app's theme rather than the OS's; absent = OS preference.
        render_artifact_html(target.name, text, theme=request.query_params.get("theme")),
        headers={
            "Content-Security-Policy": VIEW_HEADER_CSP,
            "X-Content-Type-Options": "nosniff",
        },
    )


class ShareBody(BaseModel):
    """What to hand to the share sheet: the file itself, or a page as PDF / PNG."""

    format: Literal["file", "pdf", "png"] = "file"
    #: The name the shared file carries (the artifact's title); the file's own
    #: name when empty.
    title: str = ""
    #: The theme a page picture is drawn in; a PDF is always light (paper).
    theme: Literal["light", "dark"] = "light"


@router.post("/{slug}/files/{path:path}/share")
async def share_output_artifact(
    slug: str, path: str, body: ShareBody, request: Request
) -> dict[str, Any]:
    """Stage an artifact for sharing and say where the staged file is.

    Nothing is uploaded or published: the staged copy sits in a private temp
    folder (``artifact_share.share_folder``) until the person shares it from
    the OS share sheet or downloads it through ``url``. ``path`` (the staged
    file on disk, for the desktop window's native share bridge) is only
    reported on a local desktop run; a headless server's paths mean nothing
    to the person's own machine.
    """
    from dodaios.ui.web import artifact_share  # noqa: PLC0415 — only on demand

    target = _resolve_artifact_target(request, slug, path)
    title = body.title.strip() or target.stem
    if body.format == "file":
        try:
            token, staged = await asyncio.to_thread(artifact_share.stage_copy, target, title)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"could not stage the file: {exc}") from exc
    else:
        if target.suffix.lower() not in (".html", ".htm"):
            raise HTTPException(
                status_code=415, detail="only a page can be shared as PDF or picture"
            )
        if REPORT_SLUG_INFIX in slug:
            await asyncio.to_thread(restyle_if_dated, target)
        theme = "light" if body.format == "pdf" else body.theme
        try:
            token, staged = await asyncio.to_thread(
                artifact_share.export_page, target, title, body.format, theme
            )
        except artifact_share.ShareExportError as exc:
            logger.warning("outputs: %s export of %s failed: %s", body.format, target.name, exc)
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"could not stage the file: {exc}") from exc
    native = bool(getattr(request.app.state, "native_file_actions", False))
    return {
        "name": staged.name,
        "url": f"/api/outputs/shared/{token}/{quote(staged.name)}",
        "path": str(staged) if native else None,
    }


@router.get("/shared/{token}/{name}")
async def download_shared_artifact(token: str, name: str) -> FileResponse:
    """Serve a file staged by the share route, as a download."""
    from dodaios.ui.web import artifact_share  # noqa: PLC0415 — only on demand

    target = artifact_share.staged_file(token, name)
    if target is None:
        raise HTTPException(status_code=404, detail="unknown shared file")
    media_type, _ = mimetypes.guess_type(target.name)
    return FileResponse(
        target,
        media_type=media_type or "application/octet-stream",
        filename=target.name,
        content_disposition_type="attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.post("/{slug}/files/{path:path}/reveal")
async def reveal_output_artifact(slug: str, path: str, request: Request) -> dict[str, Any]:
    """Open the OS file manager with the artifact selected. Local desktop only."""
    if not getattr(request.app.state, "native_file_actions", False):
        raise HTTPException(status_code=404, detail="native file actions unavailable")
    target = _resolve_artifact_target(request, slug, path)
    from dodaios.platform import open_path

    opened = await asyncio.to_thread(open_path.reveal_in_folder, target)
    return {"opened": bool(opened), "path": str(target)}


@router.post("/{slug}/files/{path:path}/open-native")
async def open_output_artifact_native(slug: str, path: str, request: Request) -> dict[str, Any]:
    """Open the artifact with the OS default application. Local desktop only."""
    if not getattr(request.app.state, "native_file_actions", False):
        raise HTTPException(status_code=404, detail="native file actions unavailable")
    target = _resolve_artifact_target(request, slug, path)
    from dodaios.platform import open_path

    # A worker-written deliverable that could run code is shown in its folder.
    program = await asyncio.to_thread(open_path.is_program_like, target)
    launcher = open_path.reveal_in_folder if program else open_path.open_file
    opened = await asyncio.to_thread(launcher, target)
    return {"opened": bool(opened), "path": str(target)}


# --- "Open with" chooser ----------------------------------------------------
# The user picks which app opens an artifact (an editor like VS Code, the OS
# default app, or a browser). Every launch resolves the app to an absolute
# executable and starts a real subprocess (open_path.open_file/open_file_with)
# — NOT os.startfile(bare_name), which is a silent ShellExecute no-op from the
# pythonw background server (the "open button does nothing" root cause).

# Curated editor candidates shown in the chooser, in priority order. The id is
# the voice/app alias the cross-platform resolver understands; the label is the
# English display name (the frontend localises the structural pieces).
_OPENER_EDITORS: list[tuple[str, str]] = [
    ("code", "VS Code"),
    ("cursor", "Cursor"),
    ("subl", "Sublime Text"),
    ("notepad++", "Notepad++"),
    ("zed", "Zed"),
    ("windsurf", "Windsurf"),
]

# Browsers tried, in order, for the "browser" opener (first installed wins).
_BROWSER_CANDIDATES: tuple[str, ...] = (
    "chrome",
    "msedge",
    "firefox",
    "brave",
    "opera",
    "vivaldi",
)


def _known_opener_ids() -> set[str]:
    """The closed set of opener ids the server will launch — the security
    boundary. A client may only pick one of these, never a raw executable path,
    so an ``open-with`` request can't turn into arbitrary code execution."""
    return {"default", "browser"} | {oid for oid, _ in _OPENER_EDITORS}


def _macos_app_present(display_name: str) -> bool:
    """True if a macOS ``.app`` bundle with *display_name* exists. Best-effort —
    only consulted on darwin where the resolver yields an ``open_a`` target."""
    for base in ("/Applications", os.path.expanduser("~/Applications")):
        if os.path.isdir(os.path.join(base, f"{display_name}.app")):
            return True
    return False


def _editor_install_candidates(app_id: str) -> list[Path]:
    """The standard install locations of VS Code and Cursor on this OS.

    Checked before the generic resolver so the editor's own GUI executable is
    found even when its shell command is not on ``PATH`` (a GUI-launched
    backend often has a short ``PATH``) and so Windows launches ``Code.exe`` /
    ``Cursor.exe`` rather than the ``.cmd`` shim. macOS is not listed: its
    ``.app`` bundles resolve through ``open -a``.
    """
    plat = detect_platform()
    home = Path.home()
    if plat == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        program_dirs = [
            Path(value)
            for value in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"))
            if value
        ]
        if app_id == "code":
            return [
                base / "Microsoft VS Code" / "Code.exe"
                for base in (local / "Programs", *program_dirs)
            ]
        if app_id == "cursor":
            return [local / "Programs" / "cursor" / "Cursor.exe"] + [
                base / "Cursor" / "Cursor.exe" for base in program_dirs
            ]
        return []
    if plat == "linux":
        flatpak_bins = [
            Path("/var/lib/flatpak/exports/bin"),
            home / ".local" / "share" / "flatpak" / "exports" / "bin",
        ]
        if app_id == "code":
            return [
                Path("/usr/bin/code"),
                Path("/usr/share/code/code"),
                Path("/snap/bin/code"),
                *(base / "com.visualstudio.code" for base in flatpak_bins),
            ]
        if app_id == "cursor":
            appimages = sorted((home / "Applications").glob("[Cc]ursor*.AppImage"), reverse=True)
            return [
                Path("/usr/bin/cursor"),
                Path("/usr/share/cursor/cursor"),
                Path("/opt/Cursor/cursor"),
                Path("/opt/cursor/cursor"),
                home / ".local" / "bin" / "cursor",
                *appimages,
            ]
    return []


def _resolve_installed(app_id: str) -> tuple[str, str] | None:
    """Resolve *app_id* to a launch ``(kind, value)`` IFF it is actually
    installed, else None. Distinguishes a real resolution (executable / a
    Start-Menu ``.lnk`` / a present macOS ``.app``) from the resolver's
    raw-name ``startfile`` fallback, which just means "not found"."""
    from dodaios.plugins.tool.app_resolver import (
        launch_services_can_open,
        resolve_app_launch_target,
    )

    for candidate in _editor_install_candidates(app_id):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return ("executable", str(candidate))
    target = resolve_app_launch_target(app_id)
    if target.kind == "executable":
        return (target.kind, target.value)
    if target.kind == "startfile" and target.value.lower().endswith(".lnk"):
        return (target.kind, target.value)
    if target.kind == "open_a" and (
        _macos_app_present(target.value) or launch_services_can_open({target.value})
    ):
        return (target.kind, target.value)
    return None


def _resolve_browser_target() -> tuple[str, str] | None:
    """Resolve the first installed browser to a launch ``(kind, value)``, or
    None. Launching ``browser_exe <file>`` renders an HTML/PDF artifact in a
    real browser window without the WebView download trap or the strict CSP."""
    for cand in _BROWSER_CANDIDATES:
        resolved = _resolve_installed(cand)
        if resolved is not None:
            return resolved
    return None


def _resolve_opener(opener_id: str) -> tuple[str, str] | None:
    """Map an opener id to a launch ``(kind, value)``, or None if unavailable.

    ``default`` → the sentinel ``("default", "")`` (caller uses ``open_file``);
    ``browser`` → the first installed browser; an editor key → that editor iff
    installed. Unknown ids resolve to None."""
    if opener_id == "default":
        return ("default", "")
    if opener_id == "browser":
        return _resolve_browser_target()
    if opener_id in {oid for oid, _ in _OPENER_EDITORS}:
        return _resolve_installed(opener_id)
    return None


# Detecting the installed editors resolves each candidate, and a not-installed
# one walks the whole Start Menu tree (``_resolve_via_start_menu``) — far too
# slow to repeat on every chooser open. Recomputing it per request made the
# dialog flash "no apps detected" for a second until the scan finished. The
# installed-app set is stable for a session, so memoize with a short TTL; a
# freshly installed editor still appears within the window or after a restart.
_OPENERS_TTL_S = 300.0
_openers_cache: tuple[float, list[dict[str, str]]] | None = None


def _reset_openers_cache() -> None:
    """Drop the memoized opener list. For tests and warm-up; safe to call anytime."""
    global _openers_cache
    _openers_cache = None


def _available_openers() -> list[dict[str, str]]:
    """The openers actually launchable on this host, for the chooser dialog.

    Memoized per process (``_OPENERS_TTL_S``) because resolving each editor
    candidate can walk the Start Menu tree, which is too slow to redo on every
    dialog open.
    """
    global _openers_cache
    now = time.monotonic()
    cached = _openers_cache
    if cached is not None and now - cached[0] < _OPENERS_TTL_S:
        return cached[1]
    out: list[dict[str, str]] = [{"id": "default", "label": "System default app"}]
    if _resolve_browser_target() is not None:
        out.append({"id": "browser", "label": "Browser"})
    for oid, label in _OPENER_EDITORS:
        if _resolve_installed(oid) is not None:
            out.append({"id": oid, "label": label})
    _openers_cache = (now, out)
    return out


_FEATURED_EDITORS: tuple[str, ...] = ("code", "cursor")


def featured_editor_launchers() -> list[dict[str, Any]]:
    """Featured code editors (VS Code, Cursor) with install status.

    Another installed editor only stands in when neither featured editor is on
    this computer.
    """
    labels = dict(_OPENER_EDITORS)
    installed = [
        entry["id"] for entry in _available_openers() if entry["id"] in labels
    ]
    editors: list[dict[str, Any]] = [
        {"id": oid, "label": labels[oid], "installed": oid in installed}
        for oid in _FEATURED_EDITORS
    ]
    if not any(editor["installed"] for editor in editors):
        editors += [
            {"id": oid, "label": labels[oid], "installed": True}
            for oid in installed
            if oid not in _FEATURED_EDITORS
        ][:2]
    return editors


class OpenWithBody(BaseModel):
    opener: str


class PreferredOpenerBody(BaseModel):
    opener: str = ""


@router.get("/openers")
def list_openers(request: Request) -> dict[str, Any]:
    """List the apps that can open an artifact here (editors + default + browser).

    Empty on a headless VPS (no local desktop apps): the frontend then falls
    back to opening the render URL in the current browser tab.
    """
    if not getattr(request.app.state, "native_file_actions", False):
        return {"openers": []}
    return {"openers": _available_openers()}


@router.get("/preferred-opener")
def get_preferred_opener(request: Request) -> dict[str, Any]:
    """Return the remembered opener id (``""`` = ask via the chooser)."""
    cfg = getattr(request.app.state, "config", None)
    opener = ""
    if cfg is not None:
        opener = getattr(getattr(cfg, "ui", None), "preferred_opener", "") or ""
    return {"opener": opener}


@router.put("/preferred-opener")
def put_preferred_opener(body: PreferredOpenerBody, request: Request) -> dict[str, Any]:
    """Persist the remembered opener id (or ``""`` to clear it).

    Validated against the closed opener set — never a raw path. Persists to
    ``[ui] preferred_opener`` and hot-updates the in-memory config so the next
    open uses it without a restart.
    """
    opener = (body.opener or "").strip()
    if opener and opener not in _known_opener_ids():
        raise HTTPException(status_code=400, detail=f"unknown opener: {opener}")
    from dodaios.core import config_writer

    try:
        config_writer.set_preferred_opener(opener)
    except Exception as exc:  # noqa: BLE001
        logger.warning("preferred-opener persist failed: %s", exc)
    cfg = getattr(request.app.state, "config", None)
    ui = getattr(cfg, "ui", None) if cfg is not None else None
    if ui is not None:
        try:
            ui.preferred_opener = opener
        except Exception as exc:  # noqa: BLE001
            logger.debug("in-memory preferred_opener update skipped: %s", exc)
    return {"opener": opener}


@router.post("/{slug}/files/{path:path}/open-with")
async def open_artifact_with(
    slug: str, path: str, body: OpenWithBody, request: Request
) -> dict[str, Any]:
    """Open an artifact in the chosen app. Local desktop only.

    ``opener`` must be a known id (``default`` | ``browser`` | an editor key) —
    never a raw path, so this can't launch an arbitrary client-supplied binary.
    The app is resolved to an absolute executable and started via a real
    subprocess so a window actually appears.
    """
    if not getattr(request.app.state, "native_file_actions", False):
        raise HTTPException(status_code=404, detail="native file actions unavailable")
    opener = (body.opener or "").strip()
    if opener not in _known_opener_ids():
        raise HTTPException(status_code=400, detail=f"unknown opener: {opener}")
    target = _resolve_artifact_target(request, slug, path)
    resolved = _resolve_opener(opener)
    if resolved is None:
        raise HTTPException(status_code=409, detail=f"opener not available: {opener}")
    from dodaios.platform import open_path

    kind, value = resolved
    if kind == "default":
        opened = await asyncio.to_thread(open_path.open_file, target)
    else:
        opened = await asyncio.to_thread(open_path.open_file_with, target, kind, value)
    return {"opened": bool(opened), "opener": opener}


@router.post("/{slug}/open")
async def open_output(slug: str, request: Request) -> dict[str, Any]:
    """Open the session folder in the OS file explorer (Explorer/Finder/xdg).

    Best-effort, non-blocking — frontend ignores errors. Restricts the path
    inside `outputs_root` so a crafted slug can't open arbitrary folders.
    """
    target = _resolve_output_dir(request, slug)

    from dodaios.platform import open_path

    opened = await asyncio.to_thread(open_path.reveal_in_folder, target)
    if not opened:
        return {"opened": False, "path": str(target), "reason": "open failed"}
    return {"opened": True, "path": str(target)}


# --- Delete -----------------------------------------------------------------
# The Artifacts library's right-click "Delete". A card is either one artifact
# file or a whole run, so there are two routes. Both refuse a run that is still
# working (its worker may be writing into the very folder) and both stay inside
# the same sandbox as every other route here: a slug resolves inside an outputs
# root, a file path must be a genuine deliverable.


async def _run_is_live(request: Request, slug: str) -> bool:
    """True while the mission behind ``slug`` has not reached a terminal state.

    Only ``mission_<short>`` dirs map to a mission row; any other run (a
    standalone visualisation) finished the moment its folder existed. Without
    a mission manager nothing can be running. A failing lookup raises 503: we
    cannot prove the worker is done, so we do not pull the folder from under it.
    """
    prefix = _mission_id_prefix_for_dir(slug)
    mgr = getattr(request.app.state, "mission_manager", None)
    if prefix is None or mgr is None:
        return False
    try:
        cur = await mgr.store.conn.execute(
            "SELECT state FROM missions WHERE id LIKE ? ORDER BY updated_ms DESC LIMIT 1",
            (f"{prefix}%",),
        )
        row = await cur.fetchone()
        await cur.close()
    except Exception as exc:  # noqa: BLE001 - any DB failure means "cannot confirm"
        logger.warning("outputs: liveness lookup failed for %s: %s", slug, exc)
        raise HTTPException(
            status_code=503, detail="could not confirm the run has finished"
        ) from exc
    return row is not None and str(row[0]) not in _TERMINAL_STATE_VALUES


def _force_rmtree(path: Path) -> None:
    """``shutil.rmtree`` that also removes read-only files.

    Workers leave read-only files behind (git objects, copied installers); on
    Windows a plain rmtree stops at the first one with "Access is denied".
    Clearing the read-only bit and retrying is the documented recipe.
    """
    import shutil
    import stat
    import sys

    def _retry(func: Any, target: str, _exc: object) -> None:
        os.chmod(target, stat.S_IWRITE)
        func(target)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_retry)
    else:
        shutil.rmtree(path, onerror=_retry)


def _delete_run_dirs(request: Request, slug: str) -> int:
    """Remove ``slug`` from every readable outputs root; return how many went.

    Every root, not only the canonical one: a retained legacy copy of the same
    slug would otherwise surface again on the next listing.
    """
    removed = 0
    for candidate_root in _outputs_roots(request):
        root = candidate_root.resolve()
        target = (root / slug).resolve()
        if target == root or not target.is_relative_to(root) or not target.is_dir():
            continue
        _force_rmtree(target)
        removed += 1
    return removed


def _prune_empty_parents(start: Path, stop: Path) -> None:
    """Remove now-empty folders from ``start`` up to (not including) ``stop``."""
    current = start
    while current != stop and current.is_relative_to(stop):
        try:
            current.rmdir()
        except OSError:  # a non-empty or locked folder ends the sweep
            return
        current = current.parent


@router.delete("/{slug}")
async def delete_output(slug: str, request: Request) -> dict[str, Any]:
    """Delete a whole run: its folder and everything it produced."""
    _resolve_output_dir(request, slug)
    if await _run_is_live(request, slug):
        raise HTTPException(status_code=409, detail="run is still working")
    try:
        removed = await asyncio.to_thread(_delete_run_dirs, request, slug)
    except OSError as exc:
        logger.warning("outputs: deleting run %s failed: %s", slug, exc)
        raise HTTPException(status_code=500, detail=f"delete failed: {exc}") from exc
    request.app.state.output_listing = None
    logger.info("outputs: deleted run %s (%d folder(s))", slug, removed)
    return {"deleted": "run", "slug": slug}


@router.delete("/{slug}/files/{path:path}")
async def delete_output_artifact(slug: str, path: str, request: Request) -> dict[str, Any]:
    """Delete one artifact file.

    When that was the run's last deliverable the whole run goes with it: a run
    with nothing left to show would come back as an empty "Output" card, which
    is not what deleting the card the user right-clicked means.
    """
    target = _resolve_artifact_target(request, slug, path)
    if await _run_is_live(request, slug):
        raise HTTPException(status_code=409, detail="run is still working")
    base = _resolve_output_dir(request, slug)
    rel_parts = target.relative_to(base).parts
    # tasks/<id>/artifacts/files — the deliverable root this file sits under.
    files_root = base.joinpath(*rel_parts[:4])

    def _delete() -> str:
        target.unlink()
        _prune_empty_parents(target.parent, files_root)
        if _count_before_delete(base) == 0:
            _delete_run_dirs(request, slug)
            return "run"
        return "file"

    try:
        deleted = await asyncio.to_thread(_delete)
    except OSError as exc:
        logger.warning("outputs: deleting %s/%s failed: %s", slug, path, exc)
        raise HTTPException(status_code=500, detail=f"delete failed: {exc}") from exc
    request.app.state.output_listing = None
    logger.info("outputs: deleted %s/%s (%s)", slug, path, deleted)
    return {"deleted": deleted, "slug": slug, "path": path}
