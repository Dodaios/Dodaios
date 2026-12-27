"""Tests for macOS AppKit main-thread supervisor and Dock-reopen lifecycle.

Verifies the exact failure modes behind macOS "Application Not Responding" and
unresponsive Dock clicks when Dodaios (and its Dodaios Bar) is running:
- Electron mode pumping ``NSApplication.run()`` on the main thread while
  ``host.wait()`` runs in a background thread.
- Non-blocking Dock reopen (``applicationShouldHandleReopen:hasVisibleWindows:``),
  Cmd+Tab activation (``applicationDidBecomeActive:``), and Dock Quit
  (``applicationShouldTerminate:``) forwarding.
- ``pywebview`` Cocoa ``BrowserView.AppDelegate`` Dock reopen patching and
  AppKit window raising without un-zooming.
- ``DesktopApp._safe_window_show`` routing to Electron (Dodaios Bar open) and
  macOS tray teardown before browser-UI fallback.
- Real PyObjC selector verification when running on macOS CI.
"""

from __future__ import annotations

import queue
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.ui.desktop_app import DesktopApp
from dodaios.ui.macos_app_lifecycle import (
    _get_delegate_class,
    install_macos_pywebview_dock_reopen,
    raise_pywebview_window_macos,
    wait_for_electron_host_macos,
)


class _FakeNSObject:
    """Minimal Cocoa NSObject double for cross-platform lifecycle tests."""

    @classmethod
    def alloc(cls) -> _FakeNSObject:
        return cls()

    def init(self) -> _FakeNSObject:
        return self


class _FakeNSApp:
    """Deterministic fake NSApplication whose run() pumps queued main callbacks."""

    def __init__(self, *, active_on_launch: bool = True) -> None:
        self._delegate: Any = None
        self._active = active_on_launch
        self._queue: queue.Queue[tuple[Any, tuple[Any, ...]]] = queue.Queue()
        self.running = threading.Event()
        self.stopped = threading.Event()
        self.run_threads: list[threading.Thread] = []
        self.stop_calls = 0
        self.posted_events: list[tuple[Any, bool]] = []
        self.unhide_calls = 0
        self.activate_calls: list[bool] = []

    def delegate(self) -> Any:
        return self._delegate

    def setDelegate_(self, delegate: Any) -> None:  # noqa: N802
        self._delegate = delegate

    def isActive(self) -> bool:  # noqa: N802
        return self._active

    def unhide_(self, _sender: Any) -> None:  # noqa: N802
        self.unhide_calls += 1

    def activateIgnoringOtherApps_(self, flag: bool) -> None:  # noqa: N802
        self.activate_calls.append(bool(flag))

    def postEvent_atStart_(self, event: Any, at_start: bool) -> None:  # noqa: N802
        self.posted_events.append((event, bool(at_start)))

    def stop_(self, _sender: Any) -> None:  # noqa: N802
        self.stop_calls += 1
        self.stopped.set()

    def call_after(self, fn: Any, *args: Any) -> None:
        self._queue.put((fn, args))

    def run(self) -> None:
        self.run_threads.append(threading.current_thread())
        self.stopped.clear()
        self.running.set()
        if self._delegate is not None and hasattr(self._delegate, "applicationDidFinishLaunching_"):
            self._delegate.applicationDidFinishLaunching_(None)
        while not self.stopped.is_set():
            try:
                fn, args = self._queue.get(timeout=0.02)
            except queue.Empty:
                continue
            fn(*args)
        self.running.clear()


def _make_fake_cocoa(*, active_on_launch: bool = True) -> tuple[_FakeNSApp, Any, Any]:
    nsapp = _FakeNSApp(active_on_launch=active_on_launch)

    class _FakeNSEvent:
        @staticmethod
        def otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(  # noqa: E501, N802
            event_type: int,
            origin: Any,
            flags: int,
            timestamp: float,
            window_number: int,
            context: Any,
            subtype: int,
            data1: int,
            data2: int,
        ) -> dict[str, Any]:
            return {
                "type": event_type,
                "origin": origin,
                "flags": flags,
                "timestamp": timestamp,
                "window_number": window_number,
                "context": context,
                "subtype": subtype,
                "data1": data1,
                "data2": data2,
            }

    appkit = SimpleNamespace(
        NSApplication=SimpleNamespace(sharedApplication=lambda: nsapp),
        NSObject=_FakeNSObject,
        NSEvent=_FakeNSEvent,
        NSEventTypeApplicationDefined=15,
        NSMakePoint=lambda x, y: (x, y),
        NSTerminateCancel=0,
    )
    app_helper = SimpleNamespace(callAfter=nsapp.call_after)
    return nsapp, appkit, app_helper


class _FakeElectronHost:
    def __init__(self, *, exit_code: int = 0) -> None:
        self.exit_code = exit_code
        self.release_wait = threading.Event()
        self.wait_threads: list[threading.Thread] = []
        self.focus_calls: list[threading.Thread] = []
        self.shutdown_calls: list[threading.Thread] = []
        self.focus_gate: threading.Event | None = None
        self.focus_entered = threading.Event()
        self.wait_error: Exception | None = None

    def wait(self) -> int:
        self.wait_threads.append(threading.current_thread())
        self.release_wait.wait(timeout=5.0)
        if self.wait_error is not None:
            raise self.wait_error
        return self.exit_code

    def focus_window(self) -> dict[str, Any]:
        self.focus_calls.append(threading.current_thread())
        self.focus_entered.set()
        if self.focus_gate is not None:
            self.focus_gate.wait(timeout=5.0)
        return {"ok": True, "focused": True}

    def shutdown(self) -> None:
        self.shutdown_calls.append(threading.current_thread())
        self.release_wait.set()


