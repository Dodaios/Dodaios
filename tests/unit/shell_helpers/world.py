"""A made-up machine for the app-icon, shortcut and container-redirect helpers.

Every Windows API, shell object, registry call, process start and file root these
helpers reach is replaced here by a fake that writes down the call it receives.
Files live only inside the test's own temporary folder. Nothing in this module
touches the real Start menu, the real desktop, the registry, the icon cache or
the autostart entries, and no program is started.

Paths are written down relative to the temporary folder, so the same record fits
every operating system the tests run on.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import importlib
import json
import re
import struct
import sys
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from loguru import logger

#: The running interpreter's version as ``pyvenv.cfg`` writes it: a fact of the host.
_PYTHON_VERSION = "version = " + ".".join(str(part) for part in sys.version_info[:3])

#: Where the helpers live. The move changes these three lines and nothing else.
ICONS = "dodaios.desktop_shell.icon_utils"
MSIX = "dodaios.desktop_shell.msix_redirection"
GRANT = "dodaios.platform.foreground_grant"

ERROR_NO_PACKAGE = 15700
ERROR_INSUFFICIENT_BUFFER = 122


def icons() -> Any:
    return importlib.import_module(ICONS)


def msix() -> Any:
    return importlib.import_module(MSIX)


def grant() -> Any:
    return importlib.import_module(GRANT)


def make_ico(count: int = 2) -> bytes:
    """A small, valid ``.ico`` with ``count`` images."""
    head = struct.pack("<HHH", 0, 1, count)
    entries = b""
    images = b""
    offset = 6 + 16 * count
    for index in range(count):
        image = bytes([index + 1]) * (20 + index)
        entries += struct.pack(
            "<BBBBHHII",
            16 * (index + 1),
            16 * (index + 1),
            0,
            0,
            1,
            32,
            len(image),
            offset + len(images),
        )
        images += image
    return head + entries + images


class FakeCom:
    """The shell objects: ``WScript.Shell`` shortcuts and COM property stores."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.aumids: dict[str, Any] = {}
        self.window_values: dict[int, dict[str, Any]] = {}
        self.fail: dict[str, Exception] = {}

    def _maybe_fail(self, what: str) -> None:
        if what in self.fail:
            raise self.fail[what]

    # -- pywintypes / pythoncom -------------------------------------------------
    def module_pywintypes(self) -> types.ModuleType:
        mod = types.ModuleType("pywintypes")
        mod.IID = lambda text: ("IID", text)
        return mod

    def module_pythoncom(self) -> types.ModuleType:
        mod = types.ModuleType("pythoncom")

        def co_initialize() -> None:
            self.world.call("CoInitialize")
            self._maybe_fail("CoInitialize")

        mod.CoInitialize = co_initialize
        return mod

    # -- win32com.client --------------------------------------------------------
    def module_client(self) -> types.ModuleType:
        mod = types.ModuleType("win32com.client")

        def dispatch(prog_id: str) -> Any:
            self.world.call("Dispatch", prog_id)
            self._maybe_fail("Dispatch")
            return _FakeShell(self)

        mod.Dispatch = dispatch
        return mod

    # -- win32com.propsys -------------------------------------------------------
    def module_propsys(self) -> types.ModuleType:
        pkg = types.ModuleType("win32com.propsys")
        propsys = types.SimpleNamespace(IID_IPropertyStore="IID_IPropertyStore")

        def from_parsing_name(path: str, bag: Any, flags: int, iid: Any) -> Any:
            self.world.call("SHGetPropertyStoreFromParsingName", path, bag, flags, iid)
            self._maybe_fail("SHGetPropertyStoreFromParsingName")
            if not Path(path).is_file():
                raise OSError("no such shortcut")
            return _FakeStore(self, self.world.key(path), None)

        def for_window(hwnd: int, iid: Any) -> Any:
            self.world.call("SHGetPropertyStoreForWindow", hwnd, iid)
            self._maybe_fail("SHGetPropertyStoreForWindow")
            return _FakeStore(self, None, hwnd)

        propsys.SHGetPropertyStoreFromParsingName = from_parsing_name
        propsys.SHGetPropertyStoreForWindow = for_window
        propsys.PROPVARIANTType = _PropVariant
        pscon = types.SimpleNamespace(PKEY_AppUserModel_ID="PKEY_AppUserModel_ID")
        pkg.propsys = propsys
        pkg.pscon = pscon
        return pkg


