"""Devin queue auto-retry: outcome classes, retry state, stop rules (pure).

A Devin conversation stopped by a spent allowance (or held in Devin's own
queue) gets ``decision='retry'`` on its pending-resume record instead of the
reset-time wait. The scheduler resends the continuation every
:data:`RETRY_INTERVAL_S` seconds, one try in flight, until a try goes
through or the person stops it. This module holds the parts that decide —
never the I/O:

* :func:`classify_outcome` maps a finished (or refused) try to ``accepted``,
  ``queued``, ``quota`` or ``other`` — only ``quota`` and ``queued`` keep the
  loop alive (spec AC-02, AC-09, AC-10).
* :func:`new_retry_state` / :func:`retry_state` are the JSON blob persisted
  on the record (ADR-0004): try count, next try time, the in-doubt marker
  that survives a restart mid-send, queued requests Devin still holds, the
  person's carried messages and the stop reason.
* :func:`context_changed` is the AC-10b guard: the retry only ever runs on
  the Devin entry, account, model family and folder the conversation used.
"""

from __future__ import annotations

import time
from typing import Any, Final

__all__ = [
    "DECISION_RETRY",
    "OUTCOME_ACCEPTED",
    "OUTCOME_OTHER",
    "OUTCOME_QUEUED",
    "OUTCOME_QUOTA",
    "RETRY_INTERVAL_S",
    "RETRY_STATE_KEY",
    "STOP_ACCEPTED",
    "STOP_CONTEXT",
    "STOP_MOVED_ON",
    "STOP_OTHER",
    "STOP_PERSON",
    "classify_outcome",
    "context_changed",
    "is_devin_runner",
    "is_retry",
    "new_retry_state",
    "retry_state",
    "stop_reason_text",
]

#: ``decision`` value on the pending record while the auto-retry runs.
DECISION_RETRY: Final[str] = "retry"
#: JSON column on ``agent_chat_pending_resumes`` holding the retry blob.
RETRY_STATE_KEY: Final[str] = "retry_state"
#: Fixed interval between tries (owner decision; no backoff, no time cap).
RETRY_INTERVAL_S: Final[float] = 30.0

OUTCOME_ACCEPTED: Final[str] = "accepted"
OUTCOME_QUEUED: Final[str] = "queued"
OUTCOME_QUOTA: Final[str] = "quota"
OUTCOME_OTHER: Final[str] = "other"

#: Why a retry stopped, persisted so the card can say it in plain language.
STOP_ACCEPTED: Final[str] = "accepted"
STOP_PERSON: Final[str] = "person"
STOP_OTHER: Final[str] = "other"
STOP_CONTEXT: Final[str] = "context"
STOP_MOVED_ON: Final[str] = "moved_on"

#: Devin's own words for "the account cannot start work right now". The
#: recorded refusal (2026-12-12) reads "Your weekly usage quota has been
#: exhausted… purchase on-demand usage or turn on auto-reload." — every one
#: of these phrases keeps the loop alive; an unrecognized failure stops it
#: (ADR-0002: unknown failure text stops with a reason, never spins).
_QUOTA_WORDS: Final[tuple[str, ...]] = (
    "quota",
    "usage limit",
    "usage quota",
    "exhausted",
    "on-demand",
    "on demand",
    "auto-reload",
    "auto reload",
    "credit",
    "billing",
    "subscription",
    "rate limit",
    "upgrade your plan",
    "cloud access",
)

#: Words meaning Devin holds the request in its own queue: in flight, so no
#: second try is sent until it runs or refuses it (spec AC-06).
_QUEUED_WORDS: Final[tuple[str, ...]] = (
    "queue",
    "queued",
    "in line",
    "waiting for capacity",
    "capacity",
)

#: Words in a non-quota failure that pick the stop reason the card shows.
_OTHER_REASONS: Final[tuple[tuple[str, str], ...]] = (
    ("sign in", "signed_out"),
    ("sign-in", "signed_out"),
    ("log in", "signed_out"),
    ("unauthorized", "signed_out"),
    ("401", "signed_out"),
    ("trust", "folder_untrusted"),
    ("not installed", "not_installed"),
    ("not found", "not_installed"),
    ("crash", "crashed"),
)


