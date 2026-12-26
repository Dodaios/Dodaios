"""Unit tests for ElectronDesktopHost config, shell dispatch, and fallback behavior."""

from __future__ import annotations

import secrets
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.ui import electron_host as eh


def test_launch_env_strips_electron_run_as_node_and_passes_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ELECTRON_RUN_AS_NODE", "1")
    sess_tok = secrets.token_hex(8)
    broker_tok = secrets.token_hex(8)
    cfg = eh.ElectronLaunchConfig(
        app_url="http://127.0.0.1:47821",
        window_title="Dodaios",
        theme_background="#111111",
        session_token=sess_tok,
        broker_token=broker_tok,
        user_data_dir=tmp_path / "profile",
        allow_cdp=True,
        allowed_drag_dirs=(tmp_path / "dl",),
        data_dir=tmp_path,
    )
    host = eh.ElectronDesktopHost(cfg)
    env = host._build_env(cdp_port=49123)
    assert "ELECTRON_RUN_AS_NODE" not in env
    assert env["DODAIOS_APP_URL"] == "http://127.0.0.1:47821"
    assert env["DODAIOS_SESSION_TOKEN"] == sess_tok
    assert env["DODAIOS_BROKER_TOKEN"] == broker_tok
    assert env["DODAIOS_ALLOW_CDP"] == "1"
    assert env["DODAIOS_ELECTRON_CDP_PORT"] == "49123"
    assert env["DODAIOS_SHELL_CONTROL_TOKEN"] == host._control_token


def test_window_dispatch_routes_to_active_electron_host() -> None:
    calls: list[tuple[str, tuple]] = []

    class FakeElectron:
        is_running = True
        cdp_url = "http://127.0.0.1:44444"

        def set_fullscreen(self, enabled: bool) -> dict:
            calls.append(("fullscreen", (enabled,)))
            return {"ok": True, "fullscreen": enabled}

        def window_chrome_snapshot(self) -> dict:
            calls.append(("chrome", ()))
            return {"ok": True, "frameless": True, "shell": "electron", "controls": "right"}

        def window_command(self, action: str, view: str | None) -> dict:
            calls.append(("command", (action, view)))
            return {"ok": True}

        def set_window_zoom(self, factor: float, view: str | None) -> dict:
            calls.append(("zoom", (factor, view)))
            return {"ok": True, "zoom": factor}

        def close_detached_window(self, view: str) -> dict:
            calls.append(("close_detached", (view,)))
            return {"ok": True, "view": view}

        def ensure_browser_surface(self, surface_id: str, **kw: object) -> dict:
            calls.append(("ensure_surface", (surface_id, kw)))
            return {"ok": True, "surfaceId": surface_id}

        def shutdown(self) -> None:
            calls.append(("shutdown", ()))

    app = SimpleNamespace(_electron_host=FakeElectron(), _window=None, _detached_windows={})
    assert eh.electron_cdp_url(app) == "http://127.0.0.1:44444"
    assert eh.dispatch_window_fullscreen(app, True)["fullscreen"] is True
    assert eh.dispatch_window_chrome(app)["shell"] == "electron"
    assert eh.dispatch_window_command(app, "maximize", None)["ok"] is True
    assert eh.dispatch_window_zoom(app, 1.25, None)["zoom"] == 1.25
    assert eh.dispatch_close_detached_window(app, "appshot-editor")["ok"] is True
    assert eh.ensure_electron_browser_surface(app, "ide-browser", url="https://example.com")["ok"]
    eh.shutdown_electron_host(app)
    assert app._electron_host is None
    assert [name for name, _ in calls] == [
        "fullscreen",
        "chrome",
        "command",
        "zoom",
        "close_detached",
        "ensure_surface",
        "shutdown",
    ]


