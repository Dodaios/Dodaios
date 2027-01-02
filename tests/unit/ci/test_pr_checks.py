"""GitHub evidence must come from this PR, commit and current workflow attempts."""

from __future__ import annotations

import pytest

from scripts.ci import pr_checks as checks

HEAD = "a" * 40
MERGE = "b" * 40
BASE = "c" * 40
REPO = "org/project"
LINKS = [{"number": 7, "head": {"sha": HEAD}}]


class Github:
    def __init__(self):
        self.pr = {
            "state": "open",
            "mergeable": True,
            "merge_commit_sha": MERGE,
            "changed_files": 0,
            "head": {"sha": HEAD, "repo": {"full_name": REPO}},
            "base": {"ref": "main"},
        }
        self.runs = []
        self.jobs = []
        self.files = []
        self.statuses = []
        self.requests = []
        self.workflow(checks.CI, 10, checks.CORE)
        self.workflow(checks.CODEQL, 20, ["analyze (python)"])
        self.job("CodeQL", 30, "github-advanced-security")

    def workflow(self, path, suite, names, sha=HEAD):
        dynamic = path == checks.CODEQL_DYNAMIC
        self.runs.append(
            {
                "head_sha": sha,
                "id": suite,
                "check_suite_id": suite,
                "event": "dynamic" if dynamic else "pull_request",
                "pull_requests": [] if dynamic else LINKS,
                "head_repository": {"full_name": REPO},
                "head_branch": "refs/pull/7/head" if dynamic else "agent/example",
                "path": path,
                "status": "completed",
                "conclusion": "success",
                "created_at": "2026-01-02",
            }
        )
        for name in names:
            self.job(name, suite, sha=sha)

    def job(self, name, suite, app="github-actions", sha=HEAD, conclusion="success"):
        self.jobs.append(
            {
                "name": name,
                "app": {"slug": app},
                "check_suite": {"id": suite},
                "head_sha": sha,
                "status": "completed",
                "conclusion": conclusion,
                "started_at": "2026-01-03",
                "pull_requests": LINKS,
            }
        )

    def __call__(self, args):
        command, url = args
        assert command == "api"
        self.requests.append(url)
        if url.endswith("/pulls/7"):
            return self.pr
        if url.endswith("/git/ref/heads/main"):
            return {"object": {"sha": BASE}}
        if "/files?" in url:
            return self.files
        if "/actions/runs?" in url:
            rows = [r for r in self.runs if r["head_sha"] in url]
            key = "workflow_runs"
        elif "/check-runs?" in url:
            rows = [j for j in self.jobs if j["head_sha"] in url]
            key = "check_runs"
        else:
            assert "/status?" in url
            rows = self.statuses if HEAD in url else []
            key = "statuses"
        page = int(url.split("page=")[-1])
        return {"total_count": len(rows), key: rows[(page - 1) * 100 : page * 100]}

    def observe(self):
        return checks.inspect_pr(self, REPO, 7, HEAD)


def test_checked_merge_commit_and_head_allow_irrelevant_jobs():
    gh = Github()
    gh.workflow(checks.CI, 11, checks.CORE, MERGE)
    gh.runs[0]["conclusion"] = "skipped"
    gh.jobs[0]["conclusion"] = "skipped"
    gh.job("macOS desktop", 11, sha=MERGE, conclusion="skipped")
    gh.job("Proof", 44, "blacksmith-sh", conclusion="skipped")
    proof = gh.observe()
    assert proof.state == "green" and proof.base_sha == BASE


@pytest.mark.parametrize(
    "conclusion",
    ["failure", "cancelled", "skipped", "neutral", "timed_out", "action_required", "stale"],
)
@pytest.mark.parametrize("target", ["CI gate", "CodeQL", "analyze (python)", "static gates"])
def test_failed_required_job_cannot_hide_behind_successful_workflow(target, conclusion):
    gh = Github()
    next(j for j in gh.jobs if j["name"] == target)["conclusion"] = conclusion
    assert gh.observe().state == "failed"


def test_whole_skipped_draft_or_cancelled_new_run_is_not_approval():
    gh = Github()
    gh.runs[0]["conclusion"] = "skipped"
    assert gh.observe().state == "failed"
    gh.workflow(checks.CI, 50, [])
    gh.runs[-1].update(status="queued", conclusion=None)
    assert gh.observe().state == "pending"
    gh.runs[-1].update(status="completed", conclusion="cancelled")
    assert gh.observe().state == "failed"


def test_other_checks_and_statuses_on_either_revision_matter_including_pagination():
    gh = Github()
    for i in range(101):
        gh.job(f"Extra {i}", 51, sha=MERGE)
    gh.jobs[-1].update(status="in_progress", conclusion=None)
    assert gh.observe().state == "pending"
    gh.jobs[-1].update(status="completed", conclusion="failure")
    assert gh.observe().state == "failed"
    gh.jobs.pop()
    gh.statuses.append({"context": "external", "state": "pending"})
    assert gh.observe().state == "pending"
    gh.statuses[0]["state"] = "error"
    assert gh.observe().state == "failed"


@pytest.mark.parametrize("missing", ["CodeQL", "CI gate", "analyze (python)"])
def test_delayed_registration_and_missing_mandatory_checks(missing):
    gh = Github()
    job = next(j for j in gh.jobs if j["name"] == missing)
    gh.jobs.remove(job)
    assert gh.observe().state == "pending"
    gh.jobs.append(job)
    assert gh.observe().state == "green"
    assert checks.inspect_pr(gh, REPO, 7, HEAD, required=["new policy"]).state == "pending"


