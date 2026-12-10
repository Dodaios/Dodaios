#!/usr/bin/env python3
"""Land a coding agent's branch: check, push for CI, and integrate into local ``main``.

One command for every coding agent working in its own worktree or clone::

    python scripts/agent_land.py              # check, push draft PR (CI deferred), merge local main
    python scripts/agent_land.py --approve    # mark ready + add auto-merge -> starts CI & queues
    python scripts/agent_land.py --discard    # close PR and rebuild local main without this branch
    python scripts/agent_land.py --sync-main  # resync local main onto origin/main + open previews
    python scripts/agent_land.py --direct     # admin only: push straight to main

What default landing does, in order — stopping at the first real problem:

1. **Update against ``<remote>/main``** — rebase before the branch's first push;
   once the branch is already pushed (follow-up prompts in the same chat), never
   rebase so every push stays a clean fast-forward onto the same PR (merge
   ``<remote>/main`` only when there is an actual conflict).
2. **Static gates** — ``scripts/ci/run_gates.py``, the same set CI runs.
3. **Relevant tests** — ``scripts/ci/select_tests.py`` picks the test files
   the diff can affect and ``scripts/ci/run_tests_parallel.py`` runs them in
   isolated processes. The full suite runs in CI once approved.
4. **Push & local integration** — upload Git LFS objects, push the branch and
   open or update its **draft** pull request (labelled ``awaiting-approval``;
   GitHub CI skips drafts to save runner minutes until ``--approve`` marks the
   PR ready), then merge the branch into local ``main`` via
   ``scripts/ci/local_main.py`` so you can test it immediately in the desktop app.

It never stashes, never force-pushes, and refuses a dirty worktree: the main
checkout is shared with other sessions, so this belongs in your own worktree.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.ci import agent_integrate, local_main, merge_freeze  # noqa: E402
from scripts.ci.select_tests import SMOKE  # noqa: E402

PY = sys.executable
LOCAL_ONLY_KEY = "dodaios.localOnly"
AWAITING_APPROVAL_LABEL = agent_integrate.AWAITING_APPROVAL_LABEL
AUTO_MERGE_LABEL = agent_integrate.OPT_IN_LABEL


def run(cmd: list[str], *, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        cmd,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def is_local_only(runner=run) -> bool:
    """True when the repo is in local-only mode (GitHub paused)."""
    out = runner(["git", "config", "--bool", LOCAL_ONLY_KEY])
    return out.returncode == 0 and out.stdout.strip().lower() == "true"


def _find_branch_worktree(branch: str, runner=run) -> Path | None:
    """Return the worktree path where ``branch`` is checked out, if any."""
    listed = runner(["git", "worktree", "list", "--porcelain"])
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


def land_local_main(branch: str, runner=run) -> bool:
    """Fast-forward local ``main`` to HEAD without touching GitHub (local-only mode)."""
    head = runner(["git", "rev-parse", "HEAD"])
    if head.returncode != 0 or not head.stdout.strip():
        print("Could not resolve HEAD.")
        return False
    head_sha = head.stdout.strip()
    old_main_proc = runner(["git", "rev-parse", "refs/heads/main"])
    old_main = old_main_proc.stdout.strip() if old_main_proc.returncode == 0 else ""
    if old_main == head_sha:
        print(f"Local main already contains {branch} ({head_sha[:10]}).")
        return True
    main_wt = _find_branch_worktree("main", runner)
    if main_wt is not None:
        if (main_wt / ".git" / "index.lock").exists():
            print(f"Local main at {main_wt} is locked by another git command; retry shortly.")
            return False
        ff = runner(["git", "-C", str(main_wt), "merge", "--ff-only", "--quiet", head_sha])
        if ff.returncode != 0:
            print((ff.stdout + ff.stderr).strip())
            print(
                "Could not fast-forward local main (moved or conflicting edits); "
                "re-run this script."
            )
            return False
    else:
        upd = runner(["git", "update-ref", "refs/heads/main", head_sha, old_main])
        if upd.returncode != 0:
            print((upd.stdout + upd.stderr).strip())
            print("Could not update refs/heads/main; re-run this script.")
            return False
    print(f"Landed {branch} locally onto main ({head_sha[:10]}).")
    return True


def step(title: str) -> None:
    print(f"\n== {title}", flush=True)


def wants_queue(pull_request: dict) -> bool:
    """Whether a pull request may be queued on green: open for merging and not opted out."""
    labels = {str(label.get("name", "")) for label in pull_request.get("labels") or []}
    return not pull_request.get("isDraft") and not labels & agent_integrate.OPT_OUT_LABELS


def queue_when_green(branch: str, runner=run) -> bool:
    """Ask GitHub to add an approved pull request to the merge queue once its checks pass.

    Called only after explicit approval (``--approve``). Never blocking: a refusal
    leaves the approved pull request to the merge train.
    """
    view = runner(["gh", "pr", "view", branch, "--json", "number,isDraft,labels"])
    try:
        pull_request = json.loads(view.stdout or "null") if view.returncode == 0 else None
    except ValueError:
        pull_request = None
    if not isinstance(pull_request, dict):
        print("Could not read the pull request; the merge train lands it when green.")
        return False
    if not wants_queue(pull_request):
        print("Draft or opted out: not asking GitHub to queue it.")
        return False
    freeze = active_freeze(pull_request, runner)
    if freeze is not None:
        print(f"Not requesting auto-merge: {merge_freeze.describe(freeze)}.")
        print("Run this script again once the freeze is lifted.")
        return False
    asked = runner(["gh", "pr", "merge", branch, "--auto", "--squash"])
    if asked.returncode != 0:
        print("GitHub did not accept auto-merge; the merge train lands it when green.")
        print((asked.stdout + asked.stderr).strip())
        return False
    print(f"PR #{pull_request.get('number')} joins the merge queue by itself once CI is green.")
    return True


def active_freeze(pull_request: dict, runner=run) -> merge_freeze.Freeze | None:
    """The merge freeze another pull request holds on main, if any (never blocking)."""
    repo = runner(["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"])
    if repo.returncode != 0 or not repo.stdout.strip():
        return None

    def gh_json(args: list[str]) -> object:
        out = runner(["gh", *args])
        try:
            return json.loads(out.stdout or "null") if out.returncode == 0 else None
        except ValueError:
            return None

    number = pull_request.get("number")
    return merge_freeze.active_freeze(
        repo.stdout.strip(), gh_json, exempt=int(number) if number else None
    )


def lfs_paths(paths: list[str], runner=run) -> list[str]:
    """The paths among ``paths`` that ``.gitattributes`` routes through Git LFS."""
    found: list[str] = []
    for start in range(0, len(paths), 200):  # far below the Windows command-line limit
        attrs = runner(["git", "check-attr", "-z", "filter", "--", *paths[start : start + 200]])
        if attrs.returncode != 0:
            continue
        fields = attrs.stdout.split("\0")
        triples = zip(fields[0::3], fields[1::3], fields[2::3], strict=False)
        found += [path for path, _attr, value in triples if value == "lfs"]
    return found


def push_lfs_objects(remote: str, branch: str, upstream: str, runner=run) -> bool:
    """Upload the branch's LFS objects before the push (architecture 8.4).

    ``core.hooksPath`` keeps git-lfs's own pre-push hook out, so a plain push
    would carry pointers without objects. True when there is nothing to upload
    or the upload worked.
    """
    changed = runner(["git", "diff", "--name-only", "--diff-filter=AM", f"{upstream}...HEAD"])
    paths = [p for p in changed.stdout.splitlines() if p]
    if not lfs_paths(paths, runner):
        return True
    if runner(["git", "lfs", "version"]).returncode != 0:
        print("This branch adds Git LFS files but git-lfs is not installed; install it first.")
        return False
    pushed = runner(["git", "lfs", "push", remote, branch])
    print(pushed.stdout + pushed.stderr)
    if pushed.returncode != 0:
        print("git lfs push failed; the branch was not pushed.")
        return False
    return True


def fetch_remote_branch_sha(remote: str, branch: str, runner=run) -> str:
    """Return the commit SHA of ``<remote>/<branch>`` if it already exists, else ``""``."""
    fetched = runner(["git", "fetch", "--quiet", remote, branch])
    if fetched.returncode != 0:
        return ""
    rev = runner(["git", "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{branch}"])
    return rev.stdout.strip() if rev.returncode == 0 else ""


def would_conflict_with_upstream(upstream: str, runner=run) -> bool:
    """Check in memory whether merging ``upstream`` into HEAD would conflict."""
    probe = runner(["git", "merge-tree", "--write-tree", upstream, "HEAD"])
    return probe.returncode == 1


def update_branch_for_push(
    remote: str,
    branch: str,
    upstream: str,
    resolver_cmd: str,
    *,
    local_only: bool = False,
    runner=run,
    updater=agent_integrate.update,
) -> int:
    """Update ``branch`` against ``upstream`` without rewriting an already-pushed branch.

    Returns ``0`` on success, ``3`` on unresolved conflict, or ``6`` when the remote
    branch moved ahead of HEAD.
    """
    remote_sha = "" if local_only else fetch_remote_branch_sha(remote, branch, runner)
    if remote_sha:
        anc = runner(["git", "merge-base", "--is-ancestor", remote_sha, "HEAD"])
        if anc.returncode != 0:
            print(
                f"Remote branch {remote}/{branch} has newer commits ({remote_sha[:10]}). "
                "Pull them without force-pushing (`git pull --no-rebase`), then re-run."
            )
            return 6
        if not would_conflict_with_upstream(upstream, runner):
            print(
                f"Branch already exists on {remote}/{branch}; keeping commits intact "
                "(no rebase, fast-forward push)."
            )
            return 0
        print(
            f"Branch conflicts with {upstream}; merging {upstream} instead of rebasing "
            "so the pull request stays fast-forward."
        )
        mode = "merge"
    else:
        mode = "rebase"

    report = updater(upstream, mode, resolver_cmd, REPO_ROOT)
    print(report)
    if report["status"] == "conflict":
        print("\nThese files conflict and need a human-quality resolution:")
        unresolved = report.get("unresolved")
        for path in unresolved if isinstance(unresolved, list) else []:
            print(f"  - {path}")
        target = report.get("onto", upstream)
        verb = "merge" if mode == "merge" or report.get("package_move") else "rebase"
        print(
            f"\nRun `git {verb} {target}`, resolve them (keep both sides' intent), "
            f"`git add` them, `git {verb} --continue`, then run this script again."
        )
        return 3
    return 0


def _open_pr_info(branch: str, runner=run) -> dict | None:
    view = runner(["gh", "pr", "view", branch, "--json", "number,state,isDraft,labels"])
    if view.returncode != 0 or not view.stdout.strip():
        return None
    try:
        info = json.loads(view.stdout)
    except ValueError:
        return None
    if not isinstance(info, dict) or str(info.get("state") or "").upper() != "OPEN":
        return None
    return info


def _ensure_awaiting_label(runner=run) -> None:
    runner(
        [
            "gh",
            "label",
            "create",
            AWAITING_APPROVAL_LABEL,
            "--color",
            "fbca04",
            "--description",
            "Integrated locally; waiting for human approval before merge",
            "--force",
        ]
    )


def approve_pull_request(branch: str, runner=run) -> bool:
    """Explicitly approve ``branch``'s open PR: label ``auto-merge`` and request queue."""
    pr = _open_pr_info(branch, runner)
    if pr is None:
        print(f"No open pull request found for {branch}. Run `python scripts/agent_land.py` first.")
        return False
    number = pr.get("number")
    labels = {str(label.get("name", "")) for label in pr.get("labels") or []}
    if pr.get("isDraft"):
        ready = runner(["gh", "pr", "ready", branch])
        if ready.returncode != 0:
            print((ready.stdout + ready.stderr).strip())
            return False
    if AWAITING_APPROVAL_LABEL in labels:
        runner(["gh", "pr", "edit", branch, "--remove-label", AWAITING_APPROVAL_LABEL])
    if AUTO_MERGE_LABEL not in labels:
        added = runner(["gh", "pr", "edit", branch, "--add-label", AUTO_MERGE_LABEL])
        if added.returncode != 0:
            print((added.stdout + added.stderr).strip())
            return False
    print(f"Approved PR #{number} (added `{AUTO_MERGE_LABEL}`).")
    queue_when_green(branch, runner)
    return True


