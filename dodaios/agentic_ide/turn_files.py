"""The files one finished coding turn changed, whichever way its agent wrote them.

The card under a finished answer used to read the agent's editing calls alone.
Codex and Antigravity name only the file in such a call, and any agent may
write a file with a shell command, so most finished turns showed no card. This
module asks Git instead, once, when the turn has ended:

* files an editing tool named,
* files in the commits the turn's own commands made, and
* files Git reports as changed that were written while one of the turn's shell
  commands ran.

An agent often works in a worktree it made itself, or in another repository
than the one its thread stands in; each checkout it wrote to is read. In a
folder that another running thread shares, the clock alone proves nothing: a
file then counts only when a command of this turn spells out its name, and the
rest is reported as ``partial``.

Both sides of every diff are kept as Git objects, so the card reads the same
after the next edit, after a commit and after the worktree is gone.
"""

from __future__ import annotations

import re
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from loguru import logger

from . import change_authors, git_ops, pane_changes
from .git_changes import FileDiff, _git, _tree_file_diff
from .turn_checkpoints import _git as _git_ok

#: Files one turn's card lists.
MAX_FILES = 200
#: Changed files looked at in one checkout: a folder of build output ends here.
_MAX_DIRTY = 5_000
#: File systems round a time stamp down, and a call is noted just after it began.
_SLACK_MS = 2_000
_OBJECT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


@dataclass(slots=True)
class TurnFile:
    """One changed file. ``path`` is relative to ``folder``, the root of its checkout."""

    path: str
    folder: str
    status: str
    added: int | None
    removed: int | None
    #: The commit or tree before the turn's change, and the one after it.
    base: str
    after: str
    #: Not committed when the turn ended: the next turn's change starts from ``after``.
    pending: bool = False


@dataclass(slots=True)
class TurnFiles:
    files: list[TurnFile] = field(default_factory=list)
    #: Files an editing tool wrote whose change is gone again (full paths).
    undone: list[str] = field(default_factory=list)
    #: Something changed that could not be tied to this turn, or was left out.
    partial: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class _Turn:
    """What the turn's own calls say, read once for all its checkouts."""

    started_ms: int
    #: The files its editing tools wrote, as resolved paths.
    written: set[Path]
    #: When its shell commands ran.
    spans: list[tuple[int, int]]
    #: Everything its shell commands said, lower case.
    commands: str
    commits: pane_changes.CommitRefs

    def ran_at(self, when_ms: int) -> bool:
        return any(start - _SLACK_MS <= when_ms <= end + _SLACK_MS for start, end in self.spans)

    def names(self, path: str) -> bool:
        return path.rsplit("/", 1)[-1].lower() in self.commands


def _read_turn(cwd: Path, events: list[dict[str, Any]]) -> _Turn:
    times = [int(event.get("ts_ms") or 0) for event in events]
    ended = max(times, default=0)
    open_calls: dict[str, int] = {}
    spans: list[tuple[int, int]] = []
    commands: list[str] = []
    for event in events:
        payload = event.get("payload") or {}
        call_id, when = str(payload.get("call_id") or ""), int(event.get("ts_ms") or 0)
        if event.get("kind") == "tool_result" and call_id in open_calls:
            spans.append((open_calls.pop(call_id), when))
        elif event.get("kind") == "tool_call" and pane_changes._SHELL_TOOL.search(
            str(payload.get("name") or "")
        ):
            open_calls[call_id] = when
            commands.append(pane_changes._command_text(payload.get("input")).lower())
    spans.extend((start, ended) for start in open_calls.values())
    written: set[Path] = set()
    for raw in change_authors.write_spans(events):
        path = Path(raw.strip().strip('"')).expanduser()
        written.add((path if path.is_absolute() else cwd / path).resolve(strict=False))
    return _Turn(
        started_ms=min((when for when in times if when), default=0),
        written=written,
        spans=spans,
        commands="\n".join(commands),
        # Ids only from Git's own "[branch id]" line: a turn that lists commits
        # also prints other people's.
        commits=pane_changes.CommitRefs(
            frozenset(pane_changes.confirmed_commit_ids(events)),
            pane_changes.agent_commit_refs(events).subjects,
        ),
    )


def _root_of(folder: Path) -> Path | None:
    """The checkout that holds ``folder``; a folder that is gone is read from its parent."""
    while not folder.is_dir():
        if folder.parent == folder:
            return None
        folder = folder.parent
    found = _git(["rev-parse", "--show-toplevel"], folder)
    if found is None or found.returncode != 0 or not found.stdout.strip():
        return None
    return Path(found.stdout.strip()).resolve(strict=False)


