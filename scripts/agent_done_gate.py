#!/usr/bin/env python3
"""Agent done gate: a coding agent may end its turn only when its work has landed.

Each Stop hook calls this script (see ``docs/agent-done-gate.md``).

    DONE   green PR verified on local main for testing, or approved merge
           verified on main and locally
    NONE   no branch work to land
    HOLD   on hold, opted out, or landed locally with GitHub paused
    WAIT   checks pending or unavailable, merge queue or freeze
    FIX    repair a failure before handing off
    STUCK  the budget ran out or the gate crashed. Report the blocker.

A clean worktree (D1) and a pushed commit (D2) are necessary. Until the
person approves a merge, require the exact PR head, green GitHub checks
(D4) and that head on local main (D5). On approval, follow the PR to
merge (D3), check CI on main (D4), sync local main (D5) and check that
fixed issues closed (D6). A draft label never proves CI or approves a merge.

Which branches belong to a session: the branch checked out in the hook's
``cwd`` plus every branch the session created or pushed, read from the
commands in its transcript (sessions often ``cd`` into a worktree while the
hook still reports the main checkout).

Usage::

    python scripts/agent_done_gate.py                 # check, human output
    python scripts/agent_done_gate.py --json
    python scripts/agent_done_gate.py --wait [SECONDS] # poll while WAIT
    python scripts/agent_done_gate.py --hold "user wants it local"
    python scripts/agent_done_gate.py --release
    python scripts/agent_done_gate.py --hook claude|codex|kimi < hook.json

Exit codes: 0 = DONE, NONE or HOLD, 3 = continue (WAIT/FIX), 4 = STUCK.
The hook protocols express permission to stop separately from success.

stdlib + ``git`` + ``gh`` only; Windows, macOS and Linux.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# The oldest Python this repository supports (pyproject `requires-python`).
MIN_PYTHON = (3, 11)
# Not `datetime.UTC` (3.11): everything down to the hand-over below must run on
# an older interpreter too.
UTC = timezone.utc  # noqa: UP017


def _python_candidates() -> list[str]:
    """Interpreters to try, best first: this checkout's, the main checkout's, then PATH."""
    roots = [REPO_ROOT]
    try:
        common = subprocess.run(
            [
                "git",
                "-C",
                str(REPO_ROOT),
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        common = ""
    # A worktree has no virtual environment of its own; the checkout it belongs to has.
    if common and Path(common).parent not in roots:
        roots.append(Path(common).parent)
    found = [
        str(root / ".venv" / sub)
        for root in roots
        for sub in ("bin/python", "Scripts/python.exe")
        if (root / ".venv" / sub).is_file()
    ]
    names = ("python3.14", "python3.13", "python3.12", "python3.11", "python", "python3")
    found += [path for path in map(shutil.which, names) if path]
    return found


def _is_supported(python: str) -> bool:
    probe = f"import sys; raise SystemExit(sys.version_info < {MIN_PYTHON!r})"
    try:
        return subprocess.run([python, "-c", probe], timeout=20, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _rerun_on_supported_python(argv: list[str]) -> int:
    """Hand this run to a supported interpreter.

    The Stop hook starts the gate with whatever `python` or `python3` is first
    on PATH. On macOS that is the system's 3.9, on which the gate crashed at
    import, and the hook swallowed the crash: no agent on that machine was
    ever checked. The gate now finds a supported interpreter itself.
    """
    for python in _python_candidates():
        if os.path.realpath(python) != os.path.realpath(sys.executable) and _is_supported(python):
            return subprocess.call([python, str(Path(__file__).resolve()), *argv])
    need = ".".join(map(str, MIN_PYTHON))
    print(
        f"Agent done gate: needs Python {need} or newer and found none; nothing was verified.",
        file=sys.stderr,
    )
    # May stop: a gate that cannot run must never trap a session.
    return 0


if __name__ == "__main__" and sys.version_info < MIN_PYTHON:
    sys.exit(_rerun_on_supported_python(sys.argv[1:]))

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402
from scripts.ci import agent_integrate, local_main, merge_freeze, pr_checks  # noqa: E402

#: ``run(cmd, cwd)`` or ``run(cmd, cwd, timeout=seconds)``.
Runner = Callable[..., subprocess.CompletedProcess]
#: Commands that only read (or call GitHub) are given up on after this long.
READ_TIMEOUT_S = 120.0
#: A git command that writes a work tree is never killed on a short timer: killed
#: mid-write, it leaves ``index.lock`` behind and a checkout half way to the new
#: commit, which then blocks every later update until someone cleans up by hand.
GIT_WRITE_TIMEOUT_S = 30 * 60.0

MAY_STOP = ("DONE", "NONE", "HOLD", "STUCK")
MUST_CONTINUE = ("WAIT", "FIX")
EXIT_STOP, EXIT_CONTINUE, EXIT_STUCK = 0, 3, 4
# Worst first: the session's verdict is the worst over its branches.
SEVERITY = {"FIX": 5, "WAIT": 4, "STUCK": 3, "HOLD": 2, "DONE": 1, "NONE": 0}

OPT_OUT_LABELS = {"no-auto-merge", "do-not-merge", "wip", "needs-human"}
AUTO_MERGE_LABEL = "auto-merge"
AWAITING_APPROVAL_LABEL = "awaiting-approval"
CONFIG_PATH = ".github/agent-done-gate.json"
DEFAULT_CONFIG: dict[str, object] = {
    "base": "main",
    "required_checks": ["CI gate", "CodeQL"],
    "main_workflows": [".github/workflows/ci.yml"],
    "wait_budget_hours": 3.0,
    "fix_budget_blocks": 8,
    "hook_wait_seconds": 480,
    "poll_seconds": 90,
}
STATE_DIR = "agent-done-gate"
LAND_HINT = "python scripts/agent_land.py"
GATE_HINT = "python scripts/agent_done_gate.py"
LOCAL_ONLY_KEY = "dodaios.localOnly"


def is_local_only(ctx: Ctx) -> bool:
    """True when the repository is in local-only mode (GitHub paused)."""
    return (ctx.git_out("config", "--bool", LOCAL_ONLY_KEY) or "").lower() == "true"


_RUN_ACTIVE = {"queued", "in_progress", "waiting", "pending", "requested"}

# Commands that create or publish a branch. Matched only inside command
# strings of the transcript, never inside tool output.
_BRANCH_PATTERNS = (
    re.compile(r"worktree\s+add(?:\s+-{1,2}[\w-]+)*?\s+-[bB]\s+([\w./-]+)"),
    re.compile(r"\b(?:checkout\s+-[bB]|switch\s+-[cC])\s+([\w./-]+)"),
    re.compile(r"\bpush\b(?:\s+-{1,2}[\w-]+)*\s+[\w.-]+\s+(?:HEAD:)?(?:refs/heads/)?([\w./-]+)"),
)
_COMMAND_KEYS = {"command", "cmd", "arguments"}

# GitHub's closing keywords ("Fixes #12" closes issue 12 when the PR merges).
_CLOSING_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b:?\s+#(\d+)", re.IGNORECASE)
# The PR only refers to the issue and must not close it.
_REFERS_RE = re.compile(
    r"\b(?:refs?|references?|related\s+to|part\s+of|see)\b:?\s+#(\d+)", re.IGNORECASE
)
_MENTION_RE = re.compile(r"(?<![\w/&])#(\d+)\b")
#: An open PR names at most this many numbers the gate looks up on GitHub.
_MAX_ISSUE_LOOKUPS = 10


class GateError(Exception):
    """An unavailable fact blocks the verdict until the next poll."""


# --------------------------------------------------------------------------
# Plumbing
# --------------------------------------------------------------------------


def default_runner(
    cmd: list[str], cwd: Path | None = None, *, timeout: float = READ_TIMEOUT_S
) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(  # noqa: S603
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(cmd, 127, "", str(exc))


@dataclass
class Ctx:
    cwd: Path
    run: Runner = default_runner
    now: Callable[[], float] = time.time
    config: dict = field(default_factory=lambda: dict(DEFAULT_CONFIG))
    repo: str = ""
    common_dir: Path | None = None
    _freeze: tuple[float, object] | None = None

    def git(
        self, *args: str, cwd: Path | None = None, timeout: float | None = None
    ) -> subprocess.CompletedProcess:
        if timeout is None:
            return self.run(["git", *args], cwd or self.cwd)
        return self.run(["git", *args], cwd or self.cwd, timeout=timeout)

    def git_out(self, *args: str, cwd: Path | None = None) -> str | None:
        proc = self.git(*args, cwd=cwd)
        return proc.stdout.strip() if proc.returncode == 0 else None

    def gh_json(self, args: list[str]) -> object:
        proc = self.run(["gh", *args], self.cwd)
        if proc.returncode != 0:
            raise GateError(f"gh {' '.join(args[:3])} failed: {(proc.stderr or '').strip()[:200]}")
        try:
            return json.loads(proc.stdout or "null")
        except ValueError as exc:
            raise GateError(f"gh {' '.join(args[:3])} returned no JSON") from exc

    def gh_json_soft(self, args: list[str]) -> object:
        try:
            return self.gh_json(args)
        except GateError:
            return None

    @property
    def base(self) -> str:
        return str(self.config.get("base") or "main")

    def freeze(self, exempt: int | None) -> merge_freeze.Freeze | None:
        """The active merge freeze, cached for ten minutes per gate process."""
        if self._freeze is None or self.now() - self._freeze[0] > 600:
            found = merge_freeze.freezes(self.repo, self.gh_json_soft)
            self._freeze = (self.now(), found)
        for freeze in self._freeze[1]:  # type: ignore[union-attr]
            if not freeze.expired and freeze.number != exempt:
                return freeze
        return None


@dataclass
class Verdict:
    verdict: str
    reason: str
    next: str = ""
    branch: str = ""
    pr: int | None = None
    sha: str = ""
    checks: dict[str, bool] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    # True when the branch needs no more watching (landed, deleted, closed).
    forget: bool = False

    @property
    def may_stop(self) -> bool:
        return self.verdict in MAY_STOP


def repo_from_url(url: str) -> str:
    match = re.search(r"github\.com[:/]+([^/]+)/([^/]+?)(?:\.git)?/?$", url.strip())
    return f"{match.group(1)}/{match.group(2)}" if match else ""


def load_config(root: Path) -> dict:
    config = dict(DEFAULT_CONFIG)
    path = root / CONFIG_PATH
    try:
        config.update(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return config


def worktrees(ctx: Ctx) -> dict[str, Path]:
    """branch name -> worktree path, from ``git worktree list --porcelain``."""
    out = ctx.git_out("worktree", "list", "--porcelain") or ""
    found: dict[str, Path] = {}
    path: Path | None = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            path = Path(line[len("worktree ") :])
        elif line.startswith("branch refs/heads/") and path is not None:
            found[line[len("branch refs/heads/") :]] = path
    return found


def is_ancestor(ctx: Ctx, older: str, newer: str, cwd: Path | None = None) -> bool:
    return ctx.git("merge-base", "--is-ancestor", older, newer, cwd=cwd).returncode == 0


# --------------------------------------------------------------------------
# Which branches belong to this session
# --------------------------------------------------------------------------


def _command_strings(node: object, inside: bool = False):  # noqa: ANN202
    if isinstance(node, dict):
        for key, value in node.items():
            # Some runners pass a shell tool's program as a raw input string.
            tool_input = key == "input" and node.get("type") == "custom_tool_call"
            yield from _command_strings(value, inside or key in _COMMAND_KEYS or tool_input)
    elif isinstance(node, list):
        for value in node:
            yield from _command_strings(value, inside)
    elif inside and isinstance(node, str):
        yield node


def branches_in_transcript(text: str) -> list[str]:
    """Branches the session created or pushed, in order of first mention."""
    found: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or not any(word in line for word in ("worktree", "checkout", "switch", "push")):
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        for command in _command_strings(record):
            for pattern in _BRANCH_PATTERNS:
                for match in pattern.finditer(command):
                    name = match.group(1).rstrip(".")
                    if name and name not in found:
                        found.append(name)
    return found


# --------------------------------------------------------------------------
# Session state (budget, remembered branches, holds)
# --------------------------------------------------------------------------


def _state_root(ctx: Ctx) -> Path | None:
    return ctx.common_dir / STATE_DIR if ctx.common_dir else None


def _safe(name: str) -> str:
    return re.sub(r"[^\w.-]", "_", name)[:120]


def load_state(ctx: Ctx, session: str) -> dict:
    root = _state_root(ctx)
    if not root or not session:
        return {}
    try:
        return json.loads((root / "sessions" / f"{_safe(session)}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(ctx: Ctx, session: str, state: dict) -> None:
    root = _state_root(ctx)
    if not root or not session:
        return
    path = root / "sessions" / f"{_safe(session)}.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=1), encoding="utf-8")
    except OSError:
        pass


def hold_path(ctx: Ctx, branch: str) -> Path | None:
    root = _state_root(ctx)
    return root / "holds" / f"{_safe(branch)}.json" if root else None


def read_hold(ctx: Ctx, branch: str) -> str | None:
    path = hold_path(ctx, branch)
    try:
        return str(json.loads(path.read_text("utf-8")).get("reason") or "on hold") if path else None
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------
# One branch
# --------------------------------------------------------------------------


def own_changes(porcelain: str, ignored: list[str]) -> tuple[list[str], list[str]]:
    """(tracked, untracked) changed paths from ``git status --porcelain``.

    Build output and runtime folders (``ignore_dirty`` in the config) change
    on every local build or app run; they are nobody's unfinished work.
    """
    tracked: list[str] = []
    untracked: list[str] = []
    for line in porcelain.splitlines():
        if len(line) < 4:
            continue
        path = line[3:].split(" -> ")[-1].strip().strip('"')
        if any(fnmatch.fnmatch(path, glob) for glob in ignored):
            continue
        (untracked if line.startswith("??") else tracked).append(path)
    return tracked, untracked


def in_merge_queue(ctx: Ctx, number: int) -> bool:
    owner, name = ctx.repo.split("/", 1)
    query = (
        "query($o:String!,$n:String!,$p:Int!){repository(owner:$o,name:$n)"
        "{pullRequest(number:$p){mergeQueueEntry{state}}}}"
    )
    data = ctx.gh_json(
        [
            "api",
            "graphql",
            "-f",
            f"query={query}",
            "-f",
            f"o={owner}",
            "-f",
            f"n={name}",
            "-F",
            f"p={number}",
        ]
    )
    try:
        return bool(data["data"]["repository"]["pullRequest"]["mergeQueueEntry"])  # type: ignore[index]
    except (KeyError, TypeError) as exc:
        raise GateError(f"GitHub could not confirm the queue status of PR #{number}") from exc


def main_ci_state(ctx: Ctx, sha: str) -> tuple[str, str]:
    """('success'|'pending'|'failure', detail) for the main workflows at ``sha``.

    A failed or cancelled run for ``sha`` is forgiven when a later main commit
    that contains ``sha`` has a green run of the same workflow.
    """
    workflows = [str(w) for w in ctx.config.get("main_workflows") or []]
    data = ctx.gh_json(
        ["api", f"repos/{ctx.repo}/actions/runs?branch={ctx.base}&event=push&per_page=100"]
    )
    runs = data.get("workflow_runs", []) if isinstance(data, dict) else []
    if workflows:
        runs = [r for r in runs if r.get("path") in workflows or r.get("name") in workflows]
    # A previous success must not hide a newer pending, skipped or failed run.
    by_workflow: dict[str, dict[str, dict]] = {}
    for run in sorted(runs, key=lambda r: (r.get("created_at") or "", r.get("id") or 0)):
        path, name = run.get("path"), run.get("name")
        key = str(name if name in workflows else path or name)
        by_workflow.setdefault(key, {})[str(run.get("head_sha"))] = run
    expected = (
        set(workflows) if workflows else {key for key, group in by_workflow.items() if sha in group}
    )
    if not expected:
        return "pending", f"no main CI run for {sha[:10]} yet"
    failures: list[str] = []
    pending: list[str] = []
    for key in sorted(expected):
        group = by_workflow.get(key, {})
        mine = group.get(sha)
        if any(
            run.get("status") == "completed"
            and run.get("conclusion") == "success"
            and (head == sha or is_ancestor(ctx, sha, head))
            for head, run in reversed(group.items())
        ):
            continue
        label = (mine or {}).get("name") or key
        if not mine or mine.get("status") in _RUN_ACTIVE:
            pending.append(str(label))
        else:
            failures.append(f"{label} ({mine.get('conclusion')}): {mine.get('html_url', '')}")
    if failures:
        return "failure", "; ".join(failures)
    if pending:
        return "pending", ", ".join(pending)
    return "success", ""


def index_lock(checkout: Path) -> Path | None:
    """The ``index.lock`` of the work tree at ``checkout`` (a main or a linked worktree)."""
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


def _make_local_main_runner(ctx: Ctx) -> local_main.Runner:
    """Adapt ``ctx.run`` for ``scripts.ci.local_main`` (passes env only for real subprocesses)."""
    if ctx.run is default_runner:
        return local_main.default_runner

    def adapted(
        cmd: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[str]:
        del env
        if timeout is None:
            return ctx.run(cmd, cwd or ctx.cwd)
        return ctx.run(cmd, cwd or ctx.cwd, timeout=timeout)

    return adapted


def sync_local_main(ctx: Ctx, sha: str, *, merged_branch: str = "") -> tuple[bool, str]:
    """D5: make the local main contain ``sha`` (resyncing managed previews when active)."""
    base = ctx.base
    trees = worktrees(ctx)
    if ctx.git_out("rev-parse", "--verify", "--quiet", f"refs/heads/{base}") is None:
        return False, f"no local {base} branch"
    reg = local_main.load_registry(ctx.common_dir)
    managed_tip = str(reg.get("managed_tip") or "")
    tracked_branches = list(reg.get("branches") or [])
    if managed_tip or (merged_branch and merged_branch in tracked_branches):
        if ctx.git("fetch", "--quiet", "origin", base).returncode:
            return False, "Could not fetch the merged main. Local previews are untouched."
        res = local_main.sync_local_main(
            ctx.cwd,
            remote="origin",
            merged_sha=sha,
            drop_branches={merged_branch} if merged_branch else set(),
            check_github=True,
            runner=_make_local_main_runner(ctx),
        )
        if res.ok and not is_ancestor(ctx, sha, f"refs/heads/{base}"):
            return False, f"local {base} still lacks {sha[:10]} after sync"
        return res.ok, res.message
    if is_ancestor(ctx, sha, f"refs/heads/{base}"):
        return True, ""
    ctx.git("fetch", "--quiet", "origin", base)
    checkout = trees.get(base)
    if checkout is None:
        ctx.git("fetch", "--quiet", "origin", f"{base}:{base}")
    else:
        lock = index_lock(checkout)
        if lock is not None and lock.exists():
            # Another git command (the app following main, a person's pull) is
            # writing that checkout, or one was killed: either way, not ours to touch.
            return False, (
                f"the local {base} at {checkout} is being updated by another git command; "
                f"left as it is"
            )
        ctx.git(
            "merge",
            "--ff-only",
            "--quiet",
            f"origin/{base}",
            cwd=checkout,
            timeout=GIT_WRITE_TIMEOUT_S,
        )
    if is_ancestor(ctx, sha, f"refs/heads/{base}"):
        return True, f"fast-forwarded the local {base}"
    where = f" at {checkout}" if checkout else ""
    return False, (
        f"the local {base} checkout{where} could not be fast-forwarded (local edits or "
        f"commits of its own); it was left untouched"
    )


def _numbers(pattern: re.Pattern[str], text: str) -> list[int]:
    seen: list[int] = []
    for match in pattern.finditer(text):
        number = int(match.group(1))
        if number not in seen:
            seen.append(number)
    return seen


def _pr_text(pr: dict) -> str:
    return "\n".join((str(pr.get("title") or ""), str(pr.get("body") or "")))


def fixed_issues(pr: dict) -> list[int]:
    """Issues the PR says it fixes: GitHub's own list plus closing keywords."""
    numbers: list[int] = []
    for ref in pr.get("closingIssuesReferences") or []:
        number = ref.get("number") if isinstance(ref, dict) else None
        if isinstance(number, int) and number not in numbers:
            numbers.append(number)
    text = _pr_text(pr)
    for number in _numbers(_CLOSING_RE, text):
        if number not in numbers:
            numbers.append(number)
    return numbers


