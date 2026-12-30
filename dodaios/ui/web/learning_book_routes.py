"""REST route of the learning book (docs/learning-book.md).

One endpoint::

    GET /api/learning-book    What the four learning loops learned and changed,
                              in one shape, in two tracks, paged by time

It only reads. Each loop is read through the read path its own page already
uses, and a loop that is not running or cannot be read is named in the answer
instead of failing it. "Take back", "Lock" and each loop's stop stay the
loops' own routes: an entry names the route, the page calls it.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Query, Request

from dodaios.core.swr_cache import SwrCache
from dodaios.learning_book import PAGE_SIZE, LoopRead, build, loops
from dodaios.learning_book.book import MAX_PAGE_SIZE, Reader

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/learning-book", tags=["learning-book"])

_BOOK_SWR: SwrCache[tuple[Any, ...], dict[str, Any]] = SwrCache(
    maxsize=32, name="learning-book"
)
_BOOK_STALE_S = 20.0
_BOOK_EXPIRE_S = 600.0

#: Changes the book reads from the learning ledger, and memories from the vault.
#: The profile page shows the newest 12 changes; the book pages further back,
#: and 200 of each cover months of reviews.
_MEMORY_ROWS: Final = 200
#: How much of a learning-ledger file the book reads. The ledger rotates past
#: 256 KB (``notebook._LEDGER_MAX_BYTES``), so twice that is the whole file.
_LEDGER_BYTES: Final = 512 * 1024
#: Rows of the vault's audit log read to find the memories it lists. Pins,
#: labels, pauses and imports share the log, so five rows per listed memory.
_VAULT_AUDIT_ROWS: Final = 5 * _MEMORY_ROWS
#: Builds read from the ledger: the page size of ``GET /api/self-build`` itself.
_BUILD_ROWS: Final = 200
#: Changes taken back the book reads: the 200 taken back most recently.
_CHANGE_ROWS: Final = 200
#: Lessons read from ``folio.db``. Folio's page shows 40; the book pages further.
_LESSON_ROWS: Final = 200
#: And the lessons Folio archived last, however old: a lesson is archived only after many
#: runs with it, so the newest lessons seldom hold one.
_ARCHIVED_LESSON_ROWS: Final = 50

#: Vault audit actions that write a memory, and the one that ends it in place.
_WRITES: Final = frozenset({"add", "supersede"})
_ENDS: Final = "invalidate"


def _ledger_changes(folder: Path | None) -> list[dict[str, Any]]:
    """The learning ledger's newest :data:`_MEMORY_ROWS` changes as it wrote them, newest first.

    The ledger keeps one earlier file when it rotates; it holds the rest when the
    current file is young, so the book does not lose its history at a rotation.
    A quote is shortened as the profile shortens it.
    """
    from . import soul_routes

    changes: list[dict[str, Any]] = []
    for earlier in (False, True):
        for record in soul_routes._ledger_lines(folder, tail_bytes=_LEDGER_BYTES, earlier=earlier):
            if record.get("operation") == "review":
                continue  # a model call, not a change
            changes.append({**record, "evidence": _quote(record.get("evidence"))})
            if len(changes) >= _MEMORY_ROWS:
                return changes
    return changes


def _quote(value: Any) -> str:
    from . import soul_routes

    words = str(value or "")
    limit = soul_routes._EVIDENCE_CHARS
    return words if len(words) <= limit else words[: limit - 1].rstrip() + "…"


def _audited(vault: Any) -> tuple[list[str], dict[str, str]]:
    """The memory ids the vault's newest audit rows name, the newest row's first,
    and when the vault recorded the end of those whose end it read.

    A memory is named by the row that wrote it (``add``, ``supersede``) and by the
    row that ended it (``invalidate``, or the ``supersede`` that replaced it), so
    one learned long ago and ended lately is named too.
    """
    order: dict[str, None] = {}
    ended_at: dict[str, str] = {}
    for row in vault.audit_log(limit=_VAULT_AUDIT_ROWS):
        action, memory_id, at = (str(row.get(key) or "") for key in ("action", "memory_id", "at"))
        detail = row.get("detail")
        named: list[str] = []
        if action in _WRITES or action == _ENDS:
            named.append(memory_id)
        if action == _ENDS:
            ended_at.setdefault(memory_id, at)
        if action == "supersede" and isinstance(detail, dict):
            replaced = str(detail.get("replaces") or "")
            named.append(replaced)
            ended_at.setdefault(replaced, at)
        order.update((name, None) for name in named if name and name not in order)
    return list(order), ended_at


def _vault_row(memory: Any, now: str, ended_at: str) -> dict[str, Any]:
    """One memory as the book reads it: its state is the vault's own (``Memory.is_current``).

    It ended when the vault recorded that (``ended_at``), or, with no such row
    read, at the end it was given.
    """
    from dodaios.memory.vault import pages

    current = memory.is_current(now)
    return {
        "id": memory.id,
        "text": memory.text,
        "target": pages.page_of(memory),
        "recorded_at": memory.recorded_at,
        "current": current,
        "ended_at": None if current else ended_at or memory.expired_at or memory.valid_to,
        "evidence": _quote(memory.source.get("evidence")),
        "via": str(memory.source.get("via") or ""),
        # A lesson or a how-to the assistant keeps for itself (``memory.vault.lessons``).
        "note": str(memory.source.get("note") or ""),
    }


def _vault_rows(
    vault: Any, ids: list[str], ended_at: dict[str, str], *, limit: int | None = None
) -> list[dict[str, Any]]:
    """The learned memories of ``ids`` in that order, ``limit`` at most.

    Copies the vault imported from another store were not learned and are left
    out, as on the profile.
    """
    now = vault.now()
    out: list[dict[str, Any]] = []
    for memory_id in ids:
        memory = vault.get(memory_id)
        if memory is None or memory.origin == "imported":
            continue  # forgotten since, or copied in from another store
        out.append(_vault_row(memory, now, ended_at.get(memory_id, "")))
        if limit is not None and len(out) >= limit:
            break
    return out


def _vault_memories(vault: Any) -> list[dict[str, Any]]:
    """The learned memories the vault's newest audit rows name, :data:`_MEMORY_ROWS` at most."""
    ids, ended_at = _audited(vault)
    return _vault_rows(vault, ids, ended_at, limit=_MEMORY_ROWS)


