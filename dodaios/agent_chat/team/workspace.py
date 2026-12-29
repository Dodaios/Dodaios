"""What changed in the team's folder, read with git and without touching it.

A snapshot is the tree id of the whole working tree (tracked and untracked
files, ignore rules respected), written through a throwaway index so the
person's own index, refs and files stay exactly as they are. The only trace
is unreferenced objects in the repository's object store, which git's own
housekeeping removes. Two snapshots
give the diff the reviewers read, and tell whether a phase that must not
change files did. For an edited file behind a filter that must not run here
the tree holds what was last staged and a note with the size and time of the edit.

Outside a git repository there is no snapshot: the caller says so in the
thread and the reviewers read the files themselves.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from dodaios.core.git_safe import (
    all_but_args,
    keep_whole,
    last_staged,
    leave_out,
    object_texts,
    passive_git,
    unchecked_edits,
    unchecked_files,
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

__all__ = ["Change", "GitWorkspace"]

_TIMEOUT_S = 120


@dataclass(frozen=True, slots=True)
class Change:
    files: tuple[str, ...]
    stat: str
    patch: str
    truncated: bool


def _git(
    cwd: str,
    *args: str,
    env: dict[str, str] | None = None,
    stdin: str | None = None,
    fine: tuple[int, ...] = (0,),
) -> str | None:
    try:
        argv, child = passive_git(cwd, args, env=env)
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            argv,
            input=stdin,
            capture_output=True,
            encoding="utf-8",
            errors="surrogateescape" if stdin else "replace",
            timeout=_TIMEOUT_S,
            env=child,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.info("team thread: git %s failed in %s: %s", args[0] if args else "", cwd, exc)
        return None
    if done.returncode != 0:  # also for one it can go on with: git says which file it left
        log.info(
            "team thread: git %s exited %s: %s",
            args[0],
            done.returncode,
            (done.stderr or "").strip()[:300],
        )
    return done.stdout if done.returncode in fine else None


def _note(size: int, written: int) -> str:
    seconds, rest = divmod(written, 10**9)
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(seconds))
    return (
        "Not shown: a content filter that only this repository defines keeps the text back.\n"
        f"The file has {size} bytes and was written at {when}.{rest:09d} UTC.\n"
    )


def _note_edits(
    cwd: str, scratch: Path, env: dict[str, str], edits: dict[str, tuple[int, int]]
) -> bool:
    """Add a note to each edited file a snapshot leaves out; whether that worked.

    Its text must not be stored, but whoever compares two snapshots has to see that it was
    written in between. The last staged text comes first: without it a diff would show every
    line of the file as deleted.
    """
    staged = last_staged(cwd, edits, env)
    listed, modes = "", []
    for number, (name, edit) in enumerate(edits.items()):
        mode, text = staged.get(name, ("100644", None))
        text = text or b""
        if text and not text.endswith(b"\n"):
            text += b"\n"
        note = scratch / f"note-{number}"
        note.write_bytes(text + _note(*edit).encode())
        listed += f"{note}\n"
        modes.append(mode)
    blobs = _git(cwd, "hash-object", "--no-filters", "-w", "--stdin-paths", stdin=listed)
    if blobs is None:
        return False
    entries = "".join(
        f"{mode} {blob}\t{name}\0"
        for mode, blob, name in zip(modes, blobs.split(), edits, strict=True)
    )
    return _git(cwd, "update-index", "-z", "--index-info", env=env, stdin=entries) is not None


def _as_noted(cwd: str, tree: str, names: list[str]) -> set[str]:
    """Those of ``names`` that are on disk as ``tree`` notes them.

    Nobody wrote such a file since: git looked at it with the filter, or it was committed.
    """
    behind = sorted(name for name in unchecked_files(cwd, names) if "\n" not in name)
    if not behind:
        return set()
    top = (_git(cwd, "rev-parse", "--show-toplevel") or "").rstrip("\r\n")
    same = set()
    for name, text in zip(
        behind, object_texts(cwd, [f"{tree}:{name}" for name in behind]), strict=True
    ):
        now = os.stat(os.path.join(top, name))
        if (text or b"").endswith(_note(now.st_size, now.st_mtime_ns).encode()):
            same.add(name)
    return same


class GitWorkspace:
    """Snapshots and diffs of one folder. Every method blocks; call it off the loop."""

    def snapshot(self, cwd: str, *, notes: bool = True, whole: bool = False) -> str | None:
        """The tree id of the working tree as it is now, or ``None`` without git.

        Without ``notes`` an edited file nobody can check is as it was last staged. The
        caller then has to name it (:func:`unchecked_edits`). ``whole`` is :func:`keep_whole`.
        """
        if (_git(cwd, "rev-parse", "--is-inside-work-tree") or "").strip() != "true":
            return None
        index = (_git(cwd, "rev-parse", "--git-path", "index") or "").strip()
        scratch = tempfile.mkdtemp(prefix="team-thread-index-")
        try:
            temp_index = os.path.join(scratch, "index")
            if index:
                source = Path(index) if os.path.isabs(index) else Path(cwd) / index
                if source.is_file():
                    # Start from the real index: its stat cache spares rehashing the tree.
                    # Keep its time stamp: git re-reads every entry written in the same
                    # second as the index ("racily clean"), and a copy with a later time
                    # would hide a same-size edit made in that second.
                    shutil.copy2(source, temp_index)
            env = {"GIT_INDEX_FILE": temp_index}
            paths: tuple[str, ...] = ()
            hidden = unchecked_files(cwd)
            if shown := leave_out(cwd, hidden, env):
                # Without its filter such a file would go in as it is on disk.
                listed = Path(scratch, "paths")
                listed.write_bytes(os.fsencode("\0".join(shown)))
                paths = (f"--pathspec-from-file={listed}", "--pathspec-file-nul")
            # 1: one entry could not be added, such as a nested repository without a
            # commit. Everything else is in.
            add = [*(keep_whole(cwd, env) if whole else ()), "add", "-A", "--ignore-errors"]
            if _git(cwd, *add, *paths, env=env, fine=(0, 1)) is None:
                return None
            if hidden and notes:
                edits = unchecked_edits(cwd, hidden)
                if edits and not _note_edits(cwd, Path(scratch), env, edits):
                    return None
            tree = (_git(cwd, "write-tree", env=env) or "").strip()
            return tree or None
        except (OSError, subprocess.SubprocessError) as exc:
            log.info("team thread: snapshot of %s failed: %s", cwd, exc)
            return None
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def change(self, cwd: str, base: str, head: str, *, limit: int = 40_000) -> Change:
        """What differs between two snapshots, the patch capped at ``limit`` characters."""
        if base == head:
            return Change((), "", "", False)
        listed = (_git(cwd, "diff", "--name-only", base, head) or "").splitlines()
        names = [line for line in listed if line.strip()]
        paths: list[str] = []
        try:
            if same := _as_noted(cwd, base, names):
                names = [name for name in names if name not in same]
                paths = all_but_args(same)
        except (OSError, subprocess.SubprocessError) as exc:
            log.info("team thread: notes of %s not compared: %s", cwd, exc)
        stat = _git(cwd, "diff", "--stat=120", base, head, *paths) or ""
        patch = _git(cwd, "diff", base, head, *paths) or ""
        truncated = len(patch) > limit
        return Change(
            files=tuple(names),
            stat=stat.strip(),
            patch=patch[:limit],
            truncated=truncated,
        )
