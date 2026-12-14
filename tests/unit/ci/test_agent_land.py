"""`scripts/agent_land.py` asks GitHub to queue a green pull request."""

from __future__ import annotations

import json
import subprocess

from scripts import agent_land


class FakeGh:
    """Records every command and answers `gh pr view` / `gh pr merge`."""

    def __init__(self, view: dict | None, *, view_code: int = 0, merge_code: int = 0) -> None:
        self.view, self.view_code, self.merge_code = view, view_code, merge_code
        self.commands: list[list[str]] = []

    def __call__(self, cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        self.commands.append(cmd)
        if cmd[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(cmd, self.view_code, json.dumps(self.view), "")
        return subprocess.CompletedProcess(cmd, self.merge_code, "", "refused")


def test_a_draft_or_an_opted_out_pull_request_is_never_queued():
    for view in (
        {"number": 7, "isDraft": True, "labels": []},
        {"number": 7, "isDraft": False, "labels": [{"name": "no-auto-merge"}]},
        {"number": 7, "isDraft": False, "labels": [{"name": "needs-human"}]},
        {"number": 7, "isDraft": False, "labels": [{"name": "wip"}]},
    ):
        gh = FakeGh(view)
        assert agent_land.queue_when_green("claude/x", gh) is False
        assert all(cmd[:3] != ["gh", "pr", "merge"] for cmd in gh.commands), view


def test_a_refusal_or_an_unreadable_pull_request_never_fails_the_landing():
    refused = FakeGh({"number": 7, "isDraft": False, "labels": []}, merge_code=1)
    assert agent_land.queue_when_green("claude/x", refused) is False
    unreadable = FakeGh(None, view_code=1)
    assert agent_land.queue_when_green("claude/x", unreadable) is False
    assert len(unreadable.commands) == 1


def test_is_local_only_reads_git_config():
    def enabled(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, "true\n", "")

    def disabled(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, "", "")

    assert agent_land.is_local_only(enabled) is True
    assert agent_land.is_local_only(disabled) is False


def test_land_local_main_fast_forwards_checked_out_main_worktree(tmp_path):
    main_wt = tmp_path / "main-checkout"
    main_wt.mkdir()
    commands: list[list[str]] = []

    def fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        commands.append(cmd)
        if cmd == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(cmd, 0, "a" * 40 + "\n", "")
        if cmd == ["git", "rev-parse", "refs/heads/main"]:
            return subprocess.CompletedProcess(cmd, 0, "b" * 40 + "\n", "")
        if cmd == ["git", "worktree", "list", "--porcelain"]:
            out = f"worktree {main_wt}\nHEAD {'b' * 40}\nbranch refs/heads/main\n\n"
            return subprocess.CompletedProcess(cmd, 0, out, "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert agent_land.land_local_main("claude/local-fix", fake_run) is True
    assert commands[-1] == [
        "git",
        "-C",
        str(main_wt),
        "merge",
        "--ff-only",
        "--quiet",
        "a" * 40,
    ]


def test_open_or_update_pr_defaults_to_awaiting_approval_without_auto_merge():
    commands: list[list[str]] = []

    def fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        commands.append(cmd)
        if cmd[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(cmd, 1, "", "no pull request")
        return subprocess.CompletedProcess(cmd, 0, "https://github.com/acme/repo/pull/12\n", "")

    assert agent_land.open_or_update_pr("agent/feature", runner=fake_run) == 0
    assert any(
        cmd[:3] == ["gh", "pr", "create"] and "--draft" in cmd and "awaiting-approval" in cmd
        for cmd in commands
    )
    assert all("auto-merge" not in cmd for cmd in commands)
    assert all(cmd[:3] != ["gh", "pr", "merge"] for cmd in commands)


def test_open_or_update_pr_on_existing_open_pr_never_auto_merges():
    commands: list[list[str]] = []

    def fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        commands.append(cmd)
        if cmd[:3] == ["gh", "pr", "view"]:
            payload = {"number": 12, "state": "OPEN", "isDraft": False, "labels": []}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(payload), "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert agent_land.open_or_update_pr("agent/feature", runner=fake_run) == 0
    assert all(cmd[:3] != ["gh", "pr", "create"] for cmd in commands)
    assert all(cmd[:3] != ["gh", "pr", "merge"] for cmd in commands)


class FakeApproval:
    """An approved command must see a prior DONE for this exact revision."""

    def __init__(self):
        self.commands = []
        self.pr = {
            "id": "node",
            "number": 7,
            "state": "OPEN",
            "headRefOid": "abc",
            "isDraft": True,
            "labels": [{"name": "awaiting-approval"}],
            "isCrossRepository": False,
            "baseRefName": "main",
        }
        self.gate = {
            "verdict": "DONE",
            "pr": 7,
            "sha": "abc",
            "checks": dict.fromkeys(["D1", "D2", "D4", "D5"], True),
        }

    def __call__(self, cmd, **kwargs):
        self.commands.append(cmd)
        out = ""
        if cmd[:2] == ["git", "rev-parse"]:
            out = "abc"
        elif cmd[:3] == ["gh", "pr", "view"]:
            out = json.dumps(self.pr)
        elif cmd[:3] == ["gh", "pr", "ready"]:
            self.pr["isDraft"] = False
        elif cmd[:3] == ["gh", "pr", "edit"]:
            self.pr["labels"] = [{"name": "auto-merge"}]
        elif cmd[1] == "scripts/agent_done_gate.py":
            out = json.dumps(self.gate)
        return subprocess.CompletedProcess(cmd, 0, out, "")


def test_separate_approval_verifies_prior_preview_and_pins_queue_entry():
    gh = FakeApproval()
    assert agent_land.approve_pull_request("agent/feature", gh)
    gate = next(i for i, c in enumerate(gh.commands) if "--json" in c and c[0] != "gh")
    ready = gh.commands.index(["gh", "pr", "ready", "7"])
    assert gate < ready
    assert any(
        "context=Local preview / PR #7" in c and "repos/{owner}/{repo}/statuses/abc" in c
        for c in gh.commands
    )
    assert "head=abc" in gh.commands[-1]
    assert "expectedHeadOid" in " ".join(gh.commands[-1])
    assert not any("--auto" in cmd for cmd in gh.commands)


def test_failed_preview_or_changed_revision_never_marks_ready_or_requests_queue():
    for bad in [{"verdict": v} for v in ("FIX", "WAIT", "HOLD", "NONE", "STUCK")] + [
        {"sha": "old"},
        {"pr": 8},
        {"checks": {"D5": False}},
    ]:
        gh = FakeApproval()
        gh.gate.update(bad)
        assert not agent_land.approve_pull_request("agent/feature", gh)
        assert all(cmd[:3] != ["gh", "pr", "ready"] and "POST" not in cmd for cmd in gh.commands)
        assert not any("graphql" in cmd for cmd in gh.commands)
    gh = FakeApproval()
    gh.pr["headRefOid"] = "untested"
    assert not agent_land.approve_pull_request("agent/feature", gh)
    assert gh.pr["isDraft"]


def test_publish_never_rearms_merge_on_followup():
    gh = FakeApproval()
    gh.pr.update(isDraft=False, labels=[{"name": "auto-merge"}])
    assert agent_land.open_or_update_pr("agent/feature", runner=gh) == 0
    assert len(gh.commands) == 1 and gh.commands[0][:3] == ["gh", "pr", "view"]


def test_no_local_only_or_skip_flags_can_bypass_preparation(monkeypatch):
    monkeypatch.setattr(agent_land, "is_local_only", lambda: False)
    for args in (["--local"], ["--approve", "--resume"], ["--skip-tests"], ["--skip-gates"]):
        assert agent_land.main(args) != 0


def test_update_branch_for_push_skips_rebase_once_already_pushed():
    updater_calls: list[tuple[str, str]] = []

    def fake_updater(onto: str, mode: str, *_args: object) -> dict[str, object]:
        updater_calls.append((onto, mode))
        return {"status": "updated"}

    # Already pushed and conflict-free -> keep commits intact, never rebase.
    def already_pushed_clean(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["git", "rev-parse", "--verify"]:
            return subprocess.CompletedProcess(cmd, 0, "a" * 40 + "\n", "")
        if cmd[:3] == ["git", "merge-base", "--is-ancestor"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:3] == ["git", "merge-tree", "--write-tree"]:
            return subprocess.CompletedProcess(cmd, 0, "tree\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    rc = agent_land.update_branch_for_push(
        "origin", "agent/chat", "origin/main", "", runner=already_pushed_clean, updater=fake_updater
    )
    assert rc == 0
    assert updater_calls == []

    # Already pushed and conflicting with origin/main -> merge instead of rebase.
    def already_pushed_conflict(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["git", "merge-tree", "--write-tree"]:
            return subprocess.CompletedProcess(cmd, 1, "CONFLICT\n", "")
        return already_pushed_clean(cmd)

    rc = agent_land.update_branch_for_push(
        "origin",
        "agent/chat",
        "origin/main",
        "",
        runner=already_pushed_conflict,
        updater=fake_updater,
    )
    assert rc == 0
    assert updater_calls == [("origin/main", "merge")]

    # First push (no remote branch yet) -> rebase cleanly onto origin/main.
    def first_push(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["git", "fetch"]:
            return subprocess.CompletedProcess(cmd, 1, "", "not found")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    updater_calls.clear()
    rc = agent_land.update_branch_for_push(
        "origin", "agent/new", "origin/main", "", runner=first_push, updater=fake_updater
    )
    assert rc == 0
    assert updater_calls == [("origin/main", "rebase")]
