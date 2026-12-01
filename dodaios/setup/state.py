"""Persistent setup-state flags for first-run heuristics (Phase B9.7).

A tiny JSON-backed key/value store the desktop app uses to remember the
first-run progress: the onboarding step, skipped steps, accepted terms,
the finished tour, and the setup-complete marker beside the state file.

Scope of this module:
  * One file on disk: ``<repo-root>/data/setup_state.json``, anchored to
    the installed package (NOT ``os.getcwd()`` — the runtime CWD is not a
    reliable repo-root and a CWD-relative path re-showed the first-run guide
    on every restart).
  * Pure functional API — no singletons, no background threads, no
    event-bus integration.
  * Atomic writes: a sibling tempfile, then ``os.replace``.

What this module deliberately does NOT do:
  * No schema validation — keys are free-form, and keys an older version
    wrote are kept as they are.
  * No file-locking. Concurrent writes from two Jarvis instances
    would race; the atomic ``os.replace`` guarantees the file is
    never corrupt, but the loser's update is discarded. That is
    acceptable for one-shot first-run flags.
  * No corruption recovery. A malformed JSON file is silently
    treated as an empty state — the next ``mark_*`` call will
    overwrite it. Logging the parse error here would be noisy; the
    flags are not load-bearing.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Anchored to the repo root the package lives in — NOT os.getcwd(). The desktop
# app does not reliably launch with the repo root as its CWD: the autostart
# Scheduled Task sets a WorkingDirectory, but a manual start / restart-app
# inherits the user home (observed live CWD: C:\Users\<user>). A CWD-relative
# path made this one-shot "onboarding complete" flag resolve to a different file
# per start method, so the flag written by one start was invisible to the next
# and the first-run setup guide re-appeared on every restart. parents[2] mirrors
# dodaios.core.config.PROJECT_ROOT (this file is dodaios/setup/state.py).
# The data directory follows the *instance* (dodaios.core.instance — a stdlib-only
# module, so this fast-boot path still never imports the heavy config module):
# ``data/`` for the default app, ``data-dev/`` for the dev app. ``JARVIS_DATA_DIR``
# wins when set, mirroring ``dodaios.core.config.DATA_DIR`` exactly.
def _default_state_path() -> Path:
    from dodaios.core.instance import instance_data_dir

    env_dir = os.environ.get("JARVIS_DATA_DIR", "").strip()
    base = Path(env_dir) if env_dir else instance_data_dir(Path(__file__).resolve().parents[2])
    return base / "setup_state.json"


_DEFAULT_STATE_PATH = _default_state_path()


def state_path(override: Path | None = None) -> Path:
    """Resolve the state-file location.

    Returns ``override`` when supplied (used by unit tests with
    ``tmp_path``), otherwise the package default — an absolute path
    anchored to the repo root the package lives in, so it is identical
    regardless of the process working directory.
    """
    return override if override is not None else _DEFAULT_STATE_PATH


def setup_complete_marker_path(path: Path | None = None) -> Path:
    """Location of the legacy ``.setup-complete`` marker.

    Lives next to the setup-state file (the ``data/`` dir) so the fast-boot
    onboarding path and ``dodaios.core.config.is_first_run`` agree on ONE file
    without importing the heavy config module. ``path`` is the state-file
    override used by tests.
    """
    return state_path(path).parent / ".setup-complete"


def setup_complete_marker_exists(path: Path | None = None) -> bool:
    """True when the legacy wizard/setup completion marker is present."""
    return setup_complete_marker_path(path).exists()


def write_setup_complete_marker(content: str, path: Path | None = None) -> None:
    """Write the legacy completion marker (read/write/delete all route through
    this module so the location can never desync between callers)."""
    target = setup_complete_marker_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def is_first_run() -> bool:
    """True when the legacy ``.setup-complete`` marker is absent (not in-app onboarding)."""
    return not setup_complete_marker_exists()


def mark_setup_complete() -> None:
    write_setup_complete_marker(f"Setup completed on Python {sys.version.split()[0]}\n")


def remove_setup_complete_marker(path: Path | None = None) -> bool:
    """Delete the legacy completion marker. True iff it existed and was removed.

    Never raises — a locked/undeletable marker is logged; the caller's message
    stays honest via the return value.
    """
    target = setup_complete_marker_path(path)
    if not target.exists():
        return False
    try:
        target.unlink()
        return True
    except OSError as exc:
        logger.warning("remove_setup_complete_marker: cannot remove %s: %s", target, exc)
        return False


def load_setup_state(path: Path | None = None) -> dict[str, Any]:
    """Read the setup-state file and return its dict view.

    Missing file or invalid JSON both return ``{}`` — corrupt state is
    not worth crashing on. The function never raises. The returned
    dict is a fresh object; callers may mutate it freely.
    """
    target = state_path(path)
    if not target.exists():
        return {}
    try:
        raw = target.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        logger.debug("load_setup_state: ignoring unreadable %s: %s", target, exc)
        return {}
    if not isinstance(data, dict):
        # Non-object top-level (list/scalar) is also treated as empty.
        return {}
    return data


# ---------------------------------------------------------------------------
# Shared atomic merge-writer.
# ---------------------------------------------------------------------------
_ONBOARDING_KEYS = (
    "onboarding_completed_at",
    "onboarding_step",
    "onboarding_skipped_steps",
    "terms_accepted_at",
    "terms_version",
    "wake_word_acknowledged_at",
    # Starter plan chosen in onboarding + the one-time "all set" moment. Both
    # belong to the first run, so an onboarding reset clears them too.
    "starter_plan",
    "ready_celebrated_at",
    # The guided tour of the real app, shown once after the completion
    # restart. Reset with the rest so a replayed first run tours again.
    "tour_completed_at",
    # The first conversation: after setup the lead conversation introduces
    # itself and asks three questions. It is due only for an install that
    # completed setup with this build (so existing installs never see it),
    # and it is finished once answered or skipped.
    "first_conversation_due_at",
    "first_conversation_done_at",
    "first_conversation_outcome",
)


def _merge_state(updates: dict[str, Any], path: Path | None = None) -> None:
    """Merge ``updates`` into the state file atomically. Never raises."""
    target = state_path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("_merge_state: cannot mkdir %s: %s", target.parent, exc)
        return

    state = load_setup_state(path)
    state.update(updates)

    tempfile_path: Path | None = None
    try:
        tempfile_path = target.with_suffix(target.suffix + f".tmp-{secrets.token_hex(4)}")
        with open(tempfile_path, "w", encoding="utf-8", newline="") as fp:
            json.dump(state, fp, indent=2, ensure_ascii=False)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tempfile_path, target)
        tempfile_path = None
    except OSError as exc:
        logger.warning("_merge_state: write failed for %s: %s", target, exc)
    finally:
        if tempfile_path is not None and tempfile_path.exists():
            try:
                tempfile_path.unlink()
            except OSError:
                logger.debug("_merge_state: tempfile cleanup failed for %s", tempfile_path)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


# ---------------------------------------------------------------------------
# First-time onboarding flags.
# ---------------------------------------------------------------------------
def get_onboarding_state(path: Path | None = None) -> dict[str, Any]:
    """Return a normalized onboarding view (missing keys default to None/[])."""
    s = load_setup_state(path)
    skipped = s.get("onboarding_skipped_steps")
    return {
        "completed_at": s.get("onboarding_completed_at") or None,
        "current_step": s.get("onboarding_step") or None,
        "skipped_steps": list(skipped) if isinstance(skipped, list) else [],
        "terms_accepted_at": s.get("terms_accepted_at") or None,
        "terms_version": s.get("terms_version") or None,
        "wake_word_acknowledged_at": s.get("wake_word_acknowledged_at") or None,
        "tour_completed_at": s.get("tour_completed_at") or None,
        "first_conversation_due_at": s.get("first_conversation_due_at") or None,
        "first_conversation_done_at": s.get("first_conversation_done_at") or None,
    }


def is_onboarding_complete(path: Path | None = None) -> bool:
    value = load_setup_state(path).get("onboarding_completed_at")
    return isinstance(value, str) and bool(value)


def set_onboarding_step(
    step: str, skipped: list[str] | None = None, path: Path | None = None
) -> None:
    updates: dict[str, Any] = {"onboarding_step": step}
    if skipped is not None:
        updates["onboarding_skipped_steps"] = list(skipped)
    _merge_state(updates, path)


def accept_terms(version: str, path: Path | None = None) -> None:
    _merge_state({"terms_accepted_at": _now_iso(), "terms_version": version}, path)


def acknowledge_wake_word(path: Path | None = None) -> None:
    _merge_state({"wake_word_acknowledged_at": _now_iso()}, path)


def mark_onboarding_complete(path: Path | None = None) -> None:
    """Record setup as done and make the first conversation due.

    Only this moment marks the first conversation due, so an install that
    finished setup with an older build (no marker) never sees it.
    """
    now = _now_iso()
    updates: dict[str, Any] = {"onboarding_completed_at": now}
    if not load_setup_state(path).get("first_conversation_done_at"):
        updates["first_conversation_due_at"] = now
    _merge_state(updates, path)


FIRST_CONVERSATION_OUTCOMES = ("done", "skipped")


def is_first_conversation_due(path: Path | None = None) -> bool:
    """True while the first conversation was made due and is not finished yet."""
    s = load_setup_state(path)
    due = s.get("first_conversation_due_at")
    done = s.get("first_conversation_done_at")
    return isinstance(due, str) and bool(due) and not done


def finish_first_conversation(outcome: str, path: Path | None = None) -> None:
    """Record the first conversation as answered (``done``) or ``skipped``."""
    if outcome not in FIRST_CONVERSATION_OUTCOMES:
        raise ValueError(f"unknown first conversation outcome {outcome!r}")
    _merge_state(
        {"first_conversation_done_at": _now_iso(), "first_conversation_outcome": outcome},
        path,
    )


def mark_tour_complete(path: Path | None = None) -> None:
    """Record that the guided app tour was finished or skipped."""
    _merge_state({"tour_completed_at": _now_iso()}, path)


def set_starter_plan(plan_id: str, path: Path | None = None) -> None:
    _merge_state({"starter_plan": plan_id}, path)


def get_starter_plan(path: Path | None = None) -> str | None:
    value = load_setup_state(path).get("starter_plan")
    return value if isinstance(value, str) and value else None


def mark_ready_celebrated(path: Path | None = None) -> None:
    """Record that the one-time "everything answered" moment was shown."""
    _merge_state({"ready_celebrated_at": _now_iso()}, path)


def is_ready_celebrated(path: Path | None = None) -> bool:
    value = load_setup_state(path).get("ready_celebrated_at")
    return isinstance(value, str) and bool(value)


def reset_onboarding(path: Path | None = None) -> list[str]:
    """Remove all onboarding keys from the state file. Returns the removed keys."""
    s = load_setup_state(path)
    removed = [k for k in _ONBOARDING_KEYS if k in s]
    for k in removed:
        s.pop(k, None)
    target = state_path(path)
    tempfile_path: Path | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tempfile_path = target.with_suffix(target.suffix + f".tmp-{secrets.token_hex(4)}")
        with open(tempfile_path, "w", encoding="utf-8", newline="") as fp:
            json.dump(s, fp, indent=2, ensure_ascii=False)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tempfile_path, target)
        tempfile_path = None
    except OSError as exc:
        logger.warning("reset_onboarding: write failed for %s: %s", target, exc)
    finally:
        if tempfile_path is not None and tempfile_path.exists():
            try:
                tempfile_path.unlink()
            except OSError:
                logger.debug("reset_onboarding: tempfile cleanup failed for %s", tempfile_path)
    return removed


__all__ = [
    "state_path",
    "setup_complete_marker_path",
    "setup_complete_marker_exists",
    "write_setup_complete_marker",
    "remove_setup_complete_marker",
    "load_setup_state",
    "get_onboarding_state",
    "is_onboarding_complete",
    "mark_tour_complete",
    "set_onboarding_step",
    "accept_terms",
    "acknowledge_wake_word",
    "mark_onboarding_complete",
    "is_first_conversation_due",
    "finish_first_conversation",
    "FIRST_CONVERSATION_OUTCOMES",
    "reset_onboarding",
]