def open_or_update_pr(branch: str, *, approve: bool = False, runner=run) -> int:
    """Open or update ``branch``'s draft PR without auto-merge (unless ``approve=True``)."""
    existing = _open_pr_info(branch, runner)
    if existing is not None:
        if approve:
            print(f"PR #{existing.get('number')} updated; approving now.")
            return 0 if approve_pull_request(branch, runner) else 7
        labels = {str(label.get("name", "")) for label in existing.get("labels") or []}
        if not existing.get("isDraft") and AUTO_MERGE_LABEL in labels:
            print(
                f"PR #{existing.get('number')} updated (already approved with "
                f"`{AUTO_MERGE_LABEL}`; GitHub CI runs for the new commit)."
            )
            queue_when_green(branch, runner)
            return 0
        if existing.get("isDraft"):
            print(f"Draft PR #{existing.get('number')} updated (GitHub CI starts on approval).")
        else:
            print(f"PR #{existing.get('number')} updated (GitHub CI runs for the new commit).")
        print(
            "Awaiting your approval (no auto-merge). Approve with "
            "`python scripts/agent_land.py --approve` or mark Ready + `auto-merge` on GitHub."
        )
        return 0
    if approve:
        created = runner(
            ["gh", "pr", "create", "--fill", "--base", "main", "--label", AUTO_MERGE_LABEL]
        )
        print(created.stdout + created.stderr)
        if created.returncode != 0:
            return 7
        queue_when_green(branch, runner)
        return 0
    _ensure_awaiting_label(runner)
    created = runner(
        [
            "gh",
            "pr",
            "create",
            "--draft",
            "--fill",
            "--base",
            "main",
            "--label",
            AWAITING_APPROVAL_LABEL,
        ]
    )
    if created.returncode != 0:
        created = runner(["gh", "pr", "create", "--draft", "--fill", "--base", "main"])
    print(created.stdout + created.stderr)
    if created.returncode != 0:
        return 7
    print(
        "Draft PR opened (GitHub CI starts only on approval). Approve with "
        "`python scripts/agent_land.py --approve` or mark Ready + `auto-merge` on GitHub."
    )
    return 0


