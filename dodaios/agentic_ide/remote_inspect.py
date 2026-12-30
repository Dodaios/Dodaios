"""Bounded, read-only inspection of a pane or thread's managed SSH copy."""

from __future__ import annotations

import asyncio
import re
import shlex
from pathlib import PurePosixPath
from typing import Any, Literal, TypedDict

from dodaios.agentic_ide.remote import REMOTE_ROOT, SERVER_GIT
from dodaios.agentic_ide.secret_paths import (
    LOCAL_SECRET_PATTERNS,
    SECRET_DIRS,
    is_secret_name,
)
from dodaios.computers.remote_terminal import SshPtyPool

_LIMIT = 128 * 1024
_ENTRIES = 500
Mode = Literal["list", "file", "changes"]


class _Entry(TypedDict):
    name: str
    directory: bool


def _allowed(path: str, *, directory: bool = False) -> bool:
    return all(
        part.casefold() not in {"", ".", "..", ".git"}
        and not part.endswith((" ", "."))
        and not re.search(r"[\\:\x00-\x1f]", part)
        for part in path.split("/")
    ) and not is_secret_name(f"{path}/" if directory else path)


async def _list_entries(sftp: Any, current: PurePosixPath, path: str) -> dict[str, Any]:
    from asyncssh import FILEXFER_TYPE_DIRECTORY, FILEXFER_TYPE_REGULAR

    rows: list[_Entry] = []
    async for entry in sftp.scandir(str(current)):
        if entry.attrs.type not in {FILEXFER_TYPE_DIRECTORY, FILEXFER_TYPE_REGULAR}:
            continue
        directory = entry.attrs.type == FILEXFER_TYPE_DIRECTORY
        if (
            not isinstance(entry.filename, str)
            or "/" in entry.filename
            or not _allowed(
                f"{path}/{entry.filename}" if path else entry.filename, directory=directory
            )
        ):
            continue
        rows.append({"name": entry.filename, "directory": directory})
        if len(rows) > _ENTRIES:
            break
    rows.sort(key=lambda row: (not row["directory"], row["name"].casefold()))
    return {"entries": rows[:_ENTRIES], "truncated": len(rows) > _ENTRIES}


async def _read_entry(
    sftp: Any,
    pool: SshPtyPool,
    base: PurePosixPath,
    root: PurePosixPath,
    mode: Mode,
    parts: list[str],
    path: str,
) -> dict[str, Any] | None:
    from asyncssh import FILEXFER_TYPE_DIRECTORY, FILEXFER_TYPE_REGULAR

    current = PurePosixPath(await pool.sftp_path(str(base)))
    if (await sftp.lstat(str(current))).type != FILEXFER_TYPE_DIRECTORY:
        raise ValueError("Invalid workspace root")
    for part in (*root.relative_to(base).parts, *parts):
        current /= part
        attrs = await sftp.lstat(str(current))
        if attrs.type != FILEXFER_TYPE_DIRECTORY and not (
            mode == "file"
            and attrs.type == FILEXFER_TYPE_REGULAR
            and current == PurePosixPath(await pool.sftp_path(str(root))) / path
        ):
            raise ValueError("Not a workspace file")
    if mode == "list":
        return await _list_entries(sftp, current, path)
    if mode == "file":
        if not parts or attrs.type != FILEXFER_TYPE_REGULAR:
            raise ValueError("Choose a regular file")
        async with sftp.open(str(current), "rb") as handle:
            data = await handle.read(_LIMIT + 1)
        if not isinstance(data, bytes) or b"\x00" in data:
            raise ValueError("Binary preview unavailable")
        return {
            "text": data[:_LIMIT].decode("utf-8", "replace"),
            "truncated": len(data) > _LIMIT,
        }
    return None


async def inspect_copy(
    pool: SshPtyPool,
    folder: str,
    mode: Mode,
    path: str = "",
    snapshot: str = "",
) -> dict[str, Any]:
    """The client supplies relative names only. Reject symlinks and special files."""
    parts = path.split("/") if path else []
    if (
        len(parts) > 64
        or (path and not _allowed(path, directory=mode == "list"))
        or (mode == "changes" and path)
    ):
        raise ValueError("Invalid relative path")
    async with asyncio.timeout(20):
        base = PurePosixPath(await pool.home()) / REMOTE_ROOT
        root = PurePosixPath(folder)
        if base not in root.parents or ".." in root.parts:
            raise ValueError("Unknown remote copy")
        connection = await pool.connection()
        async with connection.conn.start_sftp_client() as sftp:
            result = await _read_entry(sftp, pool, base, root, mode, parts, path)
        if result is not None:
            return result
        return await _changes(pool, folder, snapshot)


def _without_secrets(text: str) -> str:
    """The name rule on what the server sent: a pathspec cannot say all of it.

    Of a file only the longer list names (``docker.env``) the name stays, without its
    text: the person who reviews the work sees that it was changed.
    """
    kept: list[str] = []
    hidden = in_diff = False
    for line in text.split("\n"):  # a line of a file never starts a header: it has a sign first
        name = None
        if line.startswith("diff --git "):
            in_diff = True
            both = line.removeprefix("diff --git ")  # the same name twice: a/x b/x
            name = both[: len(both) // 2].strip('"')[2:]
        elif not in_diff and not line.startswith("## "):
            name = line[3:].rpartition(" -> ")[2].strip('"')
        if name is not None:
            hidden = is_secret_name(name)
        if not hidden or name and not is_secret_name(name, LOCAL_SECRET_PATTERNS):
            kept.append(line)
    return "\n".join(kept)


async def _changes(pool: SshPtyPool, folder: str, snapshot: str) -> dict[str, Any]:
    # An agent can commit as it works. Diff against the uploaded snapshot,
    # including those commits, staged changes and the current working tree.
    ref = snapshot if re.fullmatch(r"[a-f0-9]{40,64}", snapshot) else "refs/jarvis/uploaded"
    exclusions = shlex.join(
        f":(exclude,icase,glob)**/{pattern}"
        for pattern in (*LOCAL_SECRET_PATTERNS, *(f"{folder}/**" for folder in SECRET_DIRS))
    )
    script = (
        f"{SERVER_GIT}cd {shlex.quote(folder)} || exit 1\n"
        "export GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0\n"
        f"git rev-parse --verify {ref} >/dev/null 2>&1 || exit 1\n"
        f"git status --short --branch -- . {exclusions} "
        "| head -c 16384\n"
        "echo\n"  # a list cut short must not run into the first file's header
        f"git diff --no-ext-diff --no-textconv --no-color {ref} "
        "--no-renames --src-prefix=a/ --dst-prefix=b/ "
        f"--submodule=short -- . {exclusions} | head -c {_LIMIT + 1}\n"
    )
    code, out, _ = await pool.run(script, timeout_s=15)
    if code:
        raise ValueError("No Git snapshot")
    return {"text": _without_secrets(out[:_LIMIT]), "truncated": len(out) > _LIMIT}