def open_issue(ctx: Ctx, number: int) -> bool:
    """True for an open issue of this repository; False for a PR, closed, unknown."""
    found = ctx.gh_json_soft(["api", f"repos/{ctx.repo}/issues/{number}"])
    if not isinstance(found, dict) or found.get("pull_request"):
        return False
    return str(found.get("state") or "").lower() == "open"


def undecided_issues(ctx: Ctx, pr: dict) -> list[int]:
    """Open issues the PR names without saying whether it fixes them."""
    text = _pr_text(pr)
    decided = set(fixed_issues(pr)) | set(_numbers(_REFERS_RE, text))
    named = [n for n in _numbers(_MENTION_RE, text) if n not in decided and n != pr.get("number")]
    return [n for n in named[:_MAX_ISSUE_LOOKUPS] if open_issue(ctx, n)]


_PR_LIST_BASE_FIELDS = (
    "number,state,isDraft,labels,headRefOid,mergeCommit,mergeStateStatus,"
    "autoMergeRequest,title,isCrossRepository,body"
)
_PR_LIST_FIELDS = f"{_PR_LIST_BASE_FIELDS},closingIssuesReferences"


def _list_branch_prs(ctx: Ctx, branch: str) -> object:
    """List PRs for ``branch``, falling back when an older ``gh`` lacks closingIssuesReferences."""
    base_args = [
        "pr",
        "list",
        "-R",
        ctx.repo,
        "--head",
        branch,
        "--base",
        ctx.base,
        "--state",
        "all",
        "--limit",
        "5",
        "--json",
    ]
    try:
        return ctx.gh_json([*base_args, _PR_LIST_FIELDS])
    except GateError as exc:
        if "Unknown JSON field" in str(exc) and "closingIssuesReferences" in str(exc):
            return ctx.gh_json([*base_args, _PR_LIST_BASE_FIELDS])
        raise


