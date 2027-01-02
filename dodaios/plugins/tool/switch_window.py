"""switch_window tool: brings a window to the foreground by title substring.

The window enumeration / focus logic now lives in
``dodaios.platform.window_state`` (so ``open_app`` and the Computer-Use loop can
reuse it). This tool delegates to the per-OS focus helpers there and keeps its
exact user-facing readback strings (AD-7: the Windows path is unchanged).

Risk tier: ``monitor`` — window switches are reversible, but the focus
change can trigger unwanted actions if the user is currently typing.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.platform import detect_platform
from dodaios.platform.probes import display_present, is_wayland
from dodaios.platform.window_state import (
    _find_and_focus_linux,
    _find_and_focus_macos,
    _find_and_focus_windows,
)

log = logging.getLogger(__name__)


class SwitchWindowTool:
    name: str = "switch_window"
    risk_tier: str = "monitor"
    description: str = (
        "Switches to a top-level window whose title contains the given "
        "substring. Case-insensitive. Restores minimized windows."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "title_contains": {
                "type": "string",
                "description": "Substring that must appear in the window title",
            },
            "move_to_monitor": {
                "type": "string",
                "description": (
                    "Optional target monitor after focusing ('primary', 'largest', "
                    "'next', 'previous', 'left', 'right', or 1-based index like '2')"
                ),
            },
        },
        "required": ["title_contains"],
    }

    async def _maybe_move_focused_window(self, title: str, move_to_monitor: str) -> str:
        target = move_to_monitor.strip()
        if not target:
            return ""
        from dodaios.platform import window_state  # noqa: PLC0415
        from dodaios.platform.window_monitor import move_window_to_monitor  # noqa: PLC0415

        def _locate_and_move() -> tuple[bool, str]:
            win = window_state.foreground_window()
            if win is None or title.lower() not in (win.title or "").lower():
                needle = title.lower()
                win = next(
                    (
                        item
                        for item in window_state.list_windows()
                        if needle in (item.title or "").lower()
                    ),
                    win,
                )
            if win is None:
                return False, "could not identify the focused window to move"
            return move_window_to_monitor(win, target)

        try:
            moved, move_msg = await asyncio.to_thread(_locate_and_move)
        except Exception as exc:  # broad-except: focus already succeeded; report move failure
            log.warning("switch_window: move_to_monitor failed", exc_info=True)
            return f" (monitor move failed: {exc})"
        return f" ({move_msg})" if moved else f" (monitor move skipped: {move_msg})"

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        title = args.get("title_contains")
        if not isinstance(title, str) or not title.strip():
            return ToolResult(
                success=False, output=None,
                error="title_contains missing or empty",
            )
        move_to_monitor = str(args.get("move_to_monitor") or "").strip()

        plat = detect_platform()
        if plat != "win32":
            result = await self._execute_non_windows(plat, title)
            if result.success and move_to_monitor:
                suffix = await self._maybe_move_focused_window(title, move_to_monitor)
                return ToolResult(success=True, output=f"{result.output}{suffix}")
            return result

        # --- Windows path (unchanged, AD-7) ---
        try:
            found, msg = await asyncio.to_thread(_find_and_focus_windows, title)
        except Exception as exc:  # broad-except: failed; carrying on with the fallback
            log.warning("execute: failed; carrying on with the fallback", exc_info=True)
            return ToolResult(
                success=False, output=None,
                error=f"Window enumeration failed: {exc}",
            )

        if found:
            suffix = await self._maybe_move_focused_window(title, move_to_monitor)
            return ToolResult(success=True, output=f"Focused window: {msg}{suffix}")
        return ToolResult(success=False, output=None, error=msg)

    async def _execute_non_windows(self, plat: str, title: str) -> ToolResult:
        """macOS/Linux window switching behind the platform seam (H2). New
        siblings to the Windows path; all user-facing strings are English.
        Wayland and headless sessions degrade to a clear message instead of a
        hard failure (AD-13).
        """
        if plat == "darwin":
            focus_fn = _find_and_focus_macos
        elif plat == "linux":
            if is_wayland():
                return ToolResult(
                    success=False, output=None,
                    error=(
                        "Window switching is unavailable on Wayland by OS design — "
                        "switch with the dock/overview or the app's own controls."
                    ),
                )
            if not display_present():
                return ToolResult(
                    success=False, output=None,
                    error=(
                        "Window switching needs a graphical display; this looks "
                        "like a headless session."
                    ),
                )
            focus_fn = _find_and_focus_linux
        else:
            return ToolResult(
                success=False, output=None,
                error=f"Window switching is not supported on this platform ({plat}).",
            )

        try:
            found, msg = await asyncio.to_thread(focus_fn, title)
        except Exception as exc:  # broad-except: failed; carrying on with the fallback
            log.warning(
                "_execute_non_windows: failed; carrying on with the fallback",
                exc_info=True,
            )
            return ToolResult(success=False, output=None, error=f"Window switch failed: {exc}")

        if found:
            return ToolResult(success=True, output=f"Focused window: {msg}")
        return ToolResult(success=False, output=None, error=msg)
