"""TP-03: the decisions projection shows only what is pending right now."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from dodaios.agent_chat.questions import QuestionOption, QuestionSpec
from dodaios.mobile import decisions as mod


def _spec(question: str = "Pick one") -> QuestionSpec:
    return QuestionSpec(question=question, options=(QuestionOption("A"), QuestionOption("B")))


class _Store:
    def __init__(self, sessions: dict[str, Any], events: dict[str, list[dict]] | None = None):
        self._sessions = sessions
        self._events = events or {}

    def get_session(self, session_id: str):
        return self._sessions.get(session_id)

    def list_events(self, session_id: str, *, after_seq: int = 0, tail: int | None = None):
        rows = self._events.get(session_id, [])
        return rows[-tail:] if tail else rows


def _session(sid: str, title: str = "Chat") -> Any:
    return SimpleNamespace(session_id=sid, title=title, cwd="", surface="agent")


def _open_question(sid: str, specs, answers=None) -> Any:
    return SimpleNamespace(
        session_id=sid,
        specs=tuple(specs),
        answers=list(answers) if answers is not None else [None] * len(specs),
        done=False,
    )


def _service(sessions, events=None, questions=None, approvals=None) -> Any:
    svc = SimpleNamespace()
    svc.store = _Store(sessions, events)
    svc._questions = questions or {}
    svc._TURN_PROMPT_TAIL = 2000
    futs = approvals or {}
    svc._approvals = {aid: f for aid, (f, _s) in futs.items()}
    svc._approval_session = {aid: s for aid, (_f, s) in futs.items()}
    svc._approval_call = {
        aid: ("run_command", {"command": "ls"}) for aid in futs
    }

    def _card(session_id, name, args, summary):
        return {
            "brief": "Run ls",
            "where": "work",
            "preview": {"fields": [{"key": "command", "label": "Command", "value": "ls"}]},
        }

    svc._approval_card = _card
    svc.deferred_approvals = SimpleNamespace(pending=lambda sid: [], get=lambda aid: None)
    return svc


class _Future:
    """The only Future API the projection reads."""

    def __init__(self, done: bool = False) -> None:
        self._done = done

    def done(self) -> bool:
        return self._done


def _pending_future() -> _Future:
    return _Future()


def test_live_question_on_an_enrolled_non_lead_session() -> None:
    svc = _service(
        {"s1": _session("s1", "Lead"), "s2": _session("s2", "Side")},
        questions={"q1": _open_question("s2", [_spec("Side question?")])},
    )
    items = mod.project_decisions(svc, ["s2"])
    assert len(items) == 1
    item = items[0]
    assert item["id"] == "q_q1" and item["kind"] == "question" and item["state"] == "pending"
    assert item["session_id"] == "s2" and item["session_title"] == "Side"
    assert item["capabilities"] == {"answer": True, "allow_once": False, "deny_once": False}
    assert item["questions"][0]["prompt"] == "Side question?"
    assert item["questions"][0]["options"][0]["label"] == "A"
    # The same card is invisible to a phone not enrolled in s2.
    assert mod.project_decisions(svc, ["s1"]) == []
    assert mod.project_decisions(svc, []) == []


def test_done_questions_and_resolved_events_are_never_resurrected() -> None:
    done_q = _open_question("s1", [_spec()])
    done_q.done = True
    events = {
        "s1": [
            {"kind": "question_required", "payload": {"question_id": "old1", "deferred": True,
                                                      "questions": [{"question": "Old?",
                                                                     "options": []}]}},
            {"kind": "question_resolved", "payload": {"question_id": "old1"}},
            {"kind": "turn_started", "payload": {}},
        ]
    }
    svc = _service({"s1": _session("s1")}, events=events, questions={"q2": done_q})
    assert mod.project_decisions(svc, ["s1"]) == []


def test_open_deferred_ask_is_projected_with_its_partial_answers() -> None:
    events = {
        "s1": [
            {"kind": "question_required",
             "payload": {"question_id": "d1", "turn_id": "t9", "deferred": True,
                         "questions": [{"question": "Ship it?",
                                        "options": [{"label": "Yes"}, {"label": "No"}]}]}},
            {"kind": "question_progress",
             "payload": {"question_id": "d1",
                         "answers": [{"answer": "Yes", "option_index": 0, "source": "person"},
                                     None]}},
        ]
    }
    svc = _service({"s1": _session("s1")}, events=events)
    items = mod.project_decisions(svc, ["s1"])
    assert [i["id"] for i in items] == ["q_d1"]
    assert len(items[0]["questions"]) == 1
    assert items[0]["questions"][0]["answered"] is True


def test_turn_started_closes_every_deferred_ask() -> None:
    events = {
        "s1": [
            {"kind": "question_required",
             "payload": {"question_id": "d1", "deferred": True,
                         "questions": [{"question": "Q?", "options": []}]}},
            {"kind": "turn_started", "payload": {}},
        ]
    }
    svc = _service({"s1": _session("s1")}, events=events)
    assert mod.project_decisions(svc, ["s1"]) == []


def test_pending_approval_with_safe_preview_is_actionable() -> None:
    fut = _pending_future()
    svc = _service(
        {"s1": _session("s1")},
        approvals={"ap1": (fut, "s1")},
    )
    items = mod.project_decisions(svc, ["s1"])
    assert len(items) == 1
    item = items[0]
    assert item["id"] == "a_ap1" and item["kind"] == "approval" and item["state"] == "pending"
    assert item["capabilities"]["allow_once"] and item["capabilities"]["deny_once"]
    assert item["action"]["name"] == "run_command"
    assert item["action"]["preview_complete"] is True


def test_approval_without_a_safe_preview_is_desktop_required() -> None:
    fut = _pending_future()
    svc = _service({"s1": _session("s1")}, approvals={"ap1": (fut, "s1")})
    svc._approval_card = lambda *a, **k: {}
    items = mod.project_decisions(svc, ["s1"])
    assert items[0]["state"] == "desktop_required"
    assert items[0]["capabilities"] == {"answer": False, "allow_once": False, "deny_once": False}
    assert items[0]["reason_code"] == "unsupported_adapter"


def test_done_approval_future_is_absent() -> None:
    svc = _service({"s1": _session("s1")}, approvals={"ap1": (_Future(True), "s1")})
    assert mod.project_decisions(svc, ["s1"]) == []


def test_deferred_approval_is_projected() -> None:
    from dodaios.agent_chat.approval_defer import Deferred

    item = Deferred("s1", "t1", "ap9", "c1", "run_command", {"command": "ls"}, "Run ls")
    svc = _service({"s1": _session("s1")})
    svc.deferred_approvals = SimpleNamespace(
        pending=lambda sid: ["ap9"] if sid == "s1" else [], get=lambda aid: item
    )
    # The deferred path uses describe_call, not _approval_card.
    import dodaios.agent_chat.approval_card as card_mod

    orig = card_mod.describe_call
    card_mod.describe_call = lambda *a, **k: {
        "brief": "Run ls",
        "preview": {"fields": [{"key": "command", "value": "ls"}]},
    }
    try:
        items = mod.project_decisions(svc, ["s1"])
    finally:
        card_mod.describe_call = orig
    assert [i["id"] for i in items] == ["a_ap9"]
    assert items[0]["state"] == "pending"


def test_open_plan_card_is_desktop_required() -> None:
    events = {
        "s1": [
            {"kind": "plan_ready", "payload": {"turn_id": "t1", "build_mode": "build"}},
        ]
    }
    svc = _service({"s1": _session("s1")}, events=events)
    items = mod.project_decisions(svc, ["s1"])
    assert len(items) == 1
    assert items[0]["id"] == "p_t1" and items[0]["state"] == "desktop_required"
    assert items[0]["reason_code"] == "plan_review_desktop"


def test_deleted_session_drops_its_decisions() -> None:
    svc = _service({}, questions={"q1": _open_question("gone", [_spec()])})
    assert mod.project_decisions(svc, ["gone"]) == []


def test_pagination_and_find() -> None:
    questions = {
        f"q{i}": _open_question("s1", [_spec(f"Q{i}?")]) for i in range(3)
    }
    svc = _service({"s1": _session("s1")}, questions=questions)
    page = mod.page_decisions(svc, ["s1"], limit=2)
    assert len(page["items"]) == 2 and page["next_cursor"] == "2"
    rest = mod.page_decisions(svc, ["s1"], cursor=page["next_cursor"], limit=2)
    assert len(rest["items"]) == 1 and rest["next_cursor"] is None
    first = page["items"][0]["id"]
    assert mod.find_decision(svc, ["s1"], first)["id"] == first
    assert mod.find_decision(svc, ["s1"], "q_nope") is None
    assert mod.find_decision(svc, [], first) is None


def test_revision_changes_with_the_decision() -> None:
    svc = _service({"s1": _session("s1")}, questions={"q1": _open_question("s1", [_spec()])})
    before = mod.find_decision(svc, ["s1"], "q_q1")["revision"]
    svc._questions["q1"].answers[0] = SimpleNamespace(to_payload=lambda: {"answer": "A"})
    # answered state feeds the revision parts
    after = mod.find_decision(svc, ["s1"], "q_q1")["revision"]
    assert before != after


def test_tp05_credential_and_plan_approvals_stay_desktop_required() -> None:
    """TP-05/AC-14: credentials and plan tools never get once-only phone caps."""
    futs = {
        "a1": (_pending_future(), "s1"),
        "a2": (_pending_future(), "s1"),
        "a3": (_pending_future(), "s1"),
    }
    svc = _service({"s1": _session("s1")}, approvals=futs)
    svc._approval_call = {
        # Carries a credential in its arguments: desktop-only.
        "a1": ("run_command", {"command": "cat .env"}),
        # A plan-review tool: the review window is a desktop affair.
        "a2": ("exit_plan_mode", {"plan": "do the thing"}),
        # An ordinary safe call stays once-only on the phone.
        "a3": ("run_command", {"command": "ls"}),
    }
    items = {i["id"]: i for i in mod.project_decisions(svc, ["s1"])}
    assert items["a_a1"]["state"] == "desktop_required"
    assert items["a_a1"]["reason_code"] == "credential_request"
    assert items["a_a1"]["capabilities"] == {
        "answer": False, "allow_once": False, "deny_once": False}
    assert items["a_a2"]["state"] == "desktop_required"
    assert items["a_a2"]["reason_code"] == "plan_review_desktop"
    assert items["a_a3"]["state"] == "pending"
    assert items["a_a3"]["capabilities"]["allow_once"] is True


def test_tp05_revision_binds_the_exact_action() -> None:
    """A changed argument is a different revision: stale submissions 409."""
    futs = {"a1": (_pending_future(), "s1")}
    svc = _service({"s1": _session("s1")}, approvals=futs)
    svc._approval_call = {"a1": ("run_command", {"command": "ls"})}
    first = mod.project_decisions(svc, ["s1"])[0]["revision"]
    svc._approval_call = {"a1": ("run_command", {"command": "rm -rf build"})}
    second = mod.project_decisions(svc, ["s1"])[0]["revision"]
    assert first != second


def test_tp05_permanent_only_acp_approval_is_desktop_required() -> None:
    """TP-05: ACP approvals lacking allow_once/reject_once stay desktop_required."""
    futs = {
        "a1": (_pending_future(), "s1"),
        "a2": (_pending_future(), "s1"),
        "a3": (_pending_future(), "s1"),
    }
    svc = _service({"s1": _session("s1")}, approvals=futs)
    svc._approval_call = {
        "a1": ("run_command", {"command": "ls"}),
        "a2": ("run_command", {"command": "ls"}),
        "a3": ("run_command", {"command": "ls"}),
    }
    svc._approval_options = {
        "a1": frozenset({"allow_always"}),
        "a2": frozenset({"allow_once", "reject_always"}),
        "a3": frozenset({"allow_once", "allow_always", "reject_once"}),
    }
    items = {i["id"]: i for i in mod.project_decisions(svc, ["s1"])}
    assert items["a_a1"]["state"] == "desktop_required"
    assert items["a_a1"]["reason_code"] == "permanent_grant_only"
    assert items["a_a1"]["capabilities"] == {
        "answer": False,
        "allow_once": False,
        "deny_once": False,
    }
    assert items["a_a2"]["state"] == "desktop_required"
    assert items["a_a2"]["reason_code"] == "permanent_grant_only"
    assert items["a_a3"]["state"] == "pending"
    assert items["a_a3"]["capabilities"] == {
        "answer": False,
        "allow_once": True,
        "deny_once": True,
    }
