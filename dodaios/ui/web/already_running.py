"""May a fast-boot launch that found the app "already running" simply exit?

The fast desktop path used to end every such launch with exit 3, window or
not. With the background agent service holding the admin port after the window
closed (the default whenever there is work to keep), each click on the taskbar
icon found no window and quit without a word. Only a window that came forward
and still answers ends the launch. Anything else goes to the classic path,
which hands the service back, waits out a holder that is booting or quitting,
and asks about a stuck one (``launcher._recover_from_already_running``).
"""

from __future__ import annotations

from collections.abc import Callable

from loguru import logger


def live_window_came_forward(
    port: int, *, focus: Callable[[], bool], health: Callable[[int], bool]
) -> bool:
    """True only when ``focus`` raised a window AND ``health`` says it answers.

    Neither callable is guarded here: the fast path runs this inside its own
    fallback, so an exception also ends in the classic recovery.
    """
    if not focus():
        logger.warning("launcher(fast): already running, NO window found; classic recovery")
        return False
    if not health(port):
        logger.warning("launcher(fast): already running, window is frozen; classic recovery")
        return False
    logger.warning("launcher(fast): already running, brought its window forward")
    return True
