"""Operations supervisor with bounded backoff and causal failure diagnostics.

Tracks subsystem health probes, schedules bounded exponential backoff on
recovery retries, and preserves **causal failure chains** across retries:
when an initial root-cause error triggers subsequent retry/recovery failures,
the original root cause is never overwritten by secondary errors.
"""

from __future__ import annotations

import inspect
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

ProbeFn = Callable[[], bool | Awaitable[bool]]
RecoverFn = Callable[[], Any]


def compute_backoff_s(
    attempt: int,
    *,
    base_backoff_s: float = 1.0,
    max_backoff_s: float = 60.0,
) -> float:
    """Compute bounded exponential backoff in seconds for 1-indexed ``attempt``."""
    if attempt <= 0:
        return 0.0
    base = max(0.0, float(base_backoff_s))
    cap = max(base, float(max_backoff_s))
    delay = base * (2 ** min(attempt - 1, 20))
    return float(min(cap, delay))


@dataclass(frozen=True)
class FailureEvidence:
    """Single observed failure event in a subsystem's causal chain."""

    attempt: int
    error_type: str
    message: str
    timestamp: float
    phase: str = "probe"
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CausalFailureRecord:
    """Immutable causal diagnostic chain preserving the original root cause."""

    subsystem: str
    root_cause_type: str
    root_cause_message: str
    first_failed_at: float
    attempt_count: int
    evidence_chain: tuple[FailureEvidence, ...]
    last_error_type: str
    last_error_message: str
    recovered: bool = False
    recovered_at: float | None = None

    def with_follow_up(self, evidence: FailureEvidence) -> CausalFailureRecord:
        """Append a subsequent retry/recovery failure without overwriting the root cause."""
        return CausalFailureRecord(
            subsystem=self.subsystem,
            root_cause_type=self.root_cause_type,
            root_cause_message=self.root_cause_message,
            first_failed_at=self.first_failed_at,
            attempt_count=self.attempt_count + 1,
            evidence_chain=(*self.evidence_chain, evidence),
            last_error_type=evidence.error_type,
            last_error_message=evidence.message,
            recovered=False,
            recovered_at=None,
        )

    def mark_recovered(self, recovered_at: float) -> CausalFailureRecord:
        """Return a copy marked recovered while keeping the full forensic chain."""
        return CausalFailureRecord(
            subsystem=self.subsystem,
            root_cause_type=self.root_cause_type,
            root_cause_message=self.root_cause_message,
            first_failed_at=self.first_failed_at,
            attempt_count=self.attempt_count,
            evidence_chain=self.evidence_chain,
            last_error_type=self.last_error_type,
            last_error_message=self.last_error_message,
            recovered=True,
            recovered_at=recovered_at,
        )


@dataclass(frozen=True)
class SubsystemStatus:
    """Current health, backoff schedule, and active causal failure diagnostic."""

    name: str
    healthy: bool
    consecutive_failures: int
    retries_exhausted: bool
    backoff_s: float
    next_retry_at: float | None
    last_checked_at: float | None
    causal_record: CausalFailureRecord | None = None


@dataclass
class _SubsystemEntry:
    name: str
    probe: ProbeFn
    recover: RecoverFn | None = None
    max_retries: int = 5
    base_backoff_s: float = 1.0
    max_backoff_s: float = 60.0
    healthy: bool = True
    consecutive_failures: int = 0
    backoff_s: float = 0.0
    next_retry_at: float | None = None
    last_checked_at: float | None = None
    active_failure: CausalFailureRecord | None = None
    resolved_failures: list[CausalFailureRecord] = field(default_factory=list)


