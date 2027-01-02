"""Read the two Git trees named by a persisted chat receipt and record actual edits."""

from __future__ import annotations

import json
import re
import stat
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from dodaios.core.git_safe import passive_git, reshaped
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

from . import git_ops
from .secret_paths import LOCAL_SECRET_PATTERNS, is_secret_name
from .turn_changes import MAX_BYTES, Change, ChangeError, validate
from .turn_checkpoints import _git, _repo_root, checkpoint_ref_for, left_out_files, workspace_id

_MAX_TOTAL = 2 * 1024 * 1024
_OID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")


def _raw(root: Path, args: list[str], data: bytes = b"") -> bytes:
    # Batch I/O carries NUL paths, arbitrary blob bytes and exact line endings.
    argv, env = passive_git(root, args)
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    result = subprocess.run(
        argv,
        cwd=root,
        env=env,
        input=data,
        capture_output=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
        timeout=30,
        check=False,
    )
    if args[0] == "check-ignore" and result.returncode == 1:
        return b""  # No paths matched.
    if result.returncode:
        raise ChangeError("history")
    return result.stdout


def _blobs(root: Path, ids: list[str], limit: int) -> dict[str, bytes]:
    """Bound the batch by object size before asking Git for any contents."""
    if not ids:
        return {}
    query = "".join(oid + "\n" for oid in ids).encode()
    sizes = _raw(root, ["cat-file", "--batch-check"], query)
    wanted: list[str] = []
    remaining = max(_MAX_TOTAL, limit)
    for row in sizes.decode("ascii").splitlines():
        oid, kind, size = row.split()
        if kind == "blob" and int(size) <= min(remaining, limit):
            remaining -= int(size)
            wanted.append(oid)
    if not wanted:
        return {}
    query = "".join(oid + "\n" for oid in wanted).encode()
    raw = _raw(root, ["cat-file", "--batch"], query)
    result = {}
    pos = 0
    for oid in wanted:
        start = raw.index(b"\n", pos) + 1
        end = start + int(raw[pos:start].split()[-1])
        result[oid] = raw[start:end]
        pos = end + 1
    return result


def safe_path(root: Path, folder: Path, name: str) -> Path:
    parts = name.split("/")
    if (
        any(part.rstrip(" .").casefold() in {"", ".git"} for part in parts)
        or any(c in name for c in ("\\", ":", "\n", "\r", "\0", "\ufffd"))
        or is_secret_name(name, LOCAL_SECRET_PATTERNS)
    ):
        raise ChangeError("unsupported")
    path = root.joinpath(*parts)
    if not path.is_relative_to(folder) or path == folder:
        raise ChangeError("unsupported")
    # Reject symlinks, junctions and linked files, even when they point inside the repo.
    parent = root
    for part in parts:
        parent /= part
        try:
            info = parent.lstat()
        except FileNotFoundError:  # A deleted leaf can be restored under an existing parent.
            break
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ChangeError("unsupported")
        if parent != path and (parent / ".git").exists():
            raise ChangeError("unsupported")
        if parent == path and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise ChangeError("unsupported")
    if path.resolve() != path or not path.parent.is_dir():
        raise ChangeError("unsupported")
    return path


def _text(oid: str, blobs: dict[str, bytes]) -> str | None:
    if not oid.strip("0"):
        return None
    if oid not in blobs:
        raise ChangeError("unsupported")
    text = validate(blobs[oid].decode("utf-8"))
    if text.startswith("version https://git-lfs.github.com/spec/"):
        raise ChangeError("unsupported")
    return text


def _crlf_paths(root: Path, deleted: list[str]) -> set[str]:
    """A missing file has no live EOL example. Respect checkout policy without smudge."""
    if not deleted:
        return set()
    default = git_ops._run(["config", "--get", "core.autocrlf"], root).stdout.strip() == "true"
    attrs = (
        _raw(
            root,
            ["check-attr", "-z", "--stdin", "text", "eol"],
            b"".join(path.encode() + b"\0" for path in deleted),
        )
        .decode()
        .split("\0")
    )
    result = set()
    for i in range(0, len(attrs) - 1, 6):
        path, _, text, _, _, eol = attrs[i : i + 6]
        if text != "unset" and (eol == "crlf" or (eol == "unspecified" and default)):
            result.add(path)
    return result


def ignored_paths(root: Path, paths: list[str]) -> set[str]:
    """An untracked file may have become private since the turn was captured."""
    if not paths:
        return set()
    names = b"".join(name.encode() + b"\0" for name in paths)
    raw = _raw(root, ["check-ignore", "-z", "--stdin"], names)
    return {name.decode() for name in raw.split(b"\0") if name}