def test_wait_for_electron_host_non_darwin_delegates_directly() -> None:
    host = _FakeElectronHost(exit_code=7)
    host.release_wait.set()
    desktop_app = SimpleNamespace(_user_requested_quit=False, _shutdown_done=False)

    code = wait_for_electron_host_macos(host, desktop_app, platform_name="linux")

    assert code == 7
    assert host.wait_threads == [threading.current_thread()]


def test_wait_for_electron_host_off_main_thread_delegates_directly() -> None:
    host = _FakeElectronHost(exit_code=3)
    host.release_wait.set()
    desktop_app = SimpleNamespace(_user_requested_quit=False, _shutdown_done=False)
    nsapp, appkit, app_helper = _make_fake_cocoa()
    result: list[int] = []

    def _worker() -> None:
        result.append(
            wait_for_electron_host_macos(
                host,
                desktop_app,
                platform_name="darwin",
                appkit=appkit,
                app_helper=app_helper,
            )
        )

    thread = threading.Thread(target=_worker)
    thread.start()
    thread.join(timeout=3.0)

    assert result == [3]
    assert nsapp.run_threads == []


def test_wait_for_electron_host_macos_pumps_runloop_and_handles_dock_click_non_blocking() -> None:
    """Main thread stays responsive in NSApp.run() while host.wait() runs on a worker.

    Simulates a slow Electron focus RPC triggered by a Dock click while the
    Dodaios Bar is already visible: the Cocoa callback must return immediately
    (no WindowServer stall / "Application Not Responding") and focus must run
    off the main thread.
    """
    nsapp, appkit, app_helper = _make_fake_cocoa(active_on_launch=True)
    host = _FakeElectronHost(exit_code=0)
    focus_gate = threading.Event()
    host.focus_gate = focus_gate
    overlay_restored = threading.Event()

    desktop_app = SimpleNamespace(
        _user_requested_quit=False,
        _shutdown_done=False,
        _window_visible=False,
    )

    def _focus_now() -> dict[str, Any]:
        res = host.focus_window()
        desktop_app._window_visible = True
        overlay_restored.set()
        return res

    desktop_app._focus_window_now = _focus_now
    callback_elapsed: list[float] = []
    callback_returns: list[bool] = []
    callback_done = threading.Event()

    def _simulate_user_dock_click() -> None:
        assert nsapp.running.wait(timeout=3.0), "NSApplication.run() never started"

        def _deliver_reopen_on_main() -> None:
            delegate = nsapp.delegate()
            assert delegate is not None
            t0 = time.monotonic()
            ret = delegate.applicationShouldHandleReopen_hasVisibleWindows_(nsapp, False)
            callback_elapsed.append(time.monotonic() - t0)
            callback_returns.append(bool(ret))
            callback_done.set()

        nsapp.call_after(_deliver_reopen_on_main)
        assert callback_done.wait(timeout=3.0), "AppKit callback blocked on main thread"
        assert host.focus_entered.wait(timeout=3.0), "Dock click never reached Electron focus"
        # Deterministic proof that AppKit's callback returned while focus_window()
        # is still blocked on focus_gate (never stalling the main thread).
        assert callback_returns == [False]
        assert not focus_gate.is_set()
        assert callback_elapsed[0] < 2.0
        focus_gate.set()
        assert overlay_restored.wait(timeout=3.0)
        # Now let Electron exit and confirm NSApp.run() unwinds cleanly.
        host.release_wait.set()

    driver = threading.Thread(target=_simulate_user_dock_click, daemon=True)
    driver.start()

    code = wait_for_electron_host_macos(
        host,
        desktop_app,
        platform_name="darwin",
        appkit=appkit,
        app_helper=app_helper,
    )
    driver.join(timeout=3.0)

    assert code == 0
    assert nsapp.run_threads == [threading.current_thread()]
    assert len(host.wait_threads) == 1
    assert host.wait_threads[0] is not threading.current_thread()
    assert len(host.focus_calls) == 1
    assert host.focus_calls[0] is not threading.current_thread()
    assert desktop_app._window_visible is True
    assert nsapp.stop_calls >= 1
    assert any(ev.get("type") == 15 and at_start is True for ev, at_start in nsapp.posted_events)
    assert nsapp.delegate() is None


