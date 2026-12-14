"""WAITING_CAPACITY checkpoint persistence and explicit resume helpers.

When a subscription-backed worker or critic hits quota, rate limits, or auth
expiration, missions park cleanly in ``WAITING_CAPACITY`` instead of failing or
silently charging paid API keys. This module stores a typed atomic checkpoint
inside the mission directory and enforces explicit consent before any paid API
override is enabled during resume.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from dodaios.missions.state_machine import MissionState

log = logging.getLogger(__name__)

CAPACITY_CHECKPOINT_FILENAME: Final[str] = "capacity_wait_checkpoint.json"
CAPACITY_CHECKPOINT_VERSION: Final[int] = 1
DEFAULT_COOLDOWN_S: Final[float] = 300.0
WAITING_CAPACITY_STATE: Final[MissionState] = MissionState.WAITING_CAPACITY


def _clean_task_ids(task_ids: Iterable[str] | None) -> tuple[str, ...]:
    if not task_ids:
        return ()
    return tuple(dict.fromkeys(str(t).strip() for t in task_ids if str(t).strip()))


@dataclass(frozen=True, slots=True)
class CapacityWaitCheckpoint:
    """Atomic checkpoint persisted while a mission is parked in WAITING_CAPACITY."""

    mission_id: str
    reason: str
    provider: str
    paused_at: float
    resume_after: float
    completed_task_ids: tuple[str, ...] = ()
    pending_task_ids: tuple[str, ...] = ()
    paid_override_approved: bool = False
    detail: str = ""
    state: str = MissionState.WAITING_CAPACITY.value

    def to_dict(self) -> dict[str, Any]:
        """Serialize checkpoint into JSON-compatible dict."""
        return {
            "version": CAPACITY_CHECKPOINT_VERSION,
            "mission_id": self.mission_id,
            "state": self.state,
            "reason": self.reason,
            "provider": self.provider,
            "paused_at": float(self.paused_at),
            "resume_after": float(self.resume_after),
            "completed_task_ids": list(self.completed_task_ids),
            "pending_task_ids": list(self.pending_task_ids),
            "paid_override_approved": bool(self.paid_override_approved),
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CapacityWaitCheckpoint:
        """Deserialize a persisted checkpoint."""
        paused_at = float(data.get("paused_at") or 0.0)
        resume_after = float(data.get("resume_after") or paused_at)
        return cls(
            mission_id=str(data["mission_id"]),
            reason=str(data.get("reason") or "provider_quota"),
            provider=str(data.get("provider") or ""),
            paused_at=paused_at,
            resume_after=resume_after,
            completed_task_ids=_clean_task_ids(data.get("completed_task_ids")),
            pending_task_ids=_clean_task_ids(data.get("pending_task_ids")),
            paid_override_approved=bool(data.get("paid_override_approved", False)),
            detail=str(data.get("detail") or ""),
            state=str(data.get("state") or MissionState.WAITING_CAPACITY.value),
        )


@dataclass(frozen=True, slots=True)
class CapacityResumeResult:
    """Structured outcome of attempting to resume a WAITING_CAPACITY mission."""

    mission_id: str
    resumed: bool
    paid_override_approved: bool
    completed_task_ids: tuple[str, ...]
    pending_task_ids: tuple[str, ...]
    reason: str
    checkpoint: CapacityWaitCheckpoint | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize resume result for API responses."""
        return {
            "mission_id": self.mission_id,
            "resumed": self.resumed,
            "paid_override_approved": self.paid_override_approved,
            "completed_task_ids": list(self.completed_task_ids),
            "pending_task_ids": list(self.pending_task_ids),
            "reason": self.reason,
            "checkpoint": self.checkpoint.to_dict() if self.checkpoint is not None else None,
        }


