"""Verified local installation of the optional Canopy runtime.

The station and the compressed package survive uninstall. The game is first
expanded in a private sibling directory, then moved into place. Nothing from
a previous installation is removed unless it matches the trusted inventory.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import plistlib
import re
import shutil
import stat
import struct
import sys
import sysconfig
import tempfile
import threading
import time
import unicodedata
import uuid
import zipfile
import zlib
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any
from xml.parsers.expat import ExpatError

log = logging.getLogger(__name__)
APP = "dodaios-canopy"
EXE = "Windows/Canopy/Binaries/Win64/Canopy.exe"
# The archive can select a target but never specify a command line. In a Mac
# archive the Xcode-produced root app takes precedence over the staging copy.
EXECUTABLES = {
    "Windows": (EXE,),
    "Linux": ("Linux/Canopy/Binaries/Linux/Canopy",),
    "Mac": (
        "Mac/Canopy.app/Contents/MacOS/Canopy",
        "Mac/Canopy/Binaries/Mac/Canopy.app/Contents/MacOS/Canopy",
    ),
}
_MAC_CPU = {0x01000007: "x86_64", 0x0100000C: "arm64"}
CHUNK = 1024 * 1024
MARKER = ".canopy-release.json"
SEAL = ".verified"
_HEX = re.compile(r"[0-9a-f]{64}")
_VERSION = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,63}")
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\..*)?", re.I)
_RELEASE_PIN: tuple[str, str] | None = None


class InstallError(RuntimeError):
    """Stable error code for the station to translate."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def release_is_bound() -> bool:
    return _RELEASE_PIN is not None


def pin_release(package_sha256: str, manifest_sha256: str) -> None:
    """Called by the frozen entry point with digests bound at build time."""
    global _RELEASE_PIN
    if not _HEX.fullmatch(package_sha256) or not _HEX.fullmatch(manifest_sha256):
        raise InstallError("bad_manifest")
    pin = (package_sha256, manifest_sha256)
    if _RELEASE_PIN is not None and _RELEASE_PIN != pin:
        raise InstallError("wrong_release")
    _RELEASE_PIN = pin


# Portable build inserts a call to pin_release here.


def machine_type() -> str:
    machine = platform.machine().lower()
    # CPython 3.11 can return an empty machine in a sanitized Windows environment.
    # The interpreter build tag still identifies the native executable format.
    if not machine and sys.platform == "win32":
        machine = sysconfig.get_platform().lower().removeprefix("win-")
    return {"amd64": "x86_64", "aarch64": "arm64"}.get(machine, machine)


def host_target() -> str | None:
    machine = machine_type()
    if sys.platform == "darwin" and machine in _MAC_CPU.values():
        return "Mac"
    if machine == "x86_64":
        return {"win32": "Windows", "linux": "Linux"}.get(sys.platform)
    return None


def entrypoint(files: dict[str, Any], target: str) -> str:
    for path in EXECUTABLES.get(target, ()):
        if path in files:
            return path
    raise InstallError("missing_executable")


def _mac_cpus(data: bytes, length: int) -> list[str]:
    # Check thin Mach-O and both universal binary table sizes. Slice offsets
    # must fall in the file, with room for at least one 64-bit Mach-O header.
    if len(data) >= 32 and data[:4] == b"\xcf\xfa\xed\xfe":
        cpu, _, kind = struct.unpack_from("<III", data, 4)
        if cpu in _MAC_CPU and kind == 2:
            return [_MAC_CPU[cpu]]
    if len(data) < 8 or data[:4] not in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
        raise InstallError("wrong_platform")
    stride = 20 if data[3] == 0xBE else 32
    count = int.from_bytes(data[4:8], "big")
    end = 8 + count * stride
    if not 1 <= count <= 16 or len(data) < end:
        raise InstallError("wrong_platform")
    found = set()
    for start in range(8, end, stride):
        cpu, _, offset, size = struct.unpack_from(">IIII" if stride == 20 else ">IIQQ", data, start)
        if offset < end or size < 32 or offset + size > length:
            raise InstallError("wrong_platform")
        if cpu in _MAC_CPU:
            found.add(_MAC_CPU[cpu])
    if not found:
        raise InstallError("wrong_platform")
    return sorted(found)