def _run_static_gates(upstream: str) -> int:
    step("2/4 static gates")
    gates = subprocess.run(  # noqa: S603
        [PY, "scripts/ci/run_gates.py", "--base", upstream, "--pr"], cwd=REPO_ROOT, check=False
    )
    if gates.returncode != 0:
        print("A static gate failed - fix it before landing.")
        return 4
    return 0


def _run_relevant_tests(upstream: str) -> tuple[int, list[str]]:
    step("3/4 relevant tests")
    changed = run(["git", "diff", "--name-only", f"{upstream}...HEAD"]).stdout
    changed_paths = [line for line in changed.splitlines() if line]
    with tempfile.TemporaryDirectory(prefix="agent-land-") as tmp:
        changed_file = Path(tmp) / "changed.txt"
        selected = Path(tmp) / "selected.txt"
        changed_file.write_text(changed, encoding="utf-8")
        sel = run(
            [
                PY,
                "scripts/ci/select_tests.py",
                "--changed-from",
                str(changed_file),
                "--out",
                str(selected),
            ]
        )
        print(sel.stdout.strip())
        files = [x for x in selected.read_text(encoding="utf-8").splitlines() if x]
        if "mode=all" in sel.stdout:
            print("The change reaches the whole suite; running the contract guards here.")
            files = list(SMOKE)
            selected.write_text("\n".join(files) + "\n", encoding="utf-8")
        if files:
            tests = subprocess.run(  # noqa: S603
                [
                    PY,
                    "scripts/ci/run_tests_parallel.py",
                    "--files-from",
                    str(selected),
                    "--report",
                    str(Path(tmp) / "report.json"),
                    "--junit-out",
                    str(Path(tmp) / "report.xml"),
                ],
                cwd=REPO_ROOT,
                check=False,
            )
            if tests.returncode != 0:
                print(
                    "Relevant tests failed. If a failure is pre-existing on main, it is in "
                    "scripts/ci/test-baseline-*.json and CI will not block on it."
                )
                return 5, changed_paths
        else:
            print("No test can see this change.")
    return 0, changed_paths


