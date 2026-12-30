"""FastAPI routes for the first-time onboarding guide.

All reads fail open (never 5xx): a missing/corrupt state file or a failing
first-run probe reports a safe "incomplete" default so the UI gate can decide
its own behaviour. There is NO server-side wake-word trademark rejection —
the legal posture rests on the accepted Terms + the wake-word acknowledgment,
not on blocking.
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from dodaios.setup import state as st
from dodaios.setup.onboarding_fastpath import state_payload as _shared_state_payload
from dodaios.setup.onboarding_meta import CURRENT_TERMS_VERSION, read_terms_text

from .lifecycle_guard import require_interactive_desktop_action

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])

# Tests override this to redirect the state file; production leaves it None
# (state.py resolves the default data/setup_state.json).
_STATE_PATH_OVERRIDE: Path | None = None
_COMPLETE_LOCK = threading.Lock()


def _path() -> Path | None:
    return _STATE_PATH_OVERRIDE


class StepBody(BaseModel):
    step: str
    skipped: list[str] | None = None


def _safe_state_payload() -> dict:
    """Build the GET /state payload — shared with the fast-boot handler
    (dodaios.setup.onboarding_fastpath) so the warming window and the real app
    can never disagree. Never raises — fails open to 'incomplete'."""
    return _shared_state_payload(_path())


@router.get("/state")
def get_state(response: Response) -> dict:
    # Same no-cache guarantee the fast-boot handler gives: the gate must never
    # act on a cached completed/incomplete verdict.
    response.headers["cache-control"] = "no-store, max-age=0"
    return _safe_state_payload()


@router.get("/terms")
def get_terms() -> dict:
    return {"version": CURRENT_TERMS_VERSION, "text": read_terms_text()}


@router.post("/step")
def post_step(body: StepBody) -> dict:
    st.set_onboarding_step(body.step, skipped=body.skipped, path=_path())
    return {"ok": True}


@router.post("/accept-terms")
def post_accept_terms(request: Request) -> dict:
    require_interactive_desktop_action(request, action="consent", require_origin=True)
    st.accept_terms(CURRENT_TERMS_VERSION, path=_path())
    return {"ok": True, "version": CURRENT_TERMS_VERSION}


def _schedule_app_shutdown(request: Request) -> None:
    """Quit the whole app shortly after the decline response flushes.

    Desktop hosts get the clean ``DesktopApp.request_quit()`` sequence (mark
    quit → destroy window → hard-exit backstop, same as the restart path but
    without a relauncher). Headless hosts have no window to destroy, so a
    short-delayed hard exit is the honest equivalent — the HTTP 200 reaches
    the browser first, then the server is gone.
    """
    desktop = getattr(request.app.state, "desktop_app", None)
    fn = getattr(desktop, "request_quit", None)
    if callable(fn):
        try:
            if fn():
                return
        except Exception:  # noqa: BLE001 — a decline must still end the process
            log.warning("desktop quit failed; falling back to hard exit", exc_info=True)
    threading.Timer(0.8, os._exit, args=(0,)).start()


@router.post("/decline-terms")
def post_decline_terms(request: Request) -> dict:
    """Declining the Terms quits the app (design 2026-07-09).

    The install one-liner never asks anything, so the Terms gate on first
    launch is the ONE consent moment — declining it must not leave a
    half-running assistant behind. Nothing is persisted on decline: the next
    start shows the gate again. 409 once the Terms are accepted — the gate no
    longer exists then, and this endpoint must not double as a kill switch.
    """
    require_interactive_desktop_action(
        request, action="quit", require_origin=True
    )
    if _safe_state_payload()["terms"]["accepted"]:
        raise HTTPException(status_code=409, detail="terms already accepted")
    _schedule_app_shutdown(request)
    return {"ok": True, "quitting": True}


@router.post("/acknowledge-wake-word")
def post_ack_wake_word(request: Request) -> dict:
    require_interactive_desktop_action(request, action="consent", require_origin=True)
    st.acknowledge_wake_word(_path())
    return {"ok": True}


class CompleteBody(BaseModel):
    restart_required: bool = False


def _schedule_fresh_restart(request: Request) -> bool:
    """Restart the app in a fresh process when onboarding changed a restart-requiring setting.

    Only called when the client reports ``restart_required=True`` (for example,
    after enabling wake-word activation or changing the UI language during
    setup). A relauncher restart (``DesktopApp.request_restart()`` — the same
    detached helper self-update uses) re-initializes subsystems from the updated
    config. The completion marker is persisted before this is called, so the
    fresh instance reads completed=true and can never re-open the gate. Headless
    hosts have no window — ``request_restart`` reports False and onboarding
    completes in place. Best-effort: a restart failure never fails the request.
    """
    desktop = getattr(request.app.state, "desktop_app", None)
    fn = getattr(desktop, "request_restart", None)
    if not callable(fn):
        return False
    try:
        log.info("Desktop restart requested by onboarding completion")
        return bool(fn())
    except Exception:  # noqa: BLE001 — completing onboarding must never 500 here
        log.warning("post-onboarding fresh restart failed; staying up", exc_info=True)
        return False


@router.post("/complete")
def post_complete(request: Request, body: CompleteBody | None = None) -> dict:
    require_interactive_desktop_action(
        request, action="restart", require_origin=True
    )
    restart_required = bool(body.restart_required) if body is not None else False
    # Sync routes run in a thread pool: serialize the check and transition so
    # simultaneous clicks cannot each schedule a restart.
    with _COMPLETE_LOCK:
        if st.is_onboarding_complete(_path()):
            return {"ok": True, "restarting": False}
        st.mark_onboarding_complete(_path())
        restarting = _schedule_fresh_restart(request) if restart_required else False
    return {"ok": True, "restarting": restarting}


@router.post("/tour-complete")
def post_tour_complete() -> dict:
    """The guided tour of the real app was finished or skipped.

    No restart and no desktop guard: it only records that the one-time tour
    has been seen, exactly like the step progress route.
    """
    st.mark_tour_complete(_path())
    return {"ok": True}


class FirstConversationBody(BaseModel):
    outcome: str


@router.post("/first-conversation")
def post_first_conversation(body: FirstConversationBody) -> dict:
    """The lead conversation's introduction was answered or skipped.

    It only records that the one-time introduction is over; the answers
    themselves went to the profile and the memory vault through their own
    routes, so nothing here can lose them.
    """
    if body.outcome not in st.FIRST_CONVERSATION_OUTCOMES:
        raise HTTPException(status_code=422, detail=f"unknown outcome {body.outcome!r}")
    st.finish_first_conversation(body.outcome, _path())
    return {"ok": True, "outcome": body.outcome}


__all__ = ["router"]
