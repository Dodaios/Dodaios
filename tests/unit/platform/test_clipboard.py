"""Unit tests for the cross-platform native clipboard writer."""
from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

import dodaios.platform.clipboard as clipboard


def _capabilities(display_present: bool) -> SimpleNamespace:
    return SimpleNamespace(display_present=display_present)


def test_headless_host_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        clipboard, "detect_capabilities", lambda: _capabilities(False)
    )
    called = False

    def _unexpected(_text: str) -> bool:
        nonlocal called
        called = True
        return True

    monkeypatch.setattr(clipboard, "_write_windows", _unexpected)
    assert clipboard.write_text("hello") is False
    assert called is False


def test_macos_uses_pbcopy_with_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        clipboard, "detect_capabilities", lambda: _capabilities(True)
    )
    monkeypatch.setattr(clipboard, "detect_platform", lambda: "darwin")
    calls: list[tuple[list[str], str]] = []
    monkeypatch.setattr(
        clipboard,
        "_run_command",
        lambda command, text: (calls.append((list(command), text)), True)[1],
    )

    assert clipboard.write_text("line one\nline two") is True
    assert calls == [(["/usr/bin/pbcopy"], "line one\nline two")]


def test_windows_dispatches_to_native_unicode_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        clipboard, "detect_capabilities", lambda: _capabilities(True)
    )
    monkeypatch.setattr(clipboard, "detect_platform", lambda: "win32")
    calls: list[str] = []
    monkeypatch.setattr(
        clipboard,
        "_write_windows",
        lambda text: (calls.append(text), True)[1],
    )

    assert clipboard.write_text("Unicode: café") is True
    assert calls == ["Unicode: café"]


def test_windows_dispatches_to_native_file_list_reader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        clipboard, "detect_capabilities", lambda: _capabilities(True)
    )
    monkeypatch.setattr(clipboard, "detect_platform", lambda: "win32")
    expected = [r"C:\pictures\one.png", r"C:\documents\notes.txt"]
    monkeypatch.setattr(
        clipboard, "_read_windows_file_paths_native", lambda: expected
    )

    assert clipboard.read_file_paths() == expected


def test_non_windows_file_clipboard_does_not_invent_local_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        clipboard, "detect_capabilities", lambda: _capabilities(True)
    )
    monkeypatch.setattr(clipboard, "detect_platform", lambda: "darwin")

    assert clipboard.read_file_paths() == []


def test_linux_prefers_wayland_clipboard_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        clipboard.shutil,
        "which",
        lambda name: "/usr/bin/wl-copy" if name == "wl-copy" else None,
    )
    calls: list[tuple[list[str], str]] = []
    monkeypatch.setattr(
        clipboard,
        "_run_command",
        lambda command, text: (calls.append((list(command), text)), True)[1],
    )

    assert clipboard._write_linux("hello") is True
    assert calls == [
        (["/usr/bin/wl-copy", "--type", "text/plain;charset=utf-8"], "hello")
    ]


def test_command_writer_passes_text_only_through_stdin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def _run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        captured["command"] = command
        captured.update(kwargs)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(clipboard.subprocess, "run", _run)
    clipboard_text = "sensitive multiline text"

    assert clipboard._run_command(["pbcopy"], clipboard_text) is True
    assert captured["command"] == ["pbcopy"]
    assert captured["input"] == clipboard_text.encode("utf-8")
    # A forked clipboard owner must not hold a pipe open (xclip, wl-copy).
    assert captured["stdout"] is subprocess.DEVNULL
    assert clipboard_text not in captured["command"]


# --- read_text -------------------------------------------------------------
#
# The desktop WebView cannot use ``navigator.clipboard.readText`` (the embedded
# browser withholds that permission), so a right-click "Paste" reads through
# this helper instead. ``None`` means "this host cannot read a clipboard";
# an empty string means "the clipboard is genuinely empty" — the caller must be
# able to tell those apart.


def test_headless_host_cannot_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        clipboard, "detect_capabilities", lambda: _capabilities(False)
    )
    called = False

    def _unexpected() -> str | None:
        nonlocal called
        called = True
        return "leaked"

    monkeypatch.setattr(clipboard, "_read_windows", _unexpected)
    assert clipboard.read_text() is None
    assert called is False


def test_macos_reads_through_pbpaste(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        clipboard, "detect_capabilities", lambda: _capabilities(True)
    )
    monkeypatch.setattr(clipboard, "detect_platform", lambda: "darwin")
    calls: list[list[str]] = []
    monkeypatch.setattr(
        clipboard,
        "_read_command",
        lambda command: (calls.append(list(command)), "from pbpaste")[1],
    )

    assert clipboard.read_text() == "from pbpaste"
    assert calls == [["/usr/bin/pbpaste"]]


