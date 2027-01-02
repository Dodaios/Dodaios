"""A desktop start that finds the background service on its port.

The background service keeps routines and channels alive after a quit and
holds the single-instance lock and the admin port. A launch used to find out
by failing five binds, 1.7 s measured, read that as "already running", looked
for a window that does not exist and left the fast start for the classic one,
which only then asked the service to hand back.

Asked here before the first bind, the service shuts down while this process
is still starting, and the fast start continues. Nothing heavy is imported at
module load: the launcher imports this before it binds.
"""

from __future__ import annotations

import logging
import socket
import time
from collections.abc import Callable
from typing import Any

HOST = "127.0.0.1"


def port_answers(host: str, port: int) -> bool:
    """Whether something accepts connections on ``host:port`` right now."""
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:  # refused or unreachable: nobody listens there
        return False


def ask(
    host: str,
    port: int,
    *,
    wait_s: float = 20.0,
    poll_s: float = 0.1,
    _find_pid: Callable[[], int | None] | None = None,
    _request: Callable[[], None] | None = None,
    _port_held: Callable[[str, int], bool] = port_answers,
    _sleep: Callable[[float], None] = time.sleep,
    _now: Callable[[], float] = time.monotonic,
) -> bool:
    """Ask a running background service to hand back, then wait for the port.

    Returns ``True`` when a service was asked. The caller removes the request
    once it holds the lock (:func:`finish`): a request left behind keeps the
    next service from starting for two minutes. A service that does not let go
    within ``wait_s`` leaves the port held; the bind then fails as before and
    the classic start stops the service.
    """
    try:
        from dodaios.core import background_service as bg

        if (bg.read_marker() or {}).get("persistent"):
            return False
        find_pid = bg.service_pid if _find_pid is None else _find_pid
        if find_pid() is None:
            return False
        (bg.request_handover if _request is None else _request)()
    except (ImportError, OSError):  # an unreadable service state must not stop a start
        logging.getLogger(__name__).warning(
            "asking the background service to hand back failed", exc_info=True
        )
        return False
    deadline = _now() + wait_s
    while _now() < deadline and _port_held(host, port):
        _sleep(poll_s)
    return True


def clear() -> None:
    """Remove the hand-back request. A leftover one ages out after two minutes."""
    try:
        from dodaios.core.background_service import clear_handover_request
    except ImportError:
        logging.getLogger(__name__).warning(
            "the hand-back request to the background service was not removed", exc_info=True
        )
        return
    clear_handover_request()


def bind(allowed: bool, port: int, do_bind: Callable[[], Any]) -> tuple[Any, bool]:
    """Ask a running service for the port, then bind. Returns ``(bootstrap, asked)``.

    ``allowed`` is false for a dev instance started without the lock: it runs
    beside the app and its service and must not ask either to leave. When the
    bind fails all the same, the request is removed here: the classic start
    takes over from there and asks again itself.
    """
    asked = allowed and ask(HOST, port)
    bootstrap = do_bind()
    if bootstrap is None and asked:
        clear()
        asked = False
    return bootstrap, asked


def finish(asked: bool, acquire: Callable[[], Any]) -> Any:
    """Take the lock with ``acquire`` and remove the request, whether or not it was taken."""
    try:
        return acquire()
    finally:
        if asked:
            clear()


__all__ = ["HOST", "ask", "bind", "clear", "finish", "port_answers"]
