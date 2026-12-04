"""macOS / Linux-X11 input backend — pynput preferred, Quartz / xdotool fallback.

Why pynput first: it drives Quartz (macOS) and XTest/Xlib (Linux) directly,
positions in the SAME units the OS reports (logical points on macOS — which
matches the mss capture rects the CoordinateMapper is built from — and X11
root pixels on Linux), and does NOT clamp coordinates to the primary screen.
When pynput is unavailable, macOS falls back to direct Quartz CGEvent calls
and Linux/X11 falls back to ``xdotool`` (full multi-monitor and Unicode
support without any GPL dependency).

Wayland is refused upstream in ``get_actuator`` (synthetic input is blocked
there); this module only ever runs on X11 or macOS.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import time
from typing import Any

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.cu.actuate.base import (
    LANDING_TOLERANCE,
    ActuationUnavailable,
    Actuator,
)

logger = logging.getLogger(__name__)

_NO_BACKEND_MSG = (
    "No input backend available on this host: install pynput "
    "(pip install 'dodaios[desktop-linux]') or the 'xdotool' system package "
    "on Linux, or Quartz/pynput on macOS."
)


# The numpad, which pynput's ``Key`` enum does not model at all — it has no
# member for a keypad digit or operator on any platform. They are addressed by
# raw virtual key instead, which pynput passes straight to the OS
# (``CGEventCreateKeyboardEvent`` on macOS, an XTest keysym on X11).
#
# Why this exists: ``base._NAMED_KEYS`` — the ONE vocabulary the tool boundary
# validates against — accepts ``numpad0``-``numpad9`` plus the five operators,
# and the Windows backend maps every one of them (``windows.py`` VK 0x60-0x6F).
# Without this table the identical Computer-Use action that works on Windows
# died on macOS and Linux with ``ValueError: Unknown key: 'numpad5'``.
#
# macOS: Carbon ``kVK_ANSI_Keypad*`` codes. Linux/X11: the ``XK_KP_*`` keysyms.
_MACOS_NUMPAD_VK: dict[str, int] = {
    "numpad0": 0x52, "numpad1": 0x53, "numpad2": 0x54, "numpad3": 0x55,
    "numpad4": 0x56, "numpad5": 0x57, "numpad6": 0x58, "numpad7": 0x59,
    "numpad8": 0x5B, "numpad9": 0x5C,
    "multiply": 0x43, "add": 0x45, "subtract": 0x4E,
    "decimal": 0x41, "divide": 0x4B,
}

# Carbon kVK_* codes used by the Quartz keyboard fallback on macOS.
_MACOS_KEY_VK: dict[str, int] = {
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04, "g": 0x05,
    "z": 0x06, "x": 0x07, "c": 0x08, "v": 0x09, "b": 0x0B, "q": 0x0C,
    "w": 0x0D, "e": 0x0E, "r": 0x0F, "y": 0x10, "t": 0x11, "1": 0x12,
    "2": 0x13, "3": 0x14, "4": 0x15, "6": 0x16, "5": 0x17, "=": 0x18,
    "9": 0x19, "7": 0x1A, "-": 0x1B, "8": 0x1C, "0": 0x1D, "]": 0x1E,
    "o": 0x1F, "u": 0x20, "[": 0x21, "i": 0x22, "p": 0x23, "l": 0x25,
    "j": 0x26, "'": 0x27, "k": 0x28, ";": 0x29, "\\": 0x2A, ",": 0x2B,
    "/": 0x2C, "n": 0x2D, "m": 0x2E, ".": 0x2F, "`": 0x32,
    "enter": 0x24, "return": 0x24, "tab": 0x30, "space": 0x31, "spacebar": 0x31,
    "backspace": 0x33, "back": 0x33, "esc": 0x35, "escape": 0x35,
    "cmd": 0x37, "command": 0x37, "meta": 0x37, "super": 0x37,
    "win": 0x37, "windows": 0x37, "lwin": 0x37,
    "shift": 0x38, "capslock": 0x39,
    "alt": 0x3A, "option": 0x3A, "menu": 0x3A,
    "ctrl": 0x3B, "control": 0x3B,
    "delete": 0x75, "del": 0x75, "home": 0x73, "end": 0x77,
    "pageup": 0x74, "pgup": 0x74, "pagedown": 0x79, "pgdn": 0x79,
    "left": 0x7B, "right": 0x7C, "down": 0x7D, "up": 0x7E,
    "f1": 0x7A, "f2": 0x78, "f3": 0x63, "f4": 0x76, "f5": 0x60, "f6": 0x61,
    "f7": 0x62, "f8": 0x64, "f9": 0x65, "f10": 0x6D, "f11": 0x67, "f12": 0x6F,
    **_MACOS_NUMPAD_VK,
}

_X11_NUMPAD_KEYSYM: dict[str, int] = {
    "numpad0": 0xFFB0, "numpad1": 0xFFB1, "numpad2": 0xFFB2, "numpad3": 0xFFB3,
    "numpad4": 0xFFB4, "numpad5": 0xFFB5, "numpad6": 0xFFB6, "numpad7": 0xFFB7,
    "numpad8": 0xFFB8, "numpad9": 0xFFB9,
    "multiply": 0xFFAA, "add": 0xFFAB, "subtract": 0xFFAD,
    "decimal": 0xFFAE, "divide": 0xFFAF,
}

_XDOTOOL_KEY_MAP: dict[str, str] = {
    "ctrl": "Control_L", "control": "Control_L",
    "shift": "Shift_L",
    "alt": "Alt_L", "option": "Alt_L", "menu": "Alt_L",
    "win": "Super_L", "windows": "Super_L", "lwin": "Super_L",
    "cmd": "Super_L", "command": "Super_L", "meta": "Super_L", "super": "Super_L",
    "esc": "Escape", "escape": "Escape",
    "enter": "Return", "return": "Return",
    "tab": "Tab",
    "space": "space", "spacebar": "space",
    "backspace": "BackSpace", "back": "BackSpace",
    "delete": "Delete", "del": "Delete",
    "insert": "Insert", "ins": "Insert",
    "home": "Home", "end": "End",
    "pageup": "Prior", "pgup": "Prior",
    "pagedown": "Next", "pgdn": "Next",
    "left": "Left", "up": "Up", "right": "Right", "down": "Down",
    "capslock": "Caps_Lock",
    **{f"f{i}": f"F{i}" for i in range(1, 13)},
    **{f"numpad{i}": f"KP_{i}" for i in range(10)},
    "multiply": "KP_Multiply",
    "add": "KP_Add",
    "subtract": "KP_Subtract",
    "decimal": "KP_Decimal",
    "divide": "KP_Divide",
}

_XDOTOOL_BUTTON: dict[str, str] = {"left": "1", "middle": "2", "right": "3"}
_XDOTOOL_SCROLL_BUTTON: dict[str, str] = {"up": "4", "down": "5", "left": "6", "right": "7"}


def _pynput_key_table(keyboard: Any) -> dict[str, Any]:
    """Map the CU key vocabulary onto pynput ``Key`` members.

    Built dynamically because some members are platform-dependent
    (``Key.insert`` is absent on macOS) — a missing member simply drops out
    of the table and surfaces as a clean "Unknown key" error.
    """
    key = keyboard.Key
    names = {
        "ctrl": "ctrl", "control": "ctrl",
        "shift": "shift",
        "alt": "alt", "option": "alt", "menu": "alt",
        # "win" is the Super/Command key off-Windows.
        "win": "cmd", "windows": "cmd", "lwin": "cmd", "cmd": "cmd",
        "command": "cmd", "meta": "cmd", "super": "cmd",
        "esc": "esc", "escape": "esc",
        "enter": "enter", "return": "enter",
        "tab": "tab",
        "space": "space", "spacebar": "space",
        "backspace": "backspace", "back": "backspace",
        "delete": "delete", "del": "delete",
        "insert": "insert", "ins": "insert",
        "home": "home", "end": "end",
        "pageup": "page_up", "pgup": "page_up",
        "pagedown": "page_down", "pgdn": "page_down",
        "left": "left", "up": "up", "right": "right", "down": "down",
        "capslock": "caps_lock",
        **{f"f{i}": f"f{i}" for i in range(1, 13)},
    }
    table: dict[str, Any] = {}
    for alias, member in names.items():
        target = getattr(key, member, None)
        if target is not None:
            table[alias] = target

    # The numpad, by raw virtual key (see the tables above). Guarded on
    # ``from_vk`` rather than assumed: an old pynput without it must drop the
    # numpad from the table and produce the clean "Unknown key" error, never an
    # AttributeError from inside an actuation.
    from_vk = getattr(getattr(keyboard, "KeyCode", None), "from_vk", None)
    if callable(from_vk):
        numpad = _MACOS_NUMPAD_VK if sys.platform == "darwin" else _X11_NUMPAD_KEYSYM
        for alias, vk in numpad.items():
            try:
                table[alias] = from_vk(vk)
            except Exception:  # noqa: BLE001 — one unsupported key, not the table
                logger.debug("pynput cannot address %s by vk", alias, exc_info=True)
    return table


class PosixActuator(Actuator):
    """pynput-based backend (Quartz / xdotool fallback) for macOS and Linux/X11."""

    name = "posix-pynput"

    def __init__(self) -> None:
        self._mouse: Any = None
        self._keyboard: Any = None
        self._keys: dict[str, Any] = {}
        self._buttons: dict[str, Any] = {}
        self._xdotool: str | None = None
        try:
            from pynput import keyboard, mouse  # noqa: PLC0415

            if sys.platform == "darwin":
                # BUG-065: ``keyboard.Controller()`` builds its keycode map
                # via the TIS APIs, and on macOS 15 an off-main-thread TIS
                # call kills the whole process (SIGILL). The guard makes the
                # constructor reuse the main-thread layout snapshot — or
                # raise an ordinary exception that drops us to the Quartz
                # fallback below instead of crashing the app.
                from dodaios.platform.macos_input_source import (  # noqa: PLC0415
                    ensure_pynput_layout_guard,
                )

                ensure_pynput_layout_guard()
            self._mouse = mouse.Controller()
            self._keyboard = keyboard.Controller()
            self._keys = _pynput_key_table(keyboard)
            self._buttons = {
                "left": mouse.Button.left,
                "right": mouse.Button.right,
                "middle": mouse.Button.middle,
            }
            return
        except Exception as exc:  # noqa: BLE001 — pynput missing/unusable here
            logger.debug("pynput unavailable, trying native fallback: %s", exc)
        if sys.platform == "darwin":
            try:
                import Quartz  # noqa: F401, PLC0415
            except ImportError as exc:
                raise ActuationUnavailable(_NO_BACKEND_MSG) from exc
            self.name = "posix-quartz"
            return
        if sys.platform.startswith("linux"):
            xdotool = shutil.which("xdotool")
            if xdotool:
                self._xdotool = xdotool
                self.name = "posix-xdotool"
                return
        raise ActuationUnavailable(_NO_BACKEND_MSG)

    # -- xdotool helper -----------------------------------------------------

    def _xdotool_run(
        self, args: list[str], *, timeout: float = 10.0,
    ) -> subprocess.CompletedProcess[str]:
        exe = self._xdotool or shutil.which("xdotool")
        if not exe:
            raise ActuationUnavailable(_NO_BACKEND_MSG)
        return subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=True,
        )

    # -- Actuator API -------------------------------------------------------

    def cursor_pos(self) -> tuple[int, int] | None:
        try:
            if sys.platform == "darwin":
                # Use the same Quartz global coordinate space as CGEventPost,
                # CGDisplayBounds/mss and AX window geometry. pynput's macOS
                # getter converts NSEvent coordinates through the main
                # display's pixel height, which can diverge on Retina and
                # vertically arranged multi-monitor desktops.
                import Quartz  # type: ignore[import-not-found] # noqa: PLC0415

                point = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
                return (int(point.x), int(point.y))
            if self._mouse is not None:
                x, y = self._mouse.position
                return (int(x), int(y))
            proc = self._xdotool_run(["getmouselocation", "--shell"])
            coords: dict[str, int] = {}
            for line in proc.stdout.splitlines():
                key, sep, val = line.partition("=")
                if sep and key in ("X", "Y"):
                    coords[key] = int(val.strip())
            if "X" in coords and "Y" in coords:
                return (coords["X"], coords["Y"])
            return None
        except Exception:  # noqa: BLE001 — read-back is best-effort
            logger.debug("cursor_pos failed", exc_info=True)
            return None

    def move(self, x: int, y: int) -> None:
        if sys.platform == "darwin":
            import Quartz  # type: ignore[import-not-found] # noqa: PLC0415

            event = Quartz.CGEventCreateMouseEvent(
                None,
                Quartz.kCGEventMouseMoved,
                (int(x), int(y)),
                Quartz.kCGMouseButtonLeft,
            )
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            return
        if self._mouse is not None:
            self._mouse.position = (int(x), int(y))
        else:
            self._xdotool_run(["mousemove", "--sync", str(int(x)), str(int(y))])

    def click(
        self, x: int, y: int, *, button: str = "left", double: bool = False,
    ) -> None:
        self.move(x, y)
        self.click_at_cursor(
            button=button,
            double=double,
            expected=(int(x), int(y)),
        )

    def click_at_cursor(
        self,
        *,
        button: str = "left",
        double: bool = False,
        expected: tuple[int, int] | None = None,
    ) -> None:
        """Press and release at the current, already-verified cursor position."""
        b = button.lower()
        if b not in ("left", "right", "middle"):
            raise ValueError(
                f"Unknown mouse button: {button!r}. Allowed: left/right/middle",
            )
        current = self.cursor_pos()
        if current is None or (
            expected is not None
            and (
                abs(current[0] - expected[0]) > LANDING_TOLERANCE
                or abs(current[1] - expected[1]) > LANDING_TOLERANCE
            )
        ):
            raise RuntimeError(
                "cursor moved after landing verification; refusing to click",
            )
        if sys.platform == "darwin":
            self._quartz_click(current, b, double=double)
            return
        if self._mouse is not None:
            self._mouse.click(self._buttons[b], 2 if double else 1)
        else:
            self._xdotool_run(
                ["click", "--repeat", "2" if double else "1", _XDOTOOL_BUTTON[b]],
            )

    def drag(
        self, x1: int, y1: int, x2: int, y2: int, *, duration_s: float = 0.4,
    ) -> None:
        self.move(x1, y1)
        self.drag_from_cursor(x1, y1, x2, y2, duration_s=duration_s)

    def drag_from_cursor(
        self, x1: int, y1: int, x2: int, y2: int, *, duration_s: float = 0.4,
    ) -> None:
        """Drag from the current, already-verified position to ``(x2, y2)``."""
        current = self.cursor_pos()
        if current is None or (
            abs(current[0] - int(x1)) > LANDING_TOLERANCE
            or abs(current[1] - int(y1)) > LANDING_TOLERANCE
        ):
            raise RuntimeError(
                "cursor moved after drag-start verification; refusing to drag",
            )
        if sys.platform == "darwin":
            self._quartz_drag(current, (int(x2), int(y2)), duration_s)
            return
        steps = max(2, min(40, int(max(0.0, duration_s) * 60)))
        pause = max(0.0, duration_s) / steps
        if self._mouse is None:
            self._xdotool_run(["mousedown", "1"])
            try:
                for i in range(1, steps + 1):
                    mx = int(x1 + (x2 - x1) * i / steps)
                    my = int(y1 + (y2 - y1) * i / steps)
                    self._xdotool_run(["mousemove", "--sync", str(mx), str(my)])
                    if pause:
                        time.sleep(pause)
            finally:
                # Never leave the button pressed — a stuck drag wedges the desktop.
                self._xdotool_run(["mouseup", "1"])
            return
        self._mouse.press(self._buttons["left"])
        try:
            for i in range(1, steps + 1):
                mx = x1 + (x2 - x1) * i / steps
                my = y1 + (y2 - y1) * i / steps
                self._mouse.position = (int(mx), int(my))
                if pause:
                    time.sleep(pause)
        finally:
            # Never leave the button pressed — a stuck drag wedges the desktop.
            self._mouse.release(self._buttons["left"])

    def scroll(
        self, direction: str, notches: int,
        *, x: int | None = None, y: int | None = None,
    ) -> None:
        d = direction.lower()
        if d not in ("up", "down", "left", "right"):
            raise ValueError(
                f"Unknown direction: {direction!r}. Allowed: up/down/left/right",
            )
        n = abs(int(notches))
        if x is not None and y is not None:
            self.move(int(x), int(y))
        dx = n if d == "right" else -n if d == "left" else 0
        dy = n if d == "up" else -n if d == "down" else 0
        if sys.platform == "darwin":
            import Quartz  # type: ignore[import-not-found] # noqa: PLC0415

            event = Quartz.CGEventCreateScrollWheelEvent(
                None,
                Quartz.kCGScrollEventUnitLine,
                2,
                dy,
                dx,
            )
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            return
        if self._mouse is not None:
            self._mouse.scroll(dx, dy)
        elif n > 0:
            self._xdotool_run(["click", "--repeat", str(n), _XDOTOOL_SCROLL_BUTTON[d]])

    def key_combo(self, keys: list[str]) -> None:
        # Accept "ctrl+t" combined tokens like the Windows backend. Two
        # different self-input stamps, answering two different questions:
        # ``stamp_if_escape`` keeps a Jarvis-typed Esc from tripping the
        # Escape-to-cancel listener (dodaios.cu.indicator), and
        # ``synthetic_input`` keeps this keystroke from firing Jarvis's OWN
        # global shortcuts (dodaios.platform.self_input) — on macOS the paste
        # chord ``cmd+v`` literally spells the default dictation hotkey.
        from dodaios.cu.actuate.windows import expand_combo_keys  # noqa: PLC0415
        from dodaios.cu.indicator.self_input import stamp_if_escape  # noqa: PLC0415
        from dodaios.platform.self_input import synthetic_input  # noqa: PLC0415

        expanded = expand_combo_keys([str(k) for k in keys])
        stamp_if_escape(expanded)
        if self._keyboard is None:
            if sys.platform == "darwin":
                self._quartz_key_combo(expanded)
                return
            mapped: list[str] = []
            for key in expanded:
                normalized = key.strip().lower()
                if normalized in _XDOTOOL_KEY_MAP:
                    mapped.append(_XDOTOOL_KEY_MAP[normalized])
                elif len(normalized) == 1:
                    mapped.append(normalized)
                else:
                    raise ValueError(f"Unknown key: {key!r}")
            with synthetic_input():
                self._xdotool_run(["key", "--clearmodifiers", "+".join(mapped)])
            return
        # Resolution stays OUTSIDE the window: an unknown key raises, and a
        # raise that never posted a keystroke has nothing to attribute.
        resolved: list[Any] = []
        for k in expanded:
            kl = k.strip().lower()
            if kl in self._keys:
                resolved.append(self._keys[kl])
            elif len(kl) == 1:
                resolved.append(kl)
            else:
                raise ValueError(f"Unknown key: {k!r}")
        with synthetic_input():
            for r in resolved:
                self._keyboard.press(r)
            for r in reversed(resolved):
                self._keyboard.release(r)

    @staticmethod
    def _quartz_key_combo(expanded: list[str]) -> None:
        """Post a macOS key chord directly through Quartz CGEvents."""
        import Quartz  # noqa: PLC0415

        from dodaios.platform.self_input import synthetic_input  # noqa: PLC0415

        mod_flags = {
            "cmd": Quartz.kCGEventFlagMaskCommand,
            "command": Quartz.kCGEventFlagMaskCommand,
            "meta": Quartz.kCGEventFlagMaskCommand,
            "super": Quartz.kCGEventFlagMaskCommand,
            "win": Quartz.kCGEventFlagMaskCommand,
            "windows": Quartz.kCGEventFlagMaskCommand,
            "lwin": Quartz.kCGEventFlagMaskCommand,
            "alt": Quartz.kCGEventFlagMaskAlternate,
            "option": Quartz.kCGEventFlagMaskAlternate,
            "menu": Quartz.kCGEventFlagMaskAlternate,
            "ctrl": Quartz.kCGEventFlagMaskControl,
            "control": Quartz.kCGEventFlagMaskControl,
            "shift": Quartz.kCGEventFlagMaskShift,
        }
        vks: list[int] = []
        flags = 0
        for key in expanded:
            normalized = key.strip().lower()
            if normalized not in _MACOS_KEY_VK:
                raise ValueError(f"Unknown key: {key!r}")
            vks.append(_MACOS_KEY_VK[normalized])
            flags |= mod_flags.get(normalized, 0)
        with synthetic_input():
            for vk in vks:
                ev = Quartz.CGEventCreateKeyboardEvent(None, vk, True)
                if flags:
                    Quartz.CGEventSetFlags(ev, flags)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            for vk in reversed(vks):
                ev = Quartz.CGEventCreateKeyboardEvent(None, vk, False)
                if flags:
                    Quartz.CGEventSetFlags(ev, flags)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)

    @staticmethod
    def _quartz_type(text: str, *, delay_s: float) -> None:
        """Type Unicode text on macOS directly via Quartz CGEvents."""
        import Quartz  # noqa: PLC0415

        for char in text:
            utf16 = char.encode("utf-16-le")
            units = len(utf16) // 2
            for is_down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(None, 0, is_down)
                Quartz.CGEventKeyboardSetUnicodeString(ev, units, char)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            if delay_s > 0:
                time.sleep(delay_s)

    @staticmethod
    def _quartz_button_spec(quartz: Any, button: str) -> tuple[Any, Any, Any, Any]:
        return {
            "left": (
                quartz.kCGEventLeftMouseDown,
                quartz.kCGEventLeftMouseUp,
                quartz.kCGEventLeftMouseDragged,
                quartz.kCGMouseButtonLeft,
            ),
            "right": (
                quartz.kCGEventRightMouseDown,
                quartz.kCGEventRightMouseUp,
                quartz.kCGEventRightMouseDragged,
                quartz.kCGMouseButtonRight,
            ),
            "middle": (
                quartz.kCGEventOtherMouseDown,
                quartz.kCGEventOtherMouseUp,
                quartz.kCGEventOtherMouseDragged,
                quartz.kCGMouseButtonCenter,
            ),
        }[button]

    @classmethod
    def _quartz_click(
        cls,
        point: tuple[int, int],
        button: str,
        *,
        double: bool,
    ) -> None:
        """Post macOS button events in Quartz global display coordinates."""
        import Quartz  # noqa: PLC0415

        down, up, _dragged, button_id = cls._quartz_button_spec(Quartz, button)
        for click_state in range(1, 3 if double else 2):
            for event_type in (down, up):
                event = Quartz.CGEventCreateMouseEvent(
                    None, event_type, point, button_id,
                )
                Quartz.CGEventSetIntegerValueField(
                    event,
                    Quartz.kCGMouseEventClickState,
                    click_state,
                )
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    @classmethod
    def _quartz_drag(
        cls,
        start: tuple[int, int],
        end: tuple[int, int],
        duration_s: float,
    ) -> None:
        """Post a left-button drag entirely in Quartz global coordinates."""
        import Quartz  # noqa: PLC0415

        down, up, dragged, button_id = cls._quartz_button_spec(Quartz, "left")
        press = Quartz.CGEventCreateMouseEvent(None, down, start, button_id)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, press)
        steps = max(2, min(40, int(max(0.0, duration_s) * 60)))
        pause = max(0.0, duration_s) / steps
        try:
            for index in range(1, steps + 1):
                point = (
                    int(start[0] + (end[0] - start[0]) * index / steps),
                    int(start[1] + (end[1] - start[1]) * index / steps),
                )
                event = Quartz.CGEventCreateMouseEvent(
                    None, dragged, point, button_id,
                )
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
                if pause:
                    time.sleep(pause)
        finally:
            release = Quartz.CGEventCreateMouseEvent(None, up, end, button_id)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, release)

    def type_text(self, text: str, *, delay_s: float = 0.02) -> int:  # type: ignore[override]
        """Type Unicode text into the focused control.

        Returns the number of requested characters that could NOT actually be
        typed on this backend (0 on full success). When running on the Linux
        ``xdotool`` fallback, ``xdotool type`` synthesizes full Unicode; if the
        binary is missing or fails, every requested character is reported as
        dropped so the caller stays honest instead of claiming success.
        """
        # Typing is synthetic input too, and it runs for seconds — the window
        # is held open for the whole burst rather than stamped per character
        # (dodaios.platform.self_input).
        from dodaios.platform.self_input import synthetic_input  # noqa: PLC0415

        if self._keyboard is None:
            with synthetic_input():
                if sys.platform == "darwin":
                    self._quartz_type(text, delay_s=delay_s)
                    return 0
                if self._xdotool_type(text, delay_s=delay_s):
                    return 0
                logger.warning(
                    "[cu] xdotool type failed — %d character(s) could not be "
                    "typed (install xdotool or pynput for X11 keyboard input).",
                    len(text),
                )
                return len(text)
        with synthetic_input():
            if delay_s <= 0:
                self._keyboard.type(text)
                return 0
            for char in text:
                self._keyboard.type(char)
                time.sleep(delay_s)
        return 0

    @staticmethod
    def _xdotool_type(text: str, *, delay_s: float) -> bool:
        """Type ``text`` via ``xdotool type`` on X11. Returns False when the
        binary is missing or the call fails."""
        if not sys.platform.startswith("linux"):
            return False
        if shutil.which("xdotool") is None:
            return False
        try:
            delay_ms = max(1, int(delay_s * 1000)) if delay_s > 0 else 1
            proc = subprocess.run(
                ["xdotool", "type", "--delay", str(delay_ms), "--", text],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(30.0, 0.5 * len(text)),
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
        except Exception:  # noqa: BLE001 — xdotool failure is reported to caller
            logger.debug("xdotool type failed", exc_info=True)
            return False
        return proc.returncode == 0
