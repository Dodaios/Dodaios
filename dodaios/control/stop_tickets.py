"""STOP tickets and generation fencing (ADR-0058).

A single global generation counter fences every asynchronous unit of work
(chat turns, parked work callbacks, scheduled task ticks, armed approvals,
and mission callbacks). Each work unit receives a :class:`StopTicket` capturing
the generation at start time. When an emergency STOP fires, the generation
advances atomically:

* Any late output carrying a ticket from an earlier generation is deterministically
  discarded via :func:`should_discard_late_output` or :meth:`StopTicket.assert_valid`.
* Registered cancel callbacks are invoked and any tracked worker PIDs are
  honestly verified — processes that are still alive after cancel are reported
  in :attr:`StopReceipt.unverified_pids` rather than silently claimed stopped.
"""

from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_STILL_ACTIVE = 259


def _default_pid_is_alive(pid: int) -> bool:
    """Return ``True`` if an OS process with ``pid`` appears to still be running."""
    if pid <= 0:
        return False
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return int(exit_code.value) == _WIN_STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        log.debug("stop_tickets: pid %d already exited", pid)
        return False
    except PermissionError:
        log.debug("stop_tickets: pid %d alive (permission denied on probe)", pid)
        return True
    except OSError as exc:
        log.debug("stop_tickets: os.kill(%d, 0) failed: %s", pid, exc)
        return False
    return True


class StaleStopTicketError(RuntimeError):
    """Raised when a :class:`StopTicket` is validated after a newer STOP generation."""

    def __init__(
        self,
        ticket: StopTicket,
        *,
        current_generation: int,
        reason: str | None = None,
    ) -> None:
        self.ticket = ticket
        self.current_generation = current_generation
        self.reason = reason
        detail = f" ({reason})" if reason else ""
        super().__init__(
            f"Stale STOP ticket for scope={ticket.scope!r} owner={ticket.owner_id!r}: "
            f"ticket generation {ticket.generation} < current {current_generation}{detail}"
        )


@dataclass(frozen=True)
class StopTicket:
    """Immutable generation token issued when a unit of work begins."""

    generation: int
    scope: str
    owner_id: str = ""
    issued_at: float = field(default_factory=time.time)
    _fence: StopGenerationFence | None = field(repr=False, compare=False, hash=False, default=None)

    def is_valid(self) -> bool:
        """Return ``True`` while no STOP has advanced the fence past this ticket."""
        if self._fence is None:
            return False
        return self._fence.is_ticket_valid(self)

    def assert_valid(self) -> None:
        """Raise :class:`StaleStopTicketError` if a STOP invalidated this ticket."""
        if self._fence is None:
            raise StaleStopTicketError(
                self, current_generation=self.generation + 1, reason="unbound"
            )
        self._fence.assert_ticket_valid(self)


@dataclass(frozen=True)
class StopReceipt:
    """Honest accounting of a STOP transition."""

    generation: int
    reason: str
    stopped_count: int
    unverified_pids: tuple[int, ...] = ()
    stopped_at: float = field(default_factory=time.time)
    failed_callbacks: tuple[str, ...] = ()

    @property
    def all_verified(self) -> bool:
        """``True`` when no tracked worker PIDs remained alive or unverifiable."""
        return len(self.unverified_pids) == 0 and len(self.failed_callbacks) == 0

    def to_dict(self) -> dict[str, Any]:
        """Serialize for HTTP / telemetry responses."""
        return {
            "generation": self.generation,
            "reason": self.reason,
            "stopped_count": self.stopped_count,
            "unverified_pids": list(self.unverified_pids),
            "stopped_at": self.stopped_at,
            "failed_callbacks": list(self.failed_callbacks),
            "all_verified": self.all_verified,
        }


@dataclass
class _RegisteredScope:
    registration_id: str
    scope: str
    callback: Callable[[str], Any] | None = None
    pid: int | None = None
    is_alive: Callable[[], bool] | None = None


