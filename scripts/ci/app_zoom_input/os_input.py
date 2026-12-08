#!/usr/bin/env python3
"""Real operating-system mouse and keyboard input for the app zoom check.

The events go in where a physical device's would: XTest on Linux (X11),
``SendInput``-era ``mouse_event``/``keybd_event`` on Windows, Quartz
``CGEventPost`` at the HID tap on macOS. So the WebView engine builds its
wheel and key events from the OS state exactly as it does for a real mouse,
which a page script or a debugging protocol cannot imitate.

Standard library only (ctypes); nothing here runs outside a test.

Usage: ``os_input.py [--scale S] STEP [STEP ...]`` with the steps

* ``move:X:Y``          pointer to X, Y in screen DIPs (times ``--scale`` where
                        the OS counts physical pixels)
* ``click:left|middle`` press and release a button
* ``down:middle`` / ``up:middle``
* ``wheel:N``           N notches; positive turns the wheel away from you
* ``keydown:K`` / ``keyup:K`` with K one of ``ctrl``, ``cmd``, ``shift``,
                        ``equal``, ``minus``, ``0`` (US key positions)
* ``sleep:MS``
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import sys
import time
from typing import Any

PAUSE_S = 0.06


class _Linux:
    """XTest on the X display in ``$DISPLAY`` (Xvfb in CI)."""

    BUTTONS = {"left": 1, "middle": 2}
    KEYSYMS = {
        "ctrl": "Control_L",
        "cmd": "Super_L",
        "shift": "Shift_L",
        "equal": "equal",
        "minus": "minus",
        "0": "0",
    }

    def __init__(self, scale: float) -> None:
        self.scale = scale
        self.x11: Any = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        self.xtst: Any = ctypes.CDLL(ctypes.util.find_library("Xtst") or "libXtst.so.6")
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XFlush.argtypes = [ctypes.c_void_p]
        self.x11.XStringToKeysym.restype = ctypes.c_ulong
        self.x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
        self.x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        self.x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.xtst.XTestFakeMotionEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        self.xtst.XTestFakeButtonEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        self.xtst.XTestFakeKeyEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            raise SystemExit("os_input: no X display")

    def _flush(self) -> None:
        self.x11.XFlush(self.display)
        time.sleep(PAUSE_S)

    def move(self, x: float, y: float) -> None:
        self.xtst.XTestFakeMotionEvent(
            self.display, -1, round(x * self.scale), round(y * self.scale), 0
        )
        self._flush()

    def button(self, name: str, down: bool) -> None:
        self.xtst.XTestFakeButtonEvent(self.display, self.BUTTONS[name], int(down), 0)
        self._flush()

    def wheel(self, notches: int) -> None:
        # X11 reports a notch as a click of button 4 (away) or 5 (towards).
        button = 4 if notches > 0 else 5
        for _ in range(abs(notches)):
            self.xtst.XTestFakeButtonEvent(self.display, button, 1, 0)
            self.xtst.XTestFakeButtonEvent(self.display, button, 0, 0)
            self._flush()

    def key(self, name: str, down: bool) -> None:
        keysym = self.x11.XStringToKeysym(self.KEYSYMS[name].encode())
        self.xtst.XTestFakeKeyEvent(
            self.display, self.x11.XKeysymToKeycode(self.display, keysym), int(down), 0
        )
        self._flush()


class _Windows:
    """The legacy user32 injection calls; they feed the same input queue as a device."""

    MOUSE = {
        ("left", True): 0x0002,
        ("left", False): 0x0004,
        ("middle", True): 0x0020,
        ("middle", False): 0x0040,
    }
    WHEEL = 0x0800
    WHEEL_DELTA = 120
    KEYUP = 0x0002
    VKEYS = {"ctrl": 0x11, "cmd": 0x5B, "shift": 0x10, "equal": 0xBB, "minus": 0xBD, "0": 0x30}

    def __init__(self, scale: float) -> None:
        self.scale = scale
        # Looked up by name: ctypes has WinDLL only on Windows.
        self.user32: Any = getattr(ctypes, "WinDLL")("user32", use_last_error=True)  # noqa: B009
        # Physical pixels for SetCursorPos, whatever the display scaling.
        self.user32.SetProcessDPIAware()

    def move(self, x: float, y: float) -> None:
        self.user32.SetCursorPos(round(x * self.scale), round(y * self.scale))
        time.sleep(PAUSE_S)

    def button(self, name: str, down: bool) -> None:
        self.user32.mouse_event(self.MOUSE[(name, down)], 0, 0, 0, 0)
        time.sleep(PAUSE_S)

    def wheel(self, notches: int) -> None:
        step = self.WHEEL_DELTA if notches > 0 else -self.WHEEL_DELTA
        for _ in range(abs(notches)):
            self.user32.mouse_event(self.WHEEL, 0, 0, ctypes.c_ulong(step & 0xFFFFFFFF).value, 0)
            time.sleep(PAUSE_S)

    def key(self, name: str, down: bool) -> None:
        vk = self.VKEYS[name]
        scan = self.user32.MapVirtualKeyW(vk, 0)
        self.user32.keybd_event(vk, scan, 0 if down else self.KEYUP, 0)
        time.sleep(PAUSE_S)


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _MacOS:
    """Quartz events posted at the HID tap, the level a real device reports at."""

    LEFT_DOWN, LEFT_UP, MOVED, OTHER_DOWN, OTHER_UP = 1, 2, 5, 25, 26
    KEYCODES = {"ctrl": 59, "cmd": 55, "shift": 56, "equal": 24, "minus": 27, "0": 29}
    FLAGS = {"ctrl": 0x40000, "cmd": 0x100000, "shift": 0x20000}
    UNIT_LINE = 1

    def __init__(self, scale: float) -> None:
        del scale  # Quartz counts points, which are DIPs already.
        path = "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        self.q: Any = ctypes.CDLL(path)
        self.cf: Any = ctypes.CDLL(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        self.q.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        self.q.CGEventCreateMouseEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            _CGPoint,
            ctypes.c_uint32,
        ]
        # The non-variadic form: ctypes cannot call variadic functions on arm64.
        self.q.CGEventCreateScrollWheelEvent2.restype = ctypes.c_void_p
        self.q.CGEventCreateScrollWheelEvent2.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_int32,
        ]
        self.q.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
        self.q.CGEventCreateKeyboardEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint16,
            ctypes.c_bool,
        ]
        self.q.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        self.q.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        self.cf.CFRelease.argtypes = [ctypes.c_void_p]
        self.at = _CGPoint(0, 0)
        self.held: set[str] = set()
        self.flags = 0

    def _post(self, event: int | None) -> None:
        if not event:
            raise SystemExit("os_input: Quartz refused to create an event")
        self.q.CGEventSetFlags(event, self.flags)
        self.q.CGEventPost(0, event)
        self.cf.CFRelease(event)
        time.sleep(PAUSE_S)

    def move(self, x: float, y: float) -> None:
        self.at = _CGPoint(x, y)
        self._post(self.q.CGEventCreateMouseEvent(None, self.MOVED, self.at, 0))

    def button(self, name: str, down: bool) -> None:
        if name == "left":
            kind, number = (self.LEFT_DOWN if down else self.LEFT_UP), 0
        else:
            kind, number = (self.OTHER_DOWN if down else self.OTHER_UP), 2
        self._post(self.q.CGEventCreateMouseEvent(None, kind, self.at, number))

    def wheel(self, notches: int) -> None:
        step = 1 if notches > 0 else -1
        for _ in range(abs(notches)):
            self._post(self.q.CGEventCreateScrollWheelEvent2(None, self.UNIT_LINE, 1, step, 0, 0))

    def key(self, name: str, down: bool) -> None:
        if name in self.FLAGS:
            self.flags = self.flags | self.FLAGS[name] if down else self.flags & ~self.FLAGS[name]
        self._post(self.q.CGEventCreateKeyboardEvent(None, self.KEYCODES[name], down))


def _injector(scale: float) -> _Linux | _Windows | _MacOS:
    if sys.platform.startswith("linux"):
        return _Linux(scale)
    if sys.platform == "win32":
        return _Windows(scale)
    if sys.platform == "darwin":
        return _MacOS(scale)
    raise SystemExit(f"os_input: no injector for {sys.platform}")


def run(steps: list[str], scale: float) -> None:
    device = _injector(scale)
    for step in steps:
        verb, _, rest = step.partition(":")
        if verb == "move":
            x, y = rest.split(":")
            device.move(float(x), float(y))
        elif verb == "click":
            device.button(rest, True)
            device.button(rest, False)
        elif verb in ("down", "up"):
            device.button(rest, verb == "down")
        elif verb == "wheel":
            device.wheel(int(rest))
        elif verb in ("keydown", "keyup"):
            device.key(rest, verb == "keydown")
        elif verb == "sleep":
            time.sleep(int(rest) / 1000)
        else:
            raise SystemExit(f"os_input: unknown step {step!r}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("steps", nargs="+")
    args = parser.parse_args()
    run(args.steps, args.scale)


if __name__ == "__main__":
    main()
