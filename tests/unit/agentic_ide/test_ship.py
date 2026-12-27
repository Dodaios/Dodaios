"""Exercise the full ship stream without running a vendor process or mutating GitHub."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import runner_cli
from dodaios.agentic_ide import code_review, github_link, github_status, ship
from dodaios.core.coding_plan import planned_session
from dodaios.ui.web.code_review_routes import router

URL = "/api/agentic-ide/git/github/review/ship"
REQUEST = {
    "repo": "org/project",
    "number": 7,
    "head": "a" * 40,
    "base": "b" * 40,
    "target": "main",
    "language": "de",
    "allow_merge": True,
    "team": dict.fromkeys((*ship.FOCUS, "approve"), "opencode"),
}
PR = {
    "id": "p7",
    "repo": REQUEST["repo"],
    "number": 7,
    "state": "OPEN",
    "headRefOid": REQUEST["head"],
    "baseRefOid": REQUEST["base"],
    "headRefName": "topic",
    "baseRefName": "main",
    "partial": False,
    "changedFiles": 1,
    "additions": 1,
    "deletions": 1,
    "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS"}}}]},
    "repository": {"squashMergeAllowed": True, "viewerPermission": "WRITE"},
    "labels": {"nodes": []},
    "reviewThreads": {"nodes": [], "totalCount": 0},
    "mergeable": "MERGEABLE",
    "mergeStateStatus": "CLEAN",
    "isDraft": False,
    "isInMergeQueue": False,
    "isMergeQueueEnabled": False,
    "reviewDecision": None,
    "autoMergeRequest": None,
}
FILE = {
    "filename": "src/app.py",
    "patch": "@@ -1 +1 @@\n-old\n+new",
    "additions": 1,
    "deletions": 1,
}


@pytest.fixture()
def rig(monkeypatch):
    app = FastAPI()
    app.include_router(router)
    state = SimpleNamespace(
        pr=deepcopy(PR),
        row=FILE.copy(),
        calls=[],
        mutations=[],
        decisions=["merge"],
        reports={},
        reads=0,
        client=TestClient(app),
    )

    def detail(*args, **kwargs):
        state.reads += 1
        return deepcopy(state.pr)

    async def turn(handle, prompt, runner):
        assert planned_session.get() == handle.session.session_id
        assert handle.session.permission_mode == "plan" and handle.tools_disabled
        assert not handle.session.vendor_session
        assert await handle.request_approval() == "deny"
        role = prompt.split()[3]
        data = json.loads(prompt.split("\n", 1)[1])
        state.calls.append((role, handle.session.session_id, data))
        if role == "approve":
            assert set(data["reports"]) == set(ship.FOCUS)
            answer = {"decision": state.decisions.pop(0), "reason": "Check the boundary"}
        else:
            assert "reports" not in data
            await asyncio.sleep(0)
            assert len(state.calls) >= 3
            answer = state.reports.get(
                role,
                {"verdict": "pass", "checked": list(data["patches"]), "reason": "Checked line 1"},
            )
        await handle.emit({"kind": "assistant_text", "payload": {"text": json.dumps(answer)}})
        await handle.emit({"kind": "turn_finished", "payload": {"status": "done"}})

    monkeypatch.setattr(github_link, "credential", lambda: github_link.Credential("private", "app"))
    monkeypatch.setattr(code_review, "detail", detail)
    monkeypatch.setattr(code_review, "files", lambda *args: {"rows": [state.row]})
    monkeypatch.setattr(
        code_review, "_mutate", lambda _, action, body: state.mutations.append((action, body))
    )
    monkeypatch.setattr(github_status, "changed_here", lambda *args: None)
    monkeypatch.setattr(runner_cli.base, "cli_installed", lambda runner: True)
    monkeypatch.setattr(runner_cli, "run_cli_turn", turn)
    return state


def stream(rig, **updates):
    response = rig.client.post(URL, json={**REQUEST, **updates})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert "private" not in response.text
    return [json.loads(line) for line in response.iter_lines()]


@pytest.mark.parametrize("queue", [True, False])
def test_four_separate_sessions_and_one_conditional_mutation(rig, queue):
    rig.pr["isMergeQueueEnabled"] = queue
    events = stream(rig)
    assert events[-1]["stage"] == ("queued" if queue else "merged"), events
    assert rig.reads == 2
    assert len({sid for _, sid, _ in rig.calls}) == 4
    assert [role for role, *_ in rig.calls][-1] == "approve"
    assert [event["stage"] for event in events].count("report") == 3
    action, body = rig.mutations[0]
    assert len(rig.mutations) == 1
    assert action == ("ENQUEUE" if queue else "MERGE")
    assert body["expectedHeadOid"] == REQUEST["head"]
    assert body["pullRequestId"] == "p7"


def test_recheck_carries_feedback_without_cross_contamination(rig):
    rig.decisions = ["retry", "feedback"]
    assert stream(rig)[-1]["stage"] == "feedback"
    assert len(rig.calls) == 8
    for _, _, data in rig.calls[4:7]:
        assert data["previous"]["verdict"] == "pass"
        assert data["feedback"] == "Check the boundary"
        assert "reports" not in data
    assert not rig.mutations


def test_review_only_and_retry_limit(rig):
    assert stream(rig, allow_merge=False)[-1]["stage"] == "approved"
    rig.decisions = ["retry"] * 3
    assert stream(rig)[-1]["stage"] == "limit"
    assert len(rig.calls) == 16
    assert not rig.mutations


def test_objection_cannot_be_overridden(rig):
    rig.reports["privacy"] = {
        "verdict": "block",
        "checked": [FILE["filename"]],
        "reason": "PII in logs",
    }
    assert stream(rig)[-1]["stage"] == "feedback"
    assert not rig.mutations


@pytest.mark.parametrize(
    "patch",
    [
        {"isDraft": True},
        {"mergeStateStatus": "BLOCKED"},
        {"mergeable": "CONFLICTING"},
        {"reviewDecision": "CHANGES_REQUESTED"},
        {"reviewDecision": "REVIEW_REQUIRED"},
        {"labels": {"nodes": [{"name": code_review.APPROVAL_LABEL}]}},
        {"reviewThreads": {"nodes": [{"isResolved": False}], "totalCount": 1}},
        {"commits": {"nodes": [{"commit": {"statusCheckRollup": None}}]}},
        {"commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "FAILURE"}}}]}},
        {"autoMergeRequest": {"mergeMethod": "SQUASH"}},
        {"isInMergeQueue": True},
    ],
)
def test_repository_guards_are_independent_of_votes(rig, patch):
    rig.pr.update(patch)
    assert stream(rig)[-1]["stage"] == "blocked"
    assert not rig.mutations


@pytest.mark.parametrize("key", ["headRefOid", "baseRefOid", "baseRefName", "state"])
def test_stale_after_review_cannot_merge(rig, monkeypatch, key):
    original = code_review.detail

    def changed(*args, **kwargs):
        result = original(*args, **kwargs)
        if rig.reads > 1:
            result[key] = "changed"
        return result

    monkeypatch.setattr(code_review, "detail", changed)
    assert stream(rig)[-1]["code"] == "stale"
    assert not rig.mutations


@pytest.mark.parametrize(
    "patch,code",
    [
        ({"patch": None}, "incomplete"),
        ({"patch": "@@ -1 +1 @@\n+new"}, "incomplete"),
        ({"filename": ".env.local"}, "sensitive"),
        ({"previous_filename": "id_rsa"}, "sensitive"),
    ],
)
def test_no_partial_or_secret_diff_reaches_agents(rig, patch, code):
    rig.row.update(patch)
    assert stream(rig)[-1]["code"] == code
    assert not rig.calls and not rig.mutations


@pytest.mark.parametrize(
    "bad",
    [
        {"verdict": "pass", "checked": ["other"], "reason": "ok"},
        {"verdict": "pass", "checked": [], "reason": "ok"},
        {"verdict": "pass", "checked": [FILE["filename"]], "reason": " "},
        {"decision": "merge", "reason": "ok"},
    ],
)
def test_malformed_reports_stop_before_approval(rig, bad):
    rig.reports["security"] = bad
    assert stream(rig)[-1]["code"] == "failed"
    assert not any(role == "approve" for role, *_ in rig.calls)
    assert not rig.mutations


def test_explicit_request_and_real_seat_required(rig):
    assert rig.client.post(URL, json={**REQUEST, "allow_merge": "true"}).status_code == 422
    assert rig.client.post(URL, json={**REQUEST, "verdict": "merge"}).status_code == 422
    assert stream(rig, team={**REQUEST["team"], "review": "unknown"})[-1]["code"] == "seat"
    assert not rig.calls and not rig.mutations


def test_cancel_before_mutation_keeps_revision_untouched(rig):
    async def cancel():
        flow = ship.conduct("test", ship.Run.model_validate(REQUEST))
        async for event in flow:
            if event["stage"] == "merging":
                await flow.aclose()
                return
        pytest.fail("no final merge checkpoint")

    asyncio.run(cancel())
    assert not rig.mutations


def test_timeout_cancels_parallel_reviews(rig, monkeypatch):
    stopped = []

    async def hang(seat, prompt):
        try:
            await asyncio.Event().wait()
        finally:
            stopped.append(seat.provider)

    monkeypatch.setattr(ship.review, "ask_cli", hang)
    monkeypatch.setattr(ship.review, "REVIEW_TIMEOUT_S", 0.05)
    assert stream(rig)[-1]["code"] == "failed"
    assert len(stopped) == 3
    assert not rig.mutations


def test_full_pagination_required(rig, monkeypatch):
    rig.pr.update(changedFiles=31, additions=31, deletions=31)
    pages = []

    def files(*args):
        page = args[-1]
        pages.append(page)
        indices = range(30) if page == 1 else [30]
        return {"rows": [{**FILE, "filename": f"src/{i}.py"} for i in indices]}

    monkeypatch.setattr(code_review, "files", files)
    assert stream(rig)[-1]["stage"] == "merged"
    assert pages == [1, 2]
    assert all(len(data["patches"]) == 31 for _, _, data in rig.calls)


def test_provider_cannot_use_tools_or_return_incomplete_turn(rig, monkeypatch):
    original = runner_cli.run_cli_turn

    async def attempted(handle, prompt, runner):
        await handle.emit({"kind": "tool_call", "payload": {}})
        await original(handle, prompt, runner)

    monkeypatch.setattr(runner_cli, "run_cli_turn", attempted)
    assert stream(rig)[-1]["code"] == "failed"
    assert not rig.mutations
