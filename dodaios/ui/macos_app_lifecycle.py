"""macOS AppKit main-thread supervisor and Dock-reopen lifecycle.

Why this module exists
----------------------
On macOS, ``Dodaios.app`` (both the PyInstaller DMG bundle and the managed
Mach-O stub bundle) is a foreground ``APPL`` bundle whose icon sits in the
Dock. Two macOS lifecycle defects prevented Dock clicks from raising the app
window and caused macOS to mark Dodaios as "Application Not Responding":

1. **Electron shell host stall**: ``try_run_electron_shell`` started the
   detached macOS menu-bar tray icon (``NSApplication.sharedApplication()`` +
   ``pystray.Icon.run_detached``) on the main thread, connecting ``Dodaios.app``
   to WindowServer, and then immediately blocked the main thread inside
   ``host.wait()`` (``subprocess.Popen.wait()``) without ever running
   ``NSApplication.run()``. WindowServer pings went unanswered (Dock showed
   "Application Not Responding"), the menu-bar icon never serviced events, and
   Dock clicks (``applicationShouldHandleReopen:hasVisibleWindows:``) were lost.
2. **Missing Dock reopen handling in both shells**: neither the Python Electron
   supervisor nor ``pywebview``'s Cocoa ``BrowserView.AppDelegate`` implemented
   ``applicationShouldHandleReopen:hasVisibleWindows:``, so clicking the Dock
   icon when the window was hidden, minimized, or closed behind a helper window
   did nothing.

Design invariants
-----------------
- AppKit callbacks NEVER block the main thread: Electron RPCs and pywebview
  runtime window recreations run on a coalesced daemon worker thread.
- Every native AppKit / PyObjC / Cocoa seam is lazily imported and injectable
  so the orchestration is deterministically testable on Linux, Windows, and
  headless macOS CI.
- All non-Darwin platforms degrade immediately to direct no-ops / ``host.wait``.
"""

from __future__ import annotations

import importlib
import logging
import os
import sys
import threading
import time
import types
import weakref
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

_ACTIVATE_COALESCE_S = 0.2
_DELEGATE_CLASSES: dict[tuple[int, bool], type] = {}
_DELEGATE_HANDLERS: dict[int, _MacAppDelegateHandlers] = {}
_DELEGATE_LOCK = threading.Lock()
_PYWEBVIEW_REOPEN_LOCK = threading.Lock()
_PYWEBVIEW_REOPEN_APP: Callable[[], Any] | None = None
_PYWEBVIEW_REOPEN_DISPATCHER: _ReopenDispatcher | None = None
_PYWEBVIEW_REOPEN_INSTALLED_CLASSES: set[int] = set()


def _make_app_ref(desktop_app: Any) -> Callable[[], Any]:
    """Return a weak reference to ``desktop_app`` (or direct callable for non-weakref doubles)."""
    try:
        return weakref.ref(desktop_app)
    except TypeError:
        log.debug(
            "macos_app_lifecycle: %s does not support weakref; keeping direct reference",
            type(desktop_app).__name__,
        )
        return lambda: desktop_app


