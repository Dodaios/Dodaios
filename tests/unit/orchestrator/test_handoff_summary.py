"""One recorded handoff for both the lead and its chat, with no worker or network."""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from typing import Any

import pytest

from dodaios.brain.lead_doctrine import LEAD_DOCTRINE, LEAD_DOCTRINE_MAX_CHARS
from dodaios.orchestrator.verification import recorder, review, self_checks
from dodaios.orchestrator.verification.handoff_summary import build, interventions
from dodaios.orchestrator.verification.senior_contracts import (
    IntentFinding,
    LocalCheckResult,
    ProjectDecision,
    notice,
)
from dodaios.orchestrator.verification.store import VerificationStore
from dodaios.plugins.tool.verify_delegate import VerifyDelegateTool
from tests.fakes.factory_orders import OrderLog
from tests.fakes.fake_agent_chat import FakeChatService

RUN = {"run_id": "job_one", "session_id": "worker", "state": "ended", "turn_status": "done"}
SCAN = {
    "status": "clean", "tree_id": "tree", "paths": ["calc.py"], "files": 1,
    "added": 4, "deleted": 2, "committed": True, "head_sha": "1234567890abcdef",
}
LOCAL = LocalCheckResult("pytest", 0, 17, "passed")


def _step(name: str, i: int = 0, **detail: Any) -> dict[str, Any]:
    return {"step": name, "iteration": i, "detail": detail}


def test_doctrine_calls_for_the_card_inside_its_original_budget():
    assert len(LEAD_DOCTRINE) <= LEAD_DOCTRINE_MAX_CHARS == 2800
    assert "Changed · Caught & Verified · Needs your call" in LEAD_DOCTRINE
    assert "Push back once" in LEAD_DOCTRINE


def test_review_trace_keeps_only_citations_from_the_last_reviewed_output():
    diff = "--- a/calc.py\n+++ b/calc.py\n@@ -1 +1 @@\n-old\n+new\n"
    approved = review.parse(json.dumps({
        "verdict": "approve", "checked": ["calc.py:1", "calc.py:9", "calc.py:1"],
    }), diff)
    steps = [
        _step("review", verdict="approve", checked=["previous.py:2"]),
        _step("gates", 1, **SCAN), _step("review", 1, **approved.to_detail()),
    ]
    card = build(dict(RUN, iteration=1, verdict="unverified"), steps)
    assert card.reviewed_lines == ("calc.py:1",)
    assert card.verdict == "unverified"
    unsupported = review.parse(json.dumps({
        "verdict": "object", "findings": [{"file": "calc.py", "line": 8, "problem": "invented"}],
    }), diff)
    steps[-1] = _step("review", 1, **unsupported.to_detail())
    card = build(dict(RUN, iteration=1, verdict="unverified"), steps)
    assert card.reason_code == "review_ungrounded"
    assert not card.reviewed_lines and not card.findings


@pytest.mark.parametrize(("item", "expected"), [
    (_step("review_skipped", reason_code="review_limit"), "review_limit"),
    (_step("review_skipped", reason_code="review_restart"), "review_restart"),
    (_step("review", verdict="none", reason_code="review_partial"), "review_partial"),
    (_step("review", verdict="none", reason_code="unexpected"), "review_unavailable"),
    (_step("review", verdict="none"), "review_unavailable"),
    (_step("local_checks", checks=[asdict(replace(LOCAL, status="timeout", exit_code=None))]),
     "local_timeout"),
    (_step("local_checks", checks=[asdict(replace(LOCAL, status="error", exit_code=None))]),
     "local_inconclusive"),
])
def test_incomplete_proof_names_the_actual_obstacle(item, expected):
    card = build(dict(RUN, verdict="unverified"), [_step("gates", **SCAN), item])
    assert card.reason_code == expected


async def test_no_eligible_reviewer_is_visible_even_when_ci_passed():
    result = await review.run(None, brief="change", diff="+a", findings=[])
    card = build(dict(RUN, verdict="unverified"), [
        _step("gates", **SCAN), _step("evidence", checks="passing"),
        _step("review", **result.to_detail()),
    ])
    assert card.verdict == "unverified" and card.reason_code == "review_no_seat"