def _approval_state(ctx: Ctx, pr: dict, number: int, head: str) -> str:
    """A label can survive a push. Only approval for this revision counts."""
    if pr.get("isDraft"):
        return "review"
    if pr.get("autoMergeRequest") is not None or in_merge_queue(ctx, number):
        return "merging"
    labels = {str(label.get("name")) for label in pr.get("labels") or []}
    if AUTO_MERGE_LABEL in labels and agent_integrate.preview_approved(
        ctx.gh_json, ctx.repo, number, head
    ):
        return "approved"
    return "review"


def _evaluate_open_pr(ctx: Ctx, pr: dict, verdict: Verdict, place: str, loose: str) -> Verdict:
    """Verify CI before requesting either local testing or queue progress."""
    number = int(pr["number"])
    branch, local = verdict.branch, verdict.sha
    checks = verdict.checks
    checks["D4"] = False
    if pr.get("mergeStateStatus") == "DIRTY":
        verdict.verdict, verdict.reason = "FIX", f"PR #{number} conflicts with {ctx.base}"
        verdict.next = f"Run `{LAND_HINT}` in {place} and resolve conflicts."
        return verdict

    proof = pr_checks.inspect_pr(
        ctx.gh_json_soft, ctx.repo, number, local, required=ctx.config.get("required_checks") or []
    )
    if proof.state != "green":
        verdict.reason = f"PR #{number} at {local[:10]}: {proof.reason}"
        if proof.state == "failed":
            verdict.verdict = "FIX"
            verdict.next = (
                f"Inspect `gh pr checks {number}`. Diagnose the failure, fix it on {branch} "
                f"and publish the correction with `{LAND_HINT}`. Do not retry an unchanged failure."
            )
        else:
            verdict.next = f"Wait for verifiable GitHub results: `{GATE_HINT} --wait`."
        return verdict

    checks["D4"] = True
    approval = _approval_state(ctx, pr, number, local)
    if approval != "review":
        labels = {str(label.get("name")) for label in pr.get("labels") or []}
        freeze = None if merge_freeze.FREEZE_LABEL in labels else ctx.freeze(exempt=number)
        if freeze is not None:
            verdict.reason = f"PR #{number} is green; {merge_freeze.describe(freeze)}"
            verdict.next = f"Do not request auto-merge yet. Wait: `{GATE_HINT} --wait`."
        elif approval == "approved":
            verdict.reason = f"PR #{number} is approved and waiting for merge train admission"
            verdict.next = f"Wait for the merge train with `{GATE_HINT} --wait`."
        else:
            verdict.reason = f"PR #{number} is green and on its way into the merge queue"
            verdict.next = f"Wait for the merge: `{GATE_HINT} --wait`."
        return verdict

    # A follow-up commit can arrive while GitHub is being queried.
    if ctx.git_out("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}") != local:
        checks["D2"] = False
        verdict.verdict, verdict.reason = "FIX", f"{branch} changed during verification"
        verdict.next = f"Check the new revision and run `{LAND_HINT}` in {place}."
        return verdict
    preview = local_main.verify_preview(
        branch, local, proof.base_sha, ctx.cwd, number=number, runner=_make_local_main_runner(ctx)
    )
    checks["D5"] = preview.ok
    if not preview.ok:
        verdict.verdict = "FIX"
        verdict.reason = f"PR #{number} needs a local {ctx.base} preview. {preview.message}"
        verdict.next = (
            f"Run `{LAND_HINT} --resume` in {place} for a locally checked head. "
            f"If this revision has no local checks, run `{LAND_HINT}`."
        )
        return verdict
    verdict.verdict = "DONE"
    verdict.reason = (
        f"PR #{number} at {local[:10]} passed GitHub checks and is on local {ctx.base}; "
        "awaiting approval"
    )
    verdict.next = f"Test locally. Only after explicit merge approval run `{LAND_HINT} --approve`."
    if loose:
        verdict.notes.append(loose)
    return verdict


