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


