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

import asyncio
import logging
from pathlib import Path
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Query, Request

from dodaios.learning_book import PAGE_SIZE, LoopRead, build, loops
from dodaios.learning_book.book import MAX_PAGE_SIZE, Reader

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/learning-book", tags=["learning-book"])

#: Changes the book reads from the learning ledger, and again from the vault's
#: audit log. The profile page shows the newest 12; the book pages further
#: back, and 200 of each cover months of reviews.
_MEMORY_ROWS: Final = 200
#: How much of a learning-ledger file the book reads. The ledger rotates past
#: 256 KB (``notebook._LEDGER_MAX_BYTES``), so twice that is the whole file.
_LEDGER_BYTES: Final = 512 * 1024
#: Builds read from the ledger: the page size of ``GET /api/self-build`` itself.
_BUILD_ROWS: Final = 200
#: Registry rows read to find what was taken back (the registry's own default).
_CHANGE_ROWS: Final = 200
#: Lessons read from ``folio.db``. Folio's page shows 40; the book pages further.
_LESSON_ROWS: Final = 200


def _notebook_changes(folder: Path | None) -> list[dict[str, Any]]:
    """The learning ledger's newest :data:`_MEMORY_ROWS` changes, newest first.

    The ledger keeps one earlier file when it rotates; it holds the rest when the
    current file is young, so the book does not lose its history at a rotation.
    """
    from . import soul_routes

    changes = soul_routes._activity(
        soul_routes._ledger_lines(folder, tail_bytes=_LEDGER_BYTES), limit=_MEMORY_ROWS
    )
    left = _MEMORY_ROWS - len(changes)
    if left > 0:
        earlier = soul_routes._ledger_lines(folder, tail_bytes=_LEDGER_BYTES, earlier=True)
        changes += soul_routes._activity(earlier, limit=left)
    return changes


def _memory(request: Request) -> Reader | None:
    from dodaios.memory.learning import notebook as notebook_module
    from dodaios.memory.vault import pages
    from dodaios.memory.vault import runtime as vault_runtime

    from . import soul_routes

    folder = soul_routes._notebook_folder(soul_routes._config(request))
    vault = vault_runtime.active()
    if folder is None and vault is None:
        return None  # neither the notebooks nor the vault exist in this session

    def read() -> LoopRead:
        activity = _notebook_changes(folder)
        if vault is not None:
            activity = activity + pages.activity(vault, limit=_MEMORY_ROWS)
        running = notebook_module.active() is not None
        return loops.memory({"running": running, "activity": activity})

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


def _self_improvement(request: Request) -> Reader | None:
    from dodaios.rsi import overview

    service = getattr(request.app.state, "self_improvement", None)
    if service is None:
        return None

    def read() -> LoopRead:
        night = service.night
        store = night.registry.store
        changes = [
            # A change taken back keeps the time it went into effect, as the
            # overview dates the ones in effect: "Take back" never moves a row.
            {**row, "applied_ms": store.applied_ms(row["id"])}
            if row.get("state") == "reverted"
            else row
            for row in night.registry.list(limit=_CHANGE_ROWS)
        ]
        return loops.self_improvement(
            {
                "overview": overview.build(night, chat_db=getattr(service, "chat_db", None)),
                "changes": changes,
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
                "lessons": store.lessons(limit=_LESSON_ROWS),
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


@router.get("")
async def get_book(
    request: Request,
    since_ms: Annotated[int | None, Query(ge=0)] = None,
    before_ms: Annotated[int | None, Query(ge=0)] = None,
    track: Literal["learned", "changed"] | None = None,
    loop: Literal["memory", "folio", "self_build", "self_improvement"] | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = PAGE_SIZE,
) -> dict[str, Any]:
    found = readers(request)
    return await asyncio.to_thread(
        build,
        found,
        since_ms=since_ms,
        before_ms=before_ms,
        limit=limit,
        track=track,
        loop=loop,
    )
