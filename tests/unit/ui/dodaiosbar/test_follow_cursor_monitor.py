"""Follow-the-active-monitor behaviour for the Jarvis Bar surfaces.

Covers the two surfaces' migration math (Tk on Windows/Linux, Qt on macOS) with
bare objects — no real window — plus the cross-platform monitor probe used by
the Tk path. The pure relative-placement helpers themselves are in
``test_interaction.py``; here we verify the surfaces call them correctly and
only migrate when the cursor's monitor actually changes.
"""
from __future__ import annotations

import pytest

from dodaios.platform import monitors
from dodaios.ui.dodaiosbar import interaction, renderer
from dodaios.ui.dodaiosbar.overlay import JarvisBarOverlay


@pytest.fixture(autouse=True)
def _isolated_scale(monkeypatch):
    """No real monitor is read, and the module-wide bar size is put back."""
    monkeypatch.setattr(monitors, "monitor_size_and_dpi_at", lambda x, y: None)
    renderer.apply_display_scale(renderer.BASE_DISPLAY_SCALE, user_size=1.0)
    yield
    renderer.apply_display_scale(1.0, user_size=1.0)


# --------------------------------------------------------------------------- #
# Tk surface (Windows / Linux)                                                #
# --------------------------------------------------------------------------- #
def _bare_tk_bar(follow: bool = True) -> JarvisBarOverlay:
    bar = JarvisBarOverlay.__new__(JarvisBarOverlay)
    bar._root = None
    bar._drag = None
    bar._follow_cursor = follow
    bar._startup_gated = False
    bar._x, bar._y = 0, 0
    bar._rel_pos = None
    bar._cur_work = None
    bar._canvas = None
    bar._user_size_scale = 1.0
    return bar


def test_tk_migrates_to_the_cursor_monitor_keeping_the_relative_spot(monkeypatch):
    bar = _bare_tk_bar()
    primary = (0, 0, 1920, 1080)
    secondary = (1920, 0, 2560, 1440)  # a bigger monitor to the right
    # The bar sits bottom-centre on the primary monitor.
    bx = (1920 - renderer.WIN_W) // 2
    by = 1080 - renderer.WIN_H
    bar._x, bar._y = bx, by
    bar._cur_work = primary
    bar._rel_pos = interaction.relative_within(
        bx, by, work=primary, bar_w=renderer.WIN_W, bar_h=renderer.WIN_H
    )
    # Cursor is now on the secondary monitor.
    monkeypatch.setattr(bar, "_cursor_global", lambda: (2020, 200))
    monkeypatch.setattr(bar, "_work_area_for_point", lambda x, y: secondary)

    assert bar._project_onto_cursor_monitor() is True
    # Reprojected to bottom-centre of the SECONDARY monitor (same relative spot),
    # even though it is a different size — the whole point of the feature.
    assert bar._cur_work == secondary
    assert bar._x == 1920 + (2560 - renderer.WIN_W) // 2
    assert bar._y == 1440 - renderer.WIN_H


# A 27-inch WQHD primary with a 28-inch 4K screen to its left, taskbar excluded.
_WQHD = (0, 0, 2560, 1392)
_UHD = (-3840, 0, 3840, 2088)


def _two_densities(monkeypatch, bar: JarvisBarOverlay) -> None:
    monkeypatch.setattr(
        monitors,
        "monitor_size_and_dpi_at",
        lambda x, y: (3840, 2160, 154.0) if x < 0 else (2560, 1440, 110.0),
    )
    monkeypatch.setattr(bar, "_work_area_for_point", lambda x, y: _UHD if x < 0 else _WQHD)


def test_tk_keeps_its_physical_size_on_a_monitor_of_another_density(monkeypatch):
    bar = _bare_tk_bar()
    _two_densities(monkeypatch, bar)
    bar._enter_monitor(_WQHD)
    bar._rel_pos = (0.5, 1.0)
    inches_on_wqhd = renderer.WIN_W / 110.0

    monkeypatch.setattr(bar, "_cursor_global", lambda: (-500, 500))
    assert bar._project_onto_cursor_monitor() is True
    assert renderer.WIN_W / 154.0 == pytest.approx(inches_on_wqhd, rel=0.02)
    # Still bottom-centre, measured with the new size.
    assert bar._x == pytest.approx(-1920 - renderer.WIN_W / 2, abs=1)
    assert bar._y == 2088 - renderer.WIN_H

    monkeypatch.setattr(bar, "_cursor_global", lambda: (500, 500))
    assert bar._project_onto_cursor_monitor() is True
    assert renderer.WIN_W / 110.0 == pytest.approx(inches_on_wqhd)


