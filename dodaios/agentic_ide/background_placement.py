"""Setting new panes up on a connected computer without holding up the caller.

A workspace (or a pane) created for a computer exists at once, gated by its
``placing`` note, while its folder travels there. A large folder takes minutes
to copy, and the window that waited for it looked frozen the whole time. Here
the copy runs as a task owned by the workspace, so closing the workspace
cancels it, and a listener hears how it ended.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from .session import Session, Terminal

#: Told once panes set up on a computer IN THE BACKGROUND are settled: the
#: workspace, and ``None`` when every pane may start there, else the sentence
#: saying why none will (the panes are already gone again by then).
PlacementListener = Callable[["Session", "str | None"], Awaitable[None]]

#: Takes back what the caller made for the panes that could never start.
Undo = Callable[[], Awaitable[object]]


async def place_or_undo(
    registry: Any,
    session: Session,
    terms: list[Terminal],
    computer_id: str,
    listener: PlacementListener | None,
    undo: Undo,
) -> None:
    """Set up ``terms`` on ``computer_id``: in the background with a listener, else now.

    Without a listener the caller waits and a failure is raised to it, after
    ``undo`` took the panes away again; also when the request itself was
    cancelled, since a pane that can never start must not be left behind.
    """
    if listener is not None:
        start(registry, session, terms, computer_id, listener, undo)
        return
    try:
        await registry._place_new(session, terms, computer_id)
    except BaseException:  # broad-except: undone, then re-raised to the caller
        await undo()
        raise


def start(
    registry: Any,
    session: Session,
    terms: list[Terminal],
    computer_id: str,
    listener: PlacementListener,
    undo: Undo,
) -> None:
    """Run ``registry._place_new`` as a task of the workspace; ``listener`` hears the end.

    The panes stay gated by ``placing`` meanwhile, so a viewer is told "not
    yet" with the same sentence the blocking path gave. A failure undoes what
    the caller made and is handed to ``listener`` as one sentence.
    """
    task = asyncio.create_task(
        _run(registry, session, terms, computer_id, listener, undo),
        name=f"ide-place-{session.id}",
    )
    session.lookups.add(task)
    task.add_done_callback(session.lookups.discard)


async def _run(
    registry: Any,
    session: Session,
    terms: list[Terminal],
    computer_id: str,
    listener: PlacementListener,
    undo: Undo,
) -> None:
    from .session import PlacementError

    error: str | None = None
    try:
        await registry._place_new(session, terms, computer_id)
    except PlacementError as exc:  # already one sentence; the listener tells it below
        error = str(exc)
    except Exception as exc:  # broad-except: nobody awaits this task to hear it
        logger.warning("Agentic IDE: setting up panes in the background failed: {}", exc)
        error = f"Copying the folder to {registry._computer_label(computer_id)} failed: {exc}"
    if error is not None:
        # Out of the workspace's task set first: closing it cancels those, and
        # this one still has to say what happened.
        current = asyncio.current_task()
        if current is not None:
            session.lookups.discard(current)  # type: ignore[arg-type]
        try:
            await undo()
        except Exception as exc:  # broad-except: the failure is still told below
            logger.warning("Agentic IDE: could not remove panes that never started: {}", exc)
    try:
        await listener(session, error)
    except Exception as exc:  # broad-except: telling is a courtesy, the panes are set
        logger.debug("Agentic IDE: placement listener failed: {}", exc)
