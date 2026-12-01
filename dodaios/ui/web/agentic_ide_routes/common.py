"""Shared constants and workspace-announcement helpers of the Agentic-IDE routes."""

from __future__ import annotations

import asyncio

from fastapi import Request

from dodaios.agentic_ide import drop_analysis, drops
from dodaios.ui.web import agentic_ide_routes as _r

#: How long a fan-out waits for panes it just opened to start their agents.
#: Shorter than the shared fleet budget on purpose: this one is spent inside an
#: HTTP request, and the registry-command tool that a voice turn goes through
#: gives up at 30 s — a wait that outlives its own caller reports nothing to
#: anybody. Panes still coming up after this are reported as undelivered rather
#: than waited for indefinitely.
SPAWN_READY_TIMEOUT_S = 20.0


async def _announce_coding_mode(request: Request) -> None:
    """Tell every connected client what the coding mode is NOW.

    Called from each route that can change the answer — the explicit toggle, and
    the three workspace transitions that change it as a side effect (closing the
    front workspace, closing a specific one, switching to another). The mode is
    read back from the registry rather than passed in, so a caller cannot
    announce a mode that did not happen.

    Best-effort by design: the mode is already set, and no client notification is
    worth failing a request over (AP-18). A missed event costs a stale badge
    until the next navigation, never a wrong workspace state.
    """
    bus = getattr(request.app.state, "bus", None)
    if bus is None:
        return
    try:
        await bus.publish(
            _r.coding_mode_event(_r.get_registry().session, source_layer="agentic_ide_routes")
        )
    except Exception as exc:  # noqa: BLE001 - notification is not the work
        _r.log.debug("AgenticIdeCodingModeChanged publish failed: %s", exc)


async def _announce_workspace(request: Request, session: object | None, reason: str) -> None:
    """Tell every connected client that a workspace opened, moved or closed.

    The companion to ``_announce_coding_mode``, and it exists for a failure that
    one could not cover: the mode event drives a badge, while THIS drives the
    grid. A workspace opened by voice, restored after a restart, or closed in
    another window changed nothing on a screen that was not the one doing it —
    the panes on it went on knocking at a workspace that had been replaced, and
    the only way back was a reload.

    Same contract as its neighbour: best-effort (AP-18), read back from the
    registry, a trigger rather than a source of truth.
    """
    bus = getattr(request.app.state, "bus", None)
    if bus is None:
        return
    try:
        await bus.publish(
            _r.workspace_changed_event(
                session,  # type: ignore[arg-type]
                reason,
                source_layer="agentic_ide_routes",
            )
        )
    except Exception as exc:  # noqa: BLE001 - notification is not the work
        _r.log.debug("AgenticIdeWorkspaceChanged publish failed: %s", exc)


# One system folder window at a time — see ``open_native_picker``.
_native_picker_lock = asyncio.Lock()


# --------------------------------------------------------------------------- #
# Models                                                                      #
# --------------------------------------------------------------------------- #
#: Bounds on the analysed drops one prompt may carry back. Both mirror the
#: analysis module's own caps rather than restating numbers, so a change there
#: cannot leave this schema rejecting payloads the analyser legitimately
#: produces.
DROP_DETAIL_MAX_CHARS = drop_analysis.MAX_TEXT_CHARS
MAX_PROMPT_ATTACHMENTS = drops.MAX_FILES

#: Reused wherever a caller may pick which subscription a pane runs on.
_ACCOUNT_FIELD_DESCRIPTION = (
    "Which stored subscription of that agent to run on (see /api/agent-accounts). "
    "Defaults to the active account; an unknown id falls back to it."
)
