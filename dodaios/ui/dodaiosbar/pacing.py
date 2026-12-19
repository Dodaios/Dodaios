"""Scheduling for the native bar. Only the Tk thread touches timer handles."""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable, Iterator

log = logging.getLogger(__name__)
# Yield to native input even when the backend produces work continuously.
MAX_COMMANDS = 16
COMMAND_BUDGET_S = 0.003
IDLE_FRAME_MS = 500
Z_ORDER_GUARD_IDLE_MS = 2500
CURSOR_MONITOR_IDLE_MS = 1000
WATCHDOG_IDLE_MS = 2000
LOOP_WAKER_IDLE_S = 2.0


def next_motion_frame(started: float, previous_due: float, interval: float) -> float:
    """Compensate for a late Tk timer without accumulating a burst of redraws."""
    # A pointer or key can preempt the timer. Reset the schedule on an
    # early wake or a missed full frame and catch up only within one frame.
    if not 0 <= started - previous_due < interval:
        return started + interval
    return previous_due + interval


def batch(commands: queue.Queue[Callable[[], None]]) -> Iterator[Callable[[], None]]:
    """Yield control back to Tk after a few commands or a single slow one."""
    deadline = time.perf_counter() + COMMAND_BUDGET_S
    for _ in range(MAX_COMMANDS):
        try:
            yield commands.get_nowait()
        except queue.Empty:  # Normal end of a queue poll.
            return
        if time.perf_counter() >= deadline:
            return


# Position writes can wait for a config lock or a slow filesystem. Keep them
# serialized in the desktop process, even when a separate process owns Tk.
_position_lock = threading.Lock()
_pending_position: tuple[int, int, tuple[float, float]] | None = None
_saving = False


def save_position(x: int, y: int, rel: tuple[float, float]) -> None:
    global _pending_position, _saving
    with _position_lock:
        _pending_position = x, y, rel
        if _saving:
            return
        _saving = True
        try:
            threading.Thread(target=_save_positions, name="bar-position", daemon=True).start()
        except RuntimeError:
            _saving = False
            log.warning("Could not start bar position writer", exc_info=True)


def _save_positions() -> None:
    global _pending_position, _saving
    while True:
        with _position_lock:
            if _pending_position is None:
                _saving = False
                return
            (x, y, rel), _pending_position = _pending_position, None
        try:
            from dodaios.core.config_writer import DEFAULT_CONFIG_FILE
            from dodaios.ui.dodaiosbar.interaction import save_jarvisbar_position

            save_jarvisbar_position(DEFAULT_CONFIG_FILE, x, y, rel=rel)
        except (OSError, ValueError, ImportError, RuntimeError, TypeError):
            log.warning("Could not persist bar position", exc_info=True)
