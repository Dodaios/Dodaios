"""Read the selected agent's work without changing a checkout or executing PR code."""

from __future__ import annotations

import re
from dataclasses import asdict
from pathlib import Path
from typing import Any

from loguru import logger

from dodaios.agentic_ide import branch_contents, git_changes, github_link, session_branches
from dodaios.agentic_ide.git_changes import _git

_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_LIMIT = 100


def _text(root: Path, *args: str) -> str:
    result = _git(list(args), root)
    return result.stdout.strip() if result and result.returncode == 0 else ""


def in_main(root: Path, *revisions: str) -> bool | None:
    """Only refs/heads/main counts. A missing object is not proof of absence."""
    if not _text(root, "rev-parse", "--verify", "--quiet", "refs/heads/main"):
        return None
    results = []
    for oid in dict.fromkeys(revisions):
        if not oid or not _SHA.fullmatch(oid):
            continue
        result = _git(["merge-base", "--is-ancestor", oid, "refs/heads/main"], root)
        if result is not None and result.returncode == 0:
            return True
        results.append(result is not None and result.returncode == 1)
    if results and all(results) and _text(root, "rev-parse", "--is-shallow-repository") == "false":
        return False
    return None


def _history(root: Path, ref: str, started: float) -> tuple[list[dict[str, Any]], str, bool]:
    """Bound the range by the branch creation, including after a local fast-forward.

    A shared checkout's complete history never stands in for an agent's work.
    After a rebase a newer main can be part of the range, so only take the
    first-parent suffix committed since the agent started.
    """
    log = _text(root, "reflog", "show", "--format=%H%x09%gs", "--max-count=500", ref)
    base = ""
    for entry in log.splitlines():
        sha, _, reason = entry.partition("\t")
        if reason.startswith("rebase (finish): ") and " onto " in reason:
            base = reason.rsplit(" onto ", 1)[1]
            break
        if reason.startswith("branch: Created from "):
            base = sha
            break
    if not base or not _SHA.fullmatch(base):
        return [], "", False
    series = _text(
        root,
        "log",
        "--first-parent",
        "--format=%H%x09%P%x09%ct%x09%an%x09%s",
        f"--max-count={_LIMIT + 1}",
        f"{base}..{ref}",
        "--",
    )
    rows: list[dict[str, Any]] = []
    for line in series.splitlines():
        bits = line.split("\t", 4)
        if len(bits) != 5 or not bits[2].isdigit() or int(bits[2]) < started - 5:
            break
        sha, parents, date, author, subject = bits
        if not parents or not _SHA.fullmatch(sha):
            break
        if len(rows) == _LIMIT:
            return rows, base, True
        base = parents.split()[0]
        rows.append(
            {
                "oid": sha,
                "messageHeadline": subject,
                "author": {"name": author},
                "timestamp": int(date),
            }
        )
    return rows, base, False


def _patch(root: Path, before: str, tip: str, path: str) -> dict[str, Any]:
    diff = _git(
        [
            "--literal-pathspecs",
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--no-renames",
            before,
            tip,
            "--",
            path,
        ],
        root,
    )
    if not diff or diff.returncode:
        return {"hunks": [], "truncated": True}
    hunks, _, _, binary, truncated = git_changes._parse_unified(diff.stdout)
    return {"hunks": [asdict(h) for h in hunks], "binary": binary, "truncated": truncated}


def _uncommitted(root: Path, ref: str) -> tuple[Path, list[git_changes.ChangedFile], bool]:
    """Only read pending changes from the same repository's checkout of this branch."""
    checkout = root
    for entry in _text(root, "worktree", "list", "--porcelain", "-z").split("\0\0"):
        parts = entry.split("\0")
        if f"branch {ref}" in parts and parts[0].startswith("worktree "):
            checkout = Path(parts[0].removeprefix("worktree "))
            break
    if checkout.is_dir() and _text(checkout, "symbolic-ref", "-q", "HEAD") == ref:
        common = _text(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if common and common == _text(
            checkout, "rev-parse", "--path-format=absolute", "--git-common-dir"
        ):
            changes = git_changes.workspace_changes(checkout)
            # A file git cannot check is no known edit; the list then says it is not complete.
            known = [item for item in changes.files if item.status != "unchecked"]
            return checkout, known, changes.truncated or len(known) < len(changes.files)
    return root, [], False


def _reviewed_patch(
    root: Path,
    checkout: Path,
    base: str,
    tip: str,
    files: list[branch_contents.BranchFile],
    dirty: list[git_changes.ChangedFile],
    file: str,
    pending: bool,
) -> dict[str, Any]:
    """Restrict the file picker to the displayed revision's own paths."""
    candidates = dirty if pending else files
    if not any(item.path == file for item in candidates):
        raise github_link.GitHubError("Unknown file.", code="stale")
    if pending:
        return asdict(git_changes.file_diff(checkout, file))
    return _patch(root, base, tip, file)


def snapshot(
    record: session_branches.PaneBranchRecord,
    *,
    file: str = "",
    revision: str = "",
    pending: bool = False,
) -> dict[str, Any]:
    """Only inspect the folder authorized for this session and its verified worktree."""
    if not record.folder or not Path(record.folder).is_dir():
        return {}
    branch = session_branches.owned_branch(record)
    if not branch or branch.branch == "main":
        return {}
    root = Path(record.folder)
    ref = "refs/heads/" + branch.branch
    if _text(root, "check-ref-format", "--normalize", ref) != ref:
        return {}
    tip = _text(root, "rev-parse", "--verify", "--quiet", ref)
    if not _SHA.fullmatch(tip):
        return {}
    if revision and revision != tip:
        raise github_link.GitHubError("Revision changed.", code="stale")
    commits, base, limited = _history(root, ref, max(record.started_at, branch.called_at))
    files, more = branch_contents._files(root, f"{base}..{tip}") if commits else ([], False)
    checkout, dirty, unlisted = _uncommitted(root, ref)
    if file:
        return _reviewed_patch(root, checkout, base, tip, files, dirty, file, pending)
    return {
        "branch": branch.branch,
        "head": tip,
        "commits": commits,
        "files": [asdict(item) for item in files],
        "pending": [asdict(item) for item in dirty],
        "partial": limited or more or unlisted,
        "localMain": in_main(root, tip) if commits else None,
        "repo": github_link.bound_repository(root) or github_link.remote_repository(root),
    }


def pr_local_main(repo: str, head: str, merge: str) -> bool | None:
    """A squash merge may be present even though the original tip is absent."""
    from dodaios.agentic_ide.github_clone import linked_folders

    try:
        folder = linked_folders().get(repo.casefold())
        if folder and Path(folder).is_dir():
            return in_main(Path(folder), head, merge)
    except (OSError, ValueError) as exc:
        logger.debug("Review checkout unavailable: {}", type(exc).__name__)
    return None
