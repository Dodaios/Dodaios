"""What the packages below ``dodaios.ui`` do with the helpers: autostart, notify, setup."""

from __future__ import annotations

import dataclasses
import sys
import types
from pathlib import Path
from typing import Any

from tests.unit.shell_helpers.record import scenario, stamp_files, win
from tests.unit.shell_helpers.scen_windows import AUMID
from tests.unit.shell_helpers.world import World, icons, msix


def _winreg(w: World, *, fail_delete: bool = False, create_error: Exception | None = None) -> None:
    module = types.ModuleType("winreg")
    module.HKEY_CURRENT_USER = "HKCU"
    module.KEY_SET_VALUE = 2
    module.REG_SZ = 1
    module.REG_DWORD = 4
    module.REG_EXPAND_SZ = 2

    class Key:
        def __enter__(self) -> Key:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    def create_key_ex(root: str, sub: str, reserved: int, access: int) -> Key:
        w.call("CreateKeyEx", root, sub, reserved, access)
        if create_error is not None:
            raise create_error
        return Key()

    def set_value_ex(key: Key, name: str, reserved: int, kind: int, value: Any) -> None:
        w.call("SetValueEx", name, reserved, kind, value)

    def delete_key(root: str, sub: str) -> None:
        w.call("DeleteKey", root, sub)
        if fail_delete:
            raise PermissionError("denied")

    module.CreateKeyEx = create_key_ex
    module.SetValueEx = set_value_ex
    module.DeleteKey = delete_key
    w.mp.setitem(sys.modules, "winreg", module)


def _managed_root(w: World) -> Path:
    from dodaios.setup import desktop_integration as di

    root = w.tmp / "install with spaces"
    w.write(root / di.MANAGED_MARKER, "{}\n")
    w.write(root / "install" / "uninstall.ps1", "# test\n")
    return root


def _report(w: World, report: Any) -> Any:
    data = dataclasses.asdict(report)
    return w.norm(data)


# --------------------------------------------------------------------------- #
# dodaios.notify.desktop                                                      #
# --------------------------------------------------------------------------- #


@scenario("caller.notify.app_icon")
def _notify_icon(w: World) -> Any:
    import dodaios.assets as assets
    from dodaios.notify import desktop

    out: dict[str, Any] = {"missing": desktop.app_icon()}
    w.icon()
    out["present"] = w.norm(desktop.app_icon())
    w.png_icon()
    with w.mp.context() as mp:
        mp.setattr(assets, "bundled_app_icon", lambda: w.png)
        out["not_an_ico"] = desktop.app_icon()

    def broken() -> Any:
        raise RuntimeError("no assets")

    with w.mp.context() as mp:
        mp.setattr(assets, "bundled_app_icon", broken)
        out["lookup_falls_back_to_the_repo_icon"] = desktop.app_icon() is not None
    return out


# --------------------------------------------------------------------------- #
# dodaios.autostart.windows                                                   #
# --------------------------------------------------------------------------- #


@scenario("caller.autostart.icon")
def _autostart_icon(w: World) -> Any:
    import dodaios.assets as assets
    from dodaios.autostart import windows

    out: dict[str, Any] = {"missing": windows._resolve_app_icon()}
    w.icon()
    out["present"] = w.norm(windows._resolve_app_icon())

    def broken() -> Any:
        raise RuntimeError("no assets")

    with w.mp.context() as mp:
        mp.setattr(assets, "bundled_app_icon", broken)
        out["lookup_falls_back"] = windows._resolve_app_icon() is not None
    return out