def test_windows_reads_through_the_native_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        clipboard, "detect_capabilities", lambda: _capabilities(True)
    )
    monkeypatch.setattr(clipboard, "detect_platform", lambda: "win32")
    monkeypatch.setattr(clipboard, "_read_windows", lambda: "Unicode: café")

    assert clipboard.read_text() == "Unicode: café"


def test_linux_prefers_wayland_for_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        clipboard.shutil,
        "which",
        lambda name: "/usr/bin/wl-paste" if name == "wl-paste" else None,
    )
    calls: list[list[str]] = []
    monkeypatch.setattr(
        clipboard,
        "_read_command",
        lambda command: (calls.append(list(command)), "wayland text")[1],
    )

    assert clipboard._read_linux() == "wayland text"
    assert calls == [["/usr/bin/wl-paste", "--no-newline"]]


def test_linux_without_any_clipboard_tool_reads_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(clipboard.shutil, "which", lambda _name: None)
    assert clipboard._read_linux() is None


def test_read_command_failure_is_reported_as_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="no display")

    monkeypatch.setattr(clipboard.subprocess, "run", _run)
    assert clipboard._read_command(["xclip", "-o"]) is None


def test_empty_clipboard_reads_as_empty_string_not_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(clipboard.subprocess, "run", _run)
    assert clipboard._read_command(["pbpaste"]) == ""


@pytest.mark.parametrize(
    ("wayland", "expected_write", "expected_read"),
    [
        ("wayland-0", "wl-copy", "wl-paste"),
        # An X11 desktop with wl-clipboard installed must not try Wayland first.
        ("", "xclip", "xclip"),
    ],
)
def test_linux_picks_the_tool_for_the_session(
    monkeypatch: pytest.MonkeyPatch, wayland: str, expected_write: str, expected_read: str
) -> None:
    monkeypatch.setenv("WAYLAND_DISPLAY", wayland)
    monkeypatch.setattr(clipboard.shutil, "which", lambda name: f"/usr/bin/{name}")
    written: list[str] = []
    read: list[str] = []
    monkeypatch.setattr(
        clipboard, "_run_command", lambda command, _text: written.append(command[0]) or True
    )
    monkeypatch.setattr(clipboard, "_read_command", lambda command: read.append(command[0]) or "")

    clipboard._write_linux("hello")
    clipboard._read_linux()

    assert written == [f"/usr/bin/{expected_write}"]
    assert read == [f"/usr/bin/{expected_read}"]


@pytest.mark.parametrize(("platform", "utf8"), [("darwin", True), ("linux", False)])
def test_macos_clipboard_commands_always_speak_utf8(
    monkeypatch: pytest.MonkeyPatch, platform: str, utf8: bool
) -> None:
    """An app started from Finder has no locale; pbcopy would fall back to MacRoman."""
    monkeypatch.delenv("LANG", raising=False)
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.setattr(clipboard, "detect_platform", lambda: platform)
    seen: list[object] = []

    def _run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(kwargs.get("env"))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(clipboard.subprocess, "run", _run)
    clipboard._run_command(["/usr/bin/pbcopy"], "Größe ✓")  # i18n-allow: non-ASCII round trip
    clipboard._read_command(["/usr/bin/pbpaste"])

    for env in seen:
        if utf8:
            assert isinstance(env, dict) and env["LC_ALL"] == "en_US.UTF-8"
        else:
            assert env is None


# --- Password-manager concealed clipboard protection -----------------------


@pytest.mark.parametrize(
    "concealed_format",
    [
        "ExcludeClipboardContentFromMonitorProcessing",
        "CanIncludeInClipboardHistory",
    ],
)
def test_windows_native_read_refuses_concealed_clipboard_formats(
    monkeypatch: pytest.MonkeyPatch, concealed_format: str
) -> None:
    import ctypes
    import sys
    import types

    format_ids = {
        "ExcludeClipboardContentFromMonitorProcessing": 49152,
        "CanIncludeInClipboardHistory": 49153,
    }
    closed = {"value": False}

    class _Fn:
        def __init__(self, impl):
            self._impl = impl
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self._impl(*args)

    def _get_data(_fmt: int):
        raise AssertionError("GetClipboardData must never be called for concealed content")

    fake_user32 = types.SimpleNamespace(
        OpenClipboard=_Fn(lambda _hwnd: True),
        RegisterClipboardFormatW=_Fn(lambda name: format_ids.get(name, 0)),
        IsClipboardFormatAvailable=_Fn(
            lambda fmt: fmt in {13, format_ids[concealed_format]}
        ),
        GetClipboardData=_Fn(_get_data),
        CloseClipboard=_Fn(lambda: (closed.__setitem__("value", True), True)[1]),
    )
    fake_kernel32 = types.SimpleNamespace(
        GlobalLock=_Fn(lambda _h: 0),
        GlobalUnlock=_Fn(lambda _h: True),
    )

    fake_wintypes = types.ModuleType("ctypes.wintypes")
    for name in ("HWND", "LPCWSTR", "UINT", "BOOL", "HANDLE", "HGLOBAL"):
        setattr(fake_wintypes, name, ctypes.c_void_p)
    monkeypatch.setattr(ctypes, "wintypes", fake_wintypes, raising=False)
    monkeypatch.setitem(sys.modules, "ctypes.wintypes", fake_wintypes)
    monkeypatch.setattr(
        ctypes,
        "WinDLL",
        lambda dll_name, **_kw: fake_user32 if dll_name == "user32" else fake_kernel32,
        raising=False,
    )

    assert clipboard._read_windows_native() is None
    assert closed["value"] is True


