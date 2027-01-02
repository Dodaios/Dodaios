"""Per-turn git checkpoints and safe revert for coding threads.

Each finished coding turn can snapshot the workspace's tracked and untracked
(non-ignored) files into a hidden git commit under
``refs/dodaios/checkpoints/<safe_session_id>/turn-<safe_turn_id>`` using a
private temporary ``GIT_INDEX_FILE`` so the user's staging area and branches
are never touched.

Restoring a checkpoint always saves a safety snapshot under
``refs/dodaios/checkpoints/<safe_session_id>/pre-revert-<ts>`` first, so a
revert can itself be undone.

Adapted from pingdotgg/t3code (MIT License — ``third_party/t3code/LICENSE``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from loguru import logger

from dodaios.core.git_safe import keep_whole, leave_out, printable, stripped

from . import git_ops
from .git_ops import GitError

#: Hidden ref namespace outside ``refs/heads`` so checkpoints never pollute branches.
CHECKPOINT_REF_PREFIX = "refs/dodaios/checkpoints/"
_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
_SUBJECT_MARK = "turn-checkpoint "
_SAFETY_SUBJECT_MARK = "pre-revert-checkpoint "
# Checkpoints are created by the app, also on a machine with no git identity set.
_SNAPSHOT_IDENTITY = {
    "GIT_AUTHOR_NAME": "Dodaios",
    "GIT_AUTHOR_EMAIL": "turn-checkpoints@dodaios.invalid",
    "GIT_COMMITTER_NAME": "Dodaios",
    "GIT_COMMITTER_EMAIL": "turn-checkpoints@dodaios.invalid",
}


@dataclass(slots=True)
class TurnCheckpoint:
    """One per-turn workspace snapshot stored under ``refs/dodaios/checkpoints/``."""

    session_id: str
    turn_id: str
    ref: str
    commit: str
    head: str
    created_at: int
    files_changed: int = 0
    before: str = ""
    workspace: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RestoreResult:
    """Outcome of restoring a workspace to a saved turn checkpoint."""

    ref: str
    safety_ref: str | None
    files_restored: list[str]
    restored_count: int
    #: No snapshot holds their edit: left as they were, or back as last staged if deleted.
    not_restored: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TurnDiffFile:
    """Per-file line addition/deletion counts for a turn-scoped checkpoint diff."""

    path: str
    added: int
    removed: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TurnCheckpointDiff:
    """Unified git diff scoped to a single turn's checkpoint."""

    turn_id: str
    ref: str
    base_ref: str
    files: list[TurnDiffFile]
    patch: str
    truncated: bool = False
    exact: bool = False
    #: Files that may hold an edit, but no snapshot holds their text (:func:`_snapshot`).
    left_out: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _git(
    args: list[str],
    cwd: Path,
    *,
    what: str = "",
    env: dict[str, str] | None = None,
    passive: bool = True,
    stdin: str | None = None,
    errors: str = "replace",
) -> str:
    """Run git like :func:`git_ops._ok`, optionally with extra environment."""
    return git_ops._ok(
        args, cwd, what=what, extra_env=env, passive=passive, stdin=stdin, errors=errors
    )