def test_tk_drag_onto_another_monitor_resizes_around_the_bottom_centre(monkeypatch):
    bar = _bare_tk_bar(follow=False)
    _two_densities(monkeypatch, bar)
    bar._enter_monitor(_WQHD)
    applied: list[str] = []
    saved: list[tuple] = []
    redraws: list[int] = []

    class _Root:
        def geometry(self, spec: str) -> None:
            applied.append(spec)

    bar._root = _Root()
    bar._drop_active = False
    bar._drop_quiet_until = 0.0
    bar._save_position = lambda *a: saved.append(a)
    monkeypatch.setattr(bar, "_redraw_now", lambda: redraws.append(1))
    old_w, old_h = renderer.WIN_W, renderer.WIN_H
    bar._x, bar._y = -2000, 900
    centre, bottom = bar._x + old_w / 2, bar._y + old_h
    bar._drag = {"moved": True}

    bar._on_release(None)

    assert renderer.WIN_W > old_w
    assert bar._x + renderer.WIN_W / 2 == pytest.approx(centre, abs=1)
    assert bar._y + renderer.WIN_H == bottom
    assert applied == [f"{renderer.WIN_W}x{renderer.WIN_H}+{bar._x}+{bar._y}"]
    assert redraws == [1]
    assert saved


def test_tk_poll_redraws_a_resized_bar_at_once(monkeypatch):
    bar = _bare_tk_bar()
    _two_densities(monkeypatch, bar)
    bar._enter_monitor(_WQHD)
    bar._rel_pos = (0.5, 1.0)
    calls: list[str] = []

    class _Root:
        def winfo_ismapped(self) -> bool:
            return True

        def geometry(self, spec: str) -> None:
            calls.append(spec)

        def after_cancel(self, timer: str) -> None:
            calls.append(f"cancel {timer}")

        def after(self, _ms: int, _fn) -> str:
            return "poll"

    bar._root = _Root()
    bar._running = True
    bar._frame_timer = "idle-frame"
    monkeypatch.setattr(bar, "_schedule_frame", lambda: calls.append("frame"))
    monkeypatch.setattr(bar, "_cursor_global", lambda: (-500, 500))

    bar._schedule_cursor_monitor_guard()

    geometry = f"{renderer.WIN_W}x{renderer.WIN_H}+{bar._x}+{bar._y}"
    assert calls == [geometry, "cancel idle-frame", "frame"]


def test_tk_does_not_migrate_while_cursor_stays_on_the_same_monitor(monkeypatch):
    bar = _bare_tk_bar()
    primary = (0, 0, 1920, 1080)
    bar._x, bar._y = 810, 1000
    bar._cur_work = primary
    bar._rel_pos = (0.5, 1.0)
    monkeypatch.setattr(bar, "_cursor_global", lambda: (500, 500))
    monkeypatch.setattr(bar, "_work_area_for_point", lambda x, y: primary)
    assert bar._project_onto_cursor_monitor() is False
    assert (bar._x, bar._y) == (810, 1000)  # untouched


def test_tk_follow_disabled_never_migrates(monkeypatch):
    bar = _bare_tk_bar(follow=False)
    bar._x, bar._y = 810, 1000
    bar._cur_work = (0, 0, 1920, 1080)
    bar._rel_pos = (0.5, 1.0)
    # Even with the cursor on another monitor, a disabled bar stays put.
    monkeypatch.setattr(bar, "_cursor_global", lambda: (2020, 500))
    monkeypatch.setattr(bar, "_work_area_for_point", lambda x, y: (1920, 0, 2560, 1440))
    assert bar._project_onto_cursor_monitor() is False
    assert (bar._x, bar._y) == (810, 1000)


def test_tk_no_migration_during_a_drag(monkeypatch):
    bar = _bare_tk_bar()
    bar._drag = {"moved": True}  # a drag in progress
    bar._cur_work = (0, 0, 1920, 1080)
    bar._rel_pos = (0.5, 1.0)
    monkeypatch.setattr(bar, "_cursor_global", lambda: (2020, 500))
    monkeypatch.setattr(bar, "_work_area_for_point", lambda x, y: (1920, 0, 2560, 1440))
    assert bar._project_onto_cursor_monitor() is False