@scenario("caller.autostart.tag_aumid")
def _autostart_tag(w: World) -> Any:
    from dodaios.autostart import windows

    win(w)
    link = w.write(w.tmp / "Startup" / "A.lnk", "x")
    out: dict[str, Any] = {}
    out["unpackaged"] = windows._tag_shortcut_aumid(link)
    out["aumid"] = w.com.aumids.get(w.key(str(link))) == icons().APP_USER_MODEL_ID
    out["calls"] = [c[0] for c in w.calls if c[0].startswith(("SHGet", "store."))]
    w.calls.clear()
    w.family = "Vendor.App_abc"
    shadow = w.localappdata / "Packages" / "Vendor.App_abc" / "LocalCache" / "Local" / "x"
    link2 = w.write(w.localappdata / "x" / "B.lnk", "x")
    w.write(shadow / "B.lnk", b"trapped")
    shadow2 = shadow / "B.lnk"
    out["packaged_published"] = windows._tag_shortcut_aumid(link2)
    out["packaged_shadow_left"] = shadow2.exists()
    w.process.returncode = 1
    w.write(shadow2, b"trapped")
    out["packaged_publish_fails"] = windows._tag_shortcut_aumid(link2)
    w.com.fail["store.Commit"] = OSError("no")
    out["commit_fails"] = windows._tag_shortcut_aumid(link2)
    w.com.fail = {}
    w.mp.setitem(sys.modules, "win32com.propsys", None)
    out["no_pywin32"] = windows._tag_shortcut_aumid(link2)
    return out


@scenario("caller.autostart.needs_helper")
def _autostart_needs_helper(w: World) -> Any:
    from dodaios.autostart import windows

    out: dict[str, Any] = {}
    w.platform("win32")
    link = w.programs / "A.lnk"
    out["unpackaged"] = windows._shortcut_needs_helper(link)
    w.family = "Vendor.App_abc"
    out["packaged_start_menu"] = windows._shortcut_needs_helper(link)
    out["packaged_desktop"] = windows._shortcut_needs_helper(w.desktop / "A.lnk")
    w.platform("linux")
    out["linux"] = windows._shortcut_needs_helper(link)

    def broken(path: Path) -> Any:
        raise RuntimeError("cannot tell")

    with w.mp.context() as mp:
        mp.setattr(msix(), "container_shadow_path", broken)
        out["undecidable_means_helper"] = windows._shortcut_needs_helper(link)
    return out


# --------------------------------------------------------------------------- #
# dodaios.setup.desktop_integration                                           #
# --------------------------------------------------------------------------- #


@scenario("caller.setup.installed_apps_registration")
def _setup_registry(w: World) -> Any:
    from dodaios.setup import desktop_integration as di

    root = _managed_root(w)
    _winreg(w)
    out: dict[str, Any] = {}
    out["other_system"] = di.register_windows_installed_app(root, platform="linux")
    out["no_uninstall_script"] = di.register_windows_installed_app(
        w.tmp / "empty", platform="windows"
    )
    w.icon()
    out["with_icon"] = di.register_windows_installed_app(root, platform="windows")
    values = [c for c in w.calls if c[0] == "SetValueEx"]
    out["values"] = [[c[1], c[3], c[4]] for c in values if c[1] != "DisplayVersion"]
    out["key"] = [c for c in w.calls if c[0] == "CreateKeyEx"]
    w.calls.clear()
    w.ico.unlink()
    out["without_icon"] = di.register_windows_installed_app(root, platform="windows")
    out["icon_value"] = [c[4] for c in w.calls if c[0] == "SetValueEx" and c[1] == "DisplayIcon"]
    _winreg(w, create_error=PermissionError("denied"))
    out["registry_refuses"] = di.register_windows_installed_app(root, platform="windows")
    return out


@scenario("caller.setup.remove_launcher")
def _setup_remove_launcher(w: World) -> Any:
    from dodaios.setup import desktop_integration as di

    out: dict[str, Any] = {}
    w.platform("win32")
    lnk = w.write(w.programs / "A.lnk", "x")
    out["plain"] = [di._remove_shell_launcher(lnk), lnk.exists()]
    out["absent"] = di._remove_shell_launcher(lnk)
    w.family = "Vendor.App_abc"
    shadow = (
        w.localappdata
        / "Packages"
        / "Vendor.App_abc"
        / "LocalCache"
        / "Roaming"
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "A.lnk"
    )
    w.write(lnk, "x")
    w.write(shadow, b"trapped")
    out["packaged_removed"] = [di._remove_shell_launcher(lnk), lnk.exists(), shadow.exists()]
    w.write(lnk, "x")
    w.process.returncode = 1
    out["packaged_helper_fails"] = di._remove_shell_launcher(lnk)

    def broken(path: Path) -> Any:
        raise RuntimeError("container gone")

    with w.mp.context() as mp:
        mp.setattr(msix(), "remove_outside_container", broken)
        out["container_cleanup_raises"] = di._remove_shell_launcher(w.write(lnk, "x"))
    return out