def _handle_sync_main(remote: str, *, local_only: bool, force: bool) -> int:
    if not local_only:
        if run(["git", "fetch", "--quiet", remote, "main"]).returncode != 0:
            print(f"Could not fetch {remote}/main.")
            return 2
    result = local_main.sync_local_main(
        REPO_ROOT, remote=remote, check_github=not local_only, force=force
    )
    print(result.message)
    return 0 if result.ok else 6


def _handle_discard(
    branch: str, *, remote: str, local_only: bool, rebuild_frontend: bool, force: bool
) -> int:
    if branch == "main":
        print("Refusing to discard main.")
        return 2
    if local_only:
        print(
            "Local-only mode is active (GitHub paused); cannot rebuild local main from "
            "origin/main. Revert the commit on a branch or wait until GitHub is restored."
        )
        return 2
    pr = _open_pr_info(branch)
    if pr is not None:
        closed = run(
            ["gh", "pr", "close", branch, "--comment", "Discarded after local review."]
        )
        print((closed.stdout + closed.stderr).strip())
    if run(["git", "fetch", "--quiet", remote, "main"]).returncode != 0:
        print(f"Could not fetch {remote}/main.")
        return 2
    changed = run(["git", "diff", "--name-only", f"{remote}/main...HEAD"]).stdout.splitlines()
    result = local_main.sync_local_main(
        REPO_ROOT, remote=remote, drop_branches={branch}, check_github=True, force=force
    )
    print(result.message)
    if result.ok and rebuild_frontend and changed:
        main_wt = local_main.find_branch_worktree("main", REPO_ROOT)
        if main_wt is not None and local_main.maybe_rebuild_frontend_dist(main_wt, changed):
            print("Rebuilt frontend bundle in local main checkout.")
    return 0 if result.ok else 6