def test_windows_native_read_allows_normal_clipboard_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ctypes
    import sys
    import types

    buf = ctypes.create_unicode_buffer("plain paste")
    closed = {"value": False}
    unlocked = {"value": False}

    class _Fn:
        def __init__(self, impl):
            self._impl = impl
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self._impl(*args)

    fake_user32 = types.SimpleNamespace(
        OpenClipboard=_Fn(lambda _hwnd: True),
        RegisterClipboardFormatW=_Fn(lambda _name: 49152),
        IsClipboardFormatAvailable=_Fn(lambda fmt: fmt == 13),
        GetClipboardData=_Fn(lambda fmt: 1234 if fmt == 13 else 0),
        CloseClipboard=_Fn(lambda: (closed.__setitem__("value", True), True)[1]),
    )
    fake_kernel32 = types.SimpleNamespace(
        GlobalLock=_Fn(lambda _h: ctypes.addressof(buf)),
        GlobalUnlock=_Fn(lambda _h: (unlocked.__setitem__("value", True), True)[1]),
    )

    fake_wintypes = types.ModuleType("ctypes.wintypes")
    for name in ("HWND", "LPCWSTR", "UINT", "BOOL", "HANDLE", "HGLOBAL"):
        setattr(fake_wintypes, name, ctypes.c_void_p)
    monkeypatch.setattr(ctypes, "wintypes", fake_wintypes, raising=False)
    monkeypatch.setitem(sys.modules, "ctypes.wintypes", fake_wintypes)
    monkeypatch.setattr(
        ctypes,
        "WinDLL",
        lambda dll_name, **_kw: fake_user32 if dll_name == "user32" else fake_kernel32,
        raising=False,
    )

    assert clipboard._read_windows_native() == "plain paste"
    assert unlocked["value"] is True
    assert closed["value"] is True


@pytest.mark.parametrize(
    "concealed_type",
    [
        "org.nspasteboard.ConcealedType",
        "org.nspasteboard.AutoGeneratedType",
    ],
)
def test_macos_read_refuses_concealed_nspasteboard_types(
    monkeypatch: pytest.MonkeyPatch, concealed_type: str
) -> None:
    import sys
    import types

    fake_board = types.SimpleNamespace(
        types=lambda: ["public.utf8-plain-text", concealed_type]
    )
    fake_appkit = types.ModuleType("AppKit")
    fake_appkit.NSPasteboard = types.SimpleNamespace(  # type: ignore[attr-defined]
        generalPasteboard=lambda: fake_board
    )
    monkeypatch.setitem(sys.modules, "AppKit", fake_appkit)
    monkeypatch.setattr(
        clipboard, "detect_capabilities", lambda: _capabilities(True)
    )
    monkeypatch.setattr(clipboard, "detect_platform", lambda: "darwin")

    def _unexpected_pbpaste(_command: list[str]) -> str:
        raise AssertionError("pbpaste must never be called for concealed pasteboard types")

    monkeypatch.setattr(clipboard, "_read_command", _unexpected_pbpaste)
    assert clipboard.read_text() is None


def test_macos_read_allows_normal_nspasteboard_types(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types

    fake_board = types.SimpleNamespace(types=lambda: ["public.utf8-plain-text"])
    fake_appkit = types.ModuleType("AppKit")
    fake_appkit.NSPasteboard = types.SimpleNamespace(  # type: ignore[attr-defined]
        generalPasteboard=lambda: fake_board
    )
    monkeypatch.setitem(sys.modules, "AppKit", fake_appkit)
    monkeypatch.setattr(
        clipboard, "detect_capabilities", lambda: _capabilities(True)
    )
    monkeypatch.setattr(clipboard, "detect_platform", lambda: "darwin")
    monkeypatch.setattr(clipboard, "_read_command", lambda _cmd: "normal text")

    assert clipboard.read_text() == "normal text"

