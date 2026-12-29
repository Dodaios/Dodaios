"""The person's locks: what is locked, no learner changes (docs/self-improvement.md, "Locks").

Real registries in ``tmp_path``; no network, no provider.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.rsi import params
from dodaios.rsi.params.catalog import Index
from dodaios.rsi.params.spec import Param
from dodaios.rsi.policy import PolicyStore
from dodaios.self_change import (
    GATE,
    LOCKED_REASON,
    MEASUREMENT,
    OWNER,
    Draft,
    NotLockable,
    SelfChangeError,
    SelfChangeRegistry,
    State,
    Surface,
    TargetLocked,
    UnknownTarget,
)
from dodaios.self_change.registry import UNREADABLE_REASON
from dodaios.self_change.store import DB_NAME

from .test_measured import LIMIT, better, worse

CELL = "backend|claude-opus-5-5|claude-cli 2.1"
ACTIVE = f"{CELL}#active"
CANDIDATE = f"{CELL}#candidate"
POLICY = '{"evidence_wait_s":2700,"p_max":1}'
OTHER = '{"evidence_wait_s":2700,"p_max":0}'
LEARNER = "rsi-selector"


class Lab:
    """A registry with a parameter store and a policy store, and what it said and logged."""

    def __init__(self, root: Path, *, index: Index = params.INDEX) -> None:
        self.root = root
        self.notices: list[dict[str, Any]] = []
        self.audit: list[dict[str, Any]] = []
        self.moves: list[tuple[str, str, str]] = []
        self.params = params.ParamStore(root / "params.db", index=index)
        self.policies = PolicyStore(root / "rsi.db")
        self.registry = SelfChangeRegistry(
            root,
            notify=self.notices.append,
            audit=lambda: SimpleNamespace(record=self.audit.append),
            changed=lambda c: self.moves.append((c.id, c.surface.value, c.state.value)),
        )
        self.registry.register_handler(Surface.PARAMETER, self.params)
        self.registry.register_handler(Surface.CODING_POLICY, self.policies)

    def close(self) -> None:
        self.registry.close()
        self.params.close()
        self.policies.close()

    def value(self, name: str = LIMIT) -> Any:
        return self.params.value(name)

    def propose(self, value: int, name: str = LIMIT, *, author: str = "tuner") -> Any:
        text = params.text_for(self.params.index.by_name(name), value)
        return self.registry.propose(Draft(Surface.PARAMETER, name, text, author=author))

    def policy(self, target: str, text: str | None = POLICY, author: str = LEARNER) -> Any:
        return self.registry.propose(Draft(Surface.CODING_POLICY, target, text, author=author))

    def in_effect(self, value: int, name: str = LIMIT) -> Any:
        """A change that was measured better and is on trial."""
        change = self.propose(value, name)
        return self.registry.admit(change.id, better(), live=better().baseline)

    def sql(self, *statements: str) -> None:
        """Change the file behind the registry's back (a damaged record)."""
        conn = sqlite3.connect(self.root / DB_NAME)
        try:
            for statement in statements:
                conn.execute(statement)
            conn.commit()
        finally:
            conn.close()


@pytest.fixture
def lab(tmp_path: Path):
    built = Lab(tmp_path)
    yield built
    built.close()
    params.install(None)


def locked(lab: Lab, surface: Surface = Surface.PARAMETER, target: str = LIMIT) -> bool:
    return lab.registry.is_locked(surface, target)


# ------------------------------------------------------------------ propose


def test_a_proposal_on_a_locked_parameter_is_blocked_and_never_applied(lab: Lab) -> None:
    assert lab.registry.lock(Surface.PARAMETER, LIMIT) is True
    blocked = lab.propose(3)
    assert (blocked.state, blocked.note) == (State.BLOCKED, LOCKED_REASON)
    assert blocked.core is False and blocked.waits == ""
    assert lab.value() is None  # the value in effect is the shipped one
    assert lab.registry.candidates() == []  # nothing waits for a measurement
    assert lab.notices == []  # a refusal is the loop's business: no notice
    assert lab.audit[-1]["outcome"] == "blocked" and LOCKED_REASON in lab.audit[-1]["error"]
    assert lab.registry.stack() == []


def test_a_locked_value_that_was_learned_stays_exactly_as_it_is(lab: Lab) -> None:
    lab.in_effect(4)
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    assert lab.propose(2).state is State.BLOCKED
    assert lab.value() == 4 and [c.after for c in lab.registry.learned()] == [
        params.text_for(params.INDEX.by_name(LIMIT), 4)
    ]


