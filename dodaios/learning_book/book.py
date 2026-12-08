"""The book itself: the four loops read side by side, in two tracks, paged by time.

The shape here is the contract of ``GET /api/learning-book`` (pinned in
``tests/unit/learning_book/test_learning_book.py``). Nothing is stored and
nothing is computed for display only: every entry is a row a loop already
keeps, and every number is a count.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from typing import Any, Final

from . import loops
from .entries import TRACKS, LoopRead

log = logging.getLogger(__name__)

#: The loops in the order the page names them: fastest clock first.
LOOPS: Final[tuple[str, ...]] = (
    loops.MEMORY,
    loops.FOLIO,
    loops.SELF_BUILD,
    loops.SELF_IMPROVEMENT,
)

#: Entries one page of a track holds. Twenty rows of two to four lines fill
#: about three screens: enough to read a week, short enough to scan.
PAGE_SIZE: Final = 20
#: The most one request may ask for (a page, not an export).
MAX_PAGE_SIZE: Final = 100

_UNREADABLE: Final = "unreadable"

Reader = Callable[[], LoopRead]


def _read(name: str, reader: Reader | None) -> LoopRead | None:
    """One loop's read, or ``None`` when it cannot be read (not running, or it failed)."""
    if reader is None:
        return None
    try:
        return reader()
    except Exception:  # noqa: BLE001  # broad-except: one loop's fault must not hide the other three
        log.warning("learning book: the %s loop could not be read", name, exc_info=True)
        return None


def _page(rows: list[dict[str, Any]], before_ms: int | None, limit: int) -> dict[str, Any]:
    """One page of a track, newest first. Entries of one instant are never split."""
    older = [row for row in rows if before_ms is None or row["at_ms"] < before_ms]
    shown = older[:limit]
    if len(older) > limit:
        edge = shown[-1]["at_ms"]
        shown += [row for row in older[limit:] if row["at_ms"] == edge]
    more = len(older) > len(shown)
    return {
        "entries": shown,
        "total": len(rows),
        "next_before_ms": shown[-1]["at_ms"] if more and shown else None,
    }


def build(
    readers: Mapping[str, Reader | None],
    *,
    since_ms: int | None = None,
    before_ms: int | None = None,
    limit: int = PAGE_SIZE,
    track: str | None = None,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """The book for one installation.

    ``readers`` maps each name in :data:`LOOPS` to a call that reads that loop,
    or to ``None`` while the loop is not running. ``since_ms`` is when the person
    last opened the page (the page keeps it; the book stores nothing): the head
    counts what is newer. ``before_ms`` pages back in time, in ``track`` when one
    is named and in both otherwise.
    """
    limit = max(1, min(int(limit), MAX_PAGE_SIZE))
    heads: list[dict[str, Any]] = []
    rows: dict[str, list[dict[str, Any]]] = {name: [] for name in TRACKS}
    for name in LOOPS:
        found = _read(name, readers.get(name))
        heads.append(
            {
                "loop": name,
                "section": loops.SECTIONS[name],
                "readable": found is not None,
                "state": found.state if found is not None else _UNREADABLE,
                "reason": found.reason if found is not None else "",
                "control": found.control if found is not None else None,
                "entries": len(found.entries) if found is not None else 0,
            }
        )
        for row in found.entries if found is not None else ():
            rows[row["track"]].append(row)
    for listed in rows.values():
        listed.sort(key=lambda row: (-row["at_ms"], row["id"]))
    return {
        "now_ms": now_ms if now_ms is not None else int(time.time() * 1000),
        "page_size": limit,
        "loops": heads,
        #: The loops whose entries are missing below, so the page can say which.
        "unreadable": [head["loop"] for head in heads if not head["readable"]],
        #: What is newer than the person's last look, per track; ``None`` on a first look.
        "since": (
            None
            if since_ms is None
            else {
                "since_ms": since_ms,
                **{
                    name: sum(1 for row in listed if row["at_ms"] > since_ms)
                    for name, listed in rows.items()
                },
            }
        ),
        **{
            name: _page(listed, before_ms, limit) if track in (None, name) else None
            for name, listed in rows.items()
        },
    }