def _maybe_rebuild_local_frontend(changed_paths: list[str], rebuild_frontend: bool) -> None:
    if not rebuild_frontend or not changed_paths:
        return
    main_wt = local_main.find_branch_worktree("main", REPO_ROOT)
    if main_wt is not None and local_main.maybe_rebuild_frontend_dist(main_wt, changed_paths):
        print("Rebuilt frontend bundle in local main checkout.")


def report_gate() -> None:
    """Print what the agent done gate says now, so the next step is in view."""
    step("next: the agent done gate")
    gate = run([PY, "scripts/agent_done_gate.py"])
    print((gate.stdout + gate.stderr).strip() or "The gate gave no answer.")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--direct", action="store_true", help="Push straight to main.")
    parser.add_argument(
        "--pr",
        action="store_true",
        help="Accepted for compatibility: a feature branch always lands through a PR.",
    )
    parser.add_argument(
        "--approve",
        "--merge",
        dest="approve",
        action="store_true",
        help="Approve this branch's PR (add auto-merge and queue it on GitHub).",
    )
    parser.add_argument(
        "--discard",
        action="store_true",
        help="Close this branch's PR and rebuild local main without it.",
    )
    parser.add_argument(
        "--sync-main",
        action="store_true",
        help="Rebuild managed local main onto <remote>/main plus active preview branches.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="With --sync-main or --discard, reset even if local main has unmanaged commits.",
    )
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--skip-gates", action="store_true")
    parser.add_argument("--no-push", action="store_true", help="Check only.")
    parser.add_argument(
        "--no-local-main",
        action="store_true",
        help="Push PR without integrating the branch into local main.",
    )
    parser.add_argument(
        "--no-frontend-build",
        action="store_true",
        help="Skip rebuilding dodaios/ui/web/dist in local main after frontend changes.",
    )
    parser.add_argument(
        "--local",
        action="store_true",
        help="Land onto local main without GitHub (automatic when dodaios.localOnly=true).",
    )
    parser.add_argument(
        "--resolver-cmd",
        default=os.environ.get("CONFLICT_RESOLVER_CMD", ""),
        help="Command that edits conflicted files in place (prompt on stdin).",
    )
    return parser.parse_args(argv)


def _try_fast_approve(remote: str, branch: str, runner=run) -> int | None:
    """Approve immediately when HEAD is pushed and conflict-free with ``<remote>/main``."""
    local_head = runner(["git", "rev-parse", "HEAD"]).stdout.strip()
    remote_sha = fetch_remote_branch_sha(remote, branch, runner)
    if not local_head or remote_sha != local_head:
        return None
    if _open_pr_info(branch, runner) is None:
        return None
    if runner(["git", "fetch", "--quiet", remote, "main"]).returncode == 0:
        if would_conflict_with_upstream(f"{remote}/main", runner):
            return None
    step("approve open pull request (HEAD already pushed, conflict-free)")
    if not approve_pull_request(branch, runner):
        return 7
    report_gate()
    return 0


