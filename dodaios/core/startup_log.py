"""How long each start took, written down at every start.

The app restarts several times a day, and how long a start takes was only
known to somebody who started it by hand with ``JARVIS_BOOT_PROFILE=1`` and
read the console. Whether a change made starting faster or slower on the
person's own machine could not be answered afterwards.

Every start now leaves one line in the log and one row in
``<data>/state/startup_times.jsonl``: the seconds from the launcher's first
line to each point a person notices. The clock starts inside the process, so
the interpreter's own start is not in it.

- ``serving``: the port answers; the window can be created.
- ``window_painted``: the window reported its first paint.
- ``interactive``: the real app answers requests; the window stops waiting.
- ``services``: the background services are up.

Marking is a clock read and a dict write. The file is written once, off the
event loop, after ``services``.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

FILE_NAME = "startup_times.jsonl"

#: Rows kept; older starts are dropped when the file is rewritten.
KEEP_ROWS = 500

_lock = threading.Lock()
_t0: float | None = None
_marks: dict[str, float] = {}
_written = False


def begin() -> None:
    """Start the clock. The first call wins; later calls change nothing."""
    global _t0
    with _lock:
        if _t0 is None:
            _t0 = time.perf_counter()


def mark(name: str) -> None:
    """Note that ``name`` was reached now. The first time counts; unknown clock: ignored."""
    now = time.perf_counter()
    with _lock:
        if _t0 is not None and name not in _marks:
            _marks[name] = round(now - _t0, 3)


def marks() -> dict[str, float]:
    with _lock:
        return dict(_marks)


def finish(folder: Path, *, kind: str) -> dict[str, object] | None:
    """Write this start's row and log line, once. Never raises.

    ``kind`` says which entry point started (``desktop`` or ``headless``).
    """
    global _written
    with _lock:
        if _written or _t0 is None:
            return None
        _written = True
        row: dict[str, object] = {"at": round(time.time()), "kind": kind, "pid": os.getpid()}
        row.update(_marks)
    # Imported here: ``begin`` runs on the launcher's first lines and stays a clock read.
    from loguru import logger

    logger.info(
        "Startup ({}): {}",
        kind,
        ", ".join(f"{name} after {value:.1f} s" for name, value in row.items() if name in _marks)
        or "no point was reached",
    )
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / FILE_NAME
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:  # the first start that writes: there are no earlier rows
            lines = []
        lines.append(json.dumps(row))
        tmp = folder / f"{FILE_NAME}.{os.getpid()}.tmp"
        tmp.write_text("\n".join(lines[-KEEP_ROWS:]) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        logger.info("Startup times could not be written ({}); the log line above has them", exc)
    return row


def finish_in_background(folder: Path, *, kind: str) -> None:
    """:func:`finish` on a short thread, so the caller's loop never waits for the disk."""
    threading.Thread(
        target=finish, args=(folder,), kwargs={"kind": kind}, name="startup-times", daemon=True
    ).start()


def services_up(kind: str, profile_mark: Callable[[str], None] | None = None) -> None:
    """The background services are up: mark it and write this start's row."""
    if profile_mark is not None:
        profile_mark("server_start_total")
    from dodaios.core.config import DATA_DIR

    mark("services")
    finish_in_background(DATA_DIR / "state", kind=kind)


def _reset_for_tests() -> None:
    global _t0, _written
    with _lock:
        _t0 = None
        _written = False
        _marks.clear()
