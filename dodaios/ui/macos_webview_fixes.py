"""The macOS-only fixes to pywebview's WKWebView, installed together before the window starts.

Each one patches pywebview's WebKit classes and does nothing on other platforms:

* ``macos_editor_keys``: Cmd+W reaches the page (it closes a code-editor tab)
  instead of closing the window.
* ``macos_media_capture``: the app page's microphone follows the macOS
  permission; WebKit adds no question of its own on top of it.

One fix failing never costs the other, and never the window.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

log = logging.getLogger(__name__)

__all__ = ["install_macos_webview_fixes"]


def install_macos_webview_fixes(app_url: Callable[[], str]) -> dict[str, bool]:
    """Install every fix; says which ones are active. ``app_url`` names the app's own page."""
    from dodaios.ui.macos_editor_keys import install_macos_editor_keys  # noqa: PLC0415
    from dodaios.ui.macos_media_capture import install_macos_media_capture  # noqa: PLC0415

    fixes: dict[str, Callable[[], bool]] = {
        "editor_keys": install_macos_editor_keys,
        "media_capture": lambda: install_macos_media_capture(app_url),
    }
    active: dict[str, bool] = {}
    for name, install in fixes.items():
        try:
            active[name] = bool(install())
        except Exception:  # broad-except: one fix failing must not cost the other or the window
            log.exception("macos_webview_fixes: %s could not be installed", name)
            active[name] = False
    return active
