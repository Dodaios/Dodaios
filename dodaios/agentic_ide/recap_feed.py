"""Tell connected windows when a pane's recap changed (ADR-0049, item 7).

The Agentic-IDE view used to re-read its whole state every 4 s, and that poll
was the only thing that brought a pane's recap line (what the agent is doing
right now) up to date. With the socket live the view now reads on a notice,
so the notification sweep, which runs every two seconds anyway, also checks
whether any pane's recap would read differently and, if one would, sends one
coalesced ``ide_state`` notice (:mod:`dodaios.core.view_invalidation`).

Cheap by construction:

- Nothing runs while no window is connected.
- A pane's recap is recomputed only when something it is made of moved: its
  output generation, its model-written or pinned recap, its CLI title, a
  prompt, or its status. An idle pane costs a tuple comparison.
- The recompute reads the same per-generation caches as ``GET /state``
  (``Transcript.lines``), off the serving loop.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from dodaios.core import view_invalidation

from . import cli_title, recap_engine

if TYPE_CHECKING:
    from .session import Registry

Ident = tuple[str, str]


def _mark(term: Any) -> tuple[Any, ...]:
    """Everything the pane's recap is derived from, without deriving it."""
    transcript = getattr(term, "transcript", None)
    return (
        id(transcript),
        getattr(transcript, "generation", None),
        recap_engine.revision(term),
        cli_title.title_for(term),
        getattr(term, "prompts_sent", 0),
        getattr(term, "last_prompt_at", None),
        getattr(term, "last_submit_at", None),
        str(getattr(term, "status", "") or ""),
    )


def _recap(term: Any) -> tuple[str, str]:
    """The recap exactly as ``Terminal.to_dict`` reports it."""
    transcript = getattr(term, "transcript", None)
    lines = transcript.lines() if transcript is not None else None
    summary = recap_engine.recap_for(term, lines=lines, explain=False)
    return summary.headline, summary.detail


class RecapFeed:
    """Which panes' recap reads differently since the last sweep."""

    def __init__(self) -> None:
        self._marks: dict[Ident, tuple[Any, ...]] = {}
        self._recaps: dict[Ident, tuple[str, str]] = {}

    def changed(self, panes: list[tuple[Ident, Any]]) -> bool:
        """True when a pane seen before now reads differently. Forgets gone panes."""
        moved = False
        alive: set[Ident] = set()
        for ident, term in panes:
            alive.add(ident)
            mark = _mark(term)
            if self._marks.get(ident) == mark:
                continue
            self._marks[ident] = mark
            recap = _recap(term)
            before = self._recaps.get(ident)
            self._recaps[ident] = recap
            # A pane seen for the first time was announced by the change that
            # opened it (Registry._persist); only a change of words counts here.
            if before is not None and before != recap:
                moved = True
        for gone in self._marks.keys() - alive:
            self._marks.pop(gone, None)
            self._recaps.pop(gone, None)
        return moved

    def clear(self) -> None:
        self._marks.clear()
        self._recaps.clear()


_FEED = RecapFeed()


def panes_of(registry: Registry) -> list[tuple[Ident, Any]]:
    """Every pane of every open workspace, keyed by workspace and lifetime id."""
    return [
        ((str(session.id), recap_engine.pane_id(term)), term)
        for session in registry.sessions
        for term in session.terminals
    ]


async def announce_changes(registry: Registry, feed: RecapFeed | None = None) -> bool:
    """One sweep's check; sends the ``ide_state`` notice when a recap changed."""
    if not view_invalidation.attached():
        return False
    panes = panes_of(registry)
    if not panes:
        return False
    moved = await asyncio.to_thread((feed or _FEED).changed, panes)
    if moved:
        view_invalidation.invalidate(view_invalidation.TOPIC_IDE_STATE)
    return moved


def reset() -> None:
    """Test seam."""
    _FEED.clear()
