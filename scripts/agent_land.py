#!/usr/bin/env python3
"""Validate a draft, then prepare its exact revision on local main for testing.

Run agent_land.py after committing. Use --resume to recheck the published
revision without another test run or push. Only after testing and explicit
human approval, a separate --approve revalidates the preview and requests
queue admission for that single SHA. Local-only mode never contacts GitHub.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402
from scripts import agent_done_gate  # noqa: E402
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
        creationflags=NO_WINDOW_CREATIONFLAGS,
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


def queue_when_green(branch: str, runner=run, *, head: str = "", number: int = 0) -> bool:
    """Enqueue only the explicitly approved commit, never arm a later push."""
    pr = _open_pr_info(branch, runner)
    if not pr or not wants_queue(pr) or active_freeze(pr, runner):
        return False
    if not head or not number or pr["number"] != number or pr.get("headRefOid") != head:
        print("PR changed before queue admission. Prepare and test a fresh preview.")
        return False
    if not agent_integrate.eligible(pr):
        return False
    queued = runner(
        [
            "gh",
            "api",
            "graphql",
            "-f",
            f"query={agent_integrate._ENQUEUE}",
            "-f",
            f"id={pr['id']}",
            "-f",
            f"head={head}",
        ]
    )
    if queued.returncode:
        print("Queue admission failed. The merge train can retry this approved head.")
        print(queued.stderr.strip())
        return False
    print(f"Requested queue admission for PR #{number} at {head[:12]}.")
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
    view = runner(
        [
            "gh",
            "pr",
            "view",
            branch,
            "--json",
            "id,number,state,isDraft,labels,headRefOid,autoMergeRequest,isCrossRepository,baseRefName",
        ]
    )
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
            "Waiting for checks, local testing and explicit merge approval",
        ]
    )


def approve_pull_request(branch: str, runner=run) -> bool:
    """An explicit, subsequent decision about an already tested local preview."""
    pr = _open_pr_info(branch, runner)
    head = runner(["git", "rev-parse", "HEAD"]).stdout.strip()
    if not pr or not head or head != pr.get("headRefOid") or pr.get("isCrossRepository"):
        print("No matching open PR. Land the current branch and test it before approving.")
        return False
    number = pr["number"]
    labels = {label["name"] for label in pr["labels"]}
    if labels & agent_integrate.OPT_OUT_LABELS or active_freeze(pr, runner):
        print("Merge opted out or frozen. Approval was not applied.")
        return False
    # The live gate checks local receipt, head, branch, remote main, CI and
    # the current checkout. Never prepare a new preview inside --approve.
    if not report_gate(runner, head=head, number=number):
        return False
    if pr["isDraft"]:
        ready = runner(["gh", "pr", "ready", str(number)])
        if ready.returncode:
            print(ready.stderr)
            return False
    marked = runner(
        [
            "gh",
            "api",
            "--method",
            "POST",
            f"repos/{{owner}}/{{repo}}/statuses/{head}",
            "-f",
            "state=success",
            "-f",
            f"context={agent_integrate.preview_context(number)}",
            "-f",
            "description=Local preview verified and explicitly approved for merge",
        ]
    )
    if marked.returncode:
        print(f"Could not record approval for {head[:12]}: {marked.stderr}")
        return False
    edit = ["gh", "pr", "edit", str(number), "--add-label", AUTO_MERGE_LABEL]
    if AWAITING_APPROVAL_LABEL in labels:
        edit += ["--remove-label", AWAITING_APPROVAL_LABEL]
    labelled = runner(edit)
    if labelled.returncode:
        print(labelled.stderr)
        return False
    return queue_when_green(branch, runner, head=head, number=number)


def open_or_update_pr(branch: str, *, runner=run) -> int:
    """Publish a validation draft. Only a separate --approve can request a merge."""
    existing = _open_pr_info(branch, runner)
    if existing is not None:
        print(f"Updated PR #{existing['number']}. Waiting for GitHub checks.")
        return 0
    _ensure_awaiting_label(runner)
    created = runner(
        [
            "gh",
            "pr",
            "create",
            "--draft",
            "--head",
            branch,
            "--fill",
            "--base",
            "main",
            "--label",
            AWAITING_APPROVAL_LABEL,
        ]
    )
    print(created.stdout + created.stderr)
    return 7 if created.returncode else 0


def _run_static_gates(upstream: str) -> int:
    step("2/6 static gates")
    gates = subprocess.run(  # noqa: S603
        [PY, "scripts/ci/run_gates.py", "--base", upstream, "--pr"],
        cwd=REPO_ROOT,
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    if gates.returncode != 0:
        print("A static gate failed - fix it before landing.")
        return 4
    return 0


def _run_relevant_tests(upstream: str) -> tuple[int, list[str]]:
    step("3/6 relevant tests")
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
                creationflags=NO_WINDOW_CREATIONFLAGS,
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
        closed = run(["gh", "pr", "close", branch, "--comment", "Discarded after local review."])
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


def report_gate(runner=run, *, head: str, number: int) -> bool:
    """Only a live DONE for this PR and commit is a handoff, even on exit zero."""
    gate = runner([PY, "scripts/agent_done_gate.py", "--json"])
    try:
        data = json.loads(gate.stdout)
    except ValueError:
        print(gate.stderr.strip() or "The gate returned no verdict.")
        return False
    if not isinstance(data, dict):
        return False
    print(data.get("message", "The gate gave no answer."))
    return (
        gate.returncode == 0
        and data.get("verdict") == "DONE"
        and data.get("pr") == number
        and data.get("sha") == head
        and all(data.get("checks", {}).get(key) is True for key in ("D1", "D2", "D4", "D5"))
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--resume", action="store_true", help="Recheck the published revision.")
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


def _preview(branch: str, args: argparse.Namespace, head: str, changed_paths: list[str]) -> int:
    """Monitor the published revision without repeating tests or creating a new run."""
    pr = _open_pr_info(branch)
    if not pr or pr.get("isCrossRepository") or pr.get("headRefOid") != head:
        print("The open PR does not match the checked branch. Nothing integrated.")
        return 7
    number = pr["number"]
    ctx = agent_done_gate.Ctx(REPO_ROOT)
    repo = agent_done_gate.repo_from_url(ctx.git_out("remote", "get-url", args.remote) or "")
    if not repo:
        print("Could not identify the GitHub repository.")
        return 7
    config = agent_done_gate.load_config(REPO_ROOT)
    step(f"5/6 wait for GitHub PR #{number} at {head[:12]}")

    def observe() -> pr_checks.Result:
        if ctx.git_out("rev-parse", "HEAD") != head:
            return pr_checks.Result("failed", "Local HEAD changed during validation.")
        return pr_checks.inspect_pr(
            ctx.gh_json_soft, repo, number, head, required=config.get("required_checks") or []
        )

    proof = pr_checks.wait_for_checks(
        observe, budget=float(config.get("wait_budget_hours", 3)) * 3600
    )
    if proof.state != "green":
        print(
            f"No handoff. Inspect PR #{number}. Fix failures, then push a correction. "
            "Use --resume to recheck this revision without repeating local tests."
        )
        return 8
    if args.no_local_main:
        print("No local preview requested. This is not a handoff.")
        return 0
    if run(["git", "fetch", "--quiet", args.remote, "main"]).returncode or (
        ctx.git_out("rev-parse", f"refs/remotes/{args.remote}/main") != proof.base_sha
    ):
        print("GitHub main changed or could not be fetched. Retry with --resume.")
        return 8
    step("6/6 integrate the verified revision into local main")
    result = local_main.integrate_branch(
        branch,
        REPO_ROOT,
        remote=args.remote,
        expected_head=head,
        check_github=True,
        changed_paths=changed_paths,
        rebuild_frontend=not args.no_frontend_build,
    )
    print(result.message)
    if not result.ok:
        return 6
    if any(path.startswith(local_main.FRONTEND_DIR + "/") for path in changed_paths):
        if not result.frontend_rebuilt:
            print("Local frontend bundle not rebuilt. Verify dependencies and retry with --resume.")
            return 6
    verified = local_main.check_tree(branch, head, proof.base_sha, REPO_ROOT)
    print(verified.message)
    if not verified.ok:
        return 6
    local_main.record_evidence(
        REPO_ROOT, branch, head, base=proof.base_sha, number=number, tip=verified.main_sha
    )
    return 0 if report_gate(head=head, number=number) else 8


def _publish_github_and_integrate(
    branch: str,
    upstream: str,
    args: argparse.Namespace,
    changed_paths: list[str],
    head: str,
) -> int:
    step("4/6 publish validation draft")
    if run(["git", "rev-parse", "HEAD"]).stdout.strip() != head:
        print("Local HEAD changed during testing. Test the new revision first.")
        return 6
    if not push_lfs_objects(args.remote, branch, upstream):
        return 6
    # A failed lookup must never be treated as permission to push into
    # a PR with persistent, externally enabled auto-merge.
    ctx = agent_done_gate.Ctx(REPO_ROOT)
    for attempt in range(3):
        try:
            listed = ctx.gh_json(
                [
                    "pr",
                    "list",
                    "--head",
                    branch,
                    "--state",
                    "open",
                    "--json",
                    "autoMergeRequest,isCrossRepository,labels",
                ]
            )
            break
        except agent_done_gate.GateError as exc:
            print(f"Cannot verify PR state: {exc}")
            if attempt == 2:
                return 7
            time.sleep(5 * (attempt + 1))
    if not isinstance(listed, list) or len(listed) > 1:
        print("Cannot establish a unique PR state. No push attempted.")
        return 7
    existing = listed[0] if listed else None
    if existing and (existing.get("autoMergeRequest") or existing.get("isCrossRepository")):
        print("Refusing to update an externally armed PR or a fork.")
        return 7
    if existing and AUTO_MERGE_LABEL in {label["name"] for label in existing["labels"]}:
        print("This PR was already approved. Withdraw the old approval before publishing changes.")
        return 7
    push = run(["git", "push", "--set-upstream", args.remote, f"{head}:refs/heads/{branch}"])
    print(push.stdout + push.stderr)
    if push.returncode != 0:
        print("Push rejected. Never force it: pull, re-run this script.")
        return 6
    pr_code = open_or_update_pr(branch)
    if pr_code != 0:
        return pr_code
    local_main.record_evidence(REPO_ROOT, branch, head)
    return _preview(branch, args, head, changed_paths)


def _validate_worktree(branch: str, args: argparse.Namespace, local_only: bool) -> int:
    if branch in {"main", "HEAD"}:
        base_ref = "main" if local_only else f"{args.remote}/main"
        print("Refusing to land from main: work on a feature branch in your own worktree:")
        print(f"  git worktree add -b <agent>/<topic> <path> {base_ref}")
        return 2
    status = run(["git", "status", "--porcelain", "--untracked-files=no"])
    if status.returncode or status.stdout.strip():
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

    local_only = is_local_only()
    if args.local and not local_only:
        print("Offline landing requires dodaios.localOnly=true.")
        return 2
    if (args.skip_gates or args.skip_tests) and not args.no_push:
        print("Partial checks require --no-push. They cannot prepare a preview.")
        return 2
    if args.approve and (
        args.no_push or args.resume or args.no_local_main or args.sync_main or args.discard
    ):
        print("Approval must be a separate command after local testing.")
        return 2
    if args.sync_main and local_only:
        print("Local-only mode: upstream sync is unavailable.")
        return 2
    if args.sync_main:
        return _handle_sync_main(args.remote, local_only=local_only, force=False)

    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], check=True).stdout.strip()
    if args.discard:
        return _handle_discard(
            branch,
            remote=args.remote,
            local_only=local_only,
            rebuild_frontend=not args.no_frontend_build,
            force=False,
        )
    bad = _validate_worktree(branch, args, local_only)
    if bad != 0:
        return bad
    if args.approve:
        return 0 if approve_pull_request(branch) else 7
    if args.resume:
        head = run(["git", "rev-parse", "HEAD"], check=True).stdout.strip()
        if local_only or args.no_push or local_main.evidence(REPO_ROOT, branch).get("head") != head:
            print("No matching checked revision. Run a normal landing first.")
            return 2
        paths = run(["git", "diff", "--name-only", f"{args.remote}/main...HEAD"], check=True)
        return _preview(branch, args, head, paths.stdout.splitlines())

    upstream = "main" if local_only else f"{args.remote}/main"
    step(f"1/6 update {branch} against {upstream}")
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

    head = run(["git", "rev-parse", "HEAD"], check=True).stdout.strip()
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
        print("Local only. GitHub checks remain unverified. No acceptance or merge approval.")
        return 0
    return _publish_github_and_integrate(branch, upstream, args, changed_paths, head)


if __name__ == "__main__":
    sys.exit(main())