class _PropVariant:
    def __init__(self, value: Any) -> None:
        self.value = value

    def GetValue(self) -> Any:  # noqa: N802 - the COM spelling
        return self.value


class _FakeStore:
    def __init__(self, com: FakeCom, key: str | None, hwnd: int | None) -> None:
        self.com = com
        self.key = key
        self.hwnd = hwnd

    def GetValue(self, prop: Any) -> _PropVariant:  # noqa: N802
        self.com.world.call("store.GetValue", self.key or self.hwnd, prop)
        self.com._maybe_fail("store.GetValue")
        if self.key is None:
            return _PropVariant(None)
        return _PropVariant(self.com.aumids.get(self.key))

    def SetValue(self, prop: Any, value: Any) -> None:  # noqa: N802
        raw = value.value if isinstance(value, _PropVariant) else value
        self.com.world.call("store.SetValue", self.key or self.hwnd, prop, raw)
        self.com._maybe_fail("store.SetValue")
        if self.key is not None:
            self.pending = raw
        elif self.hwnd is not None:
            self.com.window_values.setdefault(self.hwnd, {})[json.dumps(prop, default=str)] = raw

    def Commit(self) -> None:  # noqa: N802
        self.com.world.call("store.Commit", self.key or self.hwnd)
        self.com._maybe_fail("store.Commit")
        if self.key is not None and hasattr(self, "pending"):
            self.com.aumids[self.key] = self.pending


class _FakeShell:
    def __init__(self, com: FakeCom) -> None:
        self.com = com

    def CreateShortcut(self, path: str) -> Any:  # noqa: N802
        self.com.world.call("CreateShortcut", path)
        self.com._maybe_fail("CreateShortcut")
        return _FakeShortcut(self.com, path)


