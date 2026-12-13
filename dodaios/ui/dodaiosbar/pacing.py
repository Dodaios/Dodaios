"""Scheduling for the native bar. Only the Tk thread touches timer handles."""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)
# Yield to native input even when the backend produces work continuously.
MAX_COMMANDS = 16
COMMAND_BUDGET_S = 0.003
IDLE_FRAME_MS = 500


class FrameClock:
    """One replaceable timer. A pointer edge can preempt even a long idle wait."""

    def __init__(self) -> None:
        self.timer: str | None = None
        self.immediate = False
        self.settled = False

    def cancel(self, root: Any) -> None:
        if self.timer is not None:
            root.after_cancel(self.timer)
            self.timer = None
        self.immediate = False

    def request(self, root: Any, paint: Callable[[], None]) -> None:
        if self.immediate:
            return
        self.cancel(root)
        self.timer = root.after(0, paint)
        self.immediate = True

    def begin(self) -> None:
        self.timer = None
        self.immediate = False

    def schedule(self, root: Any, paint: Callable[[], None], delay: int) -> None:
        # A reentrant native event may have asked for the next frame already.
        if self.timer is None:
            self.timer = root.after(delay, paint)


def drain(commands: queue.Queue[Callable[[], None]]) -> bool:
    """Process a bounded batch in FIFO order. Return whether any work ran."""
    deadline = time.perf_counter() + COMMAND_BUDGET_S
    for i in range(MAX_COMMANDS):
        try:
            command = commands.get_nowait()
        except queue.Empty:
            return i > 0
        try:
            command()
        except Exception:  # noqa: BLE001 - one failed action must not stop input
            log.exception("Bar UI command failed")
        if time.perf_counter() >= deadline:
            break
    return True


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
        except Exception:  # noqa: BLE001 - a later drop may still save successfully
            log.warning("Could not persist bar position", exc_info=True)