def save_capacity_checkpoint(
    mission_dir: Path, checkpoint: CapacityWaitCheckpoint
) -> Path:
    """Persist ``checkpoint`` atomically inside ``mission_dir``."""
    mission_dir.mkdir(parents=True, exist_ok=True)
    target = mission_dir / CAPACITY_CHECKPOINT_FILENAME
    fd, tmp_name = tempfile.mkstemp(
        dir=mission_dir, prefix=".capacity_wait.", suffix=".json"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(checkpoint.to_dict(), handle, ensure_ascii=False, indent=2)
        os.replace(tmp_name, target)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return target


def load_capacity_checkpoint(mission_dir: Path) -> CapacityWaitCheckpoint | None:
    """Read persisted ``CapacityWaitCheckpoint`` or return None if missing/corrupt."""
    target = mission_dir / CAPACITY_CHECKPOINT_FILENAME
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log.debug("capacity_wait: no checkpoint file at %s", target)
        return None
    except (OSError, ValueError):
        log.warning("capacity_wait: unreadable checkpoint %s", target, exc_info=True)
        return None
    if not isinstance(raw, Mapping) or not raw.get("mission_id"):
        log.warning("capacity_wait: malformed checkpoint payload in %s", target)
        return None
    return CapacityWaitCheckpoint.from_dict(raw)


def clear_capacity_checkpoint(mission_dir: Path) -> None:
    """Remove persisted capacity-wait checkpoint once a mission finishes."""
    target = mission_dir / CAPACITY_CHECKPOINT_FILENAME
    try:
        target.unlink(missing_ok=True)
    except OSError:
        log.warning("capacity_wait: could not remove checkpoint %s", target, exc_info=True)


def park_mission_for_capacity(
    mission_dir: Path,
    *,
    mission_id: str,
    reason: str,
    provider: str,
    completed_task_ids: Iterable[str] = (),
    pending_task_ids: Iterable[str] = (),
    cooldown_s: float = DEFAULT_COOLDOWN_S,
    now: float | None = None,
    detail: str = "",
) -> CapacityWaitCheckpoint:
    """Create and atomically persist a ``WAITING_CAPACITY`` checkpoint."""
    paused_at = float(time.time() if now is None else now)
    wait_s = max(0.0, float(cooldown_s))
    completed = _clean_task_ids(completed_task_ids)
    completed_set = set(completed)
    pending = tuple(t for t in _clean_task_ids(pending_task_ids) if t not in completed_set)
    checkpoint = CapacityWaitCheckpoint(
        mission_id=mission_id,
        reason=reason.strip() or "provider_quota",
        provider=provider.strip(),
        paused_at=paused_at,
        resume_after=paused_at + wait_s,
        completed_task_ids=completed,
        pending_task_ids=pending,
        paid_override_approved=False,
        detail=detail.strip(),
    )
    save_capacity_checkpoint(mission_dir, checkpoint)
    log.info(
        "capacity_wait: parked mission %s (provider=%s, reason=%s, "
        "done=%d, pending=%d, wait=%.1fs)",
        mission_id,
        checkpoint.provider,
        checkpoint.reason,
        len(checkpoint.completed_task_ids),
        len(checkpoint.pending_task_ids),
        wait_s,
    )
    return checkpoint


def can_auto_resume(
    checkpoint: CapacityWaitCheckpoint,
    now: float | None = None,
) -> bool:
    """Return True when the checkpoint is eligible to resume automatically."""
    current = float(time.time() if now is None else now)
    if checkpoint.paid_override_approved:
        return True
    return current >= checkpoint.resume_after


def resume_mission_from_capacity_wait(
    mission_id: str,
    *,
    mission_dir: Path,
    approve_paid_api: bool = False,
    now: float | None = None,
    force: bool = False,
) -> CapacityResumeResult:
    """Evaluate and update a ``WAITING_CAPACITY`` checkpoint for resume.

    - Never enables paid API spend unless ``approve_paid_api=True`` was passed
      explicitly by the caller.
    - When ``approve_paid_api=True``, updates ``paid_override_approved=True``
      atomically on disk and permits immediate resume.
    - When ``approve_paid_api=False``, resumes on subscription only when
      ``force=True`` or ``can_auto_resume(checkpoint, now)`` holds; otherwise
      stays parked with ``reason="cooldown_active"``.
    """
    checkpoint = load_capacity_checkpoint(mission_dir)
    if checkpoint is None:
        return CapacityResumeResult(
            mission_id=mission_id,
            resumed=False,
            paid_override_approved=False,
            completed_task_ids=(),
            pending_task_ids=(),
            reason="checkpoint_missing",
            checkpoint=None,
        )
    if checkpoint.mission_id != mission_id:
        return CapacityResumeResult(
            mission_id=mission_id,
            resumed=False,
            paid_override_approved=False,
            completed_task_ids=checkpoint.completed_task_ids,
            pending_task_ids=checkpoint.pending_task_ids,
            reason="mission_id_mismatch",
            checkpoint=checkpoint,
        )

    if approve_paid_api:
        updated = replace(
            checkpoint,
            paid_override_approved=True,
            state=MissionState.RUNNING.value,
        )
        save_capacity_checkpoint(mission_dir, updated)
        return CapacityResumeResult(
            mission_id=mission_id,
            resumed=True,
            paid_override_approved=True,
            completed_task_ids=updated.completed_task_ids,
            pending_task_ids=updated.pending_task_ids,
            reason="paid_override_approved",
            checkpoint=updated,
        )

    if not force and not can_auto_resume(checkpoint, now=now):
        return CapacityResumeResult(
            mission_id=mission_id,
            resumed=False,
            paid_override_approved=False,
            completed_task_ids=checkpoint.completed_task_ids,
            pending_task_ids=checkpoint.pending_task_ids,
            reason="cooldown_active",
            checkpoint=checkpoint,
        )

    updated = replace(checkpoint, state=MissionState.RUNNING.value)
    save_capacity_checkpoint(mission_dir, updated)
    return CapacityResumeResult(
        mission_id=mission_id,
        resumed=True,
        paid_override_approved=updated.paid_override_approved,
        completed_task_ids=updated.completed_task_ids,
        pending_task_ids=updated.pending_task_ids,
        reason="subscription_resumed",
        checkpoint=updated,
    )


__all__ = [
    "CAPACITY_CHECKPOINT_FILENAME",
    "CAPACITY_CHECKPOINT_VERSION",
    "DEFAULT_COOLDOWN_S",
    "WAITING_CAPACITY_STATE",
    "CapacityResumeResult",
    "CapacityWaitCheckpoint",
    "can_auto_resume",
    "clear_capacity_checkpoint",
    "load_capacity_checkpoint",
    "park_mission_for_capacity",
    "resume_mission_from_capacity_wait",
    "save_capacity_checkpoint",
]