class OperationsSupervisor:
    """Tracks subsystem health probes, bounded retries, and causal failure chains."""

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._lock = threading.RLock()
        self._clock = clock or time.monotonic
        self._entries: dict[str, _SubsystemEntry] = {}

    def register_subsystem(
        self,
        name: str,
        probe: ProbeFn,
        *,
        recover: RecoverFn | None = None,
        max_retries: int = 5,
        base_backoff_s: float = 1.0,
        max_backoff_s: float = 60.0,
    ) -> None:
        """Register a subsystem health probe and optional recovery callback."""
        if not name or not name.strip():
            raise ValueError("subsystem name must be non-empty")
        with self._lock:
            self._entries[name] = _SubsystemEntry(
                name=name,
                probe=probe,
                recover=recover,
                max_retries=max(0, int(max_retries)),
                base_backoff_s=max(0.0, float(base_backoff_s)),
                max_backoff_s=max(0.0, float(max_backoff_s)),
            )

    def unregister_subsystem(self, name: str) -> None:
        with self._lock:
            self._entries.pop(name, None)

    def status(self, name: str) -> SubsystemStatus:
        with self._lock:
            entry = self._require_entry(name)
            return self._snapshot(entry)

    def failure_history(self, name: str) -> tuple[CausalFailureRecord, ...]:
        """Return resolved (and any currently active) causal failure records for ``name``."""
        with self._lock:
            entry = self._require_entry(name)
            items = list(entry.resolved_failures)
            if entry.active_failure is not None:
                items.append(entry.active_failure)
            return tuple(items)

    def check_subsystem(
        self,
        name: str,
        *,
        now: float | None = None,
        force: bool = False,
    ) -> SubsystemStatus:
        """Run a synchronous health probe and bounded recovery check for ``name``."""
        ts = self._clock() if now is None else float(now)
        with self._lock:
            entry = self._require_entry(name)
            probe = entry.probe
            recover = entry.recover
            can_retry = self._can_attempt_recovery(entry, ts, force=force)

        ok, probe_err = self._run_sync_probe(name, probe)
        if ok:
            return self._record_healthy(name, ts)

        self._record_failure(name, probe_err, ts, phase="probe")
        if recover is not None and can_retry:
            rec_ok, rec_err = self._run_sync_recover(name, recover)
            if rec_ok:
                ok_after, probe_after_err = self._run_sync_probe(name, probe)
                if ok_after:
                    return self._record_healthy(name, ts)
                if probe_after_err is not None:
                    self._record_failure(
                        name, probe_after_err, ts, phase="post_recovery_probe", bump_attempt=False
                    )
            elif rec_err is not None:
                self._record_failure(name, rec_err, ts, phase="recovery", bump_attempt=False)

        return self.status(name)

    async def check_subsystem_async(
        self,
        name: str,
        *,
        now: float | None = None,
        force: bool = False,
    ) -> SubsystemStatus:
        """Run an async (or sync) health probe and bounded recovery check for ``name``."""
        ts = self._clock() if now is None else float(now)
        with self._lock:
            entry = self._require_entry(name)
            probe = entry.probe
            recover = entry.recover
            can_retry = self._can_attempt_recovery(entry, ts, force=force)

        ok, probe_err = await self._run_async_probe(name, probe)
        if ok:
            return self._record_healthy(name, ts)

        self._record_failure(name, probe_err, ts, phase="probe")
        if recover is not None and can_retry:
            rec_ok, rec_err = await self._run_async_recover(name, recover)
            if rec_ok:
                ok_after, probe_after_err = await self._run_async_probe(name, probe)
                if ok_after:
                    return self._record_healthy(name, ts)
                if probe_after_err is not None:
                    self._record_failure(
                        name, probe_after_err, ts, phase="post_recovery_probe", bump_attempt=False
                    )
            elif rec_err is not None:
                self._record_failure(name, rec_err, ts, phase="recovery", bump_attempt=False)

        return self.status(name)

    def check_all(
        self,
        *,
        now: float | None = None,
        force: bool = False,
    ) -> dict[str, SubsystemStatus]:
        with self._lock:
            names = list(self._entries.keys())
        return {name: self.check_subsystem(name, now=now, force=force) for name in names}

    async def check_all_async(
        self,
        *,
        now: float | None = None,
        force: bool = False,
    ) -> dict[str, SubsystemStatus]:
        with self._lock:
            names = list(self._entries.keys())
        results: dict[str, SubsystemStatus] = {}
        for name in names:
            results[name] = await self.check_subsystem_async(name, now=now, force=force)
        return results

    def _require_entry(self, name: str) -> _SubsystemEntry:
        entry = self._entries.get(name)
        if entry is None:
            raise KeyError(f"Unknown subsystem {name!r}")
        return entry

    def _can_attempt_recovery(
        self, entry: _SubsystemEntry, ts: float, *, force: bool
    ) -> bool:
        if entry.max_retries > 0 and entry.consecutive_failures >= entry.max_retries:
            return False
        if force:
            return True
        if entry.next_retry_at is not None and ts < entry.next_retry_at:
            return False
        return True

    def _run_sync_probe(self, name: str, probe: ProbeFn) -> tuple[bool, tuple[str, str] | None]:
        try:
            result = probe()
            if inspect.isawaitable(result):
                raise TypeError(f"Subsystem {name!r} probe is async; call check_subsystem_async()")
            if bool(result):
                return True, None
            return False, ("ProbeReturnedFalse", f"Health probe for {name!r} returned False")
        except Exception as exc:  # broad-except: health probe can raise any subsystem exception
            log.warning("operations supervisor: probe for %r failed: %s", name, exc)
            return False, (type(exc).__name__, str(exc))

    async def _run_async_probe(
        self, name: str, probe: ProbeFn
    ) -> tuple[bool, tuple[str, str] | None]:
        try:
            result = probe()
            if inspect.isawaitable(result):
                result = await result
            if bool(result):
                return True, None
            return False, ("ProbeReturnedFalse", f"Health probe for {name!r} returned False")
        except Exception as exc:  # broad-except: async probe may raise any subsystem error
            log.warning("operations supervisor: async probe for %r failed: %s", name, exc)
            return False, (type(exc).__name__, str(exc))

    def _run_sync_recover(
        self, name: str, recover: RecoverFn
    ) -> tuple[bool, tuple[str, str] | None]:
        try:
            res = recover()
            if inspect.isawaitable(res):
                raise TypeError(
                    f"Subsystem {name!r} recover is async; call check_subsystem_async()"
                )
            return True, None
        except Exception as exc:  # broad-except: recovery hook failure is recorded in causal chain
            log.warning("operations supervisor: recovery for %r failed: %s", name, exc)
            return False, (type(exc).__name__, str(exc))

    async def _run_async_recover(
        self, name: str, recover: RecoverFn
    ) -> tuple[bool, tuple[str, str] | None]:
        try:
            res = recover()
            if inspect.isawaitable(res):
                await res
            return True, None
        except Exception as exc:  # broad-except: async recovery failure is recorded in causal chain
            log.warning("operations supervisor: async recovery for %r failed: %s", name, exc)
            return False, (type(exc).__name__, str(exc))

    def _record_healthy(self, name: str, ts: float) -> SubsystemStatus:
        with self._lock:
            entry = self._require_entry(name)
            if entry.active_failure is not None:
                entry.resolved_failures.append(entry.active_failure.mark_recovered(ts))
                entry.active_failure = None
            entry.healthy = True
            entry.consecutive_failures = 0
            entry.backoff_s = 0.0
            entry.next_retry_at = None
            entry.last_checked_at = ts
            return self._snapshot(entry)

    def _record_failure(
        self,
        name: str,
        err: tuple[str, str] | None,
        ts: float,
        *,
        phase: str,
        bump_attempt: bool = True,
    ) -> SubsystemStatus:
        err_type, err_msg = err or ("UnknownFailure", "Subsystem unhealthy")
        with self._lock:
            entry = self._require_entry(name)
            entry.healthy = False
            entry.last_checked_at = ts
            if bump_attempt:
                entry.consecutive_failures += 1
                entry.backoff_s = compute_backoff_s(
                    entry.consecutive_failures,
                    base_backoff_s=entry.base_backoff_s,
                    max_backoff_s=entry.max_backoff_s,
                )
                entry.next_retry_at = ts + entry.backoff_s

            evidence = FailureEvidence(
                attempt=max(1, entry.consecutive_failures),
                error_type=err_type,
                message=err_msg,
                timestamp=ts,
                phase=phase,
            )
            if entry.active_failure is None:
                entry.active_failure = CausalFailureRecord(
                    subsystem=name,
                    root_cause_type=err_type,
                    root_cause_message=err_msg,
                    first_failed_at=ts,
                    attempt_count=1,
                    evidence_chain=(evidence,),
                    last_error_type=err_type,
                    last_error_message=err_msg,
                )
            else:
                entry.active_failure = entry.active_failure.with_follow_up(evidence)
            return self._snapshot(entry)

    def _snapshot(self, entry: _SubsystemEntry) -> SubsystemStatus:
        exhausted = entry.max_retries > 0 and entry.consecutive_failures >= entry.max_retries
        return SubsystemStatus(
            name=entry.name,
            healthy=entry.healthy,
            consecutive_failures=entry.consecutive_failures,
            retries_exhausted=exhausted,
            backoff_s=entry.backoff_s,
            next_retry_at=entry.next_retry_at,
            last_checked_at=entry.last_checked_at,
            causal_record=entry.active_failure,
        )


__all__ = [
    "CausalFailureRecord",
    "FailureEvidence",
    "OperationsSupervisor",
    "SubsystemStatus",
    "compute_backoff_s",
]
