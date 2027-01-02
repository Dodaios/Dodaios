"""System tray icon as the primary UI for Jarvis.

State icons are rendered dynamically via PIL (no .ico assets needed for MVP).
Higher-quality .ico files can later be placed under assets/icons/.

Threading: pystray runs on its own thread (not asyncio-capable).
It communicates with the event loop via a thread-safe queue.
macOS: AppKit forbids that worker thread (main-thread-only UI). A main-thread
start() hosts the icon on the pywebview NSApplication via run_detached();
off-main callers keep the logged no-op (BUG-056). Icon mutations from worker
threads are marshaled to the main thread via PyObjCTools.AppHelper.callAfter.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import queue
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from dodaios.core.branding import PRODUCT_NAME
from dodaios.core.instance import current_instance
from dodaios.platform.probes import display_present

# Tooltip prefix: the product name for the default app, "… Dev" for the dev
# instance — the tray icon already carries the DEV badge, the hover text says it.
_TRAY_NAME = " ".join(p for p in (PRODUCT_NAME, current_instance().label) if p)

log = logging.getLogger("dodaios.ui.tray")
_QUEUE_STOP = object()


class JarvisState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    ERROR = "error"
    PAUSED = "paused"


_STATE_COLORS: dict[JarvisState, tuple[int, int, int]] = {
    JarvisState.IDLE: (80, 120, 200),        # calm blue
    JarvisState.LISTENING: (60, 200, 90),    # green
    JarvisState.THINKING: (230, 190, 40),    # yellow
    JarvisState.SPEAKING: (220, 100, 180),   # pink
    JarvisState.ERROR: (220, 60, 60),        # red
    JarvisState.PAUSED: (130, 130, 130),     # gray
}


_ICON_CACHE: dict[tuple[JarvisState, int], Any] = {}


def _make_icon(state: JarvisState, size: int = 64) -> Any:
    """Returns a PIL image for the tray (cached per state/size).

    IDLE uses the app icon (the product icon, or the active pet's face when
    ``[ui] pet_app_icon`` is on); active states get a colored circle — so the
    state feedback is preserved while the user still sees the app's face.
    """
    cache_key = (state, size)
    cached = _ICON_CACHE.get(cache_key)
    if cached is not None:
        return cached

    if state == JarvisState.IDLE:
        from dodaios.ui.app_icon import window_icon_path
        from dodaios.ui.icon_utils import load_ico_as_pil_image

        ico = load_ico_as_pil_image(window_icon_path(), size=size)
        if ico is not None:
            _ICON_CACHE[cache_key] = ico
            return ico

    from PIL import Image, ImageDraw  # type: ignore[import-untyped]

    color = _STATE_COLORS[state]
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, size - 4, size - 4), fill=color)
    center = size // 2
    draw.ellipse(
        (center - 6, center - 6, center + 6, center + 6),
        fill=(255, 255, 255, 230),
    )
    _ICON_CACHE[cache_key] = img
    return img


@dataclass(slots=True)
class TrayCommand:
    """Action sent from the tray → Jarvis core."""
    action: str  # "quit" | "quit_all" | "pause" | "resume" | "reload_config" | "open_settings"
    payload: dict[str, Any] | None = None


class JarvisTray:
    """Tray icon wrapper with status states and a menu.

    Usage:
        tray = JarvisTray(on_command=handle)
        tray.start()              # its own thread
        tray.set_state(JarvisState.LISTENING)
        ...
        tray.stop()
    """

    def __init__(
        self,
        on_command: Callable[[TrayCommand], None] | None = None,
        *,
        native_presence: Callable[[Any], bool] | None = None,
    ) -> None:
        from dodaios.ui.desktop_background import (  # noqa: PLC0415
            TrayPresenceProbe,
            native_tray_present,
        )

        self._on_command = on_command or (lambda _: None)
        self._state = JarvisState.IDLE
        self._icon: Any = None
        self._thread: threading.Thread | None = None
        self._command_queue: queue.Queue[TrayCommand | object] = queue.Queue()
        # True when the darwin icon runs detached on the AppKit main thread;
        # icon mutations must then be marshaled via _call_on_main (BUG-056).
        self._darwin_detached = False
        self._ready = threading.Event()
        self._setup_complete = threading.Event()
        self._presence_query = native_presence or native_tray_present
        self._presence = TrayPresenceProbe(self._presence_query)
        self._stopping = threading.Event()
        self._background_mode: str | None = None
        from dodaios.ui.app_icon import add_app_icon_listener

        # The idle icon is the app icon, which follows the pet (docs/pets.md).
        self._drop_icon_listener = add_app_icon_listener(self.refresh_icon)
        self._command_stream_active = False

    @property
    def ready(self) -> bool:
        """The visible icon has a working menu, including Open and Quit."""
        if not self._setup_complete.is_set() or self._stopping.is_set():
            return False
        if not self._presence.check(self._icon) or self._stopping.is_set():
            self._notify_unavailable()
            return False
        self._ready.set()
        return True

    def _setup_icon(self, icon: Any) -> None:
        # pystray invokes setup only after its native message loop is ready.
        # AppKit mutations still belong on its main thread, including this one.
        def _show() -> None:
            if self._stopping.is_set() or self._icon is not icon:
                return
            try:
                icon.visible = True
                if icon.visible and getattr(icon, "HAS_MENU", False):
                    self._setup_complete.set()
                    if self.ready:
                        self._ready.set()
            except Exception:  # noqa: BLE001
                log.warning("Tray visibility setup failed", exc_info=True)
                self._notify_unavailable()

        self._call_on_main(_show)

    def _notify_unavailable(self) -> None:
        was_ready = self._ready.is_set()
        self._ready.clear()
        if was_ready and not self._stopping.is_set():
            self._command_queue.put(TrayCommand(action="tray_unavailable"))

    def set_background_mode(self, mode: str | None) -> None:
        """Expose lifecycle independently of the voice activity indicator."""
        self._background_mode = mode
        icon = self._icon
        if icon is None:
            return

        def _apply() -> None:
            try:
                icon.title = self._tooltip()
                icon.update_menu()
            except Exception:  # noqa: BLE001
                log.warning("Tray lifecycle status update failed", exc_info=True)
                self._notify_unavailable()

        self._call_on_main(_apply)

    def _tooltip(self) -> str:
        state = self._state.value
        if self._background_mode:
            state = f"{self._background_mode}; {state}"
        return f"{_TRAY_NAME} — {state}"

    def _build_menu(self) -> Any:
        from pystray import Menu, MenuItem  # type: ignore[import-untyped]

        def _emit(action: str) -> Callable[[Any, Any], None]:
            def _handler(_icon: Any, _item: Any) -> None:
                cmd = TrayCommand(action=action)
                self._command_queue.put(cmd)
                self._on_command(cmd)
                if action in ("quit", "quit_all"):
                    self.stop()
            return _handler

        return Menu(
            # default=True binds the action to a double-click on the tray icon
            # ("double-click tray -> restore window").
            MenuItem("Open", _emit("open_ui"), default=True),
            Menu.SEPARATOR,
            MenuItem(lambda _: f"Status: {self._state.value}", None, enabled=False),
            MenuItem(
                lambda _: f"Application: {self._background_mode}", None,
                enabled=False, visible=lambda _: self._background_mode is not None,
            ),
            Menu.SEPARATOR,
            MenuItem("Pause", _emit("pause"),
                     checked=lambda _: self._state == JarvisState.PAUSED),
            MenuItem("Resume", _emit("resume"),
                     visible=lambda _: self._state == JarvisState.PAUSED),
            MenuItem("Reload config", _emit("reload_config")),
            Menu.SEPARATOR,
            # Phase 5: Emergency stop -> KillRequested(source="tray"); aborts all
            # running Computer-Use tasks and harness dispatches (ADR-0004).
            MenuItem("Emergency stop", _emit("kill")),
            Menu.SEPARATOR,
            MenuItem("Quit", _emit("quit")),
            # Quit without handing routines and channels to the background
            # service (dodaios/core/background_service.py).
            MenuItem("Quit and stop background agents", _emit("quit_all")),
        )

    def _run(self) -> None:
        try:
            # Lazy import to keep startup cheap. It belongs inside the guarded
            # region: optional desktop dependencies may be absent on a repaired
            # or legacy install, and a daemon-thread traceback must never be the
            # only signal that the tray could not start.
            from pystray import Icon  # type: ignore[import-untyped]

            icon_image = _make_icon(self._state)
            self._icon = Icon(
                "jarvis",
                icon=icon_image,
                title=f"{_TRAY_NAME} — idle",
                menu=self._build_menu(),
            )
            self._icon.run(setup=self._setup_icon)
        except ModuleNotFoundError as exc:
            log.warning(
                "Tray not started: optional desktop dependency %r is unavailable. "
                "Repair the installation with the advertised [full] profile; "
                "continuing without a tray.",
                exc.name or "unknown",
            )
            self._icon = None

        except Exception:  # noqa: BLE001 — a missing tray host must not die silently (AD-6)
            log.warning(
                "Tray icon could not start (no notification-area / AppIndicator "
                "host?) — continuing without a tray.",
                exc_info=True,
            )
            # The thread exits normally after this; a later start() can re-arm.
            self._icon = None
        finally:
            self._notify_unavailable()
            self._setup_complete.clear()
            if self._command_stream_active:
                self._command_queue.put(_QUEUE_STOP)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        if self._stopping.is_set():
            self._presence.resume()
        self._stopping.clear()
        if sys.platform == "darwin":
            # pystray's darwin backend builds an NSStatusItem in Icon.__init__;
            # AppKit allows UI objects on the MAIN thread only. Created from a
            # worker thread, the first real-Mac boot died with a native AppKit
            # assertion (NSInternalInconsistencyException → process abort,
            # "Python quit unexpectedly") that no try/except can catch
            # (BUG-056). Main-thread callers host the icon detached on the
            # shared NSApplication; off-main callers keep the logged no-op
            # floor (AD-6) — the desktop window + Dock icon remain.
            if threading.current_thread() is not threading.main_thread():
                log.info(
                    "Tray not started: macOS allows status items on the main "
                    "thread only — running without a menu-bar icon."
                )
                return
            if self._darwin_detached and self._icon is not None:
                # Already hosted detached — a second start() must not build a
                # duplicate status item (the thread guard above only covers
                # the worker-thread backends).
                return
            try:
                from AppKit import NSApplication  # type: ignore[import-not-found]
                from pystray import Icon  # type: ignore[import-untyped]

                nsapp = NSApplication.sharedApplication()
                icon_image = _make_icon(self._state)
                self._icon = Icon(
                    "jarvis",
                    icon=icon_image,
                    title=f"{_TRAY_NAME} — idle",
                    menu=self._build_menu(),
                    darwin_nsapplication=nsapp,
                )
                self._darwin_detached = True
                self._icon.run_detached(setup=self._setup_icon)
            except Exception:  # noqa: BLE001 — a broken menu-bar host must not crash boot (AD-6)
                log.warning(
                    "Tray not started: macOS menu-bar icon could not be "
                    "created — running without a menu-bar icon.",
                    exc_info=True,
                )
                self._icon = None
                self._darwin_detached = False
            return
        if not display_present():
            # Headless, or a Linux/Wayland session without an AppIndicator /
            # notification-area host: pystray would spawn a daemon thread that
            # dies on the first draw. Degrade to a logged no-op (AD-6) — Jarvis
            # runs fine without a tray; use the desktop window or the web UI.
            log.info(
                "Tray not started: no graphical display / notification-area host "
                "(headless or Wayland without an AppIndicator)."
            )
            return
        self._thread = threading.Thread(target=self._run, name="jarvis-tray", daemon=True)
        self._thread.start()

    def _call_on_main(self, fn: Callable[[], None]) -> None:
        """Runs fn on the AppKit main thread for the detached darwin icon.

        macOS drives the NSStatusItem behind the icon on the main thread only
        (BUG-056), so mutations from worker threads (or while the Cocoa run
        loop is actively pumping) are marshaled through
        PyObjCTools.AppHelper.callAfter. When already on the main thread with
        no running AppKit loop (for example during browser-UI fallback or
        post-loop shutdown), execute directly so teardown is never stranded in
        an unpumped queue.
        """
        if not self._darwin_detached:
            fn()
            return
        if threading.current_thread() is threading.main_thread():
            running = False
            try:
                from AppKit import NSApplication  # type: ignore[import-not-found]

                nsapp = NSApplication.sharedApplication()
                is_running = getattr(nsapp, "isRunning", None)
                running = bool(is_running()) if callable(is_running) else False
            except Exception as exc:  # noqa: BLE001  # broad-except: treat unknown NSApp state as not running on main
                log.debug("Could not query NSApplication.isRunning on main thread: %s", exc)
                running = False
            if not running:
                fn()
                return
        try:
            from PyObjCTools import AppHelper  # type: ignore[import-not-found]

            AppHelper.callAfter(fn)
        except Exception:  # noqa: BLE001
            log.warning("Tray main-thread dispatch unavailable", exc_info=True)
            self._notify_unavailable()

    def stop(self) -> None:
        self._stopping.set()
        self._drop_icon_listener()
        self._ready.clear()
        self._setup_complete.clear()
        self._presence.stop()
        if self._command_stream_active:
            self._command_queue.put(_QUEUE_STOP)
        if self._icon is not None:
            icon = self._icon

            def _do_stop() -> None:
                try:
                    icon.stop()
                except Exception:  # noqa: BLE001
                    log.warning("Tray stop failed", exc_info=True)

            self._call_on_main(_do_stop)
        self._icon = None
        self._darwin_detached = False
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
            if thread.is_alive():
                log.warning("Tray thread did not stop within two seconds")
            else:
                self._thread = None

    def set_state(self, state: JarvisState) -> None:
        """Thread-safe state update — re-renders the icon and tooltip."""
        if state == self._state:
            return
        self._state = state
        if self._icon is None:
            return
        icon = self._icon

        def _apply() -> None:
            try:
                icon.icon = _make_icon(state)
                icon.title = self._tooltip()
            except Exception:  # noqa: BLE001
                pass

        self._call_on_main(_apply)

    def refresh_icon(self) -> None:
        """Redraw the icon for the current state (the app icon changed)."""
        icon = self._icon
        if icon is None:
            return
        state = self._state

        def _apply() -> None:
            try:
                icon.icon = _make_icon(state)
            except Exception:  # noqa: BLE001  # broad-except: pystray backends raise anything
                log.debug("Tray icon refresh failed", exc_info=True)

        self._call_on_main(_apply)

    def set_error(self, message: str) -> None:
        self.set_state(JarvisState.ERROR)
        if self._icon is not None:
            icon = self._icon

            def _apply() -> None:
                try:
                    icon.title = f"{_TRAY_NAME} — Error: {message[:60]}"
                except Exception:  # noqa: BLE001
                    pass

            self._call_on_main(_apply)

    async def command_stream(self) -> asyncio.Queue[TrayCommand]:
        """Async bridge: yields tray commands as an asyncio queue.

        Event-driven (zero periodic polling wakeups): blocks on the thread-safe
        queue until a menu command or shutdown sentinel arrives.
        """
        aq: asyncio.Queue[TrayCommand] = asyncio.Queue()
        loop = asyncio.get_running_loop()
        self._command_stream_active = True

        def _forwarder() -> None:
            while not self._stopping.is_set():
                if (
                    not self._darwin_detached
                    and (self._thread is None or not self._thread.is_alive())
                    and self._command_queue.empty()
                ):
                    break
                item = self._command_queue.get()
                if item is _QUEUE_STOP:
                    break
                if not isinstance(item, TrayCommand):
                    continue
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(aq.put_nowait, item)
                if item.action in ("quit", "quit_all"):
                    break

        threading.Thread(target=_forwarder, name="jarvis-tray-bridge", daemon=True).start()
        return aq
