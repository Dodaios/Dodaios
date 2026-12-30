"""Containment helpers for paths built from caller-supplied names.

Routes and stores often join a name that came from a request (an id, a slug,
a file name) onto a directory they own. A name like ``..``, ``..\\x``, an
absolute path or a Windows drive-relative name (``C:x``) would otherwise make
that join land outside the directory. These helpers resolve the joined path
and refuse it unless it stays inside the root.

The check is written as ``os.path.realpath`` followed by a ``startswith`` on
the resolved root so static analysers recognise it as a path sanitiser.
Stdlib only; identical behaviour on Windows, macOS and Linux.
"""

from __future__ import annotations

import os
import re
import stat
import sys
from pathlib import Path

__all__ = [
    "UnsafePathError",
    "contained_path",
    "is_link",
    "is_safe_name",
    "open_new",
    "safe_child",
]

#: One path component: letters, digits, dot, dash, underscore, space. It must
#: start with a letter or digit, so ``.``, ``..`` and hidden names never pass.
_SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\- ]{0,254}")


class UnsafePathError(ValueError):
    """A caller-supplied path would leave the directory it must stay in."""


def is_safe_name(name: str) -> bool:
    """True when *name* is a single, plain path component."""
    return isinstance(name, str) and _SAFE_NAME.fullmatch(name) is not None


def is_link(path: str | os.PathLike[str]) -> bool:
    """Whether *path* itself leads elsewhere: a symlink, or a junction on Windows.

    Anybody can make a junction there, and ``Path.is_symlink`` calls it a folder.
    """
    try:
        info = os.lstat(path)
    except (OSError, ValueError):  # nothing there, as ``Path.is_symlink`` has it
        return False
    junction = 0xA0000003  # stat.IO_REPARSE_TAG_MOUNT_POINT, which only Windows defines
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == junction


def open_new(path: str, flags: int) -> int:
    """The ``opener`` for ``open(path, "xb", opener=open_new)``: a link is a taken name.

    Everywhere else that is what "x" does. Windows follows a link to nowhere and
    creates the file it names, unless told to look at the link itself.
    """
    if sys.platform != "win32":
        return os.open(path, flags, 0o666)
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
    # GENERIC_WRITE, FILE_SHARE_READ | WRITE, CREATE_NEW, FILE_FLAG_OPEN_REPARSE_POINT.
    handle = create(path, 0x40000000, 3, None, 1, 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return msvcrt.open_osfhandle(handle, flags)


def contained_path(root: str | os.PathLike[str], candidate: str | os.PathLike[str]) -> Path:
    """Resolve *candidate* (relative to *root* unless absolute) inside *root*.

    Returns the fully resolved path. Raises :class:`UnsafePathError` when the
    result is not *root* itself or a descendant of it, symlinks included.
    """
    real_root = os.path.realpath(os.fspath(root))
    real_target = os.path.realpath(os.path.join(real_root, os.fspath(candidate)))
    if real_target == real_root:
        # The root itself. Returned from the root's own value, so the result
        # never carries the caller's spelling past this point.
        return Path(real_root)
    prefix = real_root if real_root.endswith(os.sep) else real_root + os.sep
    # One unconditional ``startswith`` guard on the resolved target: a compound
    # condition here would hide the guard from static analysers.
    if not real_target.startswith(prefix):
        raise UnsafePathError(f"path escapes its directory: {os.fspath(candidate)!r}")
    return Path(real_target)


def safe_child(root: str | os.PathLike[str], name: str) -> Path:
    """``root / name`` for a single plain component *name*, contained in *root*.

    Raises :class:`UnsafePathError` when *name* is not a plain component
    (separators, ``..``, drive letters, leading dot) or resolves outside
    *root* (for instance through a symlink).
    """
    if not is_safe_name(name):
        raise UnsafePathError(f"not a plain file name: {name!r}")
    target = contained_path(root, name)
    if target == Path(os.path.realpath(os.fspath(root))):
        raise UnsafePathError(f"not a plain file name: {name!r}")
    return target
