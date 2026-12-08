"""Windows scenarios: app id, branded launcher, shortcuts, taskbar pins, window icons."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

from tests.unit.shell_helpers.record import scenario, stamp_files, win
from tests.unit.shell_helpers.world import World, icons

AUMID = "Test.App.Id"


def _shortcut_path(w: World) -> Path:
    return w.programs / icons().START_MENU_SHORTCUT_NAME


def _winreg(w: World, *, create_error: Exception | None = None) -> None:
    module = types.ModuleType("winreg")
    module.HKEY_CURRENT_USER = "HKCU"
    module.KEY_SET_VALUE = 2
    module.REG_SZ = 1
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

    module.CreateKeyEx = create_key_ex
    module.SetValueEx = set_value_ex
    w.mp.setitem(sys.modules, "winreg", module)


@scenario("icons.constants")
def _constants(w: World) -> Any:
    m = icons()
    names = (
        "APP_DISPLAY_NAME",
        "WINDOWS_APP_DISPLAY_NAME",
        "APP_USER_MODEL_ID",
        "BRANDED_LAUNCHER_EXE_NAME",
        "LEGACY_BRANDED_LAUNCHER_EXE_NAMES",
        "START_MENU_SHORTCUT_NAME",
        "LEGACY_START_MENU_SHORTCUT_NAMES",
        "LINUX_DESKTOP_ENTRY_NAME",
        "LEGACY_LINUX_DESKTOP_ENTRY_NAMES",
        "LINUX_WM_CLASS",
        "_LAUNCHER_ARGS",
        "_LAUNCHER_MODULE",
        "_IID_IPROPERTYSTORE",
        "_APPUSERMODEL_FMTID",
        "_PID_RELAUNCH_COMMAND",
        "_PID_RELAUNCH_ICON",
        "_PID_RELAUNCH_NAME",
        "_PID_AUMID",
        "_WM_SETICON",
        "_ICON_SMALL",
        "_ICON_BIG",
        "_IMAGE_ICON",
        "_LR_LOADFROMFILE",
        "_LR_DEFAULTSIZE",
        "_GCLP_HICON",
        "_GCLP_HICONSM",
        "_ON_DEVICE_STT_PROVIDER",
        "_BRANDED_LAUNCH_ENV",
    )
    out = {name: getattr(m, name) for name in names}
    out["arguments"] = m._launcher_arguments()
    out["relaunch_stamped_type"] = type(m._RELAUNCH_STAMPED).__name__
    return out


@scenario("icons.register_aumid.windows")
def _register(w: World) -> Any:
    w.platform("win32")
    _winreg(w)
    m = icons()
    icon = w.tmp / "x.ico"
    return [
        m.register_windows_app_user_model_id(),
        m.register_windows_app_user_model_id("Other.Id", display_name="Shown", icon_path=icon),
    ]


@scenario("icons.register_aumid.registry_refuses")
def _register_refused(w: World) -> Any:
    w.platform("win32")
    _winreg(w, create_error=PermissionError("no"))
    return icons().register_windows_app_user_model_id(icon_path=w.tmp / "x.ico")


@scenario("icons.register_aumid.no_winreg")
def _register_no_winreg(w: World) -> Any:
    w.platform("win32")
    w.mp.setitem(sys.modules, "winreg", None)
    return icons().register_windows_app_user_model_id()


@scenario("icons.register_aumid.other_systems")
def _register_other(w: World) -> Any:
    _winreg(w)
    out = {}
    for name in ("linux", "darwin"):
        w.platform(name)
        out[name] = icons().register_windows_app_user_model_id()
    return out


@scenario("icons.installer_owns_registration")
def _installer_owns(w: World) -> Any:
    from dodaios.core import frozen

    m = icons()
    first = m._installer_owns_shell_registration("thing")
    w.mp.setattr(frozen, "is_frozen", lambda: True)
    return [first, m._installer_owns_shell_registration("thing")]


@scenario("icons.pythonw_executable")
def _pythonw(w: World) -> Any:
    m = icons()
    w.python(venv=True, base=False)
    with_pythonw = m._pythonw_executable()
    (w.venv / "pythonw.exe").unlink()
    only_python = m._pythonw_executable()
    (w.venv / "python.exe").unlink()
    return [w.norm(with_pythonw), w.norm(only_python), m._pythonw_executable()]


@scenario("icons.interpreter_probes")
def _probes(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {}
    for label, value in (
        ("present", True),
        ("absent", False),
        ("value_error", ValueError("x")),
        ("import_error", ImportError("x")),
    ):
        w.specs["webview"] = value
        out[f"window_{label}"] = m._interpreter_can_open_a_window()
    w.specs["webview"] = True
    return out


@scenario("icons.speech_configuration")
def _speech(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {}
    cases = {
        "no_file": None,
        "empty": "",
        "broken_toml": "[stt\nprovider = 1",
        "cloud": '[stt]\nprovider = "cloud"\n',
        "local_provider": '[stt]\nprovider = "faster-whisper"\n',
        "local_fallback": '[stt]\nprovider = "cloud"\nfallback = " faster-whisper "\n',
        "stt_not_a_table": 'stt = "faster-whisper"\n',
        "no_stt": "[other]\nx = 1\n",
        "non_string_role": "[stt]\nprovider = 3\n",
        "bom": b'\xef\xbb\xbf[stt]\nprovider = "faster-whisper"\n',
        "not_utf8": b"\xff\xfe[stt]\n",
    }
    for label, text in cases.items():
        w.config(text)
        w.specs["faster_whisper"] = False
        out[label] = [
            m._config_wants_on_device_speech(),
            m._interpreter_can_run_the_configured_speech(),
        ]
        w.specs["faster_whisper"] = True
        out[label].append(m._interpreter_can_run_the_configured_speech())
        (w.tmp / "config.toml").unlink(missing_ok=True)
    w.config('[stt]\nprovider = "faster-whisper"\n')
    w.specs["faster_whisper"] = ImportError("broken")
    out["broken_engine"] = m._interpreter_can_run_the_configured_speech()
    w.specs["faster_whisper"] = False
    w.specs["webview"] = True
    out["may_own_without_engine"] = m._interpreter_may_own_the_launcher_shortcut()
    w.specs["faster_whisper"] = True
    w.specs["webview"] = False
    out["may_own_without_window"] = m._interpreter_may_own_the_launcher_shortcut()
    w.specs["webview"] = True
    out["may_own"] = m._interpreter_may_own_the_launcher_shortcut()
    return out


# --------------------------------------------------------------------------- #
# Branded launcher executable                                                 #
# --------------------------------------------------------------------------- #


@scenario("branded.replace_exe_icon")
def _replace_icon(w: World) -> Any:
    m = icons()
    exe = w.write(w.tmp / "target.exe", b"exe")
    out: dict[str, Any] = {}
    out["two_images"] = m._replace_exe_icon(exe, w.icon(2))
    w.calls.append(["---"])
    out["one_image"] = m._replace_exe_icon(exe, w.icon(1))
    w.calls.append(["---"])
    out["not_an_icon"] = m._replace_exe_icon(exe, w.write(w.tmp / "bad.ico", b"no"))
    w.calls.append(["---"])
    out["missing_icon"] = m._replace_exe_icon(exe, w.tmp / "none.ico")
    w.calls.append(["---"])
    w.dll_returns["kernel32.BeginUpdateResourceW"] = 0
    out["cannot_begin"] = m._replace_exe_icon(exe, w.icon(1))
    del w.dll_returns["kernel32.BeginUpdateResourceW"]
    w.calls.append(["---"])
    w.dll_returns["kernel32.UpdateResourceW"] = 0
    w.dll_returns["kernel32.EndUpdateResourceW"] = 0
    out["updates_refused"] = m._replace_exe_icon(exe, w.icon(1))
    del w.dll_returns["kernel32.UpdateResourceW"]
    del w.dll_returns["kernel32.EndUpdateResourceW"]
    w.calls.append(["---"])
    w.dll_errors["kernel32.UpdateResourceW"] = OSError("boom")
    out["update_raises"] = m._replace_exe_icon(exe, w.icon(1))
    return out


@scenario("branded.finders")
def _finders(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {}
    w.python(venv=False, base=False)
    out["nothing"] = [w.norm(m._base_pythonw_executable()), w.norm(m._venv_pythonw_executable())]
    w.python(venv=True, base=True)
    out["both"] = [
        w.norm(m._base_pythonw_executable()),
        w.norm(m._venv_pythonw_executable()),
        w.norm(m._user_launcher_dir()),
    ]
    out["candidates"] = w.norm(m._branded_launcher_candidates())
    (w.base / "pythonw.exe").unlink()
    out["base_without_pythonw"] = w.norm(m._base_pythonw_executable())
    (w.base / "python.exe").write_bytes(b"b")
    out["base_with_python"] = w.norm(m._base_pythonw_executable())
    (w.venv.parent / "pyvenv.cfg").unlink()
    out["no_pyvenv"] = w.norm(m._venv_pythonw_executable())
    (w.venv.parent / "pyvenv.cfg").write_text("x", encoding="utf-8")
    (w.venv / "pythonw.exe").write_bytes(b"")
    out["alias_zero_size"] = w.norm(m._venv_pythonw_executable())
    w.mp.delenv("LOCALAPPDATA")
    out["no_local_appdata"] = m._user_launcher_dir()
    out["candidates_without_user_dir"] = w.norm(m._branded_launcher_candidates())
    (w.venv / "pythonw.exe").write_bytes(b"v")
    exe = w.venv / m.BRANDED_LAUNCHER_EXE_NAME
    out["self_contained"] = m._is_self_contained_branded_exe(exe)
    out["not_self_contained"] = m._is_self_contained_branded_exe(w.base / "x.exe")
    out["runtime_dlls"] = w.norm(m._interpreter_runtime_dlls(w.base))
    out["runtime_dlls_none"] = w.norm(m._interpreter_runtime_dlls(w.tmp / "nowhere"))
    return out


@scenario("branded.home_cfg")
def _home_cfg(w: World) -> Any:
    m = icons()
    target = w.tmp / "relocated"
    target.mkdir()
    text = m._relocated_home_cfg_text(w.base)
    version = ".".join(str(part) for part in sys.version_info[:3])
    out: dict[str, Any] = {"text": w.norm(text.replace(version, "<version>"))}
    m._write_relocated_home_cfg(target, w.base)
    out["written"] = (target / "pyvenv.cfg").read_text(encoding="utf-8") == text
    stamp = 1_234_567_890
    import os

    os.utime(target / "pyvenv.cfg", (stamp, stamp))
    m._write_relocated_home_cfg(target, w.base)
    out["unchanged_not_rewritten"] = int((target / "pyvenv.cfg").stat().st_mtime) == stamp
    (target / "pyvenv.cfg").write_text("home = elsewhere\n", encoding="utf-8")
    m._write_relocated_home_cfg(target, w.base)
    out["stale_rewritten"] = (target / "pyvenv.cfg").read_text(encoding="utf-8") == text
    return out


@scenario("branded.heal_running_copy")
def _heal(w: World) -> Any:
    import os

    m = icons()
    out: dict[str, Any] = {}
    exe_name = m.BRANDED_LAUNCHER_EXE_NAME

    def reset() -> Path:
        folder = w.tmp / "copy"
        for path in sorted(folder.rglob("*"), reverse=True) if folder.exists() else []:
            path.unlink() if path.is_file() else path.rmdir()
        w.write(folder / exe_name)
        w.write(folder / "python311.dll")
        w.mp.setattr(sys, "executable", str(folder / exe_name))
        return folder

    base_lib = w.tmp / "stdlib" / "Lib"
    w.write(base_lib / "os.py", "x")
    w.mp.setattr(os, "__file__", str(base_lib / "os.py"))
    w.platform("linux")
    folder = reset()
    m.heal_running_relocated_copy()
    out["linux"] = (folder / "pyvenv.cfg").exists()
    w.platform("win32")
    w.mp.setattr(sys, "executable", str(w.tmp / "other" / "python.exe"))
    m.heal_running_relocated_copy()
    out["not_a_branded_copy"] = (folder / "pyvenv.cfg").exists()
    folder = reset()
    m.heal_running_relocated_copy()
    out["healed"] = [
        (folder / "pyvenv.cfg").exists(),
        w.norm((folder / "pyvenv.cfg").read_text(encoding="utf-8")),
    ]
    folder = reset()
    (folder / "python311.dll").unlink()
    m.heal_running_relocated_copy()
    out["no_runtime_dlls"] = (folder / "pyvenv.cfg").exists()
    folder = reset()
    w.write(folder.parent / "pyvenv.cfg", "x")
    m.heal_running_relocated_copy()
    out["inside_a_venv"] = (folder / "pyvenv.cfg").exists()
    (folder.parent / "pyvenv.cfg").unlink()
    folder = reset()
    w.write(folder / "Lib" / "os.py", "x")
    m.heal_running_relocated_copy()
    out["own_stdlib"] = (folder / "pyvenv.cfg").exists()
    folder = reset()
    w.mp.setattr(os, "__file__", str(w.tmp / "nowhere" / "Lib" / "os.py"))
    m.heal_running_relocated_copy()
    out["stdlib_unknown"] = (folder / "pyvenv.cfg").exists()
    return out


@scenario("branded.copy_boots")
def _boots(w: World) -> Any:
    m = icons()
    w.python()
    out: dict[str, Any] = {}
    inside = w.venv / m.BRANDED_LAUNCHER_EXE_NAME
    outside = w.tmp / "elsewhere" / m.BRANDED_LAUNCHER_EXE_NAME
    w.mp.setenv("__PYVENV_LAUNCHER__", "stale")
    out["self_contained"] = m._branded_copy_boots(inside)
    w.calls.append(["---"])
    out["relocated"] = m._branded_copy_boots(outside)
    w.calls.append(["---"])
    w.process.returncode = 1
    out["fails"] = m._branded_copy_boots(outside)
    w.calls.append(["---"])
    w.process.error = OSError("cannot start")
    out["raises"] = m._branded_copy_boots(outside)
    return out


def _ready(w: World) -> Path:
    win(w)
    return w.icon()


@scenario("branded.ensure_exe.other_systems")
def _ensure_other(w: World) -> Any:
    m = icons()
    w.python()
    w.icon()
    out = {}
    for name in ("linux", "darwin"):
        w.platform(name)
        out[name] = m.ensure_branded_launcher_exe()
    return out


@scenario("branded.ensure_exe.builds_in_the_venv")
def _ensure_builds(w: World) -> Any:
    m = icons()
    _ready(w)
    first = m.ensure_branded_launcher_exe()
    w.calls.append(["---"])
    second = m.ensure_branded_launcher_exe()
    return [w.norm(first), w.norm(second)]


@scenario("branded.ensure_exe.no_icon")
def _ensure_no_icon(w: World) -> Any:
    win(w, icon=False)
    return icons().ensure_branded_launcher_exe()


@scenario("branded.ensure_exe.stale_copy_is_rebuilt")
def _ensure_stale(w: World) -> Any:
    m = icons()
    _ready(w)
    m.ensure_branded_launcher_exe()
    w.calls.append(["---"])
    import os

    os.utime(w.ico, (1_300_000_000, 1_300_000_000))
    return w.norm(m.ensure_branded_launcher_exe())


@scenario("branded.ensure_exe.alias_is_skipped")
def _ensure_alias(w: World) -> Any:
    m = icons()
    win(w, python=False)
    w.python(venv_size=0, base_size=0)
    stamp_files(w)
    return [w.norm(m.ensure_branded_launcher_exe())]


@scenario("branded.ensure_exe.venv_alias_base_builds_in_user_dir")
def _ensure_user_dir(w: World) -> Any:
    m = icons()
    win(w, python=False)
    w.python(venv=False)
    stamp_files(w)
    return [w.norm(m.ensure_branded_launcher_exe())]


@scenario("branded.ensure_exe.icon_cannot_be_embedded")
def _ensure_icon_fails(w: World) -> Any:
    m = icons()
    _ready(w)
    w.dll_returns["kernel32.BeginUpdateResourceW"] = 0
    return [w.norm(m.ensure_branded_launcher_exe()), w.snapshot().keys().__len__()]


@scenario("branded.ensure_exe.copy_does_not_boot")
def _ensure_no_boot(w: World) -> Any:
    m = icons()
    _ready(w)
    w.process.returncode = 5
    out = w.norm(m.ensure_branded_launcher_exe())
    return [out, sorted(k for k in w.snapshot() if k.endswith(".exe"))]


@scenario("branded.ensure_exe.base_dir_not_writable")
def _ensure_denied(w: World) -> Any:
    m = icons()
    win(w, python=False)
    w.python(venv=False)
    stamp_files(w)
    import shutil

    def copy2(src: Any, dst: Any, **k: Any) -> Any:
        if Path(dst).parent == w.base:
            raise PermissionError("denied")
        return real(src, dst, **k)

    real = shutil.copy2
    with w.mp.context() as mp:
        mp.setattr(shutil, "copy2", copy2)
        result = m.ensure_branded_launcher_exe()
    return [w.norm(result), sorted(w.snapshot())]


@scenario("branded.ensure_exe.copy_fails_with_leftover")
def _ensure_leftover(w: World) -> Any:
    m = icons()
    win(w, python=False)
    w.python(base=False)
    stamp_files(w)
    leftover = w.write(w.venv / m.BRANDED_LAUNCHER_EXE_NAME, b"old")
    import os
    import shutil

    os.utime(leftover, (900_000_000, 900_000_000))

    def copy2(*a: Any, **k: Any) -> Any:
        raise OSError("held open by a running copy")

    with w.mp.context() as mp:
        mp.setattr(shutil, "copy2", copy2)
        result = m.ensure_branded_launcher_exe()
    return [w.norm(result), leftover.read_bytes()]


@scenario("branded.ensure_exe.running_copy_is_not_clobbered")
def _ensure_running(w: World) -> Any:
    m = icons()
    win(w)
    exe = w.write(w.venv / m.BRANDED_LAUNCHER_EXE_NAME, b"running")
    import os

    os.utime(exe, (900_000_000, 900_000_000))
    w.mp.setattr(sys, "_base_executable", str(exe))
    return [w.norm(m.ensure_branded_launcher_exe()), exe.read_bytes()]


@scenario("branded.ensure_exe.relocated_copy_heals_its_config")
def _ensure_relocated(w: World) -> Any:
    import shutil

    m = icons()
    win(w, python=False)
    w.python(venv=False)
    stamp_files(w)
    real = shutil.copy2

    def copy2(src: Any, dst: Any, **k: Any) -> Any:
        if Path(dst).parent == w.base:
            raise PermissionError("denied")
        return real(src, dst, **k)

    with w.mp.context() as mp:
        mp.setattr(shutil, "copy2", copy2)
        first = w.norm(m.ensure_branded_launcher_exe())
        user_dir = m._user_launcher_dir()
        cfg = user_dir / "pyvenv.cfg"
        cfg.write_text("home = old\n", encoding="utf-8")
        (user_dir / "python311.dll").unlink()
        w.calls.append(["---"])
        second = w.norm(m.ensure_branded_launcher_exe())
    return [
        first,
        second,
        w.norm(cfg.read_text(encoding="utf-8")),
        sorted((user_dir / n).exists() for n in ("python311.dll", "vcruntime140.dll")),
    ]


@scenario("branded.reexec")
def _reexec(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {}
    w.platform("linux")
    out["linux"] = m.maybe_reexec_through_branded_launcher(["--x"])
    win(w)
    w.mp.setenv(m._BRANDED_LAUNCH_ENV, "1")
    out["marker_set"] = m.maybe_reexec_through_branded_launcher(["--x"])
    w.mp.delenv(m._BRANDED_LAUNCH_ENV)
    w.mp.setenv("JARVIS_DEBUG", "1")
    out["debug_run"] = m.maybe_reexec_through_branded_launcher(["--x"])
    w.mp.delenv("JARVIS_DEBUG")
    out["no_calls_so_far"] = len(w.calls)
    w.mp.setattr(sys, "_base_executable", str(w.base / m.BRANDED_LAUNCHER_EXE_NAME))
    out["base_is_branded"] = m.maybe_reexec_through_branded_launcher(["--x"])
    if m.LEGACY_BRANDED_LAUNCHER_EXE_NAMES:
        w.mp.setattr(sys, "_base_executable", str(w.base / m.LEGACY_BRANDED_LAUNCHER_EXE_NAMES[0]))
        out["base_is_legacy_branded"] = m.maybe_reexec_through_branded_launcher(["--x"])
    w.mp.setattr(sys, "_base_executable", str(w.base / "pythonw.exe"))
    w.mp.setattr(sys, "executable", str(w.venv / m.BRANDED_LAUNCHER_EXE_NAME))
    out["running_image_is_branded"] = m.maybe_reexec_through_branded_launcher(["--x"])
    w.mp.setattr(sys, "executable", str(w.venv / "python.exe"))
    out["calls_before_reexec"] = len(w.calls)
    out["reexec"] = m.maybe_reexec_through_branded_launcher(["--a", "b c"])
    popen = [c for c in w.calls if c and c[0] == "Popen"]
    out["popen"] = popen
    grant_call = ["dll", "windll.user32.AllowSetForegroundWindow"]
    out["grant"] = [c for c in w.calls if c[:2] == grant_call]
    return out


@scenario("branded.reexec.edge_cases")
def _reexec_edges(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {}
    win(w, python=False)
    w.python(venv=False)
    stamp_files(w)
    w.process.error = OSError("cannot start")
    out["popen_fails"] = m.maybe_reexec_through_branded_launcher(["--x"])
    w.process.error = None
    w.calls.clear()
    win(w, python=False)
    (w.venv / "pythonw.exe").unlink(missing_ok=True)
    w.process.pid = 99
    out["without_venv_pythonw"] = m.maybe_reexec_through_branded_launcher([])
    out["popen"] = [c for c in w.calls if c and c[0] == "Popen"]
    w.mp.setattr(sys, "executable", str(w.tmp / "none" / "python.exe"))
    w.mp.setattr(sys, "base_prefix", str(w.tmp / "none"))
    out["no_branded_exe_possible"] = m.maybe_reexec_through_branded_launcher(["--x"])
    return out


# --------------------------------------------------------------------------- #
# Shortcuts                                                                   #
# --------------------------------------------------------------------------- #


def _ready_shortcuts(w: World) -> None:
    win(w)
    w.icon()
    stamp_files(w)


@scenario("shortcut.launch_target")
def _launch_target(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {}
    _ready_shortcuts(w)
    out["branded_in_venv"] = w.norm(m._shortcut_launch_target())
    w.process.returncode = 1
    for path in list(w.venv.glob(m.BRANDED_LAUNCHER_EXE_NAME)):
        path.unlink()
    out["branded_does_not_boot"] = w.norm(m._shortcut_launch_target())
    w.process.returncode = 0
    (w.venv.parent / "pyvenv.cfg").unlink()
    out["not_a_venv"] = w.norm(m._shortcut_launch_target())
    return out


@scenario("shortcut.default_dirs")
def _default_dirs(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {
        "programs": w.norm(m._default_start_menu_programs_dir()),
        "desktop": w.norm(m._default_desktop_dir()),
        "pins": w.norm(m._default_taskbar_pins_dir()),
    }
    w.mp.delenv("APPDATA")
    w.mp.delenv("USERPROFILE")
    out["without_env"] = [
        m._default_start_menu_programs_dir(),
        m._default_desktop_dir(),
        m._default_taskbar_pins_dir(),
    ]
    return out


@scenario("shortcut.same_file_path")
def _same_file_path(w: World) -> Any:
    m = icons()
    one = w.write(w.tmp / "a" / "x.exe")
    return [
        m._same_file_path(str(one), one),
        m._same_file_path(str(one), w.tmp / "a" / "." / "x.exe"),
        m._same_file_path("", one),
        m._same_file_path(str(w.tmp / "b.exe"), one),
    ]


@scenario("shortcut.same_file_path.case", nt_only=True)
def _same_file_path_case(w: World) -> Any:
    one = w.write(w.tmp / "a" / "x.exe")
    return icons()._same_file_path(str(one).upper(), one)


@scenario("shortcut.write_branded")
def _write_branded(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    lnk = w.programs / "Sub" / "A.lnk"
    ico = w.ico
    target = w.venv / "python.exe"
    out: dict[str, Any] = {}
    out["written"] = m._write_branded_shortcut(
        lnk, target=target, ico=ico, aumid=AUMID, display_name="Shown Name"
    )
    out["aumid"] = w.com.aumids.get(w.key(str(lnk)))
    w.calls.append(["---"])
    out["no_icon_file"] = m._write_branded_shortcut(
        w.programs / "B.lnk", target=target, ico=w.tmp / "none.ico", aumid=AUMID, display_name="N"
    )
    w.calls.append(["---"])
    w.com.fail["Save"] = OSError("disk full")
    out["save_fails"] = m._write_branded_shortcut(
        w.programs / "C.lnk", target=target, ico=ico, aumid=AUMID, display_name="N"
    )
    return out


@scenario("shortcut.write_branded.failures")
def _write_branded_failures(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    out: dict[str, Any] = {}
    for label in ("Dispatch", "SHGetPropertyStoreFromParsingName", "store.Commit"):
        w.com.fail = {label: OSError(label)}
        w.calls.append(["---", label])
        out[label] = m._write_branded_shortcut(
            w.programs / "A.lnk",
            target=w.venv / "python.exe",
            ico=w.ico,
            aumid=AUMID,
            display_name="N",
        )
    w.com.fail = {}
    w.platform("win32")
    w.family = "Vendor.App_abc"
    w.process.returncode = 1
    w.calls.append(["---", "trapped"])
    out["trapped_in_container"] = m._write_branded_shortcut(
        w.programs / "A.lnk",
        target=w.venv / "python.exe",
        ico=w.ico,
        aumid=AUMID,
        display_name="N",
    )
    return out


@scenario("shortcut.write_branded.published_from_container")
def _write_branded_published(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    w.family = "Vendor.App_abc"
    lnk = w.programs / "A.lnk"
    shadow = (
        w.localappdata
        / "Packages"
        / "Vendor.App_abc"
        / "LocalCache"
        / "Roaming"
        / ("Microsoft/Windows/Start Menu/Programs/A.lnk")
    )
    w.write(shadow, b"trapped")
    result = m._write_branded_shortcut(
        lnk, target=w.venv / "python.exe", ico=w.ico, aumid=AUMID, display_name="N"
    )
    return [result, shadow.exists()]


@scenario("shortcut.matches_install")
def _matches(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    target = w.venv / "python.exe"
    lnk = w.programs / "A.lnk"
    args = m._launcher_arguments()
    m._write_branded_shortcut(lnk, target=target, ico=w.ico, aumid=AUMID, display_name="N")
    out: dict[str, Any] = {
        "same": m._shortcut_matches_install(
            lnk, expected_target=target, expected_icon=w.ico, expected_arguments=args
        ),
        "other_arguments": m._shortcut_matches_install(
            lnk, expected_target=target, expected_icon=w.ico, expected_arguments="-x"
        ),
        "other_target": m._shortcut_matches_install(
            lnk,
            expected_target=w.base / "pythonw.exe",
            expected_icon=w.ico,
            expected_arguments=args,
        ),
        "other_icon": m._shortcut_matches_install(
            lnk, expected_target=target, expected_icon=w.png_icon(), expected_arguments=args
        ),
        "unreadable": m._shortcut_matches_install(
            w.programs / "none.lnk",
            expected_target=target,
            expected_icon=w.ico,
            expected_arguments=args,
        ),
    }
    w.write(lnk, '{"TargetPath": "", "IconLocation": "", "Arguments": ""}')
    out["empty_icon_location"] = m._shortcut_matches_install(
        lnk, expected_target=target, expected_icon=w.ico, expected_arguments=args
    )
    w.write(
        lnk,
        '{"TargetPath": "' + str(target).replace("\\", "/") + '", '
        '"IconLocation": "\\"'
        + str(w.ico).replace("\\", "/")
        + '\\",0", "Arguments": " '
        + args
        + ' "}',
    )
    out["quoted_and_padded"] = m._shortcut_matches_install(
        lnk, expected_target=target, expected_icon=w.ico, expected_arguments=args
    )
    w.com.fail["Dispatch"] = OSError("no shell")
    out["shell_fails"] = m._shortcut_matches_install(
        lnk, expected_target=target, expected_icon=w.ico, expected_arguments=args
    )
    w.platform("linux")
    out["linux"] = m._shortcut_matches_install(
        lnk, expected_target=target, expected_icon=w.ico, expected_arguments=args
    )
    return out


@scenario("shortcut.matches_install.no_pywin32")
def _matches_no_pywin32(w: World) -> Any:
    _ready_shortcuts(w)
    w.mp.setitem(sys.modules, "win32com.client", None)
    return icons()._shortcut_matches_install(
        w.programs / "A.lnk",
        expected_target=w.venv / "python.exe",
        expected_icon=w.ico,
        expected_arguments="",
    )


@scenario("shortcut.start_menu.fresh")
def _start_menu_fresh(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    out: dict[str, Any] = {}
    out["first"] = m.ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs)
    out["aumid"] = w.com.aumids.get(w.key(str(_shortcut_path(w))))
    w.calls.append(["---"])
    out["second_is_left_alone"] = m.ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs)
    return out


@scenario("shortcut.start_menu.defaults")
def _start_menu_defaults(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    out = {"default_dir": m.ensure_start_menu_shortcut()}
    w.mp.delenv("APPDATA")
    out["no_appdata"] = m.ensure_start_menu_shortcut()
    return out


@scenario("shortcut.start_menu.explicit_icon_and_name")
def _start_menu_explicit(w: World) -> Any:
    _ready_shortcuts(w)
    other = w.write(w.tmp / "other.ico", make_small())
    return icons().ensure_start_menu_shortcut(
        aumid=AUMID, display_name="Chosen", icon_path=other, programs_dir=w.programs
    )


def make_small() -> bytes:
    from tests.unit.shell_helpers.world import make_ico

    return make_ico(1)


@scenario("shortcut.start_menu.refusals")
def _start_menu_refusals(w: World) -> Any:
    from dodaios.core import frozen

    _ready_shortcuts(w)
    m = icons()
    out: dict[str, Any] = {}
    w.platform("linux")
    out["linux"] = m.ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs)
    w.platform("win32")
    with w.mp.context() as mp:
        mp.setattr(frozen, "is_frozen", lambda: True)
        out["frozen"] = m.ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs)
    out["no_pywin32"] = None
    with w.mp.context() as mp:
        mp.setitem(sys.modules, "win32com.propsys", None)
        out["no_pywin32"] = m.ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs)
    with w.mp.context() as mp:
        mp.setitem(sys.modules, "pywintypes", None)
        out["no_pywintypes"] = m.ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs)
    out["files"] = sorted(w.snapshot())
    w.python(venv=False, base=False)
    (w.venv / "python.exe").unlink()
    w.mp.setattr(sys, "executable", str(w.tmp / "gone" / "python.exe"))
    w.mp.setattr(sys, "base_prefix", str(w.tmp / "gone"))
    out["no_interpreter"] = m.ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs)
    return out


@scenario("shortcut.start_menu.interpreter_may_not_own")
def _start_menu_not_owner(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    out: dict[str, Any] = {}
    w.specs["webview"] = False
    out["nothing_there"] = m.ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs)
    w.write(_shortcut_path(w), "pretend")
    out["something_there"] = m.ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs)
    out["untouched"] = _shortcut_path(w).read_text(encoding="utf-8")
    return out


@scenario("shortcut.start_menu.stale_entry_is_rewritten")
def _start_menu_stale(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    out: dict[str, Any] = {}
    lnk = _shortcut_path(w)
    m.ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs)
    w.calls.append(["---", "other aumid"])
    out["other_aumid"] = m.ensure_start_menu_shortcut(aumid="Another.Id", programs_dir=w.programs)
    w.calls.append(["---", "stale target"])
    w.write(lnk, '{"TargetPath": "' + str(w.base / "pythonw.exe").replace("\\", "/") + '"}')
    out["stale_target"] = m.ensure_start_menu_shortcut(aumid="Another.Id", programs_dir=w.programs)
    w.calls.append(["---", "unreadable store"])
    w.com.fail["store.GetValue"] = OSError("no store")
    out["unreadable_store"] = m.ensure_start_menu_shortcut(
        aumid="Another.Id", programs_dir=w.programs
    )
    return out


@scenario("shortcut.start_menu.write_fails")
def _start_menu_write_fails(w: World) -> Any:
    _ready_shortcuts(w)
    w.com.fail["Save"] = OSError("full")
    return [
        icons().ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs),
        sorted(w.snapshot()),
    ]


@scenario("shortcut.start_menu.retires_the_earlier_name")
def _start_menu_retires(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    from dodaios.core.branding import LEGACY_WINDOWS_SHORTCUT_FILE_NAMES

    legacy = w.programs / LEGACY_WINDOWS_SHORTCUT_FILE_NAMES[0]
    other = w.programs / (LEGACY_WINDOWS_SHORTCUT_FILE_NAMES[-1] + "")
    w.write(legacy, '{"TargetPath": "' + str(w.venv / "python.exe").replace("\\", "/") + '"}')
    result = m.ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs)
    out = [result, legacy.exists(), other.exists()]
    foreign = w.write(
        legacy, '{"TargetPath": "' + str(w.tmp / "elsewhere/x.exe").replace("\\", "/") + '"}'
    )
    m.ensure_start_menu_shortcut(aumid="Another.Id", programs_dir=w.programs)
    return [*out, foreign.exists(), sorted(w.snapshot())]


@scenario("shortcut.start_menu.removes_a_trapped_copy_first")
def _start_menu_reveals(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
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
        / m.START_MENU_SHORTCUT_NAME
    )
    w.write(shadow, b"trapped")
    w.process.returncode = 0
    result = m.ensure_start_menu_shortcut(aumid=AUMID, programs_dir=w.programs)
    return [result, shadow.exists()]


@scenario("shortcut.desktop")
def _desktop(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    out: dict[str, Any] = {}
    w.desktop.mkdir(parents=True, exist_ok=True)
    lnk = w.desktop / m.START_MENU_SHORTCUT_NAME
    out["not_resurrected"] = m.ensure_desktop_shortcut(
        aumid=AUMID, desktop_dir=w.desktop, create_if_missing=False
    )
    out["created"] = m.ensure_desktop_shortcut(aumid=AUMID, desktop_dir=w.desktop)
    out["aumid"] = w.com.aumids.get(w.key(str(lnk)))
    fields = lnk.read_text(encoding="utf-8")
    out["fields"] = w.norm(fields)
    w.calls.append(["---", "again"])
    out["again"] = m.ensure_desktop_shortcut(aumid=AUMID, desktop_dir=w.desktop)
    w.calls.append(["---", "repaired"])
    w.write(lnk, '{"TargetPath": "x"}')
    out["repaired_when_present"] = m.ensure_desktop_shortcut(
        aumid=AUMID, desktop_dir=w.desktop, create_if_missing=False
    )
    out["default_dir"] = m.ensure_desktop_shortcut(aumid=AUMID)
    return out


@scenario("shortcut.desktop.refusals")
def _desktop_refusals(w: World) -> Any:
    from dodaios.core import frozen

    _ready_shortcuts(w)
    m = icons()
    out: dict[str, Any] = {}
    w.platform("linux")
    out["linux"] = m.ensure_desktop_shortcut(aumid=AUMID, desktop_dir=w.desktop)
    w.platform("win32")
    out["no_desktop_dir_on_disk"] = m.ensure_desktop_shortcut(aumid=AUMID, desktop_dir=w.desktop)
    w.desktop.mkdir(parents=True, exist_ok=True)
    with w.mp.context() as mp:
        mp.setattr(frozen, "is_frozen", lambda: True)
        out["frozen"] = m.ensure_desktop_shortcut(aumid=AUMID, desktop_dir=w.desktop)
    w.specs["webview"] = False
    out["not_the_owner_empty"] = m.ensure_desktop_shortcut(aumid=AUMID, desktop_dir=w.desktop)
    w.write(w.desktop / m.START_MENU_SHORTCUT_NAME, "pretend")
    out["not_the_owner_present"] = m.ensure_desktop_shortcut(aumid=AUMID, desktop_dir=w.desktop)
    w.specs["webview"] = True
    w.mp.delenv("USERPROFILE")
    out["no_profile"] = m.ensure_desktop_shortcut(aumid=AUMID)
    return out


@scenario("shortcut.desktop.write_fails")
def _desktop_write_fails(w: World) -> Any:
    _ready_shortcuts(w)
    w.desktop.mkdir(parents=True, exist_ok=True)
    w.com.fail["Save"] = OSError("full")
    return icons().ensure_desktop_shortcut(aumid=AUMID, desktop_dir=w.desktop)


@scenario("shortcut.read_aumid")
def _read_aumid(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    lnk = w.write(w.programs / "A.lnk", "x")
    out: dict[str, Any] = {"untagged": m._read_shortcut_aumid(lnk)}
    w.com.aumids[w.key(str(lnk))] = "Some.Id"
    out["tagged"] = m._read_shortcut_aumid(lnk)
    w.com.aumids[w.key(str(lnk))] = 5
    out["not_text"] = m._read_shortcut_aumid(lnk)
    out["missing_file"] = m._read_shortcut_aumid(w.programs / "none.lnk")
    return out


@scenario("shortcut.taskbar_pins")
def _pins(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    out: dict[str, Any] = {}
    out["no_folder"] = m.repair_taskbar_pins(aumid=AUMID, pins_dir=w.pins)
    w.pins.mkdir(parents=True)
    mine = w.write(w.pins / "Mine.lnk", '{"TargetPath": "old"}')
    theirs = w.write(w.pins / "Theirs.lnk", '{"TargetPath": "old"}')
    untagged = w.write(w.pins / "Untagged.lnk", '{"TargetPath": "old"}')
    w.write(w.pins / "note.txt", "x")
    w.com.aumids[w.key(str(mine))] = AUMID
    w.com.aumids[w.key(str(theirs))] = "Another.Id"
    out["repaired"] = m.repair_taskbar_pins(aumid=AUMID, pins_dir=w.pins)
    out["mine"] = w.norm(mine.read_text(encoding="utf-8"))
    out["theirs"] = theirs.read_text(encoding="utf-8")
    out["untagged"] = untagged.read_text(encoding="utf-8")
    w.calls.append(["---", "again"])
    out["again"] = m.repair_taskbar_pins(aumid=AUMID, pins_dir=w.pins)
    out["default_dir"] = m.repair_taskbar_pins(aumid=AUMID)
    w.mp.delenv("APPDATA")
    out["no_appdata"] = m.repair_taskbar_pins(aumid=AUMID)
    return out


@scenario("shortcut.taskbar_pins.refusals")
def _pins_refusals(w: World) -> Any:
    from dodaios.core import frozen

    _ready_shortcuts(w)
    m = icons()
    w.pins.mkdir(parents=True)
    pin = w.write(w.pins / "Mine.lnk", '{"TargetPath": "old"}')
    w.com.aumids[w.key(str(pin))] = AUMID
    out: dict[str, Any] = {}
    w.platform("linux")
    out["linux"] = m.repair_taskbar_pins(aumid=AUMID, pins_dir=w.pins)
    w.platform("win32")
    with w.mp.context() as mp:
        mp.setattr(frozen, "is_frozen", lambda: True)
        out["frozen"] = m.repair_taskbar_pins(aumid=AUMID, pins_dir=w.pins)
    w.specs["webview"] = False
    out["not_the_owner"] = m.repair_taskbar_pins(aumid=AUMID, pins_dir=w.pins)
    w.specs["webview"] = True
    w.com.fail["Save"] = OSError("full")
    out["write_fails"] = m.repair_taskbar_pins(aumid=AUMID, pins_dir=w.pins)
    out["unchanged"] = pin.read_text(encoding="utf-8")
    return out


@scenario("shortcut.notify_shell")
def _notify(w: World) -> Any:
    m = icons()
    out: dict[str, Any] = {}
    w.platform("linux")
    m._notify_shell_of_shortcut(w.programs / "A.lnk")
    out["calls_on_linux"] = len(w.calls)
    w.platform("win32")
    m._notify_shell_of_shortcut(w.programs / "A.lnk")
    w.dll_errors["windll.shell32.SHChangeNotify"] = OSError("refused")
    m._notify_shell_of_shortcut(w.programs / "B.lnk")
    return out


@scenario("shortcut.app_identity")
def _identity(w: World) -> Any:
    _ready_shortcuts(w)
    m = icons()
    _winreg(w)
    out: dict[str, Any] = {}
    w.platform("linux")
    out["linux"] = m.ensure_windows_app_identity()
    out["calls_on_linux"] = len(w.calls)
    w.platform("win32")
    w.desktop.mkdir(parents=True, exist_ok=True)
    out["with_shortcut"] = m.ensure_windows_app_identity(AUMID)
    out["start_menu_entry"] = (w.programs / m.START_MENU_SHORTCUT_NAME).exists()
    out["registry_calls"] = [c for c in w.calls if c[0] in ("CreateKeyEx", "SetValueEx")]
    out["identity_call"] = [
        c for c in w.calls if len(c) > 1 and "SetCurrentProcessExplicitAppUserModelID" in str(c[1])
    ]
    w.calls.clear()
    out["without_shortcut"] = m.ensure_windows_app_identity(AUMID, write_shortcut=False)
    out["calls_without_shortcut"] = [c[0] for c in w.calls]
    w.calls.clear()
    w.dll_errors["windll.shell32.SetCurrentProcessExplicitAppUserModelID"] = OSError("no")
    out["identity_refused"] = m.ensure_windows_app_identity(AUMID, write_shortcut=False)
    return out


@scenario("shortcut.app_identity.icon_missing")
def _identity_no_icon(w: World) -> Any:
    win(w, icon=False)
    _winreg(w)
    result = icons().ensure_windows_app_identity(AUMID, write_shortcut=False)
    return [result, [c for c in w.calls if c[0] == "SetValueEx"]]


# --------------------------------------------------------------------------- #
# Window icons                                                                #
# --------------------------------------------------------------------------- #


@scenario("window.relaunch_properties")
def _relaunch(w: World) -> Any:
    win(w)
    stamp_files(w)
    m = icons()
    out: dict[str, Any] = {}
    out["no_hwnd"] = m.set_window_relaunch_properties(0)
    w.platform("linux")
    out["linux"] = m.set_window_relaunch_properties(10)
    w.platform("win32")
    out["stamped"] = m.set_window_relaunch_properties(10)
    out["values"] = w.com.window_values
    out["cached"] = m.set_window_relaunch_properties(10)
    out["stamped_set"] = sorted(m._RELAUNCH_STAMPED)
    w.calls.append(["---", "other window"])
    out["with_arguments"] = m.set_window_relaunch_properties(
        11, ico_path=w.tmp / "none.ico", aumid="Other.Id", display_name="Other"
    )
    out["values_after"] = w.com.window_values
    m._RELAUNCH_STAMPED.clear()
    return out


@scenario("window.relaunch_properties.failures")
def _relaunch_failures(w: World) -> Any:
    win(w)
    m = icons()
    out: dict[str, Any] = {}
    w.com.fail["CoInitialize"] = OSError("already")
    out["apartment_already_there"] = m.set_window_relaunch_properties(20)
    w.com.fail = {"SHGetPropertyStoreForWindow": OSError("no store")}
    out["no_store"] = m.set_window_relaunch_properties(21)
    w.com.fail = {"store.Commit": OSError("no commit")}
    out["commit_fails"] = m.set_window_relaunch_properties(22)
    out["stamped"] = sorted(m._RELAUNCH_STAMPED)
    w.mp.setitem(sys.modules, "win32com.propsys", None)
    w.com.fail = {}
    out["no_pywin32"] = m.set_window_relaunch_properties(23)
    m._RELAUNCH_STAMPED.clear()
    return out


@scenario("window.apply_icon_to_hwnd")
def _apply_hwnd(w: World) -> Any:
    win(w)
    m = icons()
    out: dict[str, Any] = {}
    w.platform("linux")
    out["linux"] = m._apply_icon_to_hwnd(5, w.ico)
    w.platform("win32")
    out["no_hwnd"] = m._apply_icon_to_hwnd(0, w.ico)
    out["no_file"] = m._apply_icon_to_hwnd(5, w.tmp / "none.ico")
    out["ok"] = m._apply_icon_to_hwnd(5, w.ico)
    out["public_alias"] = m.set_window_icon_by_hwnd(6, w.ico)
    w.dll_returns["user32.LoadImageW"] = 0
    out["image_not_loaded"] = m._apply_icon_to_hwnd(7, w.ico)
    m._RELAUNCH_STAMPED.clear()
    return out


@scenario("window.icon_by_title")
def _by_title(w: World) -> Any:
    win(w)
    m = icons()
    out: dict[str, Any] = {}
    w.platform("linux")
    out["linux"] = m.set_window_icon_by_title("T", w.ico)
    w.platform("win32")
    out["no_file"] = m.set_window_icon_by_title("T", w.tmp / "none.ico")
    out["not_found"] = m.set_window_icon_by_title("T", w.ico)
    out["not_found_quiet"] = m.set_window_icon_by_title("T", w.ico, quiet=True)
    w.dll_returns["user32.FindWindowW"] = 99
    w.window_pid = 1
    out["other_owner"] = m.set_window_icon_by_title("T", w.ico)
    w.window_pid = 5151
    out["own_window"] = m.set_window_icon_by_title("T", w.ico)
    w.window_pid = 6
    out["expected_pid"] = m.set_window_icon_by_title("T", w.ico, expected_pid=6)
    m._RELAUNCH_STAMPED.clear()
    return out


@scenario("window.icon_for_pid")
def _for_pid(w: World) -> Any:
    win(w)
    m = icons()
    out: dict[str, Any] = {}
    w.platform("linux")
    out["linux"] = m.set_window_icon_for_pid(5, w.ico)
    w.platform("win32")
    out["no_file"] = m.set_window_icon_for_pid(5, w.tmp / "none.ico")
    out["no_windows"] = m.set_window_icon_for_pid(5, w.ico)
    w.windows = [101, 102, 103, 104]
    w.visible = {101, 102, 104}
    w.rects = {101: (0, 0, 10, 10), 102: (0, 0, 50, 40), 103: (0, 0, 500, 500), 104: (0, 0, 5, 5)}
    w.window_pid = 5
    out["largest_visible"] = m.set_window_icon_for_pid(5, w.ico)
    out["applied_to"] = [c[2] for c in w.calls if c[:2] == ["dll", "user32.SendMessageW"]]
    w.window_pid = 6
    out["other_pid"] = m.set_window_icon_for_pid(5, w.ico)
    m._RELAUNCH_STAMPED.clear()
    return out