class StopGenerationFence:
    """Thread-safe monotonic STOP generation fence and worker verifier."""

    def __init__(
        self,
        *,
        pid_alive_fn: Callable[[int], bool] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._generation = 0
        self._last_reason: str | None = None
        self._last_stopped_at: float | None = None
        self._scopes: dict[str, _RegisteredScope] = {}
        self._pid_verifiers: dict[str, Callable[[], list[int] | tuple[int, ...]]] = {}
        self._pid_alive = pid_alive_fn or _default_pid_is_alive

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    @property
    def last_reason(self) -> str | None:
        with self._lock:
            return self._last_reason

    @property
    def last_stopped_at(self) -> float | None:
        with self._lock:
            return self._last_stopped_at

    def issue_ticket(self, scope: str, owner_id: str = "") -> StopTicket:
        """Mint a :class:`StopTicket` bound to the current generation."""
        with self._lock:
            return StopTicket(
                generation=self._generation,
                scope=scope,
                owner_id=owner_id,
                issued_at=time.time(),
                _fence=self,
            )

    def is_ticket_valid(self, ticket: StopTicket) -> bool:
        """Return ``True`` when the fence has not advanced past ``ticket.generation``."""
        with self._lock:
            return ticket.generation >= self._generation

    def assert_ticket_valid(self, ticket: StopTicket) -> None:
        """Raise :class:`StaleStopTicketError` when ``ticket`` is from an earlier generation."""
        with self._lock:
            current = self._generation
            reason = self._last_reason
        if ticket.generation < current:
            raise StaleStopTicketError(ticket, current_generation=current, reason=reason)

    def should_discard_late_output(self, ticket: StopTicket) -> bool:
        """Return ``True`` when asynchronous output carrying ``ticket`` must be dropped."""
        return not self.is_ticket_valid(ticket)

    def register_scope(
        self,
        scope: str,
        *,
        callback: Callable[[str], Any] | None = None,
        pid: int | None = None,
        is_alive: Callable[[], bool] | None = None,
        registration_id: str | None = None,
    ) -> str:
        """Register a cancellable scope and/or worker PID for STOP verification."""
        reg_id = registration_id or uuid.uuid4().hex
        with self._lock:
            self._scopes[reg_id] = _RegisteredScope(
                registration_id=reg_id,
                scope=scope,
                callback=callback,
                pid=pid,
                is_alive=is_alive,
            )
        return reg_id

    def unregister_scope(self, registration_id: str) -> None:
        """Remove a previously registered scope or worker."""
        with self._lock:
            self._scopes.pop(registration_id, None)

    def register_pid_verifier(
        self,
        verifier: Callable[[], list[int] | tuple[int, ...]],
        *,
        verifier_id: str | None = None,
    ) -> str:
        """Register a hook returning PIDs still alive after STOP is triggered."""
        vid = verifier_id or uuid.uuid4().hex
        with self._lock:
            self._pid_verifiers[vid] = verifier
        return vid

    def unregister_pid_verifier(self, verifier_id: str) -> None:
        """Remove a registered PID verifier hook."""
        with self._lock:
            self._pid_verifiers.pop(verifier_id, None)

    def trigger_stop(self, reason: str = "user_stop") -> StopReceipt:
        """Atomically advance the generation, cancel scopes, and verify worker PIDs."""
        now = time.time()
        with self._lock:
            self._generation += 1
            generation = self._generation
            self._last_reason = reason
            self._last_stopped_at = now
            scopes_snapshot = list(self._scopes.values())
            verifiers_snapshot = list(self._pid_verifiers.items())

        stopped_count = 0
        unverified_pids: list[int] = []
        failed_callbacks: list[str] = []
        removable_ids: list[str] = []

        for entry in scopes_snapshot:
            cb_failed = False
            if entry.callback is not None:
                try:
                    entry.callback(reason)
                except Exception as exc:  # broad-except: isolate failing stop callback
                    cb_failed = True
                    failed_callbacks.append(entry.scope)
                    log.warning(
                        "stop_tickets: cancel callback for scope %r failed (gen=%d): %s",
                        entry.scope,
                        generation,
                        exc,
                    )

            still_alive = self._check_entry_alive(entry, generation)
            if still_alive:
                if entry.pid is not None and entry.pid not in unverified_pids:
                    unverified_pids.append(entry.pid)
            else:
                if not cb_failed:
                    stopped_count += 1
                    removable_ids.append(entry.registration_id)

        for vid, verifier in verifiers_snapshot:
            try:
                remaining = verifier()
            except Exception as exc:  # broad-except: report verifier error honestly
                log.warning(
                    "stop_tickets: pid verifier %r raised during STOP (gen=%d): %s",
                    vid,
                    generation,
                    exc,
                )
                failed_callbacks.append(f"verifier:{vid}")
                continue
            for pid in remaining:
                if pid not in unverified_pids:
                    unverified_pids.append(int(pid))

        if removable_ids:
            with self._lock:
                for reg_id in removable_ids:
                    self._scopes.pop(reg_id, None)

        log.info(
            "stop_tickets: STOP triggered (gen=%d, reason=%s, stopped=%d, unverified_pids=%s)",
            generation,
            reason,
            stopped_count,
            unverified_pids,
        )
        return StopReceipt(
            generation=generation,
            reason=reason,
            stopped_count=stopped_count,
            unverified_pids=tuple(unverified_pids),
            stopped_at=now,
            failed_callbacks=tuple(failed_callbacks),
        )

    def _check_entry_alive(self, entry: _RegisteredScope, generation: int) -> bool:
        """Check whether a registered worker still appears alive after cancel."""
        if entry.is_alive is not None:
            try:
                return bool(entry.is_alive())
            except Exception as exc:  # broad-except: unverifiable liveness stays unverified
                log.warning(
                    "stop_tickets: liveness check failed for scope %r (gen=%d): %s",
                    entry.scope,
                    generation,
                    exc,
                )
                return True
        if entry.pid is not None:
            try:
                return bool(self._pid_alive(entry.pid))
            except Exception as exc:  # broad-except: unverifiable PID stays unverified
                log.warning(
                    "stop_tickets: pid check failed for pid=%d scope=%r (gen=%d): %s",
                    entry.pid,
                    entry.scope,
                    generation,
                    exc,
                )
                return True
        return False


def should_discard_late_output(ticket: StopTicket) -> bool:
    """Return ``True`` when late output carrying ``ticket`` is stale and must be dropped."""
    return not ticket.is_valid()


_PROCESS_STOP_FENCE: StopGenerationFence | None = None
_FENCE_LOCK = threading.Lock()


def get_stop_fence() -> StopGenerationFence:
    """Return the process-wide :class:`StopGenerationFence`, created on first use."""
    global _PROCESS_STOP_FENCE
    with _FENCE_LOCK:
        if _PROCESS_STOP_FENCE is None:
            _PROCESS_STOP_FENCE = StopGenerationFence()
        return _PROCESS_STOP_FENCE


def reset_stop_fence() -> StopGenerationFence:
    """Replace the process-wide fence with a fresh instance (primarily for tests)."""
    global _PROCESS_STOP_FENCE
    with _FENCE_LOCK:
        _PROCESS_STOP_FENCE = StopGenerationFence()
        return _PROCESS_STOP_FENCE


__all__ = [
    "StaleStopTicketError",
    "StopGenerationFence",
    "StopReceipt",
    "StopTicket",
    "get_stop_fence",
    "reset_stop_fence",
    "should_discard_late_output",
]
