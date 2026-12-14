"""`scripts/agent_done_gate.py`: an agent may stop only when its work has landed."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts import agent_done_gate as gate
from scripts.ci import local_main, merge_freeze, pr_checks

REPO = "acme/widget"
MAIN_SHA = "m" * 40
MERGE_SHA = "s" * 40
HEAD_SHA = "h" * 40
GREEN = pr_checks.Result("green", "GitHub checks passed", base_sha=MAIN_SHA)


class FakeWorld:
    """Answers the git and gh commands the gate runs, from plain fields."""

    def __init__(self, tmp: Path) -> None:
        self.top = tmp / "repo"
        self.common = tmp / "repo" / ".git"
        self.common.mkdir(parents=True, exist_ok=True)
        self.current = "main"
        self.trees: dict[str, Path] = {"main": self.top}
        self.local: dict[str, str] = {"main": MAIN_SHA}
        self.ahead: dict[str, int] = {}
        self.status: dict[Path, str] = {}
        self.eol_only: set[str] = set()
        self.prs: dict[str, list[dict]] = {}
        self.ancestors: set[tuple[str, str]] = set()
        self.main_runs: list[dict] = []
        self.freeze_prs: list[dict] = []
        self.freeze_events: dict[int, list[dict]] = {}
        self.proof = pr_checks.Result("pending", "checks have not registered")
        self.probes: list[tuple[str, int, str, list[str]]] = []
        self.previews: list[tuple[str, str, str, Path, int]] = []
        self.approved: set[tuple[int, str]] = set()
        self.github_unavailable = False
        self.bad_status = False
        self.fetch_fails = False
        self.queued: set[int] = set()
        # number -> the issue as GitHub's REST API answers it.
        self.issues: dict[int, dict] = {}
        self.ff_works = True
        self.is_repo = True
        self.local_only = False
        self.reject_closing_issues_field = False
        self.commands: list[list[str]] = []
        self.timeouts: list[tuple[list[str], float | None]] = []

    def ok(self, cmd: list[str], out: object = "") -> subprocess.CompletedProcess:
        text = out if isinstance(out, str) else json.dumps(out)
        return subprocess.CompletedProcess(cmd, 0, text, "")

    def fail(self, cmd: list[str]) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(cmd, 1, "", "no")

    def __call__(
        self, cmd: list[str], cwd: Path | None = None, timeout: float | None = None
    ) -> subprocess.CompletedProcess:
        self.commands.append(cmd)
        self.timeouts.append((cmd, timeout))
        if cmd[0] == "git":
            return self.git(cmd, cmd[1:], cwd)
        return self.gh(cmd, cmd[1:])

    def git(self, cmd: list[str], args: list[str], cwd: Path | None) -> subprocess.CompletedProcess:
        if not self.is_repo:
            return self.fail(cmd)
        if args[:2] == ["rev-parse", "--show-toplevel"]:
            return self.ok(cmd, str(self.top))
        if args[:3] == ["rev-parse", "--path-format=absolute", "--git-common-dir"]:
            return self.ok(cmd, str(self.common))
        if args[:2] == ["rev-parse", "--abbrev-ref"]:
            return self.ok(cmd, self.current)
        if args[:3] == ["rev-parse", "--verify", "--quiet"]:
            name = args[3].removeprefix("refs/heads/")
            return self.ok(cmd, self.local[name]) if name in self.local else self.fail(cmd)
        if args[:2] == ["remote", "get-url"]:
            return self.ok(cmd, f"https://github.com/{REPO}.git")
        if args[:3] == ["worktree", "list", "--porcelain"]:
            lines = []
            for branch, path in self.trees.items():
                lines += [f"worktree {path}", "HEAD x", f"branch refs/heads/{branch}", ""]
            return self.ok(cmd, "\n".join(lines))
        if args[:2] == ["status", "--porcelain"]:
            return self.fail(cmd) if self.bad_status else self.ok(cmd, self.status.get(cwd, ""))
        if args[:3] == ["diff", "--name-only", "HEAD"]:
            lines = self.status.get(cwd, "").splitlines()
            paths = [line[3:] for line in lines if not line.startswith("??")]
            return self.ok(cmd, "\n".join(p for p in paths if p not in self.eol_only))
        if args[:2] == ["rev-list", "--count"]:
            name = args[2].split("refs/heads/")[-1]
            return self.ok(cmd, str(self.ahead.get(name, 0)))
        if args[:2] == ["merge-base", "--is-ancestor"]:
            older, newer = args[2], args[3]
            if older == newer or (older, newer) in self.ancestors:
                return self.ok(cmd)
            return self.fail(cmd)
        if args[:2] == ["merge", "--ff-only"]:
            if self.ff_works:
                self.ancestors.add((MERGE_SHA, "refs/heads/main"))
                return self.ok(cmd)
            return self.fail(cmd)
        if args[:2] == ["cat-file", "-e"]:
            return self.ok(cmd)
        if args[:2] == ["config", "--bool"]:
            if args[2] == gate.LOCAL_ONLY_KEY and self.local_only:
                return self.ok(cmd, "true")
            return self.fail(cmd)
        if args[0] == "fetch":
            return self.fail(cmd) if self.fetch_fails else self.ok(cmd)
        raise AssertionError(f"unexpected git {args}")

    def gh(self, cmd: list[str], args: list[str]) -> subprocess.CompletedProcess:
        if self.github_unavailable:
            return self.fail(cmd)
        if args[:2] == ["pr", "list"] and "--head" in args:
            assert args[args.index("--base") + 1] == "main"
            if (
                self.reject_closing_issues_field
                and "--json" in args
                and "closingIssuesReferences" in args[args.index("--json") + 1]
            ):
                return subprocess.CompletedProcess(
                    cmd, 1, "", 'Unknown JSON field: "closingIssuesReferences"'
                )
            return self.ok(cmd, self.prs.get(args[args.index("--head") + 1], []))
        if args[:2] == ["pr", "list"] and "--label" in args:
            return self.ok(cmd, self.freeze_prs)
        if args[0] == "api" and args[1].startswith(f"repos/{REPO}/issues/"):
            number = int(args[1].split("/")[4].split("?")[0])
            if "/events" in args[1]:
                return self.ok(cmd, self.freeze_events.get(number, []))
            return self.ok(cmd, self.issues[number]) if number in self.issues else self.fail(cmd)
        if args[0] == "api" and "actions/runs?branch=" in args[1]:
            return self.ok(cmd, {"workflow_runs": self.main_runs})
        if args[0] == "api" and args[1].startswith(f"repos/{REPO}/commits/"):
            sha = args[1].split("/")[4]
            statuses = [
                {"context": f"Local preview / PR #{number}", "state": "success"}
                for number, head in self.approved
                if head == sha
            ]
            return self.ok(cmd, {"sha": sha, "statuses": statuses})
        if args[:2] == ["api", "graphql"]:
            number = int(next(a for a in args if a.startswith("p=")).split("=")[1])
            entry = {"state": "QUEUED"} if number in self.queued else None
            return self.ok(
                cmd, {"data": {"repository": {"pullRequest": {"mergeQueueEntry": entry}}}}
            )
        raise AssertionError(f"unexpected gh {args}")

    # helpers -----------------------------------------------------------
    def branch(self, name: str, *, ahead: int = 1, sha: str = HEAD_SHA) -> Path:
        path = self.top.parent / name.replace("/", "-")
        self.trees[name] = path
        self.local[name] = sha
        self.ahead[name] = ahead
        return path

    def inspect_pr(
        self, gh_json: object, repo: str, number: int, sha: str, *, required: list[str]
    ) -> pr_checks.Result:
        self.probes.append((repo, number, sha, required))
        return self.proof

    def verify_preview(
        self, branch: str, sha: str, base_sha: str, cwd: Path, *, number: int, runner: object
    ) -> local_main.LocalMainResult:
        self.previews.append((branch, sha, base_sha, cwd, number))
        ready = (
            "main" in self.trees
            and self.local.get("main") == base_sha
            and (sha, "refs/heads/main") in self.ancestors
        )
        return local_main.LocalMainResult(ok=ready, message="checked local main")

    def pr(self, branch: str, *, proof: pr_checks.Result | None = None, **fields: object) -> dict:
        if proof is not None:
            self.proof = proof
        pr = {
            "number": 7,
            "state": "OPEN",
            "isDraft": False,
            "labels": [],
            "headRefOid": HEAD_SHA,
            "mergeCommit": None,
            "mergeStateStatus": "CLEAN",
            "autoMergeRequest": None,
            "isCrossRepository": False,
            "title": "feat: x",
        }
        pr.update(fields)
        self.prs[branch] = [pr]
        return pr


def main_run(sha: str, conclusion: str | None, status: str = "completed") -> dict:
    return {
        "path": ".github/workflows/ci.yml",
        "name": "CI",
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "created_at": "2026-10-19T10:00:00Z",
        "html_url": "https://example.invalid/run",
    }


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeWorld:
    world = FakeWorld(tmp_path)
    monkeypatch.setattr(pr_checks, "inspect_pr", world.inspect_pr)
    monkeypatch.setattr(local_main, "verify_preview", world.verify_preview)
    (world.top / ".github").mkdir(parents=True, exist_ok=True)
    (world.top / gate.CONFIG_PATH).write_text(
        json.dumps(
            {
                "required_checks": ["CI gate", "CodeQL"],
                "main_workflows": [".github/workflows/ci.yml"],
                "ignore_dirty": ["app/dist/*"],
            }
        ),
        encoding="utf-8",
    )
    return world


def run_gate(world: FakeWorld, branches: list[str] | None = None) -> gate.Verdict:
    ctx = gate.Ctx(cwd=world.top, run=world)
    return gate.evaluate(ctx, None, {"branches": branches or []})


# --------------------------------------------------------------------------
# NONE / HOLD
# --------------------------------------------------------------------------


def test_outside_a_repository_the_session_may_stop(world: FakeWorld) -> None:
    world.is_repo = False
    assert run_gate(world).verdict == "NONE"


def test_a_session_on_main_with_no_branch_work_stops_at_once_without_asking_github(
    world: FakeWorld,
) -> None:
    verdict = run_gate(world)
    assert verdict.verdict == "NONE"
    assert not any(cmd[0] == "gh" for cmd in world.commands)


def test_a_branch_with_nothing_on_it_needs_no_landing(world: FakeWorld) -> None:
    world.branch("claude/idea", ahead=0)
    assert run_gate(world, ["claude/idea"]).verdict == "NONE"


def test_a_draft_or_an_opted_out_pull_request_is_a_hold(world: FakeWorld) -> None:
    world.branch("claude/x")
    world.pr("claude/x", isDraft=True)
    assert run_gate(world, ["claude/x"]).verdict == "HOLD"
    world.pr("claude/x", labels=[{"name": "needs-human"}])
    assert run_gate(world, ["claude/x"]).verdict == "HOLD"


def test_a_branch_the_user_put_on_hold_is_not_checked(world: FakeWorld) -> None:
    world.branch("claude/x", ahead=3)
    ctx = gate.Ctx(cwd=world.top, run=world)
    ctx.common_dir = world.common
    path = gate.hold_path(ctx, "claude/x")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"reason": "keep it local"}), encoding="utf-8")
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "HOLD"
    assert "keep it local" in verdict.reason


# --------------------------------------------------------------------------
# FIX
# --------------------------------------------------------------------------


def test_commits_in_no_pull_request_must_be_landed(world: FakeWorld) -> None:
    world.branch("claude/x", ahead=2)
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "FIX"
    assert "agent_land.py" in verdict.next


def test_uncommitted_work_blocks_but_generated_files_do_not(world: FakeWorld) -> None:
    path = world.branch("claude/x")
    world.pr(
        "claude/x",
        labels=[{"name": "auto-merge"}],
        proof=pr_checks.Result("pending", "CI in progress"),
    )
    world.status[path] = " M app/dist/bundle.js\n?? app/dist/new.css\n"
    assert run_gate(world, ["claude/x"]).verdict == "WAIT"
    world.status[path] = " M app/dist/bundle.js\n M src/feature.py\n"
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "FIX"
    assert verdict.checks["D1"] is False


def test_red_required_checks_are_named(world: FakeWorld) -> None:
    world.branch("claude/x")
    world.pr(
        "claude/x",
        labels=[{"name": "auto-merge"}],
        proof=pr_checks.Result("failed", "tests-linux (6), CI gate"),
    )
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "FIX"
    assert "tests-linux (6)" in verdict.reason
    assert "gh pr checks 7" in verdict.next


def test_a_conflicting_pull_request_must_be_rebased(world: FakeWorld) -> None:
    world.branch("claude/x")
    world.pr("claude/x", labels=[{"name": "auto-merge"}], mergeStateStatus="DIRTY")
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "FIX"
    assert "conflicts" in verdict.reason


def test_a_green_approved_pull_request_waits_for_the_train(
    world: FakeWorld,
) -> None:
    world.approved.add((7, HEAD_SHA))
    world.branch("claude/x")
    world.pr(
        "claude/x",
        labels=[{"name": "auto-merge"}],
        proof=GREEN,
    )
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "WAIT"
    assert "merge train" in verdict.reason
    assert "gh pr merge" not in verdict.next and "--approve" not in verdict.next


def test_unpushed_local_commits_must_be_pushed(world: FakeWorld) -> None:
    world.branch("claude/x", sha="l" * 40)
    world.pr("claude/x", proof=GREEN)
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "FIX"
    assert verdict.checks["D2"] is False


def test_a_parked_ci_run_never_suggests_automatic_approval(world: FakeWorld) -> None:
    world.branch("agent/x")
    world.pr(
        "agent/x",
        labels=[{"name": "auto-merge"}],
        proof=pr_checks.Result("failed", "action_required"),
    )
    verdict = run_gate(world, ["agent/x"])
    assert verdict.verdict == "FIX"
    assert "action_required" in verdict.reason
    assert "approve" not in verdict.next


def test_a_fork_with_the_same_branch_and_commit_cannot_supply_a_verdict(world: FakeWorld) -> None:
    world.branch("agent/x")
    world.pr("agent/x", isCrossRepository=True, proof=GREEN)
    world.ancestors.add((HEAD_SHA, "refs/heads/main"))
    verdict = run_gate(world, ["agent/x"])
    assert verdict.verdict == "FIX"
    assert "approve" not in verdict.next
    assert not world.probes


def test_red_ci_on_main_for_the_merge_commit_is_the_agents_to_fix(world: FakeWorld) -> None:
    world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    world.main_runs = [main_run(MERGE_SHA, "failure")]
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "FIX"
    assert verdict.checks["D3"] is True and verdict.checks["D4"] is False


# --------------------------------------------------------------------------
# WAIT
# --------------------------------------------------------------------------


def test_running_ci_means_wait_and_names_pending_checks(world: FakeWorld) -> None:
    world.branch("claude/x")
    world.pr(
        "claude/x",
        labels=[{"name": "auto-merge"}],
        proof=pr_checks.Result("pending", "tests-windows (2) still running"),
    )
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "WAIT"
    assert "tests-windows (2)" in verdict.reason
    assert "--wait" in verdict.next


def test_a_queued_pull_request_waits(world: FakeWorld) -> None:
    world.branch("claude/x")
    world.pr("claude/x", proof=GREEN)
    world.queued.add(7)
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "WAIT"
    assert "queue" in verdict.reason
    assert not world.previews


def test_a_merge_freeze_by_another_pull_request_means_wait(world: FakeWorld) -> None:
    world.approved.add((7, HEAD_SHA))
    world.branch("claude/x")
    world.pr(
        "claude/x",
        labels=[{"name": "auto-merge"}],
        proof=GREEN,
    )
    world.freeze_prs = [{"number": 733, "title": "package move"}]
    world.freeze_events = {
        733: [
            {
                "event": "labeled",
                "label": {"name": merge_freeze.FREEZE_LABEL},
                "created_at": "2999-01-01T00:00:00Z",
            }
        ]
    }
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "WAIT"
    assert "#733" in verdict.reason
    assert "Do not request auto-merge" in verdict.next


def test_an_expired_freeze_no_longer_holds_main() -> None:
    def gh_json(args: list[str]) -> object:
        if args[:2] == ["pr", "list"]:
            return [{"number": 733, "title": "move"}]
        stamp = "2026-10-19T10:00:00Z"
        return [{"event": "labeled", "label": {"name": "merge-freeze"}, "created_at": stamp}]

    now = merge_freeze.parse_time("2026-10-19T13:00:00Z")
    assert merge_freeze.active_freeze(REPO, gh_json, now=now) is None
    early = merge_freeze.parse_time("2026-10-19T11:00:00Z")
    assert merge_freeze.active_freeze(REPO, gh_json, now=early).number == 733
    assert merge_freeze.active_freeze(REPO, gh_json, now=early, exempt=733) is None


def test_merged_but_main_ci_still_running_waits(world: FakeWorld) -> None:
    world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    world.main_runs = [main_run(MERGE_SHA, None, "in_progress")]
    assert run_gate(world, ["claude/x"]).verdict == "WAIT"
    world.main_runs = []
    assert run_gate(world, ["claude/x"]).verdict == "WAIT"


# --------------------------------------------------------------------------
# DONE
# --------------------------------------------------------------------------


def test_merged_green_on_main_and_local_main_fast_forwarded_is_done(world: FakeWorld) -> None:
    world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    world.main_runs = [main_run(MERGE_SHA, "success")]
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "DONE"
    assert verdict.checks == {
        "D1": True,
        "D2": True,
        "D3": True,
        "D4": True,
        "D6": True,
        "D5": True,
    }
    assert ["git", "merge", "--ff-only", "--quiet", "origin/main"] in world.commands


def test_a_cancelled_main_run_is_forgiven_by_a_later_green_run(world: FakeWorld) -> None:
    world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    later = "n" * 40
    world.main_runs = [main_run(MERGE_SHA, "cancelled"), main_run(later, "success")]
    world.ancestors.add((MERGE_SHA, later))
    assert run_gate(world, ["claude/x"]).verdict == "DONE"


def test_a_local_main_with_edits_is_left_alone_and_blocks_done(world: FakeWorld) -> None:
    world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    world.main_runs = [main_run(MERGE_SHA, "success")]
    world.ff_works = False
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "FIX"
    assert verdict.checks["D5"] is False
    assert "left untouched" in verdict.reason


def test_the_fast_forward_of_local_main_is_never_killed_on_a_short_timer(
    world: FakeWorld,
) -> None:
    world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    world.main_runs = [main_run(MERGE_SHA, "success")]
    assert run_gate(world, ["claude/x"]).verdict == "DONE"
    merges = [t for cmd, t in world.timeouts if cmd[1:3] == ["merge", "--ff-only"]]
    assert merges == [gate.GIT_WRITE_TIMEOUT_S] and gate.GIT_WRITE_TIMEOUT_S >= 30 * 60


def test_a_local_main_another_git_command_is_updating_is_left_as_it_is(
    world: FakeWorld,
) -> None:
    world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    world.main_runs = [main_run(MERGE_SHA, "success")]
    (world.top / ".git" / "index.lock").write_bytes(b"")
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "FIX" and verdict.checks["D5"] is False
    assert "being updated by another git command" in verdict.reason
    assert not any(cmd[1:2] == ["merge"] for cmd in world.commands)


def test_the_index_lock_of_a_linked_worktree_is_found_through_its_git_file(
    tmp_path: Path,
) -> None:
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / ".git").write_text("gitdir: ../repo/.git/worktrees/tree\n", encoding="utf-8")
    assert gate.index_lock(tree) == tree / "../repo/.git/worktrees/tree" / "index.lock"
    (tmp_path / "plain" / ".git").mkdir(parents=True)
    assert gate.index_lock(tmp_path / "plain") == tmp_path / "plain" / ".git" / "index.lock"
    assert gate.index_lock(tmp_path / "nothing") is None


def test_the_worst_branch_decides_for_the_session(world: FakeWorld) -> None:
    world.branch("claude/a")
    world.pr("claude/a", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    world.main_runs = [main_run(MERGE_SHA, "success")]
    world.branch("claude/b", ahead=1)
    verdict = run_gate(world, ["claude/a", "claude/b"])
    assert verdict.verdict == "FIX"
    assert verdict.branch == "claude/b"


# --------------------------------------------------------------------------
# Budget, transcript, hook dialects and error reports
# --------------------------------------------------------------------------


def test_a_fix_that_does_not_move_becomes_stuck(world: FakeWorld) -> None:
    clock = [1000.0]
    ctx = gate.Ctx(cwd=world.top, run=world, now=lambda: clock[0])
    state: dict = {}
    fix = gate.Verdict("FIX", "same red check")
    results = [gate.apply_budget(ctx, fix, state).verdict for _ in range(9)]
    assert results[:8] == ["FIX"] * 8
    assert results[8] == "STUCK"


def test_a_wait_longer_than_the_budget_becomes_stuck(world: FakeWorld) -> None:
    clock = [0.0]
    ctx = gate.Ctx(cwd=world.top, run=world, now=lambda: clock[0])
    state: dict = {}
    assert gate.apply_budget(ctx, gate.Verdict("WAIT", "ci 1"), state).verdict == "WAIT"
    clock[0] = 2 * 3600
    assert gate.apply_budget(ctx, gate.Verdict("WAIT", "ci 2"), state).verdict == "WAIT"
    clock[0] = 3 * 3600 + 1
    assert gate.apply_budget(ctx, gate.Verdict("WAIT", "queue"), state).verdict == "STUCK"
    assert gate.apply_budget(ctx, gate.Verdict("DONE", "ok"), state).verdict == "DONE"
    assert "budget" not in state


def test_branches_come_from_commands_never_from_tool_output() -> None:
    lines = [
        {
            "type": "tool_use",
            "input": {"command": "git worktree add -q -b claude/one ../one origin/main"},
        },
        {"type": "tool_result", "content": "hint: git checkout -b someone-else"},
        {"type": "custom_tool_call", "input": "git worktree add -b agent/four ../four origin/main"},
        {"type": "custom_tool_call_output", "input": "git checkout -b agent/unrelated"},
        {
            "payload": {
                "item": {
                    "type": "CommandExecution",
                    "command": ["pwsh", "-c", "git switch -c codex/two"],
                }
            }
        },
        {
            "type": "tool_use",
            "input": {"command": "git push -u origin HEAD:refs/heads/claude/three"},
        },
        {"type": "tool_use", "input": {"command": "git worktree add -b <agent>/<topic> <path>"}},
    ]
    text = "\n".join(json.dumps(line) for line in lines)
    assert gate.branches_in_transcript(text) == [
        "claude/one",
        "agent/four",
        "codex/two",
        "claude/three",
    ]


@pytest.mark.parametrize(
    ("cli", "verdict", "expected_code", "blocks"),
    [
        ("claude", "FIX", 0, True),
        ("codex", "WAIT", 0, True),
        ("claude", "DONE", 0, False),
        ("kimi", "FIX", 2, True),
        ("kimi", "NONE", 0, False),
    ],
)
def test_hook_dialects(cli: str, verdict: str, expected_code: int, blocks: bool) -> None:
    out, err, code = gate.hook_output(cli, gate.Verdict(verdict, "why", next="do this"))
    assert code == expected_code
    if cli in ("claude", "codex"):
        decoded = json.loads(out) if out else {}
        assert (decoded.get("decision") == "block") is blocks
        if blocks:
            assert "do this" in decoded["reason"]
    else:
        assert bool(err) is blocks


def test_a_crashing_gate_lets_the_session_stop(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    def boom(*_: object, **__: object) -> None:
        raise RuntimeError("gh exploded")

    monkeypatch.setattr(gate, "check", boom)
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(json.dumps({"cwd": "."})))
    assert gate.main(["--hook", "claude", "--wait", "1"]) == 0
    notice = json.loads(capsys.readouterr().out)
    assert "gh exploded" in notice["systemMessage"]
    assert "STUCK" in notice["systemMessage"]
    assert gate.main(["--json"]) == gate.EXIT_STUCK
    assert json.loads(capsys.readouterr().out)["verdict"] == "STUCK"


def test_agent_land_requests_no_auto_merge_during_another_prs_freeze() -> None:
    from scripts import agent_land

    commands: list[list[str]] = []
    view = {"number": 7, "isDraft": False, "labels": []}
    label = {"event": "labeled", "label": {"name": "merge-freeze"}}
    answers = {
        ("pr", "view"): view,
        ("repo", "view"): REPO,
        ("pr", "list"): [{"number": 733, "title": "package move"}],
        ("api", f"repos/{REPO}/issues/733/events?per_page=100&page=1"): [
            label | {"created_at": "2999-01-01T00:00:00Z"}
        ],
    }

    def runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess:
        commands.append(cmd)
        answer = answers.get(tuple(cmd[1:3]))
        if answer is None:
            return subprocess.CompletedProcess(cmd, 1, "", "no")
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return subprocess.CompletedProcess(cmd, 0, text, "")

    assert agent_land.queue_when_green("claude/x", runner) is False
    assert all(cmd[:3] != ["gh", "pr", "merge"] for cmd in commands)


def _freeze_answers(numbers: list[int], stamp: str | None) -> merge_freeze.GhJson:
    def gh_json(args: list[str]) -> object:
        if args[:2] == ["pr", "list"]:
            return [{"number": n, "title": f"pr {n}"} for n in numbers]
        if stamp is None:
            return []
        return [{"event": "labeled", "label": {"name": "merge-freeze"}, "created_at": stamp}]

    return gh_json


def test_two_freezing_pull_requests_do_not_lock_each_other_out() -> None:
    gh_json = _freeze_answers([733, 740], "2026-10-19T10:00:00Z")
    now = merge_freeze.parse_time("2026-10-19T10:30:00Z")
    assert merge_freeze.active_freeze(REPO, gh_json, now=now, exempt=733) is None
    assert merge_freeze.active_freeze(REPO, gh_json, now=now, exempt=740) is None
    assert merge_freeze.active_freeze(REPO, gh_json, now=now, exempt=7) is not None


def test_a_freeze_whose_label_time_is_unknown_does_not_hold_main() -> None:
    gh_json = _freeze_answers([733], None)
    assert merge_freeze.active_freeze(REPO, gh_json) is None


def test_label_events_are_read_across_pages() -> None:
    def gh_json(args: list[str]) -> object:
        page = int(args[1].rsplit("page=", 1)[1])
        if page == 1:
            return [{"event": "commented"}] * 100
        return [{"event": "labeled", "label": {"name": "merge-freeze"}, "created_at": "x"}]

    events = merge_freeze.issue_events(REPO, 1, gh_json)
    assert len(events) == 101


def test_untracked_files_are_a_note_not_an_endless_fix(world: FakeWorld) -> None:
    path = world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    world.main_runs = [main_run(MERGE_SHA, "success")]
    world.status[path] = "?? scratch.log\n"
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "DONE"
    assert any("scratch.log" in note for note in verdict.notes)


def test_a_line_ending_only_change_is_not_unfinished_work(world: FakeWorld) -> None:
    path = world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    world.main_runs = [main_run(MERGE_SHA, "success")]
    world.status[path] = " M .claude/settings.json\n"
    world.eol_only.add(".claude/settings.json")
    assert run_gate(world, ["claude/x"]).verdict == "DONE"


def test_an_empty_new_branch_is_remembered_until_it_lands(world: FakeWorld) -> None:
    world.branch("claude/new", ahead=0)
    ctx = gate.Ctx(cwd=world.top, run=world)
    state: dict = {"branches": ["claude/new"]}
    assert gate.evaluate(ctx, None, state).verdict == "NONE"
    assert state["branches"] == ["claude/new"]
    world.pr("claude/new", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    world.main_runs = [main_run(MERGE_SHA, "success")]
    assert gate.evaluate(ctx, None, state).verdict == "DONE"
    assert state["branches"] == []


def test_a_half_written_transcript_line_is_read_on_the_next_check(
    world: FakeWorld, tmp_path: Path
) -> None:
    transcript = tmp_path / "t.jsonl"
    full = json.dumps({"input": {"command": "git checkout -b claude/one"}})
    transcript.write_text(full + "\n" + '{"input": {"command": "git checkout -b claude/tw', "utf-8")
    ctx = gate.Ctx(cwd=world.top, run=world)
    state: dict = {}
    assert gate.session_branches(ctx, transcript, state) == ["claude/one"]
    with transcript.open("a", encoding="utf-8") as handle:
        handle.write('o"}}\n')
    assert gate.session_branches(ctx, transcript, state) == ["claude/one", "claude/two"]


# --- started by an interpreter the repository does not support ---------------


GATE_SCRIPT = Path(gate.__file__).resolve()


def test_an_old_interpreter_hands_the_run_to_a_supported_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The Stop hook takes the first `python3` on PATH: macOS ships 3.9 there.
    monkeypatch.setattr(gate.sys, "executable", "/usr/bin/python3")
    monkeypatch.setattr(
        gate,
        "_python_candidates",
        lambda: ["/usr/bin/python3", "/old/python3.10", "/repo/.venv/bin/python"],
    )
    probed: list[str] = []

    def supported(python: str) -> bool:
        probed.append(python)
        return python == "/repo/.venv/bin/python"

    monkeypatch.setattr(gate, "_is_supported", supported)
    calls: list[list[str]] = []

    def call(cmd: list[str]) -> int:
        calls.append(cmd)
        return gate.EXIT_CONTINUE

    monkeypatch.setattr(gate.subprocess, "call", call)

    assert gate._rerun_on_supported_python(["--hook", "claude"]) == gate.EXIT_CONTINUE
    assert calls == [["/repo/.venv/bin/python", str(GATE_SCRIPT), "--hook", "claude"]]
    # The interpreter that is already running is not asked again.
    assert probed == ["/old/python3.10", "/repo/.venv/bin/python"]


def test_without_a_supported_interpreter_the_session_may_stop_and_is_told(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(gate, "_python_candidates", lambda: ["/old/python3.9"])
    monkeypatch.setattr(gate, "_is_supported", lambda python: False)

    assert gate._rerun_on_supported_python([]) == gate.EXIT_STOP
    assert "nothing was verified" in capsys.readouterr().err


def test_a_worktree_finds_the_virtual_environment_of_its_checkout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    main_checkout = tmp_path / "main"
    worktree = main_checkout / ".claude" / "worktrees" / "x"
    (main_checkout / ".git").mkdir(parents=True)
    (main_checkout / ".venv" / "bin").mkdir(parents=True)
    (main_checkout / ".venv" / "bin" / "python").write_text("")
    worktree.mkdir(parents=True)
    monkeypatch.setattr(gate, "REPO_ROOT", worktree)
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, f"{main_checkout / '.git'}\n", ""),
    )
    monkeypatch.setattr(gate.shutil, "which", lambda name: None)

    assert gate._python_candidates() == [str(main_checkout / ".venv" / "bin" / "python")]


def test_the_gate_file_is_readable_by_the_oldest_system_python() -> None:
    # Python compiles the whole file before it runs a line of it: one newer
    # construct anywhere and the hand-over above never happens.
    import ast

    source = GATE_SCRIPT.read_text(encoding="utf-8")
    ast.parse(source, feature_version=(3, 9))
    # Nothing that needs a newer Python may be imported before the hand-over.
    before = source[: source.index('if __name__ == "__main__" and sys.version_info < MIN_PYTHON')]
    assert "from scripts" not in before
    assert "import UTC" not in before


def test_the_gate_runs_when_started_by_an_old_interpreter_on_this_machine() -> None:
    import shutil

    old = next(
        (
            path
            for path in ("/usr/bin/python3", shutil.which("python3.9"), shutil.which("python3.10"))
            if path
            and Path(path).is_file()
            and subprocess.run(
                [path, "-c", "import sys; raise SystemExit(sys.version_info >= (3, 11))"],
                check=False,
            ).returncode
            == 0
        ),
        None,
    )
    if old is None:
        pytest.skip("no interpreter older than 3.11 on this machine")
    done = subprocess.run(
        [old, str(GATE_SCRIPT), "--help"], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0
    assert "Traceback" not in done.stderr


# --------------------------------------------------------------------------
# D6: the issues a pull request fixes get closed
# --------------------------------------------------------------------------


def _issue(state: str = "open", *, is_pr: bool = False) -> dict:
    issue: dict = {"state": state}
    if is_pr:
        issue["pull_request"] = {"url": "https://example.invalid/pr"}
    return issue


def test_an_open_pull_request_naming_an_open_issue_must_say_whether_it_fixes_it(
    world: FakeWorld,
) -> None:
    world.branch("claude/x")
    world.pr("claude/x", body="The setup wizard answered HTTP 500 (#41).")
    world.issues[41] = _issue()
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "FIX"
    assert "#41" in verdict.reason
    assert "Fixes #41" in verdict.next and "Refs #41" in verdict.next


@pytest.mark.parametrize(
    "body",
    [
        "Fixes #41",
        "closes: #41",
        "Resolved #41 for good.",
        "Refs #41, the root cause is elsewhere.",
        "Part of #41",
        "Since #40 the sweep failed.",  # a pull request, not an issue
        "Issue #42 was closed already.",
    ],
)
def test_a_pull_request_that_says_what_it_does_with_an_issue_goes_on(
    world: FakeWorld, body: str
) -> None:
    world.branch("claude/x")
    world.pr("claude/x", body=body, proof=GREEN, autoMergeRequest={})
    world.issues[40] = _issue(is_pr=True)
    world.issues[41] = _issue()
    world.issues[42] = _issue("closed")
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "WAIT", verdict.reason


def test_github_s_own_list_of_closed_issues_counts_as_saying_it(world: FakeWorld) -> None:
    world.branch("claude/x")
    world.pr(
        "claude/x",
        body="See the issue #41 for the screenshot.",
        closingIssuesReferences=[{"number": 41}],
        proof=GREEN,
        autoMergeRequest={},
    )
    world.issues[41] = _issue()
    assert run_gate(world, ["claude/x"]).verdict == "WAIT"


def test_a_merged_pull_request_whose_fixed_issue_is_still_open_must_close_it(
    world: FakeWorld,
) -> None:
    world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA}, body="Fixes #41")
    world.main_runs = [main_run(MERGE_SHA, "success")]
    world.issues[41] = _issue()
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "FIX"
    assert verdict.checks["D6"] is False
    assert f"gh issue close 41 -R {REPO} --reason completed" in verdict.next


def test_a_merged_pull_request_whose_fixed_issue_closed_is_done(world: FakeWorld) -> None:
    world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA}, body="Fixes #41")
    world.main_runs = [main_run(MERGE_SHA, "success")]
    world.issues[41] = _issue("closed")
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "DONE"
    assert verdict.checks["D6"] is True


def test_older_gh_without_closing_issues_field_falls_back_to_body_parsing(
    world: FakeWorld,
) -> None:
    world.reject_closing_issues_field = True
    world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA}, body="Fixes #41")
    world.main_runs = [main_run(MERGE_SHA, "success")]
    world.issues[41] = _issue("closed")
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "DONE"
    assert verdict.checks["D6"] is True


def test_older_gh_fallback_still_flags_open_fixed_issue_from_body(world: FakeWorld) -> None:
    world.reject_closing_issues_field = True
    world.branch("claude/x")
    world.pr("claude/x", state="MERGED", mergeCommit={"oid": MERGE_SHA}, body="Fixes #41")
    world.main_runs = [main_run(MERGE_SHA, "success")]
    world.issues[41] = _issue("open")
    verdict = run_gate(world, ["claude/x"])
    assert verdict.verdict == "FIX"
    assert verdict.checks["D6"] is False


def test_local_only_mode_holds_without_claiming_remote_success(world: FakeWorld) -> None:
    world.local_only = True
    world.branch("agent/local-fix", ahead=0)
    world.ancestors.add((HEAD_SHA, "refs/heads/main"))
    verdict = run_gate(world, ["agent/local-fix"])
    assert verdict.verdict == "HOLD"
    assert "GitHub checks unverified" in verdict.reason
    assert not verdict.forget
    assert verdict.checks["D1"] is True
    assert verdict.checks["D5"] is True
    assert all(cmd[0] != "gh" for cmd in world.commands)
    assert all(cmd[:2] != ["git", "fetch"] for cmd in world.commands)


def test_local_only_mode_requires_unlanded_commits_to_land_on_local_main(world: FakeWorld) -> None:
    world.local_only = True
    world.branch("claude/local-fix", ahead=2)
    verdict = run_gate(world, ["claude/local-fix"])
    assert verdict.verdict == "FIX"
    assert "local main" in verdict.reason
    assert all(cmd[0] != "gh" for cmd in world.commands)


# --------------------------------------------------------------------------
# Review and merge are separate decisions
# --------------------------------------------------------------------------


def draft(world: FakeWorld, *, proof: pr_checks.Result = GREEN) -> dict:
    world.branch("agent/feature")
    world.ancestors.add((HEAD_SHA, "refs/heads/main"))
    return world.pr(
        "agent/feature", isDraft=True, labels=[{"name": "awaiting-approval"}], proof=proof
    )


def test_draft_hands_off_only_on_verified_head_and_main(world: FakeWorld) -> None:
    draft(world)
    ctx = gate.Ctx(cwd=world.top, run=world)
    state: dict = {"branches": ["agent/feature"]}
    verdict = gate.evaluate(ctx, None, state)
    assert verdict.verdict == "DONE"
    assert verdict.checks == {"D1": True, "D2": True, "D3": False, "D4": True, "D5": True}
    assert "awaiting approval" in verdict.reason
    assert "explicit merge approval" in verdict.next
    assert verdict.sha == HEAD_SHA
    assert world.probes == [(REPO, 7, HEAD_SHA, ["CI gate", "CodeQL"])]
    assert world.previews == [("agent/feature", HEAD_SHA, MAIN_SHA, world.top, 7)]
    assert not any(
        cmd[:3] in (["gh", "pr", "ready"], ["gh", "pr", "merge"]) for cmd in world.commands
    )
    assert state["branches"] == ["agent/feature"]

    # A previous success is never cached across follow-ups.
    world.proof = pr_checks.Result("failed", "CodeQL")
    assert gate.evaluate(ctx, None, state).verdict == "FIX"
    assert len(world.probes) == 2


@pytest.mark.parametrize(
    ("state", "reason", "expected"),
    [
        ("pending", "checks not registered", "WAIT"),
        ("pending", "CodeQL pending", "WAIT"),
        ("pending", "stale test merge", "WAIT"),
        ("unavailable", "GitHub unavailable", "WAIT"),
        ("failed", "CI gate skipped", "FIX"),
        ("failed", "CodeQL found alerts", "FIX"),
        ("failed", "tests cancelled", "FIX"),
    ],
)
@pytest.mark.parametrize("phase", ["draft", "ready", "approved"])
def test_failed_or_unproven_checks_block_all_open_pr_phases(
    world: FakeWorld, phase: str, state: str, reason: str, expected: str
) -> None:
    pr = draft(world, proof=pr_checks.Result(state, reason))
    if phase != "draft":
        pr["isDraft"] = False
    if phase == "approved":
        pr["autoMergeRequest"] = {}
    verdict = run_gate(world, ["agent/feature"])
    assert verdict.verdict == expected and not verdict.may_stop
    assert verdict.checks["D4"] is False
    assert reason in verdict.reason
    assert not world.previews and "--approve" not in verdict.next
    out, _, _ = gate.hook_output("codex", verdict)
    assert json.loads(out)["decision"] == "block"


@pytest.mark.parametrize("missing", ["head", "checkout", "base"])
def test_an_incomplete_local_preview_blocks_handoff(world: FakeWorld, missing: str) -> None:
    draft(world)
    if missing == "head":
        world.ancestors.clear()
    elif missing == "checkout":
        del world.trees["main"]
    else:
        world.local["main"] = "old"
    verdict = run_gate(world, ["agent/feature"])
    assert verdict.verdict == "FIX"
    assert verdict.checks["D4"] and not verdict.checks["D5"]
    assert "--resume" in verdict.next
    assert "local main" in verdict.reason


def test_label_or_old_approval_cannot_authorize_a_new_revision(world: FakeWorld) -> None:
    pr = draft(world)
    pr.update(isDraft=False, labels=[{"name": "auto-merge"}])
    world.approved.update({(7, "old"), (8, HEAD_SHA)})
    verdict = run_gate(world, ["agent/feature"])
    assert verdict.verdict == "DONE" and "awaiting approval" in verdict.reason
    assert verdict.checks["D5"]
    assert not any(cmd[:3] == ["gh", "pr", "merge"] for cmd in world.commands)
    pr["autoMergeRequest"] = {}
    assert run_gate(world, ["agent/feature"]).verdict == "WAIT"


def test_newer_remote_head_cannot_prove_the_preview(world: FakeWorld) -> None:
    pr = draft(world)
    pr["headRefOid"] = "newer"
    world.ancestors.add((HEAD_SHA, "newer"))
    verdict = run_gate(world, ["agent/feature"])
    assert verdict.verdict == "FIX" and not verdict.checks["D2"]
    assert not world.probes and not world.previews


def test_followup_commit_during_remote_inspection_needs_a_fresh_check(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft(world)

    def advance(*args: object, **kwargs: object) -> pr_checks.Result:
        world.local["agent/feature"] = "followup"
        return GREEN

    monkeypatch.setattr(pr_checks, "inspect_pr", advance)
    verdict = run_gate(world, ["agent/feature"])
    assert verdict.verdict == "FIX" and not verdict.checks["D2"]


def test_gate_never_falls_back_to_local_success_on_github_or_git_failure(world: FakeWorld) -> None:
    draft(world)
    world.github_unavailable = True
    assert run_gate(world, ["agent/feature"]).verdict == "WAIT"
    world.github_unavailable = False
    world.fetch_fails = True
    assert run_gate(world, ["agent/feature"]).verdict == "WAIT"
    world.fetch_fails = False
    world.bad_status = True
    assert run_gate(world, ["agent/feature"]).verdict == "FIX"
    assert not world.previews


def test_wait_keeps_polling_when_pending_reasons_change(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft(world, proof=pr_checks.Result("pending", "missing runs"))
    world.current = "agent/feature"
    clock = [0.0]
    ctx = gate.Ctx(cwd=world.top, run=world, now=lambda: clock[0])
    proofs = iter([pr_checks.Result("pending", "CodeQL"), GREEN])

    def tick(seconds: float) -> None:
        clock[0] += seconds
        world.proof = next(proofs)

    monkeypatch.setattr(gate.time, "sleep", tick)
    verdict = gate.check(ctx, session="test", wait_seconds=180)
    assert verdict.verdict == "DONE" and clock[0] == 180
    assert len(world.probes) == 3
    assert gate.load_state(ctx, "test")["last"]["sha"] == HEAD_SHA


def test_failed_revision_budget_does_not_follow_the_next_commit(world: FakeWorld) -> None:
    ctx = gate.Ctx(cwd=world.top, run=world)
    ctx.config["fix_budget_blocks"] = 1
    state: dict = {}
    failure = gate.Verdict("FIX", "CodeQL", sha=HEAD_SHA)
    assert gate.apply_budget(ctx, failure, state).verdict == "FIX"
    assert gate.apply_budget(ctx, failure, state).verdict == "STUCK"
    failure.sha = "followup"
    assert gate.apply_budget(ctx, failure, state).verdict == "FIX"


@pytest.mark.parametrize("result", ["skipped", "neutral", "failure", "cancelled"])
def test_an_old_green_run_cannot_hide_a_newer_unsuccessful_main_run(
    world: FakeWorld, result: str
) -> None:
    world.branch("agent/x")
    world.pr("agent/x", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    world.main_runs = [
        main_run(MERGE_SHA, result) | {"id": 2},
        main_run(MERGE_SHA, "success") | {"id": 1},
    ]
    assert run_gate(world, ["agent/x"]).verdict == "FIX"


def test_merged_pr_triggers_managed_local_main_resync(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.branch("agent/feature")
    world.pr("agent/feature", state="MERGED", mergeCommit={"oid": MERGE_SHA})
    world.main_runs = [main_run(MERGE_SHA, "success")]
    local_main.save_registry(
        world.common,
        {
            "base_sha": MAIN_SHA,
            "managed_tip": MAIN_SHA,
            "branches": ["agent/feature", "agent/other"],
        },
    )
    captured: list[dict[str, object]] = []

    def fake_sync(repo_dir: Path, **kwargs: object) -> local_main.LocalMainResult:
        captured.append({"repo_dir": repo_dir, **kwargs})
        world.ancestors.add((MERGE_SHA, "refs/heads/main"))
        return local_main.LocalMainResult(
            ok=True, message="Synced local main with 1 active preview branch."
        )

    monkeypatch.setattr(local_main, "sync_local_main", fake_sync)
    verdict = run_gate(world, ["agent/feature"])
    assert verdict.verdict == "DONE"
    assert verdict.checks["D5"] is True
    assert len(captured) == 1
    assert captured[0]["drop_branches"] == {"agent/feature"}
    assert captured[0]["check_github"] is True
