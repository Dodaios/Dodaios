"""Unit tests for Track C: parallel Electron cold launch overlapping _build_desktop_app()."""

from __future__ import annotations

import secrets
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.ui import electron_host as eh


def test_prestart_electron_shell_returns_none_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[str] = []
    from dodaios.ui import electron_runtime

    monkeypatch.setattr(
        electron_runtime,
        "resolve_desktop_shell",
        lambda _d=None: called.append("resolve") or "electron",
    )
    for var in ("DODAIOS_PARALLEL_ELECTRON_BOOT", "JARVIS_PARALLEL_ELECTRON_BOOT"):
        monkeypatch.delenv("DODAIOS_PARALLEL_ELECTRON_BOOT", raising=False)
        monkeypatch.delenv("JARVIS_PARALLEL_ELECTRON_BOOT", raising=False)
        for val in ("0", "off", "FALSE", "false"):
            monkeypatch.setenv(var, val)
            res = eh.prestart_electron_shell(
                app_url="http://127.0.0.1:47821",
                session_token=secrets.token_hex(8),
                broker_token=secrets.token_hex(8),
            )
            assert res is None
    assert called == []


def test_prestart_electron_shell_returns_none_when_shell_not_electron(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.ui import electron_runtime

    monkeypatch.delenv("DODAIOS_PARALLEL_ELECTRON_BOOT", raising=False)
    monkeypatch.delenv("JARVIS_PARALLEL_ELECTRON_BOOT", raising=False)
    monkeypatch.setattr(electron_runtime, "resolve_desktop_shell", lambda _d=None: "pywebview")

    def _boom(*_a: object, **_kw: object) -> None:
        raise AssertionError("ElectronDesktopHost must not be constructed for pywebview")

    monkeypatch.setattr(eh, "ElectronDesktopHost", _boom)
    assert (
        eh.prestart_electron_shell(
            app_url="http://127.0.0.1:47821",
            session_token=secrets.token_hex(8),
            broker_token=secrets.token_hex(8),
            data_dir=tmp_path,
        )
        is None
    )


def test_prestart_electron_shell_starts_host_and_recovers_from_runtime_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.ui import electron_runtime

    monkeypatch.delenv("DODAIOS_PARALLEL_ELECTRON_BOOT", raising=False)
    monkeypatch.delenv("JARVIS_PARALLEL_ELECTRON_BOOT", raising=False)
    monkeypatch.setattr(electron_runtime, "resolve_desktop_shell", lambda _d=None: "electron")

    started: list[eh.ElectronLaunchConfig] = []

    class FakeHost:
        def __init__(self, config: eh.ElectronLaunchConfig) -> None:
            self.config = config
            self.is_running = False

        def start(self) -> None:
            started.append(self.config)
            self.is_running = True

    monkeypatch.setattr(eh, "ElectronDesktopHost", FakeHost)
    sess = secrets.token_hex(8)
    broker = secrets.token_hex(8)
    host = eh.prestart_electron_shell(
        app_url="http://127.0.0.1:47821",
        session_token=sess,
        broker_token=broker,
        data_dir=tmp_path,
        theme_background="#ffffff",
        window_title="Dodaios Test",
    )
    assert isinstance(host, FakeHost)
    assert host.is_running is True
    assert len(started) == 1
    assert started[0].app_url == "http://127.0.0.1:47821"
    assert started[0].session_token == sess
    assert started[0].broker_token == broker
    assert started[0].theme_background == "#ffffff"
    assert started[0].window_title == "Dodaios Test"

    class FailingHost:
        def __init__(self, config: eh.ElectronLaunchConfig) -> None:
            self.config = config

        def start(self) -> None:
            raise RuntimeError("electron binary missing")

    monkeypatch.setattr(eh, "ElectronDesktopHost", FailingHost)
    assert (
        eh.prestart_electron_shell(
            app_url="http://127.0.0.1:47821",
            session_token=sess,
            broker_token=broker,
            data_dir=tmp_path,
        )
        is None
    )


def test_resolve_fast_theme_background_reads_bom_toml(tmp_path: Path) -> None:
    light_toml = tmp_path / "light.toml"
    light_toml.write_bytes(b"\xef\xbb\xbf[ui]\ntheme = 'light'\n")
    assert eh.resolve_fast_theme_background(light_toml) == "#ffffff"

    dark_toml = tmp_path / "dark.toml"
    dark_toml.write_text("[ui]\ntheme = 'dark'\n", encoding="utf-8")
    assert eh.resolve_fast_theme_background(dark_toml) == "#0a0a0a"

    missing_toml = tmp_path / "missing.toml"
    assert eh.resolve_fast_theme_background(missing_toml) == "#0a0a0a"


def test_desktop_app_accepts_broker_token_kwarg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.core.config import JarvisConfig
    from dodaios.ui import desktop_app as da

    monkeypatch.setattr(da, "install_desktop_log_sink", lambda *_a, **_kw: None)
    monkeypatch.setattr(da, "_install_crash_hooks", lambda: None)

    sess = secrets.token_hex(12)
    broker = secrets.token_hex(12)
    app = da.DesktopApp(JarvisConfig(), session_token=sess, broker_token=broker)
    assert app.session_token == sess
    assert app.realtime_transport_broker_token == broker
    assert app._prestarted_electron_host is None

    app_default = da.DesktopApp(JarvisConfig())
    assert app_default.realtime_transport_broker_token
    assert app_default.realtime_transport_broker_token != broker


def test_try_run_electron_shell_adopts_prestarted_without_second_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.ui import electron_runtime

    monkeypatch.setattr(electron_runtime, "resolve_desktop_shell", lambda _d=None: "electron")

    def _forbid_spawn(*_a: object, **_kw: object) -> None:
        raise AssertionError("try_run_electron_shell must adopt prestarted host, not spawn again")

    monkeypatch.setattr(eh, "ElectronDesktopHost", _forbid_spawn)

    sess = secrets.token_hex(8)
    broker = secrets.token_hex(8)
    events: list[str] = []

    class FakePrestarted:
        def __init__(self) -> None:
            self.is_running = True
            self.config = eh.ElectronLaunchConfig(
                app_url="http://127.0.0.1:47821",
                window_title="Dodaios",
                theme_background="#0a0a0a",
                session_token=sess,
                broker_token=broker,
                user_data_dir=tmp_path / "profile",
                data_dir=tmp_path,
            )

        def wait(self) -> int:
            events.append("wait")
            return 0

        def shutdown(self) -> None:
            events.append("host.shutdown")
            self.is_running = False

    prestarted = FakePrestarted()
    desktop_app = SimpleNamespace(
        _prestarted_electron_host=prestarted,
        _electron_host=None,
        _window_visible=False,
        _webview_persistent_profile=False,
        _user_requested_quit=False,
        session_token=sess,
        realtime_transport_broker_token=broker,
        _url=lambda: "http://127.0.0.1:47821",
        _wait_for_backend=lambda: events.append("wait_backend") or True,
        _start_tray_and_bridge=lambda: events.append("tray"),
        _start_desktop_integration_repair=lambda: events.append("repair"),
        _arm_force_exit=lambda **_kw: events.append("arm_force_exit"),
        _hand_off_to_background_service=lambda: events.append("handoff"),
        shutdown=lambda: events.append("app.shutdown") or 0,
        _exit_after_backend_shutdown=lambda code: events.append(f"exit:{code}"),
    )

    rc = eh.try_run_electron_shell(desktop_app)
    assert rc == 0
    assert desktop_app._prestarted_electron_host is None
    assert desktop_app._electron_host is None
    assert desktop_app._window_visible is False
    assert desktop_app._webview_persistent_profile is True
    assert events == [
        "wait_backend",
        "tray",
        "repair",
        "wait",
        "host.shutdown",
        "arm_force_exit",
        "handoff",
        "app.shutdown",
        "exit:0",
    ]


def test_try_run_electron_shell_shuts_down_prestarted_when_backend_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui import electron_runtime

    monkeypatch.setattr(electron_runtime, "resolve_desktop_shell", lambda _d=None: "electron")
    shut_down: list[bool] = []
    prestarted = SimpleNamespace(is_running=True, shutdown=lambda: shut_down.append(True))
    app = SimpleNamespace(
        _prestarted_electron_host=prestarted,
        _wait_for_backend=lambda: False,
        _format_backend_boot_failure=lambda: "backend failed",
        shutdown=lambda: 0,
    )
    assert eh.try_run_electron_shell(app) == 2
    assert shut_down == [True]
    assert app._prestarted_electron_host is None


def test_try_run_electron_shell_replaces_mismatched_prestarted_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.ui import electron_runtime

    monkeypatch.setattr(electron_runtime, "resolve_desktop_shell", lambda _d=None: "electron")
    sess = secrets.token_hex(8)
    broker = secrets.token_hex(8)
    shut_down: list[str] = []
    spawned: list[eh.ElectronLaunchConfig] = []

    prestarted = SimpleNamespace(
        is_running=True,
        config=eh.ElectronLaunchConfig(
            app_url="http://127.0.0.1:47821",
            window_title="Dodaios",
            theme_background="#0a0a0a",
            session_token=sess,
            broker_token=broker,
            data_dir=tmp_path,
        ),
        shutdown=lambda: shut_down.append("prestarted"),
    )

    class FreshHost:
        def __init__(self, config: eh.ElectronLaunchConfig) -> None:
            self.config = config
            spawned.append(config)

        def start(self) -> None:
            return None

        def wait(self) -> int:
            return 0

        def shutdown(self) -> None:
            shut_down.append("fresh")

    monkeypatch.setattr(eh, "ElectronDesktopHost", FreshHost)
    app = SimpleNamespace(
        _prestarted_electron_host=prestarted,
        _electron_host=None,
        _window_visible=False,
        _webview_persistent_profile=False,
        _user_requested_quit=False,
        session_token=sess,
        realtime_transport_broker_token=broker,
        _url=lambda: "http://localhost:5173",
        _window_background=lambda: "#0a0a0a",
        _wait_for_backend=lambda: True,
        _start_tray_and_bridge=lambda: None,
        _start_desktop_integration_repair=lambda: None,
        _arm_force_exit=lambda **_kw: None,
        _hand_off_to_background_service=lambda: None,
        shutdown=lambda: 0,
        _exit_after_backend_shutdown=lambda _c: None,
    )
    assert eh.try_run_electron_shell(app) == 0
    assert shut_down == ["prestarted", "fresh"]
    assert len(spawned) == 1
    assert spawned[0].app_url == "http://localhost:5173"


def test_prestart_electron_after_bootstrap_event_ordering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    fake_host = SimpleNamespace(is_running=True)

    def _fake_prestart(**kw: Any) -> Any:
        calls.append(kw)
        return fake_host

    monkeypatch.setattr(eh, "prestart_electron_shell", _fake_prestart)

    # Case 1: bootstrap_bound fires before app_ready -> prestarts immediately.
    bound = threading.Event()
    ready = threading.Event()
    bound.set()
    res = eh.prestart_electron_after_bootstrap(
        bound, ready, "http://127.0.0.1:47821", "s1", "b1", timeout_s=1.0
    )
    assert res is fake_host
    assert len(calls) == 1

    # Case 2: app_ready fires without bootstrap_bound -> skips prestart cleanly.
    bound2 = threading.Event()
    ready2 = threading.Event()
    ready2.set()
    res2 = eh.prestart_electron_after_bootstrap(
        bound2, ready2, "http://127.0.0.1:47821", "s2", "b2", timeout_s=1.0
    )
    assert res2 is None
    assert len(calls) == 1


def test_run_desktop_fast_cleans_up_prestarted_on_already_running_and_app_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui import desktop_app as da
    from dodaios.ui.web import launcher

    monkeypatch.setattr(launcher, "_fast_uses_persistent_server", lambda: False)
    monkeypatch.setattr(launcher, "_ensure_windows_app_identity", lambda **_kw: None)
    monkeypatch.setattr(launcher, "_fast_admin_port", lambda: 47821)
    monkeypatch.setattr(launcher, "_fast_auth_token_env", lambda: "JARVIS_UI_TOKEN")
    monkeypatch.setattr(launcher, "_fast_vite_dev_url", lambda _dev: None)

    args = SimpleNamespace(dev=False, port=47821, no_lock=True)

    # Scenario A: bootstrap binds, Electron prestarts, then lock reports already_running.
    order: list[str] = []
    prestarted_a = SimpleNamespace(shutdown=lambda: order.append("prestarted.shutdown"))
    monkeypatch.setattr(da, "focus_existing_instance_robust", lambda: order.append("focus") or True)
    monkeypatch.setattr(launcher, "_health_answers", lambda _port: True)

    def _fake_backend_already_running(
        _args, _port, _token, holder, app_ready, bootstrap_bound=None, _broker_token=None
    ) -> None:
        if bootstrap_bound is not None:
            bootstrap_bound.set()
        holder["already_running"] = True
        app_ready.set()

    monkeypatch.setattr(launcher, "_desktop_backend_main", _fake_backend_already_running)
    monkeypatch.setattr(eh, "prestart_electron_after_bootstrap", lambda *_a, **_kw: prestarted_a)

    assert launcher._run_desktop_fast(args) == 3
    assert order == ["prestarted.shutdown", "focus"]

    # Scenario B: bootstrap binds, Electron prestarts, then _build_desktop_app fails (app is None).
    shut_b: list[bool] = []
    prestarted_b = SimpleNamespace(shutdown=lambda: shut_b.append(True))

    def _fake_backend_failed(
        _args, _port, _token, holder, app_ready, bootstrap_bound=None, _broker_token=None
    ) -> None:
        if bootstrap_bound is not None:
            bootstrap_bound.set()
        holder["err"] = "RuntimeError('boom')"
        app_ready.set()

    monkeypatch.setattr(launcher, "_desktop_backend_main", _fake_backend_failed)
    monkeypatch.setattr(eh, "prestart_electron_after_bootstrap", lambda *_a, **_kw: prestarted_b)

    assert launcher._run_desktop_fast(args) is None
    assert shut_b == [True]


def test_run_desktop_fast_attaches_prestarted_host_and_runs_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui.web import launcher

    monkeypatch.setattr(launcher, "_fast_uses_persistent_server", lambda: False)
    monkeypatch.setattr(launcher, "_ensure_windows_app_identity", lambda **_kw: None)
    monkeypatch.setattr(launcher, "_fast_admin_port", lambda: 47821)
    monkeypatch.setattr(launcher, "_fast_auth_token_env", lambda: "JARVIS_UI_TOKEN")
    monkeypatch.setattr(launcher, "_fast_vite_dev_url", lambda _dev: None)

    seen: dict[str, Any] = {}
    prestarted_shut: list[bool] = []
    prestarted = SimpleNamespace(is_running=True, shutdown=lambda: prestarted_shut.append(True))
    lock_released: list[bool] = []

    class FakeApp:
        def __init__(self) -> None:
            self._prestarted_electron_host: Any = None
            self._backend_thread: Any = None

        def run_window_only(self) -> int:
            seen["adopted_host"] = self._prestarted_electron_host
            # Simulate try_run_electron_shell taking ownership and clearing the attr.
            self._prestarted_electron_host = None
            return 0

    def _fake_backend(
        _args, _port, token, holder, app_ready, bootstrap_bound=None, broker_token=None
    ) -> None:
        seen["backend_token"] = token
        seen["backend_broker_token"] = broker_token
        if bootstrap_bound is not None:
            bootstrap_bound.set()
        holder["app"] = FakeApp()
        holder["lock"] = SimpleNamespace(release=lambda: lock_released.append(True))
        app_ready.set()

    def _fake_prestart_after(
        bootstrap_bound, app_ready, app_url, session_token, broker_token, **_kw
    ):
        seen["prestart_url"] = app_url
        seen["prestart_token"] = session_token
        seen["prestart_broker_token"] = broker_token
        assert bootstrap_bound.wait(timeout=2.0)
        return prestarted

    monkeypatch.setattr(launcher, "_desktop_backend_main", _fake_backend)
    monkeypatch.setattr(eh, "prestart_electron_after_bootstrap", _fake_prestart_after)

    args = SimpleNamespace(dev=False, port=47821, no_lock=True)
    assert launcher._run_desktop_fast(args) == 0
    assert seen["adopted_host"] is prestarted
    assert seen["prestart_url"] == "http://127.0.0.1:47821"
    assert seen["prestart_token"] == seen["backend_token"]
    assert seen["prestart_broker_token"] == seen["backend_broker_token"]
    assert prestarted_shut == []
    assert lock_released == [True]


def test_desktop_backend_main_5_arg_compat_and_bootstrap_bound_timing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.core import config as cfg_mod
    from dodaios.core.config import JarvisConfig
    from dodaios.ui import desktop_app as da
    from dodaios.ui.web import launcher

    fake_bootstrap = SimpleNamespace(stop=lambda: None)
    monkeypatch.setattr(launcher, "_serve_bootstrap_with_retry", lambda *_a, **_kw: fake_bootstrap)
    monkeypatch.setattr(launcher, "_fast_vite_dev_url", lambda _dev: None)
    monkeypatch.setattr(launcher, "_ensure_control_key_bg", lambda: None)
    monkeypatch.setattr(cfg_mod, "ensure_project_root_cwd", lambda: None)
    monkeypatch.setattr(cfg_mod, "refresh_persisted_env_from_user_registry", lambda: None)
    monkeypatch.setattr(cfg_mod, "load_config", lambda: JarvisConfig())

    args = SimpleNamespace(dev=False, port=47821, no_lock=True)

    # 1. Legacy 5-positional-arg caller: DesktopApp must NOT receive broker_token kwarg.
    recorded_5: list[dict[str, Any]] = []

    class FakeDesktopApp5:
        def __init__(self, cfg: Any, *, session_token: str | None = None) -> None:
            recorded_5.append({"session_token": session_token})
            self._backend_ready_event = threading.Event()

        def _run_backend(self, **_kw: Any) -> None:
            return None

    monkeypatch.setattr(da, "DesktopApp", FakeDesktopApp5)
    holder5: dict[str, Any] = {"app": None, "err": None, "lock": None, "already_running": False}
    ready5 = threading.Event()
    tok5 = secrets.token_hex(8)
    launcher._desktop_backend_main(args, 47821, tok5, holder5, ready5)
    assert ready5.is_set()
    assert holder5["err"] is None
    assert isinstance(holder5["app"], FakeDesktopApp5)
    assert recorded_5 == [{"session_token": tok5}]

    # 2. 7-arg parallel caller: bootstrap_bound MUST already be set BEFORE DesktopApp builds!
    bound = threading.Event()
    ready7 = threading.Event()
    observed: dict[str, Any] = {}

    class FakeDesktopApp7:
        def __init__(
            self,
            cfg: Any,
            *,
            session_token: str | None = None,
            broker_token: str | None = None,
        ) -> None:
            observed["bound_during_build"] = bound.is_set()
            observed["ready_during_build"] = ready7.is_set()
            observed["session_token"] = session_token
            observed["broker_token"] = broker_token
            self._backend_ready_event = threading.Event()

        def _run_backend(self, **_kw: Any) -> None:
            return None

    monkeypatch.setattr(da, "DesktopApp", FakeDesktopApp7)
    holder7: dict[str, Any] = {"app": None, "err": None, "lock": None, "already_running": False}
    tok7 = secrets.token_hex(8)
    broker7 = secrets.token_hex(8)
    launcher._desktop_backend_main(args, 47821, tok7, holder7, ready7, bound, broker7)
    assert ready7.is_set()
    assert holder7["err"] is None
    assert observed == {
        "bound_during_build": True,
        "ready_during_build": False,
        "session_token": tok7,
        "broker_token": broker7,
    }
