"""Self-input suppression for the Escape-to-cancel listener.

The Computer-Use engine can legitimately SEND an Escape keystroke as part
of a mission (close a dialog, leave a menu). OS-level hotkey listeners see
synthetic input exactly like human input, so without suppression Jarvis
would cancel itself the moment it types Esc.

The actuation layer stamps a monotonic timestamp right before it
synthesizes any combo containing Escape. Each stamp explains ONE Escape
hotkey event within ``SUPPRESS_WINDOW_MS``; a second one is the person's and
cancels. Thread-safe (actuation runs off the event loop).
"""

from __future__ import annotations

import threading
import time
from collections import deque

SUPPRESS_WINDOW_MS = 400

_ESC_NAMES = frozenset({"esc", "escape"})

_lock = threading.Lock()
_synthetic_esc_ns: deque[int] = deque(maxlen=16)


def stamp_if_escape(keys: list[str] | tuple[str, ...]) -> bool:
    """Record "Jarvis is about to type Esc" when the combo contains it."""
    if not any(str(k).strip().lower() in _ESC_NAMES for k in keys):
        return False
    with _lock:
        _synthetic_esc_ns.append(time.monotonic_ns())
    return True


def esc_recently_synthesized(
    window_ms: int = SUPPRESS_WINDOW_MS,
) -> bool:
    """True when a fresh Jarvis-typed Esc explains this hotkey hit; it is used up by that."""
    oldest = time.monotonic_ns() - window_ms * 1_000_000
    with _lock:
        for stamp in _synthetic_esc_ns:
            if stamp > oldest:
                _synthetic_esc_ns.remove(stamp)
                return True
    return False


def reset() -> None:
    """Test hook: forget any previous stamp."""
    with _lock:
        _synthetic_esc_ns.clear()


__all__ = [
    "SUPPRESS_WINDOW_MS",
    "esc_recently_synthesized",
    "reset",
    "stamp_if_escape",
]
