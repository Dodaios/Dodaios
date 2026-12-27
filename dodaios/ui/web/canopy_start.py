"""Launch the installed local studio after an explicit desktop request."""

from __future__ import annotations

import hashlib
import os
import socket
import stat
import subprocess
import threading
from contextlib import ExitStack
from pathlib import Path
from typing import IO

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.platform import user_dirs
from dodaios.ui.web.canopy_download import _linked, _require_directory

# Pin the frozen application, its game inventory and every player resource
# independently of any local files. The frozen station verifies the game.
CANOPY_ACTIVE_SHA256 = "313d5cf52612a73453dc811ce5cdc1362bc6aca15ecc537f961f5b4c9d46660b"
_JOINTS_SHA256 = "be647f6d1747e4f03fe588fe1520bf6a1998d3450443a939b18359a654eb4021"
_DESKS_SHA256 = "c020e6843e0a8e419a65240b2b08b453a161076a8c26f8b79e695e75d005494a"
_VISTA_SHA256 = "dde68a10f94a40a41155c9401f79d39045e0bbedf85de5970d04e541fb0c2e7f"
_HORIZON_SHA256 = "4f252791aca1d1eae42c2fa8875d99c3fd2249d8037dcd2032291745ebaf9aa2"
_QUALITY_SHA256 = "03a9f328b3bd92e21009b949b7c60894aefe03b52a230f6fa3201005efdd7fcd"
_STUDIO_SHA256 = "d20bb7d377bb476998d7da63c5f10cf663ab4a424f34aecb9debde4953401965"
_ESTUARY_SHA256 = "578c66134bacf516ed6a73dee56fac49c12389c26d3d285a44a3dee4fcb95dc0"
_KESTREL_060_SHA256 = "4d3097251029bc2f1993d99bcf10ebeb770acb5d28f90a80583ccd32cc4cf9da"
_KESTREL_INTERIOR_SHA256 = "cf1ff5bcc1de3056c3ad7a33419deec86021a34efbdc055e8f33467cecc4f9a0"
_KESTREL_FLIGHT_SHA256 = "f2f4416cb74a818b1a154acbe2dc50ce0340def13a502c6cceaeed70c1197455"
_KESTREL_UHD_SHA256 = "a89a50dc74d5ebf134538c07b150160ae74cf1d30ce4d5894929533fac832d06"
_KESTREL_SHA256 = "d0d6a2e2c38ca83abbeaf11bb066096af308f9e331a20b07659b3918a43ae8b6"
_SHADERS_SHA256 = "4fbd6d3103851116c6e64b40343f8faf7cb34dcaa736063c14fd147e1a2949bd"
_ARRIVAL_SHA256 = "fd3cf1914367be43b30678f87af2d63c30c584b27c5b08aad3d965c2b12913ab"
# Releases 0.5.4 and 0.5.5 shipped without the loading artwork.
_PREVIOUS_STATIONS = {
    "b363fffb50489768c369e5e74f3c882d0f55a8bbfda99555259d2eaca89a7922",
    "a8e310851091f13c9015183b9205052b7deb8c398e162ce8546aac0a29658e9b",
}
_LAUNCHER = "Canopy-Station.exe"
_PAGES = (
    "audio.js",
    "canopy.css",
    "canopy.js",
    "index.html",
    "interface.js",
    "locale.js",
    "panels.js",
    "redwood.jpg",
    "video.js",
    "words.json",
)
_FILES = (_LAUNCHER, "package.json", *("Portal/" + page for page in _PAGES))
_PREVIOUS_FILES = tuple(name for name in _FILES if name != "Portal/redwood.jpg")
_ALLOWED = {
    _LAUNCHER,
    "package.json",
    "Portal",
    "station",
    ".canopy-station",
    ".canopy-setup",
    "Canopy-Setup.exe",
    "Canopy.zip",
}
# Tells the station to load the scene before the window connects to it.
_ARRIVAL = "CANOPY_ARRIVAL"
_PORT = 7820
_LOCK = threading.Lock()
_process: subprocess.Popen[bytes] | None = None


