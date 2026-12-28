"""Unit tests for cross-monitor window movement (13.2d)."""

from __future__ import annotations

import uuid

import pytest

from dodaios.core.protocols import ExecutionContext
from dodaios.platform import window_monitor as wm
from dodaios.platform.window_state import WindowInfo
from dodaios.plugins.tool import switch_window as sw

_MONITORS = [
    {"left": 0, "top": 0, "width": 1920, "height": 1080, "is_primary": True, "name": "Main"},
    {"left": 1920, "top": 0, "width": 2560, "height": 1440, "name": "Side"},
]


def test_resolve_target_monitor_variants() -> None:
    assert wm.resolve_target_monitor("primary", _MONITORS) == _MONITORS[0]
    assert wm.resolve_target_monitor("largest", _MONITORS) == _MONITORS[1]
    assert wm.resolve_target_monitor("2", _MONITORS) == _MONITORS[1]
    assert wm.resolve_target_monitor(1, _MONITORS) == _MONITORS[0]
    assert wm.resolve_target_monitor("side", _MONITORS) == _MONITORS[1]
    assert wm.resolve_target_monitor("next", _MONITORS, current_rect=(100, 100, 800, 600)) == (
        _MONITORS[1]
    )
    assert wm.resolve_target_monitor("previous", _MONITORS, current_rect=(100, 100, 800, 600)) == (
        _MONITORS[1]
    )
    assert wm.resolve_target_monitor("left", _MONITORS, current_rect=(100, 100, 800, 600)) is None
    assert wm.resolve_target_monitor("right", _MONITORS, current_rect=(100, 100, 800, 600)) == (
        _MONITORS[1]
    )
    assert wm.resolve_target_monitor("unknown", _MONITORS) is None


def test_move_window_to_monitor_delegates_and_handles_empty(monkeypatch) -> None:
    win = WindowInfo(title="Editor", handle=7)
    assert wm.move_window_to_monitor(win, "2", monitors=[]) == (
        False,
        "no physical monitors detected",
    )
    called: list[tuple[WindowInfo, dict]] = []
    monkeypatch.setattr(
        wm.window_state,
        "move_window_to_primary",
        lambda w, mon: called.append((w, mon)) or (True, "moved to monitor"),
    )
    ok, msg = wm.move_window_to_monitor(win, "2", monitors=_MONITORS)
    assert (ok, msg) == (True, "moved to monitor")
    assert called == [(win, _MONITORS[1])]


@pytest.mark.asyncio
async def test_switch_window_move_to_monitor_success_and_refusal(monkeypatch) -> None:
    monkeypatch.setattr(sw, "detect_platform", lambda: "win32")
    monkeypatch.setattr(sw, "_find_and_focus_windows", lambda _t: (True, "Editor"))
    monkeypatch.setattr(
        "dodaios.platform.window_state.foreground_window",
        lambda: WindowInfo(title="Editor", handle=7),
    )
    monkeypatch.setattr(
        "dodaios.platform.window_monitor.move_window_to_monitor",
        lambda _w, target: (True, f"moved to {target}"),
    )
    tool = sw.SwitchWindowTool()
    ctx = ExecutionContext(
        trace_id=uuid.uuid4(),
        user_utterance="switch to editor on monitor 2",
        config={},
        memory_read=None,
    )
    res = await tool.execute({"title_contains": "Editor", "move_to_monitor": "2"}, ctx)
    assert res.success is True
    assert "Focused window: Editor" in (res.output or "")
    assert "moved to 2" in (res.output or "")

    monkeypatch.setattr(
        "dodaios.platform.window_monitor.move_window_to_monitor",
        lambda _w, _target: (False, "not supported"),
    )
    res2 = await tool.execute({"title_contains": "Editor", "move_to_monitor": "2"}, ctx)
    assert res2.success is True
    assert "monitor move skipped: not supported" in (res2.output or "")