def test_every_author_but_the_person_is_refused_and_the_person_is_not(lab: Lab) -> None:
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    for author in ("tuner", "lines", "rsi-selector", "memory-learner", "self-build", ""):
        assert lab.propose(3, author=author).state is State.BLOCKED
    own = lab.propose(3, author=OWNER)  # the person is not held back by their own lock
    assert (own.state, own.waits) == (State.PROPOSED, MEASUREMENT)


def test_a_locked_target_is_not_checked_against_the_gate_at_all(lab: Lab) -> None:
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    calls: list[Draft] = []
    real = lab.registry.gate.run
    lab.registry.gate.run = lambda draft: calls.append(draft) or real(draft)  # type: ignore[method-assign]
    lab.propose(3)
    assert calls == []
    assert lab.registry.store.evaluations() == []


def test_a_malformed_proposal_on_a_locked_target_is_blocked_for_the_lock(lab: Lab) -> None:
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    bad = lab.registry.propose(Draft(Surface.PARAMETER, LIMIT, '{"base":6,"value":99}', author="t"))
    assert bad.state is State.BLOCKED and bad.note == LOCKED_REASON


# ---------------------------------------------------------- candidates, admit


def test_locking_declines_a_candidate_that_waits_and_admit_refuses_it_after(lab: Lab) -> None:
    waiting = lab.propose(4)
    other = lab.propose(8, "recall.fetch_factor")
    assert lab.registry.candidates() == [waiting, other]
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    declined = lab.registry.store.get(waiting.id)
    assert (declined.state, declined.note) == (State.BLOCKED, LOCKED_REASON)
    assert lab.registry.candidates() == [other]  # an unrelated one keeps waiting
    assert lab.registry.store.evidence(waiting.id) == []  # no measurement was spent on it
    with pytest.raises(TargetLocked):
        lab.registry.admit(waiting.id, better(), live="fp_now")
    assert lab.value() is None


def test_admit_refuses_a_candidate_of_a_locked_target_even_when_called_directly(lab: Lab) -> None:
    """A candidate that was proposed before the lock and was not declined (a lock written by
    anything but ``lock``) still cannot be let in."""
    waiting = lab.propose(4)
    lab.registry.store.add_lock("parameter", LIMIT)
    with pytest.raises(TargetLocked, match=LOCKED_REASON):
        lab.registry.admit(waiting.id, better(), live="fp_now")
    assert lab.registry.store.get(waiting.id).state is State.PROPOSED
    assert lab.value() is None
    assert lab.registry.store.evidence(waiting.id) == []
    with pytest.raises(TargetLocked):
        lab.registry.decline(waiting.id, worse())  # no state change either way


def test_a_lock_set_after_the_measurement_but_before_admit_wins(lab: Lab) -> None:
    waiting = lab.propose(4)
    found = better()  # "measured"
    racer = threading.Thread(target=lab.registry.lock, args=(Surface.PARAMETER, LIMIT))
    racer.start()
    racer.join(10)
    assert not racer.is_alive()
    with pytest.raises(TargetLocked):
        lab.registry.admit(waiting.id, found, live=found.baseline)
    assert lab.value() is None and lab.registry.store.get(waiting.id).state is State.BLOCKED


def test_the_check_and_the_change_are_one_step_under_the_registry_lock(lab: Lab) -> None:
    """While ``admit`` is inside the registry no lock can be set between its check and its write,
    and a lock that is waiting to be set is not lost."""
    waiting = lab.propose(4)
    result: dict[str, Any] = {}
    with lab.registry._lock:  # a round is in the middle of admit
        racer = threading.Thread(target=lab.registry.lock, args=(Surface.PARAMETER, LIMIT))
        racer.start()
        racer.join(0.3)
        assert racer.is_alive()  # the lock waits for the registry
        result["admitted"] = lab.registry.admit(waiting.id, better(), live="fp_now")
    racer.join(10)
    assert result["admitted"].state is State.TRIAL  # admit was first: it applied as measured
    assert locked(lab) and lab.value() == 4  # the lock did land, and now holds this value


# --------------------------------------------------------------------- settle