def test_wait_for_electron_host_macos_coalesces_explicit_dock_clicks_without_dropping() -> None:
    nsapp, appkit, app_helper = _make_fake_cocoa()
    host = _FakeElectronHost()
    first_release = threading.Event()
    calls: list[int] = []
    second_done = threading.Event()

    def _focus_now() -> dict[str, Any]:
        calls.append(len(calls) + 1)
        if len(calls) == 1:
            host.focus_entered.set()
            first_release.wait(timeout=3.0)
        else:
            second_done.set()
        return {"ok": True, "focused": True}

    desktop_app = SimpleNamespace(
        _user_requested_quit=False,
        _shutdown_done=False,
        _focus_window_now=_focus_now,
    )

    def _driver() -> None:
        assert nsapp.running.wait(timeout=3.0)
        nsapp.call_after(
            lambda: nsapp.delegate().applicationShouldHandleReopen_hasVisibleWindows_(nsapp, True)
        )
        assert host.focus_entered.wait(timeout=3.0)
        # Rapid follow-up Dock clicks while the first RPC is in flight must
        # collapse into exactly one queued follow-up pass, never zero.
        nsapp.call_after(
            lambda: nsapp.delegate().applicationShouldHandleReopen_hasVisibleWindows_(nsapp, True)
        )
        nsapp.call_after(
            lambda: nsapp.delegate().applicationShouldHandleReopen_hasVisibleWindows_(nsapp, True)
        )
        # Give the main loop a tick to deliver both follow-up clicks.
        ping = threading.Event()
        nsapp.call_after(ping.set)
        assert ping.wait(timeout=2.0)
        first_release.set()
        assert second_done.wait(timeout=3.0)
        host.release_wait.set()

    driver = threading.Thread(target=_driver, daemon=True)
    driver.start()

    wait_for_electron_host_macos(
        host,
        desktop_app,
        platform_name="darwin",
        appkit=appkit,
        app_helper=app_helper,
    )
    driver.join(timeout=3.0)

    assert calls == [1, 2]


def test_wait_for_electron_host_macos_activate_waits_for_resign_then_focuses() -> None:
    nsapp, appkit, app_helper = _make_fake_cocoa(active_on_launch=True)
    host = _FakeElectronHost()
    focused_after_resign = threading.Event()
    focus_count = 0

    def _focus_now() -> dict[str, Any]:
        nonlocal focus_count
        focus_count += 1
        focused_after_resign.set()
        return {"ok": True, "focused": True}

    desktop_app = SimpleNamespace(
        _user_requested_quit=False,
        _shutdown_done=False,
        _focus_window_now=_focus_now,
    )

    def _driver() -> None:
        assert nsapp.running.wait(timeout=3.0)
        # Initial launch activation while already active should not race startup.
        nsapp.call_after(lambda: nsapp.delegate().applicationDidBecomeActive_(None))
        ping = threading.Event()
        nsapp.call_after(ping.set)
        assert ping.wait(timeout=2.0)
        assert focus_count == 0
        # Once Electron (or another app) takes focus, Dodaios.app resigns active;
        # switching back via Cmd+Tab must bring Electron forward.
        nsapp.call_after(lambda: nsapp.delegate().applicationDidResignActive_(None))
        nsapp.call_after(lambda: nsapp.delegate().applicationDidBecomeActive_(None))
        assert focused_after_resign.wait(timeout=3.0)
        host.release_wait.set()

    driver = threading.Thread(target=_driver, daemon=True)
    driver.start()

    wait_for_electron_host_macos(
        host,
        desktop_app,
        platform_name="darwin",
        appkit=appkit,
        app_helper=app_helper,
    )
    driver.join(timeout=3.0)

    assert focus_count == 1


def test_wait_for_electron_host_macos_dock_quit_shuts_down_electron_cleanly() -> None:
    nsapp, appkit, app_helper = _make_fake_cocoa()
    host = _FakeElectronHost(exit_code=0)
    desktop_app = SimpleNamespace(_user_requested_quit=False, _shutdown_done=False)
    terminate_replies: list[int] = []

    def _driver() -> None:
        assert nsapp.running.wait(timeout=3.0)

        def _deliver_quit() -> None:
            reply = nsapp.delegate().applicationShouldTerminate_(nsapp)
            terminate_replies.append(int(reply))

        nsapp.call_after(_deliver_quit)

    driver = threading.Thread(target=_driver, daemon=True)
    driver.start()

    code = wait_for_electron_host_macos(
        host,
        desktop_app,
        platform_name="darwin",
        appkit=appkit,
        app_helper=app_helper,
    )
    driver.join(timeout=3.0)

    assert code == 0
    assert terminate_replies == [0]  # NSTerminateCancel so Python teardown finishes
    assert desktop_app._user_requested_quit is True
    assert len(host.shutdown_calls) == 1
    assert host.shutdown_calls[0] is not threading.current_thread()


def test_wait_for_electron_host_macos_propagates_wait_error_and_restores_delegate() -> None:
    nsapp, appkit, app_helper = _make_fake_cocoa()
    sentinel_delegate = object()
    nsapp.setDelegate_(sentinel_delegate)
    host = _FakeElectronHost()
    host.wait_error = RuntimeError("wait boom")

    def _driver() -> None:
        assert nsapp.running.wait(timeout=3.0)
        host.release_wait.set()

    driver = threading.Thread(target=_driver, daemon=True)
    driver.start()

    with pytest.raises(RuntimeError, match="wait boom"):
        wait_for_electron_host_macos(
            host,
            SimpleNamespace(_user_requested_quit=False, _shutdown_done=False),
            platform_name="darwin",
            appkit=appkit,
            app_helper=app_helper,
        )
    driver.join(timeout=3.0)

    assert nsapp.delegate() is sentinel_delegate