class _ReopenDispatcher:
    """Serialize and coalesce off-main-thread reopen/focus work.

    AppKit delegate callbacks execute on the main thread; calling blocking HTTP
    RPCs (Electron control server) or ``webview.create_window`` synchronously
    there either stalls WindowServer heartbeats or deadlocks AppKit.
    """

    def __init__(
        self,
        action: Callable[[], object],
        *,
        min_activate_interval_s: float = _ACTIVATE_COALESCE_S,
        clock: Callable[[], float] = time.monotonic,
        thread_name: str = "dodaios-macos-reopen",
    ) -> None:
        self._action = action
        self._min_activate_interval_s = max(0.0, float(min_activate_interval_s))
        self._clock = clock
        self._thread_name = thread_name
        self._lock = threading.Lock()
        self._in_flight = False
        self._pending = False
        self._stopped = False
        self._last_started_at = 0.0
        self._last_thread: threading.Thread | None = None

    def trigger(self, *, explicit: bool) -> bool:
        """Schedule the reopen action off the main thread.

        ``explicit=True`` (Dock icon click / ``applicationShouldHandleReopen``)
        is never dropped: if a pass is already in flight, one follow-up pass is
        queued. ``explicit=False`` (``applicationDidBecomeActive``) coalesces
        bursts within ``min_activate_interval_s``.
        """
        with self._lock:
            if self._stopped:
                return False
            if self._in_flight:
                if explicit:
                    self._pending = True
                    return True
                return False
            now = self._clock()
            if (
                not explicit
                and self._last_started_at > 0.0
                and (now - self._last_started_at) < self._min_activate_interval_s
            ):
                return False
            self._in_flight = True
            self._last_started_at = now
            thread = threading.Thread(
                target=self._run,
                name=self._thread_name,
                daemon=True,
            )
            self._last_thread = thread
        thread.start()
        return True

    def _run(self) -> None:
        while True:
            try:
                self._action()
            except Exception:  # noqa: BLE001  # broad-except: background reopen worker must never crash or silence errors
                log.warning("macOS window reopen/focus dispatch failed", exc_info=True)
            with self._lock:
                if self._pending and not self._stopped:
                    self._pending = False
                    self._last_started_at = self._clock()
                    continue
                self._in_flight = False
                return

    def close(self) -> None:
        with self._lock:
            self._stopped = True
            self._pending = False


class _MacAppDelegateHandlers:
    """Python-side callback container bound to one ``DodaiosMacAppDelegate``."""

    __slots__ = (
        "on_finish_launching",
        "on_reopen",
        "on_become_active",
        "on_resign_active",
        "on_terminate",
    )

    def __init__(
        self,
        *,
        on_finish_launching: Callable[[], None],
        on_reopen: Callable[[bool], bool],
        on_become_active: Callable[[], None],
        on_resign_active: Callable[[], None],
        on_terminate: Callable[[], int],
    ) -> None:
        self.on_finish_launching = on_finish_launching
        self.on_reopen = on_reopen
        self.on_become_active = on_become_active
        self.on_resign_active = on_resign_active
        self.on_terminate = on_terminate


