"""What the agents changed in a workspace: git status and per-file diffs.

The IDE's Explorer tab shows which files an agent touched and, on a click,
exactly how — removed lines red, added lines green. Everything here is read
through the ``git`` CLI, the one git implementation that is on every machine
that has git at all, and every call is bounded:

* **Workspace-scoped.** A workspace may be a sub-folder of a repository; only
  changes under that folder are reported, with paths relative to it — the same
  paths the file tree uses.
* **Degrades, never raises.** No git, not a repository, a repository without
  commits, a timeout: each comes back as an honest ``available=False`` or an
  empty list, never an exception into a route.
* **Capped.** A repository with thousands of generated files must not turn one
  poll into a multi-megabyte answer; untracked folders stay collapsed the way
  ``git status`` shows them, and lists and diffs are cut with ``truncated``.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from loguru import logger

from dodaios.core.path_guards import validate_repo_relative_path
from dodaios.core.git_safe import passive_git, unchecked_edits, unchecked_files
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.secret_files import is_own_secret_file, names_own_secret

_GIT_TIMEOUT_S = 8.0
#: Put before a `git diff` that prints counts or a patch: it then leaves the index
#: alone instead of refreshing it (which takes the index lock). Not for --raw,
#: --name-status or --name-only, where it would list files that were only touched.
NO_INDEX_REFRESH = ["-c", "diff.autoRefreshIndex=false"]
#: Most changed files reported in one answer.
MAX_CHANGED_FILES = 500
#: Most diff lines returned for one file; the rest is summarised by ``truncated``.
MAX_DIFF_LINES = 4000
#: Untracked text files up to this size have their lines counted and shown.
MAX_UNTRACKED_BYTES = 512 * 1024
#: Most commit ids checked when falling back from a clean working tree.
MAX_LOOKUP_COMMITS = 5
#: Empty-tree ids per repository hash format, for diffing a root commit.
_EMPTY_TREES = {
    "sha1": "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
    "sha256": "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321",
}


@dataclass(slots=True)
class ChangedFile:
    """One changed path, relative to the workspace root."""

    path: str
    #: ``modified`` | ``added`` | ``deleted`` | ``untracked`` | ``conflicted``, or
    #: ``unchecked``: behind a filter of the repository that the app does not run.
    status: str
    added: int | None = None
    removed: int | None = None
    is_directory: bool = False


@dataclass(slots=True)
class WorkspaceChanges:
    available: bool
    branch: str = ""
    files: list[ChangedFile] = field(default_factory=list)
    truncated: bool = False
    #: Why ``available`` is false, in one plain sentence.
    reason: str = ""


@dataclass(slots=True)
class DiffLine:
    #: ``add`` | ``del`` | ``ctx``
    kind: str
    text: str
    old_no: int | None = None
    new_no: int | None = None


@dataclass(slots=True)
class DiffHunk:
    header: str
    lines: list[DiffLine] = field(default_factory=list)


@dataclass(slots=True)
class FileDiff:
    path: str
    status: str
    binary: bool = False
    hunks: list[DiffHunk] = field(default_factory=list)
    added: int = 0
    removed: int = 0
    truncated: bool = False


@dataclass(slots=True)
class FileStat:
    """Added and removed line counts for one changed path relative to the folder."""

    path: str
    added: int
    removed: int


@dataclass(slots=True)
class FolderFileStats:
    available: bool
    files: list[FileStat] = field(default_factory=list)


def _git(
    args: list[str], cwd: Path, stdin: str | None = None
) -> subprocess.CompletedProcess[str] | None:
    """Run git by :func:`passive_git`; None when it is missing or does not answer.

    ``stdin`` is fed to git when given; otherwise git reads nothing, so a
    command that would wait for input can never hang the caller.
    """
    try:
        safe_args = args[2:] if args[:2] == NO_INDEX_REFRESH else args
        argv, env = passive_git(cwd, safe_args)
        return subprocess.run(
            argv,
            cwd=str(cwd),
            env=env,
            input=stdin if stdin is not None else "",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_TIMEOUT_S,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except FileNotFoundError:
        # No git binary installed: the caller shows 'no changes' honestly.
        return None
    except subprocess.TimeoutExpired:
        logger.info("Agentic IDE git changes: git timed out in {}", cwd)
        return None
    except subprocess.SubprocessError as exc:
        logger.info("Agentic IDE git changes: no answer in {}: {}", cwd, exc)
        return None


def _unchecked(folder: Path) -> set[str]:
    """:func:`unchecked_files`, empty when git does not answer."""
    try:
        return unchecked_files(folder)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.info("Agentic IDE git changes: filters unknown in {}: {}", folder, exc)
        return set()


def _untouched(folder: Path, unchecked: set[str]) -> set[str]:
    """Those of ``unchecked`` that are as git wrote them, empty when git does not answer."""
    try:
        return unchecked - unchecked_edits(folder, unchecked).keys()
    except (OSError, subprocess.SubprocessError) as exc:
        logger.info("Agentic IDE git changes: edits unknown in {}: {}", folder, exc)
        return set()


def _repo_prefix(folder: Path) -> tuple[bool, str, str]:
    """(is a repo, the folder's path inside the repo with a trailing /, reason)."""
    result = _git(["rev-parse", "--show-prefix"], folder)
    if result is None:
        return False, "", "Git is not installed or did not answer."
    if result.returncode != 0:
        return False, "", "This folder is not a git repository."
    return True, result.stdout.strip(), ""


def _strip_prefix(repo_path: str, prefix: str) -> str | None:
    """A repo-relative path as a workspace-relative one, or None if outside."""
    if not prefix:
        return repo_path
    return repo_path[len(prefix) :] if repo_path.startswith(prefix) else None


def _status_word(xy: str, checked: bool = True) -> str:
    if xy in {" M", ".M"} and not checked:
        return "unchecked"
    if xy == "??":
        return "untracked"
    if "U" in xy or xy in {"AA", "DD"}:
        return "conflicted"
    if "D" in xy:
        return "deleted"
    if "A" in xy:
        return "added"
    return "modified"


def _has_head(folder: Path) -> bool:
    result = _git(["rev-parse", "--verify", "--quiet", "HEAD"], folder)
    return result is not None and result.returncode == 0


def _count_lines(path: Path) -> int | None:
    try:
        if path.stat().st_size > MAX_UNTRACKED_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        # Unreadable file: the count is unknown and None says exactly that.
        return None
    if b"\0" in data[:8000]:
        return None
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


def _line_counts(root: Path, unchecked: set[str]) -> dict[str, tuple[int | None, int | None]]:
    """Lines added and removed per changed file, without those Git cannot check."""
    counts: dict[str, tuple[int | None, int | None]] = {}
    numstat_args = [*NO_INDEX_REFRESH, "diff", "--numstat", "-z", "--no-renames"]
    if _has_head(root):
        numstat_args.append("HEAD")
    numstat = _git([*numstat_args, "--", "."], root)
    if numstat is not None and numstat.returncode == 0:
        for record in numstat.stdout.split("\0"):
            parts = record.split("\t")
            if len(parts) != 3 or parts[2] in unchecked:
                continue
            added, removed, repo_path = parts
            counts[repo_path] = (
                int(added) if added.isdigit() else None,
                int(removed) if removed.isdigit() else None,
            )
    return counts


def workspace_changes(folder: str | Path, only: set[str] | None = None) -> WorkspaceChanges:
    """Every changed path under ``folder``, with line counts where cheap.

    ``only`` narrows the answer to those workspace-relative POSIX paths — one
    pane's own files. It is applied BEFORE the :data:`MAX_CHANGED_FILES` cap,
    so a folder full of unrelated untracked files (build output) cannot push
    the pane's files off the list, and untracked files are then listed one by
    one, since a pane writes files, not folders.
    """
    root = Path(folder).expanduser()
    if not root.is_dir():
        return WorkspaceChanges(available=False, reason="The workspace folder is missing.")
    is_repo, prefix, reason = _repo_prefix(root)
    if not is_repo:
        return WorkspaceChanges(available=False, reason=reason)

    branch_result = _git(["rev-parse", "--abbrev-ref", "HEAD"], root)
    branch = branch_result.stdout.strip() if branch_result and branch_result.returncode == 0 else ""

    if only is not None and not only:
        return WorkspaceChanges(available=True, branch=branch)
    untracked = "--untracked-files=normal" if only is None else "--untracked-files=all"
    status = _git(
        ["status", "--porcelain=v1", "-z", "--no-renames", untracked, "--", "."],
        root,
    )
    if status is None or status.returncode != 0:
        return WorkspaceChanges(
            available=False, branch=branch, reason="Git could not read the changes."
        )

    unchecked = _unchecked(root)
    untouched = _untouched(root, unchecked)
    counts = _line_counts(root, unchecked)
    files: list[ChangedFile] = []
    truncated = False
    for record in status.stdout.split("\0"):
        if len(record) < 4:
            continue
        xy, repo_path = record[:2], record[3:]
        rel = _strip_prefix(repo_path, prefix)
        if rel is None or not rel:
            continue
        if only is not None and rel not in only:
            continue
        word = _status_word(xy, repo_path not in unchecked)
        if word == "unchecked" and repo_path in untouched:
            continue
        if len(files) >= MAX_CHANGED_FILES:
            truncated = True
            break
        is_dir = rel.endswith("/")
        added, removed = counts.get(repo_path, (None, None))
        if word == "untracked" and not is_dir:
            added, removed = _count_lines(root / rel), 0
        files.append(
            ChangedFile(
                path=rel.rstrip("/"),
                status=word,
                added=added,
                removed=removed,
                is_directory=is_dir,
            )
        )
    files.sort(key=lambda item: item.path.lower())
    return WorkspaceChanges(available=True, branch=branch, files=files, truncated=truncated)


def normalize_workspace_path(folder: str | Path, path: str) -> str:
    """A path printed or picked in the IDE as a workspace-relative POSIX path.

    Accepts a workspace-relative path or an absolute one inside the workspace.
    The file need not exist — a deleted file still has a diff. Raises
    ``ValueError`` for anything that would leave the workspace.
    """
    value = path.strip().replace("\\", "/")
    if not value:
        raise ValueError("No path given.")
    root = Path(folder).expanduser().resolve()
    candidate = Path(value).expanduser()
    if candidate.is_absolute():
        try:
            rel = candidate.resolve().relative_to(root).as_posix()
        except (OSError, ValueError) as exc:
            raise ValueError("That path is outside the open workspace.") from exc
    else:
        posix = PurePosixPath(value[2:] if value.startswith("./") else value)
        if ".." in posix.parts:
            raise ValueError("That path is outside the open workspace.")
        rel = posix.as_posix()
        try:
            (root / rel).resolve().relative_to(root)
        except (OSError, ValueError) as exc:
            raise ValueError("That path is outside the open workspace.") from exc
    if rel in {"", "."}:
        raise ValueError("That is the workspace folder itself.")
    if is_own_secret_file(root / rel) or names_own_secret(root, rel):
        raise ValueError("This file holds a secret of the app.")
    return rel

    return validate_repo_relative_path(rel)


def _parse_unified(text: str) -> tuple[list[DiffHunk], int, int, bool, bool]:
    """Hunks, added, removed, binary, truncated from ``git diff`` output."""
    hunks: list[DiffHunk] = []
    added = removed = shown = 0
    old_no = new_no = 0
    truncated = False
    for line in text.splitlines():
        if line.startswith("Binary files ") and line.endswith(" differ"):
            return [], 0, 0, True, False
        if line.startswith("@@"):
            header = line
            try:
                spans = line.split("@@")[1].strip().split(" ")
                old_no = int(spans[0][1:].split(",")[0])
                new_no = int(spans[1][1:].split(",")[0])
            except (IndexError, ValueError):
                # Malformed hunk header: keep the hunk, only its line numbers are lost.
                old_no = new_no = 0
            hunks.append(DiffHunk(header=header))
            continue
        if not hunks:
            continue  # the file header before the first hunk
        if line.startswith("\\"):
            continue  # "\ No newline at end of file"
        kind = {"+": "add", "-": "del"}.get(line[:1], "ctx")
        if kind == "add":
            added += 1
        elif kind == "del":
            removed += 1
        if shown >= MAX_DIFF_LINES:
            truncated = True
            continue
        shown += 1
        hunks[-1].lines.append(
            DiffLine(
                kind=kind,
                text=line[1:],
                old_no=None if kind == "add" else old_no,
                new_no=None if kind == "del" else new_no,
            )
        )
        if kind != "add":
            old_no += 1
        if kind != "del":
            new_no += 1
    return hunks, added, removed, False, truncated


#: Names the staged copy instead of a commit.
INDEX_REF = "index"
#: A commit id a caller may name instead of HEAD.
_COMMIT_ID = re.compile(r"^[0-9a-f]{7,64}$")


def head_text(folder: str | Path, path: str, ref: str = "") -> str | None:
    """One file's text as of the last commit, or of commit ``ref``; None when git has no copy.

    ``ref`` is a commit id (a pane review compares against the code before an
    agent's first change) or ``index`` for the staged copy (the Git tab's
    working-tree diff); anything else is refused.
    """
    rel = normalize_workspace_path(folder, path)
    root = Path(folder).expanduser()
    if ref and ref != INDEX_REF and not _COMMIT_ID.match(ref):
        raise ValueError("That is not a commit id.")
    # The show result also tells us if the commit or repository is missing.
    # "./" makes git read the path relative to the workspace folder, which may
    # sit below the repository root.
    revision = "" if ref == INDEX_REF else ref or "HEAD"
    result = _git(["show", f"{revision}:./{rel}"], root)
    if result is None or result.returncode != 0:
        return None
    # The editor shows a BOM file's text without its BOM; so must the diff.
    return result.stdout.removeprefix("﻿")


#: Why one version of a file is not here although a commit has it.
NOT_HELD = (
    "Git could not read this change. A partial clone does not hold every version of a file."
)


def is_not_held(folder: Path, ref: str, path: str) -> bool:
    """Whether commit ``ref`` has the file ``path``, for a version that could not be read."""
    entry = _git(["ls-tree", ref, "--", path], folder)
    return entry is not None and " blob " in entry.stdout


def untracked_diff(root: Path, rel: str) -> FileDiff:
    """A file git does not track yet, as an all-new diff read from disk."""
    target = root / rel
    count = _count_lines(target)
    if count is None:
        return FileDiff(path=rel, status="untracked", binary=target.is_file())
    text = target.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    shown = lines[:MAX_DIFF_LINES]
    hunk = DiffHunk(
        header=f"@@ -0,0 +1,{len(lines)} @@",
        lines=[
            DiffLine(kind="add", text=line, new_no=index + 1) for index, line in enumerate(shown)
        ],
    )
    return FileDiff(
        path=rel,
        status="untracked",
        hunks=[hunk],
        added=len(lines),
        truncated=len(lines) > len(shown),
    )


def parse_commit_refs(raw: str) -> list[str]:
    """Valid, de-duplicated commit ids from a comma-separated query string."""
    refs: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        token = part.strip().lower()
        if not token or token in seen or not _COMMIT_ID.match(token):
            continue
        seen.add(token)
        refs.append(token)
        if len(refs) >= MAX_LOOKUP_COMMITS:
            break
    return refs


def _empty_tree(root: Path) -> str | None:
    result = _git(["rev-parse", "--show-object-format"], root)
    fmt = result.stdout.strip() if result is not None and result.returncode == 0 else "sha1"
    return _EMPTY_TREES.get(fmt or "sha1")


def _diff_status_from_patch(text: str) -> str:
    for line in text.splitlines():
        if line.startswith("@@"):
            break
        if line.startswith("new file mode "):
            return "added"
        if line.startswith("deleted file mode "):
            return "deleted"
    return "modified"


def _tree_file_diff(root: Path, rel: str, left: str, right: str) -> FileDiff | None:
    diff = _git(
        [*NO_INDEX_REFRESH, "--literal-pathspecs", "diff", "--no-color", "--no-ext-diff",
         "--no-renames", "-U3", left, right, "--", rel],
        root,
    )
    if diff is None or diff.returncode != 0 or not diff.stdout:
        return None
    hunks, added, removed, binary, truncated = _parse_unified(diff.stdout)
    if not hunks and not binary:
        return None
    return FileDiff(
        path=rel,
        status=_diff_status_from_patch(diff.stdout),
        binary=binary,
        hunks=hunks,
        added=added,
        removed=removed,
        truncated=truncated,
    )


def _commit_file_diff(root: Path, rel: str, sha: str) -> FileDiff | None:
    """How one commit changed ``rel`` (including a root commit with no parent)."""
    if not _COMMIT_ID.match(sha):
        return None
    parent = _git(["rev-parse", "--verify", "--quiet", f"{sha}^"], root)
    if parent is not None and parent.returncode == 0 and parent.stdout.strip():
        return _tree_file_diff(root, rel, parent.stdout.strip(), sha)
    commit = _git(["rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"], root)
    if commit is None or commit.returncode != 0:
        return None
    empty = _empty_tree(root)
    return _tree_file_diff(root, rel, empty, sha) if empty else None


def _since_file_diff(root: Path, rel: str, since_ms: int) -> FileDiff | None:
    """How ``rel`` changed in commits landed since ``since_ms``."""
    if since_ms <= 0 or not _has_head(root):
        return None
    found = _git(
        ["rev-list", "-1", "--first-parent", f"--before=@{since_ms // 1000}", "HEAD"],
        root,
    )
    if found is None or found.returncode != 0:
        return None
    base = found.stdout.strip() or _empty_tree(root)
    if not base:
        return None
    return _tree_file_diff(root, rel, base, "HEAD")


def _fallback_file_diff(
    root: Path, rel: str, commits: str | Sequence[str], since_ms: int
) -> FileDiff | None:
    """Fall back to named commits or ``since_ms`` when the working tree is clean."""
    refs = parse_commit_refs(commits) if isinstance(commits, str) else list(commits)
    seen: set[str] = set()
    checked = 0
    for raw in refs:
        sha = raw.strip().lower()
        if not sha or sha in seen or not _COMMIT_ID.match(sha):
            continue
        seen.add(sha)
        checked += 1
        committed = _commit_file_diff(root, rel, sha)
        if committed is not None:
            return committed
        if checked >= MAX_LOOKUP_COMMITS:
            break
    return _since_file_diff(root, rel, since_ms) if since_ms > 0 else None


def file_diff(
    folder: str | Path,
    path: str,
    *,
    commits: str | Sequence[str] = (),
    since_ms: int = 0,
) -> FileDiff:
    """How one file differs from the last commit; an untracked file is all new.

    When the working tree is clean, optional ``commits`` (e.g. a commit an
    agent landed during its turn) and ``since_ms`` (for a turn whose edit tool
    touched the file and then committed) are checked so a landed change still
    opens as a diff.
    """
    rel = normalize_workspace_path(folder, path)
    root = Path(folder).expanduser()
    # One status answers all three questions: is this a repository, does it
    # have a commit, and what changed? A clean file needs no patch process.
    status = _git(
        [
            "--literal-pathspecs", "status", "--porcelain=v2", "-z", "--branch",
            "--no-ahead-behind", "--no-renames", "--untracked-files=all", "--", rel,
        ],
        root,
    )
    if status is None or status.returncode != 0:
        return FileDiff(path=rel, status="unchanged")
    records = status.stdout.split("\0")
    record = next((item for item in records if item.startswith(("1 ", "u ", "? "))), "")
    if not record:
        if commits or since_ms > 0:
            fallback = _fallback_file_diff(root, rel, commits, max(0, since_ms))
            if fallback is not None:
                return fallback
        return FileDiff(path=rel, status="unchanged")
    if record.startswith("? "):
        return untracked_diff(root, rel)

    unchecked = _unchecked(root)
    name = record.split(" ", 8)[8]
    word = _status_word(record[2:4], name not in unchecked)
    if word == "unchecked":
        same = name in _untouched(root, unchecked)
        return FileDiff(path=rel, status="unchanged" if same else word)
    args = [*NO_INDEX_REFRESH, "--literal-pathspecs", "diff", "--no-color", "--no-ext-diff",
            "--no-renames", "-U3"]
    if "# branch.oid (initial)" not in records:
        args.append("HEAD")
    diff = _git([*args, "--", rel], root)
    if diff is not None and diff.returncode == 0:
        hunks, added, removed, binary, truncated = _parse_unified(diff.stdout)
        if hunks or binary:
            return FileDiff(
                path=rel,
                status=word,
                binary=binary,
                hunks=hunks,
                added=added,
                removed=removed,
                truncated=truncated,
            )

    return FileDiff(path=rel, status=word)


def _parse_numstat_relative(stdout: str) -> dict[str, tuple[int, int]]:
    """``{folder-relative path: (added, removed)}`` from ``git diff --numstat -z --relative``."""
    out: dict[str, tuple[int, int]] = {}
    for record in stdout.split("\0"):
        parts = record.split("\t")
        if len(parts) != 3:
            continue
        added_s, removed_s, rel = parts
        if not rel or not added_s.isdigit() or not removed_s.isdigit():
            continue
        added, removed = int(added_s), int(removed_s)
        if added > 0 or removed > 0:
            out[rel] = (added, removed)
    return out


def _tree_numstat(root: Path, left: str, right: str) -> dict[str, tuple[int, int]]:
    result = _git(
        [*NO_INDEX_REFRESH, "diff", "--numstat", "-z", "--no-renames", "--relative", left, right]
        + ["--", "."],
        root,
    )
    if result is None or result.returncode != 0 or not result.stdout:
        return {}
    return _parse_numstat_relative(result.stdout)


def _commit_numstat(root: Path, sha: str) -> dict[str, tuple[int, int]]:
    if not _COMMIT_ID.match(sha):
        return {}
    parent = _git(["rev-parse", "--verify", "--quiet", f"{sha}^"], root)
    if parent is not None and parent.returncode == 0 and parent.stdout.strip():
        return _tree_numstat(root, parent.stdout.strip(), sha)
    commit = _git(["rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"], root)
    if commit is None or commit.returncode != 0:
        return {}
    empty = _empty_tree(root)
    return _tree_numstat(root, empty, sha) if empty else {}


def _since_numstat(root: Path, since_ms: int) -> dict[str, tuple[int, int]]:
    if since_ms <= 0 or not _has_head(root):
        return {}
    found = _git(
        ["rev-list", "-1", "--first-parent", f"--before=@{since_ms // 1000}", "HEAD"],
        root,
    )
    if found is None or found.returncode != 0:
        return {}
    base = found.stdout.strip() or _empty_tree(root)
    return _tree_numstat(root, base, "HEAD") if base else {}


def folder_file_stats(
    folder: str | Path,
    *,
    commits: str | Sequence[str] = (),
    since_ms: int = 0,
) -> FolderFileStats:
    """Line counts for changed files under ``folder`` (working tree, commits, or ``since_ms``).

    Follows the same priority order as :func:`file_diff`: uncommitted working-tree
    edits first, then named commits in order, then commits landed since ``since_ms``.
    """
    root = Path(folder).expanduser()
    if not root.is_dir():
        return FolderFileStats(available=False)
    is_repo, _prefix, _reason = _repo_prefix(root)
    if not is_repo:
        return FolderFileStats(available=False)

    by_path: dict[str, tuple[int, int]] = {}
    working = workspace_changes(root)
    if working.available:
        for entry in working.files:
            if entry.is_directory:
                continue
            added, removed = entry.added or 0, entry.removed or 0
            if added > 0 or removed > 0:
                by_path[entry.path] = (added, removed)

    refs = parse_commit_refs(commits) if isinstance(commits, str) else parse_commit_refs(
        ",".join(commits)
    )
    for sha in refs:
        for rel, counts in _commit_numstat(root, sha).items():
            by_path.setdefault(rel, counts)

    if since_ms > 0:
        for rel, counts in _since_numstat(root, max(0, since_ms)).items():
            by_path.setdefault(rel, counts)

    files = [
        FileStat(path=rel, added=added, removed=removed)
        for rel, (added, removed) in sorted(by_path.items(), key=lambda item: item[0].lower())
    ][:MAX_CHANGED_FILES]
    return FolderFileStats(available=True, files=files)


__all__ = [
    "MAX_CHANGED_FILES",
    "MAX_DIFF_LINES",
    "MAX_LOOKUP_COMMITS",
    "ChangedFile",
    "DiffHunk",
    "DiffLine",
    "FileDiff",
    "FileStat",
    "FolderFileStats",
    "WorkspaceChanges",
    "file_diff",
    "folder_file_stats",
    "normalize_workspace_path",
    "parse_commit_refs",
    "untracked_diff",
    "workspace_changes",
]
