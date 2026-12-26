"""Bounded access to a confirmed local export, never a general file browser."""

from __future__ import annotations

from dataclasses import dataclass
import difflib
import hashlib
import os
from pathlib import Path
import stat


@dataclass(frozen=True, slots=True)
class LineWindow:
    """A selected file's previous visible lines, retained only as fingerprints."""

    sequence: int
    at_ms: int
    marks: tuple[bytes, ...] | None
    first: int = 0
    start: int = 0
    end: int = 0

    @staticmethod
    def fingerprint(line: str) -> bytes:
        return hashlib.blake2b(line.encode("utf-8"), digest_size=12).digest()

    def matches(self, index: int, line: str) -> bool:
        return (
            self.marks is not None
            and index < len(self.marks)
            and self.marks[index] == self.fingerprint(line)
        )

    @classmethod
    def observe(cls, previous, rows: list[str], sequence: int, at_ms: int, size: int):
        # A blank position preserves the real line number. Suppressed strings
        # and the hidden ends of long lines never enter the stored history.
        marks = tuple(cls.fingerprint(s) if s else b"" for s in rows)
        if previous and sequence == previous.sequence:
            if previous.at_ms == at_ms and previous.marks == marks:
                return previous
            # A second disk write within the receipt's mtime allowance cannot
            # replace the confirmed pixels until a new receipt arrives.
            return cls(sequence, at_ms, None)
        first = next((i for i, mark in enumerate(marks) if mark), 0)
        if not previous or not previous.marks:
            return cls(sequence, at_ms, marks, first)
        if sequence < previous.sequence or at_ms < previous.at_ms:
            return cls(sequence, at_ms, None)
        old = previous.marks
        if old == marks:
            return cls(sequence, at_ms, marks, previous.first)
        # Trim unchanged prefix and suffix first, so inserting one row near
        # the top never replays the rest of the document as freshly typed.
        left, right, former = 0, len(marks), len(old)
        while left < min(right, former) and marks[left] == old[left]:
            left += 1
        while right > left and former > left and marks[right - 1] == old[former - 1]:
            right -= 1
            former -= 1

        start, end = cls._first_run(old[left:former], marks[left:right], size)
        start += left
        end += left
        # A pure deletion has no new characters. Keep its neighborhood in
        # view with a static cursor and no animation claim.
        focus = start if start < right else left
        context = min(3, size - (end - start))
        first = max(0, min(focus - context, len(marks) - size))
        if start == right:
            return cls(sequence, at_ms, marks, first)
        return cls(sequence, at_ms, marks, first, start - first, end - first)

    @staticmethod
    def _first_run(before, after, size: int) -> tuple[int, int]:
        # Find only the first contiguous run of visible additions. A combined
        # insertion and later substitution can shift untouched context.
        if not before:
            ranges = [(0, len(after))]
        elif len(before) * len(after) <= 100_000:
            ranges = [
                (start, end)
                for kind, _, _, start, end in difflib.SequenceMatcher(
                    None, before, after, autojunk=False
                ).get_opcodes()
                if kind in ("insert", "replace")
            ]
        else:
            # A large rewrite should not run a quadratic alignment on every
            # monitor poll. Animate only lines absent from the previous block.
            known = set(before)
            after = tuple(mark if mark not in known else b"" for mark in after)
            ranges = [(0, len(after))]
        for left, right in ranges:
            start = next((i for i in range(left, right) if after[i]), right)
            if start == right:
                continue
            end = start + 1
            while end < min(start + size, right) and after[end]:
                end += 1
            return start, end
        return len(after), len(after)


def identity(info: os.stat_result):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _ordinary(info: os.stat_result, directory=False):
    return (
        not getattr(info, "st_file_attributes", 0) & 0x400
        and not stat.S_ISLNK(info.st_mode)
        and (
            stat.S_ISDIR(info.st_mode)
            if directory
            else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        )
    )


def read_local(root: Path, relative: str, limit: int, *, since=0, until=0):
    """Read an unchanged, ordinary file on a fixed local path.

    The caller must establish provenance and suffix first. Time bounds are
    milliseconds since the epoch. No directory discovery or recursive scans.
    """
    child = Path(relative)
    if (
        not relative
        or len(relative) > 1024
        or not root.is_absolute()
        or child.is_absolute()
        or child.drive
        or child.root
        or root.drive.startswith("\\\\")
        or ".." in root.parts
        or any(
            p in ("", ".", "..") or ":" in p
            for p in relative.replace("\\", "/").split("/")
        )
        or not relative.isprintable()
    ):
        return None
    if os.name == "nt":
        import ctypes

        if ctypes.windll.kernel32.GetDriveTypeW(root.anchor) not in (2, 3, 6):
            return None
    path = root / child
    try:
        # A check of the final path alone would follow a directory junction.
        chain = []
        for parent in reversed(path.parents):
            info = parent.lstat()
            if not _ordinary(info, True):
                return None
            chain.append((parent, info))
        initial = path.lstat()
        if not _ordinary(initial) or not 0 < initial.st_size <= limit:
            return None
        modified = initial.st_mtime_ns // 1_000_000
        if (since and modified < since) or (until and modified > until):
            return None
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not _ordinary(opened) or identity(initial) != identity(opened):
                return None
            raw = stream.read(initial.st_size + 1)
            final = os.fstat(stream.fileno())
            if (
                len(raw) != initial.st_size
                or not _ordinary(final)
                or identity(initial) != identity(final)
            ):
                return None
        for parent, prior in chain:
            current = parent.lstat()
            if not _ordinary(current, True) or not os.path.samestat(prior, current):
                return None
        after = path.lstat()
        if _ordinary(after) and identity(after) == identity(initial):
            return raw
    except (OSError, ValueError, OverflowError):
        return None  # A renamed, locked, invalid or vanished file is not evidence.
    return None
