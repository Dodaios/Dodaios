"""One pre-start question even with an immediate retry or several concerns."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dodaios.briefs import BriefDraft, Order, Recipient, decisions, gate
from dodaios.orchestrator.verification.senior_contracts import notice
from tests.fakes.fake_watchdog_clock import ScriptedWatchdogClock


def _order(task: str, *, folder: str = "", first: bool = True, words: str = "") -> Order:
    return Order(
        writer="lead", writer_session="lead", draft=BriefDraft(task=task), person_words=words,
        recipient=Recipient(folder=folder, first_order=first),
    )


@pytest.mark.parametrize(("task", "reason"), [
    ("Change auth/session.py", "high_risk"),
    (r"Fix src\security\tokens.ts", "high_risk"),
    ("Update config.toml", "high_risk"),
    ("Rewrite .github/workflows/test.yml", "high_risk"),
    ("Improve db/schema.prisma", "high_risk"),
    ("Fix src/api/a.py src/ui/b.ts src/core/c.rs", "wide_scope"),
    ("Give upload a quick fix or refactor the whole client", "ambiguous"),
    ("Make it better.", "missing_intent"),
])
def test_one_question_then_send(
    task: str, reason: str, briefs_on: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gate, "_REVISION_MIN_AGE_S", 3.0)
    order = _order(task)
    first = gate.review(order)
    assert not first.send and first.warning and first.warning.reason == reason
    assert first.warning.brief_id == first.brief_id
    assert first.reply()["warning"] == notice(first.warning)
    assert len(first.reply()["fix"]) == 1
    second = gate.review(order)
    assert second.send and second.revised and second.warning is None
    assert second.brief_id == first.brief_id
    assert gate.review(order) is second


def test_disjoint_siblings_each_get_their_own_question(
    briefs_on: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = ScriptedWatchdogClock([True])
    monkeypatch.setattr(gate, "time", clock)
    monkeypatch.setattr(gate, "_REVISION_MIN_AGE_S", 3.0)
    left = gate.review(_order("Fix auth/login.py"))
    right = gate.review(_order("Fix auth/logout.py"))
    assert not left.send and not right.send and left.brief_id != right.brief_id
    clock.wait(0.1)
    for name, old in [("logout", right), ("login", left)]:
        revised = gate.review(_order(f"Reject expired tokens in auth/{name}.py and add tests."))
        assert revised.send and revised.revised and revised.brief_id == old.brief_id
        assert revised.warning is None


def test_conflict_precedes_other_risks_and_survives_ticket_reload(
    project: Path, briefs_on: Any,
) -> None:
    (project / "auth").mkdir()
    (project / "auth" / "cache.py").touch()
    rule = decisions.record(
        project, rule="Never use Redis", reason="No network on devices",
        paths=("auth/",), source_ev="ev:lead:1",
    )
    order = _order("Use Redis in auth/cache.py.", folder=str(project))
    first = gate.review(order)
    assert not first.send and first.warning and first.warning.reason == "decision_conflict"
    assert first.warning.conflicts[0].decision == rule
    assert len(first.to_fix()) == 1
    second = gate.review(order)
    assert second.send and second.warning is None
    ticket = second.ticket()
    assert ticket.decisions == (rule,)
    loaded = gate.Ticket.from_meta(json.loads(json.dumps(ticket.meta())))
    assert loaded and loaded.decisions == ticket.decisions


def test_identical_retry_respects_new_and_superseded_decisions(
    project: Path, briefs_on: Any,
) -> None:
    order = _order("Use Redis in sync/client.py.", folder=str(project))
    initially = gate.review(order)
    assert initially.send and not initially.ticket().decisions
    old = decisions.record(
        project, rule="Never use Redis", reason="Offline usage",
        paths=("sync/",), source_ev="ev:lead:1",
    )
    warning = gate.review(order)
    assert not warning.send and warning.warning and warning.warning.conflicts[0].decision == old
    revised = gate.review(order)
    assert revised.send and revised.ticket().decisions == (old,)
    assert gate.review(order) is revised
    current = decisions.record(
        project, rule="Use Redis", reason="Online only", paths=("sync/",),
        source_ev="ev:lead:2", supersedes=old.id,
    )
    refreshed = gate.review(order)
    assert refreshed.send and refreshed.ticket().decisions == (current,)
    assert not refreshed.kit.conflicts


@pytest.mark.parametrize("task", [
    "Fix the typo in src/author.ts.",
    "Review auth/login.py for stale tokens.",
    "Update docs/security.md and tests/test_auth.py.",
    "Fix src/label.ts without touching auth/login.py.",
    "Fix src/logic.py.\nDo not modify: auth/keys.py, config.toml",
    "Patch sync/client.py without refactoring it.",
    "Add a retry to the uploader.",
    "Fix src/api/a.py src/ui/b.ts src/core/c.rs so that all use UTC.",
])
def test_low_risk_orders_go_straight_through(task: str, briefs_on: Any) -> None:
    decision = gate.review(_order(task))
    assert decision.send and decision.warning is None
    assert "decisions" not in decision.ticket().meta()


def test_notes_off_and_followups_never_ask(briefs_on: Any) -> None:
    task = "Change auth/session.py"
    note = gate.review(_order(task), mode=gate.MODE_NOTE)
    assert note.send and note.warning is None and note.to_fix()[0].code == "high_risk"
    off = gate.review(_order(task), mode=gate.MODE_OFF)
    assert off.send and off.warning is None and not off.findings
    followup = gate.review(_order(task, first=False))
    assert followup.send and followup.warning is None


def test_clarifying_a_bare_order_within_the_same_turn_uses_its_revision(
    briefs_on: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gate, "_REVISION_MIN_AGE_S", 3.0)
    first = gate.review(_order("Fix this."), retry_scope="turn-1")
    assert first.warning and first.warning.reason == "missing_intent"
    second = gate.review(_order("Reject stale tokens in auth/login.py"), retry_scope="turn-1")
    assert second.send and second.revised and second.warning is None
    assert first.brief_id == second.brief_id


def test_short_prompt_with_a_wide_assignment(briefs_on: Any) -> None:
    order = _order(
        "Edit ui/list.ts, api/upload.py and core/time.rs to retry small uploads on timeout.",
        words="Improve uploads.",
    )
    first = gate.review(order)
    assert first.warning and first.warning.reason == "wide_scope"


@pytest.mark.parametrize("prompt", [
    "Make it better.", "Mach es besser.",  # i18n-allow: input vocabulary
    "Mejora esto.", "Melhore isso.", "优化一下。",
])
def test_unspecified_input_in_every_supported_language(prompt, briefs_on):
    first = gate.review(_order(prompt))
    assert not first.send and first.warning and first.warning.reason == "missing_intent"
    assert gate.review(_order(prompt)).send


async def test_sensitive_absolute_target_and_nested_plan_ownership_are_checked(briefs_on, tmp_path):
    from dodaios.briefs import handoff
    from dodaios.core.coding_plan import CodingPlan

    sensitive = tmp_path / "auth" / "session.py"
    sensitive.parent.mkdir()
    sensitive.touch()
    recipient = Recipient(folder=str(tmp_path))
    first = await handoff.check({"prompt": f"Change {sensitive}"}, [recipient])
    assert first.warning and first.warning.paths == ("auth/session.py",)
    gate.forget_pending()
    plan = CodingPlan.parse([
        {"id": "change", "task": "Update validation", "owns": ["auth/session.py"]},
        {"id": "review", "task": "Review the complete result"},
    ])
    response = await handoff.check({"prompt": "Update the service", "_plan": plan}, [recipient])
    assert response.warning and response.warning.reason == "high_risk"
    assert response.warning.paths == ("auth/session.py",)