@scenario("caller.setup.windows.ensure")
def _setup_windows_ensure(w: World) -> Any:
    from dodaios.setup import desktop_integration as di

    win(w)
    stamp_files(w)
    _winreg(w)
    root = _managed_root(w)
    w.desktop.mkdir(parents=True, exist_ok=True)
    legacy = w.write(
        w.programs / di.LEGACY_WINDOWS_SHORTCUT_FILE_NAMES[0],
        '{"TargetPath": "' + str(root / "venv" / "python.exe").replace("\\", "/") + '"}',
    )
    out: dict[str, Any] = {}
    report = di.ensure_desktop_integration(
        install_dir=root,
        platform="windows",
        windows_programs_dir=w.programs,
        windows_desktop_dir=w.desktop,
        windows_aumid=AUMID,
    )
    out["report"] = _report(w, report)
    out["legacy_launcher_removed"] = not legacy.exists()
    out["files"] = sorted(w.snapshot())
    out["aumids"] = sorted(w.com.aumids.values())
    out["registry"] = [c for c in w.calls if c[0] in ("CreateKeyEx",)]
    out["registry_values"] = [c[1] for c in w.calls if c[0] == "SetValueEx"]
    out["shell_notifications"] = len(
        [c for c in w.calls if c[:2] == ["dll", "windll.shell32.SHChangeNotify"]]
    )
    return out


@scenario("caller.setup.windows.ensure.nothing_works")
def _setup_windows_nothing(w: World) -> Any:
    from dodaios.setup import desktop_integration as di

    win(w)
    _winreg(w, create_error=PermissionError("denied"))
    root = _managed_root(w)
    w.mp.setitem(sys.modules, "win32com.propsys", None)
    report = di.ensure_desktop_integration(
        install_dir=root,
        platform="windows",
        windows_programs_dir=w.programs,
        windows_desktop_dir=w.desktop,
    )
    return [_report(w, report), sorted(w.snapshot())]


@scenario("caller.setup.windows.ensure.launchers_fail")
def _setup_windows_launchers_fail(w: World) -> Any:
    from dodaios.setup import desktop_integration as di

    win(w)
    _winreg(w)
    root = _managed_root(w)
    w.com.fail["Save"] = OSError("full")
    w.desktop.mkdir(parents=True, exist_ok=True)
    report = di.ensure_desktop_integration(
        install_dir=root,
        platform="windows",
        windows_programs_dir=w.programs,
        windows_desktop_dir=w.desktop,
    )
    return [_report(w, report), sorted(w.snapshot())]


@scenario("caller.setup.windows.ensure.unmanaged_and_other_systems")
def _setup_windows_unmanaged(w: World) -> Any:
    from dodaios.setup import desktop_integration as di

    win(w)
    out: dict[str, Any] = {}
    out["unmanaged"] = _report(
        w, di.ensure_desktop_integration(install_dir=w.tmp, platform="windows")
    )
    out["unsupported"] = _report(
        w,
        di.ensure_desktop_integration(
            install_dir=_managed_root(w), platform="plan9", require_managed=False
        ),
    )
    out["calls"] = [c[0] for c in w.calls]
    return out


