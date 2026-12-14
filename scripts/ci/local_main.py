#!/usr/bin/env python3
"""Controlled integration of feature branches into the local ``main`` checkout.

Coding agents keep each chat on an isolated branch cut from ``origin/main`` so
every GitHub pull request carries a clean diff and waits for explicit approval.
To test changes immediately in the local desktop app (which runs from ``main``),
``scripts/agent_land.py`` merges each active branch into local ``main`` through
this module and tracks it in ``<git common dir>/dodaios-local-main.json``.

Once a pull request merges on GitHub (squash-merge creates a new SHA) or is
discarded, :func:`sync_local_main` resets a managed local ``main`` back to
``origin/main`` and cleanly replays the remaining open preview branches on top.
Unmanaged commits or dirty tracked edits on local ``main`` are never overwritten.

stdlib + ``git`` + optional ``gh`` only; Windows, macOS and Linux.
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

#: Environment guard honoured by ``.githooks/reference-transaction`` so only
#: controlled local-main integration/sync commands may move ``refs/heads/main``
#: to commits not yet on ``origin/main``.
ALLOW_LOCAL_MAIN_ENV = "DODAIOS_ALLOW_LOCAL_MAIN_UPDATE"
REGISTRY_FILE = "dodaios-local-main.json"
LOCK_FILE = "dodaios-local-main.lock"
FRONTEND_DIR = "dodaios/ui/web/frontend"
DEFAULT_IGNORE_DIRTY = ("dodaios/ui/web/dist/*", "wiki/obsidian-vault/*")
GIT_WRITE_TIMEOUT_S = 30 * 60.0
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

Runner = Callable[..., subprocess.CompletedProcess[str]]


@dataclass
class LocalMainResult:
    """Outcome of integrating a branch or resyncing local ``main``."""

    ok: bool
    message: str
    main_sha: str = ""
    conflicts: list[str] = field(default_factory=list)
    active_branches: list[str] = field(default_factory=list)
    pruned_branches: list[str] = field(default_factory=list)
    skipped_branches: list[str] = field(default_factory=list)
    frontend_rebuilt: bool = False


def default_runner(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=timeout,
        creationflags=_NO_WINDOW,
    )


def _call(
    runner: Runner,
    cmd: list[str],
    *,
    cwd: Path | None = None,
    allow_local_main: bool = False,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    kwargs: dict[str, object] = {}
    if cwd is not None:
        kwargs["cwd"] = cwd
    if allow_local_main:
        kwargs["env"] = {**os.environ, ALLOW_LOCAL_MAIN_ENV: "1"}
    if timeout is not None:
        kwargs["timeout"] = timeout
    try:
        return runner(cmd, **kwargs)
    except TypeError:
        # Simplified test doubles may only accept ``(cmd)`` or ``(cmd, **_)``.
        return runner(cmd)


def git_common_dir(repo_dir: Path, runner: Runner = default_runner) -> Path | None:
    proc = _call(
        runner,
        ["git", "-C", str(repo_dir), "rev-parse", "--path-format=absolute", "--git-common-dir"],
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    return Path(proc.stdout.strip())


def find_branch_worktree(
    branch: str, repo_dir: Path, runner: Runner = default_runner
) -> Path | None:
    """Return the worktree path where ``branch`` is checked out, if any."""
    listed = _call(runner, ["git", "-C", str(repo_dir), "worktree", "list", "--porcelain"])
    if listed.returncode != 0:
        return None
    current_path: Path | None = None
    target_ref = f"refs/heads/{branch}"
    for line in listed.stdout.splitlines():
        if line.startswith("worktree "):
            current_path = Path(line[len("worktree ") :].strip())
        elif line.startswith("branch ") and line[len("branch ") :].strip() == target_ref:
            return current_path
        elif not line.strip():
            current_path = None
    return None


def index_lock_path(checkout: Path) -> Path | None:
    """Return the ``index.lock`` path of a primary or linked git worktree."""
    dot_git = checkout / ".git"
    if dot_git.is_dir():
        return dot_git / "index.lock"
    try:
        text = dot_git.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text.startswith("gitdir:"):
        return None
    git_dir = Path(text[len("gitdir:") :].strip())
    return (git_dir if git_dir.is_absolute() else checkout / git_dir) / "index.lock"


def registry_path(common_dir: Path) -> Path:
    return common_dir / REGISTRY_FILE


def load_registry(common_dir: Path | None) -> dict[str, object]:
    """Read the active local-preview registry; missing/corrupt returns empty."""
    empty: dict[str, object] = {"base_sha": "", "managed_tip": "", "branches": []}
    if common_dir is None:
        return empty
    path = registry_path(common_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    if not isinstance(raw, dict):
        return empty
    branches = [
        str(b) for b in raw.get("branches") or [] if isinstance(b, str) and b and b != "main"
    ]
    deduped = list(dict.fromkeys(branches))
    return {
        "base_sha": str(raw.get("base_sha") or ""),
        "managed_tip": str(raw.get("managed_tip") or ""),
        "branches": deduped,
        "heads": raw.get("heads") if isinstance(raw.get("heads"), dict) else {},
    }


def save_registry(common_dir: Path | None, data: dict[str, object]) -> None:
    """Atomically persist the local-preview registry."""
    if common_dir is None:
        return
    path = registry_path(common_dir)
    tmp = path.with_suffix(".json.tmp")
    payload = {
        "base_sha": str(data.get("base_sha") or ""),
        "heads": data.get("heads") or {},
        "managed_tip": str(data.get("managed_tip") or ""),
        "branches": list(dict.fromkeys(str(b) for b in data.get("branches") or [] if b)),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)


def _acquire_os_lock(fd: int) -> bool:
    if os.name == "nt":
        import msvcrt

        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _release_os_lock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        with contextlib.suppress(OSError):
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    with contextlib.suppress(OSError):
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextlib.contextmanager
def local_main_lock(
    common_dir: Path | None, *, timeout_s: float = 30.0, poll_s: float = 0.1
) -> Iterator[bool]:
    """Serialize concurrent local-``main`` updates across parallel agent sessions."""
    if common_dir is None:
        yield True
        return
    lock_file = common_dir / LOCK_FILE
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR)
    acquired = False
    try:
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"0")
        deadline = time.monotonic() + timeout_s
        while True:
            if _acquire_os_lock(fd):
                acquired = True
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(poll_s)
        yield acquired
    finally:
        if acquired:
            _release_os_lock(fd)
        os.close(fd)


def _dirty_tracked_paths(
    checkout: Path, runner: Runner, ignored: tuple[str, ...] = DEFAULT_IGNORE_DIRTY
) -> list[str]:
    proc = _call(
        runner,
        ["git", "-C", str(checkout), "status", "--porcelain", "--untracked-files=no"],
    )
    if proc.returncode != 0:
        return ["git status failed"]
    dirty: list[str] = []
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        path = line[3:].split(" -> ")[-1].strip().strip('"')
        if any(fnmatch.fnmatch(path, glob) for glob in ignored):
            continue
        dirty.append(path)
    return dirty


def _rev_parse(repo_dir: Path, ref: str, runner: Runner) -> str:
    proc = _call(runner, ["git", "-C", str(repo_dir), "rev-parse", "--verify", "--quiet", ref])
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _is_ancestor(repo_dir: Path, older: str, newer: str, runner: Runner) -> bool:
    if not older or not newer:
        return False
    return (
        _call(
            runner, ["git", "-C", str(repo_dir), "merge-base", "--is-ancestor", older, newer]
        ).returncode
        == 0
    )


def _conflicted_files(checkout: Path, runner: Runner) -> list[str]:
    proc = _call(runner, ["git", "-C", str(checkout), "diff", "--name-only", "--diff-filter=U"])
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _pr_is_finished_on_github(branch: str, repo_dir: Path, runner: Runner) -> bool:
    """Return True when GitHub reports the newest PR for ``branch`` is MERGED or CLOSED."""
    proc = _call(
        runner,
        [
            "gh",
            "pr",
            "list",
            "--head",
            branch,
            "--state",
            "all",
            "--limit",
            "5",
            "--json",
            "number,state,isCrossRepository",
        ],
        cwd=repo_dir,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return False
    try:
        listed = json.loads(proc.stdout)
    except ValueError:
        return False
    if not isinstance(listed, list):
        return False
    own = [p for p in listed if isinstance(p, dict) and not p.get("isCrossRepository")]
    if not own:
        return False
    newest = max(own, key=lambda p: int(p.get("number") or 0))
    return str(newest.get("state") or "").upper() in ("MERGED", "CLOSED")


def _can_reset_main(
    main_sha: str,
    origin_sha: str,
    reg: dict[str, object],
    repo_dir: Path,
    runner: Runner,
    force: bool,
) -> bool:
    """True when local ``main`` can safely be rebuilt from ``origin/main``."""
    if force or not main_sha or main_sha == origin_sha:
        return True
    if _is_ancestor(repo_dir, main_sha, origin_sha, runner):
        return True
    managed_tip = str(reg.get("managed_tip") or "")
    return bool(managed_tip and main_sha == managed_tip)


def _merge_branch_into_main(
    main_wt: Path, branch: str, sha: str, runner: Runner
) -> tuple[bool, list[str], str]:
    """Merge ``sha`` (for ``branch``) into ``main_wt`` with a clean abort on conflict."""
    current = _rev_parse(main_wt, "HEAD", runner)
    if current and _is_ancestor(main_wt, sha, current, runner):
        return True, [], current
    msg = f"local-preview: merge {branch} ({sha[:10]})"
    merged = _call(
        runner,
        ["git", "-C", str(main_wt), "merge", "--no-ff", "--no-edit", "-m", msg, sha],
        allow_local_main=True,
        timeout=GIT_WRITE_TIMEOUT_S,
    )
    if merged.returncode != 0:
        conflicts = _conflicted_files(main_wt, runner)
        _call(runner, ["git", "-C", str(main_wt), "merge", "--abort"], allow_local_main=True)
        return False, conflicts, (merged.stdout + merged.stderr).strip()
    return True, [], _rev_parse(main_wt, "HEAD", runner)


def maybe_rebuild_frontend_dist(
    main_wt: Path, changed_paths: list[str], runner: Runner = default_runner
) -> bool:
    """Rebuild ``dodaios/ui/web/dist`` in ``main_wt`` when frontend sources changed.

    Only runs when ``node_modules`` is already installed in ``main_wt`` so tests
    and headless machines without Node stay unaffected. Never raises.
    """
    prefix = f"{FRONTEND_DIR}/"
    if not any(path.replace("\\", "/").startswith(prefix) for path in changed_paths):
        return False
    frontend_dir = main_wt / FRONTEND_DIR
    has_pkg = (frontend_dir / "package.json").is_file()
    if not has_pkg or not (frontend_dir / "node_modules").is_dir():
        return False
    npm = shutil.which("npm")
    if not npm:
        return False
    built = _call(runner, [npm, "run", "build"], cwd=frontend_dir)
    return built.returncode == 0


def sync_local_main(
    repo_dir: Path,
    *,
    remote: str = "origin",
    drop_branches: set[str] | None = None,
    merged_sha: str = "",
    include_branch: str | None = None,
    check_github: bool = False,
    force: bool = False,
    runner: Runner = default_runner,
) -> LocalMainResult:
    """Rebuild a managed local ``main`` onto ``<remote>/main`` plus active preview branches."""
    common_dir = git_common_dir(repo_dir, runner)
    with local_main_lock(common_dir) as locked:
        if not locked:
            return LocalMainResult(
                ok=False,
                message="Local main is locked by another landing command; retry shortly.",
            )
        if merged_sha:
            return _sync_merged(
                repo_dir, common_dir, remote, merged_sha, drop_branches or set(), runner
            )
        return _sync_local_main_unlocked(
            repo_dir,
            common_dir,
            remote=remote,
            drop_branches=drop_branches or set(),
            include_branch=include_branch,
            check_github=check_github,
            force=force,
            runner=runner,
        )


SETTINGS_BASELINE = "scripts/config-soll.json"  # i18n-allow: existing repository filename


def _preserved_settings(main_wt: Path, refs: tuple[str, ...], runner: Runner) -> bool:
    """The app writes this tracked baseline. An additive merge can leave it in place.

    Only allow an unstaged edit to a regular file. Both incoming trees, the
    index and the current commit must agree, including mode and filename.
    A reset or replay must never use this exception.
    """
    path = main_wt / SETTINGS_BASELINE
    if not refs or not path.is_file() or path.is_symlink():
        return False
    git = ["git", "-C", str(main_wt)]
    status = _call(runner, [*git, "status", "--porcelain", "--", SETTINGS_BASELINE])
    if status.returncode or status.stdout.rstrip() != f" M {SETTINGS_BASELINE}":
        return False
    return all(
        ref
        and _call(
            runner,
            [
                *git,
                "diff",
                "--quiet",
                "HEAD",
                ref,
                "--",
                SETTINGS_BASELINE,
            ],
        ).returncode
        == 0
        for ref in refs
    )


def _check_main_worktree(
    repo_dir: Path, runner: Runner, *, preserve: tuple[str, ...] = ()
) -> tuple[Path | None, str | None]:
    """Return ``(main_wt, error_message)`` after verifying lock and clean tracked state."""
    main_wt = find_branch_worktree("main", repo_dir, runner)
    if main_wt is None:
        return None, "No local main worktree is checked out."
    lock = index_lock_path(main_wt)
    if lock is not None and lock.exists():
        return None, f"Local main at {main_wt} is locked by another git command; left untouched."
    dirty = _dirty_tracked_paths(main_wt, runner)
    if dirty == [SETTINGS_BASELINE] and _preserved_settings(main_wt, preserve, runner):
        return main_wt, None
    if dirty:
        return None, (
            f"Local main at {main_wt} has uncommitted tracked changes "
            f"({', '.join(dirty[:3])}); left untouched."
        )
    return main_wt, None


def _sync_merged(
    repo_dir: Path,
    common_dir: Path | None,
    remote: str,
    merged_sha: str,
    drop: set[str],
    runner: Runner,
) -> LocalMainResult:
    """Bring in the squash commit without resetting the checkout or replaying moving branches."""
    upstream = _rev_parse(repo_dir, f"refs/remotes/{remote}/main", runner)
    if not _is_ancestor(repo_dir, merged_sha, upstream, runner):
        return LocalMainResult(False, f"{remote}/main does not yet include {merged_sha[:12]}.")
    main_wt, err = _check_main_worktree(repo_dir, runner, preserve=(upstream,))
    if main_wt is None:
        return LocalMainResult(False, err or "Local main unavailable.")
    reg = load_registry(common_dir)
    original = _rev_parse(main_wt, "HEAD", runner)
    path = main_wt / SETTINGS_BASELINE
    before = path.read_bytes() if _preserved_settings(main_wt, (upstream,), runner) else None
    ok, conflicts, tip = _merge_branch_into_main(main_wt, f"{remote}/main", upstream, runner)
    if not ok:
        return LocalMainResult(False, f"Upstream merge failed: {tip}", conflicts=conflicts)
    if before is not None and before != path.read_bytes():
        return LocalMainResult(False, "Settings changed during sync. Verify local main again.")
    if not _is_ancestor(main_wt, merged_sha, tip, runner):
        return LocalMainResult(False, "Local main is still missing the squash commit.")
    active = [b for b in reg["branches"] if b not in drop]
    heads = {k: v for k, v in dict(reg.get("heads") or {}).items() if k in active}
    save_registry(
        common_dir,
        {
            "base_sha": upstream,
            "branches": active,
            "heads": heads,
            "managed_tip": tip if reg["managed_tip"] == original else "",
        },
    )
    return LocalMainResult(
        True, f"Synced {remote}/main through {upstream[:12]}.", main_sha=tip, active_branches=active
    )


def _evidence_path(repo_dir: Path, branch: str, runner: Runner) -> Path:
    common_dir = git_common_dir(repo_dir, runner)
    if not common_dir:
        raise OSError("Git common directory unavailable")
    return common_dir / "agent-previews" / (hashlib.sha256(branch.encode()).hexdigest() + ".json")


def record_evidence(
    repo_dir: Path,
    branch: str,
    head: str,
    *,
    base: str = "",
    number: int = 0,
    tip: str = "",
    runner: Runner = default_runner,
) -> None:
    """Keep local checks and the later verified preview separate, outside the worktree."""
    path = _evidence_path(repo_dir, branch, runner)
    path.parent.mkdir(parents=True, exist_ok=True)
    evidence = {"head": head, "branch": branch, "number": number, "base": base, "tip": tip}
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(evidence), encoding="utf-8")
    os.replace(tmp, path)


def evidence(repo_dir: Path, branch: str, runner: Runner = default_runner) -> dict:
    try:
        data = json.loads(_evidence_path(repo_dir, branch, runner).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}  # No readable record means no permission to resume or approve.
    return data if isinstance(data, dict) and data.get("branch") == branch else {}


def verify_preview(
    branch: str,
    head: str,
    base_sha: str,
    repo_dir: Path,
    *,
    number: int,
    runner: Runner = default_runner,
) -> LocalMainResult:
    """A later approval may only reuse a preview actually prepared for this PR."""
    record = evidence(repo_dir, branch, runner)
    if (
        not number
        or record.get("number") != number
        or record.get("head") != head
        or record.get("base") != base_sha
        or not record.get("tip")
    ):
        return LocalMainResult(False, "No verified preview for this PR head and main revision.")
    preview = check_tree(branch, head, base_sha, repo_dir, runner=runner)
    if preview.ok and not _is_ancestor(repo_dir, record["tip"], preview.main_sha, runner):
        return LocalMainResult(False, "The tested checkout was rebuilt. Prepare a fresh preview.")
    return preview


def check_tree(
    branch: str, head: str, base_sha: str, repo_dir: Path, *, runner: Runner = default_runner
) -> LocalMainResult:
    """Prove that the person's current checkout still carries the tested changes."""
    main_wt, error = _check_main_worktree(repo_dir, runner, preserve=(head, base_sha))
    if main_wt is None:
        return LocalMainResult(False, error or "Local main unavailable.")
    tip = _rev_parse(main_wt, "HEAD", runner)
    if not head or _rev_parse(repo_dir, f"refs/heads/{branch}", runner) != head:
        return LocalMainResult(False, f"{branch} changed since validation.")
    if not _is_ancestor(main_wt, base_sha, tip, runner):
        return LocalMainResult(False, "Local main lacks the latest GitHub main commit.")
    if not _is_ancestor(main_wt, head, tip, runner):
        return LocalMainResult(False, "Local main lacks the validated PR head.")
    # Ancestry alone would accept a later revert. Reapply the PR's diff in
    # memory. Unrelated preview edits must survive, with no change to the tree.
    common = _call(runner, ["git", "-C", str(repo_dir), "merge-base", head, base_sha])
    if common.returncode or not common.stdout.strip():
        return LocalMainResult(False, "Could not resolve the PR diff base.")
    probe = _call(
        runner,
        [
            "git",
            "-C",
            str(repo_dir),
            "merge-tree",
            "--write-tree",
            f"--merge-base={common.stdout.strip()}",
            tip,
            head,
        ],
    )
    if probe.returncode or probe.stdout.strip() != _rev_parse(main_wt, f"{tip}^{{tree}}", runner):
        return LocalMainResult(False, "The PR diff is no longer intact on local main.")
    if _rev_parse(main_wt, "HEAD", runner) != tip:
        return LocalMainResult(False, "Local main moved while verifying the preview.")
    return LocalMainResult(True, f"Verified {head[:12]} on local main {tip[:12]}.", main_sha=tip)