def native_cpus(target: str, data: bytes, length: int) -> list[str]:
    if target == "Linux" and len(data) >= 64 and data[:7] == b"\x7fELF\x02\x01\x01":
        kind, machine = struct.unpack_from("<HH", data, 16)
        if kind in (2, 3) and machine == 62:
            return ["x86_64"]
    if target == "Mac":
        return _mac_cpus(data, length)
    raise InstallError("wrong_platform")


def check_app_info(data: bytes) -> None:
    if len(data) > CHUNK:
        raise InstallError("bad_manifest")
    try:
        info = plistlib.loads(data)
    except (ValueError, TypeError, plistlib.InvalidFileException, OverflowError, ExpatError) as err:
        raise InstallError("bad_manifest") from err
    if (
        not isinstance(info, dict)
        or info.get("CFBundleExecutable") != "Canopy"
        or info.get("CFBundlePackageType") != "APPL"
    ):
        raise InstallError("bad_manifest")


def app_info(name: str) -> str:
    return str(PurePosixPath(name).parent.parent / "Info.plist")


def check_member(name: str, target: str = "Windows") -> None:
    """Use one unambiguous archive spelling across all supported platforms."""
    parts = name.split("/")
    if target not in EXECUTABLES or len(parts) < 2 or parts[0] not in (target, "Scene"):
        raise InstallError("unsafe_path")
    if parts[0] == "Scene" and not name.lower().endswith(".cny"):
        raise InstallError("unsafe_path")
    for part in parts:
        if (
            not part
            or len(part) > 255
            or part.endswith((" ", "."))
            or re.search(r'[\\:<>"|?*\x00-\x1f]', part)
            or _DEVICE.fullmatch(part)
        ):
            raise InstallError("unsafe_path")


def check_inventory(files: dict[str, Any], target: str = "Windows") -> None:
    seen: set[str] = set()
    for name, item in files.items():
        check_member(name, target)
        key = unicodedata.normalize("NFC", name).casefold()
        if key in seen:
            raise InstallError("duplicate_path")
        seen.add(key)
        if (
            not isinstance(item, dict)
            or type(item.get("size")) is not int
            or item["size"] < 0
            or not isinstance(item.get("sha256"), str)
            or not _HEX.fullmatch(item["sha256"])
            or (
                "executable" in item
                and (
                    target == "Windows"
                    or name.startswith("Scene/")
                    or item["executable"] is not True
                )
            )
        ):
            raise InstallError("bad_manifest")
    for name in seen:
        if any(str(part) in seen for part in PurePosixPath(name).parents):
            raise InstallError("duplicate_path")
    exe = entrypoint(files, target)
    if files[exe]["size"] == 0 or (target != "Windows" and not files[exe].get("executable")):
        raise InstallError("missing_executable")
    if target == "Mac" and not 0 < files.get(app_info(exe), {}).get("size", 0) <= CHUNK:
        raise InstallError("bad_manifest")
    if not any(n.startswith("Scene/") and item["size"] for n, item in files.items()):
        raise InstallError("missing_scene")