def _roots(cwd: Path, turn: _Turn, events: list[dict[str, Any]]) -> dict[Path, set[str]]:
    """Each checkout the turn may have changed, with the files its tools wrote there.

    The thread's own checkout comes last: a commit that also lives in a
    worktree belongs to the worktree.
    """
    roots: dict[Path, set[str]] = {}
    by_parent: dict[Path, Path | None] = {}
    for path in turn.written:
        if path.parent not in by_parent:
            by_parent[path.parent] = _root_of(path.parent)
        root = by_parent[path.parent]
        if root is not None and path.is_relative_to(root):
            roots.setdefault(root, set()).add(path.relative_to(root).as_posix())
    home = _root_of(cwd)
    if home is not None:
        for _name, tree in pane_changes.agent_worktrees(home, events, cwd):
            roots.setdefault(tree.resolve(strict=False), set())
        roots[home] = roots.pop(home, set())
    return roots


def _dirty(root: Path, only: set[str] | None) -> set[str]:
    """The files Git reports as changed or untracked in the checkout, or those of ``only``."""
    if only is not None and not only:
        return set()
    paths = [] if only is None else sorted(only)[: pane_changes._PATHS_PER_CALL]
    result = _git(
        ["--literal-pathspecs", "status", "--porcelain=v1", "-z", "--no-renames"]
        + ["--untracked-files=all", "--", *paths],
        root,
    )
    records = result.stdout.split("\0") if result and result.returncode == 0 else []
    return {record[3:] for record in records if len(record) > 3}


def _shell_written(root: Path, turn: _Turn, dirty: set[str], shared: bool) -> tuple[set[str], bool]:
    """``(files the turn's commands wrote, whether a likely one was left out)``."""
    found: set[str] = set()
    partial = len(dirty) > _MAX_DIRTY
    for path in sorted(dirty)[:_MAX_DIRTY] if turn.spans else ():
        named = turn.names(path)
        try:
            when = int((root / path).stat().st_mtime * 1000)
        except FileNotFoundError:  # deleted: no time stamp is left, only a command's word for it
            if named:
                found.add(path)
            continue
        except OSError as exc:
            logger.debug("turn files: {} could not be read: {}", path, exc)
            continue
        if not turn.ran_at(when):
            continue
        if named or not shared:
            found.add(path)
        else:
            partial = True
    return found, partial


def _contains(root: Path, commit: str) -> bool:
    result = _git(["merge-base", "--is-ancestor", commit, "HEAD"], root)
    return result is not None and result.returncode == 0


def _ends(root: Path, commits: Mapping[str, int]) -> tuple[str | None, str]:
    """``(the commit before the first of commits, the last of them)``."""
    result = _git(["rev-list", "--topo-order", "--max-count=2000", *commits], root)
    ordered = [
        sha
        for sha in (result.stdout.split() if result and result.returncode == 0 else [])
        if sha in commits
    ]
    if not ordered:
        return None, ""
    parent = _git(["rev-parse", "--verify", "--quiet", f"{ordered[-1]}^"], root)
    if parent is not None and parent.returncode == 0:
        return parent.stdout.strip(), ordered[0]
    return pane_changes._empty_tree(root), ordered[0]


def _ignored(root: Path, paths: set[str]) -> set[str]:
    if not paths:
        return set()
    result = _git(["check-ignore", "-z", "--stdin"], root, stdin="\0".join(sorted(paths)))
    return set(result.stdout.split("\0")) & paths if result and result.returncode == 0 else set()


def _tree_with(root: Path, paths: set[str]) -> str:
    """HEAD's tree with ``paths`` as they are on disk now; the person's index is not touched."""
    with tempfile.TemporaryDirectory(prefix="turn-files-") as scratch:
        env = {"GIT_INDEX_FILE": str(Path(scratch) / "index")}
        has_head = _git(["rev-parse", "--verify", "--quiet", "HEAD"], root)
        if has_head is not None and has_head.returncode == 0:
            _git_ok(["read-tree", "HEAD"], root, env=env, what="read HEAD into temp index")
        for chunk in pane_changes._chunks(sorted(paths)):
            _git_ok(
                ["update-index", "--add", "--remove", "--", *chunk],
                root,
                env=env,
                what="add the turn's files",
            )
        return _git_ok(["write-tree"], root, env=env, what="write the turn's tree").strip()


def _compare(
    root: Path, paths: Iterable[str], bases: Mapping[str, str], base: str, after: str
) -> list[TurnFile]:
    """The files of ``paths`` that differ, each from its own base (``base`` without one)."""
    groups: dict[str, list[str]] = {}
    for path in sorted(paths):
        groups.setdefault(bases.get(path, base), []).append(path)
    files: list[TurnFile] = []
    for left, members in groups.items():
        for chunk in pane_changes._chunks(members):
            status, counts = pane_changes._raw_counts(root, left, chunk, after)
            for path, word in status.items():
                added, removed = counts.get(path, (None, None))
                files.append(TurnFile(path, str(root), word, added, removed, left, after))
    return files


