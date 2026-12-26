"""Save an explicitly requested viewport PNG, without capturing the desktop."""

from __future__ import annotations

import asyncio
import errno
import os
import secrets
import stat
import struct
import sys
import time
import zlib
from collections.abc import Callable
from pathlib import Path

_SIZES = {(3840, 2160), (2560, 1440), (1920, 1080)}
_MAX_BYTES = 40 * 1024 * 1024
_TIMEOUT = 15.0
_COOLDOWN = 1.0
_POLL = 0.1
_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
_READ = (
    os.O_RDONLY
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_BINARY", 0)
    | getattr(os, "O_NONBLOCK", 0)
)


class PhotoError(RuntimeError):
    """Public errors must never include a filesystem path or encoder output."""

    def __init__(self, code: str):
        self.code = code if code in ("busy", "timeout", "invalid") else "unavailable"
        super().__init__(self.code)


def _xdg_downloads(home: Path) -> Path:
    value = os.environ.get("XDG_DOWNLOAD_DIR")
    if not value:
        # Parse only the conventional quoted assignment. Never source the file.
        config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        try:
            _directory(config)
            path = config / "user-dirs.dirs"
            info = path.lstat()
            if not _plain(info) or info.st_size > 16_384:
                raise PhotoError("unavailable")
            with os.fdopen(os.open(path, _READ), "rb") as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    raise PhotoError("unavailable")
                for line in stream.read(16_384).decode().splitlines():
                    if line.startswith("XDG_DOWNLOAD_DIR="):
                        value = line.partition("=")[2].strip()
                        if len(value) < 3 or value[0] != '"' or value[-1] != '"':
                            raise PhotoError("unavailable")
                        value = value[1:-1]
                        break
        except FileNotFoundError:
            return home / "Downloads"  # No desktop directory preferences.
    if not value:
        return home / "Downloads"
    path = home / value[6:] if value.startswith("$HOME/") else Path(value)
    if path == home:  # The XDG convention for a disabled download directory.
        raise PhotoError("unavailable")
    return path


def _downloads() -> Path:
    if os.name != "nt":
        home = Path.home()
        return home / "Downloads" if sys.platform == "darwin" else _xdg_downloads(home)

    import ctypes
    import uuid

    # FOLDERID_Downloads with KF_FLAG_DONT_VERIFY. Check the returned location
    # ourselves before the first filesystem operation, including redirected homes.
    guid = uuid.UUID("374DE290-123F-4565-9164-39C4925E467B")
    key = (ctypes.c_ubyte * 16).from_buffer_copy(guid.bytes_le)
    target = ctypes.c_wchar_p()
    result = ctypes.windll.shell32.SHGetKnownFolderPath(
        ctypes.byref(key), 0x4000, None, ctypes.byref(target)
    )
    try:
        if result or not target.value:
            raise PhotoError("unavailable")
        return Path(target.value)
    finally:
        if target:
            ctypes.windll.ole32.CoTaskMemFree(target)


def _linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & 0x400
    )


def _directory(path: Path, previous: os.stat_result | None = None) -> os.stat_result:
    if not path.is_absolute() or path.as_posix().startswith("//") or ".." in path.parts:
        raise PhotoError("unavailable")
    if os.name == "nt":
        import ctypes

        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6):
            raise PhotoError("unavailable")
    elif sys.platform == "linux":
        # A local-looking absolute path can still be a mounted network share.
        raw = os.fsencode(path)
        with open("/proc/self/mountinfo", "rb") as mounts:
            for entry in mounts:
                mount, _, rest = entry.partition(b" - ")
                fs = rest.partition(b" ")[0]
                if fs in {
                    b"nfs",
                    b"nfs4",
                    b"cifs",
                    b"smb3",
                    b"9p",
                    b"ceph",
                    b"autofs",
                    b"afs",
                } or fs.startswith(b"fuse."):
                    root = (
                        mount.split()[4]
                        .replace(b"\\040", b" ")
                        .replace(b"\\134", b"\\")
                    )
                    if raw == root or raw.startswith(root.rstrip(b"/") + b"/"):
                        raise PhotoError("unavailable")
    # Work from root to leaf, never traversing a junction to inspect a child.
    for folder in (*reversed(path.parents), path):
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or _linked(info):
            raise PhotoError("unavailable")
        if hasattr(os, "ST_LOCAL") and not os.statvfs(folder).f_flag & os.ST_LOCAL:
            raise PhotoError("unavailable")
    if previous is not None and not os.path.samestat(info, previous):
        raise PhotoError("unavailable")
    return info