def _partition_preview_branches(
    raw_branches: list[str],
    heads: dict[str, str],
    *,
    origin_sha: str,
    drop_branches: set[str],
    include_branch: str | None,
    check_github: bool,
    repo_dir: Path,
    runner: Runner,
) -> tuple[list[tuple[str, str]], list[str]]:
    """Split tracked preview branches into ``(kept_with_sha, pruned_names)``."""
    candidates = list(raw_branches)
    if include_branch and include_branch != "main" and include_branch not in candidates:
        candidates.append(include_branch)
    kept: list[tuple[str, str]] = []
    pruned: list[str] = []
    for name in candidates:
        if name in drop_branches:
            pruned.append(name)
            continue
        # Replaying another agent's moving branch would expose untested work.
        sha = heads.get(name) if name != include_branch else None
        if not sha:
            sha = _rev_parse(repo_dir, f"refs/heads/{name}", runner)
        if not sha or _is_ancestor(repo_dir, sha, origin_sha, runner):
            pruned.append(name)
            continue
        if (
            check_github
            and name != include_branch
            and _pr_is_finished_on_github(name, repo_dir, runner)
        ):
            pruned.append(name)
            continue
        kept.append((name, sha))
    return kept, pruned


def _move_main_to_origin(
    main_wt: Path, main_sha: str, origin_sha: str, remote: str, runner: Runner
) -> str | None:
    """Move ``main_wt`` to ``origin_sha`` (ff-only when possible, else hard reset)."""
    if main_sha == origin_sha:
        return None
    if _is_ancestor(main_wt, main_sha, origin_sha, runner):
        cmd = ["git", "-C", str(main_wt), "merge", "--ff-only", "--quiet", origin_sha]
    else:
        cmd = ["git", "-C", str(main_wt), "reset", "--hard", "--quiet", origin_sha]
    moved = _call(runner, cmd, allow_local_main=True, timeout=GIT_WRITE_TIMEOUT_S)
    if moved.returncode != 0:
        detail = (moved.stdout + moved.stderr).strip()
        return f"Could not move local main to {remote}/main: {detail}"
    return None