def _get_delegate_class(appkit: Any, objc_mod: Any | None) -> Any:
    """Build (and cache per base ``NSObject``) the ``NSApplicationDelegate`` class.

    PyObjC raises if a second ``NSObject`` subclass reuses an existing
    Objective-C class name in the same process, so we cache by base class.
    """
    ns_object = appkit.NSObject
    protocol = None
    if objc_mod is not None and callable(getattr(objc_mod, "protocolNamed", None)):
        try:
            protocol = objc_mod.protocolNamed("NSApplicationDelegate")
        except Exception as exc:  # noqa: BLE001  # broad-except: informal protocol fallback when formal lookup fails
            log.debug("NSApplicationDelegate formal protocol unavailable: %s", exc)
            protocol = None
    cache_key = (id(ns_object), protocol is not None)
    with _DELEGATE_LOCK:
        cached = _DELEGATE_CLASSES.get(cache_key)
        if cached is not None:
            return cached

        def _handler(self: Any) -> _MacAppDelegateHandlers | None:
            return _DELEGATE_HANDLERS.get(id(self))

        def applicationDidFinishLaunching_(self: Any, _notification: Any) -> None:
            handler = _handler(self)
            if handler is not None:
                try:
                    handler.on_finish_launching()
                except Exception:  # noqa: BLE001  # broad-except: never let Python exceptions unwind into AppKit
                    log.exception("macOS applicationDidFinishLaunching handler failed")

        def applicationShouldHandleReopen_hasVisibleWindows_(
            self: Any, _sender: Any, has_visible_windows: bool
        ) -> bool:
            handler = _handler(self)
            if handler is not None:
                try:
                    return bool(handler.on_reopen(bool(has_visible_windows)))
                except Exception:  # noqa: BLE001  # broad-except: never let Python exceptions unwind into AppKit
                    log.exception("macOS applicationShouldHandleReopen handler failed")
            return False

        def applicationDidBecomeActive_(self: Any, _notification: Any) -> None:
            handler = _handler(self)
            if handler is not None:
                try:
                    handler.on_become_active()
                except Exception:  # noqa: BLE001  # broad-except: never let Python exceptions unwind into AppKit
                    log.exception("macOS applicationDidBecomeActive handler failed")

        def applicationDidResignActive_(self: Any, _notification: Any) -> None:
            handler = _handler(self)
            if handler is not None:
                try:
                    handler.on_resign_active()
                except Exception:  # noqa: BLE001  # broad-except: never let Python exceptions unwind into AppKit
                    log.exception("macOS applicationDidResignActive handler failed")

        def applicationShouldTerminate_(self: Any, _sender: Any) -> int:
            handler = _handler(self)
            if handler is not None:
                try:
                    return int(handler.on_terminate())
                except Exception:  # noqa: BLE001  # broad-except: never let Python exceptions unwind into AppKit
                    log.exception("macOS applicationShouldTerminate handler failed")
            return int(getattr(appkit, "NSTerminateCancel", 0))

        reopen_fn: Any = applicationShouldHandleReopen_hasVisibleWindows_
        terminate_fn: Any = applicationShouldTerminate_
        if (
            protocol is None
            and objc_mod is not None
            and callable(getattr(objc_mod, "selector", None))
        ):
            bool_enc = getattr(objc_mod, "_C_NSBOOL", b"Z")
            uint_enc = getattr(objc_mod, "_C_NSUInteger", b"Q")
            reopen_fn = objc_mod.selector(
                applicationShouldHandleReopen_hasVisibleWindows_,
                selector=b"applicationShouldHandleReopen:hasVisibleWindows:",
                signature=bool_enc + b"@:@" + bool_enc,
            )
            terminate_fn = objc_mod.selector(
                applicationShouldTerminate_,
                selector=b"applicationShouldTerminate:",
                signature=uint_enc + b"@:@",
            )

        namespace: dict[str, Any] = {
            "applicationDidFinishLaunching_": applicationDidFinishLaunching_,
            "applicationShouldHandleReopen_hasVisibleWindows_": reopen_fn,
            "applicationDidBecomeActive_": applicationDidBecomeActive_,
            "applicationDidResignActive_": applicationDidResignActive_,
            "applicationShouldTerminate_": terminate_fn,
        }
        class_name = f"DodaiosMacAppDelegate_{len(_DELEGATE_CLASSES)}"
        kwds: dict[str, Any] = {}
        if protocol is not None and type(ns_object) is not type:
            kwds["protocols"] = [protocol]
        cls = types.new_class(
            class_name,
            (ns_object,),
            kwds,
            lambda ns: ns.update(namespace),
        )
        _DELEGATE_CLASSES[cache_key] = cls
        return cls


def _make_wakeup_event(appkit: Any) -> Any | None:
    """Create a synthetic ``NSApplicationDefined`` event to wake ``NSApp.run()``."""
    ns_event = getattr(appkit, "NSEvent", None)
    factory = getattr(
        ns_event,
        "otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_",
        None,
    )
    if not callable(factory):
        return None
    event_type = getattr(
        appkit,
        "NSEventTypeApplicationDefined",
        getattr(appkit, "NSApplicationDefined", 15),
    )
    make_point = getattr(appkit, "NSMakePoint", None)
    ns_point = getattr(appkit, "NSPoint", None)
    if callable(make_point):
        origin = make_point(0, 0)
    elif callable(ns_point):
        origin = ns_point(0, 0)
    else:
        origin = (0.0, 0.0)
    return factory(event_type, origin, 0, 0.0, 0, None, 0, 0, 0)


def _stop_nsapp(nsapp: Any, appkit: Any) -> None:
    """Stop ``NSApplication.run()`` and immediately wake the event loop."""
    try:
        nsapp.stop_(None)
    except Exception:  # noqa: BLE001  # broad-except: stop path must stay resilient during teardown
        log.debug("NSApplication.stop_ failed", exc_info=True)
        return
    post_event = getattr(nsapp, "postEvent_atStart_", None)
    if callable(post_event):
        try:
            event = _make_wakeup_event(appkit)
            if event is not None:
                post_event(event, False)
        except Exception:  # noqa: BLE001  # broad-except: best-effort wakeup event
            log.debug("NSApplication wakeup event post failed", exc_info=True)