# --------------------------------------------------------------------------- #
# Qt surface (macOS)                                                          #
# --------------------------------------------------------------------------- #
class _FakeRect:
    """A minimal QRect-compatible double for _geometry_bounds()."""

    def __init__(self, x: int, y: int, w: int, h: int) -> None:
        self._v = (x, y, w, h)

    def x(self) -> int:
        return self._v[0]

    def y(self) -> int:
        return self._v[1]

    def width(self) -> int:
        return self._v[2]

    def height(self) -> int:
        return self._v[3]


def test_qt_migrates_to_the_cursor_monitor(monkeypatch):
    from dodaios.ui.dodaiosbar.qt_overlay import QtJarvisBarOverlay

    bar = QtJarvisBarOverlay.__new__(QtJarvisBarOverlay)
    bar._window = object()
    bar._follow_cursor = True
    bar._drag = None
    primary = (0, 0, 1920, 1080)
    secondary = (1920, 0, 2560, 1440)
    px = (1920 - renderer.WIN_W) // 2
    py = 1080 - renderer.WIN_H
    bar._preferred_position = (px, py)
    bar._x, bar._y = px, py
    bar._cur_work = primary
    bar._rel_pos = interaction.relative_within(
        px, py, work=primary, bar_w=renderer.WIN_W, bar_h=renderer.WIN_H
    )
    monkeypatch.setattr(
        bar, "_cursor_screen_geometry_ui", lambda **k: _FakeRect(*secondary)
    )
    reconciled: dict[str, object] = {}

    def _reconcile() -> bool:
        reconciled["pref"] = bar._preferred_position
        return True

    monkeypatch.setattr(bar, "_reconcile_dynamic_position_ui", _reconcile)

    assert bar._project_onto_cursor_monitor_ui() is True
    assert bar._cur_work == secondary
    assert bar._preferred_position == (
        1920 + (2560 - renderer.WIN_W) // 2,
        1440 - renderer.WIN_H,
    )
    assert reconciled["pref"] == bar._preferred_position  # reconcile ran


def test_qt_no_migration_when_monitor_unchanged(monkeypatch):
    from dodaios.ui.dodaiosbar.qt_overlay import QtJarvisBarOverlay

    bar = QtJarvisBarOverlay.__new__(QtJarvisBarOverlay)
    bar._window = object()
    bar._follow_cursor = True
    bar._drag = None
    primary = (0, 0, 1920, 1080)
    bar._preferred_position = (810, 1000)
    bar._x, bar._y = 810, 1000
    bar._cur_work = primary
    bar._rel_pos = (0.5, 1.0)
    monkeypatch.setattr(
        bar, "_cursor_screen_geometry_ui", lambda **k: _FakeRect(*primary)
    )
    assert bar._project_onto_cursor_monitor_ui() is False


# --------------------------------------------------------------------------- #
# Cross-platform monitor probe (Tk path)                                      #
# --------------------------------------------------------------------------- #
def test_work_area_at_returns_none_under_wayland(monkeypatch):
    import dodaios.platform.monitors as monitors
    import dodaios.platform.probes as probes

    monkeypatch.setattr(monitors.sys, "platform", "linux")
    monkeypatch.setattr(probes, "is_wayland", lambda: True)
    assert monitors.work_area_at(10, 10) is None


def test_x11_work_area_at_picks_the_monitor_under_the_point(monkeypatch):
    import dodaios.platform.monitors as monitors

    xrandr_out = (
        "Screen 0: minimum 320 x 200, current 5760 x 2160\n"
        "DP-1 connected primary 1920x1080+0+0 (normal) 520mm x 290mm\n"
        "HDMI-1 connected 3840x2160+1920+0 (normal) 600mm x 340mm\n"
        "DP-2 disconnected (normal left inverted right x axis y axis)\n"
    )

    class _Proc:
        returncode = 0
        stdout = xrandr_out

    monkeypatch.setattr(monitors.shutil, "which", lambda name: "/usr/bin/xrandr")
    monkeypatch.setattr(monitors.subprocess, "run", lambda *a, **k: _Proc())

    assert monitors._x11_work_area_at(2000, 100) == (1920, 0, 3840, 2160)
    assert monitors._x11_work_area_at(100, 100) == (0, 0, 1920, 1080)


def test_x11_work_area_at_none_when_xrandr_missing(monkeypatch):
    import dodaios.platform.monitors as monitors

    monkeypatch.setattr(monitors.shutil, "which", lambda name: None)
    assert monitors._x11_work_area_at(0, 0) is None
