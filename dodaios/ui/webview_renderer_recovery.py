"""Bring the desktop window back the moment its page process ends (Windows).

When a WebView2 page process exits, the web view replaces the page with its own
"this page is having a problem" screen and waits for the person to press
Refresh. The blank-window watchdog (``dodaios/ui/window_watchdog.py``) reloads
after it ends a hung page, but that navigation races the web view's own switch
to the error screen and sometimes loses. ``ProcessFailed`` arrives after the
switch, so a reload from there always lands. It also covers a page that crashes
by itself, for example out of memory.

Installed by patching ``EdgeChrome.on_webview_ready`` before ``webview.start()``.
Never raises: a missing .NET piece just leaves the old behaviour.
"""
from __future__ import annotations

import logging
import sys
import time
from collections import deque
from typing import Any

log = logging.getLogger(__name__)

#: A page that keeps dying right after its reload is not healed by another one.
#: Past this many reloads in the window the watchdog's slower retries take over.
MAX_RELOADS = 3
RELOAD_WINDOW_S = 60.0


def enable_on_core(core: Any) -> bool:
    """Wire one CoreWebView2. Returns True when its page now comes back by itself."""
    reloads: deque[float] = deque(maxlen=MAX_RELOADS)

    def _on_process_failed(sender: Any, args: Any) -> None:
        try:
            # The page's own process only: a frame, GPU or utility process that
            # ends is restarted by the web view without losing the page.
            if str(args.ProcessFailedKind) != "RenderProcessExited":
                return
            now = time.monotonic()
            if len(reloads) == MAX_RELOADS and now - reloads[0] < RELOAD_WINDOW_S:
                log.warning("webview recovery: the page process keeps ending, not reloading again")
                return
            reloads.append(now)
            log.warning("webview recovery: the page process ended, reloading the window")
            sender.Reload()
        except Exception:  # noqa: BLE001  # broad-except: recovery must never take the UI thread down
            log.exception("webview recovery: reloading the window failed")

    try:
        core.ProcessFailed += _on_process_failed
    except Exception as exc:  # noqa: BLE001  # broad-except: a runtime may lack the event
        log.warning("webview recovery: no ProcessFailed event (%s)", exc)
        return False
    return True


def install_renderer_recovery() -> bool:
    """Patch pywebview so every WebView2 window reloads when its page process ends."""
    if sys.platform != "win32":
        return False
    try:
        import webview.platforms.edgechromium as ec
    except Exception as exc:  # noqa: BLE001  # broad-except: pywebview/.NET may be absent or broken
        log.warning("webview recovery: WebView2 backend unavailable (%s)", exc)
        return False
    if getattr(ec.EdgeChrome, "_dodaios_renderer_recovery_installed", False):
        return True
    original = ec.EdgeChrome.on_webview_ready

    def _patched_on_webview_ready(self, sender, args):  # noqa: ANN001, ANN202
        result = original(self, sender, args)
        try:
            if sender.CoreWebView2 is not None:
                enable_on_core(sender.CoreWebView2)
        except Exception:  # noqa: BLE001  # broad-except: the watchdog still guards the window
            log.exception("webview recovery: enabling failed")
        return result

    ec.EdgeChrome.on_webview_ready = _patched_on_webview_ready  # type: ignore[method-assign]
    ec.EdgeChrome._dodaios_renderer_recovery_installed = True  # type: ignore[attr-defined]
    return True
