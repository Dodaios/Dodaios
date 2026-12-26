"""Exercise the chat-to-queue repair path without publishing a real pull request."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts import agent_land as land
from scripts import merge_consent as consent
from scripts.previews import center

BRANCH = "agent/settings"
REPO = "org/settings"


class Workflow:
    """A real Git history paired with a pull request that can advance between checks."""

    def __init__(self, path: Path):
        self.path = path
        self.commands = []
        self.run(["git", "init", "-q", "-b", BRANCH], check=True)
        self.run(["git", "remote", "add", "origin", f"https://github.com/{REPO}"], check=True)
        self.head = self.commit("settings.py", "initial")
        self.run(["git", "update-ref", "refs/remotes/origin/main", self.head], check=True)
        self.pr = dict(
            number=72,
            state="OPEN",
            headRefName=BRANCH,
            headRefOid=self.head,
            baseRefName="main",
            isCrossRepository=False,
            isDraft=True,
            labels=[{"name": "awaiting-approval"}],
            body="",
            autoMergeRequest=None,
        )

    def commit(self, name, text):
        file = self.path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        self.run(["git", "add", name], check=True)
        self.run(
            [
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=tests@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-qm",
                "test",
            ],
            check=True,
        )
        return self.run(["git", "rev-parse", "HEAD"], check=True).stdout.strip()

    def run(self, cmd, check=False):
        self.commands.append(cmd)
        if cmd[:2] == ["git", "push"]:
            self.pr["headRefOid"] = cmd[-1].split(":")[0]
        elif cmd[0] == "git":
            return subprocess.run(
                cmd,
                cwd=self.path,
                check=check,
                encoding="utf-8",
                capture_output=True,
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
        elif cmd[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps(self.pr), "")
        elif cmd[:3] == ["gh", "pr", "ready"]:
            self.pr["isDraft"] = "--undo" in cmd
        elif cmd[:3] == ["gh", "pr", "merge"] and "--disable-auto" in cmd:
            self.pr["autoMergeRequest"] = None
        elif cmd[:3] == ["gh", "pr", "edit"]:
            self.pr["labels"] = [{"name": "awaiting-approval"}]
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def get(self):
        return land._consent(BRANCH, self.pr, self.run)


def test_one_instruction_covers_failed_ci_and_a_rechecked_repair(tmp_path, monkeypatch):
    workflow = Workflow(tmp_path)
    state = "failed"
    monkeypatch.setattr(
        land.pr_checks, "inspect_pr", lambda *a, **kw: land.pr_checks.Result(state, "CI")
    )
    monkeypatch.setattr(center, "request", lambda *a: pytest.fail("No personal click required"))
    assert not land.approve_pull_request(BRANCH, workflow.run)
    assert workflow.get().source == "chat"
    assert not any(cmd[:3] == ["gh", "pr", "merge"] for cmd in workflow.commands)
    repaired = workflow.commit("tests/test_settings.py", "assert True")
    second = workflow.commit("settings.py", "fix the original case")
    assert repaired != second
    with pytest.raises(ValueError, match="Classify"):
        land._prepare_update(BRANCH, workflow.pr, None, False, workflow.run)
    common, candidate = land._prepare_update(
        BRANCH, workflow.pr, "correct the test case", False, workflow.run
    )
    consent.carry(common, candidate)
    workflow.pr["headRefOid"] = second
    assert workflow.get().original == workflow.head and workflow.get().head == second
    assert not land.approve_pull_request(BRANCH, workflow.run, resume=True)
    state = "green"
    assert land.approve_pull_request(BRANCH, workflow.run, resume=True)
    queues = [cmd for cmd in workflow.commands if cmd[:3] == ["gh", "pr", "merge"]]
    assert len(queues) == 1 and queues[0][-2:] == ["--match-head-commit", second]


def test_grant_is_scoped_and_can_be_revoked_while_a_fix_is_prepared(tmp_path):
    w = Workflow(tmp_path)
    common = tmp_path / ".git"
    grant = consent.grant(common, REPO, 72, BRANCH, w.head, "review")
    candidate = consent.repair_scope(
        grant, w.commit("settings.py", "repair"), "same function", w.run
    )
    assert consent.lookup(common, REPO, 72, BRANCH, w.head) == grant
    assert not consent.lookup(common, "other/repo", 72, BRANCH, w.head)
    assert not consent.lookup(common, REPO, 73, BRANCH, w.head)
    assert not consent.lookup(common, REPO, 72, "other/branch", w.head)
    assert not consent.lookup(common, REPO, 72, BRANCH, candidate.head)
    consent.revoke(common, REPO, 72)
    consent.carry(common, candidate)
    assert not consent.lookup(common, REPO, 72, BRANCH, candidate.head)
    consent.grant(common, REPO, 72, BRANCH, w.head, "chat")
    assert not consent.lookup(common, REPO, 72, BRANCH, candidate.head)


def test_sensitive_changes_require_new_review_and_auto_merge_is_paused(tmp_path):
    w = Workflow(tmp_path)
    consent.grant(tmp_path / ".git", REPO, 72, BRANCH, w.head, "review")
    w.pr.update(isDraft=False, labels=[dict(name="auto-merge")], autoMergeRequest={"enabled": True})
    w.commit("migrations/new.sql", "schema change")
    w.commit("tests/test_settings.py", "coverage")
    with pytest.raises(ValueError, match="Fresh review"):
        land._prepare_update(BRANCH, w.pr, "change", False, w.run)
    assert not w.pr["isDraft"]
    land._prepare_update(BRANCH, w.pr, None, True, w.run)
    assert w.pr["isDraft"] and not w.pr["autoMergeRequest"] and not w.get()
    assert any("--remove-label" in cmd and "auto-merge" in cmd for cmd in w.commands)


@pytest.mark.parametrize(
    "change",
    [
        dict(isCrossRepository=True),
        dict(baseRefName="release"),
        dict(headRefName="other"),
        dict(reviewDecision="CHANGES_REQUESTED"),
        dict(labels=[dict(name="do-not-merge")]),
    ],
)
def test_review_blocks_cannot_be_overridden_by_repair(tmp_path, change):
    w = Workflow(tmp_path)
    w.pr.update(change)
    with pytest.raises(ValueError):
        land._prepare_update(BRANCH, w.pr, "fix", False, w.run)
    assert not any(cmd[0] == "gh" for cmd in w.commands)


def test_publish_repair_verifies_new_head_and_queues_it_without_center(tmp_path, monkeypatch):
    workflow = Workflow(tmp_path)
    consent.grant(tmp_path / ".git", REPO, 72, BRANCH, workflow.head, "chat")
    next_head = workflow.commit("second.py", "fix a helper")
    monkeypatch.setattr(land, "run", workflow.run)
    monkeypatch.setattr(land, "_open_pr_info", lambda branch, runner=None: dict(workflow.pr))
    monkeypatch.setattr(land, "push_lfs_objects", lambda *a: True)
    monkeypatch.setattr(land, "report_gate", lambda: None)
    monkeypatch.setattr(center, "request", lambda *a: pytest.fail("Personal click requested again"))
    monkeypatch.setattr(
        land.agent_done_gate.Ctx,
        "git_out",
        lambda self, *args, **kwargs: workflow.run(["git", *args]).stdout.strip(),
    )
    verified = []

    def inspect(read, repo, number, head, **kwargs):
        verified.append(head)
        return land.pr_checks.Result("green", "verified")

    monkeypatch.setattr(land.pr_checks, "inspect_pr", inspect)
    monkeypatch.setattr(land.pr_checks, "wait_for_checks", lambda observe: observe())
    args = land._parse_args(["--repair", "Fix the settings helper, preserving the feature"])
    assert land._publish_github(BRANCH, "origin/main", args) == 0
    assert verified and set(verified) == {next_head}
    assert [cmd[-1] for cmd in workflow.commands if "--match-head-commit" in cmd] == [next_head]


def test_another_push_during_verification_cannot_be_queued(tmp_path, monkeypatch):
    w = Workflow(tmp_path)

    def moved(*args, **kwargs):
        w.pr["headRefOid"] = "b" * 40
        return land.pr_checks.Result("green", "old commit")

    monkeypatch.setattr(land.pr_checks, "inspect_pr", moved)
    assert not land.approve_pull_request(BRANCH, w.run)
    assert not w.get()
    assert not any(cmd[:3] == ["gh", "pr", "merge"] for cmd in w.commands)