def check_aliases(files: dict[str, Any], aliases: dict[str, str], target: str) -> None:
    """Validate Mac framework links outside the ZIP before writing any file.

    Only the usual Versions/Current -> A and Thing -> Versions/Current/Thing
    layouts are supported. A link can never redirect a member extraction.
    """
    if not isinstance(aliases, dict) or (aliases and target != "Mac"):
        raise InstallError("unsafe_path")
    if not aliases:
        return
    occupied = {unicodedata.normalize("NFC", n).casefold() for n in files}
    for name in aliases:
        check_member(name, target)
        key = unicodedata.normalize("NFC", name).casefold()
        if key in occupied or not name.startswith("Mac/"):
            raise InstallError("unsafe_path")
        occupied.add(key)
    for name in occupied:
        if any(str(part) in occupied for part in PurePosixPath(name).parents):
            raise InstallError("unsafe_path")
    for name, value in aliases.items():
        path = PurePosixPath(name)
        if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9._ +/-]+", value):
            raise InstallError("unsafe_path")
        if path.name == "Current" and path.parent.name == "Versions":
            framework = path.parent.parent
            version, suffix = value, ""
        else:
            framework = path.parent
            fields = value.split("/")
            if len(fields) != 3 or fields[0] != "Versions" or fields[2] != path.name:
                raise InstallError("unsafe_path")
            version, suffix = fields[1], "/" + fields[2]
            if version == "Current":
                version = aliases.get(str(framework / "Versions/Current"), "")
        if (
            framework.suffix != ".framework"
            or not isinstance(version, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", version)
            or version.casefold() == "current"
        ):
            raise InstallError("unsafe_path")
        resolved = str(framework / "Versions" / version) + suffix
        if resolved not in files and not any(n.startswith(resolved + "/") for n in files):
            raise InstallError("bad_manifest")


def valid_mode(member: zipfile.ZipInfo, expected: dict[str, Any]) -> bool:
    """Never infer execute permission from an unverified ZIP attribute."""
    permissions = 0o755 if expected.get("executable") else 0o644
    return member.create_system == 3 and member.external_attr >> 16 == stat.S_IFREG | permissions


def _safe_path(path: Path, stop: Path | None = None) -> None:
    """Reject symlinks and Windows junctions, including in ancestors."""
    current = path
    while current != stop:
        try:
            info = current.lstat()
        except FileNotFoundError:
            info = None
        if info and (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400):
            raise InstallError("unsafe_path")
        if current == current.parent:
            break
        current = current.parent


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _rename(source: Path, target: Path) -> None:
    """Windows can briefly hold newly written files open across a directory swap."""
    for delay in (0.04, 0.08, 0.16, 0.32, 0.5, 0.75):
        try:
            source.rename(target)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)
    source.rename(target)


def read_manifest(path: Path, expected: str | None = None) -> dict[str, Any]:
    _safe_path(path)
    if not path.is_file():
        raise InstallError("missing_package")
    if path.stat().st_size > 32 * 1024 * 1024:
        raise InstallError("bad_manifest")
    raw = path.read_bytes()
    if _RELEASE_PIN and hashlib.sha256(raw).hexdigest() != _RELEASE_PIN[1]:
        raise InstallError("wrong_release")
    data = json.loads(raw)
    if (
        not isinstance(data, dict)
        or data.get("app") != APP
        or type(data.get("format")) is not int
        or data["format"] not in (1, 2)
        or not isinstance(data.get("sha256"), str)
        or not _HEX.fullmatch(data["sha256"])
        or not isinstance(data.get("version"), str)
        or not _VERSION.fullmatch(data["version"])
        or type(data.get("bytes")) is not int
        or data["bytes"] <= 0
        or not isinstance(data.get("files"), dict)
    ):
        raise InstallError("bad_manifest")
    if (expected is not None and data["sha256"] != expected) or (
        _RELEASE_PIN and data["sha256"] != _RELEASE_PIN[0]
    ):
        raise InstallError("wrong_release")
    target = data.get("platform", "Windows")
    if not isinstance(target, str) or target not in EXECUTABLES:
        raise InstallError("wrong_platform")
    if data["format"] == 1:
        if target != "Windows" or "architectures" in data or "aliases" in data:
            raise InstallError("bad_manifest")
    else:
        cpus = data.get("architectures")
        if (
            target == "Windows"
            or not isinstance(cpus, list)
            or not cpus
            or any(c not in _MAC_CPU.values() for c in cpus)
            or cpus != sorted(set(cpus))
            or (target == "Linux" and cpus != ["x86_64"])
        ):
            raise InstallError("bad_manifest")
    check_inventory(data["files"], target)
    check_aliases(data["files"], data.get("aliases", {}), target)
    return data


@contextmanager
def _exclusive(path: Path) -> Iterator[None]:
    """The OS releases this lock even when the station exits unexpectedly."""
    _safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise InstallError("busy") from exc
        yield