def evaluate_branch(
    ctx: Ctx, branch: str, worktree: Path | None, *, local_only: bool = False
) -> Verdict:
    base = ctx.base
    held = read_hold(ctx, branch)
    if held:
        return Verdict("HOLD", f"branch {branch} is on hold: {held}", branch=branch)
    local = ctx.git_out("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
    if local is None:
        return Verdict(
            "NONE", f"branch {branch} does not exist locally", branch=branch, forget=True
        )
    dirty = ""
    untracked: list[str] = []
    if worktree is not None:
        # Not git_out: stripping would eat the leading status column.
        proc = ctx.git("status", "--porcelain", cwd=worktree)
        if proc.returncode != 0:
            return Verdict("FIX", f"could not check git status in {worktree}", branch=branch)
        status = proc.stdout
        ignored = [str(glob) for glob in ctx.config.get("ignore_dirty") or []]
        tracked, untracked = own_changes(status, ignored)
        if tracked:
            # `status` also lists files whose only change is a line ending or
            # a timestamp; `diff` compares content after normalization.
            diff = ctx.git("diff", "--name-only", "HEAD", cwd=worktree)
            if diff.returncode == 0:
                changed = set(diff.stdout.split("\n"))
                tracked = [path for path in tracked if path in changed]
        dirty = "\n".join(tracked)
    where = f" in {worktree}" if worktree else ""
    place = str(worktree) if worktree else "its worktree"
    loose = ""
    if untracked:
        more = " ..." if len(untracked) > 5 else ""
        loose = f"untracked files{where} are in no commit: {', '.join(untracked[:5])}{more}"
    if local_only:
        checks = {"D1": not dirty}
        if dirty:
            return Verdict(
                "FIX",
                f"uncommitted changes{where} (local-only mode)",
                next=(
                    f"Commit your own paths and land locally onto {base}: "
                    f"run `{LAND_HINT}` in {place}."
                ),
                branch=branch,
                checks=checks,
            )
        checks["D5"] = base in worktrees(ctx) and is_ancestor(ctx, local, f"refs/heads/{base}")
        if not checks["D5"]:
            return Verdict(
                "FIX",
                f"branch {branch}{where} has not landed on local {base}",
                next=f"Land locally onto {base}: run `{LAND_HINT}` in {place}.",
                branch=branch,
                checks=checks,
            )
        return Verdict(
            "HOLD",
            f"branch {branch} landed on local {base} in local-only mode; GitHub checks unverified",
            next=f"Once GitHub is restored, run `{LAND_HINT}` in {place} before handoff.",
            branch=branch,
            sha=local,
            checks=checks,
            notes=[loose] if loose else [],
        )
    listed = _list_branch_prs(ctx, branch)
    # A fork's PR can share the branch name; only this repository's own count.
    if not isinstance(listed, list):
        raise GateError(f"GitHub did not return PRs for {branch}")
    own = [p for p in listed if p.get("isCrossRepository") is False]
    prs = sorted(own, key=lambda p: -int(p.get("number", 0)))
    pr = prs[0] if prs else None
    checks = {"D1": not dirty}

    if pr is None:
        count = ctx.git_out("rev-list", "--count", f"origin/{base}..refs/heads/{branch}")
        if count is None:
            raise GateError(f"could not compare {branch} to origin/{base}")
        ahead = int(count)
        if ahead == 0 and not dirty:
            idle = Verdict("NONE", f"branch {branch} has nothing to land", branch=branch)
            if loose:
                idle.notes.append(loose)
            return idle
        what = (
            "uncommitted changes"
            if ahead == 0
            else f"{ahead} commit(s) that are in no pull request"
        )
        return Verdict(
            "FIX",
            f"branch {branch}{where} has {what}",
            next=f"Commit your own paths and land the branch: run `{LAND_HINT}` in {place}.",
            branch=branch,
            checks=checks,
        )

    number = int(pr["number"])
    head = str(pr.get("headRefOid") or "")
    labels = {str(label.get("name")) for label in pr.get("labels") or []}
    state = str(pr.get("state") or "")
    verdict = Verdict("WAIT", "", branch=branch, pr=number, sha=local, checks=checks)

    if dirty:
        verdict.verdict, verdict.reason = "FIX", f"uncommitted changes{where} (PR #{number})"
        verdict.next = (
            f"Commit them and push with `{LAND_HINT}`, or revert them if they are not yours."
        )
        return verdict

    # D2: an open PR must match exactly. A later closed head may contain the work.
    pushed = local == head
    if state in ("MERGED", "CLOSED") and not pushed and head:
        if ctx.git("cat-file", "-e", f"{head}^{{commit}}").returncode != 0:
            ctx.git("fetch", "--quiet", "origin", f"pull/{number}/head")
        pushed = is_ancestor(ctx, local, head)
    checks["D2"] = pushed

    if state == "CLOSED":
        if pushed:
            return Verdict(
                "NONE",
                f"PR #{number} was closed without merging",
                branch=branch,
                pr=number,
                forget=True,
            )
        verdict.verdict, verdict.reason = (
            "FIX",
            f"PR #{number} is closed and {branch} has newer commits",
        )
        verdict.next = f"Land the new commits in a new pull request: run `{LAND_HINT}` in {place}."
        return verdict

    if not pushed:
        verdict.verdict = "FIX"
        verdict.reason = f"local {branch} at {local[:10]} differs from PR #{number} at {head[:10]}"
        verdict.next = f"Reconcile the revisions and run `{LAND_HINT}` in {place}."
        return verdict

    if state == "OPEN":
        checks["D3"] = False
        explicit_draft = bool(pr.get("isDraft")) and AWAITING_APPROVAL_LABEL not in labels
        if explicit_draft or labels & OPT_OUT_LABELS:
            why = (
                "a draft"
                if explicit_draft
                else "labelled " + ", ".join(sorted(labels & OPT_OUT_LABELS))
            )
            return Verdict(
                "HOLD", f"PR #{number} is {why}", branch=branch, pr=number, checks=checks
            )
        undecided = undecided_issues(ctx, pr)
        if undecided:
            listed = ", ".join(f"#{n}" for n in undecided)
            first = undecided[0]
            verdict.verdict = "FIX"
            verdict.reason = (
                f"PR #{number} names open issue {listed} but does not say whether it fixes it"
            )
            verdict.next = (
                f"If PR #{number} fixes issue #{first}, put `Fixes #{first}` in its body "
                f"(`gh pr edit {number} --body-file <file>`) so the merge closes the issue; "
                f"if it only refers to it, write `Refs #{first}` instead."
            )
            return verdict
        return _evaluate_open_pr(ctx, pr, verdict, place, loose)

    if state != "MERGED":
        raise GateError(f"GitHub returned an unknown state for PR #{number}")

    # MERGED
    checks["D3"] = True
    sha = str((pr.get("mergeCommit") or {}).get("oid") or "")
    verdict.sha = sha
    if not sha:
        verdict.reason = f"PR #{number} merged; its merge commit is not visible yet"
        verdict.next = f"Wait: `{GATE_HINT} --wait`."
        return verdict
    ci, detail = main_ci_state(ctx, sha)
    checks["D4"] = ci == "success"
    if ci == "failure":
        verdict.verdict = "FIX"
        verdict.reason = (
            f"CI on {base} is red for the merge commit {sha[:10]} of PR #{number}: {detail}"
        )
        verdict.next = (
            "Find the cause; if it is this change, land a fix (or a revert) in a new pull "
            f"request from a fresh branch off origin/{base}."
        )
        return verdict
    if ci == "pending":
        verdict.reason = (
            f"PR #{number} merged; CI on {base} is still running for {sha[:10]} ({detail})"
        )
        verdict.next = f"Wait for it: `{GATE_HINT} --wait`."
        return verdict
    still_open = [n for n in fixed_issues(pr) if open_issue(ctx, n)]
    checks["D6"] = not still_open
    if still_open:
        first = still_open[0]
        verdict.verdict = "FIX"
        verdict.reason = (
            f"PR #{number} merged and fixes issue "
            + ", ".join(f"#{n}" for n in still_open)
            + ", which is still open"
        )
        verdict.next = (
            f"Close it: `gh issue close {first} -R {ctx.repo} --reason completed "
            f'--comment "Fixed by #{number}."`'
        )
        return verdict
    ok, note = sync_local_main(ctx, sha, merged_branch=branch)
    checks["D5"] = ok
    if not ok:
        verdict.verdict, verdict.reason = "FIX", f"PR #{number} merged but {note}"
        verdict.next = f"Preserve local {base} edits and retry `{GATE_HINT}`."
        return verdict
    done = Verdict(
        "DONE",
        f"PR #{number} merged, CI on {base} green for {sha[:10]}",
        branch=branch,
        pr=number,
        sha=sha,
        checks=checks,
        forget=True,
    )
    if note:
        done.notes.append(note)
    if loose:
        done.notes.append(loose)
    return done


# --------------------------------------------------------------------------
# Session
# --------------------------------------------------------------------------


def session_branches(ctx: Ctx, transcript: Path | None, state: dict) -> list[str]:
    branches: list[str] = list(state.get("branches") or [])
    current = ctx.git_out("rev-parse", "--abbrev-ref", "HEAD")
    if current and current not in ("HEAD", ctx.base) and current not in branches:
        branches.insert(0, current)
    if transcript is not None:
        try:
            with transcript.open("rb") as handle:
                offset = int(state.get("scanned", 0) or 0)
                if offset > transcript.stat().st_size:
                    offset = 0
                handle.seek(offset)
                data = handle.read()
                # Stop at the last full line: a half-written record is read next time.
                cut = data.rfind(b"\n") + 1
                text = data[:cut].decode("utf-8", "replace")
                state["scanned"] = offset + cut
        except OSError:
            text = ""
        for name in branches_in_transcript(text):
            if name not in branches and name != ctx.base:
                branches.append(name)
    state["branches"] = branches
    return branches


def evaluate(ctx: Ctx, transcript: Path | None = None, state: dict | None = None) -> Verdict:
    state = state if state is not None else {}
    top = ctx.git_out("rev-parse", "--show-toplevel")
    if top is None:
        return Verdict("NONE", f"{ctx.cwd} is not a git repository")
    common = ctx.git_out("rev-parse", "--path-format=absolute", "--git-common-dir")
    ctx.common_dir = Path(common) if common else None
    ctx.config = load_config(Path(top))
    ctx.repo = repo_from_url(ctx.git_out("remote", "get-url", "origin") or "")
    branches = session_branches(ctx, transcript, state)
    if not branches:
        return Verdict("NONE", "no branch work in this session")
    local_only = is_local_only(ctx)
    if not local_only:
        if not ctx.repo:
            return Verdict("FIX", "cannot verify GitHub checks without a GitHub origin")
        if ctx.git("fetch", "--quiet", "origin", ctx.base).returncode:
            return Verdict("WAIT", f"could not fetch origin/{ctx.base}; GitHub checks unverified")
    trees = worktrees(ctx)
    if not trees:
        return Verdict("FIX", "cannot inspect the local Git worktrees")
    results = []
    for name in branches:
        try:
            result = evaluate_branch(ctx, name, trees.get(name), local_only=local_only)
        except GateError as exc:
            result = Verdict(
                "WAIT",
                f"cannot verify {name}: {exc}",
                next=f"Retry `{GATE_HINT} --wait`.",
                branch=name,
            )
        results.append(result)
    # Landed, deleted or closed branches are forgotten; an empty new branch is
    # kept, since its commits may arrive by a push the transcript never shows.
    state["branches"] = [r.branch for r in results if not r.forget]
    worst = max(results, key=lambda r: SEVERITY[r.verdict])
    others = [r for r in results if r is not worst and r.verdict in MUST_CONTINUE]
    if others:
        worst.notes.append("also: " + "; ".join(f"{r.verdict} {r.reason}" for r in others))
    for result in results:
        if result.verdict == "DONE" and result is not worst:
            worst.notes.extend(result.notes)
    return worst


def apply_budget(ctx: Ctx, verdict: Verdict, state: dict) -> Verdict:
    """Turn a WAIT/FIX that does not move into STUCK, so a session can end."""
    if verdict.verdict not in MUST_CONTINUE:
        state.pop("budget", None)
        return verdict
    now = ctx.now()
    key = f"{verdict.verdict}:{verdict.branch}:{verdict.pr}:{verdict.sha}"
    if verdict.verdict == "FIX":
        key += ":" + hashlib.sha256(verdict.reason.encode("utf-8")).hexdigest()[:12]
    budget = state.get("budget") or {}
    if budget.get("key") != key:
        budget = {"key": key, "since": now, "blocks": 0}
    budget["blocks"] = int(budget.get("blocks", 0)) + 1
    state["budget"] = budget
    wait_limit = float(ctx.config.get("wait_budget_hours", 3.0)) * 3600
    fix_limit = int(ctx.config.get("fix_budget_blocks", 8))
    over = (verdict.verdict == "WAIT" and now - float(budget["since"]) > wait_limit) or (
        verdict.verdict == "FIX" and budget["blocks"] > fix_limit
    )
    if not over:
        return verdict
    stuck = Verdict(
        "STUCK",
        f"{verdict.verdict} did not move: {verdict.reason}",
        next="Stop and tell the user exactly what is blocking and what you tried.",
        branch=verdict.branch,
        pr=verdict.pr,
        sha=verdict.sha,
        checks=verdict.checks,
        notes=verdict.notes,
    )
    return stuck


def message(verdict: Verdict) -> str:
    lines = [f"Agent done gate: {verdict.verdict}: {verdict.reason}."]
    if verdict.next:
        lines.append(verdict.next)
    lines.extend(f"Note: {note}." for note in verdict.notes)
    if verdict.verdict in MUST_CONTINUE:
        lines.append(
            f"You are done when `{GATE_HINT}` says DONE. Only if the user told you not to land "
            f'this branch: `{GATE_HINT} --hold "<their words>"`.'
        )
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Entry points
# --------------------------------------------------------------------------


def check(
    ctx: Ctx,
    *,
    session: str = "",
    transcript: Path | None = None,
    wait_seconds: float = 0,
    budget: bool = True,
) -> Verdict:
    state = {}
    # The state lives in the git common dir, known only after the first look.
    probe = ctx.git_out("rev-parse", "--path-format=absolute", "--git-common-dir")
    ctx.common_dir = Path(probe) if probe else None
    state = load_state(ctx, session)
    verdict = evaluate(ctx, transcript, state)
    deadline = ctx.now() + wait_seconds
    poll = max(1.0, float(ctx.config.get("poll_seconds", 90)))
    while verdict.verdict == "WAIT" and ctx.now() + poll <= deadline:
        time.sleep(poll)
        verdict = evaluate(ctx, None, state)
    if budget and session:
        verdict = apply_budget(ctx, verdict, state)
    # Read by the desktop app (pane status) without asking GitHub again.
    state["last"] = {
        "verdict": verdict.verdict,
        "reason": verdict.reason,
        "next": verdict.next,
        "pr": verdict.pr,
        "sha": verdict.sha,
        "branch": verdict.branch,
        "cwd": str(ctx.cwd),
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    save_state(ctx, session, state)
    return verdict


def hook_output(cli: str, verdict: Verdict) -> tuple[str, str, int]:
    """(stdout, stderr, exit code) in the CLI's own Stop-hook dialect."""
    text = message(verdict)
    if cli in ("claude", "codex"):
        if verdict.verdict in MUST_CONTINUE:
            return json.dumps({"decision": "block", "reason": text}), "", 0
        if verdict.verdict in ("DONE", "STUCK", "HOLD") or verdict.notes:
            return json.dumps({"systemMessage": text}), "", 0
        return "", "", 0
    if cli == "kimi":
        if verdict.verdict in MUST_CONTINUE:
            return "", text, 2
        return text if verdict.verdict != "NONE" else "", "", 0
    raise ValueError(f"unknown hook dialect {cli!r}")


def _set_hold(ctx: Ctx, reason: str | None) -> int:
    branch = ctx.git_out("rev-parse", "--abbrev-ref", "HEAD") or ""
    common = ctx.git_out("rev-parse", "--path-format=absolute", "--git-common-dir")
    ctx.common_dir = Path(common) if common else None
    path = hold_path(ctx, branch)
    if not branch or branch == "HEAD" or path is None:
        print("No branch checked out here; nothing to hold.")
        return 2
    if reason is None:
        path.unlink(missing_ok=True)
        print(f"Released {branch}: the gate checks it again.")
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).isoformat(timespec="seconds")
    path.write_text(json.dumps({"reason": reason, "since": stamp}), encoding="utf-8")
    print(f"{branch} is on hold ({reason}). Tell the user it was not landed.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cwd", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--wait", nargs="?", type=float, const=540.0, default=0.0)
    parser.add_argument("--hook", choices=("claude", "codex", "kimi"))
    parser.add_argument("--session", default="")
    parser.add_argument("--transcript", type=Path, default=None)
    parser.add_argument("--hold", metavar="REASON")
    parser.add_argument("--release", action="store_true")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    payload: dict = {}
    if args.hook:
        try:
            payload = json.loads(sys.stdin.read() or "{}")
        except ValueError:
            payload = {}
    cwd = args.cwd or Path(payload.get("cwd") or os.getcwd())
    ctx = Ctx(cwd=cwd)
    if args.hold is not None or args.release:
        return _set_hold(ctx, None if args.release else args.hold)

    session = args.session or str(payload.get("session_id") or "")
    transcript = args.transcript or (
        Path(payload["transcript_path"]) if payload.get("transcript_path") else None
    )
    wait = args.wait
    if args.hook and not wait:
        wait = float(load_config(cwd).get("hook_wait_seconds", 480))
    try:
        verdict = check(
            ctx,
            session=session,
            transcript=transcript,
            wait_seconds=wait,
            budget=bool(args.hook or session),
        )
    except Exception as exc:  # noqa: BLE001 - report the crash without trapping the session
        verdict = Verdict(
            "STUCK",
            f"the gate could not check ({type(exc).__name__}: {exc})",
            next="Report the blocker. Nothing was verified.",
        )

    if args.hook:
        out, err, code = hook_output(args.hook, verdict)
        if out:
            print(out)
        if err:
            print(err, file=sys.stderr)
        return code
    if args.json:
        extra = {"may_stop": verdict.may_stop, "message": message(verdict)}
        print(json.dumps(asdict(verdict) | extra, indent=1))
    else:
        print(message(verdict))
    if verdict.verdict == "STUCK":
        return EXIT_STUCK
    return EXIT_STOP if verdict.may_stop else EXIT_CONTINUE


if __name__ == "__main__":
    sys.exit(main())