def test_cannot_substitute_dispatch_other_pr_fork_or_stale_aggregate():
    for field, value in [
        ("event", "workflow_dispatch"),
        ("pull_requests", []),
        ("head_repository", {"full_name": "someone/fork"}),
        ("head_sha", "stale"),
    ]:
        gh = Github()
        gh.runs[0][field] = value
        assert gh.observe().state != "green"
    gh = Github()
    gh.jobs[-1]["started_at"] = "2025-01-01"
    assert gh.observe().state == "pending"
    gh.jobs[-1].update(started_at="2026-01-03", app={"slug": "spoof"})
    assert gh.observe().state == "pending"


def test_stale_local_head_and_remote_push_during_read_block_handoff():
    gh = Github()
    assert checks.inspect_pr(gh, REPO, 7, "old").state == "failed"

    def push(args):
        data = gh(args)
        if args[1].endswith("heads/main"):
            gh.pr["head"]["sha"] = "new"
        return data

    assert checks.inspect_pr(push, REPO, 7, HEAD).state == "failed"


def test_no_github_or_conflict_never_means_done():
    assert checks.inspect_pr(lambda _: None, REPO, 7, HEAD).state == "unavailable"
    gh = Github()
    gh.pr["mergeable"] = False
    assert gh.observe().state == "failed"
    gh.pr["mergeable"] = None
    assert gh.observe().state == "pending"


def test_dependency_review_may_skip_where_the_dependency_graph_is_unavailable():
    gh = Github()
    gh.job("dependency review", 10, conclusion="skipped")
    assert gh.observe().state == "green"
    gh.jobs[-1]["conclusion"] = "failure"
    assert gh.observe().state == "failed"


def test_path_filtered_suite_must_register_and_run_all_jobs():
    gh = Github()
    gh.files = [{"filename": "dodaios/platform/clipboard_win.py"}]
    gh.pr["changed_files"] = 1
    assert gh.observe().state == "pending"
    gh.workflow(".github/workflows/appshot-cross-os.yml", 60, ["a", "b", "c", "d"])
    assert gh.observe().state == "pending"
    gh.job("e", 60)
    assert gh.observe().state == "green"
    gh.jobs[-1]["conclusion"] = "skipped"
    assert gh.observe().state == "failed"


def test_wait_polls_registration_without_dispatch_and_stops_on_red_or_timeout():
    sleeps = []
    results = iter([checks.Result(s, s) for s in ("unavailable", "pending", "green")])
    result = checks.wait_for_checks(
        lambda: next(results), clock=lambda: sum(sleeps), sleep=sleeps.append
    )
    assert result.state == "green" and len(sleeps) == 2
    red = checks.Result("failed", "same head")
    assert checks.wait_for_checks(lambda: red, sleep=pytest.fail) == red
    sleeps.clear()
    result = checks.wait_for_checks(
        lambda: checks.Result("pending", "running"),
        budget=20,
        clock=lambda: sum(sleeps),
        sleep=sleeps.append,
    )
    assert result.state == "pending" and sum(sleeps) == 20


def test_previous_codeql_attempt_cannot_cover_a_rerun():
    gh = Github()
    gh.runs[1].update(run_attempt=2, run_started_at="2026-01-04")
    assert gh.observe().state == "pending"
    gh.jobs[-1]["started_at"] = "2026-01-05"
    assert gh.observe().state == "green"


def test_successful_manual_matrix_can_skip_pr_only_and_unselected_jobs():
    gh = Github()
    gh.workflow(checks.CI, 40, checks.CORE - {"dependency review"})
    gh.runs[-1].update(event="workflow_dispatch", pull_requests=[])
    gh.job("dependency review", 40, conclusion="skipped")
    gh.job("frontend", 40, conclusion="skipped")
    gh.job("tests-macos (1)", 40)
    assert gh.observe().state == "green"
    assert checks.inspect_pr(gh, REPO, 7, HEAD, required=["tests-macos (1)"]).state == "pending"
    gh.jobs[-1]["conclusion"] = "failure"
    assert gh.observe().state == "failed"
    gh.jobs[-1]["conclusion"] = "success"
    gh.jobs = [j for j in gh.jobs if j["check_suite"]["id"] != 10]
    assert gh.observe().state != "green"


@pytest.mark.parametrize(
    "change",
    [
        {"event": "push"},
        {"head_repository": {"full_name": "other/fork"}},
        {"path": ".github/workflows/other.yml"},
        {"conclusion": "failure"},
    ],
)
def test_unrelated_or_failed_suite_cannot_hide_a_skip(change):
    gh = Github()
    gh.workflow(checks.CI, 40, checks.CORE - {"dependency review"})
    gh.runs[-1].update(event="workflow_dispatch", pull_requests=[])
    gh.runs[-1].update(change)
    gh.job("dependency review", 40, conclusion="skipped")
    assert gh.observe().state == "failed"


def test_manual_matrix_waits_for_completion_without_masking_failed_pr_jobs():
    gh = Github()
    gh.workflow(checks.CI, 40, [])
    run = gh.runs[-1]
    run.update(event="workflow_dispatch", pull_requests=[], status="queued", conclusion=None)
    assert gh.observe().state == "pending"
    run.update(status="in_progress")
    gh.job("dependency review", 40, conclusion="skipped")
    assert gh.observe().state == "pending"
    gh.jobs[0]["conclusion"] = "failure"
    assert gh.observe().state == "failed"
    gh.jobs[0]["conclusion"] = "success"
    run.update(status="completed", conclusion="success")
    assert gh.observe().state == "green"
    gh.jobs.pop()
    run.update(conclusion="cancelled")
    assert gh.observe().state == "failed"