def _how_tos(vault: Any, listed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every how-to the vault holds in effect that ``listed`` does not hold yet.

    A how-to rides in prompts for months, long after newer memories pushed it out
    of the audit window, so the memory lists all it holds current, read in one
    query of the current procedural memories.
    """
    from dodaios.memory.vault import lessons

    known = {row["id"] for row in listed}
    now = vault.now()
    return [
        _vault_row(memory, now, "")
        for memory in lessons.current_notes(vault, lessons.HOW_TO)
        if memory.id not in known and memory.origin != "imported"
    ]


def _memory(request: Request) -> Reader | None:
    from dodaios.memory.learning import notebook as notebook_module
    from dodaios.memory.vault import runtime as vault_runtime

    from . import soul_routes

    folder = soul_routes._notebook_folder(soul_routes._config(request))
    vault = vault_runtime.active()
    if folder is None and vault is None:
        return None  # neither the notebooks nor the vault exist in this session

    def by_id(ids: list[str]) -> list[dict[str, Any]]:
        # A note the registry took back, older than the audit window. Without its audit
        # row it is dated by the end the vault gave it: when it was taken back or replaced.
        return loops.vault_memories(_vault_rows(vault, ids, {}))

    def read() -> LoopRead:
        memories = [] if vault is None else _vault_memories(vault)
        found = loops.memory(
            {
                "running": notebook_module.active() is not None,
                # The Memory page's "Pause learning": a review then writes nothing.
                "paused": None if vault is None else vault.learning_paused_until() is not None,
                "memories": memories + ([] if vault is None else _how_tos(vault, memories)),
                "ledger": _ledger_changes(folder),
            }
        )
        if vault is not None:
            found.lookup = by_id
        return found

    return read


def _self_build(request: Request) -> Reader | None:
    from dodaios.self_build import current as current_service

    service = getattr(request.app.state, "self_build", None) or current_service()
    if service is None:
        return None

    def read() -> LoopRead:
        builds = [row.to_json() for row in service.ledger.list(limit=_BUILD_ROWS)]
        return loops.self_build({"builds": builds, "status": service.status()})

    return read


def _taken_back(night: Any) -> list[dict[str, Any]]:
    """The changes taken back most recently, each as the Self-improvement page's own row.

    Read by their state, newest move first, so a change taken back today is
    there however many rows the registry wrote since it was made. Each keeps the
    evidence the registry holds for it (what let it in, its second measurement)
    and says when it was taken back and by whom (the registry's last move).
    """
    from dodaios.rsi import overview
    from dodaios.self_change.surfaces import State

    registry = night.registry
    locks = registry.lock_snapshot()
    rows: list[dict[str, Any]] = []
    for change in registry.store.list(states=(State.REVERTED,), limit=_CHANGE_ROWS, by_move=True):
        moves = [
            m for m in registry.store.history(change.id) if m.get("dst") == State.REVERTED.value
        ]
        last = moves[-1] if moves else {}
        rows.append(
            {
                **overview._change(night, change, None, locks),
                "taken_back_ms": int(last.get("ts_ms") or change.updated_ms),
                "taken_back_by": str(last.get("actor") or ""),
            }
        )
    return rows


def _self_improvement(request: Request) -> Reader | None:
    from dodaios.rsi import overview

    service = getattr(request.app.state, "self_improvement", None)
    if service is None:
        return None

    def read() -> LoopRead:
        night = service.night
        return loops.self_improvement(
            {
                "overview": overview.build(night, chat_db=getattr(service, "chat_db", None)),
                "taken_back": _taken_back(night),
            }
        )

    return read


def _folio(request: Request) -> Reader | None:
    from dodaios.folio import checks
    from dodaios.folio import current as current_folio

    folio = getattr(request.app.state, "folio", None) or current_folio()
    if folio is None:
        return None

    def read() -> LoopRead:
        store = folio.store
        return loops.folio(
            {
                "paused": folio.paused(),
                "first_visit": not folio.confirmed(),
                "lessons": store.lessons(limit=_LESSON_ROWS, archived=_ARCHIVED_LESSON_ROWS),
                "checks": [
                    {**checks.to_json(check), "created_ms": getattr(check, "created_ms", 0)}
                    for check in store.checks()
                ],
                "projects": {p.key: p.name for p in store.projects(include_gone=True)},
            }
        )

    return read


def readers(request: Request) -> dict[str, Reader | None]:
    """How each loop is read in the running app; ``None`` for one that is not running."""
    found: dict[str, Reader | None] = {}
    for name, make in (
        (loops.MEMORY, _memory),
        (loops.SELF_BUILD, _self_build),
        (loops.SELF_IMPROVEMENT, _self_improvement),
        (loops.FOLIO, _folio),
    ):
        try:
            found[name] = make(request)
        except Exception:  # noqa: BLE001  # broad-except: a loop that cannot even be found is unreadable, not a failed page
            log.warning("learning book: the %s loop could not be reached", name, exc_info=True)
            found[name] = None
    return found


def _path_stat(path: Any) -> tuple[int, int]:
    if not path:
        return (0, 0)
    try:
        st = Path(path).stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:  # missing file yields empty stat
        return (0, 0)


def _sqlite_store_sig(obj: Any, conn_attr: str, path_attr: str) -> tuple[Any, ...]:
    if obj is None:
        return ()
    conn = getattr(obj, conn_attr, None)
    changes = 0
    if conn is not None:
        try:
            changes = int(getattr(conn, "total_changes", 0))
        except (TypeError, ValueError, RuntimeError):  # closed or fake conn
            changes = 0
    raw_path = getattr(obj, path_attr, None)
    if raw_path and str(raw_path) != ":memory:":
        p = Path(raw_path)
        return (id(obj), changes, _path_stat(p), _path_stat(Path(f"{p}-wal")))
    return (id(obj), changes)


def _book_cache_key(
    request: Request,
    since_ms: int | None,
    before_ms: int | None,
    track: str | None,
    loop: str | None,
    limit: int,
) -> tuple[Any, ...]:
    from dodaios.folio import current as current_folio
    from dodaios.memory.learning import notebook as notebook_module
    from dodaios.memory.vault import runtime as vault_runtime
    from dodaios.self_build import current as current_service

    from . import soul_routes

    vault = vault_runtime.active()
    folder = soul_routes._notebook_folder(soul_routes._config(request))
    ledger_sig = (
        (
            str(folder),
            _path_stat(Path(folder) / notebook_module.LEDGER_NAME),
            _path_stat(Path(folder) / f"{notebook_module.LEDGER_NAME}.1"),
        )
        if folder is not None
        else None
    )
    sb = getattr(request.app.state, "self_build", None) or current_service()
    sb_paused = None
    if sb is not None and callable(getattr(sb, "status", None)):
        try:
            sb_paused = sb.status().get("paused")
        except (OSError, RuntimeError, ValueError, AttributeError) as exc:
            log.debug("learning book: self_build status sig unavailable: %s", exc)
            sb_paused = None
    si = getattr(request.app.state, "self_improvement", None)
    si_night = getattr(si, "night", None)
    si_store = getattr(getattr(si_night, "registry", None), "store", None)
    # Self-improvement keeps the person's stop in ``bench.db`` (``Night.pause``), not in
    # the registry; the app writes it through this one connection, which keeps no path.
    si_bench = getattr(getattr(si_night, "bench", None), "_db", None)
    si_locks: tuple[Any, ...] = ()
    si_reg = getattr(si_night, "registry", None)
    if si_reg is not None and callable(getattr(si_reg, "lock_snapshot", None)):
        try:
            si_locks = tuple(sorted(si_reg.lock_snapshot().items()))
        except (OSError, RuntimeError, ValueError, AttributeError, TypeError) as exc:
            log.debug("learning book: self_improvement lock sig unavailable: %s", exc)
            si_locks = ()
    folio = getattr(request.app.state, "folio", None) or current_folio()
    folio_store = getattr(folio, "store", None)
    return (
        since_ms,
        before_ms,
        track,
        loop,
        limit,
        _VAULT_AUDIT_ROWS,
        _sqlite_store_sig(vault, "_db", "path"),
        id(notebook_module.active()),
        ledger_sig,
        id(sb),
        _sqlite_store_sig(getattr(sb, "ledger", None), "_conn", "_path"),
        sb_paused,
        id(si),
        _sqlite_store_sig(si_store, "_conn", "_path"),
        _sqlite_store_sig(si_bench, "conn", ""),
        getattr(si, "halted", None),
        si_locks,
        id(folio),
        # Lessons, checks, projects and both switches all live in ``folio.db``.
        _sqlite_store_sig(folio_store, "_conn", "_path"),
    )


@router.get("")
async def get_book(
    request: Request,
    since_ms: Annotated[int | None, Query(ge=0)] = None,
    before_ms: Annotated[int | None, Query(ge=0)] = None,
    track: Literal["learned", "changed"] | None = None,
    loop: Literal["memory", "folio", "self_build", "self_improvement"] | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = PAGE_SIZE,
) -> dict[str, Any]:
    cache_key = _book_cache_key(request, since_ms, before_ms, track, loop, limit)

    def _compute() -> dict[str, Any]:
        found = readers(request)
        return build(
            found,
            since_ms=since_ms,
            before_ms=before_ms,
            limit=limit,
            track=track,
            loop=loop,
        )

    answer = await _BOOK_SWR.get_or_compute_async(
        cache_key,
        _compute,
        stale_after_s=_BOOK_STALE_S,
        hard_expire_s=_BOOK_EXPIRE_S,
    )
    # A cached answer is the same book; its rows' times are read against this request's clock.
    return {**answer, "now_ms": int(time.time() * 1000)}