@pytest.mark.asyncio
async def test_make_electron_surface_cdp_resolver_returns_target_pair() -> None:
    class FakeElectron:
        is_running = True
        cdp_url = "http://127.0.0.1:45555"

        def browser_cdp_target(self, surface_id: str) -> dict:
            return {
                "ok": True,
                "surfaceId": surface_id,
                "cdpUrl": self.cdp_url,
                "cdpTargetId": "TARGET-ABC-123",
            }

    app = SimpleNamespace(_electron_host=FakeElectron())
    resolver = eh.make_electron_surface_cdp_resolver(app)
    assert await resolver("agent:jarvis") == ("http://127.0.0.1:45555", "TARGET-ABC-123")

    inactive = SimpleNamespace(_electron_host=None)
    assert await eh.make_electron_surface_cdp_resolver(inactive)("agent:jarvis") is None


def test_active_electron_host_resolves_prestarted_host_during_parallel_boot() -> None:
    class FakePrestarted:
        is_running = True

        def window_chrome_snapshot(self) -> dict:
            return {
                "ok": True,
                "frameless": True,
                "platform": "windows",
                "shell": "electron",
                "controls": "trailing",
                "maximized": False,
            }

    app = SimpleNamespace(
        _electron_host=None,
        _prestarted_electron_host=FakePrestarted(),
        _window=None,
    )
    assert eh.active_electron_host(app) is app._prestarted_electron_host
    chrome = eh.dispatch_window_chrome(app)
    assert chrome["frameless"] is True
    assert chrome["controls"] == "trailing"


def test_try_run_electron_shell_returns_none_when_pywebview_selected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui import electron_runtime

    auto_called: list[object] = []
    monkeypatch.setattr(electron_runtime, "resolve_desktop_shell", lambda _d=None: "pywebview")
    monkeypatch.setattr(
        electron_runtime,
        "maybe_auto_provision_electron",
        lambda d=None: auto_called.append(d) or False,
    )
    assert eh.try_run_electron_shell(SimpleNamespace()) is None
    assert len(auto_called) == 1


