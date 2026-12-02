"""Linux, macOS, Tk and icon-lookup scenarios."""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path
from typing import Any

from tests.unit.shell_helpers.record import scenario
from tests.unit.shell_helpers.world import FakeRoot, World, icons


def _linux(w: World, *, python: bool = True) -> None:
    w.platform("linux")
    if python:
        w.python()
        w.mp.setattr(sys, "executable", str(w.venv / "python3"))


def _entry(w: World) -> Path:
    return w.apps / icons().LINUX_DESKTOP_ENTRY_NAME


@scenario("linux.wm_class")
def _wm_class(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {}
    for name in ("win32", "darwin"):
        w.platform(name)
        out[name] = m.pin_linux_wm_class()
    w.platform("linux")
    glib = types.SimpleNamespace(set_prgname=lambda name: w.call("set_prgname", name))
    repository = types.ModuleType("gi.repository")
    repository.GLib = glib
    gi = types.ModuleType("gi")
    gi.repository = repository
    w.mp.setitem(sys.modules, "gi", gi)
    w.mp.setitem(sys.modules, "gi.repository", repository)
    out["default"] = m.pin_linux_wm_class()
    out["named"] = m.pin_linux_wm_class("custom")

    def broken(name: str) -> None:
        raise RuntimeError("no display")

    glib.set_prgname = broken
    out["glib_fails"] = m.pin_linux_wm_class()
    w.mp.setitem(sys.modules, "gi.repository", None)
    out["no_pygobject"] = m.pin_linux_wm_class()
    return out


@scenario("linux.applications_dir")
def _applications_dir(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {"xdg": w.norm(m._default_linux_applications_dir())}
    w.mp.setenv("XDG_DATA_HOME", "   ")
    out["blank"] = w.norm(m._default_linux_applications_dir())
    w.mp.delenv("XDG_DATA_HOME")
    out["unset"] = w.norm(m._default_linux_applications_dir())
    return out


@scenario("linux.refresh_database")
def _refresh(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {}
    w.platform("win32")
    out["windows"] = m._refresh_linux_desktop_database(w.apps)
    w.platform("linux")
    out["no_tool"] = m._refresh_linux_desktop_database(w.apps)
    w.which["update-desktop-database"] = "/usr/bin/update-desktop-database"
    out["rebuilt"] = m._refresh_linux_desktop_database(w.apps)
    w.process.returncode = 2
    w.process.stderr = "x" * 500
    out["tool_fails"] = m._refresh_linux_desktop_database(w.apps)
    w.process.error = OSError("cannot start")
    out["cannot_start"] = m._refresh_linux_desktop_database(w.apps)
    return out


@scenario("linux.retire_earlier_entries")
def _retire(w: World) -> Any:
    m = icons()
    _linux(w)
    names = m.LEGACY_LINUX_DESKTOP_ENTRY_NAMES
    ours = w.write(w.apps / names[0], f"[Desktop Entry]\nPath={w.project}\nExec=/usr/bin/python3\n")
    m._retire_legacy_linux_desktop_entries(w.apps, w.project)
    out: dict[str, Any] = {"ours_removed": not ours.exists()}
    theirs = w.write(w.apps / names[0], "[Desktop Entry]\nPath=/somewhere/else\nExec=x\n")
    m._retire_legacy_linux_desktop_entries(w.apps, w.project)
    out["foreign_kept"] = theirs.exists()
    import dodaios.autostart.linux as autostart_linux

    def broken(*a: Any, **k: Any) -> Any:
        raise RuntimeError("boom")

    with w.mp.context() as mp:
        mp.setattr(autostart_linux, "remove_entries_of_install", broken)
        m._retire_legacy_linux_desktop_entries(w.apps, w.project)
    out["failure_is_quiet"] = True
    return out


@scenario("linux.entry.fresh")
def _entry_fresh(w: World) -> Any:
    _linux(w)
    w.png_icon()
    m = icons()
    out: dict[str, Any] = {"result": m.ensure_linux_desktop_entry(applications_dir=w.apps)}
    out["text"] = w.norm(_entry(w).read_text(encoding="utf-8"))
    out["temporary_left"] = sorted(p.name for p in w.apps.iterdir())
    return out


@scenario("linux.entry.without_png")
def _entry_no_png(w: World) -> Any:
    _linux(w)
    m = icons()
    result = m.ensure_linux_desktop_entry(applications_dir=w.apps)
    return [result, w.norm(_entry(w).read_text(encoding="utf-8"))]


@scenario("linux.entry.awkward_install_path")
def _entry_awkward(w: World) -> Any:
    _linux(w)
    import dodaios.core.config as config

    awkward = w.tmp / "my project 100%d" / "it's"
    awkward.mkdir(parents=True)
    w.mp.setattr(config, "PROJECT_ROOT", awkward)
    w.mp.setattr(sys, "executable", str(awkward / "py thon"))
    w.png_icon()
    m = icons()
    result = m.ensure_linux_desktop_entry(applications_dir=w.apps)
    return [result, w.norm(_entry(w).read_text(encoding="utf-8"))]


@scenario("linux.entry.current_entry_is_only_announced")
def _entry_current(w: World) -> Any:
    _linux(w)
    w.which["update-desktop-database"] = "/usr/bin/update-desktop-database"
    m = icons()
    m.ensure_linux_desktop_entry(applications_dir=w.apps)
    w.calls.clear()
    stamp = 1_234_567_890
    import os

    os.utime(_entry(w), (stamp, stamp))
    again = m.ensure_linux_desktop_entry(applications_dir=w.apps)
    legacy = w.write(
        w.apps / m.LEGACY_LINUX_DESKTOP_ENTRY_NAMES[0], f"[Desktop Entry]\nPath={w.project}\n"
    )
    third = m.ensure_linux_desktop_entry(applications_dir=w.apps)
    return [again, int(_entry(w).stat().st_mtime) == stamp, third, legacy.exists()]


@scenario("linux.entry.changed_entry_is_rewritten")
def _entry_changed(w: World) -> Any:
    _linux(w)
    m = icons()
    w.write(_entry(w), "[Desktop Entry]\nName=Old\n")
    result = m.ensure_linux_desktop_entry(applications_dir=w.apps)
    return [result, w.norm(_entry(w).read_text(encoding="utf-8"))]


@scenario("linux.entry.refusals")
def _entry_refusals(w: World) -> Any:
    from dodaios.core import frozen

    m = icons()
    out: dict[str, Any] = {}
    w.python()
    w.mp.setattr(sys, "executable", str(w.venv / "python3"))
    w.platform("win32")
    out["windows_without_dir"] = m.ensure_linux_desktop_entry()
    out["windows_with_dir"] = m.ensure_linux_desktop_entry(applications_dir=w.apps)
    out["windows_wrote"] = _entry(w).is_file()
    _linux(w)
    with w.mp.context() as mp:
        mp.setattr(frozen, "is_frozen", lambda: True)
        out["frozen"] = m.ensure_linux_desktop_entry(applications_dir=w.tmp / "frozen")
    out["frozen_wrote"] = (w.tmp / "frozen").exists()
    blocker = w.write(w.tmp / "blocker", "a file")
    out["blocked_dir"] = m.ensure_linux_desktop_entry(applications_dir=blocker / "applications")
    out["default_dir"] = m.ensure_linux_desktop_entry()
    out["default_dir_entry"] = (w.data_home / "applications" / m.LINUX_DESKTOP_ENTRY_NAME).is_file()
    return out


@scenario("linux.entry.chmod_refused")
def _entry_chmod(w: World) -> Any:
    _linux(w)
    m = icons()

    def chmod(self: Path, *a: Any, **k: Any) -> None:
        raise PermissionError("no")

    with w.mp.context() as mp:
        mp.setattr(Path, "chmod", chmod)
        result = m.ensure_linux_desktop_entry(applications_dir=w.apps)
    return [result, _entry(w).is_file()]


@scenario("linux.entry.retires_earlier_entry_and_announces")
def _entry_retires(w: World) -> Any:
    _linux(w)
    w.which["update-desktop-database"] = "/usr/bin/update-desktop-database"
    m = icons()
    legacy = w.write(
        w.apps / m.LEGACY_LINUX_DESKTOP_ENTRY_NAMES[0], f"[Desktop Entry]\nPath={w.project}\n"
    )
    result = m.ensure_linux_desktop_entry(applications_dir=w.apps)
    return [result, legacy.exists()]


@scenario("mac.dock_icon")
def _dock(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {}
    for name in ("win32", "linux"):
        w.platform(name)
        out[name] = m.apply_macos_dock_icon()
    w.platform("darwin")
    w.mp.setitem(sys.modules, "AppKit", None)
    out["no_pyobjc"] = m.apply_macos_dock_icon()
    state = {"image": object(), "fail": False}

    class Image:
        @staticmethod
        def alloc() -> Any:
            return Image()

        def initWithContentsOfFile_(self, path: str) -> Any:  # noqa: N802
            w.call("initWithContentsOfFile_", path)
            return state["image"]

    class App:
        def setApplicationIconImage_(self, image: Any) -> None:  # noqa: N802
            w.call("setApplicationIconImage_", image is state["image"])
            if state["fail"]:
                raise RuntimeError("no app")

    class Application:
        @staticmethod
        def sharedApplication() -> Any:  # noqa: N802
            return App()

    appkit = types.ModuleType("AppKit")
    appkit.NSApplication = Application
    appkit.NSImage = Image
    w.mp.setitem(sys.modules, "AppKit", appkit)
    out["no_png"] = m.apply_macos_dock_icon()
    w.png_icon()
    out["ok"] = m.apply_macos_dock_icon()
    state["image"] = None
    out["image_not_loaded"] = m.apply_macos_dock_icon()
    state["image"] = object()
    state["fail"] = True
    out["app_fails"] = m.apply_macos_dock_icon()
    return out


def _tkinter(w: World, *, fail: bool = False) -> None:
    module = types.ModuleType("tkinter")

    class PhotoImage:
        def __init__(self, *, file: str, master: Any) -> None:
            w.call("PhotoImage", file, type(master).__name__)
            if fail:
                raise RuntimeError("no display")
            self.file = file

    module.PhotoImage = PhotoImage
    w.mp.setitem(sys.modules, "tkinter", module)


@scenario("window.tk_icon.linux_and_mac")
def _tk_portable(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {}
    for name in ("linux", "darwin"):
        w.platform(name)
        _tkinter(w)
        root = FakeRoot(w)
        w.calls.clear()
        m.apply_tk_window_icon(root)
        out[f"{name}_without_png"] = [list(w.calls), hasattr(root, "_jarvis_icon_photo")]
    w.png_icon()
    root = FakeRoot(w)
    w.calls.clear()
    m.apply_tk_window_icon(root)
    out["with_png"] = [list(w.calls), hasattr(root, "_jarvis_icon_photo")]
    root = FakeRoot(w)
    root.fail.add("iconphoto")
    w.calls.clear()
    m.apply_tk_window_icon(root)
    out["iconphoto_fails"] = [list(w.calls), hasattr(root, "_jarvis_icon_photo")]
    _tkinter(w, fail=True)
    root = FakeRoot(w)
    w.calls.clear()
    m.apply_tk_window_icon(root)
    out["image_fails"] = list(w.calls)
    import dodaios.assets as assets

    def broken() -> Any:
        raise RuntimeError("no assets")

    with w.mp.context() as mp:
        mp.setattr(assets, "bundled_app_icon_png", broken)
        w.calls.clear()
        m.apply_tk_window_icon(FakeRoot(w))
        out["lookup_fails"] = list(w.calls)
    return out


@scenario("window.tk_icon.windows")
def _tk_windows(w: World) -> Any:
    from tests.unit.shell_helpers.scen_windows import _winreg

    w.platform("win32")
    w.python()
    w.icon()
    # The icon is newer than the interpreter it brands, as on every machine the record
    # was taken on. A coarse file-system clock would otherwise give both the same time.
    stamp = w.ico.stat().st_mtime + 10
    os.utime(w.ico, (stamp, stamp))
    _winreg(w)
    m = icons()
    out: dict[str, Any] = {}
    root = FakeRoot(w)
    w.calls.clear()
    m.apply_tk_window_icon(root)
    window_calls = ("user32.SendMessageW", "user32.SetClassLongPtrW")
    out["ok"] = [
        c for c in w.calls if c[0].startswith("root.") or (c[1:2] and c[1] in window_calls)
    ]
    out["all_call_kinds"] = sorted({c[0] for c in w.calls})
    m._RELAUNCH_STAMPED.clear()
    root = FakeRoot(w)
    root.fail.add("iconbitmap")
    w.calls.clear()
    m.apply_tk_window_icon(root)
    out["iconbitmap_fails"] = [c[0] for c in w.calls if c[0].startswith("root.")]
    m._RELAUNCH_STAMPED.clear()
    root = FakeRoot(w)
    root.fail.add("winfo_id")
    w.calls.clear()
    m.apply_tk_window_icon(root)
    out["no_window_id"] = [c[0] for c in w.calls if c[0].startswith("root.")]
    w.ico.unlink()
    root = FakeRoot(w)
    w.calls.clear()
    m.apply_tk_window_icon(root)
    out["no_icon_file"] = [c[0] for c in w.calls if c[0].startswith("root.")]
    m._RELAUNCH_STAMPED.clear()
    return out


@scenario("icons.load_ico_as_pil_image")
def _pil(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {"missing": m.load_ico_as_pil_image(w.tmp / "none.ico")}
    ico = w.icon()
    state = {"mode": "P", "size": (32, 32), "fail_open": False, "fail_resize": False}

    class Img:
        def __init__(self) -> None:
            self.mode = state["mode"]
            self.size = state["size"]

        def convert(self, mode: str) -> Img:
            w.call("convert", mode)
            self.mode = mode
            return self

        def resize(self, size: tuple[int, int], method: Any) -> Img:
            w.call("resize", size, method)
            if state["fail_resize"]:
                raise ValueError("bad")
            self.size = size
            return self

    image = types.ModuleType("PIL.Image")

    def open_(path: Any) -> Img:
        w.call("open", path)
        if state["fail_open"]:
            raise OSError("bad icon")
        return Img()

    image.open = open_
    image.LANCZOS = "LANCZOS"
    pil = types.ModuleType("PIL")
    pil.Image = image
    w.mp.setitem(sys.modules, "PIL", pil)
    w.mp.setitem(sys.modules, "PIL.Image", image)
    for label, mode, size in (
        ("converted_and_scaled", "P", (32, 32)),
        ("already_right", "RGBA", (64, 64)),
        ("only_scaled", "RGBA", (16, 16)),
    ):
        state["mode"], state["size"] = mode, size
        w.calls.clear()
        result = m.load_ico_as_pil_image(ico)
        out[label] = [list(w.calls), [result.mode, result.size]]
    w.calls.clear()
    out["custom_size"] = [m.load_ico_as_pil_image(ico, 20).size, list(w.calls)]
    state["fail_open"] = True
    out["open_fails"] = m.load_ico_as_pil_image(ico)
    state["fail_open"] = False
    state["fail_resize"] = True
    state["size"] = (8, 8)
    out["resize_fails"] = m.load_ico_as_pil_image(ico)
    w.mp.setitem(sys.modules, "PIL", None)
    out["no_pillow"] = m.load_ico_as_pil_image(ico)
    return out


@scenario("icons.project_icon_path")
def _project_icon_path(w: World) -> Any:
    import dodaios.assets as assets

    m = icons()
    out: dict[str, Any] = {}
    out["bundled_missing_falls_back_to_the_repo"] = _relative_to_repo(m.project_icon_path())
    w.icon()
    out["bundled"] = w.norm(m.project_icon_path())

    def broken() -> Any:
        raise RuntimeError("no assets")

    with w.mp.context() as mp:
        mp.setattr(assets, "bundled_app_icon", broken)
        out["lookup_fails"] = _relative_to_repo(m.project_icon_path())
    return out


def _relative_to_repo(path: Path) -> str:
    repo = Path(__file__).resolve().parents[3]
    try:
        return path.resolve().relative_to(repo).as_posix()
    except ValueError:
        return "outside the repository: " + path.name