def _load_cocoa_runtime(
    appkit: Any | None,
    app_helper: Any | None,
    objc_mod: Any | None,
) -> tuple[Any, Any, Any | None] | None:
    """Return ``(AppKit, AppHelper, objc)`` or ``None`` if unavailable."""
    if appkit is not None and app_helper is not None:
        return appkit, app_helper, objc_mod
    if os.environ.get("PYTEST_CURRENT_TEST"):
        # Unit tests that want the Cocoa loop inject fakes; never attach a
        # shared pytest worker process to the live macOS WindowServer.
        return None
    try:
        resolved_appkit = appkit if appkit is not None else importlib.import_module("AppKit")
        resolved_helper = (
            app_helper
            if app_helper is not None
            else importlib.import_module("PyObjCTools.AppHelper")
        )
        resolved_objc = objc_mod if objc_mod is not None else importlib.import_module("objc")
    except ImportError as exc:
        log.debug("macOS AppKit/PyObjC unavailable for supervisor loop: %s", exc)
        return None
    return resolved_appkit, resolved_helper, resolved_objc


def _focus_electron_for_desktop(desktop_app: Any, host: Any) -> bool:
    """Bring the supervised Electron window forward (runs off the main thread)."""
    focus_now = getattr(desktop_app, "_focus_window_now", None)
    if callable(focus_now):
        result = focus_now()
        return bool(result.get("ok")) if isinstance(result, dict) else bool(result)
    focus_host = getattr(host, "focus_window", None)
    if callable(focus_host):
        result = focus_host()
        return bool(result.get("ok")) if isinstance(result, dict) else bool(result)
    return False


def _is_app_quitting(desktop_app: Any) -> bool:
    if getattr(desktop_app, "_user_requested_quit", False):
        return True
    if getattr(desktop_app, "_shutdown_done", False):
        return True
    tray = getattr(desktop_app, "_tray", None)
    stopping = getattr(tray, "_stopping", None)
    return bool(stopping is not None and stopping.is_set())