def test_schedule_restart_recognizes_electron_host(monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from dodaios.desktop_shell import relauncher
    from dodaios.ui import desktop_app as da

    spawned: list[list[str]] = []
    quit_called = threading.Event()
    monkeypatch.setattr(
        relauncher, "spawn_detached", lambda argv, **_kw: spawned.append(list(argv))
    )
    monkeypatch.setattr(
        relauncher,
        "run_restart_quit_sequence",
        lambda **_kw: quit_called.set(),
    )
    app = SimpleNamespace(
        _window=None,
        _electron_host=object(),
        _detached_windows={},
        _background=None,
        _destroy_all_windows=lambda: None,
    )
    ok, detail = da.DesktopApp._schedule_restart(
        app, drop_elevation=False, reason="electron_switch"
    )
    assert ok is True
    assert detail == "restart scheduled"
    assert len(spawned) == 1
    assert quit_called.wait(timeout=2.0)


def test_launch_env_forwards_os_desktop_identity(tmp_path: Path) -> None:
    cfg = eh.ElectronLaunchConfig(
        app_url="http://127.0.0.1:47821",
        window_title="Dodaios",
        theme_background="#111111",
        session_token=secrets.token_hex(4),
        broker_token=secrets.token_hex(4),
        data_dir=tmp_path,
        app_name="Dodaios",
        app_user_model_id="PersonalJarvis.PersonalJarvis",
        relaunch_command='"C:\\Python311\\pythonw.exe" -m dodaios.ui.web.launcher',
        relaunch_display_name="Dodaios",
        linux_wm_class="dodaios",
        linux_desktop_name="dodaios.desktop",
    )
    env = eh.ElectronDesktopHost(cfg)._build_env(cdp_port=0)
    assert env["DODAIOS_APP_NAME"] == "Dodaios"
    assert env["DODAIOS_APP_USER_MODEL_ID"] == "PersonalJarvis.PersonalJarvis"
    assert env["DODAIOS_RELAUNCH_COMMAND"] == (
        '"C:\\Python311\\pythonw.exe" -m dodaios.ui.web.launcher'
    )
    assert env["DODAIOS_RELAUNCH_DISPLAY_NAME"] == "Dodaios"
    assert env["DODAIOS_LINUX_WM_CLASS"] == "dodaios"
    assert env["DODAIOS_LINUX_DESKTOP_NAME"] == "dodaios.desktop"


def test_resolve_desktop_identity_fields_tracks_instance_and_os(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.core import branding, frozen

    fake_pythonw = tmp_path / "pythonw.exe"
    fake_pythonw.write_bytes(b"")
    monkeypatch.setattr(frozen, "is_frozen", lambda: False)
    monkeypatch.setattr(eh, "_resolve_windows_relaunch_target", lambda: fake_pythonw)

    monkeypatch.delenv("JARVIS_INSTANCE", raising=False)
    win_default = eh._resolve_desktop_identity_fields(platform_name="win32")
    assert win_default["app_name"] == branding.PRODUCT_NAME
    assert win_default["app_user_model_id"] == branding.WINDOWS_APP_USER_MODEL_ID
    assert win_default["relaunch_display_name"] == branding.LAUNCHER_ENTRY_NAME
    assert win_default["relaunch_command"] == (
        f'"{fake_pythonw}" -m dodaios.ui.web.launcher'
    )
    assert win_default["linux_wm_class"] == ""

    monkeypatch.setenv("JARVIS_INSTANCE", "dev")
    win_dev = eh._resolve_desktop_identity_fields(platform_name="win32")
    assert win_dev["app_name"] == f"{branding.PRODUCT_NAME} Dev"
    assert win_dev["app_user_model_id"] == f"{branding.WINDOWS_APP_USER_MODEL_ID}.Dev"
    assert win_dev["relaunch_display_name"] == f"{branding.LAUNCHER_ENTRY_NAME} Dev"
    assert win_dev["relaunch_command"] == (
        f'"{fake_pythonw}" -m dodaios.ui.web.launcher --instance dev'
    )

    linux_dev = eh._resolve_desktop_identity_fields(platform_name="linux")
    assert linux_dev["linux_wm_class"] == f"{branding.LINUX_WM_CLASS}-dev"
    assert linux_dev["linux_desktop_name"] == "dodaios-dev.desktop"
    assert linux_dev["app_user_model_id"] == ""

    mac_dev = eh._resolve_desktop_identity_fields(platform_name="darwin")
    assert mac_dev["app_name"] == f"{branding.PRODUCT_NAME} Dev"
    assert mac_dev["app_user_model_id"] == ""
    assert mac_dev["linux_wm_class"] == ""


def test_resolve_windows_relaunch_command_uses_frozen_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.core import frozen, instance

    fake_exe = tmp_path / "DodaiosApp.exe"
    fake_exe.write_bytes(b"")
    monkeypatch.setattr(frozen, "is_frozen", lambda: True)
    monkeypatch.setattr(eh.sys, "executable", str(fake_exe))

    cmd = eh._resolve_windows_relaunch_command(
        instance.InstanceIdentity("default"), platform_name="win32"
    )
    assert cmd == f'"{fake_exe}"'


def test_resolve_shell_icon_path_uses_ico_on_windows_and_png_elsewhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios import assets
    from dodaios.ui import icon_utils

    ico = tmp_path / "dodaios.ico"
    png = tmp_path / "dodaios.png"
    ico.write_bytes(b"ico")
    png.write_bytes(b"png")
    monkeypatch.setattr(icon_utils, "project_icon_path", lambda: ico)
    monkeypatch.setattr(assets, "bundled_app_icon_png", lambda: png)

    assert eh._resolve_shell_icon_path(platform_name="win32") == ico
    assert eh._resolve_shell_icon_path(platform_name="darwin") == png
    assert eh._resolve_shell_icon_path(platform_name="linux") == png



