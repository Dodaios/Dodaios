"""Parse a small state file once per change, not once per read.

The sidebar's project tree is built from two JSON files in the per-user data
directory, the project library and the remembered workspaces, and it is asked
for after every workspace switch, on every workspace event and on a poll in
every open window. Parsing both files on each of those reads cost more than
everything else in the answer together, and the answer was almost always the
one already given.

A ``stat`` says whether a file changed without reading it, but only once its
modification time is safely in the past. Two writes inside one timestamp tick
(a coarse kernel clock, a 2-second FAT or network-share stamp) can leave size,
time and, after a rename onto a recycled inode, even the inode unchanged. While
the stamp is that fresh the bytes are compared instead, the way git decides
whether an index entry is "racily clean". The switch path always reads a file
that was written a few milliseconds earlier, so that case is the common one,
not a corner.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, TypeVar

T = TypeVar("T")

#: How old a modification time must be before an unchanged ``stat`` is trusted
#: to mean unchanged bytes. FAT and many network shares stamp to 2 seconds.
SETTLED_AFTER_S = 2.5


@dataclass(frozen=True, slots=True)
class _Read(Generic[T]):
    path: str
    signature: tuple[int, int, int]
    raw: bytes
    value: T
    settled: bool


class FileMemo(Generic[T]):
    """``parse(bytes)`` of one file, redone only when the bytes changed.

    ``parse`` must not raise for bad content: return a value that says so, so a
    damaged file is reported once per change rather than on every read. The
    value is shared between callers and must be treated as read-only.
    """

    def __init__(self, parse: Callable[[bytes], T]) -> None:
        self._parse = parse
        # One immutable record swapped whole, so concurrent readers need no
        # lock: a reader that stores an older record than another only makes
        # the next read compare again, because its signature no longer matches.
        self._last: _Read[T] | None = None

    def read(self, path: str | os.PathLike[str]) -> T:
        """The parsed file. Raises what ``stat`` and ``read`` raise, missing included."""
        key = os.fspath(path)
        stat = os.stat(key)
        signature = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
        last = self._last
        if last is not None and last.path == key and last.settled and last.signature == signature:
            return last.value
        # Read AFTER the stat: bytes newer than the signature only cost one
        # more read next time, while bytes older than it would be kept forever.
        raw = Path(key).read_bytes()
        settled = time.time() - stat.st_mtime >= SETTLED_AFTER_S
        if last is not None and last.path == key and last.raw == raw:
            value = last.value
        else:
            value = self._parse(raw)
        self._last = _Read(key, signature, raw, value, settled)
        return value

    def forget(self) -> None:
        """Drop what was read, so the next read parses again."""
        self._last = None