def _publish_github_and_integrate(
    branch: str,
    upstream: str,
    args: argparse.Namespace,
    changed_paths: list[str],
) -> int:
    step("4/4 push PR and integrate into local main")
    if not push_lfs_objects(args.remote, branch, upstream):
        return 6
    if args.direct:
        push = run(["git", "push", args.remote, "HEAD:main"])
        print(push.stdout + push.stderr)
        if push.returncode != 0:
            print("main moved while checking - run this script again (it updates first).")
            return 6
        return 0
    push = run(["git", "push", "--set-upstream", args.remote, f"HEAD:refs/heads/{branch}"])
    print(push.stdout + push.stderr)
    if push.returncode != 0:
        print("Push rejected. Never force it: pull, re-run this script.")
        return 6
    pr_code = open_or_update_pr(branch, approve=args.approve)
    if pr_code != 0:
        return pr_code
    if not args.no_local_main:
        res = local_main.integrate_branch(
            branch,
            REPO_ROOT,
            remote=args.remote,
            check_github=True,
            changed_paths=changed_paths,
            rebuild_frontend=not args.no_frontend_build,
        )
        print(res.message)
        if res.frontend_rebuilt:
            print("Rebuilt frontend bundle in local main checkout.")
        if not res.ok:
            print(
                "PR was pushed to GitHub for CI, but local main could not merge this branch yet. "
                "Approve/discard conflicting preview branches or run "
                "`python scripts/agent_land.py --sync-main`."
            )
            return 6
    report_gate()
    return 0


def _validate_worktree(branch: str, args: argparse.Namespace, local_only: bool) -> int:
    if branch == "main" and not args.direct:
        base_ref = "main" if local_only else f"{args.remote}/main"
        print("Refusing to land from main: work on a feature branch in your own worktree:")
        print(f"  git worktree add -b <agent>/<topic> <path> {base_ref}")
        return 2
    dirty = run(["git", "status", "--porcelain", "--untracked-files=no"]).stdout.strip()
    if dirty:
        print("Refusing to land: the worktree has uncommitted changes to tracked files.")
        print("Commit your own paths first (git commit -- <paths>); never stash here.")
        return 2
    if args.approve and local_only:
        print("Local-only mode is active (dodaios.localOnly=true); GitHub approval is paused.")
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    local_only = args.local or is_local_only()
    if args.sync_main:
        return _handle_sync_main(args.remote, local_only=local_only, force=args.force)

    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], check=True).stdout.strip()
    if args.discard:
        return _handle_discard(
            branch,
            remote=args.remote,
            local_only=local_only,
            rebuild_frontend=not args.no_frontend_build,
            force=args.force,
        )
    bad = _validate_worktree(branch, args, local_only)
    if bad != 0:
        return bad
    if args.approve and not args.no_push:
        fast = _try_fast_approve(args.remote, branch)
        if fast is not None:
            return fast

    upstream = "main" if local_only else f"{args.remote}/main"
    step(f"1/4 update {branch} against {upstream}")
    if not local_only and run(["git", "fetch", "--quiet", args.remote, "main"]).returncode != 0:
        print(f"Could not fetch {upstream}.")
        return 2
    if run(["git", "merge-base", "HEAD", upstream]).returncode != 0:
        print(f"{branch} shares no history with {upstream} (cut before the 2026-10-27 rewrite).")
        print("Move it onto the new history first:  python scripts/rehome_branch.py")
        return 2
    upd_code = update_branch_for_push(
        args.remote, branch, upstream, args.resolver_cmd, local_only=local_only
    )
    if upd_code != 0:
        return upd_code

    if not args.skip_gates:
        gate_code = _run_static_gates(upstream)
        if gate_code != 0:
            return gate_code

    changed_paths = [
        line
        for line in run(["git", "diff", "--name-only", f"{upstream}...HEAD"]).stdout.splitlines()
        if line
    ]
    if not args.skip_tests:
        test_code, changed_paths = _run_relevant_tests(upstream)
        if test_code != 0:
            return test_code

    if args.no_push:
        print("\nChecks passed; --no-push given, nothing pushed.")
        return 0
    if local_only:
        step("4/4 land locally onto main (GitHub paused)")
        if not land_local_main(branch):
            return 6
        _maybe_rebuild_local_frontend(changed_paths, not args.no_frontend_build)
        report_gate()
        return 0
    return _publish_github_and_integrate(branch, upstream, args, changed_paths)


if __name__ == "__main__":
    sys.exit(main())