def _replay_preview_branches(
    main_wt: Path,
    kept: list[tuple[str, str]],
    origin_sha: str,
    include_branch: str | None,
    runner: Runner,
) -> tuple[str, list[str], list[str], list[str]]:
    """Replay active preview branches onto ``main_wt``."""
    active: list[str] = []
    skipped: list[str] = []
    include_conflicts: list[str] = []
    tip = origin_sha
    for name, sha in kept:
        ok, conflicts, detail = _merge_branch_into_main(main_wt, name, sha, runner)
        if ok:
            active.append(name)
            tip = detail or _rev_parse(main_wt, "HEAD", runner)
            continue
        skipped.append(name)
        if name == include_branch:
            include_conflicts = conflicts
    return tip, active, skipped, include_conflicts


def _sync_local_main_unlocked(
    repo_dir: Path,
    common_dir: Path | None,
    *,
    remote: str,
    drop_branches: set[str],
    include_branch: str | None,
    check_github: bool,
    force: bool,
    runner: Runner,
) -> LocalMainResult:
    main_wt, err = _check_main_worktree(repo_dir, runner)
    if main_wt is None:
        return LocalMainResult(ok=False, message=err or "Local main unavailable.")
    origin_sha = _rev_parse(repo_dir, f"refs/remotes/{remote}/main", runner)
    if not origin_sha:
        return LocalMainResult(ok=False, message=f"Could not resolve {remote}/main.")
    main_sha = _rev_parse(main_wt, "refs/heads/main", runner)
    reg = load_registry(common_dir)
    if not _can_reset_main(main_sha, origin_sha, reg, repo_dir, runner, force):
        return LocalMainResult(
            ok=False,
            main_sha=main_sha,
            message=(
                f"Local main has unmanaged commits ahead of {remote}/main; "
                "left untouched. Reconcile local commits before syncing."
            ),
        )
    kept, pruned = _partition_preview_branches(
        list(reg.get("branches") or []),
        dict(reg.get("heads") or {}),
        origin_sha=origin_sha,
        drop_branches=drop_branches,
        include_branch=include_branch,
        check_github=check_github,
        repo_dir=repo_dir,
        runner=runner,
    )
    move_err = _move_main_to_origin(main_wt, main_sha, origin_sha, remote, runner)
    if move_err:
        return LocalMainResult(ok=False, main_sha=main_sha, message=move_err)
    tip, active, skipped, include_conflicts = _replay_preview_branches(
        main_wt, kept, origin_sha, include_branch, runner
    )
    save_registry(
        common_dir,
        {
            "base_sha": origin_sha,
            "managed_tip": tip,
            "branches": active,
            "heads": {name: sha for name, sha in kept if name in active},
        },
    )
    if include_branch and include_branch in skipped:
        return LocalMainResult(
            ok=False,
            main_sha=tip,
            conflicts=include_conflicts,
            active_branches=active,
            pruned_branches=pruned,
            skipped_branches=skipped,
            message=(
                f"Could not integrate {include_branch} into local main due to conflicts with "
                f"other active preview branches ({', '.join(active) or 'none'})."
            ),
        )
    extra = f" (skipped conflicting preview branches: {', '.join(skipped)})" if skipped else ""
    summary = (
        f"Synced local main onto {remote}/main ({origin_sha[:10]})"
        + (f" with {len(active)} active preview branch(es)" if active else "")
        + extra
        + "."
    )
    return LocalMainResult(
        ok=True,
        message=summary,
        main_sha=tip,
        active_branches=active,
        pruned_branches=pruned,
        skipped_branches=skipped,
    )