def test_settle_neither_confirms_nor_takes_back_a_locked_trial(lab: Lab) -> None:
    trial = lab.in_effect(4)
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    for evidence in (worse(), better()):
        again = lab.registry.settle(trial.id, evidence)
        assert again.state is State.TRIAL  # still on trial, and in effect
    assert lab.value() == 4
    assert [row["step"] for row in lab.registry.store.evidence(trial.id)] == ["admit"]
    assert [c.id for c in lab.registry.learned()] == [trial.id]


def test_settle_does_not_take_back_a_locked_live_change(lab: Lab) -> None:
    live = lab.registry.settle(lab.in_effect(4).id, better())
    assert live.state is State.LIVE
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    assert lab.registry.settle(live.id, worse()).state is State.LIVE
    assert lab.value() == 4
    assert len(lab.registry.store.evidence(live.id)) == 2  # admit, and the confirmation before


def test_unlocking_gives_back_todays_behaviour(lab: Lab) -> None:
    trial = lab.in_effect(4)
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    assert lab.propose(2).state is State.BLOCKED
    assert lab.registry.unlock(Surface.PARAMETER, LIMIT) is True
    assert not locked(lab)
    assert lab.propose(2).state is State.PROPOSED  # a candidate again
    assert lab.registry.settle(trial.id, worse()).state is State.REVERTED
    assert lab.value() is None


# ------------------------------------------------------------------- rollback


def test_no_automatic_rollback_gets_through_a_lock(lab: Lab) -> None:
    trial = lab.in_effect(4)
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    for actor in (GATE, "rsi-selector", "tuner", "self-build", "anyone"):
        with pytest.raises(TargetLocked):
            lab.registry.rollback(trial.id, actor=actor)
    assert lab.registry.rollback_since(0, actor=GATE) == []
    assert lab.registry.rollback_since(0, actor="tuner") == []
    assert lab.value() == 4 and lab.registry.store.get(trial.id).state is State.TRIAL


def test_the_persons_own_undo_works_on_a_locked_target_and_the_lock_stays(lab: Lab) -> None:
    trial = lab.in_effect(4)
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    done = lab.registry.rollback(trial.id, actor=OWNER)
    assert [c.state for c in done] == [State.REVERTED]
    assert lab.value() is None  # the value as shipped
    assert locked(lab)  # the lock stays until the person lifts it
    assert lab.propose(3).state is State.BLOCKED  # so it stays as shipped


def test_the_persons_undo_since_works_on_locked_targets_too(lab: Lab) -> None:
    lab.in_effect(4)
    lab.in_effect(8, "recall.fetch_factor")
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    lab.registry.lock(Surface.PARAMETER, "recall.fetch_factor")
    assert len(lab.registry.rollback_since(0)) == 2
    assert lab.value() is None and lab.value("recall.fetch_factor") is None
    # Two locks set in the same millisecond come back by name: compare the set.
    assert {row["target"] for row in lab.registry.locks()} == {LIMIT, "recall.fetch_factor"}


def test_other_targets_are_still_taken_back_by_the_kernel(lab: Lab) -> None:
    kept = lab.in_effect(4)
    free = lab.in_effect(8, "recall.fetch_factor")
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    assert lab.registry.settle(free.id, worse()).state is State.REVERTED
    assert lab.registry.settle(kept.id, worse()).state is State.TRIAL
    assert lab.registry.rollback_since(0, actor=GATE) == []  # only the locked one is left


# ----------------------------------------------------------- coding policy


def test_a_lock_on_a_cell_covers_its_active_policy_and_its_candidate(lab: Lab) -> None:
    lab.policy(ACTIVE)
    lab.policy(CANDIDATE)
    # Whichever slot the person pointed at, the lock is the cell's.
    assert lab.registry.lock(Surface.CODING_POLICY, ACTIVE) is True
    assert lab.registry.lock(Surface.CODING_POLICY, CANDIDATE) is False  # the same lock
    assert lab.registry.lock(Surface.CODING_POLICY, CELL) is False
    assert [row["target"] for row in lab.registry.locks()] == [CELL]
    for target in (ACTIVE, CANDIDATE, CELL):
        assert lab.registry.is_locked(Surface.CODING_POLICY, target)
    assert not lab.registry.is_locked(Surface.CODING_POLICY, "docs|other|claude-cli 2.1#active")
    for target, text in ((ACTIVE, OTHER), (CANDIDATE, OTHER), (CANDIDATE, None)):
        assert lab.policy(target, text).state is State.BLOCKED
    assert lab.policies.read(ACTIVE) == POLICY and lab.policies.read(CANDIDATE) == POLICY


