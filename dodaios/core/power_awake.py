"""Keep the host computer awake while coding-agent turns are actively running.

Portions adapted from pingdotgg/t3code (host keep-awake lifecycle while active
agent turns run), MIT License, Copyright (c) 2026 T3 Tools Inc. Full text:
third_party/t3code/LICENSE.

Design:
- Ref-counted leases (keyed by ``lease_id``, e.g. ``turn:<turn_id>``) so
  multiple concurrent turns share one OS sleep-inhibition assertion and the
  last finishing turn releases it cleanly.
- Opt-in via ``[agentic_ide] keep_awake`` in ``jarvis.toml``. Toggling the
  setting on/off applies live immediately even if turns are already running.
- Cross-platform with zero external dependencies and safe headless fallback:
  - Windows: ``SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)``
    executed on a dedicated daemon worker thread (because Windows stores
    execution state per thread).
  - macOS: ``caffeinate -i -w <pid>`` subprocess (``NO_WINDOW_CREATIONFLAGS``).
  - Linux: ``systemd-inhibit --what=idle:sleep --mode=block sleep infinity``
    subprocess when ``systemd-inhibit`` is available, else ``supported=False``.
"""

from __future__ import annotations

import ctypes
import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

# Windows SetThreadExecutionState flags (winbase.h).
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


@dataclass(frozen=True, slots=True)
class KeepAwakeStatus:
    """Observable status of the host keep-awake manager."""

    enabled: bool
    supported: bool
    active: bool
    active_leases: int
    platform: str
    mechanism: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "supported": self.supported,
            "active": self.active,
            "active_leases": self.active_leases,
            "platform": self.platform,
            "mechanism": self.mechanism,
        }


