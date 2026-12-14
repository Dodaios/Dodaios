"""A fast-boot launch that finds the app "already running" must not quit silently.

Before this, ``_run_desktop_fast`` ended every such launch with exit 3 after a
focus attempt, window or not. With the background agent service holding the
admin port after the window closed, a click on the taskbar icon found no
window, and the process exited without showing anything. Only a live, answering
window may end the launch. Everything else goes to the classic path, which
owns the service handover and the stuck-instance recovery.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dodaios.ui import electron_host as eh
from dodaios.ui.web import launcher
from dodaios.ui.web.already_running import live_window_came_forward


def test_live_window_ends_the_launch() -> None:
    probed: list[int] = []
    assert live_window_came_forward(
        47821, focus=lambda: True, health=lambda port: probed.append(port) or True
    )
    assert probed == [47821]


def test_no_window_goes_to_recovery() -> None:
    def _no_probe(_port: int) -> bool:
        raise AssertionError("no window: nothing to probe")

    assert not live_window_came_forward(47821, focus=lambda: False, health=_no_probe)


def test_frozen_window_goes_to_recovery() -> None:
    assert not live_window_came_forward(47821, focus=lambda: True, health=lambda _port: False)


@pytest.fixture
def fast_launch(monkeypatch: pytest.MonkeyPatch):
    """``_run_desktop_fast`` with a backend whose port is already held."""
    monkeypatch.setattr(launcher, "_fast_uses_persistent_server", lambda: False)
    monkeypatch.setattr(launcher, "_ensure_windows_app_identity", lambda **_kw: None)
    monkeypatch.setattr(launcher, "_fast_admin_port", lambda: 47821)
    monkeypatch.setattr(launcher, "_fast_auth_token_env", lambda: "JARVIS_UI_TOKEN")
    monkeypatch.setattr(launcher, "_fast_vite_dev_url", lambda _dev: None)
    shut: list[bool] = []
    prestarted = SimpleNamespace(shutdown=lambda: shut.append(True))
    monkeypatch.setattr(eh, "prestart_electron_after_bootstrap", lambda *_a, **_kw: prestarted)

    def _port_held(
        _args, _port, _token, holder, app_ready, bootstrap_bound=None, _broker_token=None
    ) -> None:
        # The background service owns the port: the bootstrap never binds.
        holder["already_running"] = True
        app_ready.set()

    monkeypatch.setattr(launcher, "_desktop_backend_main", _port_held)
    return SimpleNamespace(args=SimpleNamespace(dev=False, port=47821, no_lock=False), shut=shut)


def test_windowless_holder_falls_back_to_classic_recovery(
    fast_launch, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.ui import desktop_app as da

    monkeypatch.setattr(da, "focus_existing_instance_robust", lambda: False)
    monkeypatch.setattr(launcher, "_health_answers", lambda _port: True)

    assert launcher._run_desktop_fast(fast_launch.args) is None
    assert fast_launch.shut == [True]


def test_answering_window_still_exits_three(fast_launch, monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.ui import desktop_app as da

    monkeypatch.setattr(da, "focus_existing_instance_robust", lambda: True)
    monkeypatch.setattr(launcher, "_health_answers", lambda _port: True)

    assert launcher._run_desktop_fast(fast_launch.args) == 3
    assert fast_launch.shut == [True]


def test_focus_that_raises_falls_back_to_classic_recovery(
    fast_launch, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.ui import desktop_app as da

    def _boom() -> bool:
        raise OSError("focus failed")

    monkeypatch.setattr(da, "focus_existing_instance_robust", _boom)

    assert launcher._run_desktop_fast(fast_launch.args) is None
    assert fast_launch.shut == [True]