class _FakeNSWindow:
    def __init__(self, *, miniaturized: bool = False) -> None:
        self._miniaturized = miniaturized
        self.calls: list[str] = []

    def isMiniaturized(self) -> bool:  # noqa: N802
        self.calls.append("isMiniaturized")
        return self._miniaturized

    def deminiaturize_(self, _sender: Any) -> None:  # noqa: N802
        self._miniaturized = False
        self.calls.append("deminiaturize")

    def makeKeyAndOrderFront_(self, _sender: Any) -> None:  # noqa: N802
        self.calls.append("makeKeyAndOrderFront")


def test_raise_pywebview_window_macos_deminiaturizes_only_when_minimized() -> None:
    nsapp, appkit, app_helper = _make_fake_cocoa()
    mini_nswin = _FakeNSWindow(miniaturized=True)
    zoomed_nswin = _FakeNSWindow(miniaturized=False)

    assert raise_pywebview_window_macos(
        SimpleNamespace(native=mini_nswin),
        platform_name="darwin",
        appkit=appkit,
        app_helper=app_helper,
    ) is True
    assert mini_nswin.calls == ["isMiniaturized", "deminiaturize", "makeKeyAndOrderFront"]
    assert nsapp.unhide_calls == 1
    assert nsapp.activate_calls == [True]

    assert raise_pywebview_window_macos(
        SimpleNamespace(native=zoomed_nswin),
        platform_name="darwin",
        appkit=appkit,
        app_helper=app_helper,
    ) is True
    assert zoomed_nswin.calls == ["isMiniaturized", "makeKeyAndOrderFront"]
    assert nsapp.unhide_calls == 2
    assert nsapp.activate_calls == [True, True]


def test_raise_pywebview_window_macos_marshals_off_main_calls() -> None:
    nsapp, appkit, app_helper = _make_fake_cocoa()
    nswin = _FakeNSWindow(miniaturized=True)
    dispatched: list[tuple[Any, tuple[Any, ...]]] = []

    def _capture_call_after(fn: Any, *args: Any) -> None:
        dispatched.append((fn, args))

    worker_result: list[bool] = []

    def _worker() -> None:
        worker_result.append(
            raise_pywebview_window_macos(
                SimpleNamespace(native=nswin),
                platform_name="darwin",
                appkit=appkit,
                app_helper=SimpleNamespace(callAfter=_capture_call_after),
            )
        )

    thread = threading.Thread(target=_worker)
    thread.start()
    thread.join(timeout=3.0)

    assert worker_result == [True]
    assert nswin.calls == []  # must not touch NSWindow on the worker thread
    assert len(dispatched) == 1
    fn, args = dispatched[0]
    fn(*args)
    assert nswin.calls == ["isMiniaturized", "deminiaturize", "makeKeyAndOrderFront"]
    assert nsapp.activate_calls == [True]


def test_install_macos_pywebview_dock_reopen_raises_and_reopens_closed_window() -> None:
    nsapp, appkit, app_helper = _make_fake_cocoa()
    added_selectors: list[tuple[Any, bytes, bytes]] = []

    class _FakeAppDelegate:
        @classmethod
        def instancesRespondToSelector_(cls, sel: bytes) -> bool:  # noqa: N802
            return sel == b"applicationShouldHandleReopen:hasVisibleWindows:" and hasattr(
                cls, "applicationShouldHandleReopen_hasVisibleWindows_"
            )

    def _fake_selector(fn: Any, *, selector: bytes, signature: bytes) -> Any:
        return SimpleNamespace(fn=fn, selector=selector, signature=signature)

    def _fake_class_add_methods(cls: Any, methods: list[Any]) -> None:
        for method in methods:
            added_selectors.append((cls, method.selector, method.signature))
            cls.applicationShouldHandleReopen_hasVisibleWindows_ = method.fn

    fake_objc = SimpleNamespace(
        _C_NSBOOL=b"Z",
        selector=_fake_selector,
        classAddMethods=_fake_class_add_methods,
    )
    fake_cocoa = SimpleNamespace(BrowserView=SimpleNamespace(AppDelegate=_FakeAppDelegate))

    nswin = _FakeNSWindow(miniaturized=True)
    overlay_restored = threading.Event()
    reopen_threads: list[threading.Thread] = []
    reopened_done = threading.Event()

    def _ensure_main() -> None:
        reopen_threads.append(threading.current_thread())
        reopened_done.set()

    desktop_app = SimpleNamespace(
        _user_requested_quit=False,
        _shutdown_done=False,
        _window=SimpleNamespace(native=nswin),
        _window_visible=False,
        _restore_overlay_for_visible_window=overlay_restored.set,
        _ensure_main_window=_ensure_main,
    )

    assert install_macos_pywebview_dock_reopen(
        desktop_app,
        platform_name="darwin",
        cocoa_module=fake_cocoa,
        appkit=appkit,
        app_helper=app_helper,
        objc_mod=fake_objc,
    ) is True
    # Repeat call is idempotent (no duplicate classAddMethods).
    assert install_macos_pywebview_dock_reopen(
        desktop_app,
        platform_name="darwin",
        cocoa_module=fake_cocoa,
        appkit=appkit,
        app_helper=app_helper,
        objc_mod=fake_objc,
    ) is True
    assert added_selectors == [
        (_FakeAppDelegate, b"applicationShouldHandleReopen:hasVisibleWindows:", b"Z@:@Z")
    ]

    delegate: Any = _FakeAppDelegate()
    # 1. Existing window is minimized: Dock click unhides, deminiaturizes, and activates.
    assert delegate.applicationShouldHandleReopen_hasVisibleWindows_(nsapp, False) is False
    assert nswin.calls == ["isMiniaturized", "deminiaturize", "makeKeyAndOrderFront"]
    assert nsapp.unhide_calls == 1
    assert nsapp.activate_calls == [True]
    assert desktop_app._window_visible is True
    assert overlay_restored.wait(timeout=3.0)

    # 2. Main window closed behind a detached/background window: reopens off-main-thread.
    desktop_app._window = None
    assert delegate.applicationShouldHandleReopen_hasVisibleWindows_(nsapp, False) is False
    assert reopened_done.wait(timeout=3.0)
    assert len(reopen_threads) == 1
    assert reopen_threads[0] is not threading.current_thread()

    # 3. Quitting app ignores Dock click.
    desktop_app._user_requested_quit = True
    assert delegate.applicationShouldHandleReopen_hasVisibleWindows_(nsapp, False) is False
    assert len(reopen_threads) == 1