def safe_ref_segment(text: str, fallback: str = "item") -> str:
    """A git-ref-safe path segment: no ``..``, no slashes, no trailing dot or ``.lock``."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", str(text or "")).strip("-")
    return cleaned or fallback


def checkpoint_ref_for(session_id: str, turn_id: str) -> str:
    """Return the hidden git ref path for a session turn checkpoint."""
    safe_session = safe_ref_segment(session_id, "session")
    safe_turn = safe_ref_segment(turn_id, "turn")
    return f"{CHECKPOINT_REF_PREFIX}{safe_session}/turn-{safe_turn}"


def _repo_root(folder: str | Path) -> Path | None:
    """Return the git repository top-level for ``folder``, or ``None`` for non-git folders."""
    if not folder or not git_ops.git_available():
        return None
    path = Path(folder).expanduser()
    if not path.is_dir():
        return None
    probe = git_ops._run(["rev-parse", "--show-toplevel"], path)
    if probe.returncode != 0:
        return None
    top = probe.stdout.strip()
    return Path(top) if top else None


def _head_commit(repo_root: Path) -> str:
    """Return the current HEAD commit SHA, or ``""`` on an unborn repository."""
    probe = git_ops._run(["rev-parse", "--verify", "HEAD"], repo_root)
    return probe.stdout.strip() if probe.returncode == 0 else ""


def _by_list(paths: list[str], scratch: Path) -> list[str]:
    """The arguments for these pathspecs; a file names them, as they can be many."""
    listed = scratch / "paths"
    listed.write_bytes(os.fsencode("\0".join(paths)))
    return [f"--pathspec-from-file={listed}", "--pathspec-file-nul"]


def _index(repo_root: Path) -> Path:
    return repo_root / _git(["rev-parse", "--git-path", "index"], repo_root).strip()


def _snapshot_tree(repo_root: Path, head: str) -> str:
    """Write the current working tree (tracked + untracked non-ignored) via a temp index."""
    with tempfile.TemporaryDirectory(prefix="turn-checkpoint-") as scratch:
        return _snapshot(repo_root, head, Path(scratch), git_ops.unchecked(repo_root))


def _snapshot(repo_root: Path, head: str, scratch: Path, hidden: set[str]) -> str:
    """:func:`_snapshot_tree` with its index left in ``scratch``.

    A ``hidden`` file stays as it was last staged: the filter only the repository defines
    must not run here, and without it the text that filter keeps back would be stored.
    """
    index_env = {"GIT_INDEX_FILE": str(scratch / "index")}
    # Preserve the index timestamp. Git uses it to recheck same-size edits
    # made within the filesystem's timestamp resolution (racy-clean entries).
    index = _index(repo_root)
    if index.is_file():
        shutil.copy2(index, index_env["GIT_INDEX_FILE"])
    elif head:
        _git(["read-tree", head], repo_root, env=index_env, what="read HEAD into temp index")
    try:
        shown = leave_out(repo_root, hidden, index_env)
        whole = keep_whole(repo_root, index_env)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitError(f"Git could not read the files behind a filter: {exc}") from exc
    _git(
        [*whole, "add", "--all", *(_by_list(shown, scratch) if shown else [])],
        repo_root,
        env=index_env,
        what="stage files into temp index",
    )
    return _git(["write-tree"], repo_root, env=index_env, what="write checkpoint tree").strip()


def _diff_trees(repo_root: Path, left_tree: str, right_tree: str) -> list[str]:
    """Return sorted relative file paths differing between two git trees."""
    out = _git(
        ["diff-tree", "--no-commit-id", "--name-only", "-r", "-z", left_tree, right_tree],
        repo_root,
        what="diff checkpoint trees",
        errors="surrogateescape",
    )
    return sorted(path for path in out.split("\0") if path)


def _files_in_tree(repo_root: Path, tree: str) -> list[str]:
    """Return sorted relative file paths stored in ``tree``."""
    out = _git(
        ["ls-tree", "-r", "-z", "--name-only", tree],
        repo_root,
        what="list checkpoint tree files",
        errors="surrogateescape",
    )
    return sorted(path for path in out.split("\0") if path)


def _stripped(repo_root: Path, names: Iterable[str] | None = None) -> set[str]:
    try:
        return stripped(repo_root, names)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitError(f"Git could not read the content filters: {exc}") from exc


def _commit_tree(
    repo_root: Path, tree: str, head: str, subject: str, touched: Iterable[str] = ()
) -> str:
    """Create a commit object from ``tree`` with optional parent ``head``.

    Its text ends with the files of which ``tree`` lacks text (:func:`_notes`).
    """
    args = ["commit-tree", tree]
    if head:
        args.extend(["-p", head])
    notes = [git_ops.unchecked_edits(repo_root), _stripped(repo_root), touched]
    return _git(
        args,
        repo_root,
        env=_SNAPSHOT_IDENTITY,
        what="commit checkpoint tree",
        # As standard input: one argument has too little room for many names.
        stdin=f"{subject}\n\n{json.dumps([sorted(names) for names in notes])}\n"
        if any(notes)
        else f"{subject}\n",
    ).strip()


def _notes(repo_root: Path, ref: str) -> tuple[set[str], set[str], set[str]]:
    """The files of which the checkpoint ``ref`` has an older text, or none.

    Those that were edited when it was taken, those behind a filter that only strips, and
    those the turn wrote or deleted although no snapshot has what they held before it.
    """
    body = _git(["show", "-s", "--format=%b", ref], repo_root, what="read the checkpoint")
    try:
        edits, behind, touched = json.loads(body) if body.strip() else ((), (), ())
        return set(map(str, edits)), set(map(str, behind)), set(map(str, touched))
    except (TypeError, ValueError):  # a ref written outside this module
        return set(), set(), set()


def left_out_files(repo_root: Path, ref: str) -> set[str]:
    """The files with a change in the turn of ``ref`` that its two trees do not show."""
    edits, _behind, touched = _notes(repo_root, ref)
    return edits | touched


# Only registration and selective writes are serialized. Concurrent runners may
# work in one checkout, but neither can claim the resulting diff as its own.
workspace_lock = threading.Lock()
_active: dict[Path, set[TurnStart]] = {}


def workspace_id(folder: str | Path) -> str:
    return hashlib.sha256(str(Path(folder).resolve()).encode()).hexdigest()


def workspace_busy(root: Path) -> bool:
    return bool(_active.get(root))


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):  # absent is an answer
        return None
    return info.st_size, info.st_mtime_ns


@dataclass(eq=False)
class TurnStart:
    root: Path | None = None
    tree: str = ""
    #: The files of which ``tree`` lacks text, as they were then.
    lacking: dict[str, tuple[int, int] | None] = field(default_factory=dict)
    overlap: bool = False
    closed: bool = False

    def capture(self, folder: str) -> None:
        path = Path(folder).expanduser().resolve()
        if not any((parent / ".git").exists() for parent in (path, *path.parents)):
            return
        root = _repo_root(path)
        if root is None:
            return
        with workspace_lock:
            if self.closed:
                return
            self.root = root.resolve()
            active = _active.setdefault(self.root, set())
            if active:
                for other in active:
                    other.overlap = True
                self.overlap = True
            active.add(self)
        names = git_ops.unchecked_edits(root) | _stripped(root) | _marked(root)
        self.lacking = {name: _stamp(root / name) for name in names}
        self.tree = _snapshot_tree(root, _head_commit(root))

    def close(self) -> None:
        with workspace_lock:
            self.closed = True
            if self.root is not None:
                active = _active.get(self.root)
                if active and self in active:
                    active.remove(self)
                    if not active:
                        del _active[self.root]


def capture_turn_checkpoint(
    folder: str | Path,
    session_id: str,
    turn_id: str,
    start: TurnStart | None = None,
) -> TurnCheckpoint | None:
    """Snapshot ``folder`` after a finished coding turn; returns ``None`` for non-git folders."""
    repo_root = _repo_root(folder)
    if repo_root is None:
        return None
    head = _head_commit(repo_root)
    saved_tree = _snapshot_tree(repo_root, head)
    before = ""
    workspace = ""
    touched: set[str] = set()
    ref = checkpoint_ref_for(session_id, turn_id)
    if start and start.tree and start.root == repo_root.resolve() and not start.overlap:
        before = start.tree
        workspace = workspace_id(folder)
        _git(["update-ref", f"refs/dodaios/turn-bases/{before}", before], repo_root)
        changed = _diff_trees(repo_root, before, saved_tree)
        files_changed = len(changed)
        touched = start.lacking.keys() & changed
        touched |= {n for n, was in start.lacking.items() if _stamp(repo_root / n) != was}
    elif head:
        head_tree = _git(["rev-parse", f"{head}^{{tree}}"], repo_root).strip()
        files_changed = len(_diff_trees(repo_root, head_tree, saved_tree))
    else:
        files_changed = len(_files_in_tree(repo_root, saved_tree))
    subject = _SUBJECT_MARK + json.dumps(
        {
            "session_id": session_id,
            "turn_id": turn_id,
            "files_changed": files_changed,
            "before": before,
            "workspace": workspace,
            "created_at_ns": time.time_ns(),
        },
        ensure_ascii=True,
    )
    commit = _commit_tree(repo_root, saved_tree, head, subject, touched)
    written = _git(["show", "-s", "--format=%ct", commit], repo_root).strip()
    created_at = int(written) if written.isdigit() else int(time.time())
    _git(["update-ref", ref, commit], repo_root, what="save checkpoint ref")
    return TurnCheckpoint(
        session_id=session_id,
        turn_id=turn_id,
        ref=ref,
        commit=commit,
        head=head,
        created_at=created_at,
        files_changed=files_changed,
        before=before,
        workspace=workspace,
    )


def _list_checkpoints_with_ns(repo_root: Path, session_id: str) -> list[tuple[TurnCheckpoint, int]]:
    """Read saved turn checkpoints for ``session_id`` with sub-second ordering timestamps."""
    safe_session = safe_ref_segment(session_id, "session")
    session_prefix = f"{CHECKPOINT_REF_PREFIX}{safe_session}/"
    turn_prefix = f"{session_prefix}turn-"
    listing = git_ops._run(
        [
            "for-each-ref",
            "--sort=-committerdate",
            "--format=%(refname)%09%(objectname)%09%(parent)%09%(committerdate:unix)%09%(contents:subject)",
            session_prefix,
        ],
        repo_root,
    )
    if listing.returncode != 0:
        logger.warning(
            "Turn checkpoints for {} could not be listed: {}",
            repo_root,
            git_ops._reason(listing),
        )
        return []
    entries: list[tuple[TurnCheckpoint, int]] = []
    for line in listing.stdout.splitlines():
        ref, commit, parent, stamp, subject = ([*line.split("\t", 4), "", "", "", ""])[:5]
        if not ref.startswith(turn_prefix) or not subject.startswith(_SUBJECT_MARK):
            continue
        try:
            meta = json.loads(subject[len(_SUBJECT_MARK) :])
        except ValueError:  # a ref written outside this module
            continue
        created_at = int(stamp) if stamp.isdigit() else 0
        raw_ns = meta.get("created_at_ns")
        created_at_ns = int(raw_ns) if isinstance(raw_ns, int) else created_at * 1_000_000_000
        entries.append(
            (
                TurnCheckpoint(
                    session_id=str(meta.get("session_id") or session_id),
                    turn_id=str(meta.get("turn_id") or ref[len(turn_prefix) :]),
                    ref=ref,
                    commit=commit,
                    head=parent.split(" ")[0] if parent else "",
                    created_at=created_at,
                    files_changed=int(meta.get("files_changed") or 0),
                    before=str(meta.get("before") or ""),
                    workspace=str(meta.get("workspace") or ""),
                ),
                created_at_ns,
            )
        )
    return entries


def list_checkpoints(folder: str | Path, session_id: str) -> list[TurnCheckpoint]:
    """List saved turn checkpoints for ``session_id`` in ``folder``, newest first."""
    repo_root = _repo_root(folder)
    if repo_root is None:
        return []
    return [cp for cp, _ns in _list_checkpoints_with_ns(repo_root, session_id)]


def _parse_numstat(output: str) -> list[TurnDiffFile]:
    """Parse ``git diff --no-color --numstat`` lines into :class:`TurnDiffFile` entries."""
    files: list[TurnDiffFile] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        added_raw, removed_raw, path = parts
        added = int(added_raw) if added_raw.isdigit() else 0
        removed = int(removed_raw) if removed_raw.isdigit() else 0
        files.append(TurnDiffFile(path=path, added=added, removed=removed))
    return files


def get_turn_checkpoint_diff(
    folder: str | Path,
    session_id: str,
    turn_id: str,
    *,
    max_chars: int = 80_000,
) -> TurnCheckpointDiff:
    """Use a recorded start tree when available. Legacy turns use the preceding checkpoint.

    If ``turn_id`` is the first checkpoint in the session, diffs against its parent
    commit (``<ref>^``), or Git's empty tree when the checkpoint is a root commit.
    """
    repo_root = _repo_root(folder)
    if repo_root is None:
        raise GitError("Folder is not a git repository.", code="not_repo")
    target_ref = checkpoint_ref_for(session_id, turn_id)
    ordered = sorted(
        _list_checkpoints_with_ns(repo_root, session_id),
        key=lambda item: (item[0].created_at, item[1], item[0].ref),
    )
    target_idx = next(
        (idx for idx, (cp, _ns) in enumerate(ordered) if cp.ref == target_ref),
        None,
    )
    if target_idx is None:
        raise GitError(f"Checkpoint {target_ref!r} was not found.", code="not_found")

    target = ordered[target_idx][0]
    if target.before and re.fullmatch(r"[a-f0-9]{40,64}", target.before):
        base_ref = base_arg = target.before
    elif target_idx > 0:
        base_ref = ordered[target_idx - 1][0].ref
        base_arg = base_ref
    else:
        parent_probe = git_ops._run(["rev-parse", "--verify", f"{target_ref}^"], repo_root)
        if parent_probe.returncode == 0:
            base_ref = f"{target_ref}^"
            base_arg = base_ref
        else:
            base_ref = ""
            base_arg = _EMPTY_TREE

    numstat = _git(
        ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--numstat", base_arg, target_ref],
        repo_root,
        what="stat turn checkpoint diff",
    )
    files = _parse_numstat(numstat)

    patch = _git(
        ["diff", "--no-ext-diff", "--no-textconv", "--no-color", base_arg, target_ref],
        repo_root,
        what="diff turn checkpoint",
    )
    truncated = False
    if max_chars > 0 and len(patch) > max_chars:
        patch = patch[:max_chars]
        truncated = True

    return TurnCheckpointDiff(
        turn_id=turn_id,
        ref=target_ref,
        base_ref=base_ref,
        files=files,
        patch=patch,
        truncated=truncated,
        exact=bool(target.before),
        left_out=printable(left_out_files(repo_root, target_ref)),
    )


def resolve_checkpoint_for_turn(
    folder: str | Path,
    session_id: str,
    turn_id: str,
) -> tuple[str, str] | None:
    """Return ``(checkpoint_ref, parent_head)`` if a checkpoint exists for ``turn_id``.

    ``parent_head`` is the HEAD commit SHA recorded when the checkpoint was taken,
    or ``""`` when the checkpoint was captured on an unborn repository.
    Returns ``None`` if ``folder`` is not a git repo or the checkpoint ref does not exist.
    """
    repo_root = _repo_root(folder)
    if repo_root is None or not turn_id:
        return None
    ref = checkpoint_ref_for(session_id, turn_id)
    probe = git_ops._run(["rev-parse", "--verify", f"{ref}^{{commit}}"], repo_root)
    if probe.returncode != 0:
        return None
    parent_probe = git_ops._run(["rev-parse", "--verify", f"{ref}^"], repo_root)
    parent_head = parent_probe.stdout.strip() if parent_probe.returncode == 0 else ""
    return ref, parent_head


def _resolve_checkpoint_tree(repo_root: Path, ref: str) -> str:
    """Validate ``ref`` belongs to our checkpoint namespace and return its tree SHA."""
    if not ref.startswith(CHECKPOINT_REF_PREFIX):
        raise GitError(f"Ref {ref!r} is not a Dodaios checkpoint ref.", code="invalid")
    probe = git_ops._run(["rev-parse", "--verify", f"{ref}^{{tree}}"], repo_root)
    if probe.returncode != 0:
        raise GitError(f"Checkpoint {ref!r} was not found.", code="not_found")
    return probe.stdout.strip()


def diff_checkpoint_to_head(folder: str | Path, ref: str) -> list[str]:
    """Return files in ``folder`` that would change when restoring ``ref``."""
    repo_root = _repo_root(folder)
    if repo_root is None or not ref.startswith(CHECKPOINT_REF_PREFIX):
        return []
    probe = git_ops._run(["rev-parse", "--verify", f"{ref}^{{tree}}"], repo_root)
    if probe.returncode != 0:
        return []
    target_tree = probe.stdout.strip()
    head = _head_commit(repo_root)
    current_tree = _snapshot_tree(repo_root, head)
    changed = set(_diff_trees(repo_root, current_tree, target_tree))
    return printable(changed - _kept(repo_root, _lacking(repo_root, ref, changed)))


def _lacking(repo_root: Path, ref: str, changed: set[str]) -> set[str]:
    """The files with an edit that ``ref`` or a snapshot of the folder as it is now lacks."""
    edits, behind, _touched = _notes(repo_root, ref)
    lost = _stripped(repo_root, changed) | behind & changed
    return lost | git_ops.unchecked_edits(repo_root) | edits


def _marked(repo_root: Path) -> set[str]:
    """The files marked "assume unchanged": Git shows no edit to them, and no snapshot has one."""
    rows = _git(["ls-files", "-v", "-z"], repo_root, errors="surrogateescape").split("\0")
    return {row[2:] for row in rows if row[:1].islower()}


def _marked_edits(repo_root: Path, scratch: Path) -> set[str]:
    """Those of :func:`_marked` that are not as they were last staged."""
    marked = _marked(repo_root)
    if not marked:
        return set()
    # A copy of its own: an `add` there makes Git trust a file written in the same second.
    index_env = {"GIT_INDEX_FILE": str(scratch / "marked")}
    shutil.copy2(_index(repo_root), index_env["GIT_INDEX_FILE"])
    _git(
        ["update-index", "-z", "--no-assume-unchanged", "--stdin"],
        repo_root,
        env=index_env,
        stdin="\0".join(marked),
        errors="surrogateescape",
    )
    listed = _git(["diff", "--name-only", "-z"], repo_root, env=index_env, errors="surrogateescape")
    return marked.intersection(listed.split("\0"))


def _kept(repo_root: Path, lacking: set[str]) -> set[str]:
    """Those of ``lacking`` that stay as they are: a deleted one is better back as last staged."""
    return {name for name in lacking if os.path.lexists(repo_root / name)}


def _session_segment_from_ref(ref: str) -> str:
    rest = ref[len(CHECKPOINT_REF_PREFIX) :]
    segment = rest.split("/", 1)[0]
    return safe_ref_segment(segment, "session")


def _create_safety_snapshot(
    repo_root: Path, session_segment: str, current_tree: str, head: str
) -> str:
    """Save current workspace state under ``pre-revert-<ts>`` before restoring."""
    ts = int(time.time())
    safety_ref = f"{CHECKPOINT_REF_PREFIX}{session_segment}/pre-revert-{ts}"
    exists = git_ops._run(["rev-parse", "--verify", safety_ref], repo_root)
    if exists.returncode == 0:
        safety_ref = f"{safety_ref}-{secrets.token_hex(2)}"
    subject = _SAFETY_SUBJECT_MARK + json.dumps({"ts": ts}, ensure_ascii=True)
    commit = _commit_tree(repo_root, current_tree, head, subject)
    _git(["update-ref", safety_ref, commit], repo_root, what="save pre-revert safety snapshot")
    return safety_ref


def _is_direct(folder: Path) -> bool:
    return folder.resolve() == folder


def _remove_extra_files(repo_root: Path, rel_paths: list[str]) -> None:
    """Delete files present now but absent from the checkpoint tree, pruning empty dirs."""
    resolved_root = repo_root.resolve()
    for rel in rel_paths:
        target = resolved_root / rel
        if target.is_file() or target.is_symlink():
            target.unlink(missing_ok=True)
            parent = target.parent
            while parent != resolved_root:
                try:
                    parent.rmdir()
                except OSError:  # directory is non-empty or busy
                    break
                parent = parent.parent


def restore_checkpoint(
    folder: str | Path,
    ref: str,
    *,
    create_safety_ref: bool = True,
) -> RestoreResult:
    """Restore tracked and untracked files in ``folder`` to the checkpoint ``ref``.

    A file whose text the checkpoint or the current snapshot lacks (:func:`_snapshot`) stays
    as it is, or comes back as last staged if it was deleted, and the result names it.
    """
    repo_root = _repo_root(folder)
    if repo_root is None:
        raise GitError("Folder is not a git repository.", code="not_repo")
    target_tree = _resolve_checkpoint_tree(repo_root, ref)
    head = _head_commit(repo_root)
    with tempfile.TemporaryDirectory(prefix="turn-checkpoint-") as folder_name:
        scratch = Path(folder_name)
        index_env = {"GIT_INDEX_FILE": str(scratch / "index")}
        current_tree = _snapshot(repo_root, head, scratch, git_ops.unchecked(repo_root))
        changed = set(_diff_trees(repo_root, current_tree, target_tree))
        lacking = _lacking(repo_root, ref, changed) | _marked_edits(repo_root, scratch)
        changed_files = sorted(changed - _kept(repo_root, lacking))

        safety_ref: str | None = None
        if create_safety_ref:
            safety_ref = _create_safety_snapshot(
                repo_root,
                _session_segment_from_ref(ref),
                current_tree,
                head,
            )

        saved = set(_files_in_tree(repo_root, target_tree))
        # Files present in current working tree that do not exist in target checkpoint.
        extra_files = [path for path in changed_files if path not in saved]

        # Restore checkpoint files into the working tree without touching index or HEAD.
        # Only what changed: Git would write over a file marked "assume unchanged" as well.
        paths = [f":(top,literal){name}" for name in changed_files if name in saved]
        # Git reads the rules for filters and line ends once per call: they have to be back first.
        for rules in (True, False):
            part = [path for path in paths if path.endswith(".gitattributes") is rules]
            if part:
                _git(
                    ["restore", f"--source={ref}", "--worktree", *_by_list(part, scratch)],
                    repo_root,
                    env=index_env,
                    what="restore checkpoint files",
                    passive=False,
                )
        # Through a link, back now, a path leads to a file that has to stay.
        root = repo_root.resolve()
        extra_files = [path for path in extra_files if _is_direct((root / path).parent)]
        if extra_files:
            # The checkpoint does not know a file that its rules ignore: it can have been there.
            answer = git_ops._run(
                ["check-ignore", "-z", "--stdin"],
                repo_root,
                extra_env={"GIT_INDEX_FILE": str(scratch / "none")},
                passive=True,
                stdin="\0".join(extra_files),
                errors="surrogateescape",
            )
            if answer.returncode > 1:  # 1: none of them is ignored
                raise GitError(f"Git could not read the ignore rules: {git_ops._reason(answer)}")
            ignored = set(extra_files).intersection(answer.stdout.split("\0"))
            changed_files = [path for path in changed_files if path not in ignored]
            _remove_extra_files(repo_root, [path for path in extra_files if path not in ignored])

    logger.info(
        "Turn checkpoint: restored {} to {} ({} files changed, {} not restored, safety_ref={})",
        repo_root,
        ref,
        len(changed_files),
        len(lacking),
        safety_ref,
    )
    return RestoreResult(
        ref=ref,
        safety_ref=safety_ref,
        files_restored=printable(changed_files),
        restored_count=len(changed_files),
        not_restored=printable(lacking),
    )


__all__ = [
    "CHECKPOINT_REF_PREFIX",
    "RestoreResult",
    "TurnCheckpoint",
    "TurnCheckpointDiff",
    "TurnDiffFile",
    "capture_turn_checkpoint",
    "checkpoint_ref_for",
    "diff_checkpoint_to_head",
    "get_turn_checkpoint_diff",
    "left_out_files",
    "list_checkpoints",
    "resolve_checkpoint_for_turn",
    "restore_checkpoint",
    "safe_ref_segment",
]