def is_retry(row: dict[str, Any] | None) -> bool:
    """True when the pending record's decision is the auto-retry."""
    return bool(row) and str(row.get("decision") or "") == DECISION_RETRY


def is_devin_runner(runner: str, provider: str = "") -> bool:
    """Only Devin threads qualify (spec AC-11); local CLI and Cloud alike."""
    text = f"{runner} {provider}".lower()
    return "devin" in text


def new_retry_state() -> dict[str, Any]:
    """The blob a fresh retry record starts with (all keys always present)."""
    return {
        "tries": 0,
        "next_try_ms": 0,
        "in_doubt": False,
        "in_flight_turn": "",
        "queued_turn": "",
        "carried": [],
        "stop_reason": "",
        "stop_detail": "",
        "cwd": "",
        "credit_warning": False,
        "queued_since_ms": 0,
    }


def retry_state(row: dict[str, Any] | None) -> dict[str, Any]:
    """The record's retry blob, normalized; ``{}`` fields default sanely."""
    state = dict(new_retry_state())
    raw = (row or {}).get(RETRY_STATE_KEY)
    if isinstance(raw, dict):
        state.update({k: v for k, v in raw.items() if k in state})
    carried = state.get("carried")
    state["carried"] = [str(t) for t in carried] if isinstance(carried, list) else []
    try:
        state["tries"] = int(state.get("tries") or 0)
    except (TypeError, ValueError):  # a corrupt blob field reads as zero tries
        state["tries"] = 0
    return state


def classify_outcome(status: str, error: str = "") -> str:
    """One try's result: ``accepted`` · ``queued`` · ``quota`` · ``other``.

    ``status`` is the turn's finished status (``done`` / ``error`` /
    ``cancelled``); ``error`` is the RAW failure text, before the readable
    rewrite. Only a real allowance refusal or Devin's queue keeps the loop
    alive — every other failure stops it with a reason (AC-09).
    """
    if status == "done":
        return OUTCOME_ACCEPTED
    text = (error or "").lower()
    if not text:
        return OUTCOME_OTHER if status != "cancelled" else OUTCOME_OTHER
    if any(word in text for word in _QUEUED_WORDS):
        return OUTCOME_QUEUED
    if any(word in text for word in _QUOTA_WORDS):
        return OUTCOME_QUOTA
    return OUTCOME_OTHER


def stop_reason_text(reason: str) -> str:
    """The i18n key suffix for a stop reason (frontend words it)."""
    return str(reason or "").strip() or "unknown"


def other_reason(error: str) -> str:
    """A short machine reason for an ``other`` outcome (sign-in, trust...)."""
    text = (error or "").lower()
    for words, reason in _OTHER_REASONS:
        if words in text:
            return reason
    return "failed"


def context_changed(row: dict[str, Any], session: Any, *, recorded_cwd: str = "") -> bool:
    """AC-10b/AC-10: the seat the retry would use is not the one it started on.

    Provider, model, account, runner and folder must all still match the
    record; a change without a new message in the thread stops the retry.
    """
    if session is None:
        return True
    checks = (
        ("provider", str(getattr(session, "provider", "") or "")),
        ("model", str(getattr(session, "model", "") or "")),
        ("runner", str(getattr(session, "runtime", "") or "")),
        ("account_id", str(getattr(session, "account_id", "") or "")),
    )
    for field, current in checks:
        recorded = str(row.get(field if field != "account_id" else "seat") or "")
        # Empty recorded values predate the check and never block.
        if recorded and current and recorded != current:
            return True
    session_cwd = str(getattr(session, "cwd", "") or "")
    if recorded_cwd and session_cwd and recorded_cwd != session_cwd:
        return True
    return False


def next_try_ms(state: dict[str, Any], *, now: float | None = None) -> float:
    """Epoch seconds of the next try; ``0`` means 'as soon as the loop looks'."""
    raw = state.get("next_try_ms")
    try:
        return float(raw or 0)
    except (TypeError, ValueError):  # a corrupt blob field means 'try now'
        return 0.0


def schedule_next(state: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    """Advance the blob to the next 30 s try (pure; returns a new dict)."""
    out = dict(state)
    out["next_try_ms"] = int((time.time() if now is None else now) * 1000) + int(
        RETRY_INTERVAL_S * 1000
    )
    out["in_flight_turn"] = ""
    out["in_doubt"] = False
    return out