class Installer:
    """Synchronous disk operations. Run install, verify and uninstall in a worker."""

    def __init__(
        self,
        base: Path | str,
        package: Path | str | None = None,
        *,
        expected_sha256: str | None = None,
    ):
        self.base = Path(base).absolute()
        self.root = self.base / "Runtime"
        self.scene = self.root / "Scene"
        self.package = Path(package).absolute() if package else self.base / "Station" / "Canopy.zip"
        self._lock = threading.Lock()
        self._error = ""
        self._changed = False
        self._data: dict[str, Any] = {}
        self.platform = host_target()
        self.binary = EXECUTABLES.get(self.platform, (EXE,))[0]
        try:
            data = read_manifest(self.package.with_name("package.json"), expected_sha256)
            target = data.get("platform", "Windows")
            if target != self.platform or (
                target != "Windows" and machine_type() not in data["architectures"]
            ):
                raise InstallError("wrong_platform")
            self.binary = entrypoint(data["files"], target)
            self._data = data
        except InstallError as exc:
            self._error = exc.code
        except (OSError, ValueError, RecursionError):
            self._error = "bad_manifest"
        self.exe = self.root / self.binary
        self.version = self._data.get("version", "0.0.0")
        self._files: dict[str, Any] = self._data.get("files", {})
        self._aliases: dict[str, str] = self._data.get("aliases", {})
        self._total = sum(item["size"] for item in self._files.values())
        self._essentials = [
            self.binary,
            *(name for name in self._files if name.startswith("Scene/")),
        ]
        self._state: dict[str, Any] = {
            "phase": "idle",
            "progress": 0,
            "bytes": 0,
            "error": self._error,
        }

    def _marker(self, root: Path) -> dict[str, str] | None:
        path = root / MARKER
        _safe_path(path)
        if not path.is_file() or path.stat().st_size > 1024:
            return None
        try:
            value = json.loads(path.read_bytes())
        except (ValueError, RecursionError):
            return None
        if (
            isinstance(value, dict)
            and value.get("app") == APP
            and isinstance(value.get("sha256"), str)
            and _HEX.fullmatch(value["sha256"])
            and isinstance(value.get("version"), str)
            and _VERSION.fullmatch(value["version"])
        ):
            return value
        return None

    @property
    def _release(self) -> dict[str, str]:
        return {
            "app": APP,
            "version": self.version,
            "sha256": self._data.get("sha256", ""),
        }

    @property
    def installed(self) -> bool:
        """A cheap readiness check. verify() hashes every file before launch."""
        try:
            if self._error or self._changed or self._marker(self.root) != self._release:
                return False
            for name in self._essentials:
                path = self.root / name
                _safe_path(path, self.root)
                if (
                    not path.is_file()
                    or path.stat().st_size != self._files[name]["size"]
                    or (
                        self._files[name].get("executable")
                        and os.name != "nt"
                        and not os.access(path, os.X_OK)
                    )
                ):
                    return False
            return True
        except (OSError, InstallError):
            return False

    def status(self) -> dict[str, Any]:
        state = self._state.copy()
        installed = self.installed
        if state["phase"] == "idle" and installed:
            state.update(phase="installed", progress=100, bytes=self._total)
        if (
            state["phase"] in ("installed", "idle")
            and not installed
            and (self._changed or state["phase"] == "installed")
        ):
            state.update(phase="error", progress=0, bytes=0, error="runtime_changed")
        return {
            **state,
            "installed": installed,
            "version": self.version,
            "total": self._total,
            "package_bytes": self._data.get("bytes", 0),
        }

    def _progress(self, phase: str, progress: int, done: int = 0, error: str = "") -> None:
        self._state = {
            "phase": phase,
            "progress": progress,
            "bytes": done,
            "error": error,
        }

    def _matches(self, root: Path, name: str) -> bool:
        path = root / name
        _safe_path(path, root)
        item = self._files[name]
        return (
            path.is_file()
            and path.stat().st_size == item["size"]
            and (not item.get("executable") or os.name == "nt" or os.access(path, os.X_OK))
            and _digest(path) == item["sha256"]
        )

    def _all_match(self) -> bool:
        # Hashing releases the interpreter lock. Start with the largest files.
        names = sorted(self._files, key=lambda name: -self._files[name]["size"])
        with ThreadPoolExecutor(4, "canopy-verify") as pool:
            return all(pool.map(lambda name: self._matches(self.root, name), names))

    def _links_match(self, root: Path) -> bool:
        for name, target in self._aliases.items():
            path = root / name
            _safe_path(path.parent, root)
            if not path.is_symlink() or os.readlink(path) != target:
                return False
        return True

    def _native_image(self, root: Path) -> None:
        if self.platform in ("Linux", "Mac"):
            path = root / self.binary
            with path.open("rb") as binary:
                cpus = native_cpus(self.platform, binary.read(1024), path.stat().st_size)
            if cpus != self._data["architectures"] or machine_type() not in cpus:
                raise InstallError("wrong_platform")
            if self.platform == "Mac":
                with (root / app_info(self.binary)).open("rb") as stream:
                    check_app_info(stream.read(CHUNK + 1))

    def _dependencies_clean(self) -> bool:
        for path in self.exe.parent.iterdir():
            if (
                path.suffix.casefold() in {".dll", ".exe", ".pyd", ".dylib", ".so"}
                or ".so." in path.name.casefold()
                or (self.platform != "Windows" and not path.is_dir() and os.access(path, os.X_OK))
            ) and path.relative_to(self.root).as_posix() not in self._files:
                return False
        return True

    def _seal(self) -> str:
        """Describe every installed file by its identity, size and times."""
        digest = hashlib.sha256(self._data["sha256"].encode("ascii"))
        for name in sorted(self._files):
            path = self.root / name
            _safe_path(path, self.root)
            info = path.lstat()
            row = (name, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            digest.update(repr(row).encode("utf-8"))
        return digest.hexdigest()

    def recognized(self) -> bool:
        """Tell in milliseconds whether nothing moved since the last full verify().

        A caller that starts the game on this answer still owes it a verify().
        """
        try:
            seal = self.base / SEAL
            _safe_path(seal)
            return (
                self.installed
                and self._dependencies_clean()
                and self._links_match(self.root)
                and seal.read_text(encoding="ascii") == self._seal()
            )
        except (OSError, ValueError, InstallError):
            return False

    def verify(self) -> bool:
        try:
            if not self.installed:
                return False
            before = self._seal()
            # A foreign library beside the executable can change what starts,
            # even when every expected member still has its original digest.
            self._changed = not (
                self._dependencies_clean() and self._links_match(self.root) and self._all_match()
            )
            if not self._changed:
                self._native_image(self.root)
                (self.base / SEAL).write_text(before, encoding="ascii")
            return not self._changed
        except (OSError, InstallError):
            self._changed = True
            return False

    def _extract(self, stage: Path) -> None:
        _safe_path(self.package)
        if not self.package.is_file():
            raise InstallError("missing_package")
        length = self._data["bytes"]
        if self.package.stat().st_size != length:
            raise InstallError("package_changed")
        if shutil.disk_usage(stage).free < self._total + 16 * CHUNK:
            raise InstallError("disk_space")
        with self.package.open("rb") as stream:
            digest = hashlib.sha256()
            while chunk := stream.read(CHUNK):
                digest.update(chunk)
                self._progress("checking", int(25 * stream.tell() / length))
            if digest.hexdigest() != self._data["sha256"]:
                raise InstallError("package_changed")
            stream.seek(0)
            with zipfile.ZipFile(stream) as archive:
                members = archive.infolist()
                if (
                    len(members) != len(self._files)
                    or {i.filename for i in members} != self._files.keys()
                ):
                    raise InstallError("bad_archive")
                done = 0
                for member in members:
                    name = member.filename
                    expected = self._files[name]
                    if (
                        member.orig_filename != name
                        or member.is_dir()
                        or member.flag_bits & 1
                        or member.file_size != expected["size"]
                        or stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG)
                        or (self.platform != "Windows" and not valid_mode(member, expected))
                    ):
                        raise InstallError("bad_archive")
                    target = stage / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    _safe_path(target, stage)
                    digest = hashlib.sha256()
                    with archive.open(member) as source, target.open("xb") as dest:
                        while chunk := source.read(CHUNK):
                            dest.write(chunk)
                            digest.update(chunk)
                            done += len(chunk)
                            self._progress("extracting", 25 + int(74 * done / self._total), done)
                        if (
                            dest.tell() != expected["size"]
                            or digest.hexdigest() != expected["sha256"]
                        ):
                            raise InstallError("bad_archive")
                    if expected.get("executable"):
                        target.chmod(0o755)
        self._native_image(stage)
        for name, value in self._aliases.items():
            path = stage / name
            _safe_path(path.parent, stage)
            path.symlink_to(value)
        (stage / MARKER).write_text(json.dumps(self._release), encoding="utf-8")

    def _retire(self) -> Path | None:
        """Move the previous tree aside atomically, retaining unowned data."""
        _safe_path(self.root)
        if not self.root.exists():
            return None
        if not self.root.is_dir() or self._marker(self.root) is None:
            raise InstallError("unmanaged_runtime")
        previous = self.base / ("Preserved-" + uuid.uuid4().hex)
        _rename(self.root, previous)
        return previous

    def _prune(self, previous: Path) -> None:
        # A changed release, save files, unknown files, links and edited files
        # stay in Preserved-*. Never recursively delete a user's runtime.
        try:
            if self._marker(previous) != self._release:
                return
            directories = set()
            for name, value in self._aliases.items():
                path = previous / name
                _safe_path(path.parent, previous)
                if path.is_symlink() and os.readlink(path) == value:
                    path.unlink()
            for name in self._files:
                if self._matches(previous, name):
                    path = previous / name
                    path.unlink()
                    directories.update(p for p in path.parents if previous in p.parents)
            (previous / MARKER).unlink()
            for directory in sorted(directories, key=lambda p: len(p.parts), reverse=True):
                if not any(directory.iterdir()):
                    directory.rmdir()
            if not any(previous.iterdir()):
                previous.rmdir()
        except (OSError, InstallError):
            log.warning("Retained previous Canopy files after cleanup", exc_info=True)

    def _install(self) -> None:
        self._progress("checking", 0)
        if self.verify():
            return
        _safe_path(self.root)
        if self.root.exists() and self._marker(self.root) is None:
            raise InstallError("unmanaged_runtime")
        with tempfile.TemporaryDirectory(prefix=".canopy-", dir=self.base) as temp:
            stage = Path(temp) / "Runtime"
            stage.mkdir()
            self._extract(stage)
            previous = self._retire()
            try:
                _rename(stage, self.root)
            except OSError:
                if previous is not None:
                    _rename(previous, self.root)
                raise
            if previous is not None:
                self._prune(previous)

    def _change(self, install: bool) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            raise InstallError("busy")
        try:
            if self._error:
                raise InstallError(self._error)
            with _exclusive(self.base / ".install.lock"):
                if install:
                    self._install()
                    self._changed = False
                    self._progress("installed", 100, self._total)
                else:
                    self._progress("removing", 0)
                    previous = self._retire()
                    if previous is not None:
                        self._prune(previous)
                    self._changed = False
                    self._progress("idle", 0)
                return self.status()
        except InstallError as exc:
            self._progress("error", 0, error=exc.code)
            raise
        except (zipfile.BadZipFile, zlib.error, NotImplementedError, EOFError) as exc:
            self._progress("error", 0, error="bad_archive")
            raise InstallError("bad_archive") from exc
        except OSError as exc:
            self._progress("error", 0, error="io_error")
            raise InstallError("io_error") from exc
        finally:
            self._lock.release()

    def install(self) -> dict[str, Any]:
        return self._change(True)

    def uninstall(self) -> dict[str, Any]:
        return self._change(False)
