"""Sizes the Tk bar for the monitor it is on (methods of ``JarvisBarOverlay``)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from dodaios.platform import monitors
from dodaios.ui.dodaiosbar import renderer

if TYPE_CHECKING:
    from dodaios.ui.dodaiosbar.overlay import JarvisBarOverlay

log = logging.getLogger("dodaios.ui.dodaiosbar")


def enter_monitor(bar: JarvisBarOverlay, work: tuple[int, int, int, int]) -> bool:
    """Make ``work`` the bar's monitor and size the bar for it.

    Monitors differ in pixel density, so one pixel size for all of them
    shows a thick bar on a coarse screen or a tiny one on a dense screen.
    Keeps the bar's bottom-centre; the caller applies the window geometry.
    Returns ``True`` when the window size changed."""
    if work == bar._cur_work:
        return False
    bar._cur_work = work
    old_w, old_h = renderer.WIN_W, renderer.WIN_H
    left, top, width, height = work
    screen_w, screen_h, raw_dpi = monitors.monitor_size_and_dpi_at(
        left + width // 2, top + height // 2
    ) or (width, height, None)
    bar._screen_scale = renderer.resolve_screen_scale(screen_w, screen_h, raw_dpi)
    renderer.apply_display_scale(bar._screen_scale, user_size=bar._user_size_scale)
    if (renderer.WIN_W, renderer.WIN_H) == (old_w, old_h):
        return False
    log.info(
        "jarvisbar scale %.3f (user size %.2f, raw dpi %s) for screen %sx%s",
        renderer.DISPLAY_SCALE,
        bar._user_size_scale,
        raw_dpi,
        screen_w,
        screen_h,
    )
    bar._x += round((old_w - renderer.WIN_W) / 2)
    bar._y += old_h - renderer.WIN_H
    if bar._canvas is not None:
        bar._canvas.config(width=renderer.WIN_W, height=renderer.WIN_H)
    return True


def redraw_now(bar: JarvisBarOverlay) -> None:
    """Draw a resized bar at once, so its old picture is never left standing."""
    timer = getattr(bar, "_frame_timer", None)
    if timer is not None and bar._root is not None:
        bar._root.after_cancel(timer)
    bar._invalidate_static_frame()
    bar._schedule_frame()