def _plain(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and not _linked(info) and info.st_nlink == 1


def _verify(blob: bytes, width: int, height: int) -> None:
    """Validate the renderer's single, non-interlaced RGB/RGBA frame in place."""
    if not 57 <= len(blob) <= _MAX_BYTES or not blob.startswith(_HEADER):
        raise PhotoError("invalid")
    if (
        blob[16:25] != struct.pack(">IIB", width, height, 8)
        or blob[25] not in (2, 6)
        or blob[26:29] != b"\0\0\0"
    ):
        raise PhotoError("invalid")
    stride = 1 + width * (3 if blob[25] == 2 else 4)
    expected = stride * height
    decoder = zlib.decompressobj()
    data = memoryview(blob)
    pos, count = 8, 0
    started = ended = False
    # Bound chunk processing and inflation independently of the encoded size.
    for _ in range(8192):
        if pos + 12 > len(blob):
            break
        length, kind = struct.unpack_from(">I4s", blob, pos)
        end = pos + 8 + length
        if (
            end + 4 > len(blob)
            or zlib.crc32(data[pos + 4 : end]) != struct.unpack_from(">I", blob, end)[0]
        ):
            break
        if kind == b"IDAT":
            if ended:
                break
            started = True
            try:
                block = decoder.decompress(data[pos + 8 : end], expected - count + 1)
            except zlib.error:
                raise PhotoError("invalid") from None
            if (
                decoder.unused_data
                or len(block) > expected - count
                or any(item > 4 for item in block[-count % stride :: stride])
            ):
                break
            count += len(block)
        elif kind == b"IEND":
            if (
                not length
                and end + 4 == len(blob)
                and decoder.eof
                and count == expected
            ):
                return
            break
        elif pos != 8:
            if (
                not kind.isalpha()
                or not kind[:1].islower()
                or kind in (b"acTL", b"fcTL", b"fdAT")
            ):
                break
            ended = started
        pos = end + 4
    raise PhotoError("invalid")


def _save(folder: Path, expected: os.stat_result, blob: bytes) -> str:
    stamp = time.strftime("Canopy-%Y-%m-%d-%H%M%S")
    for index in range(1, 101):
        _directory(folder, expected)
        name = f"{stamp}.png" if index == 1 else f"{stamp} ({index}).png"
        try:
            fd = os.open(
                folder / name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                0o600,
            )
        except FileExistsError:
            continue  # Two captures can share a second. Never replace a file.
        with os.fdopen(fd, "wb") as stream:
            _directory(folder, expected)
            created = os.fstat(stream.fileno())
            if not _plain(created) or not os.path.samestat(
                created, (folder / name).lstat()
            ):
                raise PhotoError("unavailable")
            stream.write(blob)
        return name
    raise PhotoError("unavailable")


class _Request:
    """Only the station creates the directory required for a native rename."""

    def __init__(self, scratch: Path, destination: Path | None):
        self.scratch = _directory(scratch)
        self.destination = destination if destination is not None else _downloads()
        self.target = _directory(self.destination)
        if os.path.samestat(self.scratch, self.target):
            raise PhotoError("unavailable")
        self.key = secrets.token_hex(16)
        self.folder = scratch / self.key
        self.path = self.folder / "frame.png"
        self.owned: os.stat_result | None = None
        self.seen: os.stat_result | None = None
        self.dispatched = False

    def reserve(self) -> None:
        _directory(self.folder.parent, self.scratch)
        self.folder.mkdir(mode=0o700)
        self.owned = self.folder.lstat()
        self._check()
        try:
            self.path.lstat()
        except FileNotFoundError:
            return  # Only an absent name can be claimed by the renderer.
        raise PhotoError("unavailable")

    def _check(self) -> None:
        if self.owned is None:
            raise PhotoError("unavailable")
        _directory(self.folder.parent, self.scratch)
        _directory(self.folder, self.owned)

    def poll(self, width: int, height: int) -> bytes | None:
        self._check()
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return None  # The renderer has not published the frame yet.
        before = self.seen
        if not _plain(info) or (
            before is not None and not os.path.samestat(before, info)
        ):
            if before is None:
                self.seen = info  # Never claim a later replacement during cleanup.
            raise PhotoError("invalid")
        self.seen = info
        if info.st_size > _MAX_BYTES:
            raise PhotoError("invalid")
        if before is None or (before.st_size, before.st_mtime_ns) != (
            info.st_size,
            info.st_mtime_ns,
        ):
            return None  # Let a normal multi-write export settle for one poll.
        try:
            with os.fdopen(os.open(self.path, _READ), "rb") as stream:
                opened = os.fstat(stream.fileno())
                if not _plain(opened) or not os.path.samestat(info, opened):
                    raise PhotoError("invalid")
                blob = stream.read(info.st_size + 1)
        except PermissionError:
            return None  # A Windows writer can still hold an exclusive handle.
        self._check()
        after = self.path.lstat()
        if not _plain(after) or not os.path.samestat(info, after):
            raise PhotoError("invalid")
        if (
            len(blob) != info.st_size
            or after.st_size != info.st_size
            or info.st_mtime_ns != after.st_mtime_ns
        ):
            return None
        _verify(blob, width, height)
        return blob

    def cleanup(self) -> None:
        if self.owned is None:
            return
        try:
            self._check()
            try:
                # Either this removal wins and a late rename cannot publish,
                # or the renderer won and the directory is already nonempty.
                self.folder.rmdir()
                return
            except OSError as error:
                if error.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                    raise
            if not self.dispatched:
                return  # A frame present before dispatch cannot belong to us.
            self._check()
            seen = self.seen or self.path.lstat()
            if not _plain(seen):
                return
            self._check()
            info = self.path.lstat()
            if (
                _plain(info)
                and os.path.samestat(seen, info)
                and info.st_size == seen.st_size
                and info.st_mtime_ns == seen.st_mtime_ns
            ):
                self.path.unlink()
                self._check()
                self.folder.rmdir()
        except (OSError, PhotoError):
            return  # A replaced, locked or missing file is never retried or swept.


async def _worker(action: Callable, *args):
    """Do not race cancellation cleanup against an unfinished filesystem call."""
    operation = asyncio.create_task(asyncio.to_thread(action, *args))
    cancelled = None
    while True:
        try:
            result = await asyncio.shield(operation)
            break
        except asyncio.CancelledError as error:
            if operation.cancelled():
                raise
            cancelled = error
        except Exception:
            if cancelled is not None:
                raise cancelled from None
            raise
    if cancelled is not None:
        raise cancelled
    return result


class Photos:
    def __init__(self, base: Path, *, destination: Path | None = None):
        self._folder = base / "Captures"
        self._destination = destination
        self._lock = asyncio.Lock()
        self._next = 0.0

    @property
    def folder(self) -> Path:
        return self._folder

    def prepare(self) -> bool:
        try:
            _directory(self.folder.parent)
            try:
                self.folder.mkdir(mode=0o700)
            except FileExistsError:
                pass  # Existing directories receive the same checks as new ones.
            _directory(self.folder)
            return True
        except (OSError, PhotoError, ValueError):
            return False

    async def capture(
        self, send: Callable[[dict], None], width: int, height: int
    ) -> dict:
        if (
            type(width) is not int
            or type(height) is not int
            or (width, height) not in _SIZES
        ):
            raise PhotoError("invalid")
        loop = asyncio.get_running_loop()
        if self._lock.locked() or loop.time() < self._next:
            raise PhotoError("busy")
        async with self._lock:
            self._next = loop.time() + _COOLDOWN
            try:
                request = await asyncio.to_thread(
                    _Request, self.folder, self._destination
                )
                try:
                    await _worker(request.reserve)
                    deadline = loop.time() + _TIMEOUT
                    request.dispatched = True
                    send({"type": "photo", "value": request.key})
                    while loop.time() < deadline:
                        blob = await _worker(request.poll, width, height)
                        if blob and loop.time() < deadline:
                            name = await _worker(
                                _save, request.destination, request.target, blob
                            )
                            return {"name": name, "width": width, "height": height}
                        await asyncio.sleep(min(_POLL, deadline - loop.time()))
                    raise PhotoError("timeout")
                finally:
                    await _worker(request.cleanup)
            except PhotoError:
                raise
            except Exception:
                # The renderer transport and OS can include sensitive paths.
                raise PhotoError("unavailable") from None