def test_verified_requires_a_clean_committed_output_and_current_ci():
    steps = [
        _step("gates", **SCAN), _step("evidence", checks="running"),
        _step("evidence:1", checks="passing"), _step("review", verdict="approve"),
    ]
    run = dict(RUN, verdict="verified")
    card = build(run, steps)
    assert card.verdict == "verified"
    assert card.commit == SCAN["head_sha"]
    assert "calc.py" in card.changed and card.commit[:12] in card.changed
    assert (card.added, card.deleted, card.paths) == (4, 2, ("calc.py",))
    assert card.review_status == "approve" and card.ci_status == "passing"
    assert not card.needs_user_call
    assert any("CI passed" in s for s in card.caught_and_verified)
    assert build(run, steps[:2]).verdict == "unverified"
    assert build(run, steps[:3] + [_step("review_intent")]).verdict == "unverified"
    dirty = [_step("gates", **dict(SCAN, committed=False)), *steps[1:]]
    assert build(run, dirty).verdict == "unverified"
    assert not build(run, dirty).commit


def test_only_confirmed_orders_and_bound_active_decisions_survive_a_retry():
    decision = ProjectDecision("D1", "Keep integer arithmetic", "Exact prices")
    steps = [
        _step("bound", decisions=[
            asdict(decision), asdict(replace(decision, id="D0", status="superseded")),
        ]),
        _step("gates", status="violations", findings=[
            {"severity": "violation", "rule": "C2", "path": "tests/test_calc.py"},
            {"severity": "ambiguous", "rule": "C5", "path": "AGENTS.md"},
        ]),
        _step("follow_up_intent", prompt="private prompt"),
        {**_step("follow_up_sent"), "status": "T2"},
        _step("gates", 1, **dict(SCAN, committed=False)),
        _step("local_checks", 1, checks=[asdict(LOCAL)]),
    ]
    run = dict(RUN, iteration=1, verdict="local_verified")
    card = build(run, steps)
    assert card.verdict == "local_verified"
    assert card.decision_refs == ("D1",)
    assert card.decisions == (decision,)
    assert card.scan_status == "clean" and card.files == 1
    assert not card.scan_findings and not card.findings
    assert card.local_checks == (LOCAL,)
    assert card.paths == ("calc.py",) and not card.commit
    assert "Local checks only" in card.needs_user_call[0]
    assert card.interventions == interventions(run, steps[:4])
    order, = card.interventions
    assert order.rules == ("C2",) and order.paths == ("tests/test_calc.py",)
    assert order.scan_findings[0].rule == "C2"
    assert order.iteration == 0 and order.session_id == "worker"
    assert any("C2" in line for line in card.caught_and_verified)
    assert any("pytest" in line and "passed" in line for line in card.caught_and_verified)
    payload = json.dumps(notice(card))
    assert "private prompt" not in payload and "CI passed" not in payload


def test_agent_checks_are_named_as_weaker_than_local_checks():
    log = OrderLog()
    log.start_turn("t1")
    log.run("call", "pytest", "1 passed")
    card = build(dict(RUN, verdict="self_checked"), [
        _step("gates", **SCAN), _step("self_checks", **self_checks.read(log.events)),
    ])
    assert card.verdict == "self_checked"
    assert "Only the agent" in card.needs_user_call[0]
    assert not card.local_checks and not card.ci_status


@pytest.mark.parametrize("verdict", ["self_checked", "verified", "local_verified"])
def test_a_previous_output_proves_nothing_about_a_new_one(verdict):
    run = dict(RUN, verdict=verdict, iteration=1, ci_status="passing", head_sha="stale")
    card = build(run, [
        _step("gates", **SCAN), _step("self_checks", passed=True),
        _step("local_checks", checks=[asdict(LOCAL)]), _step("evidence", checks="passing"),
    ])
    assert card.verdict == "unverified" and card.needs_user_call
    assert not (card.paths or card.commit or card.caught_and_verified or card.local_checks)