def wait_for_electron_host_macos(
    host: Any,
    desktop_app: Any,
    *,
    platform_name: str | None = None,
    appkit: Any | None = None,
    app_helper: Any | None = None,
    objc_mod: Any | None = None,
) -> int:
    """Wait for ``host`` while keeping macOS ``Dodaios.app`` responsive on main.

    On Windows, Linux, off-main threads, or hosts without AppKit/PyObjC, this
    delegates directly to ``host.wait()``. On macOS main thread, it pumps
    ``NSApplication.run()`` while a background waiter thread blocks on
    ``host.wait()``, so:

    - WindowServer heartbeats are answered (no "Application Not Responding").
    - ``pystray``'s detached macOS menu-bar icon processes clicks normally.
    - Dock clicks (``applicationShouldHandleReopen:hasVisibleWindows:``) and
      Cmd+Tab reactivations forward to ``host.focus_window()`` off-main-thread.
    - Dock Quit (``applicationShouldTerminate:``) initiates clean Electron and
      Python teardown without skipping ``try_run_electron_shell`` cleanup.
    """
    plat = platform_name or sys.platform
    if plat != "darwin" or threading.current_thread() is not threading.main_thread():
        return int(host.wait())

    live_cocoa = appkit is None and app_helper is None
    runtime = _load_cocoa_runtime(appkit, app_helper, objc_mod)
    if runtime is None:
        return int(host.wait())
    ak, ah, objc_runtime = runtime

    nsapp = ak.NSApplication.sharedApplication()
    if live_cocoa:
        try:
            from dodaios.ui.icon_utils import apply_macos_dock_icon  # noqa: PLC0415

            apply_macos_dock_icon()
        except Exception:  # noqa: BLE001  # broad-except: Dock icon polish must never block launch
            log.debug("macOS Dock icon update skipped before Cocoa supervisor", exc_info=True)

    host_exited = threading.Event()
    wait_result: dict[str, Any] = {"code": 0, "error": None}
    state = {"ready_for_activate": False, "quit_dispatched": False}
    terminate_cancel = int(getattr(ak, "NSTerminateCancel", 0))

    def _schedule_stop() -> None:
        try:
            ah.callAfter(_stop_nsapp, nsapp, ak)
        except Exception:  # noqa: BLE001  # broad-except: stop dispatch may race teardown
            log.debug("AppHelper.callAfter stop dispatch failed", exc_info=True)

    def _do_reopen() -> bool:
        if host_exited.is_set() or _is_app_quitting(desktop_app):
            return False
        return _focus_electron_for_desktop(desktop_app, host)

    dispatcher = _ReopenDispatcher(_do_reopen)

    def _on_finish_launching() -> None:
        if host_exited.is_set() or _is_app_quitting(desktop_app):
            _stop_nsapp(nsapp, ak)
            return
        is_active = getattr(nsapp, "isActive", None)
        if callable(is_active) and not bool(is_active()):
            state["ready_for_activate"] = True

    def _on_reopen(_has_visible_windows: bool) -> bool:
        if not host_exited.is_set() and not _is_app_quitting(desktop_app):
            dispatcher.trigger(explicit=True)
        return False

    def _on_become_active() -> None:
        if (
            state["ready_for_activate"]
            and not host_exited.is_set()
            and not _is_app_quitting(desktop_app)
        ):
            dispatcher.trigger(explicit=False)

    def _on_resign_active() -> None:
        state["ready_for_activate"] = True

    def _on_terminate() -> int:
        desktop_app._user_requested_quit = True
        if host_exited.is_set():
            _stop_nsapp(nsapp, ak)
            return terminate_cancel
        if not state["quit_dispatched"]:
            state["quit_dispatched"] = True

            def _shutdown_electron() -> None:
                try:
                    host.shutdown()
                except Exception:  # noqa: BLE001  # broad-except: Dock Quit teardown must still unwind the run loop
                    log.warning("Electron shutdown from macOS Dock Quit failed", exc_info=True)
                finally:
                    _schedule_stop()

            threading.Thread(
                target=_shutdown_electron,
                name="dodaios-macos-dock-quit",
                daemon=True,
            ).start()
        return terminate_cancel

    delegate_cls = _get_delegate_class(ak, objc_runtime)
    delegate = delegate_cls.alloc().init()
    delegate_id = id(delegate)
    _DELEGATE_HANDLERS[delegate_id] = _MacAppDelegateHandlers(
        on_finish_launching=_on_finish_launching,
        on_reopen=_on_reopen,
        on_become_active=_on_become_active,
        on_resign_active=_on_resign_active,
        on_terminate=_on_terminate,
    )
    previous_delegate = nsapp.delegate() if callable(getattr(nsapp, "delegate", None)) else None
    if callable(getattr(nsapp, "setDelegate_", None)):
        nsapp.setDelegate_(delegate)

    def _wait_worker() -> None:
        try:
            wait_result["code"] = int(host.wait())
        except Exception as exc:  # noqa: BLE001  # broad-except: propagate host.wait error after unwinding AppKit
            wait_result["error"] = exc
        finally:
            host_exited.set()
            _schedule_stop()

    waiter = threading.Thread(
        target=_wait_worker,
        name="dodaios-electron-waiter",
        daemon=True,
    )
    waiter.start()

    try:
        while not host_exited.is_set() and not _is_app_quitting(desktop_app):
            nsapp.run()
            if host_exited.is_set() or _is_app_quitting(desktop_app):
                break
            # Guard against an injected fake or abnormal non-blocking run()
            # spinning tightly before the waiter finishes.
            if host_exited.wait(timeout=0.05):
                break
    finally:
        dispatcher.close()
        if callable(getattr(nsapp, "setDelegate_", None)):
            try:
                nsapp.setDelegate_(previous_delegate)
            except Exception:  # noqa: BLE001  # broad-except: teardown best-effort
                log.debug("Restoring previous NSApplication delegate failed", exc_info=True)
        _DELEGATE_HANDLERS.pop(id(delegate), None)

    if wait_result["error"] is not None:
        raise wait_result["error"]
    return int(wait_result["code"])


def _raise_nswindow_on_main(nswindow: Any, appkit: Any) -> bool:
    """Unhide the app, deminiaturize only if minimized, and order ``nswindow`` front."""
    nsapp = appkit.NSApplication.sharedApplication()
    unhide = getattr(nsapp, "unhide_", None)
    if callable(unhide):
        unhide(None)
    is_mini = getattr(nswindow, "isMiniaturized", None)
    demini = getattr(nswindow, "deminiaturize_", None)
    if callable(is_mini) and callable(demini) and bool(is_mini()):
        demini(None)
    order_front = getattr(nswindow, "makeKeyAndOrderFront_", None)
    if callable(order_front):
        order_front(None)
    activate = getattr(nsapp, "activateIgnoringOtherApps_", None)
    if callable(activate):
        activate(True)
    return True