def _open_shared_read(path: Path, *, share: int = 1) -> IO[bytes]:
    """Deny replacement and writes while reading and starting the application.

    With ``share=0`` it fails on Windows while any other program has the file open.
    """
    if os.name != "nt":
        return path.open("rb")
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.restype = wintypes.HANDLE
    create.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT.
    handle = create(str(path), 0x80000000, share, None, 3, 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        raise
    return os.fdopen(fd, "rb")


def _verified_program(root: Path, locks: ExitStack) -> Path:
    _require_directory(root)
    _require_directory(root / "Portal")
    if any(item.name not in _ALLOWED for item in root.iterdir()):
        raise ValueError("Unexpected file beside studio launcher")
    pages = {item.name for item in (root / "Portal").iterdir()}
    if pages == set(_PAGES):
        files = _FILES
        pins = {
            CANOPY_ACTIVE_SHA256,
            _JOINTS_SHA256,
            _DESKS_SHA256,
            _VISTA_SHA256,
            _HORIZON_SHA256,
            _QUALITY_SHA256,
            _KESTREL_060_SHA256,
            _KESTREL_INTERIOR_SHA256,
            _KESTREL_FLIGHT_SHA256,
            _KESTREL_UHD_SHA256,
            _KESTREL_SHA256,
            _STUDIO_SHA256,
            _ESTUARY_SHA256,
            _SHADERS_SHA256,
            _ARRIVAL_SHA256,
        }
    elif pages == set(_PAGES) - {"redwood.jpg"}:
        files, pins = _PREVIOUS_FILES, _PREVIOUS_STATIONS
    else:
        raise ValueError("Unexpected studio player resources")
    rows = []
    for name in (".canopy-station", *files):
        path = root / name
        before = path.lstat()
        limit = (32 if name == _LAUNCHER else 1) * 1024 * 1024
        if (
            _linked(before)
            or not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or not 0 < before.st_size <= limit
        ):
            raise ValueError("Invalid studio file")
        stream = locks.enter_context(_open_shared_read(path))
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise ValueError("Studio file changed")
        if name == ".canopy-station":
            if stream.read(16) != b"dodaios-canopy":
                raise ValueError("Unmanaged studio directory")
        else:
            checksum = hashlib.sha256()
            while block := stream.read(1024 * 1024):
                checksum.update(block)
            rows.append(name + " " + checksum.hexdigest())
        if not os.path.samestat(before, path.lstat()):
            raise ValueError("Studio component replaced")
    if hashlib.sha256("\n".join(rows).encode("ascii")).hexdigest() not in pins:
        raise ValueError("Unrecognized studio release")
    _require_directory(root)
    return root / _LAUNCHER


def _environment(platform: str) -> dict[str, str]:
    # Do not pass account credentials or PYTHONPATH to the independent
    # process. It locates the per-user workspace through its own marker.
    if platform != "win32":
        desktop = {
            "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "DISPLAY", "XAUTHORITY",
            "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE", "DBUS_SESSION_BUS_ADDRESS",
        }
        return {
            **{key: value for key, value in os.environ.items() if key in desktop},
            "PATH": os.defpath,
            "PYINSTALLER_RESET_ENVIRONMENT": "1",
            _ARRIVAL: "1",
        }
    names = {
        "APPDATA",
        "LOCALAPPDATA",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "TEMP",
        "TMP",
        "SYSTEMROOT",
        "WINDIR",
        "SYSTEMDRIVE",
        "OS",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMW6432",
        "PUBLIC",
        "COMMONPROGRAMFILES",
        "USERNAME",
        "COMPUTERNAME",
        "USERDOMAIN",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in names}
    system = os.environ.get("SystemRoot")
    if system:
        env["PATH"] = str(Path(system) / "System32") + os.pathsep + system
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    env[_ARRIVAL] = "1"
    return env


def _answers() -> bool:
    """A station that outlived the app must not be started a second time."""
    with socket.socket() as probe:
        probe.settimeout(0.05)
        return probe.connect_ex(("127.0.0.1", _PORT)) == 0


def start_installed_studio(platform: str) -> None:
    """Start only a verified station. Never execute an installer."""
    global _process
    with _LOCK, ExitStack() as locks:
        if (_process is not None and _process.poll() is None) or _answers():
            return
        if platform == "win32":
            local = user_dirs.real_local_app_data()
            if not local:
                raise ValueError("Unavailable local app folder")
            program = _verified_program(Path(local) / "Dodaios" / "Canopy" / "Station", locks)
        else:
            from dodaios.ui.web.canopy_unix import verified_program

            program = verified_program(platform)
        _process = subprocess.Popen(
            [str(program), "--no-open"],
            cwd=program.parent,
            env=_environment(platform),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
