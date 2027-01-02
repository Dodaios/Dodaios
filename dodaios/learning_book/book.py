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


def _head(name: str, found: LoopRead | None) -> dict[str, Any]:
    """What the page says about one loop, whether or not it could be read."""
    if found is None:
        return {
            "loop": name,
            "section": loops.SECTIONS[name],
            "readable": False,
            "state": _UNREADABLE,
            "reason": "",
            "control": None,
            "entries": 0,
        }
    return {
        "loop": name,
        "section": loops.SECTIONS[name],
        "readable": True,
        "state": found.state,
        "reason": found.reason,
        "control": found.control,
        "entries": len(found.entries),
    }


def news_ms(row: Mapping[str, Any]) -> int:
    """When an entry last changed: when it began, or when it ended if that came later.

    An entry keeps its place in time (``at_ms``) when it ends, so the person
    finds it where it was; what is new since their last look counts the ending
    too, so a change the assistant took back by itself is never news nobody
    is told.
    """
    return max(row["at_ms"], row.get("ended_ms") or 0)


def _since(rows: Mapping[str, list[dict[str, Any]]], since_ms: int | None) -> dict[str, Any] | None:
    """What began or ended after the person's last look, per track; ``None`` on a first look."""
    if since_ms is None:
        return None
    return {
        "since_ms": since_ms,
        **{
            name: sum(1 for row in listed if news_ms(row) > since_ms)
            for name, listed in rows.items()
        },
    }


def build(
    readers: Mapping[str, Reader | None],
    *,
    since_ms: int | None = None,
    before_ms: int | None = None,
    limit: int = PAGE_SIZE,
    track: str | None = None,
    loop: str | None = None,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """The book for one installation.

    ``readers`` maps each name in :data:`LOOPS` to a call that reads that loop,
    or to ``None`` while the loop is not running. ``since_ms`` is when the person
    last opened the page (the page keeps it; the book stores nothing): the head
    counts what is newer. ``before_ms`` pages back in time, in ``track`` when one
    is named and in both otherwise. ``loop`` keeps the entries of one loop only:
    the pages, their totals and ``since`` then speak of that loop, while
    ``loops`` and ``unreadable`` still name all four.
    """
    if loop is not None and loop not in LOOPS:
        raise ValueError(f"no such loop: {loop!r}")
    limit = max(1, min(int(limit), MAX_PAGE_SIZE))
    heads: list[dict[str, Any]] = []
    rows: dict[str, list[dict[str, Any]]] = {name: [] for name in TRACKS}
    for name in LOOPS:
        found = _read(name, readers.get(name))
        heads.append(_head(name, found))
        if found is None or loop not in (None, name):
            continue
        for row in found.entries:
            rows[row["track"]].append(row)
    for listed in rows.values():
        listed.sort(key=lambda row: (-row["at_ms"], row["id"]))
    return {
        "now_ms": now_ms if now_ms is not None else int(time.time() * 1000),
        "page_size": limit,
        "loops": heads,
        #: The loops whose entries are missing below, so the page can say which.
        "unreadable": [head["loop"] for head in heads if not head["readable"]],
        "since": _since(rows, since_ms),
        **{
            name: _page(listed, before_ms, limit) if track in (None, name) else None
            for name, listed in rows.items()
        },
    }