def raise_pywebview_window_macos(
    window: Any,
    *,
    platform_name: str | None = None,
    appkit: Any | None = None,
    app_helper: Any | None = None,
) -> bool:
    """Bring a macOS pywebview window forward without un-zooming a zoomed window.

    pywebview's ``restore()`` un-zooms maximized Cocoa windows and its
    ``show()`` alone neither unhides a Cmd+H-hidden app nor deminiaturizes a
    window from the Dock. This helper executes the exact AppKit sequence on
    the main thread (directly if already on main, else via
    ``AppHelper.callAfter``).
    """
    plat = platform_name or sys.platform
    if plat != "darwin" or window is None:
        return False

    nswindow = getattr(window, "native", None)
    if nswindow is None:
        # Fallback before native handle is materialized (or in non-Cocoa tests).
        show = getattr(window, "show", None)
        if callable(show):
            show()
            return True
        return False

    runtime = _load_cocoa_runtime(appkit, app_helper, object())
    if runtime is None:
        show = getattr(window, "show", None)
        if callable(show):
            show()
            return True
        return False
    ak, ah, _ = runtime

    if threading.current_thread() is threading.main_thread():
        return _raise_nswindow_on_main(nswindow, ak)

    try:
        ah.callAfter(_raise_nswindow_on_main, nswindow, ak)
        return True
    except Exception:  # noqa: BLE001  # broad-except: fall back to pywebview.show when AppHelper fails
        log.warning("macOS main-thread window raise dispatch failed", exc_info=True)
        show = getattr(window, "show", None)
        if callable(show):
            show()
            return True
        return False


def _handle_pywebview_dock_reopen(
    desktop_app: Any,
    *,
    appkit: Any,
    app_helper: Any,
    dispatcher: _ReopenDispatcher,
) -> bool:
    """Respond to ``applicationShouldHandleReopen:hasVisibleWindows:`` in pywebview."""
    if _is_app_quitting(desktop_app):
        return False
    window = getattr(desktop_app, "_window", None)
    if window is not None:
        raised = raise_pywebview_window_macos(
            window,
            platform_name="darwin",
            appkit=appkit,
            app_helper=app_helper,
        )
        if raised:
            desktop_app._window_visible = True
            restore_overlay = getattr(desktop_app, "_restore_overlay_for_visible_window", None)
            if callable(restore_overlay):
                threading.Thread(
                    target=_safe_call,
                    args=(restore_overlay, "overlay restore after macOS Dock reopen"),
                    name="dodaios-macos-overlay-restore",
                    daemon=True,
                ).start()
            return False
    # Main window was closed while a detached/background window stayed alive, or
    # native handle is not ready yet: reopen off the AppKit main thread so
    # pywebview's runtime create_window can safely marshal back to main.
    dispatcher.trigger(explicit=True)
    return False


def _safe_call(fn: Callable[[], object], label: str) -> None:
    try:
        fn()
    except Exception:  # noqa: BLE001  # broad-except: helper worker must log, never crash
        log.debug("%s failed", label, exc_info=True)