class _FakeShortcut:
    _FIELDS = ("TargetPath", "Arguments", "WorkingDirectory", "IconLocation", "Description")

    def __init__(self, com: FakeCom, path: str) -> None:
        object.__setattr__(self, "_com", com)
        object.__setattr__(self, "_path", path)
        fields: dict[str, Any] = {name: "" for name in self._FIELDS}
        fields["WindowStyle"] = 1
        with contextlib.suppress(OSError, ValueError):
            loaded = json.loads(Path(path).read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                fields.update(loaded)
        object.__setattr__(self, "_fields", fields)

    def __getattr__(self, name: str) -> Any:
        fields = object.__getattribute__(self, "_fields")
        if name in fields:
            return fields[name]
        raise AttributeError(name)

    def __setattr__(self, name: str, value: Any) -> None:
        self._fields[name] = value

    def Save(self) -> None:  # noqa: N802
        com = self._com
        com.world.call("Save", self._path, dict(self._fields))
        com._maybe_fail("Save")
        Path(self._path).write_text(json.dumps(self._fields, sort_keys=True), encoding="utf-8")


class FakeDll:
    """One Windows DLL: every function call is written down."""

    def __init__(
        self, world: World, name: str, args: tuple[Any, ...] = (), *, written: bool = True
    ) -> None:
        self._world = world
        self._name = name
        self._funcs: dict[str, FakeFunc] = {}
        if written:
            world.call("WinDLL", name, *args)

    def __getattr__(self, func: str) -> FakeFunc:
        if func.startswith("__"):
            raise AttributeError(func)
        if func not in self._funcs:
            self._funcs[func] = FakeFunc(self._world, self._name, func)
        return self._funcs[func]


class FakeFunc:
    def __init__(self, world: World, dll: str, name: str) -> None:
        object.__setattr__(self, "_world", world)
        object.__setattr__(self, "_dll", dll)
        object.__setattr__(self, "_name", name)

    def __setattr__(self, attr: str, value: Any) -> None:
        self._world.call("set", f"{self._dll}.{self._name}", attr)

    def __call__(self, *args: Any) -> Any:
        world: World = self._world
        full = f"{self._dll}.{self._name}"
        world.call("dll", full, *args)
        if full in world.dll_errors:
            raise world.dll_errors[full]
        if full == "kernel32.GetCurrentPackageFamilyName":
            return world.package_family_call(args)
        if full == "user32.GetWindowThreadProcessId":
            args[1]._obj.value = world.window_pid
            return 1
        if full == "user32.GetWindowRect":
            left, top, right, bottom = world.rects.get(int(args[0]), (0, 0, 0, 0))
            rect = args[1]._obj
            rect.left, rect.top, rect.right, rect.bottom = left, top, right, bottom
            return 1
        if full == "user32.IsWindowVisible":
            return 1 if int(args[0]) in world.visible else 0
        if full == "user32.EnumWindows":
            for hwnd in world.windows:
                if not args[0](hwnd, 0):
                    break
            return 1
        if full in world.dll_returns:
            return world.dll_returns[full]
        return 1


class FakeSubprocess:
    """``subprocess.run`` and ``subprocess.Popen`` that only write the call down."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.returncode = 0
        self.stderr = ""
        self.error: Exception | None = None
        self.pid = 4321

    def run(self, args: Any, **kwargs: Any) -> Any:
        self.world.call("run", list(args), self.world.process_kwargs(kwargs))
        if self.error is not None:
            raise self.error
        return types.SimpleNamespace(returncode=self.returncode, stderr=self.stderr, stdout="")

    def popen(self, args: Any, **kwargs: Any) -> Any:
        self.world.call("Popen", list(args), self.world.process_kwargs(kwargs))
        if self.error is not None:
            raise self.error
        return types.SimpleNamespace(pid=self.pid)


class FakeRoot:
    """A Tk root with the four calls the icon helper makes."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.fail: set[str] = set()
        self.hwnd = 777

    def iconbitmap(self, *, default: str) -> None:
        self.world.call("root.iconbitmap", default)
        if "iconbitmap" in self.fail:
            raise RuntimeError("iconbitmap refused")

    def winfo_id(self) -> int:
        self.world.call("root.winfo_id")
        if "winfo_id" in self.fail:
            raise RuntimeError("no window id")
        return self.hwnd

    def iconphoto(self, default: bool, photo: Any) -> None:
        self.world.call("root.iconphoto", default, photo.file)
        if "iconphoto" in self.fail:
            raise RuntimeError("iconphoto refused")


class World:
    """One test's machine. ``call`` writes down every call a fake receives."""

    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp = tmp
        self.mp = monkeypatch
        self.calls: list[list[Any]] = []
        self.log: list[list[str]] = []
        self.dll_returns: dict[str, Any] = {}
        self.dll_errors: dict[str, Exception] = {}
        self.window_pid = 4242
        self.windows: list[int] = []
        self.visible: set[int] = set()
        self.rects: dict[int, tuple[int, int, int, int]] = {}
        self.family: str | None = None
        self.family_rc: int | None = None
        self.specs: dict[str, Any] = {"webview": True, "faster_whisper": True}
        self.which: dict[str, str | None] = {}
        self.com = FakeCom(self)
        self.process = FakeSubprocess(self)
        self.home = tmp / "home"
        self.appdata = tmp / "AppData" / "Roaming"
        self.localappdata = tmp / "AppData" / "Local"
        self.programs = self.appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        self.desktop = self.home / "Desktop"
        self.pins = (
            self.appdata
            / "Microsoft"
            / "Internet Explorer"
            / "Quick Launch"
            / "User Pinned"
            / "TaskBar"
        )
        self.project = tmp / "project"
        self.data_home = tmp / "xdg"
        self.apps = tmp / "applications"
        self.system_root = tmp / "Windows"
        self.venv = tmp / "venv" / "Scripts"
        self.base = tmp / "base"
        self.assets = tmp / "assets"
        self.ico = self.assets / "dodaios.ico"
        self.png = self.assets / "dodaios.png"
        for folder in (self.home, self.appdata, self.localappdata, self.project, self.assets):
            folder.mkdir(parents=True, exist_ok=True)
        self._tmp_text = self._spellings(tmp)
        self._repo_text = self._spellings(Path(__file__).resolve().parents[3])
        self._install()

    @staticmethod
    def _spellings(folder: Path) -> list[str]:
        """The ways a folder shows up in text: plain, and inside one or two escaping layers."""
        out: set[str] = set()
        for text in (
            str(folder),
            str(folder.resolve()),
            folder.as_posix(),
            folder.resolve().as_posix(),
        ):
            out.update({text, text.replace("\\", "\\\\"), text.replace("\\", "\\\\\\\\")})
        return sorted(out, key=len, reverse=True)

    # -- recording --------------------------------------------------------------
    def norm(self, value: Any) -> Any:
        """Plain JSON data: paths relative to the temporary folder, no host details."""
        if isinstance(value, (str, Path)):
            text = str(value)
            text = text.replace("\r\n", "\n")
            for prefix in self._repo_text:
                text = text.replace(prefix, "<repo>")
            for prefix in self._tmp_text:
                text = text.replace(prefix, "<tmp>")
            if "<tmp>" in text or "<repo>" in text:
                text = re.sub(r"[\\/]+", "/", text)
            # The interpreter's version and the concrete path class depend on the host.
            text = text.replace(_PYTHON_VERSION, "version = <python>")
            text = re.sub(r"\b(?:Windows|Posix)Path\(", "Path(", text)
            return text
        if isinstance(value, (list, tuple)):
            return [self.norm(item) for item in value]
        if isinstance(value, (set, frozenset)):
            return sorted((self.norm(item) for item in value), key=repr)
        if isinstance(value, dict):
            return {str(self.norm(k)): self.norm(v) for k, v in value.items()}
        if isinstance(value, (bool, int, float)) or value is None:
            return value
        if isinstance(value, bytes):
            return {"bytes": len(value), "sha256": hashlib.sha256(value).hexdigest()[:16]}
        if isinstance(value, ctypes.c_wchar_p):
            address = ctypes.cast(value, ctypes.c_void_p).value or 0
            return address if address < 65536 else self.norm(value.value)
        if isinstance(value, ctypes._SimpleCData):
            return self.norm(value.value)
        if type(value).__name__ == "CArgObject":
            return ["byref"]
        if hasattr(value, "raw") and hasattr(value, "_length_"):
            return {"buffer": len(value.raw), "sha256": hashlib.sha256(value.raw).hexdigest()[:16]}
        if type(value).__name__.startswith("c_wchar_Array"):
            return {"wide buffer": len(value), "text": value.value}
        if isinstance(value, BaseException):
            return [type(value).__name__, self.norm(str(value))]
        return repr(type(value).__name__)

    def key(self, path: str) -> str:
        return str(self.norm(path))

    def call(self, *entry: Any) -> None:
        self.calls.append(self.norm(entry))

    def process_kwargs(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        no_window = importlib.import_module("dodaios.core.process_utils").NO_WINDOW_CREATIONFLAGS
        for name, value in sorted(kwargs.items()):
            if name == "env":
                out["env"] = {
                    key: self.norm(val)
                    for key, val in sorted(value.items())
                    if key.startswith(("JARVIS_MSIX_", "__PYVENV_LAUNCHER__", "TEST_WORLD_"))
                }
            elif name == "creationflags":
                out[name] = "NO_WINDOW_CREATIONFLAGS" if value == no_window else value
            else:
                out[name] = self.norm(value)
        return out

    def package_family_call(self, args: tuple[Any, ...]) -> int:
        if self.family_rc is not None:
            return self.family_rc
        if self.family is None:
            return ERROR_NO_PACKAGE
        length, buffer = args
        if buffer is None:
            length._obj.value = len(self.family) + 1
            return ERROR_INSUFFICIENT_BUFFER
        buffer.value = self.family
        return 0

    # -- the machine ------------------------------------------------------------
    def _install(self) -> None:
        mp = self.mp
        sink_id = logger.add(self._sink, level="DEBUG", format="{message}")
        self._sink_id = sink_id
        mp.setattr(Path, "home", classmethod(lambda cls: self.home))
        for name, value in {
            "APPDATA": self.appdata,
            "LOCALAPPDATA": self.localappdata,
            "USERPROFILE": self.home,
            "SystemRoot": self.system_root,
            "XDG_DATA_HOME": self.data_home,
        }.items():
            mp.setenv(name, str(value))
        for name in ("JARVIS_DEBUG", "DODAIOS_BRANDED_LAUNCH", "JARVIS_BRANDED_LAUNCH"):
            mp.delenv(name, raising=False)
        mp.delenv("__PYVENV_LAUNCHER__", raising=False)
        branding = importlib.import_module("dodaios.core.branding")
        mp.delenv(branding.WINDOWS_BRANDED_LAUNCH_ENV_VAR, raising=False)
        mp.setitem(sys.modules, "pywintypes", self.com.module_pywintypes())
        mp.setitem(sys.modules, "pythoncom", self.com.module_pythoncom())
        win32com = types.ModuleType("win32com")
        client = self.com.module_client()
        propsys = self.com.module_propsys()
        win32com.client = client
        win32com.propsys = propsys
        mp.setitem(sys.modules, "win32com", win32com)
        mp.setitem(sys.modules, "win32com.client", client)
        mp.setitem(sys.modules, "win32com.propsys", propsys)
        mp.setattr(
            ctypes, "WinDLL", lambda name, *a, **kw: FakeDll(self, name, (kw,)), raising=False
        )
        mp.setattr(
            ctypes,
            "windll",
            types.SimpleNamespace(
                shell32=FakeDll(self, "windll.shell32", written=False),
                user32=FakeDll(self, "windll.user32", written=False),
            ),
            raising=False,
        )
        mp.setattr(ctypes, "WINFUNCTYPE", lambda *types_: lambda func: func, raising=False)
        mp.setattr("subprocess.run", self.process.run)
        mp.setattr("subprocess.Popen", self.process.popen)
        mp.setattr("shutil.which", lambda name, *a, **k: self.which.get(name))
        real_find_spec = importlib.import_module("importlib.util").find_spec

        def find_spec(name: str, *a: Any, **k: Any) -> Any:
            if name in self.specs:
                value = self.specs[name]
                if isinstance(value, Exception):
                    raise value
                return object() if value else None
            return real_find_spec(name, *a, **k)

        mp.setattr("importlib.util.find_spec", find_spec)
        mp.setattr("os.getpid", lambda: 5151)
        # Recorded observations were captured at 5.7.0; pin __version__ so release bumps
        # do not break callers_record.json (DisplayVersion).
        mp.setattr(importlib.import_module("dodaios"), "__version__", "5.7.0")
        frozen = importlib.import_module("dodaios.core.frozen")
        mp.setattr(frozen, "is_frozen", lambda: False)
        config = importlib.import_module("dodaios.core.config")
        mp.setattr(config, "PROJECT_ROOT", self.project)
        mp.setattr(config, "DEFAULT_CONFIG_FILE", self.tmp / "no-config.toml")
        assets = importlib.import_module("dodaios.assets")
        mp.setattr(assets, "bundled_app_icon", lambda: self.ico if self.ico.is_file() else None)
        mp.setattr(assets, "bundled_app_icon_png", lambda: self.png if self.png.is_file() else None)
        module = msix()
        mp.setattr(module, "_FAMILY_PROBED", False)
        mp.setattr(module, "_FAMILY", None)

    def _sink(self, message: Any) -> None:
        record = message.record
        text = re.sub(
            r"\[(?:Errno|WinError) \d+\].*", "<operating system error>", record["message"]
        )
        self.log.append([record["level"].name, self.norm(text)])

    def close(self) -> None:
        with contextlib.suppress(ValueError):
            logger.remove(self._sink_id)

    # -- layout helpers ---------------------------------------------------------
    def platform(self, name: str) -> None:
        self.mp.setattr(sys, "platform", name)

    def write(self, path: Path, data: bytes | str = b"x") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_bytes(data)
        return path

    def python(
        self,
        *,
        venv: bool = True,
        base: bool = True,
        venv_size: int = 300,
        base_size: int = 400,
        executable: str = "pythonw.exe",
    ) -> None:
        """A venv interpreter and a base interpreter, both under the temporary folder."""
        self.write(self.venv / "python.exe", b"p" * 10)
        if venv:
            self.write(self.venv / "pythonw.exe", b"v" * venv_size)
            self.write(self.venv.parent / "pyvenv.cfg", "home = base\n")
        if base:
            self.write(self.base / executable, b"b" * base_size)
            self.write(self.base / "python311.dll", b"d1")
            self.write(self.base / "vcruntime140.dll", b"d2")
        self.mp.setattr(sys, "executable", str(self.venv / "python.exe"))
        self.mp.setattr(sys, "base_prefix", str(self.base))
        self.mp.setattr(sys, "_base_executable", str(self.base / executable), raising=False)

    def icon(self, count: int = 2) -> Path:
        return self.write(self.ico, make_ico(count))

    def png_icon(self) -> Path:
        return self.write(self.png, b"png")

    def config(self, text: str | bytes | None) -> None:
        path = self.tmp / "config.toml"
        config = importlib.import_module("dodaios.core.config")
        if text is not None:
            self.write(path, text if isinstance(text, bytes) else text)
        self.mp.setattr(config, "DEFAULT_CONFIG_FILE", path)

    def snapshot(self) -> dict[str, Any]:
        """Every file under the temporary folder with a short description of its content."""
        files: dict[str, Any] = {}
        for path in sorted(self.tmp.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(self.tmp).as_posix()
            if rel.startswith("tmp-record/"):
                continue
            data = path.read_bytes()
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = None
            if text is not None and len(data) < 4000:
                files[rel] = self.norm(text)
            else:
                files[rel] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()[:16]}
        return files


Scenario = Callable[[World], Any]
