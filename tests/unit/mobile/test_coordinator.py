"""TP-06/TP-07: once-only commits, reconciliation and revocation races."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.questions import QuestionOption, QuestionSpec
from dodaios.agent_chat.store import AgentChatStore
from dodaios.mobile import coordinator


class _Future:
    def done(self) -> bool:
        return False


def _device(**over: Any) -> Any:
    base = {
        "id": "dev1",
        "credential_epoch": 3,
        "session_ids": ["s1"],
        "has_decision_grant": lambda: True,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _spec(question: str = "Pick one") -> QuestionSpec:
    return QuestionSpec(
        question=question, options=(QuestionOption("A"), QuestionOption("B"))
    )


def _open_question(sid: str, qid: str = "q1") -> Any:
    return SimpleNamespace(
        session_id=sid,
        specs=(_spec(),),
        answers=[None],
        done=False,
        turn_id="t1",
    )


def _service(store: AgentChatStore, **over: Any) -> Any:
    svc = SimpleNamespace()
    svc.store = store
    svc._questions = over.get("questions", {})
    svc._TURN_PROMPT_TAIL = 2000
    svc._approvals = over.get("approvals", {})
    svc._approval_session = over.get("approval_session", {})
    svc._approval_call = over.get(
        "approval_call", {"a1": ("run_command", {"command": "ls"}, "Run ls")}
    )
    svc.deferred_approvals = SimpleNamespace(pending=lambda sid: [], get=lambda aid: None)
    calls = {"questions": [], "approvals": []}

    def _card(session_id, name, args, summary):
        if over.get("unsafe_card"):
            return {}
        return {
            "brief": "Run ls",
            "where": "work",
            "preview": {"fields": [{"key": "command", "label": "Command", "value": "ls"}]},
        }

    svc._approval_card = _card

    def submit_questions(session_id, question_id, answers):
        calls["questions"].append((session_id, question_id, list(answers)))
        if over.get("question_result", True) is False:
            return False
        if over.get("question_raises"):
            raise ValueError("send one answer per question (1)")
        return True

    def resolve_approval(session_id, approval_id, decision, **kw):
        calls["approvals"].append((session_id, approval_id, decision))
        return over.get("approval_result", True)

    svc.submit_questions = submit_questions
    svc.resolve_approval = resolve_approval
    svc.calls = calls

    async def submit_turn_question(session_id, question_id, answers, **kw):
        calls["questions"].append((session_id, question_id, list(answers)))
        return over.get("turn_result", True)

    svc.submit_turn_question = submit_turn_question
    return svc


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    store = AgentChatStore(tmp_path / "chat.db")
    store.create_session(
        provider="p", model="m", effort="", cwd=str(tmp_path), title="Chat", session_id="s1"
    )
    device = _device()
    monkeypatch.setattr(
        "dodaios.mobile.devices.get_devices",
        lambda: SimpleNamespace(devices=lambda: [device]),
    )
    return SimpleNamespace(store=store, device=device)


def _answers_body() -> dict[str, Any]:
    return {"answers": [{"index": 0, "option_indices": [0]}]}


def _submit(svc, device, decision_id, **kw):
    import asyncio

    payload = kw.pop("payload", _answers_body())
    return asyncio.run(
        coordinator.submit(
            svc,
            device,
            decision_id,
            operation_id=kw.pop("operation_id", "op-1"),
            revision=kw.pop("revision"),
            payload=payload,
        )
    )


def _current_revision(svc, device, decision_id: str) -> str:
    from dodaios.mobile import decisions as decisions_mod

    return decisions_mod.find_decision(svc, device.session_ids, decision_id)["revision"]


def test_question_submit_commits_once_and_retry_returns_same_receipt(env) -> None:
    svc = _service(env.store, questions={"q1": _open_question("s1")})
    dev = env.device
    rev = _current_revision(svc, dev, "q_q1")
    first = _submit(svc, dev, "q_q1", revision=rev)
    assert first["outcome"] == "accepted"
    assert first["dispatch_state"] == "acknowledged"
    assert len(svc.calls["questions"]) == 1

    again = _submit(svc, dev, "q_q1", revision=rev)
    assert again["receipt_id"] == first["receipt_id"]
    assert len(svc.calls["questions"]) == 1  # no extra continuation (AC-08)


def test_conflicting_payload_under_same_operation_conflicts(env) -> None:
    svc = _service(env.store, questions={"q1": _open_question("s1")})
    dev = env.device
    rev = _current_revision(svc, dev, "q_q1")
    _submit(svc, dev, "q_q1", revision=rev)
    with pytest.raises(coordinator.SubmitError) as err:
        _submit(
            svc,
            dev,
            "q_q1",
            revision=rev,
            payload={"answers": [{"index": 0, "option_indices": [1]}]},
        )
    assert err.value.status == 409


def test_stale_revision_and_unknown_decision_fail_closed(env, monkeypatch) -> None:
    svc = _service(env.store, questions={"q1": _open_question("s1")})
    dev = env.device
    with pytest.raises(coordinator.SubmitError) as stale:
        _submit(svc, dev, "q_q1", revision="deadbeef")
    assert stale.value.status == 409
    with pytest.raises(coordinator.SubmitError) as missing:
        _submit(svc, dev, "q_nope", revision="x")
    assert missing.value.status == 404
    # A stored grant whose enrollment does not cover the session sees nothing.
    narrow = _device(session_ids=["other"])
    monkeypatch.setattr(
        "dodaios.mobile.devices.get_devices",
        lambda: SimpleNamespace(devices=lambda: [narrow]),
    )
    with pytest.raises(coordinator.SubmitError) as unenrolled:
        _submit(svc, narrow, "q_q1", revision="x")
    assert unenrolled.value.status == 404


def test_revoked_or_grantless_device_is_denied(env, monkeypatch) -> None:
    svc = _service(env.store, questions={"q1": _open_question("s1")})
    rev = _current_revision(svc, env.device, "q_q1")
    monkeypatch.setattr(
        "dodaios.mobile.devices.get_devices",
        lambda: SimpleNamespace(devices=lambda: []),
    )
    with pytest.raises(coordinator.SubmitError) as revoked:
        _submit(svc, env.device, "q_q1", revision=rev)
    assert revoked.value.status == 401

    legacy = _device(has_decision_grant=lambda: False)
    with pytest.raises(coordinator.SubmitError) as no_grant:
        _submit(svc, legacy, "q_q1", revision=rev)
    assert no_grant.value.status == 403


def test_approval_allow_once_dispatches_through_shared_path(env) -> None:
    svc = _service(
        env.store,
        approvals={"a1": _Future()},
        approval_session={"a1": "s1"},
    )
    dev = env.device
    rev = _current_revision(svc, dev, "a_a1")
    receipt = _submit(
        svc,
        dev,
        "a_a1",
        revision=rev,
        payload={"decision": "allow_once"},
    )
    assert receipt["dispatch_state"] == "acknowledged"
    assert svc.calls["approvals"] == [("s1", "a1", "allow")]


def test_missing_waiter_is_uncertain_never_replayed(env) -> None:
    svc = _service(env.store, questions={"q1": _open_question("s1")}, question_result=False)
    dev = env.device
    rev = _current_revision(svc, dev, "q_q1")
    with pytest.raises(coordinator.SubmitError) as err:
        _submit(svc, dev, "q_q1", revision=rev)
    assert err.value.status == 410
    assert len(svc.calls["questions"]) == 1
    found = coordinator.receipt_for_operation(svc, dev, "op-1")
    assert found is not None
    assert found["dispatch_state"] == "uncertain"


def test_invalid_card_is_rejected_before_any_reservation(env) -> None:
    """TP-04: bad fields are named, the card stays open, nothing is reserved."""
    svc = _service(env.store, questions={"q1": _open_question("s1")})
    dev = env.device
    rev = _current_revision(svc, dev, "q_q1")
    with pytest.raises(coordinator.SubmitError) as err:
        _submit(svc, dev, "q_q1", revision=rev, payload={"answers": []})
    assert err.value.status == 422
    codes = {f["code"] for f in err.value.field_errors}
    assert codes == {"missing_answer"}
    # The operation id was never consumed: no receipt exists to reconcile.
    assert coordinator.receipt_for_operation(svc, dev, "op-1") is None
    assert svc.calls["questions"] == []


def test_receipt_lookup_is_scoped_to_the_owning_device(env) -> None:
    svc = _service(env.store, questions={"q1": _open_question("s1")})
    dev = env.device
    rev = _current_revision(svc, dev, "q_q1")
    receipt = _submit(svc, dev, "q_q1", revision=rev)
    assert coordinator.receipt_by_id(svc, dev, receipt["receipt_id"]) is not None
    other = _device(id="dev2", credential_epoch=9, session_ids=["s1"])
    assert coordinator.receipt_by_id(svc, other, receipt["receipt_id"]) is None
    assert coordinator.receipt_for_operation(svc, other, "op-1") is None


def _multi_spec() -> QuestionSpec:
    from dodaios.agent_chat.questions import MULTI

    return QuestionSpec(
        question="Pick many",
        options=(QuestionOption("A"), QuestionOption("B"), QuestionOption("C")),
        kind=MULTI,
    )


def _text_spec(allow_custom: bool = True) -> QuestionSpec:
    from dodaios.agent_chat.questions import TEXT

    return QuestionSpec(question="Say it", options=(), kind=TEXT, allow_custom=allow_custom)


def _card(sid: str, specs, answers=None, qid: str = "q1") -> Any:
    return SimpleNamespace(
        session_id=sid,
        specs=tuple(specs),
        answers=list(answers) if answers is not None else [None] * len(specs),
        done=False,
        turn_id="t1",
    )


def _codes(err: coordinator.SubmitError) -> set[str]:
    return {f["code"] for f in err.value.field_errors} if False else {
        f["code"] for f in err.field_errors
    }


def test_multi_and_text_answers_translate_for_the_shared_path(env) -> None:
    svc = _service(
        env.store,
        questions={"q1": _card("s1", [_multi_spec(), _text_spec()])},
    )
    dev = env.device
    rev = _current_revision(svc, dev, "q_q1")
    receipt = _submit(
        svc,
        dev,
        "q_q1",
        revision=rev,
        payload={
            "answers": [
                {"index": 0, "option_indices": [0, 2]},
                {"index": 1, "text": "  my own words  "},
            ]
        },
    )
    assert receipt["dispatch_state"] == "acknowledged"
    sent = svc.calls["questions"][0][2]
    assert sent == [{"option_indices": [0, 2]}, {"text": "my own words"}]


def test_tp04_invalid_fields_are_all_named_with_zero_mutation(env) -> None:
    svc = _service(
        env.store,
        questions={"q1": _card("s1", [_spec(), _spec("Second"), _multi_spec()])},
    )
    dev = env.device
    rev = _current_revision(svc, dev, "q_q1")
    bad = [
        {"index": 0, "option_indices": [0], "text": "both"},   # conflicting
        {"index": 0, "option_indices": [0]},                    # duplicate
        {"index": 1, "option_indices": [9]},                    # unknown option
        {"index": 2, "option_indices": [0, 1, 2, 3]},            # out of range + dup idx below
        {"index": 7, "option_indices": [0]},                    # unknown index
        {"index": 1, "option_index": 0},                        # extra key, no valid payload
        "not-an-object",
    ]
    with pytest.raises(coordinator.SubmitError) as err:
        _submit(svc, dev, "q_q1", revision=rev, payload={"answers": bad})
    assert err.value.status == 422
    codes = _codes(err.value)
    assert {"conflicting_answer", "duplicate_index", "unknown_option",
            "unknown_index", "invalid_answer"} <= codes
    assert svc.calls["questions"] == []
    assert coordinator.receipt_for_operation(svc, dev, "op-1") is None


def test_tp04_accepted_fields_are_readonly_and_missing_required_named(env) -> None:
    from dodaios.agent_chat.questions import PERSON, QuestionAnswer

    accepted = QuestionAnswer("A", 0, PERSON)
    svc = _service(
        env.store,
        questions={"q1": _card("s1", [_spec(), _spec("Second")], answers=[accepted, None])},
    )
    dev = env.device
    rev = _current_revision(svc, dev, "q_q1")
    # Overwriting the accepted field and skipping the open one: both named.
    with pytest.raises(coordinator.SubmitError) as err:
        _submit(
            svc,
            dev,
            "q_q1",
            revision=rev,
            payload={"answers": [{"index": 0, "option_indices": [1]}]},
        )
    assert _codes(err.value) == {"accepted_readonly", "missing_answer"}
    # Answering only the open field is the valid whole-card submit.
    receipt = _submit(
        svc,
        dev,
        "q_q1",
        revision=rev,
        operation_id="op-2",
        payload={"answers": [{"index": 1, "option_indices": [0]}]},
    )
    assert receipt["dispatch_state"] == "acknowledged"
    sent = svc.calls["questions"][0][2]
    assert sent[0] is None and sent[1] == {"option_indices": [0]}


def test_tp04_empty_submit_only_when_everything_accepted(env) -> None:
    from dodaios.agent_chat.questions import PERSON, QuestionAnswer

    answers = [QuestionAnswer("A", 0, PERSON)]
    svc = _service(
        env.store, questions={"q1": _card("s1", [_spec()], answers=answers)}
    )
    dev = env.device
    rev = _current_revision(svc, dev, "q_q1")
    receipt = _submit(svc, dev, "q_q1", revision=rev, payload={"answers": []})
    assert receipt["dispatch_state"] == "acknowledged"
    assert svc.calls["questions"][0][2] == [None]


def test_tp04_text_where_prohibited_and_single_cardinality(env) -> None:
    strict = QuestionSpec(
        question="Only options", options=(QuestionOption("A"),), allow_custom=False
    )
    svc = _service(env.store, questions={"q1": _card("s1", [strict])})
    dev = env.device
    rev = _current_revision(svc, dev, "q_q1")
    with pytest.raises(coordinator.SubmitError) as err:
        _submit(
            svc, dev, "q_q1", revision=rev,
            payload={"answers": [{"index": 0, "text": "words"}]},
        )
    assert _codes(err.value) == {"text_not_allowed"}
    with pytest.raises(coordinator.SubmitError) as err2:
        _submit(
            svc, dev, "q_q1", revision=rev, operation_id="op-9",
            payload={"answers": [{"index": 0, "option_indices": [0, 0]}]},
        )
    # duplicates inside option_indices are invalid_options; len!=1 for single is cardinality
    assert _codes(err2.value) == {"invalid_options"}


def test_tp04_deferred_ask_submits_through_turn_question_path(env) -> None:
    """A deferred end-of-turn card validates and dispatches like a live one."""
    env.store.append_event(
        "s1",
        {
            "kind": "question_required",
            "payload": {
                "question_id": "d1",
                "turn_id": "t9",
                "deferred": True,
                "questions": [
                    {"question": "Ship it?",
                     "options": [{"label": "Yes"}, {"label": "No"}]}
                ],
            },
        },
    )
    svc = _service(env.store)
    dev = env.device
    rev = _current_revision(svc, dev, "q_d1")
    receipt = _submit(
        svc,
        dev,
        "q_d1",
        revision=rev,
        payload={"answers": [{"index": 0, "option_indices": [1]}]},
    )
    assert receipt["dispatch_state"] == "acknowledged"
    assert svc.calls["questions"] == [("s1", "d1", [{"option_indices": [1]}])]
    # And an incomplete card is refused before dispatch, same as live.
    env.store.append_event(
        "s1",
        {
            "kind": "question_required",
            "payload": {
                "question_id": "d2",
                "turn_id": "t10",
                "deferred": True,
                "questions": [
                    {"question": "One?", "options": [{"label": "A"}, {"label": "A2"}]},
                    {"question": "Two?", "options": [{"label": "B"}, {"label": "B2"}]},
                ],
            },
        },
    )
    rev2 = _current_revision(svc, dev, "q_d2")
    with pytest.raises(coordinator.SubmitError) as err:
        _submit(
            svc, dev, "q_d2", revision=rev2, operation_id="op-7",
            payload={"answers": [{"index": 0, "option_indices": [0]}]},
        )
    assert _codes(err.value) == {"missing_answer"}


def test_tp05_deny_once_maps_to_deny_and_unsafe_stays_desktop(env) -> None:
    """TP-05: only the exact once decision reaches the shared resolver."""
    svc = _service(
        env.store,
        approvals={"a1": _Future()},
        approval_session={"a1": "s1"},
    )
    dev = env.device
    rev = _current_revision(svc, dev, "a_a1")
    receipt = _submit(
        svc, dev, "a_a1", revision=rev,
        payload={"decision": "deny_once"}, operation_id="op-3",
    )
    assert receipt["dispatch_state"] == "acknowledged"
    assert svc.calls["approvals"] == [("s1", "a1", "deny")]

    unsafe = _service(
        env.store, unsafe_card=True,
        approvals={"a2": _Future()}, approval_session={"a2": "s1"},
        approval_call={"a2": ("run_command", {"command": "ls"}, "Run ls")},
    )
    rev2 = _current_revision(unsafe, dev, "a_a2")
    from dodaios.mobile import decisions as decisions_mod

    item = decisions_mod.find_decision(unsafe, dev.session_ids, "a_a2")
    assert item["state"] == "desktop_required"
    with pytest.raises(coordinator.SubmitError) as err:
        _submit(unsafe, dev, "a_a2", revision=rev2, operation_id="op-4",
                payload={"decision": "allow_once"})
    assert err.value.status == 409
    assert unsafe.calls["approvals"] == []


def test_tp05_permanent_only_approval_cannot_be_approved_from_mobile(env) -> None:
    """TP-05: ACP permanent-only approvals project desktop_required and reject submit."""
    from dodaios.mobile import decisions as decisions_mod

    svc = _service(
        env.store,
        approvals={"a1": _Future()},
        approval_session={"a1": "s1"},
    )
    svc._approval_options = {"a1": frozenset({"allow_always"})}
    item = decisions_mod.find_decision(svc, env.device.session_ids, "a_a1")
    assert item is not None
    assert item["state"] == "desktop_required"
    assert item["reason_code"] == "permanent_grant_only"
    assert item["capabilities"] == {"answer": False, "allow_once": False, "deny_once": False}

    with pytest.raises(coordinator.SubmitError) as err:
        _submit(
            svc,
            env.device,
            "a_a1",
            revision=item["revision"],
            operation_id="op-perm",
            payload={"decision": "allow_once"},
        )
    assert err.value.status == 409
    assert svc.calls["approvals"] == []