def test_a_cell_with_no_lock_is_not_held_by_another_cells_lock(lab: Lab) -> None:
    other = "docs|claude-opus-5-5|claude-cli 2.1"
    lab.policy(f"{CELL}#active")
    lab.policy(f"{other}#active")
    lab.registry.lock(Surface.CODING_POLICY, f"{CELL}#active")
    assert lab.policy(f"{other}#candidate", OTHER).state is State.TRIAL


def test_policy_changes_on_trial_are_not_settled_or_rolled_back_by_a_learner(lab: Lab) -> None:
    change = lab.policy(ACTIVE)
    assert change.state is State.TRIAL
    lab.registry.lock(Surface.CODING_POLICY, CANDIDATE)  # the other slot of the same cell
    with pytest.raises(TargetLocked):
        lab.registry.rollback(change.id, actor=LEARNER)
    assert lab.policies.read(ACTIVE) == POLICY
    assert lab.registry.rollback(change.id).pop().state is State.REVERTED  # the person's undo


# ---------------------------------------------- what can and cannot be locked


@pytest.mark.parametrize(
    "surface",
    [
        Surface.LESSON,
        Surface.SKILL,
        Surface.CODE,
        Surface.INSTRUCTIONS,
        Surface.PROMPT,
        Surface.TOOL,
        Surface.CONFIG,
        Surface.ROUTINE,
        Surface.AGENT,
    ],
)
def test_nothing_but_parameters_and_coding_policies_can_be_locked(
    lab: Lab, surface: Surface
) -> None:
    with pytest.raises(NotLockable, match="cannot be locked"):
        lab.registry.lock(surface, "lesson:abc")
    assert lab.registry.locks() == [] and not lab.registry.is_locked(surface, "lesson:abc")
    with pytest.raises(NotLockable):
        lab.registry.unlock(surface, "lesson:abc")


def test_a_lock_the_file_holds_for_something_not_lockable_changes_nothing(lab: Lab) -> None:
    lab.registry.store.add_lock("lesson", "lesson:abc")
    lab.registry.store.add_lock("hologram", "x")  # a surface only a newer app knows
    assert lab.registry.locks() == [] and not lab.registry.is_locked(Surface.LESSON, "lesson:abc")


def test_unknown_surfaces_and_targets_are_refused_without_a_trace(lab: Lab) -> None:
    for surface, target in (
        ("hologram", "x"),
        ("parameter", "no.such_parameter"),
        ("parameter", ""),
        ("parameter", "   "),
        ("coding_policy", "nowhere|m|h#active"),
    ):
        with pytest.raises(UnknownTarget):
            lab.registry.lock(surface, target)
    assert lab.registry.locks() == [] and lab.audit == [] and lab.moves == []


def test_only_the_person_can_lock_or_unlock(lab: Lab) -> None:
    for actor in ("tuner", "rsi-selector", GATE, "memory-learner", ""):
        with pytest.raises(SelfChangeError, match="only the person"):
            lab.registry.lock(Surface.PARAMETER, LIMIT, actor)
        with pytest.raises(SelfChangeError, match="only the person"):
            lab.registry.unlock(Surface.PARAMETER, LIMIT, actor)
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    with pytest.raises(SelfChangeError):
        lab.registry.unlock(Surface.PARAMETER, LIMIT, "tuner")
    assert locked(lab)


