"""The app's own window can live in another process than the backend.

The desktop shell draws the interface in a child process. A dictation asks
"is our own window in front?" to decide between writing the text into the
app's focused field and pasting it with a keystroke. Comparing the foreground
window's process with ``os.getpid()`` alone answered "no" for the app's own
window, so every dictation into the app took the keystroke route.
"""
from __future__ import annotations

import os

from dodaios.platform import own_windows


def test_the_backend_process_owns_its_windows() -> None:
    assert own_windows.owns_window_pid(os.getpid())


def test_a_registered_shell_process_counts_until_it_is_gone() -> None:
    shell_pid = os.getpid() + 100_000
    assert not own_windows.owns_window_pid(shell_pid)
    own_windows.register_window_process(shell_pid)
    try:
        assert own_windows.owns_window_pid(shell_pid)
    finally:
        own_windows.unregister_window_process(shell_pid)
    # A process id is reused by the system: a closed shell must not leave a
    # foreign program looking like this app.
    assert not own_windows.owns_window_pid(shell_pid)


def test_no_process_id_is_never_ours() -> None:
    own_windows.register_window_process(0)
    own_windows.register_window_process(-1)
    assert not own_windows.owns_window_pid(0)
    assert not own_windows.owns_window_pid(-1)
    own_windows.unregister_window_process(424242)  # unknown: no error