def _eligible_files(
    root: Path, folder: Path, records: list[bytes]
) -> list[tuple[str, str, str, int, bool]]:
    changes = []
    for meta, name in zip(records[::2], records[1::2], strict=True):
        left, right, old, new, _ = meta[1:].decode("ascii").split()
        path = name.decode("utf-8", "replace")
        modes = {left, right} - {"000000"}
        mode = 0o755 if "100755" in modes else 0o644
        blocked = len(modes) != 1 or not modes <= {"100644", "100755"}
        if not blocked:
            try:
                safe_path(root, folder, path)
            except (ChangeError, OSError):  # Keep the path visible but never load its contents.
                blocked = True
        changes.append((path, old, new, mode, blocked))
    ignored = ignored_paths(root, [path for path, *_, blocked in changes if not blocked])
    return [
        (path, old, new, mode, blocked or path in ignored)
        for path, old, new, mode, blocked in changes
    ]


def _read_turn(root: Path, folder: Path, before: str, commit: str) -> list[Change]:
    raw = _raw(
        root,
        [
            "diff-tree",
            "-r",
            "--raw",
            "--no-commit-id",
            "--no-renames",
            "--no-abbrev",
            "--no-ext-diff",
            "--no-textconv",
            "-z",
            before,
            commit,
            "--",
            ":(literal)" + folder.relative_to(root).as_posix() if folder != root else ".",
        ],
    )
    records = raw.rstrip(b"\0").split(b"\0") if raw else []
    if len(records) > 400:
        raise ChangeError("unsupported")
    changes = _eligible_files(root, folder, records)
    objects = dict.fromkeys(
        oid
        for _, old, new, _, blocked in changes
        if not blocked
        for oid in (old, new)
        if oid.strip("0")
    )
    blobs = _blobs(root, list(objects), MAX_BYTES)
    crlf = _crlf_paths(root, [path for path, _, new, _, _ in changes if not new.strip("0")])
    # A text that is not the one the person had must not get back as if it was.
    other = left_out_files(root, commit) | reshaped(root, [path for path, *_ in changes], before)
    files = []
    for path, old, new, mode, blocked in changes:
        try:
            if blocked or path in other:
                raise ChangeError("unsupported")
            previous = _text(old, blobs)
            if path in crlf and previous and "\r" not in previous:
                previous = previous.replace("\n", "\r\n")
            files.append(Change(path, previous, _text(new, blobs), mode))
        except (ChangeError, UnicodeError, OSError):  # Report this file as blocked in the diff.
            files.append(Change(path, None, None, blocked=True))
    return files


@dataclass
class History:
    root: Path
    folder: Path
    commit: str
    prefix: str
    source: str
    redo: bool
    actions: list[dict[str, Any]]
    changes: list[Change]

    def save(self, changes: list[Change]) -> str:
        # Store only the applied delta's endpoints, including manual resolutions.
        raw = json.dumps([asdict(item) for item in changes], ensure_ascii=False).encode()
        if len(raw) > _MAX_TOTAL * 4:
            raise ChangeError("unsupported")
        oid = _raw(self.root, ["hash-object", "-w", "--stdin"], raw).decode().strip()
        name = f"{time.time_ns()}-{int(not self.redo)}"
        _git(["update-ref", self.prefix + name, oid, ""], self.root)
        return name


def history(
    cwd: str, session_id: str, turn_id: str, receipt: dict[str, Any], source: str
) -> History:
    root = _repo_root(cwd)
    folder = Path(cwd).resolve()
    before = str(receipt.get("before", ""))
    commit = str(receipt.get("commit", ""))
    if (
        not root
        or not _OID.fullmatch(before)
        or not _OID.fullmatch(commit)
        or receipt.get("workspace") != workspace_id(folder)
        or receipt.get("ref") != checkpoint_ref_for(session_id, turn_id)
    ):
        raise ChangeError("history")
    root = root.resolve()
    changes = _read_turn(root, folder, before, commit)
    prefix = f"refs/dodaios/edits/{commit}/"
    refs = _git(
        ["for-each-ref", "--sort=-refname", "--format=%(refname) %(objectname)", prefix], root
    )
    actions = []
    redo = False
    found = source == "turn"
    for row in refs.splitlines():
        ref, oid = row.split()
        name = ref.removeprefix(prefix)
        if not re.fullmatch(r"\d{19}-[01]", name):
            continue
        actions.append({"id": name, "redo": name.endswith("-1"), "time": int(name[:13])})
        if source == name:
            data = _blobs(root, [oid], _MAX_TOTAL * 4)
            if oid not in data:
                raise ChangeError("history")
            allowed = {file.path for file in changes if not file.blocked}
            changes = [Change(**item) for item in json.loads(data[oid])]
            if any(file.path not in allowed for file in changes):
                raise ChangeError("history")
            redo = name.endswith("-1")
            found = True
    if not found:
        raise ChangeError("history")
    return History(root, folder, commit, prefix, source, redo, actions, changes)