def test_the_assistants_app_actions_offer_no_lock_and_no_keep_of_a_locked_change(
    lab: Lab,
) -> None:
    """The catalog is what the assistant's ``app_action`` tool offers. It leaves the lock
    routes out, and the keep route that it does offer cannot confirm a locked trial."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from dodaios.app_actions.catalog import build_catalog
    from dodaios.ui.web.self_change_routes import router as changes
    from dodaios.ui.web.self_improvement_routes import router as improvement

    application = FastAPI()
    application.include_router(changes)
    application.include_router(improvement)
    application.state.self_change = lab.registry
    offered = {(e.method, e.path) for e in build_catalog(application.openapi()).values()}
    assert not [p for _, p in offered if "/locks" in p]
    assert ("POST", "/api/self-change/{change_id}/keep") in offered  # reachable: so it is refused
    trial = lab.in_effect(4)
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    web = TestClient(application)
    # The test client is a signed-in window by default; the assistant's app action is not.
    web.cookies.clear()
    for path in (f"/api/self-change/{trial.id}/keep", f"/api/self-change/{trial.id}/rollback"):
        answer = web.post(path)
        assert answer.status_code == 409 and "locked" in answer.json()["detail"]
    assert (
        web.post("/api/self-change/rollback-since", json={"since_ms": 0}).json()["reverted"] == []
    )
    assert lab.registry.store.get(trial.id).state is State.TRIAL and lab.value() == 4
    # The person's own click at the window is the owner.
    window = {"Sec-Fetch-Site": "same-origin"}
    assert web.post(f"/api/self-change/{trial.id}/keep", headers=window).status_code == 200
    assert web.post(f"/api/self-change/{trial.id}/rollback", headers=window).status_code == 200
    assert lab.value() is None and locked(lab)


def test_the_assistants_app_actions_never_offer_lock_or_unlock() -> None:
    """``run-app-action`` reaches the app's routes; the two lock routes are left out of it."""
    from fastapi import FastAPI

    from dodaios.app_actions.catalog import build_catalog
    from dodaios.ui.web.self_improvement_routes import router

    application = FastAPI()
    application.include_router(router)
    offered = {(e.method, e.path) for e in build_catalog(application.openapi()).values()}
    assert ("POST", "/api/self-improvement/locks") not in offered
    assert ("POST", "/api/self-improvement/locks/remove") not in offered
    # The catalog does see this router: its reads are offered.
    assert ("GET", "/api/self-improvement") in offered


# ------------------------------------------------- idempotent, audit, the event


def test_locking_and_unlocking_are_idempotent_audited_and_quiet(lab: Lab) -> None:
    assert lab.registry.lock(Surface.PARAMETER, LIMIT) is True
    assert lab.registry.lock(Surface.PARAMETER, LIMIT) is False
    lock_rows = [e for e in lab.audit if e["action"] == "lock"]
    assert len(lock_rows) == 1
    assert (lock_rows[0]["origin"], lock_rows[0]["approval"]) == ("owner", "owner_click")
    assert lock_rows[0]["args_preview"].startswith(f"parameter:{LIMIT}")
    assert lab.registry.unlock(Surface.PARAMETER, LIMIT) is True
    assert lab.registry.unlock(Surface.PARAMETER, LIMIT) is False
    assert [e["action"] for e in lab.audit] == ["lock", "unlock"]
    assert lab.notices == []  # no notice, no toast, no sound
    # The existing "changed" event, once per real change, so an open page refreshes.
    assert [(m[1]) for m in lab.moves] == ["parameter", "parameter"]


def test_a_lock_records_when_it_was_set(lab: Lab) -> None:
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    (row,) = lab.registry.locks()
    assert row["surface"] == "parameter" and row["target"] == LIMIT and row["set_ms"] > 0


# ----------------------------------------------------------------- persisting


def test_a_lock_survives_closing_and_reopening_the_file(tmp_path: Path) -> None:
    first = Lab(tmp_path)
    first.in_effect(4)
    first.registry.lock(Surface.PARAMETER, LIMIT)
    first.close()
    second = Lab(tmp_path)
    try:
        assert [row["target"] for row in second.registry.locks()] == [LIMIT]
        assert second.propose(2).state is State.BLOCKED
        assert second.value() == 4
    finally:
        second.close()
        params.install(None)


def test_the_lock_is_in_the_data_folder_not_in_the_config(lab: Lab) -> None:
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    conn = sqlite3.connect(lab.root / DB_NAME)
    try:
        assert conn.execute("SELECT surface, target FROM locks").fetchall() == [
            ("parameter", LIMIT)
        ]
    finally:
        conn.close()


RENAMED = Index(
    (
        Param(
            "search.entity_boost",
            1.5,
            1.0,
            3.0,
            domains=("recall",),
            aliases=("recall.entity_boost",),
        ),
    )
)
BEFORE = Index((Param("recall.entity_boost", 1.5, 1.0, 3.0, domains=("recall",)),))


