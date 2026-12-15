"""`scripts/agent_land.py` asks GitHub to queue a green pull request."""

from __future__ import annotations

import json
import subprocess
from argparse import Namespace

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


def test_a_ready_pull_request_is_queued_on_green_with_the_agents_own_login():
    gh = FakeGh({"number": 7, "isDraft": False, "labels": [{"name": "auto-merge"}]})
    assert agent_land.queue_when_green("claude/x", gh) is True
    assert gh.commands[-1] == ["gh", "pr", "merge", "claude/x", "--auto", "--squash"]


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

    assert agent_land.open_or_update_pr("agent/feature", approve=False, runner=fake_run) == 0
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

    assert agent_land.open_or_update_pr("agent/feature", approve=False, runner=fake_run) == 0
    assert all(cmd[:3] != ["gh", "pr", "create"] for cmd in commands)
    assert all(cmd[:3] != ["gh", "pr", "merge"] for cmd in commands)


def test_followup_cannot_inherit_an_earlier_approval():
    commands: list[list[str]] = []

    def fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        commands.append(cmd)
        if cmd[:3] == ["gh", "pr", "view"]:
            payload = {
                "number": 12,
                "state": "OPEN",
                "isDraft": False,
                "labels": [{"name": "auto-merge"}],
            }
            return subprocess.CompletedProcess(cmd, 0, json.dumps(payload), "")
        if cmd[:3] == ["gh", "repo", "view"]:
            return subprocess.CompletedProcess(cmd, 1, "", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert agent_land.open_or_update_pr("agent/feature", approve=False, runner=fake_run) == 7
    assert all(cmd[:3] != ["gh", "pr", "merge"] for cmd in commands)


def test_chat_approval_queues_exact_commit_without_a_center_click(monkeypatch, tmp_path):
    from scripts.previews import center

    monkeypatch.setattr(center, "request", lambda *_: (_ for _ in ()).throw(AssertionError()))

    monkeypatch.setattr(
        agent_land.pr_checks,
        "inspect_pr",
        lambda *args, **kwargs: agent_land.pr_checks.Result("green", "verified"),
    )
    commands: list[list[str]] = []
    state = {"draft": True}

    def fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        commands.append(cmd)
        if cmd == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(cmd, 0, "a" * 40, "")
        if cmd[:3] == ["git", "remote", "get-url"]:
            return subprocess.CompletedProcess(cmd, 0, "https://github.com/org/project", "")
        if "--git-common-dir" in cmd:
            return subprocess.CompletedProcess(cmd, 0, str(tmp_path), "")
        if cmd[:3] == ["gh", "pr", "ready"]:
            state["draft"] = False
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:3] == ["gh", "pr", "view"]:
            payload = {
                "number": 12,
                "state": "OPEN",
                "isDraft": state["draft"],
                "headRefOid": "a" * 40,
                "headRefName": "agent/feature",
                "baseRefName": "main",
                "isCrossRepository": False,
                "statusCheckRollup": [{"name": "CI gate", "conclusion": "SUCCESS"}],
                "labels": [{"name": "awaiting-approval"}],
            }
            return subprocess.CompletedProcess(cmd, 0, json.dumps(payload), "")
        if cmd[:3] == ["gh", "repo", "view"]:
            return subprocess.CompletedProcess(cmd, 1, "", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert agent_land.approve_pull_request("agent/feature", runner=fake_run) is True
    assert ["gh", "pr", "ready", "agent/feature"] in commands
    assert ["gh", "pr", "edit", "agent/feature", "--remove-label", "awaiting-approval"] in commands
    assert all("--add-label" not in cmd for cmd in commands)
    assert [
        "gh",
        "pr",
        "merge",
        "12",
        "--auto",
        "--squash",
        "--match-head-commit",
        "a" * 40,
    ] in commands


def test_try_fast_approve_skips_when_branch_conflicts_with_upstream():
    def conflicting(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["git", "rev-parse"]:
            return subprocess.CompletedProcess(cmd, 0, "a" * 40 + "\n", "")
        if cmd[:3] == ["gh", "pr", "view"]:
            payload = {"number": 12, "state": "OPEN", "isDraft": True, "labels": []}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(payload), "")
        if cmd[:3] == ["git", "merge-tree", "--write-tree"]:
            return subprocess.CompletedProcess(cmd, 1, "CONFLICT\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert agent_land._try_fast_approve("origin", "agent/feature", runner=conflicting) is None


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


def test_no_approval_when_ci_is_missing_or_failed(monkeypatch, tmp_path):
    def runner(cmd):
        if "--git-common-dir" in cmd:
            return subprocess.CompletedProcess(cmd, 0, str(tmp_path), "")
        if cmd == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(cmd, 0, "a" * 40, "")
        if cmd[:3] == ["git", "remote", "get-url"]:
            return subprocess.CompletedProcess(cmd, 0, "https://github.com/org/project", "")
        assert cmd[:3] == ["gh", "pr", "view"]
        pr = {
            "state": "OPEN",
            "headRefOid": "a" * 40,
            "number": 7,
            "headRefName": "agent/feature",
            "baseRefName": "main",
            "isCrossRepository": False,
        }
        return subprocess.CompletedProcess(cmd, 0, json.dumps(pr), "")

    for state in ("pending", "failed", "unavailable"):
        result = agent_land.pr_checks.Result(state, "not verified")
        monkeypatch.setattr(
            agent_land.pr_checks, "inspect_pr", lambda *a, result=result, **kw: result
        )
        assert not agent_land.approve_pull_request("agent/feature", runner)


def test_publish_never_integrates_a_preview(monkeypatch):
    commands = []

    def record(cmd):
        commands.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(agent_land, "run", record)
    monkeypatch.setattr(agent_land, "push_lfs_objects", lambda *args: True)
    monkeypatch.setattr(agent_land, "open_or_update_pr", lambda branch, approve: 0)
    monkeypatch.setattr(agent_land, "_open_pr_info", lambda branch: None)
    monkeypatch.setattr(agent_land, "_wait_for_head", lambda branch: 0)
    args = Namespace(remote="origin", approve=False)
    assert agent_land._publish_github("agent/ui", "origin/main", args) == 0
    assert commands == [["git", "push", "--set-upstream", "origin", "HEAD:refs/heads/agent/ui"]]


def test_sync_refuses_divergent_main(monkeypatch, tmp_path):
    def record(cmd):
        assert "merge" not in cmd and "reset" not in cmd
        return subprocess.CompletedProcess(cmd, int("merge-base" in cmd), "", "")

    monkeypatch.setattr(agent_land, "run", record)
    monkeypatch.setattr(agent_land, "_find_branch_worktree", lambda *args: tmp_path)
    assert agent_land._handle_sync_main("origin", local_only=False) == 6


def test_resume_never_pushes_or_accepts_another_head(monkeypatch):
    commands = []

    def record(cmd, **kwargs):
        commands.append(cmd)
        assert cmd == ["git", "rev-parse", "HEAD"]
        return subprocess.CompletedProcess(cmd, 0, "new", "")

    monkeypatch.setattr(agent_land, "run", record)
    monkeypatch.setattr(agent_land, "_open_pr_info", lambda branch: {"headRefOid": "old"})
    assert agent_land._wait_for_head("agent/ui") == 7
    assert len(commands) == 1


def test_diagnostics_cannot_publish():
    for flag in ("--skip-tests", "--skip-gates"):
        assert agent_land.main([flag]) == 2
