#!/usr/bin/env python3
"""Land a coding agent's branch: check and push for CI.

One command for every coding agent working in its own worktree or clone::

    python scripts/agent_land.py              # check and push draft PR for CI
    python scripts/agent_land.py --approve    # explicit user request, queue on green
    python scripts/agent_land.py --repair WHY # same-scope repair under that approval
    python scripts/agent_land.py --discard    # close PR without changing local main
    python scripts/agent_land.py --sync-main  # fast-forward local main to origin/main
    python scripts/agent_land.py --resume     # verify the pushed head without a new push

What default landing does, in order — stopping at the first real problem:

1. **Update against ``<remote>/main``** — rebase before the branch's first push;
   once the branch is already pushed (follow-up prompts in the same chat), never
   rebase so every push stays a clean fast-forward onto the same PR (merge
   ``<remote>/main`` only when there is an actual conflict).
2. **Static gates** — ``scripts/ci/run_gates.py``, the same set CI runs.
3. **Relevant tests** — ``scripts/ci/select_tests.py`` picks the test files
   the diff can affect and ``scripts/ci/run_tests_parallel.py`` runs them in
   isolated processes. PR CI runs before approval.
4. Push the branch and open a draft PR. Test UI changes in Dodaios Dev.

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

from scripts import agent_done_gate, merge_consent  # noqa: E402
from scripts.ci import agent_integrate, local_main, merge_freeze, pr_checks  # noqa: E402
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


def queue_when_green(branch: str, runner=run, *, head: str = "") -> bool:
    """Request the queue for an approved head after verification."""
    view = runner(["gh", "pr", "view", branch, "--json", "number,isDraft,labels"])
    try:
        pull_request = json.loads(view.stdout or "null") if view.returncode == 0 else None
    except ValueError:
        pull_request = None
    if not isinstance(pull_request, dict):
        print("Cannot confirm queue eligibility. Retry with --resume.")
        return False
    if not wants_queue(pull_request):
        print("Draft or opted out: not asking GitHub to queue it.")
        return False
    freeze = active_freeze(pull_request, runner)
    if freeze is not None:
        print(f"Not requesting auto-merge: {merge_freeze.describe(freeze)}.")
        print("Use --resume once the freeze is lifted.")
        return False
    args = ["gh", "pr", "merge", branch, "--auto", "--squash"]
    if head:
        args.extend(["--match-head-commit", head])
    asked = runner(args)
    if asked.returncode != 0:
        print("GitHub did not accept the queue request. Recheck with --resume.")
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
    fields = (
        "number,state,isDraft,labels,headRefOid,body,autoMergeRequest,headRefName,"
        "isCrossRepository,baseRefName,reviewDecision"
    )
    view = runner(["gh", "pr", "view", branch, "--json", fields])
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
            "CI runs before approval; waiting for human approval before merge",
            "--force",
        ]
    )


def _approval_context(
    branch: str, pr: dict, runner=run, *, for_review: bool = False
) -> tuple[Path, str]:
    labels = {label.get("name") for label in pr.get("labels") or []}
    if (
        pr.get("isCrossRepository") is not False
        or pr.get("baseRefName") != "main"
        or pr.get("headRefName") != branch
        or (
            not for_review
            and (
                pr.get("reviewDecision") == "CHANGES_REQUESTED"
                or labels & agent_integrate.OPT_OUT_LABELS
            )
        )
    ):
        raise ValueError(
            "This PR cannot be approved automatically. Check its target and review status."
        )
    slug = agent_done_gate.repo_from_url(
        runner(["git", "remote", "get-url", "origin"]).stdout.strip()
    )
    common = runner(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"]
    ).stdout.strip()
    if not slug or not common:
        raise ValueError("Cannot identify the shared checkout.")
    return Path(common), slug


def _consent(branch: str, pr: dict, runner=run) -> merge_consent.Consent | None:
    common, repo = _approval_context(branch, pr, runner)
    return merge_consent.lookup(common, repo, pr["number"], branch, pr["headRefOid"])


def approve_pull_request(branch: str, runner=run, *, resume: bool = False) -> bool:
    """An explicit chat instruction authorizes this scope, never an unchecked merge."""
    pr = _open_pr_info(branch, runner)
    head = runner(["git", "rev-parse", "HEAD"]).stdout.strip()
    if not pr or not head or pr.get("headRefOid") != head:
        print("Approval requires the exact pushed PR head.")
        return False
    try:
        common, repo = _approval_context(branch, pr, runner)
        number = pr["number"]
        if not resume:
            merge_consent.grant(common, repo, number, branch, head, "chat")
        consent = merge_consent.lookup(common, repo, number, branch, head)
        if not consent:
            print("No merge instruction for this PR revision.")
            return False
    except (ValueError, OSError) as exc:
        print(f"Cannot confirm merge approval: {exc}")
        return False
    ctx = agent_done_gate.Ctx(cwd=REPO_ROOT, run=lambda cmd, cwd: runner(cmd))
    proof = pr_checks.inspect_pr(
        ctx.gh_json_soft, repo, number, head, required=["CI gate", "CodeQL"]
    )
    if proof.state != "green":
        print(proof.reason)
        print(
            "Merge intent retained. Repair failures with --repair REASON or recheck with --resume."
        )
        return False
    evidence = agent_done_gate._dev_evidence_error(ctx, head, pr.get("body") or "")
    if evidence:
        print(evidence)
        return False
    current = _open_pr_info(branch, runner)
    if not current or current.get("number") != number or current.get("headRefOid") != head:
        print("The PR changed during verification.")
        return False
    try:
        confirmed = _consent(branch, current, runner)
    except ValueError as exc:
        print(exc)
        return False
    if confirmed != consent:
        print("Merge consent changed during verification.")
        return False
    if current.get("isDraft"):
        ready = runner(["gh", "pr", "ready", branch])
        if ready.returncode != 0:
            print((ready.stdout + ready.stderr).strip())
            return False
    if not queue_when_green(str(number), runner, head=head):
        return False
    if AWAITING_APPROVAL_LABEL in {label["name"] for label in current.get("labels") or []}:
        runner(["gh", "pr", "edit", branch, "--remove-label", AWAITING_APPROVAL_LABEL])
    return True


def open_or_update_pr(branch: str, *, approve: bool = False, runner=run) -> int:
    """Open or update ``branch``'s draft PR without auto-merge (unless ``approve=True``)."""
    existing = _open_pr_info(branch, runner)
    if existing is not None:
        if approve:
            print(f"PR #{existing.get('number')} updated; approving now.")
            return 0 if approve_pull_request(branch, runner) else 7
        labels = {str(label.get("name", "")) for label in existing.get("labels") or []}
        if AUTO_MERGE_LABEL in labels or existing.get("autoMergeRequest"):
            print("An existing merge request cannot approve a different revision.")
            return 7
        if existing.get("isDraft"):
            print(f"Draft PR #{existing.get('number')} updated (GitHub CI runs on drafts).")
        else:
            print(f"PR #{existing.get('number')} updated (GitHub CI runs for the new commit).")
        print(
            "Awaiting a merge instruction in chat or Feature reviews. Use "
            "`python scripts/agent_land.py --approve` only on explicit instruction."
        )
        return 0
    if approve:
        print("Open a draft and wait for CI before approval.")
        return 7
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
        print("Could not create a labelled draft. Check repository permissions.")
    print(created.stdout + created.stderr)
    if created.returncode != 0:
        return 7
    print(
        "Draft PR opened (GitHub CI started). Approve with "
        "`python scripts/agent_land.py --approve` only on explicit instruction."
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


def _handle_sync_main(remote: str, *, local_only: bool) -> int:
    if local_only:
        print("Sync unavailable while GitHub is paused.")
        return 2
    checkout = _find_branch_worktree("main", run)
    if checkout is None or run(["git", "fetch", "--quiet", remote, "main"]).returncode:
        return 2
    git = ["git", "-C", str(checkout)]
    status = run([*git, "status", "--porcelain"])
    target = f"{remote}/main"
    if (
        status.returncode
        or status.stdout.strip()
        or run([*git, "merge-base", "--is-ancestor", "HEAD", target]).returncode
    ):
        print("Local main has edits or independent commits. Left untouched.")
        return 6
    result = run([*git, "merge", "--ff-only", target])
    print((result.stdout + result.stderr).strip())
    return result.returncode


def _handle_discard(branch: str, *, local_only: bool) -> int:
    if branch == "main" or local_only:
        print("Cannot close main or contact GitHub in local-only mode.")
        return 2
    closed = run(["gh", "pr", "close", branch])
    print((closed.stdout + closed.stderr).strip())
    return closed.returncode


def _maybe_rebuild_local_frontend(changed_paths: list[str], rebuild_frontend: bool) -> None:
    if not rebuild_frontend or not changed_paths:
        return
    main_wt = _find_branch_worktree("main", run)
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
    parser.add_argument("--agent", help="reviewer-facing task or agent name")
    parser.add_argument("--view", help="initial preview section, e.g. settings")
    parser.add_argument(
        "--repair",
        metavar="REASON",
        help="Explain a same-scope fix and reuse the original PR merge instruction.",
    )
    parser.add_argument(
        "--new-review",
        action="store_true",
        help="Withdraw prior consent and publish a new draft for functional changes.",
    )
    parser.add_argument("--resume", action="store_true", help="Recheck the pushed head.")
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
        help="Record the user merge instruction and queue the checked commit.",
    )
    parser.add_argument(
        "--discard",
        action="store_true",
        help="Close this branch PR without touching main.",
    )
    parser.add_argument(
        "--sync-main",
        action="store_true",
        help="Fast-forward clean local main to <remote>/main.",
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
    if runner(["git", "fetch", "--quiet", remote, "main"]).returncode:
        return None
    if would_conflict_with_upstream(f"{remote}/main", runner):
        return None
    step("approve open pull request (HEAD already pushed, conflict-free)")
    if not approve_pull_request(branch, runner):
        return 7
    report_gate()
    return 0


def _pause_for_update(branch: str, pr: dict, runner=run) -> None:
    """Do not push under a standing label or active queue request."""
    labels = {label["name"] for label in pr.get("labels") or []}
    commands = []
    if AUTO_MERGE_LABEL in labels:
        commands.append(["gh", "pr", "edit", branch, "--remove-label", AUTO_MERGE_LABEL])
    if pr.get("autoMergeRequest"):
        commands.append(["gh", "pr", "merge", branch, "--disable-auto"])
    if AWAITING_APPROVAL_LABEL not in labels:
        commands.append(["gh", "pr", "edit", branch, "--add-label", AWAITING_APPROVAL_LABEL])
    if not pr.get("isDraft"):
        commands.append(["gh", "pr", "ready", branch, "--undo"])
    for cmd in commands:
        if runner(cmd).returncode:
            raise ValueError("Could not pause the existing merge before updating the branch.")
    current = _open_pr_info(branch, runner)
    if (
        not current
        or not current.get("isDraft")
        or current.get("autoMergeRequest")
        or current.get("number") != pr["number"]
        or current.get("headRefOid") != pr["headRefOid"]
        or AUTO_MERGE_LABEL in {label["name"] for label in current.get("labels") or []}
    ):
        raise ValueError("The PR moved or is still eligible for merging.")
    _approval_context(branch, current, runner, for_review=True)


def _prepare_update(
    branch: str, existing: dict | None, repair: str | None, new_review: bool, runner=run
):
    if not existing:
        if repair or new_review:
            raise ValueError("This action requires an existing open PR.")
        return None
    armed = existing.get("autoMergeRequest") or any(
        label["name"] == AUTO_MERGE_LABEL for label in existing.get("labels") or []
    )
    if not repair and not new_review:
        if not armed and existing.get("headRefOid") and _consent(branch, existing, runner):
            if runner(["git", "rev-parse", "HEAD"]).stdout.strip() != existing["headRefOid"]:
                raise ValueError("Classify the change: --repair REASON or --new-review.")
        if armed:
            raise ValueError("Use --repair REASON for a fix or --new-review for changed behavior.")
        return None
    common, repo = _approval_context(branch, existing, runner, for_review=new_review)
    candidate = None
    if repair:
        approved = _consent(branch, existing, runner)
        if not approved:
            raise ValueError("No matching prior approval. Publish for review without --repair.")
        head = runner(["git", "rev-parse", "HEAD"]).stdout.strip()
        candidate = merge_consent.repair_scope(approved, head, repair, runner)
    _pause_for_update(branch, existing, runner)
    if new_review:
        merge_consent.revoke(common, repo, existing["number"])
    return (common, candidate) if candidate else None


def _publish_github(
    branch: str,
    upstream: str,
    args: argparse.Namespace,
) -> int:
    step("4/4 push PR for CI")
    if not push_lfs_objects(args.remote, branch, upstream):
        return 6
    existing = _open_pr_info(branch)
    try:
        update = _prepare_update(
            branch, existing, getattr(args, "repair", None), getattr(args, "new_review", False), run
        )
    except ValueError as exc:
        print(exc)
        return 7
    if update:
        merge_consent.carry(*update)
        print(f"Same-scope repair under approval of {update[1].original[:10]}. Fresh CI required.")
    source = update[1].head if update else "HEAD"
    push = run(["git", "push", "--set-upstream", args.remote, f"{source}:refs/heads/{branch}"])
    print(push.stdout + push.stderr)
    if push.returncode != 0:
        print("Push rejected. Never force it: pull, re-run this script.")
        return 6
    pr_code = 0 if update else open_or_update_pr(branch, approve=args.approve)
    if pr_code != 0:
        return pr_code
    return _wait_for_head(branch)


def _wait_for_head(branch: str) -> int:
    pr = _open_pr_info(branch)
    head = run(["git", "rev-parse", "HEAD"], check=True).stdout.strip()
    if not pr or pr.get("headRefOid") != head:
        print("No matching pushed PR head. Recheck with --resume after GitHub updates.")
        return 7
    from scripts.previews import center, client

    try:
        approved = _consent(branch, pr, run)
    except ValueError as exc:
        print(exc)
        return 7
    key = (
        None
        if approved
        else client.register(
            pr["number"],
            head,
            os.environ.get("JARVIS_PREVIEW_AGENT", ""),
            os.environ.get("JARVIS_PREVIEW_VIEW", "chats"),
        )
    )
    ctx = agent_done_gate.Ctx(cwd=REPO_ROOT)
    repo = agent_done_gate.repo_from_url(ctx.git_out("remote", "get-url", "origin") or "")
    proof = pr_checks.wait_for_checks(
        lambda: pr_checks.inspect_pr(
            ctx.gh_json_soft, repo, pr["number"], head, required=["CI gate", "CodeQL"]
        )
    )
    if proof.state != "green":
        print(proof.reason)
        if not approved and proof.state == "failed":
            center.request(dict(action="failed", key=key))
        return 7
    if approved:
        print(f"Rechecking merge consent for PR #{pr['number']} at {head[:10]}.")
        if not approve_pull_request(branch, run, resume=True):
            return 7
        report_gate()
        return 0
    status = center.request(dict(action="verified", key=key))
    if status["row"]["ui"] and not status["row"]["evidence"]:
        print(
            f"After browser testing: python scripts/dev_preview.py {pr['number']} --tested "
            '"steps and observed result" --browser-proof'
        )
        if status["row"].get("ui"):
            print('Provide 2-5 local PNGs using repeated --screenshot PATH "caption".')
        return 7
    current = _open_pr_info(branch)
    if not current or current.get("headRefOid") != head or current.get("number") != pr["number"]:
        print("The PR changed during verification.")
        return 7
    if status["row"].get("stage") != "ready":
        print("Review feedback or a pending action blocks handoff.")
        return 7
    print(f"Send the reviewer this link: {center.URL}/#{key}")
    if status["row"].get("photos"):
        from scripts import dev_preview
        from scripts.previews import runtime, screens

        directory = screens.folder(runtime.cache_root(dev_preview.main_checkout(REPO_ROOT)), key)
        for photo in status["row"]["photos"]:
            print(f"![{photo['caption']}]({(directory / (photo['digest'] + '.png')).as_posix()})")
    gate = run([PY, "scripts/agent_done_gate.py"])
    print((gate.stdout + gate.stderr).strip())
    return gate.returncode


def _validate_worktree(branch: str, args: argparse.Namespace, local_only: bool) -> int:
    if branch == "main":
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
    if args.agent:
        os.environ["JARVIS_PREVIEW_AGENT"] = args.agent
    if args.view:
        os.environ["JARVIS_PREVIEW_VIEW"] = args.view
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    if (args.skip_gates or args.skip_tests) and not args.no_push:
        print("Skipping checks is only supported for --no-push diagnostics.")
        return 2
    local_only = args.local or is_local_only()
    if (args.repair is not None or args.new_review) and (
        local_only
        or args.approve
        or args.resume
        or args.no_push
        or args.discard
        or args.sync_main
        or args.remote != "origin"
        or (args.repair is not None and (args.new_review or not args.repair.strip()))
    ):
        print("Choose either --repair REASON or --new-review for a normal origin PR push.")
        return 2
    if args.sync_main:
        return _handle_sync_main(args.remote, local_only=local_only)

    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], check=True).stdout.strip()
    if args.discard:
        return _handle_discard(branch, local_only=local_only)
    bad = _validate_worktree(branch, args, local_only)
    if bad != 0:
        return bad
    if args.resume:
        if local_only or args.approve or args.no_push:
            return 2
        return _wait_for_head(branch)
    if args.approve and not args.no_push:
        fast = _try_fast_approve(args.remote, branch)
        if fast is not None:
            return fast
        print("Approval requires the already tested, conflict-free pushed head.")
        return 7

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
    return _publish_github(branch, upstream, args)


if __name__ == "__main__":
    sys.exit(main())