def test_a_lock_follows_a_parameter_that_was_renamed(tmp_path: Path) -> None:
    old = Lab(tmp_path, index=BEFORE)
    old.registry.lock(Surface.PARAMETER, "recall.entity_boost")
    old.close()
    new = Lab(tmp_path, index=RENAMED)
    try:
        assert new.registry.is_locked(Surface.PARAMETER, "search.entity_boost")
        assert new.registry.is_locked(Surface.PARAMETER, "recall.entity_boost")  # either name
        assert [row["target"] for row in new.registry.locks()] == ["search.entity_boost"]
        text = params.text_for(RENAMED.by_name("search.entity_boost"), 2.0)
        blocked = new.registry.propose(
            Draft(Surface.PARAMETER, "search.entity_boost", text, author="tuner")
        )
        assert blocked.state is State.BLOCKED
        assert new.registry.lock(Surface.PARAMETER, "search.entity_boost") is False
        assert new.registry.unlock(Surface.PARAMETER, "search.entity_boost") is True
        assert not new.registry.is_locked(Surface.PARAMETER, "recall.entity_boost")
    finally:
        new.close()


def test_a_lock_on_a_parameter_that_no_longer_exists_rests_and_works_again_when_it_returns(
    tmp_path: Path,
) -> None:
    gone = "recall.removed_in_this_version"
    first = Lab(tmp_path)
    first.registry.store.add_lock("parameter", gone)  # set by a version that had it
    try:
        assert first.registry.locks()[0]["target"] == gone  # listed, so it can be lifted
        assert first.registry.knows_target(Surface.PARAMETER, gone) is False
        assert first.propose(3).state is State.PROPOSED  # other parameters are not touched
    finally:
        first.close()
    back = Index((Param(gone, 3, 1, 9, domains=("recall",)),))
    again = Lab(tmp_path, index=back)
    try:
        assert again.registry.knows_target(Surface.PARAMETER, gone)
        text = params.text_for(back.by_name(gone), 4)
        change = again.registry.propose(Draft(Surface.PARAMETER, gone, text, author="tuner"))
        assert change.state is State.BLOCKED
    finally:
        again.close()


def test_a_missing_parameter_can_be_unlocked(lab: Lab) -> None:
    lab.registry.store.add_lock("parameter", "recall.gone")
    assert lab.registry.unlock(Surface.PARAMETER, "recall.gone") is True
    assert lab.registry.locks() == []


# ----------------------------------------------------------- a damaged record


def _unreadable(lab: Lab) -> None:
    lab.registry.locks()  # the file exists
    lab.registry.close()  # opened again on the next use, as after a restart
    lab.sql("DROP TABLE locks", "CREATE TABLE locks (garbage TEXT)")


def test_a_damaged_record_does_not_stop_the_start_and_freezes_what_could_be_locked(
    lab: Lab,
) -> None:
    trial = lab.in_effect(4)
    candidate = lab.propose(8, "recall.fetch_factor")
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    _unreadable(lab)
    assert lab.registry.list()  # the registry still opens and reads its changes
    assert lab.registry.is_locked(Surface.PARAMETER, LIMIT)
    assert lab.registry.is_locked(Surface.PARAMETER, "recall.fetch_factor")  # fail safe, not silent
    assert lab.registry.is_locked(Surface.CODING_POLICY, ACTIVE)
    assert not lab.registry.is_locked(Surface.LESSON, "lesson:x")  # not lockable: unaffected
    assert lab.registry.lock_snapshot().readable is False
    blocked = lab.propose(2, "recall.fetch_factor")
    assert (blocked.state, blocked.note) == (State.BLOCKED, UNREADABLE_REASON)
    with pytest.raises(TargetLocked, match="cannot be read"):
        lab.registry.admit(candidate.id, better(), live="fp_now")
    assert lab.registry.settle(trial.id, worse()).state is State.TRIAL
    with pytest.raises(TargetLocked):
        lab.registry.rollback(trial.id, actor=GATE)
    assert lab.value() == 4
    assert lab.registry.rollback(trial.id).pop().state is State.REVERTED  # the person still can


def test_an_unreadable_record_is_logged_once_not_at_every_look(
    lab: Lab, caplog: pytest.LogCaptureFixture
) -> None:
    _unreadable(lab)
    with caplog.at_level("WARNING", logger="dodaios.self_change.store"):
        for _ in range(5):
            lab.registry.is_locked(Surface.PARAMETER, LIMIT)
            lab.registry.lock_snapshot()
    assert caplog.text.count("lock record cannot be read") == 1