@pytest.mark.parametrize(("verdict", "reason"), [
    ("failed", "The order was refused"),
    ("unverified", "Cannot attribute this diff"),
    ("needs_decision", "Allow zero prices?"),
    ("superseded", "The person took over"),
])
def test_an_intent_or_withheld_order_never_counts_as_sent(verdict, reason):
    card = build(dict(RUN, verdict=verdict, verdict_reason=reason), [
        _step("follow_up_intent"), _step("follow_up_withheld"),
    ])
    assert card.verdict == verdict and reason in card.needs_user_call
    assert not card.caught_and_verified and not card.interventions


def test_follow_ups_reference_only_what_the_order_challenged():
    issue = IntentFinding("calc.py", 23, "An empty cart is charged")
    steps = [
        _step("evidence", checks="running"),
        _step("evidence:1", checks="failing", failing=["build"]),
        {**_step("follow_up_sent"), "status": "T1"},
        _step("review", 1, verdict="object", findings=[asdict(issue)]),
        {**_step("follow_up_sent", 1), "status": "T3"},
    ]
    first, second = interventions(dict(RUN, iteration=2), steps)
    assert first.checks == ("build",) and not first.findings
    assert second.findings == (issue,) and not second.checks
    local = replace(LOCAL, status="failed", exit_code=1)
    sent, = interventions(RUN, [_step("local_checks", checks=[asdict(local)]), steps[2]])
    assert sent.checks == ("pytest",)


@pytest.mark.parametrize(("state", "verdict"), [
    ("done", "local_verified"), ("failed", "failed"),
    ("blocked", "needs_decision"), ("cancelled", "superseded"),
])
async def test_tool_exposes_the_same_handoff_for_settled_jobs(tmp_path, ledger, state, verdict):
    ledger.create("ide_submission", job_id="job_one", target="thread:worker", state=state)
    store = VerificationStore(tmp_path / "verification.db")
    chat = FakeChatService(None)
    old = recorder.recorder()
    recorder.set_recorder(recorder.RunRecorder(store, chat))
    try:
        store.start_run("job_one", "worker")
        store.update_run("job_one", state="ended", turn_status="done", verdict=verdict,
                         tree_id="tree", verdict_reason="Recorded reason")
        if state == "done":
            store.add_step("job_one", 0, "gates", detail=SCAN)
            store.add_step("job_one", 0, "local_checks", detail={"checks": [asdict(LOCAL)]})
        expected = build(store.get("job_one"), store.steps("job_one"))
        answer = await VerifyDelegateTool().execute({"job_id": "job_one"}, None)
        assert answer.success and answer.output["handoff"] == notice(expected)
        assert answer.output["handoff"]["verdict"] == verdict
        if state == "done":
            assert "local_verified" in answer.output["summary"]
        else:
            assert answer.output["verdict"] != "verified"
        assert not chat.sent
    finally:
        recorder.set_recorder(old)
        store.close()

def test_handoff_does_not_promote_a_truncated_green_diff():
    card = build(dict(RUN, verdict="verified"), [
        _step("gates", **dict(SCAN, truncated=True)), _step("evidence", checks="passing"),
    ])
    assert card.verdict == "unverified" and card.reason_code == "incomplete_diff"
    assert card.truncated and card.needs_user_call


def test_the_card_carries_outstanding_lines_and_the_actual_decision_question():
    finding = IntentFinding("calc.py", 8, "Unexpected rounding")
    card = build(dict(RUN, verdict="failed"), [
        _step("gates", **SCAN), _step("review", verdict="object", findings=[asdict(finding)]),
    ])
    assert card.reason_code == "review_objected" and card.findings == (finding,)
    assert not card.decision_question
    question = build(dict(RUN, verdict="needs_decision", verdict_reason="Round up?"), [])
    assert question.decision_question == "Round up?"
