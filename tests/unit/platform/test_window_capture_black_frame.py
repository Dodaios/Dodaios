"""Unit tests for Windows black-frame HWND capture recovery (13.2b)."""

from __future__ import annotations

import types
from contextlib import nullcontext

from PIL import Image

from dodaios.core import win32_dpi
from dodaios.cu import capture as cu_capture
from dodaios.cu.geometry import MonitorInfo
from dodaios.platform import window_capture as wc


def test_is_black_frame_rgb_distinguishes_black_from_dark_ui() -> None:
    black = bytes([0, 0, 0]) * 400
    near_black = bytes([1, 1, 1]) * 400
    dark_ui = bytes([18, 18, 22]) * 400
    colored = bytes([200, 10, 20]) * 400
    assert wc._is_black_frame_rgb(b"") is False
    assert wc._is_black_frame_rgb(black) is True
    assert wc._is_black_frame_rgb(near_black) is True
    assert wc._is_black_frame_rgb(dark_ui) is False
    assert wc._is_black_frame_rgb(colored) is False


def test_grab_window_windows_rejects_all_black_frame(monkeypatch) -> None:
    black_img = Image.new("RGB", (100, 80), color=(0, 0, 0))
    monkeypatch.setattr(wc, "os", types.SimpleNamespace(name="nt"))
    monkeypatch.setattr(win32_dpi, "per_monitor_dpi_context", nullcontext)
    monkeypatch.setattr("PIL.ImageGrab.grab", lambda *, window: black_img.copy())

    result = wc._grab_window_windows(
        0x1234,
        {"left": 0, "top": 0, "width": 100, "height": 80},
    )
    assert result is None


def test_grabber_for_falls_back_to_rect_grab_after_black_hwnd_frame(monkeypatch) -> None:
    target = MonitorInfo(
        left=0,
        top=0,
        width=100,
        height=80,
        is_primary=True,
        window_handle=0x1234,
    )
    black_img = Image.new("RGB", (100, 80), color=(0, 0, 0))
    real_rgb = bytes([30, 120, 200]) * (100 * 80)
    rect_calls: list[dict[str, int]] = []

    monkeypatch.setattr(wc, "detect_platform", lambda: "win32")
    monkeypatch.setattr(wc, "os", types.SimpleNamespace(name="nt"))
    monkeypatch.setattr(win32_dpi, "per_monitor_dpi_context", nullcontext)
    monkeypatch.setattr("PIL.ImageGrab.grab", lambda *, window: black_img.copy())

    def _rect_grab(bbox: dict[str, int]) -> tuple[tuple[int, int], bytes]:
        rect_calls.append(bbox)
        return ((100, 80), real_rgb)

    grab = cu_capture.grabber_for(target, _rect_grab=_rect_grab)
    size, pixels = grab(target.bbox)
    assert size == (100, 80)
    assert pixels == real_rgb
    assert len(rect_calls) == 1
