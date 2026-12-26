"""Whether the person was dictating when the app last closed.

The on-device dictation engine is started by the first dictation and given
back after a while without one (:mod:`dodaios.dictation.idle_release`). A
restart ends it with the app, and the next dictation then waits for a cold
start, which takes from seconds to more than two minutes. The app restarts
itself several times a day to take in new code, often minutes after the last
dictation: on 2026-12-15 two dictations made right after a restart at 09:01
were lost to that wait.

This module keeps the time of the last dictation in a small file. At the next
start the engine is warmed again if, without the restart, it would still be
running. Somebody who does not dictate keeps an app without the engine.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from loguru import logger

FILE_NAME = "dictation_last_use"

#: The file is written at most this often; a restart then misjudges the last
#: use by no more than this.
_WRITE_EVERY_S = 30.0

#: What a restart itself takes, added to the idle window.
RESTART_ALLOWANCE_S = 180.0

#: With the idle release switched off the engine never ends on its own; then a
#: dictation within this time counts as "in use".
WITHOUT_RELEASE_S = 24 * 3600.0

_lock = threading.Lock()
_last_write: dict[str, float] = {}


def note(folder: Path) -> None:
    """Record that a dictation is happening now. Never raises."""
    now = time.time()
    key = str(folder)
    with _lock:
        if now - _last_write.get(key, 0.0) < _WRITE_EVERY_S:
            return
        _last_write[key] = now
    try:
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / f"{FILE_NAME}.{os.getpid()}.tmp"
        # Rounded down: a time rounded up lies in the future for half a second.
        tmp.write_text(str(int(now)), encoding="utf-8")
        os.replace(tmp, folder / FILE_NAME)
    except OSError as exc:
        logger.debug("Dictation: the time of this dictation could not be kept ({})", exc)


def was_in_use(folder: Path, idle_s: float) -> bool:
    """Whether an engine released after ``idle_s`` would still run but for the restart."""
    try:
        last = float((folder / FILE_NAME).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        # No dictation was ever recorded, or the file is unreadable: start cold.
        return False
    window = idle_s + RESTART_ALLOWANCE_S if idle_s > 0 else WITHOUT_RELEASE_S
    return 0.0 <= time.time() - last <= window