def install_macos_pywebview_dock_reopen(
    desktop_app: Any,
    *,
    platform_name: str | None = None,
    cocoa_module: Any | None = None,
    appkit: Any | None = None,
    app_helper: Any | None = None,
    objc_mod: Any | None = None,
) -> bool:
    """Patch pywebview's ``BrowserView.AppDelegate`` to handle macOS Dock clicks.

    Idempotent: updates the active ``desktop_app`` weak reference on repeat calls
    and registers ``applicationShouldHandleReopen:hasVisibleWindows:`` once per
    ``AppDelegate`` class.
    """
    global _PYWEBVIEW_REOPEN_APP, _PYWEBVIEW_REOPEN_DISPATCHER
    plat = platform_name or sys.platform
    if plat != "darwin":
        return False
    try:
        resolved_cocoa = (
            cocoa_module
            if cocoa_module is not None
            else importlib.import_module("webview.platforms.cocoa")
        )
        resolved_appkit = appkit if appkit is not None else importlib.import_module("AppKit")
        resolved_helper = (
            app_helper
            if app_helper is not None
            else importlib.import_module("PyObjCTools.AppHelper")
        )
        resolved_objc = objc_mod if objc_mod is not None else importlib.import_module("objc")
    except Exception as exc:  # noqa: BLE001  # broad-except: optional Cocoa/pywebview internals absent
        log.warning("macos_app_lifecycle: pywebview Cocoa delegate unavailable (%s)", exc)
        return False

    delegate_cls = getattr(getattr(resolved_cocoa, "BrowserView", None), "AppDelegate", None)
    if delegate_cls is None:
        return False

    def _reopen_off_main() -> None:
        app_ref = _PYWEBVIEW_REOPEN_APP
        current = app_ref() if app_ref is not None else None
        if current is None or _is_app_quitting(current):
            return
        ensure = getattr(current, "_ensure_main_window", None)
        if callable(ensure):
            ensure()
            return
        show = getattr(current, "_safe_window_show", None)
        if callable(show):
            show()

    with _PYWEBVIEW_REOPEN_LOCK:
        old_dispatcher = _PYWEBVIEW_REOPEN_DISPATCHER
        if old_dispatcher is not None:
            old_dispatcher.close()
        _PYWEBVIEW_REOPEN_APP = _make_app_ref(desktop_app)
        dispatcher = _ReopenDispatcher(
            _reopen_off_main,
            thread_name="dodaios-macos-pywebview-reopen",
        )
        _PYWEBVIEW_REOPEN_DISPATCHER = dispatcher

        cls_id = id(delegate_cls)
        if cls_id in _PYWEBVIEW_REOPEN_INSTALLED_CLASSES:
            return True

        def _application_should_handle_reopen(
            _self: Any, _sender: Any, _has_visible_windows: bool
        ) -> bool:
            app_ref = _PYWEBVIEW_REOPEN_APP
            active_dispatcher = _PYWEBVIEW_REOPEN_DISPATCHER
            current = app_ref() if app_ref is not None else None
            if current is None or active_dispatcher is None:
                return True
            try:
                return _handle_pywebview_dock_reopen(
                    current,
                    appkit=resolved_appkit,
                    app_helper=resolved_helper,
                    dispatcher=active_dispatcher,
                )
            except Exception:  # noqa: BLE001  # broad-except: never let Python exceptions unwind into AppKit
                log.exception("macos_app_lifecycle: Dock reopen failed")
                return True

        try:
            selector_bytes = b"applicationShouldHandleReopen:hasVisibleWindows:"
            selector_fn = getattr(resolved_objc, "selector", None)
            add_methods = getattr(resolved_objc, "classAddMethods", None)
            add_method = getattr(resolved_objc, "classAddMethod", None)
            if callable(selector_fn) and (callable(add_methods) or callable(add_method)):
                bool_enc = getattr(resolved_objc, "_C_NSBOOL", b"Z")
                signature = bool_enc + b"@:@" + bool_enc
                sel = selector_fn(
                    _application_should_handle_reopen,
                    selector=selector_bytes,
                    signature=signature,
                )
                if callable(add_methods):
                    add_methods(delegate_cls, [sel])
                elif callable(add_method):
                    add_method(delegate_cls, selector_bytes, sel)
                responds = getattr(delegate_cls, "instancesRespondToSelector_", None)
                if callable(responds) and not responds(selector_bytes):
                    log.warning(
                        "macos_app_lifecycle: pywebview AppDelegate did not accept reopen selector"
                    )
                    return False
            else:
                delegate_cls.applicationShouldHandleReopen_hasVisibleWindows_ = (
                    _application_should_handle_reopen
                )
            _PYWEBVIEW_REOPEN_INSTALLED_CLASSES.add(cls_id)
        except Exception as exc:  # noqa: BLE001  # broad-except: pywebview internals changed
            log.warning("macos_app_lifecycle: could not install Dock reopen handler (%s)", exc)
            return False

    log.info("macos_app_lifecycle: installed macOS Dock reopen handler on pywebview AppDelegate")
    return True


__all__ = [
    "install_macos_pywebview_dock_reopen",
    "raise_pywebview_window_macos",
    "wait_for_electron_host_macos",
]
