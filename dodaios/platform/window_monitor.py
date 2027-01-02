"""Cross-monitor window target resolution and movement.

Foundation-layer helper (layer 0): stdlib + ``dodaios.platform`` only.
Delegates actual repositioning to :func:`dodaios.platform.window_state.move_window_to_primary`
so Win32 restore/SetWindowPos/re-maximize, X11 ``wmctrl``, and honest
macOS/Wayland/headless refusals all share one implementation.
"""

from __future__ import annotations

import logging
from typing import Any

from dodaios.platform import window_state
from dodaios.platform.monitors import resolve_primary_monitor
from dodaios.platform.window_state import WindowInfo

log = logging.getLogger(__name__)


def list_physical_monitors() -> list[dict[str, int]]:
    """Return physical monitors as mss-style geometry dicts, or ``[]``."""
    try:
        import mss  # noqa: PLC0415
    except Exception:  # broad-except: mss is optional on headless installs
        log.debug("window_monitor: mss unavailable", exc_info=True)
        return []
    try:
        with mss.mss() as sct:
            raw = list(sct.monitors or [])
    except Exception:  # broad-except: display enumeration may fail on headless hosts
        log.debug("window_monitor: monitor enumeration failed", exc_info=True)
        return []
    physical = raw[1:] if len(raw) >= 2 else raw
    out: list[dict[str, int]] = []
    for mon in physical:
        out.append({
            "left": int(mon.get("left", 0)),
            "top": int(mon.get("top", 0)),
            "width": int(mon.get("width", 0)),
            "height": int(mon.get("height", 0)),
        })
    return out


def _monitor_index_for_rect(
    ordered: list[dict[str, Any]],
    current_rect: tuple[int, int, int, int] | None,
) -> int:
    if not current_rect or not ordered:
        return 0
    x, y, w, h = current_rect
    cx = x + w / 2.0
    cy = y + h / 2.0
    for idx, mon in enumerate(ordered):
        ml = int(mon.get("left", 0))
        mt = int(mon.get("top", 0))
        mw = int(mon.get("width", 0))
        mh = int(mon.get("height", 0))
        if ml <= cx < ml + mw and mt <= cy < mt + mh:
            return idx
    return 0


def _resolve_directional(
    direction: str,
    ordered: list[dict[str, Any]],
    current_rect: tuple[int, int, int, int] | None,
) -> dict[str, Any] | None:
    if len(ordered) < 2:
        return None
    idx = _monitor_index_for_rect(ordered, current_rect)
    if direction == "next":
        return ordered[(idx + 1) % len(ordered)]
    if direction in ("previous", "prev"):
        return ordered[(idx - 1) % len(ordered)]
    if direction == "left":
        return ordered[idx - 1] if idx > 0 else None
    if direction == "right":
        return ordered[idx + 1] if idx + 1 < len(ordered) else None
    return None


def resolve_target_monitor(
    target: str | int,
    monitors: list[dict[str, Any]],
    *,
    current_rect: tuple[int, int, int, int] | None = None,
) -> dict[str, Any] | None:
    """Resolve *target* (``primary``, ``largest``, direction, index, or name)."""
    if not monitors:
        return None
    if isinstance(target, int):
        return monitors[target - 1] if 1 <= target <= len(monitors) else None
    spec = (target or "").strip().lower()
    if not spec or spec in ("primary", "main", "os-primary"):
        return resolve_primary_monitor([{}] + monitors)
    if spec == "largest":
        return resolve_primary_monitor([{}] + monitors, override="largest")
    if spec.isdigit():
        idx = int(spec)
        return monitors[idx - 1] if 1 <= idx <= len(monitors) else None
    if spec in ("next", "previous", "prev", "left", "right"):
        ordered = sorted(
            monitors,
            key=lambda m: (int(m.get("left", 0)), int(m.get("top", 0))),
        )
        return _resolve_directional(spec, ordered, current_rect)
    for mon in monitors:
        if spec in str(mon.get("name", "")).strip().lower():
            return mon
    return None


def move_window_to_monitor(
    win: WindowInfo,
    target: str | int,
    *,
    monitors: list[dict[str, Any]] | None = None,
) -> tuple[bool, str]:
    """Move *win* onto the resolved target monitor."""
    available = list_physical_monitors() if monitors is None else list(monitors)
    if not available:
        return False, "no physical monitors detected"
    current_rect: tuple[int, int, int, int] | None = None
    if isinstance(target, str) and target.strip().lower() in (
        "next", "previous", "prev", "left", "right",
    ):
        current_rect = window_state.window_rect(win)
    chosen = resolve_target_monitor(target, available, current_rect=current_rect)
    if chosen is None:
        return (
            False,
            f"target monitor {target!r} not found (available: {len(available)})",
        )
    return window_state.move_window_to_primary(win, chosen)


__all__ = [
    "list_physical_monitors",
    "resolve_target_monitor",
    "move_window_to_monitor",
]