def test_a_missing_lock_table_is_made_again_when_it_is_found_missing(lab: Lab) -> None:
    lab.registry.locks()  # the file is open and has its table
    lab.sql("DROP TABLE locks")  # it was never made, or lost: the connection is not new
    assert lab.registry.lock(Surface.PARAMETER, LIMIT) is True
    assert lab.registry.is_locked(Surface.PARAMETER, LIMIT)
    assert lab.registry.lock_snapshot().readable is True


def test_a_damaged_record_is_logged(lab: Lab, caplog: pytest.LogCaptureFixture) -> None:
    _unreadable(lab)
    with caplog.at_level("WARNING", logger="dodaios.self_change.store"):
        lab.registry.is_locked(Surface.PARAMETER, LIMIT)
    assert "lock record cannot be read" in caplog.text


def test_while_the_record_cannot_be_read_nothing_is_locked_or_unlocked_and_no_lock_ends(
    lab: Lab,
) -> None:
    """The person's older locks are never dropped by acting on a record that cannot be read."""
    first, second, third = LIMIT, "recall.fetch_factor", "recall.recency_days"
    for name in (first, second):
        lab.registry.lock(Surface.PARAMETER, name)
    lab.sql("INSERT INTO locks VALUES ('parameter', '', 5)")  # a row that names no target
    assert lab.registry.lock_snapshot().readable is False
    for act, name in (
        (lab.registry.lock, third),
        (lab.registry.unlock, second),
        (lab.registry.unlock, first),
    ):
        with pytest.raises(SelfChangeError, match="cannot be read"):
            act(Surface.PARAMETER, name)
    # Fail safe meanwhile: everything lockable counts as locked, so no learner gets through.
    assert lab.registry.is_locked(Surface.PARAMETER, third)
    assert lab.propose(2, first).state is State.BLOCKED
    assert lab.propose(60, third).state is State.BLOCKED
    names = [
        n
        for (n,) in sqlite3.connect(lab.root / DB_NAME).execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'locks%'"
        )
    ]
    assert names == ["locks"]  # nothing was set aside, nothing started afresh
    lab.sql("DELETE FROM locks WHERE target = ''")  # the record is whole again
    assert {row["target"] for row in lab.registry.locks()} == {first, second}
    assert not lab.registry.is_locked(Surface.PARAMETER, third)


def test_a_row_that_names_no_target_makes_the_whole_record_unreadable(lab: Lab) -> None:
    """Nobody can tell what such a row locked: nothing is skipped, everything counts as locked."""
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    lab.sql("INSERT INTO locks VALUES ('parameter', '', 5)")
    assert lab.registry.lock_snapshot().readable is False
    assert lab.registry.is_locked(Surface.PARAMETER, "recall.fetch_factor")
    assert lab.registry.locks() == []


def test_a_row_with_a_target_and_a_bad_time_still_locks_it(lab: Lab) -> None:
    """Damage that leaves the target readable never opens it: the time reads as 0."""
    lab.registry.locks()  # the file exists
    lab.sql("INSERT INTO locks VALUES ('parameter', 'recall.fetch_factor', 'x')")
    assert lab.registry.is_locked(Surface.PARAMETER, "recall.fetch_factor")
    assert lab.propose(8, "recall.fetch_factor").state is State.BLOCKED
    (row,) = lab.registry.locks()
    assert (row["target"], row["set_ms"]) == ("recall.fetch_factor", 0)


def test_a_file_from_before_locks_has_none(tmp_path: Path) -> None:
    first = Lab(tmp_path)
    first.registry.locks()  # the file exists
    first.close()
    conn = sqlite3.connect(tmp_path / DB_NAME)
    conn.execute("DROP TABLE locks")
    conn.commit()
    conn.close()
    second = Lab(tmp_path)
    try:
        assert second.registry.locks() == [] and second.registry.lock_snapshot().readable
    finally:
        second.close()


# ------------------------------------------------------- the review's findings


def test_a_lock_on_a_cell_holds_the_cells_of_the_next_cli_versions(lab: Lab) -> None:
    older = "backend|claude-opus-5-5|claude-cli 2.1"
    newer = "backend|claude-opus-5-5|claude-cli 2.2"
    lab.policy(f"{older}#active")
    lab.registry.lock(Surface.CODING_POLICY, older)
    for slot in ("candidate", "active"):
        assert lab.policy(f"{newer}#{slot}", OTHER).state is State.BLOCKED
    assert lab.registry.is_locked(Surface.CODING_POLICY, f"{newer}#candidate")
    assert lab.policies.read(f"{newer}#active") is None
    snapshot = lab.registry.lock_snapshot()
    assert not snapshot.set_by_person(Surface.CODING_POLICY, newer)  # the page lists one lock
    # An earlier line, another model, another runner are not held.
    for free in (
        "backend|claude-opus-5-5|claude-cli 2.0",
        "backend|other-model|claude-cli 2.2",
        "docs|claude-opus-5-5|claude-cli 2.2",
    ):
        assert not lab.registry.is_locked(Surface.CODING_POLICY, f"{free}#active")


