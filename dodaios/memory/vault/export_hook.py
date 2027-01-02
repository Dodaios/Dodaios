"""Debounced trigger for the shared agent-memory export.

SDD-AGENT-MEMORY-002 WS1 follow-up: instead of relying only on the scheduled
task, every committed vault mutation schedules one export run after a quiet
period, so the shared INBOX sees new memories close to real time. The export
is idempotent (content-hash state), so extra runs cost nothing when nothing
changed. Everything here is best-effort: a missing runtime or a failed export
is logged, never raised into the write path.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from threading import Timer as _Timer

log = logging.getLogger(__name__)

_DEBOUNCE_SECONDS = 120.0
_MEMORY_PS1 = (
    Path.home()
    / "Documents"
    / "Codex"
    / "SharedAgentMemory"
    / "Runtime"
    / "memory.ps1"
)

_lock = threading.Lock()
_timer: threading.Timer | None = None


def _run_export(data_dir: Path) -> None:
    if not _MEMORY_PS1.is_file():
        return
    try:
        from dodaios.memory.vault import shared_export

        report = shared_export.export(
            data_dir=data_dir,
            export_dir=data_dir / ".memory-export",
            memory_ps1=_MEMORY_PS1,
        )
        if report.get("status") not in ("ok", "degraded"):
            log.warning("shared memory export finished degraded: %s", report.get("error"))
    except Exception:  # broad-except: best-effort background export must never break the vault write path
        log.exception("shared memory export failed")


def notify_vault_changed(db_path: str | Path) -> None:
    """Schedule an export ``_DEBOUNCE_SECONDS`` after the last vault mutation."""
    global _timer
    if str(db_path) == ":memory:" or not _MEMORY_PS1.is_file():
        return
    data_dir = Path(db_path).resolve().parent.parent
    with _lock:
        if _timer is not None:
            _timer.cancel()
        # Use the Timer bound at import time so tests patching threading.Timer on
        # vault.store do not intercept the background export debounce.
        _timer = _Timer(_DEBOUNCE_SECONDS, _run_export, args=(data_dir,))
        _timer.daemon = True
        _timer.start()
