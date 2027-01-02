"""The work summary's front folding: states, Concluded marks, quick tabs.

Every source is faked; what is under test is the derivation itself — the part
the spec pins down (CONTEXT.md "Front state", spec AC-01..AC-16).
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.work_resume.service import (
    IDLE_OUT_MS,
    FrontSources,
    WorkResumeService,
    _plain_front_line,
    _write_ai_front_line,
    collect_fronts,
    group_fronts,
)
from dodaios.work_resume.store import WorkResumeStore

NOW = 1_800_000_000_000


def _session(
    sid: str,
    *,
    surface: str = "agent",
    messages: int = 3,
    last_ms: int = NOW - 60_000,
    updated_ms: int = NOW - 60_000,
    title: str = "fix the bug",
    provider: str = "claude",
    account_id: str = "seat-1",
    started_by: str = "",
) -> SimpleNamespace:
    return SimpleNamespace(
        session_id=sid,
        surface=surface,
        message_count=messages,
        last_message_ms=last_ms,
        updated_ms=updated_ms,
        created_ms=last_ms - 1000,
        title=title,
        preview="last words of the thread",
        cwd="/code/app",
        provider=provider,
        account_id=account_id,
        started_by=started_by,
    )


def _state(needs: str = "", outcome: str = "done") -> SimpleNamespace:
    return SimpleNamespace(needs=needs, outcome=outcome, waiting_on="")


def _sources(
    *,
    sessions: list[Any] | None = None,
    running: set[str] | None = None,
    questions: dict[str, list[str]] | None = None,
    approvals: dict[str, list[str]] | None = None,
    pending: dict[str, dict[str, Any]] | None = None,
    states: dict[str, Any] | None = None,
    side: list[dict[str, Any]] | None = None,
    panes: list[dict[str, Any]] | None = None,
    missions: list[dict[str, Any]] | None = None,
    teams: tuple[list[dict[str, Any]], dict[str, str]] | None = None,
    boom: set[str] | None = None,
) -> FrontSources:
    running = running or set()
    questions = questions or {}
    approvals = approvals or {}
    pending = pending or {}
    states = states or {}
    side = side or []
    panes = panes or []
    missions = missions or []
    teams = teams or ([], {})
    boom = boom or set()

    def guard(kind: str, call: Any) -> Any:
        def inner() -> Any:
            if kind in boom:
                raise RuntimeError(f"{kind} source down")
            return call()
        return inner

    all_sessions = sessions or []
    return FrontSources(
        sessions=guard("chat", lambda: all_sessions),
        session_by_id=lambda sid: next((s for s in all_sessions if s.session_id == sid), None),
        running=lambda sid: sid in running,
        pending_questions=lambda sid: questions.get(sid, []),
        pending_approvals=lambda sid: approvals.get(sid, []),
        pending_resume=lambda sid: pending.get(sid),
        thread_state=lambda session, running_flag: states.get(
            session.session_id, _state()
        ),
        side_threads=guard("chat", lambda: side),
        panes=guard("terminal", lambda: panes),
        missions=guard("routine", lambda: missions),
        teams=guard("team", lambda: teams),
        cost_class=lambda provider, account: "included" if account else "billed",
    )


def _collect(sources: FrontSources, store: WorkResumeStore | None = None, now: int = NOW):
    store = store or WorkResumeStore(":memory:")
    return collect_fronts(sources, store, now=now)


def _by_key(fronts, key: str):
    return next(f for f in fronts if f.key == key)


def _front(
    key: str, state: str, *, last_ms: int = NOW, focused: bool = False
) -> Any:
    """A minimal Front for the service-level tests."""
    from dodaios.work_resume import service as svc_mod

    return svc_mod.Front(
        key=key, kind="coding", title=key, project="", state=state,
        last_activity_ms=last_ms, focused=focused,
    )


# ------------------------------------------------------------------- states


def test_open_thread_is_open():
    fronts, _ = _collect(_sources(sessions=[_session("s1")]))
    assert _by_key(fronts, "chat:s1").state == "open"


def test_running_thread_is_running():
    fronts, _ = _collect(
        _sources(sessions=[_session("s1")], running={"s1"})
    )
    assert _by_key(fronts, "chat:s1").state == "running"


def test_pending_question_is_needs_you():
    fronts, _ = _collect(
        _sources(sessions=[_session("s1")], questions={"s1": ["q1"]})
    )
    front = _by_key(fronts, "chat:s1")
    assert front.state == "needs_you"
    assert front.reason == "question"


def test_structured_needs_map_to_needs_you():
    fronts, _ = _collect(
        _sources(
            sessions=[_session("s1"), _session("s2"), _session("s3")],
            states={
                "s1": _state(needs="plan"),
                "s2": _state(needs="credential"),
                "s3": _state(needs="reply"),
            },
        )
    )
    assert _by_key(fronts, "chat:s1").state == "needs_you"
    assert _by_key(fronts, "chat:s2").state == "needs_you"
    # "reply" is a guess, not a card: it stays Open (spec failure-mode review).
    assert _by_key(fronts, "chat:s3").state == "open"


def test_error_outcome_is_interrupted_and_resumable():
    fronts, _ = _collect(
        _sources(sessions=[_session("s1")], states={"s1": _state(outcome="error")})
    )
    front = _by_key(fronts, "chat:s1")
    assert front.state == "interrupted"
    assert front.resumable is True
    assert front.resume_via == "chat"


def test_cancelled_turn_is_finished_even_when_flagged():
    fronts, _ = collect_fronts(
        _sources(
            sessions=[_session("cancelled")],
            states={"cancelled": _state(outcome="cancelled")},
        ),
        WorkResumeStore(":memory:"),
        now=NOW,
        focus_ids=frozenset({"cancelled"}),
    )
    front = _by_key(fronts, "chat:cancelled")
    assert (front.state, front.reason, front.resumable) == ("finished", "cancelled", False)


def test_old_error_expires_unless_the_person_kept_it_in_focus():
    old = NOW - IDLE_OUT_MS - 1
    sources = _sources(
        sessions=[_session("old-error", last_ms=old)],
        states={"old-error": _state(outcome="error")},
    )
    fronts, _ = collect_fronts(sources, WorkResumeStore(":memory:"), now=NOW)
    assert _by_key(fronts, "chat:old-error").state == "finished"
    fronts, _ = collect_fronts(
        sources, WorkResumeStore(":memory:"), now=NOW,
        focus_ids=frozenset({"old-error"}),
    )
    assert _by_key(fronts, "chat:old-error").state == "interrupted"


def test_turn_cut_mid_flight_is_interrupted():
    """No outcome at all = a turn opened and never finished (app closed)."""
    fronts, _ = _collect(
        _sources(sessions=[_session("s1")], states={"s1": _state(outcome="")})
    )
    assert _by_key(fronts, "chat:s1").state == "interrupted"


def test_waiting_usage_limit_is_interrupted_with_schedule():
    resets = time.time() + 3600
    fronts, _ = _collect(
        _sources(
            sessions=[_session("s1")],
            states={"s1": _state(outcome="")},
            pending={"s1": {"status": "waiting", "resets_at": resets}},
        )
    )
    front = _by_key(fronts, "chat:s1")
    assert front.state == "interrupted"
    assert front.reason == "limit"
    assert front.scheduled_resume_at == resets


def test_idle_out_finishes_an_old_open_front():
    old = NOW - IDLE_OUT_MS - 1
    fronts, _ = _collect(_sources(sessions=[_session("s1", last_ms=old, updated_ms=old)]))
    front = _by_key(fronts, "chat:s1")
    assert front.state == "finished"
    assert front.reason == "idle_out"


def test_concluded_mark_finishes_until_new_activity():
    store = WorkResumeStore(":memory:")
    store.conclude("chat:s1", NOW - 5000)
    fronts, _ = _collect(_sources(sessions=[_session("s1", last_ms=NOW - 60_000)]), store)
    front = _by_key(fronts, "chat:s1")
    assert front.state == "finished"
    assert front.reason == "concluded"

    # New activity after the mark: the front derives its state again.
    store.conclude("chat:s1", NOW - 120_000)
    fronts, _ = _collect(_sources(sessions=[_session("s1", last_ms=NOW - 60_000)]), store)
    assert _by_key(fronts, "chat:s1").state == "open"


def test_draft_session_is_not_a_front():
    fronts, _ = _collect(_sources(sessions=[_session("s1", messages=0)]))
    assert fronts == []


def test_hidden_surfaces_are_not_fronts():
    fronts, _ = _collect(
        _sources(sessions=[_session("s1", surface="society"), _session("s2", surface="jarvis")])
    )
    assert [f.key for f in fronts] == ["chat:s2"]
    assert fronts[0].kind == "conversation"


def test_team_member_sessions_fold_into_the_team_front():
    sessions = [_session("m1"), _session("m2")]
    team_row = {
        "team_id": "t1", "title": "ship it", "state": "paused",
        "reason": "interrupted", "updated_ms": NOW - 1000,
    }
    teams = ([team_row], {"m1": "t1", "m2": "t1"})
    fronts, _ = _collect(_sources(sessions=sessions, teams=teams))
    assert [f.key for f in fronts] == ["team:t1"]
    front = fronts[0]
    assert front.state == "interrupted"
    assert front.resumable is True
    assert front.resume_via == "team"


def test_side_thread_is_a_conversation_front():
    sessions = [_session("s1")]
    side = [{"session_id": "s1", "request": "quick question about the diff"}]
    fronts, _ = _collect(_sources(sessions=sessions, side=side))
    keys = {f.key for f in fronts}
    assert "side:s1" in keys and "chat:s1" in keys
    side_front = _by_key(fronts, "side:s1")
    assert side_front.kind == "conversation"
    assert side_front.title == "quick question about the diff"


def test_pane_states_map_onto_front_states():
    last = (NOW - 5000) / 1000
    def _pane(history_id: str, activity: str, **extra: Any) -> dict:
        return {
            "history_id": history_id, "activity": activity,
            "workspace_id": "w", "name": history_id, "last_output_at": last, **extra,
        }

    panes = [
        _pane("h1", "working"),
        _pane("h2", "asking"),
        _pane("h3", "failed", has_resume=True),
    ]
    fronts, _ = _collect(_sources(panes=panes))
    assert _by_key(fronts, "pane:h1").state == "running"
    assert _by_key(fronts, "pane:h2").state == "needs_you"
    h3 = _by_key(fronts, "pane:h3")
    assert h3.state == "interrupted"
    assert h3.resumable is True
    assert h3.resume_via == "pane"


def test_mission_states():
    missions = [
        {"id": "m1", "prompt": "run the suite", "state": "RUNNING", "updated_ms": NOW - 1000},
        {"id": "m2", "prompt": "old job", "state": "FAILED", "updated_ms": NOW - 1000},
        {"id": "m3", "prompt": "shipped", "state": "APPROVED", "updated_ms": NOW - 1000},
    ]
    fronts, _ = _collect(_sources(missions=missions))
    assert _by_key(fronts, "mission:m1").state == "running"
    assert _by_key(fronts, "mission:m2").state == "interrupted"
    assert _by_key(fronts, "mission:m3").state == "finished"
    # A routine run cannot resume itself.
    assert _by_key(fronts, "mission:m2").resumable is False


def test_unreadable_kind_does_not_sink_the_summary():
    fronts, unreadable = _collect(
        _sources(sessions=[_session("s1")], boom={"routine"})
    )
    assert unreadable == {"routine": "routine"}
    assert _by_key(fronts, "chat:s1").state == "open"


# ------------------------------------------------------------------ groups


def test_group_fronts_orders_and_splits():
    sources = _sources(
        sessions=[
            _session("needs", last_ms=NOW - 3000),
            _session("run", last_ms=NOW - 2000),
            _session("old", last_ms=NOW - IDLE_OUT_MS - 1),
        ],
        questions={"needs": ["q"]},
        running={"run"},
    )
    fronts, _ = _collect(sources)
    groups = group_fronts(fronts)
    assert [f["key"] for f in groups["needs_you"]] == ["chat:needs"]
    assert [f["key"] for f in groups["running"]] == ["chat:run"]
    assert [f["key"] for f in groups["finished"]] == ["chat:old"]
    assert len(groups["all"]) == 3


# ----------------------------------------------------------------- service


def test_service_summary_stamps_last_visit_and_counts(monkeypatch):
    store = WorkResumeStore(":memory:")
    service = WorkResumeService(lambda: None)
    service._store = store  # noqa: SLF001
    # Patch collect to a fixed set of fronts.

    fake_fronts = [
        _front("chat:a", "needs_you", last_ms=NOW - 1000),
        _front("chat:b", "finished", last_ms=NOW - 1000),
    ]
    monkeypatch.setattr(service, "collect", lambda focus_ids=frozenset(): (fake_fronts, {}))
    out = service.summary()
    assert out["counts"]["needs_you"] == 1
    assert out["counts"]["finished"] == 1
    assert "recently_finished" in out["sections"]
    assert store.get_int("last_visit_ms") > 0
    store.set_int("last_visit_ms", 42)
    service.summary(stamp_visit=False)
    assert store.get_int("last_visit_ms") == 42


def test_service_tile_counts_only_real_work():

    store = WorkResumeStore(":memory:")
    service = WorkResumeService(lambda: None)
    service._store = store  # noqa: SLF001
    fake = [
        _front("chat:a", "open", focused=True),
        _front("chat:b", "finished"),
        _front("chat:c", "needs_you"),
    ]
    service.collect = lambda focus_ids=frozenset(): (fake, {})  # type: ignore[method-assign]
    tile = service.tile()
    assert tile == {"count": 2, "needs_you": True}


def test_notice_claimed_once_per_marker():

    store = WorkResumeStore(":memory:")
    service = WorkResumeService(lambda: None)
    service._store = store  # noqa: SLF001
    fake = [_front("chat:a", "open", focused=True)]
    service.collect = lambda focus_ids=frozenset(): (fake, {})  # type: ignore[method-assign]
    first = service.notice()
    assert first["show"] is True
    assert first["counts"]["open"] == 1
    second = service.notice()
    assert second["show"] is False


def test_notice_hidden_when_nothing_is_open():

    store = WorkResumeStore(":memory:")
    service = WorkResumeService(lambda: None)
    service._store = store  # noqa: SLF001
    fake = [_front("chat:a", "finished")]
    service.collect = lambda focus_ids=frozenset(): (fake, {})  # type: ignore[method-assign]
    assert service.notice() == {"show": False, "counts": {}}


def test_quick_list_favors_owner_work_over_newer_auxiliary_failures(monkeypatch):
    from dodaios.work_resume import service as svc_mod

    monkeypatch.setattr(svc_mod, "now_ms", lambda: NOW)
    service = WorkResumeService(lambda: None)
    service._store = WorkResumeStore(":memory:")  # noqa: SLF001
    focused = [
        _front(f"chat:focus-{i}", "running", last_ms=NOW - i, focused=True)
        for i in range(5)
    ]
    auxiliary = [
        _front(f"chat:auto-{i}", "interrupted", last_ms=NOW - i)
        for i in range(4)
    ]
    for front in auxiliary:
        front.owner_started = False
        front.reason = "error"
    owner_recent = _front("chat:owner", "open", last_ms=NOW - 60_000)
    rows = [*auxiliary, *focused, owner_recent]
    service.collect = lambda focus_ids=frozenset(): (rows, {})  # type: ignore[method-assign]

    assert [row["key"] for row in service.quick("progress")["fronts"]] == [
        front.key for front in focused
    ]
    recent = service.quick("recent")["fronts"]
    assert [row["key"] for row in recent[:5]] == [front.key for front in focused]
    assert [row["key"] for row in recent[5:]] == ["chat:owner"]
    assert service.tile()["count"] == 5
    summary = service.summary(stamp_visit=False)
    assert summary["counts"]["open"] == 0
    assert {row["key"] for row in summary["all"]} == {front.key for front in rows}


def test_conclude_and_reopen_roundtrip():

    store = WorkResumeStore(":memory:")
    service = WorkResumeService(lambda: None)
    service._store = store  # noqa: SLF001
    fake = [_front("chat:a", "open")]
    service.collect = lambda: (fake, [])  # type: ignore[method-assign]
    assert service.conclude("chat:a") is True
    marks = store.concluded_map()
    assert list(marks) == ["chat:a"] and marks["chat:a"] > 0
    assert service.conclude("chat:missing") is False
    service.reopen("chat:a")
    assert store.concluded_map() == {}


def test_plain_front_line_prefers_question_then_error_then_preview():
    assert _plain_front_line(
        questions=["  Should I ship this?  "], approvals=["approve"], reason="error", preview="last"
    ) == "Should I ship this?"
    assert _plain_front_line(
        questions=[], approvals=[], reason="error", preview="last"
    ) == "reason:error"
    assert _plain_front_line(
        questions=[], approvals=[], reason="", preview="  last   words  "
    ) == "last words"


def test_ai_front_line_claim_is_cached_and_budgeted():
    store = WorkResumeStore(":memory:")
    assert store.claim_ai_line("chat:a", 10, "2026-12-12", 1) == "claimed"
    assert store.claim_ai_line("chat:a", 10, "2026-12-12", 1) == "pending"
    store.finish_ai_line("chat:a", 10, "Continue the migration")
    assert store.claim_ai_line("chat:a", 10, "2026-12-12", 1) == "cached"
    assert store.claim_ai_line("chat:b", 10, "2026-12-12", 1) == "quota"
    assert store.ai_line("chat:a", 10) == {"line": "Continue the migration", "failed": False}


def test_pending_ai_line_after_restart_falls_back_without_retry(tmp_path):
    path = tmp_path / "work_resume.db"
    first = WorkResumeStore(path)
    assert first.claim_ai_line("chat:a", 10, "2026-12-12", 50) == "claimed"
    first.close()
    reopened = WorkResumeStore(path)
    assert reopened.ai_line("chat:a", 10) == {"line": "", "failed": True}
    assert reopened.claim_ai_line("chat:a", 10, "2026-12-12", 50) == "failed"


@pytest.mark.asyncio
async def test_ai_front_line_uses_disclosed_model_and_caches_answer(monkeypatch):
    from dodaios.agent_chat import runner_brain
    from dodaios.core.protocols import BrainDelta

    class FakeBrain:
        async def complete(self, request: Any):
            assert request.max_tokens == 80
            yield BrainDelta(content="Resume the database migration")

    class FakeManager:
        def _get_brain(self, provider: str, model: str, *, scope: str) -> FakeBrain:
            assert (provider, model, scope) == (
                "local-openai",
                "chosen-model",
                "work-resume-front-lines",
            )
            return FakeBrain()

    monkeypatch.setattr(runner_brain, "brain_manager", lambda: FakeManager())
    store = WorkResumeStore(":memory:")
    service = WorkResumeService(lambda: None)
    service._store = store  # noqa: SLF001
    front = {
        "key": "chat:a",
        "last_activity_ms": 10,
        "title": "migration",
        "reason": "",
        "line": "table update",
    }
    assert store.claim_ai_line("chat:a", 10, "2026-12-12", 50) == "claimed"
    await _write_ai_front_line(
        service, "local-openai", "chosen-model", front, asyncio.Semaphore(1)
    )
    assert store.ai_line("chat:a", 10) == {"line": "Resume the database migration", "failed": False}