def test_safe_window_show_routes_to_electron_host_when_active() -> None:
    """Right-clicking the Dodaios Bar (ShowWindowRequested) must raise Electron."""
    app = DesktopApp.__new__(DesktopApp)
    app._window = None  # noqa: SLF001
    app._window_visible = False  # noqa: SLF001
    overlay_restored: list[bool] = []
    app._restore_overlay_for_visible_window = (  # type: ignore[method-assign]  # noqa: SLF001
        lambda: overlay_restored.append(True)
    )
    focus_calls: list[bool] = []

    def _focus_electron() -> dict[str, bool]:
        focus_calls.append(True)
        return {"ok": True, "focused": True}

    app._electron_host = SimpleNamespace(  # noqa: SLF001
        is_running=True,
        focus_window=_focus_electron,
    )

    app._safe_window_show()  # noqa: SLF001

    assert focus_calls == [True]
    assert app._window_visible is True  # noqa: SLF001
    assert overlay_restored == [True]


def test_desktop_focus_and_show_use_macos_native_raise_without_restore(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On macOS with a real native NSWindow handle, bypass Win32 title lookup and restore()."""
    app = DesktopApp.__new__(DesktopApp)
    restore_calls: list[bool] = []
    native_handle = object()
    app._window = SimpleNamespace(  # noqa: SLF001
        native=native_handle,
        show=lambda: None,
        restore=lambda: restore_calls.append(True),
    )
    app._window_visible = False  # noqa: SLF001
    overlay_restored: list[bool] = []
    stale_checked: list[bool] = []
    raised_windows: list[Any] = []
    app._restore_overlay_for_visible_window = (  # type: ignore[method-assign]  # noqa: SLF001
        lambda: overlay_restored.append(True)
    )
    app._reload_window_if_stale = (  # type: ignore[method-assign]  # noqa: SLF001
        lambda: stale_checked.append(True)
    )

    def _fake_raise(win: Any) -> bool:
        raised_windows.append(win)
        return True

    monkeypatch.setattr("dodaios.ui.desktop_app.sys.platform", "darwin")
    monkeypatch.setattr(
        "dodaios.ui.macos_app_lifecycle.raise_pywebview_window_macos",
        _fake_raise,
    )

    result = app._focus_window_now()  # noqa: SLF001
    assert result == {"ok": True, "focused": True}
    assert restore_calls == []
    assert raised_windows == [app._window]  # noqa: SLF001

    app._safe_window_show()  # noqa: SLF001
    assert restore_calls == []
    assert len(raised_windows) == 2
    assert stale_checked == [True]
    assert len(overlay_restored) == 2


def test_degrade_to_browser_ui_stops_macos_tray_before_parking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = DesktopApp.__new__(DesktopApp)
    fake_cfg: Any = SimpleNamespace(ui=SimpleNamespace(admin_api_port=8765))
    app.cfg = fake_cfg
    stopped: list[bool] = []
    app._tray = SimpleNamespace(stop=lambda: stopped.append(True))  # noqa: SLF001
    done_thread = threading.Thread(target=lambda: None)
    done_thread.start()
    done_thread.join()
    app._backend_thread = done_thread  # noqa: SLF001
    app.shutdown = lambda: 0  # type: ignore[method-assign]
    monkeypatch.setattr("dodaios.ui.desktop_app.sys.platform", "darwin")

    code = app._degrade_to_browser_ui(RuntimeError("cocoa init failed"))  # noqa: SLF001

    assert code == 0
    assert stopped == [True]
    assert app._tray is None  # noqa: SLF001


@pytest.mark.skipif(sys.platform != "darwin", reason="Real PyObjC verification runs on macOS")
def test_real_pyobjc_delegate_class_exposes_macos_lifecycle_selectors() -> None:
    """On macOS CI, prove PyObjC registers every AppKit selector with valid encodings."""
    AppKit = pytest.importorskip("AppKit")
    objc = pytest.importorskip("objc")

    delegate_cls = _get_delegate_class(AppKit, objc)
    delegate = delegate_cls.alloc().init()
    for selector in (
        b"applicationDidFinishLaunching:",
        b"applicationShouldHandleReopen:hasVisibleWindows:",
        b"applicationDidBecomeActive:",
        b"applicationDidResignActive:",
        b"applicationShouldTerminate:",
    ):
        assert delegate.respondsToSelector_(selector), f"Missing ObjC selector {selector!r}"

    reopen_sig = delegate.methodSignatureForSelector_(
        b"applicationShouldHandleReopen:hasVisibleWindows:"
    )
    assert reopen_sig is not None
    assert reopen_sig.methodReturnType() in (b"B", b"c")
    assert reopen_sig.getArgumentTypeAtIndex_(3) in (b"B", b"c")

    term_sig = delegate.methodSignatureForSelector_(b"applicationShouldTerminate:")
    assert term_sig is not None
    assert term_sig.methodReturnType() in (b"Q", b"L", b"I")

    for notif_sel in (
        b"applicationDidFinishLaunching:",
        b"applicationDidBecomeActive:",
        b"applicationDidResignActive:",
    ):
        sig = delegate.methodSignatureForSelector_(notif_sel)
        assert sig is not None
        assert sig.methodReturnType() == b"v"


@pytest.mark.skipif(
    sys.platform != "darwin", reason="Real pywebview Cocoa verification runs on macOS"
)
def test_real_pywebview_cocoa_app_delegate_accepts_dock_reopen_selector() -> None:
    """On macOS CI with pywebview installed, verify BrowserView.AppDelegate accepts the selector."""
    from dodaios.ui.macos_app_lifecycle import _reset_pywebview_reopen_state

    cocoa = pytest.importorskip("webview.platforms.cocoa")
    pytest.importorskip("AppKit")
    pytest.importorskip("objc")

    fake_app = SimpleNamespace(_user_requested_quit=False, _shutdown_done=False, _window=None)
    try:
        assert install_macos_pywebview_dock_reopen(fake_app, platform_name="darwin") is True
        assert cocoa.BrowserView.AppDelegate.instancesRespondToSelector_(
            b"applicationShouldHandleReopen:hasVisibleWindows:"
        )
    finally:
        _reset_pywebview_reopen_state()


def test_try_run_electron_shell_routes_wait_through_macos_supervisor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """try_run_electron_shell must wait via wait_for_electron_host_macos, never bare host.wait."""
    from dodaios.ui.electron_host import try_run_electron_shell

    observed: list[tuple[Any, Any]] = []

    class _PrestartedHost:
        is_running = True
        config = None
        shutdown_called = False

        def wait(self) -> int:
            raise AssertionError("bare host.wait() must not bypass wait_for_electron_host_macos")

        def shutdown(self) -> None:
            self.shutdown_called = True

    host = _PrestartedHost()
    desktop_app = SimpleNamespace(
        _prestarted_electron_host=host,
        _electron_host=None,
        _window_visible=False,
        _webview_persistent_profile=False,
        _user_requested_quit=False,
        _wait_for_backend=lambda: True,
        _start_tray_and_bridge=lambda: None,
        _start_desktop_integration_repair=lambda: None,
        _arm_force_exit=lambda **_kw: None,
        _hand_off_to_background_service=lambda: None,
        _exit_after_backend_shutdown=lambda _code: None,
        shutdown=lambda: 0,
    )

    def _fake_wait(h: Any, app: Any) -> int:
        observed.append((h, app))
        return 0

    monkeypatch.setattr("dodaios.ui.electron_runtime.resolve_desktop_shell", lambda _d: "electron")
    monkeypatch.setattr(
        "dodaios.ui.macos_app_lifecycle.wait_for_electron_host_macos",
        _fake_wait,
    )

    code = try_run_electron_shell(desktop_app)

    assert code == 0
    assert observed == [(host, desktop_app)]
    assert host.shutdown_called is True


def test_electron_host_shutdown_actually_sends_shell_shutdown_rpc() -> None:
    """ElectronDesktopHost.shutdown() must still deliver POST /shell/shutdown after _closed=True."""
    import http.server
    import json
    import socketserver

    from dodaios.ui.electron_host import ElectronDesktopHost, ElectronLaunchConfig

    received: list[tuple[str, str, str]] = []
    shutdown_hit = threading.Event()

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            token = self.headers.get("X-Dodaios-Shell-Token", "")
            length = int(self.headers.get("Content-Length", "0"))
            if length:
                self.rfile.read(length)
            received.append(("POST", self.path, token))
            shutdown_hit.set()
            body = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    srv = _Server(("127.0.0.1", 0), _Handler)
    port = int(srv.server_address[1])
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    class _FakeProc:
        pid = 999999
        stdin = None

        def poll(self) -> int | None:
            return 0 if shutdown_hit.is_set() else None

        def wait(self, timeout: float | None = None) -> int:
            assert shutdown_hit.wait(timeout=timeout or 2.0)
            return 0

        def terminate(self) -> None:
            return

    try:
        import secrets

        host = ElectronDesktopHost(
            ElectronLaunchConfig(
                app_url="http://127.0.0.1:8765",
                window_title="Dodaios",
                theme_background="#0f1115",
                session_token=secrets.token_hex(8),
                broker_token=secrets.token_hex(8),
            )
        )
        host._control_url = f"http://127.0.0.1:{port}"  # noqa: SLF001
        host._proc = _FakeProc()  # type: ignore[assignment]  # noqa: SLF001
        host.shutdown()

        assert received == [("POST", "/shell/shutdown", host._control_token)]  # noqa: SLF001
        assert host.is_running is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_wait_for_electron_host_macos_does_not_exit_early_when_tray_stopping() -> None:
    """Tray quit_all sets tray._stopping and stops NSApp before Electron exits; wait for host."""
    nsapp, appkit, app_helper = _make_fake_cocoa()
    host = _FakeElectronHost(exit_code=0)
    tray_stopping = threading.Event()
    desktop_app = SimpleNamespace(
        _user_requested_quit=False,
        _shutdown_done=False,
        _tray=SimpleNamespace(_stopping=tray_stopping),
    )
    released_after_early_stop = threading.Event()

    def _driver() -> None:
        assert nsapp.running.wait(timeout=3.0)
        tray_stopping.set()
        # Simulate pystray icon.stop() unwinding NSApp.run() while Electron is
        # still shutting down via _bridge_loop.
        nsapp.call_after(nsapp.stop_, None)
        time.sleep(0.08)
        assert not host.release_wait.is_set()
        released_after_early_stop.set()
        host.release_wait.set()

    driver = threading.Thread(target=_driver, daemon=True)
    driver.start()

    code = wait_for_electron_host_macos(
        host,
        desktop_app,
        platform_name="darwin",
        appkit=appkit,
        app_helper=app_helper,
    )
    driver.join(timeout=3.0)

    assert code == 0
    assert released_after_early_stop.is_set()


def test_wait_for_electron_host_macos_defers_stop_via_call_later_during_finish_launching() -> None:
    """Stop scheduled while isRunning() is False defers via callLater until run loop is active."""
    nsapp, appkit, _ = _make_fake_cocoa()
    host = _FakeElectronHost(exit_code=0)
    is_running_flag = {"value": False}
    call_later_invocations: list[float] = []

    def _is_running() -> bool:
        return is_running_flag["value"]

    nsapp.isRunning = _is_running  # type: ignore[attr-defined]

    def _call_later(delay: float, fn: Any, *args: Any) -> None:
        call_later_invocations.append(delay)

        def _fire() -> None:
            if delay > 0:
                time.sleep(delay)
            nsapp.call_after(fn, *args)

        threading.Thread(target=_fire, daemon=True).start()

    orig_run = nsapp.run

    def _run_with_running_transition() -> None:
        def _mark_running_soon() -> None:
            time.sleep(0.03)
            is_running_flag["value"] = True

        threading.Thread(target=_mark_running_soon, daemon=True).start()
        orig_run()

    nsapp.run = _run_with_running_transition  # type: ignore[method-assign]
    app_helper = SimpleNamespace(callAfter=nsapp.call_after, callLater=_call_later)

    def _driver() -> None:
        assert nsapp.running.wait(timeout=3.0)
        host.release_wait.set()

    driver = threading.Thread(target=_driver, daemon=True)
    driver.start()

    code = wait_for_electron_host_macos(
        host,
        SimpleNamespace(_user_requested_quit=False, _shutdown_done=False),
        platform_name="darwin",
        appkit=appkit,
        app_helper=app_helper,
    )
    driver.join(timeout=3.0)

    assert code == 0
    assert call_later_invocations, "Expected AppHelper.callLater to defer stop until running"
    assert nsapp.stop_calls >= 1


def test_reopen_dispatcher_recovers_in_flight_when_thread_start_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui.macos_app_lifecycle import _ReopenDispatcher

    ran = threading.Event()
    dispatcher = _ReopenDispatcher(ran.set)
    orig_start = threading.Thread.start
    attempts = {"count": 0}

    def _flaky_start(self: threading.Thread) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("can't start new thread")
        orig_start(self)

    monkeypatch.setattr(threading.Thread, "start", _flaky_start)

    with pytest.raises(RuntimeError, match="can't start new thread"):
        dispatcher.trigger(explicit=True)

    # Second trigger must succeed instead of staying permanently wedged.
    assert dispatcher.trigger(explicit=True) is True
    assert ran.wait(timeout=3.0)


def test_raise_nswindow_on_main_catches_invalidated_window_exception() -> None:
    from dodaios.ui.macos_app_lifecycle import _raise_nswindow_on_main

    _, appkit, _ = _make_fake_cocoa()

    class _DeadNSWindow:
        def makeKeyAndOrderFront_(self, _sender: Any) -> None:  # noqa: N802
            raise RuntimeError("NSWindow already released")

    assert _raise_nswindow_on_main(_DeadNSWindow(), appkit) is False


def test_pywebview_dock_reopen_coalesces_overlay_restore_and_offloads_missing_native() -> None:
    from dodaios.ui.macos_app_lifecycle import _reset_pywebview_reopen_state

    nsapp, appkit, app_helper = _make_fake_cocoa()

    class _FakeDelegate2:
        pass

    fake_cocoa = SimpleNamespace(BrowserView=SimpleNamespace(AppDelegate=_FakeDelegate2))
    nswin = _FakeNSWindow(miniaturized=False)
    overlay_gate = threading.Event()
    overlay_entered = threading.Event()
    overlay_calls: list[int] = []
    second_overlay_done = threading.Event()

    def _restore_overlay() -> None:
        overlay_calls.append(len(overlay_calls) + 1)
        if len(overlay_calls) == 1:
            overlay_entered.set()
            overlay_gate.wait(timeout=3.0)
        else:
            second_overlay_done.set()

    ensure_threads: list[threading.Thread] = []
    ensure_done = threading.Event()

    def _ensure_main() -> None:
        ensure_threads.append(threading.current_thread())
        ensure_done.set()

    desktop_app = SimpleNamespace(
        _user_requested_quit=False,
        _shutdown_done=False,
        _window=SimpleNamespace(native=nswin),
        _window_visible=False,
        _restore_overlay_for_visible_window=_restore_overlay,
        _ensure_main_window=_ensure_main,
    )

    try:
        assert install_macos_pywebview_dock_reopen(
            desktop_app,
            platform_name="darwin",
            cocoa_module=fake_cocoa,
            appkit=appkit,
            app_helper=app_helper,
            objc_mod=SimpleNamespace(),
        ) is True
        delegate: Any = _FakeDelegate2()

        # Burst of 5 Dock clicks while first overlay restore is in flight must
        # coalesce into at most 1 queued follow-up (never 5 concurrent threads).
        delegate.applicationShouldHandleReopen_hasVisibleWindows_(nsapp, True)
        assert overlay_entered.wait(timeout=3.0)
        for _ in range(4):
            delegate.applicationShouldHandleReopen_hasVisibleWindows_(nsapp, True)
        overlay_gate.set()
        assert second_overlay_done.wait(timeout=3.0)
        assert overlay_calls == [1, 2]

        # When window exists but window.native is None, offload via _ensure_main_window
        # instead of calling window.show() synchronously on AppKit's main thread.
        sync_show_called: list[bool] = []
        desktop_app._window = SimpleNamespace(
            native=None,
            show=lambda: sync_show_called.append(True),
        )
        delegate.applicationShouldHandleReopen_hasVisibleWindows_(nsapp, False)
        assert ensure_done.wait(timeout=3.0)
        assert sync_show_called == []
        assert len(ensure_threads) == 1
        assert ensure_threads[0] is not threading.current_thread()
    finally:
        _reset_pywebview_reopen_state()


def test_ensure_main_window_electron_routes_through_safe_show_and_survives_error() -> None:
    app = DesktopApp.__new__(DesktopApp)
    app._window = None  # noqa: SLF001
    app._window_visible = False  # noqa: SLF001
    app._sync_background_tray = lambda: None  # type: ignore[method-assign]  # noqa: SLF001
    overlay_restored: list[bool] = []
    app._restore_overlay_for_visible_window = (  # type: ignore[method-assign]  # noqa: SLF001
        lambda: overlay_restored.append(True)
    )
    app._electron_host = SimpleNamespace(  # noqa: SLF001
        is_running=True,
        focus_window=lambda: {"ok": True, "focused": True},
    )

    app._ensure_main_window()  # noqa: SLF001
    assert app._window_visible is True  # noqa: SLF001
    assert overlay_restored == [True]

    # A failing Electron focus RPC must be logged and never crash the tray bridge.
    def _boom() -> dict[str, Any]:
        raise RuntimeError("control server died")

    app._electron_host = SimpleNamespace(is_running=True, focus_window=_boom)  # noqa: SLF001
    app._ensure_main_window()  # noqa: SLF001


def test_focus_window_now_does_not_mark_visible_when_raise_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = DesktopApp.__new__(DesktopApp)
    app._window = SimpleNamespace(native=object())  # noqa: SLF001
    app._window_visible = False  # noqa: SLF001
    overlay_restored: list[bool] = []
    app._restore_overlay_for_visible_window = (  # type: ignore[method-assign]  # noqa: SLF001
        lambda: overlay_restored.append(True)
    )
    monkeypatch.setattr("dodaios.ui.desktop_app.sys.platform", "darwin")
    monkeypatch.setattr(
        "dodaios.ui.macos_app_lifecycle.raise_pywebview_window_macos",
        lambda _win: False,
    )

    assert app._focus_window_now() == {"ok": False, "focused": False}  # noqa: SLF001
    assert app._window_visible is False  # noqa: SLF001
    assert overlay_restored == []


def test_jarvis_tray_stop_executes_directly_on_main_when_nsapp_not_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When NSApp.isRunning() is False on main thread, tray.stop() must not strand icon.stop()."""
    from dodaios.ui.tray import JarvisTray

    stopped: list[bool] = []
    queued: list[Any] = []
    running_state = {"value": False}
    fake_nsapp = SimpleNamespace(isRunning=lambda: running_state["value"])
    monkeypatch.setitem(
        sys.modules,
        "AppKit",
        SimpleNamespace(NSApplication=SimpleNamespace(sharedApplication=lambda: fake_nsapp)),
    )
    monkeypatch.setitem(
        sys.modules,
        "PyObjCTools",
        SimpleNamespace(AppHelper=SimpleNamespace(callAfter=lambda fn, *a: queued.append((fn, a)))),
    )

    tray = JarvisTray()
    tray._darwin_detached = True  # noqa: SLF001
    tray._icon = SimpleNamespace(stop=lambda: stopped.append(True))  # noqa: SLF001
    tray.stop()

    assert stopped == [True]
    assert queued == []

    # When NSApp.isRunning() is True, main-thread calls still defer via AppHelper.callAfter.
    running_state["value"] = True
    tray2 = JarvisTray()
    tray2._darwin_detached = True  # noqa: SLF001
    tray2._icon = SimpleNamespace(stop=lambda: stopped.append(True))  # noqa: SLF001
    tray2.stop()

    assert len(stopped) == 1
    assert len(queued) == 1