def integrate_branch(
    branch: str,
    repo_dir: Path,
    *,
    remote: str = "origin",
    check_github: bool = False,
    expected_head: str = "",
    changed_paths: list[str] | None = None,
    rebuild_frontend: bool = True,
    runner: Runner = default_runner,
) -> LocalMainResult:
    """Merge ``branch`` into the local ``main`` checkout and record it in the preview registry."""
    common_dir = git_common_dir(repo_dir, runner)
    with local_main_lock(common_dir) as locked:
        if not locked:
            return LocalMainResult(
                ok=False,
                message="Local main is locked by another landing command; retry shortly.",
            )
        result = _integrate_branch_unlocked(
            branch,
            repo_dir,
            common_dir,
            remote=remote,
            expected_head=expected_head,
            check_github=check_github,
            runner=runner,
        )
        if result.ok and rebuild_frontend and changed_paths:
            main_wt = find_branch_worktree("main", repo_dir, runner)
            if main_wt is not None:
                result.frontend_rebuilt = maybe_rebuild_frontend_dist(
                    main_wt, changed_paths, runner
                )
        return result


def _integrate_branch_unlocked(
    branch: str,
    repo_dir: Path,
    common_dir: Path | None,
    *,
    remote: str,
    expected_head: str,
    check_github: bool,
    runner: Runner,
) -> LocalMainResult:
    origin_sha = _rev_parse(repo_dir, f"refs/remotes/{remote}/main", runner)
    refs = (expected_head, origin_sha) if expected_head else ()
    main_wt, err = _check_main_worktree(repo_dir, runner, preserve=refs)
    if main_wt is None:
        return LocalMainResult(ok=False, message=err or "Local main unavailable.")
    branch_sha = _rev_parse(repo_dir, f"refs/heads/{branch}", runner)
    if not branch_sha:
        return LocalMainResult(ok=False, message=f"Could not resolve branch {branch}.")
    main_sha = _rev_parse(main_wt, "refs/heads/main", runner)
    reg = load_registry(common_dir)
    base_sha = str(reg.get("base_sha") or "")
    settings = main_wt / SETTINGS_BASELINE
    before = settings.read_bytes() if refs and _preserved_settings(main_wt, refs, runner) else None
    if expected_head:
        # The acceptance path never resets or replays other branches at their
        # moving tips. Bring in upstream additively, retaining all local work.
        if branch_sha != expected_head or not origin_sha:
            return LocalMainResult(False, "Branch or upstream changed before integration.")
        if not _is_ancestor(main_wt, origin_sha, main_sha, runner):
            ok, conflicts, detail = _merge_branch_into_main(
                main_wt, f"{remote}/main", origin_sha, runner
            )
            if not ok:
                return LocalMainResult(
                    False, f"Could not sync {remote}/main: {detail}", conflicts=conflicts
                )
    elif (
        origin_sha
        and origin_sha != base_sha
        and _can_reset_main(main_sha, origin_sha, reg, repo_dir, runner, force=False)
    ):
        return _sync_local_main_unlocked(
            repo_dir,
            common_dir,
            remote=remote,
            drop_branches=set(),
            include_branch=branch,
            check_github=check_github,
            force=False,
            runner=runner,
        )
    ok, conflicts, detail = _merge_branch_into_main(main_wt, branch, branch_sha, runner)
    if not ok:
        existing = [b for b in reg.get("branches") or [] if b != branch]
        return LocalMainResult(
            ok=False,
            main_sha=main_sha,
            conflicts=conflicts,
            active_branches=list(existing),
            message=(
                f"Local main merge of {branch} conflicted"
                + (f" ({', '.join(conflicts[:5])})" if conflicts else "")
                + (f" with active preview branches ({', '.join(existing)})" if existing else "")
                + "; aborted cleanly so the app checkout stays intact."
            ),
        )
    if before is not None and settings.read_bytes() != before:
        return LocalMainResult(
            False, "Settings changed during integration. Verify the preview again."
        )
    tip = detail or _rev_parse(main_wt, "HEAD", runner)
    branches = list(reg.get("branches") or [])
    if branch not in branches:
        branches.append(branch)
    # Only record managed_tip when local main was already managed or matched origin/main;
    # unmanaged local-only commits stay protected against automatic resets.
    was_managed = _can_reset_main(main_sha, origin_sha, reg, repo_dir, runner, force=False)
    save_registry(
        common_dir,
        {
            "base_sha": origin_sha or base_sha,
            "managed_tip": tip if was_managed else str(reg.get("managed_tip") or ""),
            "branches": branches,
            "heads": {**dict(reg.get("heads") or {}), branch: branch_sha},
        },
    )
    return LocalMainResult(
        ok=True,
        message=f"Integrated {branch} ({branch_sha[:10]}) into local main ({tip[:10]}).",
        main_sha=tip,
        active_branches=branches,
    )