def _keep(root: Path, files: list[TurnFile]) -> None:
    """Hold both sides of the diffs, so Git's clean-up leaves them alone."""
    sides = {side for item in files for side in (item.base, item.after)}
    # NUL ends each field: Windows would turn a line end into two characters.
    refs = "".join(f"update refs/dodaios/turn-files/{oid}\0{oid}\0\0" for oid in sorted(sides))
    kept = _git(["update-ref", "-z", "--stdin"], root, stdin=refs) if refs else None
    if kept is not None and kept.returncode != 0:
        logger.warning("turn files: diffs in {} are not kept: {}", root, kept.stderr.strip())


def _read_checkout(
    root: Path,
    written: set[str],
    turn: _Turn,
    commits: dict[str, int],
    *,
    earlier: Sequence[Mapping[str, Any]],
    own: bool,
    shared: bool,
) -> TurnFiles:
    """What the turn changed in one checkout; ``commits`` are its own that live there."""
    # A note written to a repository no command names (a settings folder under
    # version control) is no reason to walk all of it.
    walk = own or any(form in turn.commands for form in pane_changes._path_forms(root))
    dirty = _dirty(root, None if walk else written)
    by_shell, partial = _shell_written(root, turn, dirty, shared)
    committed = set(pane_changes.commit_files(root, commits))
    paths = {path for path in written | by_shell | committed if not (root / path).is_dir()}
    paths -= _ignored(root, paths)
    generated = pane_changes.generated_paths(root, paths)
    paths -= generated
    # Behind a filter only the repository defines: only a committed version can be compared.
    hidden = git_ops.unchecked(root, paths)
    paths -= hidden - committed
    out = TurnFiles(partial=partial or bool(generated | hidden))
    base = _ends(root, commits)[0] if commits else None
    base = base or pane_changes.session_base(root, turn.started_ms)
    if not paths or not base:
        return out
    # A file an earlier turn left uncommitted: this turn's change starts there.
    held = {
        str(item["path"]): str(item["after"]) if item.get("pending") else ""
        for item in earlier
        if item.get("folder") == str(root)
    }
    bases = {path: tree for path, tree in held.items() if tree and path not in committed}
    out.files = _compare(root, paths, bases, base, _tree_with(root, paths - hidden))
    for item in out.files:
        item.pending = item.path in dirty
    gone = (written & paths) - {item.path for item in out.files}
    out.undone = [str(root / path) for path in sorted(gone)]
    return out


def _homeless(root: Path, commits: dict[str, int], seen: set[str]) -> list[TurnFile]:
    """Files of commits no checkout holds any more: the worktree was removed after landing."""
    base, last = _ends(root, commits) if commits else (None, "")
    paths = set(pane_changes.commit_files(root, commits)) - seen if base else set()
    paths -= pane_changes.generated_paths(root, paths)
    return _compare(root, paths, {}, base, last) if base and paths else []


def turn_files(
    cwd: str | Path,
    events: list[dict[str, Any]],
    *,
    earlier: Sequence[Mapping[str, Any]] = (),
    busy: Sequence[str] = (),
) -> TurnFiles:
    """The files the turn with these tool ``events`` changed.

    ``earlier`` are the files of the thread's turns before it (the stored form
    of :class:`TurnFile`, oldest first); ``busy`` the folders other threads
    work in right now.
    """
    home = Path(cwd).expanduser().resolve(strict=False)
    out = TurnFiles()
    turn = _read_turn(home, events)
    roots = _roots(home, turn, events) if turn.written or turn.spans else {}
    if not roots:
        return out
    own = list(roots)[-1]
    commits = pane_changes.resolve_commits(own, turn.commits, turn.started_ms)
    shared = {_root_of(Path(folder)) for folder in busy}
    for root, written in roots.items():
        mine = {sha: when for sha, when in commits.items() if _contains(root, sha)}
        commits = {sha: when for sha, when in commits.items() if sha not in mine}
        found = _read_checkout(
            root, written, turn, mine, earlier=earlier, own=root == own, shared=root in shared
        )
        _keep(root, found.files)
        out.files += found.files
        out.undone += found.undone
        out.partial |= found.partial
    landed = _homeless(own, commits, {item.path for item in out.files})
    _keep(own, landed)
    out.files += landed
    if len(out.files) > MAX_FILES:
        out.files, out.partial = out.files[:MAX_FILES], True
    return out


def turn_file_diff(cwd: str | Path, item: Mapping[str, Any]) -> FileDiff | None:
    """The change of one stored :class:`TurnFile`; ``None`` when Git no longer has it."""
    base, after = str(item.get("base") or ""), str(item.get("after") or "")
    if not _OBJECT.fullmatch(base) or not _OBJECT.fullmatch(after):
        return None
    # A worktree that was removed left its objects in the repository the thread stands in.
    for folder in (Path(str(item.get("folder") or "")), Path(cwd).expanduser()):
        root = _root_of(folder) if folder.is_absolute() else None
        diff = _tree_file_diff(root, str(item["path"]), base, after) if root else None
        if diff is not None:
            return diff
    return None


__all__ = ["MAX_FILES", "TurnFile", "TurnFiles", "turn_file_diff", "turn_files"]
