"""Which processes draw this app's own windows.

The backend is not always the process that owns the window the person looks at:
the desktop shell can run the interface in a child process. Code that asks "is
our own window in front?" by comparing the foreground window's process with
``os.getpid()`` then answers "no" while the app is in front, and treats its own
window as a foreign program.

A shell that puts the interface into another process registers that process
here. The registry holds process ids only and works the same on every platform;
what reads the foreground window stays platform code elsewhere.
"""

from __future__ import annotations

import os
import threading

_lock = threading.Lock()
_window_pids: set[int] = set()


def register_window_process(pid: int) -> None:
    """Record ``pid`` as a process that owns windows of this app."""
    if pid > 0:
        with _lock:
            _window_pids.add(int(pid))


def unregister_window_process(pid: int) -> None:
    """Forget ``pid``: its windows are gone, and the id may be reused."""
    with _lock:
        _window_pids.discard(int(pid))


def owns_window_pid(pid: int) -> bool:
    """Does a window of process ``pid`` belong to this app?"""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    with _lock:
        return int(pid) in _window_pids


__all__ = ["owns_window_pid", "register_window_process", "unregister_window_process"]
