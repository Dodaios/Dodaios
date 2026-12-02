"""What the app-icon, shortcut, container-redirect and foreground helpers do, scenario by scenario.

``observe`` runs one scenario on a made-up machine (see ``world.py``) and returns
everything that can be seen from outside: the return value, every call into a
Windows API, the shell, the registry or a process (as the recorded fake saw it),
the log lines, and every file left in the temporary folder. ``*_record.json`` holds
the observations taken from the code as it stood before the helpers left
``dodaios.ui``. A difference is a failure and is never refreshed.
"""

from __future__ import annotations

import inspect
import json
import os
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.unit.shell_helpers.world import World, grant, icons, msix

HERE = Path(__file__).resolve().parent
SCENARIOS: dict[str, Callable[[World], Any]] = {}
#: The scenarios whose answer depends on the case rules of the host file system.
NT_ONLY: set[str] = set()


def scenario(name: str, *, nt_only: bool = False) -> Callable[[Callable[[World], Any]], Any]:
    def register(fn: Callable[[World], Any]) -> Callable[[World], Any]:
        assert name not in SCENARIOS, name
        SCENARIOS[name] = fn
        if nt_only:
            NT_ONLY.add(name)
        return fn

    return register


def load(name: str) -> Any:
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def observe(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    world = World(tmp_path, monkeypatch)
    try:
        result = SCENARIOS[name](world)
        return json.loads(
            json.dumps(
                {
                    "result": world.norm(result),
                    "calls": world.calls,
                    "log": world.log,
                    "files": world.snapshot(),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
    finally:
        world.close()


def attempt(world: World, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """The result of ``fn``, or the kind of error it raised."""
    try:
        return ["ok", world.norm(fn(*args, **kwargs))]
    except Exception as exc:  # noqa: BLE001 - the kind of error is what is recorded
        return ["raised", type(exc).__name__]


def win(world: World, *, python: bool = True, icon: bool = True) -> None:
    """Windows with an interpreter, an icon, and the window toolkit present."""
    world.platform("win32")
    if python:
        world.python()
    if icon:
        world.icon()
    stamp_files(world)


def stamp_files(world: World) -> None:
    """Fixed modification times, so the freshness rules do not depend on the clock."""
    for path in world.tmp.rglob("*"):
        if path.is_file():
            when = 1_000_000_000 if path.suffix == ".ico" else 1_100_000_000
            os.utime(path, (when, when))


def surface(module: types.ModuleType) -> dict[str, Any]:
    """Names, signatures and plain values defined by a module."""
    functions: dict[str, str] = {}
    values: dict[str, Any] = {}
    for key, value in sorted(vars(module).items()):
        if key.startswith("__"):
            continue
        if inspect.isfunction(value) and value.__module__ == module.__name__:
            functions[key] = str(inspect.signature(value))
        elif isinstance(value, (str, int, float, bool, tuple, frozenset, type(None))):
            values[key] = repr(value)
        elif isinstance(value, (set, list, dict)):
            values[key] = type(value).__name__ + ":" + repr(sorted(map(repr, value)))
    return {"functions": functions, "values": values, "all": getattr(module, "__all__", None)}


@scenario("surface.icons")
def _surface_icons(w: World) -> Any:
    out = surface(icons())
    for key in ("_RELAUNCH_STAMPED",):
        out["values"].pop(key, None)
    return out


@scenario("surface.msix")
def _surface_msix(w: World) -> Any:
    out = surface(msix())
    out["values"].pop("_FAMILY_PROBED", None)
    out["values"].pop("_FAMILY", None)
    return out


@scenario("surface.grant")
def _surface_grant(w: World) -> Any:
    return surface(grant())


# --------------------------------------------------------------------------- #
# MSIX redirection                                                            #
# --------------------------------------------------------------------------- #


def _roots(w: World) -> dict[str, Path]:
    local, roaming = w.localappdata, w.appdata
    cache = local / "Packages" / "Fam_1" / "LocalCache"
    return {"local": local, "roaming": roaming, "cache": cache}


@scenario("msix.shadow_path_for")
def _shadow_path_for(w: World) -> Any:
    m, r = msix(), _roots(w)
    programs = r["roaming"] / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "A.lnk"
    cases: dict[str, Path] = {
        "start_menu": programs,
        "local": r["local"] / "App" / "bin" / "A.exe",
        "desktop": w.desktop / "A.lnk",
        "outside": w.tmp / "elsewhere" / "A.lnk",
        "packages_root": r["local"] / "Packages" / "Other" / "x",
        "inside_local_container": r["cache"] / "Local" / "x",
        "inside_roaming_container": r["cache"] / "Roaming" / "x",
        "the_root_itself": r["local"],
        "sibling_prefix": Path(str(r["local"]) + "x") / "A.lnk",
    }
    out: dict[str, Any] = {}
    for key, path in cases.items():
        out[key] = w.norm(
            m.shadow_path_for(
                path, family="Fam_1", local_appdata=r["local"], roaming_appdata=r["roaming"]
            )
        )
    out["no_family"] = m.shadow_path_for(
        programs, family=None, local_appdata=r["local"], roaming_appdata=r["roaming"]
    )
    out["empty_family"] = m.shadow_path_for(
        programs, family="", local_appdata=r["local"], roaming_appdata=r["roaming"]
    )
    out["no_local"] = m.shadow_path_for(
        programs, family="Fam_1", local_appdata=None, roaming_appdata=r["roaming"]
    )
    out["no_roaming_start_menu"] = m.shadow_path_for(
        programs, family="Fam_1", local_appdata=r["local"], roaming_appdata=None
    )
    out["no_roaming_local"] = w.norm(
        m.shadow_path_for(
            r["local"] / "x", family="Fam_1", local_appdata=r["local"], roaming_appdata=None
        )
    )
    out["strings_accepted"] = w.norm(
        m.shadow_path_for(
            r["local"] / "x",
            family="Fam_1",
            local_appdata=str(r["local"]),
            roaming_appdata=str(r["roaming"]),
        )
    )
    return out


@scenario("msix.shadow_path_for.case", nt_only=True)
def _shadow_case(w: World) -> Any:
    m, r = msix(), _roots(w)
    shouting = Path(str(r["local"]).upper()) / "App" / "A.exe"
    return w.norm(
        m.shadow_path_for(
            shouting, family="Fam_1", local_appdata=r["local"], roaming_appdata=r["roaming"]
        )
    )


@scenario("msix.package_family_name.unpackaged_windows")
def _family_none(w: World) -> Any:
    w.platform("win32")
    m = msix()
    return [m.package_family_name(), m._FAMILY_PROBED, m._FAMILY]


@scenario("msix.package_family_name.packaged_windows")
def _family_packaged(w: World) -> Any:
    w.platform("win32")
    w.family = "Vendor.App_abc123"
    m = msix()
    first = m.package_family_name()
    w.family = None
    return [first, m.package_family_name(), m._FAMILY_PROBED, m._FAMILY]


@scenario("msix.package_family_name.other_answer")
def _family_other(w: World) -> Any:
    w.platform("win32")
    w.family_rc = 5
    return [msix().package_family_name(), msix()._FAMILY_PROBED]


@scenario("msix.package_family_name.second_call_fails")
def _family_second_fails(w: World) -> Any:
    w.platform("win32")
    w.family = "Vendor.App_abc123"
    w.dll_errors["kernel32.GetCurrentPackageFamilyName"] = OSError("probe failed")
    return [msix().package_family_name(), msix()._FAMILY_PROBED]


@scenario("msix.package_family_name.linux")
def _family_linux(w: World) -> Any:
    w.platform("linux")
    return [msix().package_family_name(), msix()._FAMILY_PROBED]


@scenario("msix.package_family_name.cached")
def _family_cached(w: World) -> Any:
    w.platform("win32")
    m = msix()
    m._FAMILY_PROBED = True
    m._FAMILY = "Cached.Family_1"
    return m.package_family_name()


def _packaged(w: World, *, family: str | None = "Fam_1") -> None:
    w.platform("win32")
    w.family = family


@scenario("msix.container_shadow_path")
def _container_shadow(w: World) -> Any:
    m = msix()
    _packaged(w)
    start = w.programs / "A.lnk"
    out = {
        "packaged_start_menu": w.norm(m.container_shadow_path(start)),
        "packaged_desktop": m.container_shadow_path(w.desktop / "A.lnk"),
        "redirects_start_menu": m.redirects_writes(start),
        "redirects_desktop": m.redirects_writes(w.desktop / "A.lnk"),
    }
    w.mp.delenv("APPDATA")
    out["no_appdata_local_still_shadowed"] = w.norm(m.container_shadow_path(w.localappdata / "x"))
    out["no_appdata_roaming_not"] = m.container_shadow_path(w.appdata / "x")
    w.mp.delenv("LOCALAPPDATA")
    out["no_local_at_all"] = m.container_shadow_path(w.localappdata / "x")
    w.platform("linux")
    out["linux"] = m.container_shadow_path(start)
    out["linux_redirects"] = m.redirects_writes(start)
    return out


@scenario("msix.container_shadow_path.unpackaged")
def _container_unpackaged(w: World) -> Any:
    _packaged(w, family=None)
    return [msix().container_shadow_path(w.programs / "A.lnk"), msix().redirects_writes(w.desktop)]


@scenario("msix.powershell_binary")
def _powershell(w: World) -> Any:
    m = msix()
    missing = m._powershell()
    exe = w.system_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    w.write(exe)
    present = m._powershell()
    w.mp.delenv("SystemRoot")
    return [missing, present, m._powershell()]


def _helper_world(w: World) -> tuple[Any, Path, Path, Path]:
    """A packaged Windows with a trapped copy of a Start-Menu shortcut."""
    m = msix()
    _packaged(w)
    lnk = w.programs / "A.lnk"
    shadow = m.container_shadow_path(lnk)
    w.write(shadow, b"trapped")
    return m, lnk, shadow, w.system_root


@scenario("msix.publish.success")
def _publish_ok(w: World) -> Any:
    m, lnk, shadow, _ = _helper_world(w)
    w.mp.setenv("TEST_WORLD_MARK", "kept")
    result = m.publish_out_of_container(lnk)
    return [result, shadow.exists()]


@scenario("msix.publish.helper_fails")
def _publish_fail(w: World) -> Any:
    m, lnk, shadow, _ = _helper_world(w)
    w.process.returncode = 3
    w.process.stderr = "denied " * 100
    return [m.publish_out_of_container(lnk), shadow.exists()]


@scenario("msix.publish.helper_cannot_run")
def _publish_cannot(w: World) -> Any:
    m, lnk, shadow, _ = _helper_world(w)
    w.process.error = OSError("no powershell")
    return [m.publish_out_of_container(lnk), shadow.exists()]


@scenario("msix.publish.helper_times_out")
def _publish_timeout(w: World) -> Any:
    import subprocess

    m, lnk, shadow, _ = _helper_world(w)
    w.process.error = subprocess.TimeoutExpired("powershell", 60)
    return [m.publish_out_of_container(lnk), shadow.exists()]


@scenario("msix.publish.nothing_trapped")
def _publish_nothing(w: World) -> Any:
    m = msix()
    _packaged(w)
    return [m.publish_out_of_container(w.programs / "A.lnk")]


@scenario("msix.publish.not_redirected")
def _publish_plain(w: World) -> Any:
    _packaged(w, family=None)
    return [msix().publish_out_of_container(w.programs / "A.lnk")]


@scenario("msix.publish.shadow_cannot_be_removed")
def _publish_unlink_fails(w: World) -> Any:
    m, lnk, shadow, _ = _helper_world(w)
    real_unlink = Path.unlink

    def unlink(self: Path, *a: Any, **k: Any) -> None:
        if self == shadow:
            raise PermissionError("held open")
        real_unlink(self, *a, **k)

    with w.mp.context() as mp:
        mp.setattr(Path, "unlink", unlink)
        result = m.publish_out_of_container(lnk)
    return [result, shadow.exists()]


@scenario("msix.publish.shadow_unreadable")
def _publish_stat_fails(w: World) -> Any:
    m, lnk, shadow, _ = _helper_world(w)
    real_is_file = Path.is_file

    def is_file(self: Path) -> bool:
        if self == shadow:
            raise PermissionError("no access")
        return real_is_file(self)

    with w.mp.context() as mp:
        mp.setattr(Path, "is_file", is_file)
        return [m.publish_out_of_container(lnk)]


@scenario("msix.publish.absolute_powershell")
def _publish_abs_ps(w: World) -> Any:
    m, lnk, _shadow, _ = _helper_world(w)
    w.write(w.system_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
    return [m.publish_out_of_container(lnk)]


@scenario("msix.reveal")
def _reveal(w: World) -> Any:
    m, lnk, shadow, _ = _helper_world(w)
    before = shadow.exists()
    m.reveal_real_path(lnk)
    after = shadow.exists()
    m.reveal_real_path(lnk)
    _packaged(w, family=None)
    w.write(shadow, b"left alone")
    m.reveal_real_path(lnk)
    return [before, after, shadow.exists()]


@scenario("msix.reveal.cannot_clear")
def _reveal_fails(w: World) -> Any:
    m, lnk, shadow, _ = _helper_world(w)
    real_unlink = Path.unlink

    def unlink(self: Path, *a: Any, **k: Any) -> None:
        if self == shadow:
            raise PermissionError("held open")
        real_unlink(self, *a, **k)

    with w.mp.context() as mp:
        mp.setattr(Path, "unlink", unlink)
        m.reveal_real_path(lnk)
    return shadow.exists()


@scenario("msix.remove_outside_container")
def _remove_outside(w: World) -> Any:
    m, lnk, shadow, _ = _helper_world(w)
    w.write(lnk, b"real")
    result = m.remove_outside_container(lnk)
    return [result, shadow.exists(), lnk.exists()]


@scenario("msix.remove_outside_container.helper_fails")
def _remove_outside_fail(w: World) -> Any:
    m, lnk, shadow, _ = _helper_world(w)
    w.process.returncode = 1
    return [m.remove_outside_container(lnk), shadow.exists()]


@scenario("msix.remove_outside_container.not_redirected")
def _remove_outside_plain(w: World) -> Any:
    _packaged(w, family=None)
    return msix().remove_outside_container(w.programs / "A.lnk")


@scenario("msix.remove_outside_container.shadow_cannot_be_removed")
def _remove_outside_stuck(w: World) -> Any:
    m, lnk, shadow, _ = _helper_world(w)
    real_unlink = Path.unlink

    def unlink(self: Path, *a: Any, **k: Any) -> None:
        if self == shadow:
            raise PermissionError("held open")
        real_unlink(self, *a, **k)

    with w.mp.context() as mp:
        mp.setattr(Path, "unlink", unlink)
        result = m.remove_outside_container(lnk)
    return [result, shadow.exists()]


@scenario("msix.scripts")
def _scripts(w: World) -> Any:
    m = msix()
    return {
        "publish": m._PUBLISH_SCRIPT,
        "remove": m._REMOVE_SCRIPT,
        "ids": [m._APPMODEL_ERROR_NO_PACKAGE, m._ERROR_INSUFFICIENT_BUFFER],
    }


# --------------------------------------------------------------------------- #
# Foreground right                                                            #
# --------------------------------------------------------------------------- #


@scenario("grant.allow_foreground")
def _allow_foreground(w: World) -> Any:
    g = grant()
    out: dict[str, Any] = {}
    w.platform("linux")
    out["linux"] = g.allow_foreground(12)
    w.platform("win32")
    for label, pid in (
        ("any", None),
        ("pid", 12),
        ("text", "34"),
        ("junk", "x"),
        ("zero", 0),
        ("negative", -5),
        ("float", 7.9),
    ):
        out[label] = g.allow_foreground(pid)
    w.dll_returns["windll.user32.AllowSetForegroundWindow"] = 0
    out["refused"] = g.allow_foreground(1)
    w.dll_errors["windll.user32.AllowSetForegroundWindow"] = OSError("no")
    out["raises"] = g.allow_foreground(1)
    return out