def test_nobody_but_the_person_keeps_a_trial_on_a_locked_target(lab: Lab) -> None:
    trial = lab.in_effect(4)
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    for actor in ("assistant", "tuner", GATE):
        with pytest.raises(TargetLocked):
            lab.registry.promote(trial.id, actor)
    assert lab.registry.store.get(trial.id).state is State.TRIAL and lab.value() == 4
    assert lab.registry.promote(trial.id).state is State.LIVE  # the person's own Keep
    assert lab.value() == 4 and locked(lab)


def test_a_mirrored_change_cannot_move_a_locked_one_or_come_without_a_ref(lab: Lab) -> None:
    text = params.text_for(params.INDEX.by_name(LIMIT), 4)
    change = lab.registry.propose(
        Draft(Surface.PARAMETER, LIMIT, text, author="tuner", ref="mirror:1")
    )
    trial = lab.registry.admit(change.id, better(), live=better().baseline)
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    with pytest.raises(TargetLocked):
        lab.registry.note_external(
            surface=Surface.PARAMETER, ref="mirror:1", title="x", state=State.REVERTED, author="t"
        )
    with pytest.raises(SelfChangeError, match="needs a ref"):
        lab.registry.note_external(
            surface=Surface.PARAMETER, ref="", title="x", state=State.REVERTED, author="tuner"
        )
    assert lab.registry.store.get(trial.id).state is State.TRIAL and lab.value() == 4


class _BusyFile:
    """A connection whose lock table another connection holds for a moment."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def execute(self, sql: str, *args: Any) -> Any:
        if sql.startswith("SELECT") and "FROM locks" in sql:
            raise sqlite3.OperationalError("database table is locked")
        return self._conn.execute(sql, *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def test_a_busy_lock_file_is_not_a_damaged_one_and_nothing_is_set_aside(lab: Lab) -> None:
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    store = lab.registry.store
    real = store._db()
    store._conn = _BusyFile(real)  # type: ignore[assignment]
    try:
        assert lab.registry.is_locked(Surface.PARAMETER, "recall.fetch_factor")  # fail safe
        for act in (lab.registry.unlock, lab.registry.lock):
            with pytest.raises(SelfChangeError, match="busy"):
                act(Surface.PARAMETER, LIMIT)
    finally:
        store._conn = real
    names = [n for (n,) in real.execute("SELECT name FROM sqlite_master WHERE name LIKE 'locks%'")]
    assert names == ["locks"]
    assert [row["target"] for row in lab.registry.locks()] == [LIMIT]  # the lock is still there


def test_a_refused_proposal_keeps_no_handler_of_its_own(lab: Lab) -> None:
    lab.registry.lock(Surface.PARAMETER, LIMIT)
    own = SimpleNamespace(read=lambda target: None, write=lambda target, text: None)
    text = params.text_for(params.INDEX.by_name(LIMIT), 3)
    blocked = lab.registry.propose(
        Draft(Surface.PARAMETER, LIMIT, text, author="tuner"), handler=own
    )
    assert blocked.state is State.BLOCKED
    assert lab.registry._overrides == {}


def test_a_locked_cell_keeps_the_policy_it_took_over_from_an_earlier_one(tmp_path: Path) -> None:
    from dodaios.rsi.bind import active_policy

    older, newer = CELL, CELL.replace("2.1", "2.2")
    lab = Lab(tmp_path)
    try:
        lab.policy(f"{older}#active", POLICY)
        lab.policy(f"{newer}#candidate", OTHER)
        assert lab.registry.lock(Surface.CODING_POLICY, newer)
        before = active_policy(lab.policies, newer)
        moved = lab.policy(f"{older}#active", OTHER)  # the trainer: this cell is not locked
        assert moved.state is State.TRIAL
        assert active_policy(lab.policies, newer) == before
        lab.registry.rollback(moved.id)
        assert active_policy(lab.policies, newer) == before
    finally:
        lab.close()