class _WindowsAwakeBackend:
    """Calls ``SetThreadExecutionState`` from one dedicated daemon thread."""

    mechanism = "set_thread_execution_state"

    def __init__(self, setter: Callable[[int], int] | None = None) -> None:
        self._setter = setter
        self._queue: queue.Queue[bool | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def _call(self, flags: int) -> None:
        if self._setter is not None:
            self._setter(flags)
            return
        kernel32 = getattr(ctypes, "windll", None)
        if kernel32 is None:
            return
        res = kernel32.kernel32.SetThreadExecutionState(flags)
        if res == 0:
            log.debug("keep_awake: SetThreadExecutionState(0x%x) returned 0", flags)

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._worker,
                name="dodaios-keep-awake",
                daemon=True,
            )
            self._thread.start()

    def _worker(self) -> None:
        while True:
            want_awake = self._queue.get()
            if want_awake is None:
                try:
                    self._call(_ES_CONTINUOUS)
                except OSError as exc:
                    log.debug("keep_awake: windows release on shutdown failed: %s", exc)
                return
            flags = (_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED) if want_awake else _ES_CONTINUOUS
            try:
                self._call(flags)
            except (OSError, AttributeError, RuntimeError) as exc:
                log.warning("keep_awake: SetThreadExecutionState failed: %s", exc)

    def set_awake(self, awake: bool) -> bool:
        self._ensure_thread()
        self._queue.put(bool(awake))
        return True

    def close(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                self._queue.put(None)
                self._thread.join(timeout=1.0)
            self._thread = None


class _SubprocessAwakeBackend:
    """Holds a sleep-inhibiting child process (macOS caffeinate / Linux systemd-inhibit)."""

    def __init__(self, argv: list[str], mechanism: str) -> None:
        self._argv = list(argv)
        self.mechanism = mechanism
        self._proc: subprocess.Popen[bytes] | None = None

    def set_awake(self, awake: bool) -> bool:
        if awake:
            if self._proc is not None and self._proc.poll() is None:
                return True
            try:
                self._proc = subprocess.Popen(
                    self._argv,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=NO_WINDOW_CREATIONFLAGS,
                )
                return True
            except OSError as exc:
                log.warning("keep_awake: failed to spawn %s: %s", self._argv[0], exc)
                self._proc = None
                return False
        self._stop()
        return True

    def _stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    log.debug("keep_awake: %s did not exit cleanly; killing", self.mechanism)
                    proc.kill()
                    proc.wait(timeout=1.0)
        except OSError as exc:
            log.debug("keep_awake: stopping %s raised %s", self.mechanism, exc)

    def close(self) -> None:
        self._stop()


class _NoopAwakeBackend:
    mechanism = "none"

    def set_awake(self, awake: bool) -> bool:
        return False

    def close(self) -> None:
        return


def _detect_backend(platform_name: str | None = None) -> tuple[Any, bool]:
    plat = platform_name or sys.platform
    if plat == "win32":
        return _WindowsAwakeBackend(), True
    if plat == "darwin":
        caffeinate = shutil.which("caffeinate")
        if caffeinate:
            argv = [caffeinate, "-i", "-w", str(os.getpid())]
            return _SubprocessAwakeBackend(argv, "caffeinate"), True
        return _NoopAwakeBackend(), False
    inhibit = shutil.which("systemd-inhibit")
    if inhibit:
        return (
            _SubprocessAwakeBackend(
                [
                    inhibit,
                    "--what=idle:sleep",
                    "--who=Dodaios",
                    "--why=Coding agent turn running",
                    "--mode=block",
                    "sleep",
                    "infinity",
                ],
                "systemd_inhibit",
            ),
            True,
        )
    return _NoopAwakeBackend(), False


class KeepAwakeManager:
    """Ref-counted sleep-inhibition manager tied to active agent turns."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        backend: Any | None = None,
        supported: bool | None = None,
        platform_name: str | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._platform = platform_name or sys.platform
        if backend is None:
            detected_backend, detected_supported = _detect_backend(self._platform)
            self._backend = detected_backend
            self._supported = detected_supported if supported is None else bool(supported)
        else:
            self._backend = backend
            self._supported = True if supported is None else bool(supported)
        self._enabled = bool(enabled)
        self._leases: set[str] = set()
        self._os_active = False

    def _reconcile_locked(self) -> None:
        want = self._enabled and self._supported and bool(self._leases)
        if want == self._os_active:
            return
        if want:
            self._os_active = bool(self._backend.set_awake(True))
        else:
            self._backend.set_awake(False)
            self._os_active = False

    def set_enabled(self, enabled: bool) -> KeepAwakeStatus:
        with self._lock:
            self._enabled = bool(enabled)
            self._reconcile_locked()
            return self._status_locked()

    def acquire(self, lease_id: str) -> bool:
        """Hold a keep-awake lease for ``lease_id`` (idempotent per id)."""
        key = str(lease_id).strip()
        if not key:
            return False
        with self._lock:
            self._leases.add(key)
            self._reconcile_locked()
            return self._os_active

    def release(self, lease_id: str) -> bool:
        """Release a previously acquired lease for ``lease_id``."""
        key = str(lease_id).strip()
        if not key:
            return False
        with self._lock:
            self._leases.discard(key)
            self._reconcile_locked()
            return self._os_active

    def status(self) -> KeepAwakeStatus:
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> KeepAwakeStatus:
        return KeepAwakeStatus(
            enabled=self._enabled,
            supported=self._supported,
            active=self._os_active,
            active_leases=len(self._leases),
            platform=self._platform,
            mechanism=str(getattr(self._backend, "mechanism", "none")),
        )

    def close(self) -> None:
        with self._lock:
            self._leases.clear()
            self._os_active = False
            self._backend.close()


_singleton_lock = threading.Lock()
_singleton: KeepAwakeManager | None = None


def _initial_enabled_from_config() -> bool:
    try:
        from dodaios.core.config import load_config

        cfg = load_config()
        ide_cfg = getattr(cfg, "agentic_ide", None)
        return bool(getattr(ide_cfg, "keep_awake", False))
    except Exception as exc:  # noqa: BLE001  # broad-except: config boot boundary, safe default off
        log.debug("keep_awake: could not read initial config (defaulting off): %s", exc)
        return False


def keep_awake_manager() -> KeepAwakeManager:
    """Return the process-wide :class:`KeepAwakeManager` singleton."""
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = KeepAwakeManager(enabled=_initial_enabled_from_config())
        return _singleton


def acquire_turn_awake(turn_id: str) -> None:
    """Acquire a keep-awake lease for a running turn (best-effort, never raises)."""
    try:
        keep_awake_manager().acquire(f"turn:{turn_id}")
    except Exception as exc:  # noqa: BLE001  # broad-except: best-effort OS lock, never fail a turn
        log.debug("keep_awake: acquire failed for %s: %s", turn_id, exc)


def release_turn_awake(turn_id: str) -> None:
    """Release a turn's keep-awake lease (best-effort, never raises)."""
    try:
        keep_awake_manager().release(f"turn:{turn_id}")
    except Exception as exc:  # noqa: BLE001  # broad-except: best-effort OS lock, never fail a turn
        log.debug("keep_awake: release failed for %s: %s", turn_id, exc)