@scenario("caller.setup.windows.remove")
def _setup_windows_remove(w: World) -> Any:
    from dodaios.setup import desktop_integration as di

    win(w)
    _winreg(w)
    root = _managed_root(w)
    w.desktop.mkdir(parents=True, exist_ok=True)
    start = w.write(w.programs / di.WINDOWS_SHORTCUT_FILE_NAME, "x")
    desk = w.write(w.desktop / di.WINDOWS_SHORTCUT_FILE_NAME, "x")
    legacy = w.write(
        w.programs / di.LEGACY_WINDOWS_SHORTCUT_FILE_NAMES[0],
        '{"TargetPath": "' + str(root / "venv" / "python.exe").replace("\\", "/") + '"}',
    )
    w.mp.setattr(di, "_install_root", lambda: root)
    report = di.remove_desktop_integration(
        platform="windows", windows_programs_dir=w.programs, windows_desktop_dir=w.desktop
    )
    return [
        _report(w, report),
        [start.exists(), desk.exists(), legacy.exists()],
        [c for c in w.calls if c[0] == "DeleteKey"],
    ]


@scenario("caller.setup.windows.remove.packaged")
def _setup_windows_remove_packaged(w: World) -> Any:
    from dodaios.setup import desktop_integration as di

    win(w)
    _winreg(w, fail_delete=True)
    root = _managed_root(w)
    w.family = "Vendor.App_abc"
    w.process.returncode = 1
    w.write(w.programs / di.WINDOWS_SHORTCUT_FILE_NAME, "x")
    w.mp.setattr(di, "_install_root", lambda: root)
    report = di.remove_desktop_integration(
        platform="windows", windows_programs_dir=w.programs, windows_desktop_dir=w.desktop
    )
    return _report(w, report)


@scenario("caller.setup.linux.ensure")
def _setup_linux_ensure(w: World) -> Any:
    from dodaios.setup import desktop_integration as di

    w.platform("linux")
    w.python()
    w.mp.setattr(sys, "executable", str(w.venv / "python3"))
    w.png_icon()
    root = _managed_root(w)
    out: dict[str, Any] = {}
    report = di.ensure_desktop_integration(
        install_dir=root, platform="linux", linux_applications_dir=w.apps
    )
    out["report"] = _report(w, report)
    out["entry"] = w.norm((w.apps / icons().LINUX_DESKTOP_ENTRY_NAME).read_text(encoding="utf-8"))
    blocker = w.write(w.tmp / "blocker", "file")
    out["entry_cannot_be_written"] = _report(
        w,
        di.ensure_desktop_integration(
            install_dir=root, platform="linux", linux_applications_dir=blocker / "apps"
        ),
    )
    return out


@scenario("caller.setup.linux.ensure.headless")
def _setup_linux_headless(w: World) -> Any:
    from dodaios.setup import desktop_integration as di

    w.platform("linux")
    for name in ("DISPLAY", "WAYLAND_DISPLAY"):
        w.mp.delenv(name, raising=False)
    root = _managed_root(w)
    report = di.ensure_desktop_integration(install_dir=root, platform="linux")
    return [_report(w, report), [c[0] for c in w.calls], sorted(w.snapshot())]


@scenario("caller.setup.linux.ensure.with_display")
def _setup_linux_display(w: World) -> Any:
    from dodaios.setup import desktop_integration as di

    w.platform("linux")
    w.python()
    w.mp.setattr(sys, "executable", str(w.venv / "python3"))
    w.mp.setenv("DISPLAY", ":0")
    root = _managed_root(w)
    report = di.ensure_desktop_integration(install_dir=root, platform="linux")
    return [_report(w, report), (w.data_home / "applications").is_dir()]


@scenario("caller.setup.linux.remove")
def _setup_linux_remove(w: World) -> Any:
    from dodaios.setup import desktop_integration as di

    w.platform("linux")
    w.python()
    root = _managed_root(w)
    entry = w.write(w.apps / icons().LINUX_DESKTOP_ENTRY_NAME, "x")
    report = di.remove_desktop_integration(platform="linux", linux_applications_dir=w.apps)
    return [_report(w, report), entry.exists(), str(root) != ""]
