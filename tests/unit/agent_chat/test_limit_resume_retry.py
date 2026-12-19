"""Devin queue auto-retry: outcome classes, persisted state, the 30 s loop."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import limit_resume, limit_resume_retry as rty
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.limit_resume import LimitResumeScheduler
from dodaios.agent_chat.service import AgentChatService, SessionBusy
from dodaios.agent_chat.store import AgentChatStore
from dodaios.brain import seat_health as sh

SESSION = "sess-devin-retry"
QUOTA_ERROR = (
    "Your weekly usage quota has been exhausted. Purchase on-demand usage "
    "or turn on auto-reload."
)


# ------------------------------------------------------------------ D1: classes


def test_classify_accepts_only_a_done_turn() -> None:
    assert rty.classify_outcome("done") == rty.OUTCOME_ACCEPTED
    assert rty.classify_outcome("done", "ignored") == rty.OUTCOME_ACCEPTED


def test_classify_quota_from_the_recorded_devin_refusal() -> None:
    assert rty.classify_outcome("error", QUOTA_ERROR) == rty.OUTCOME_QUOTA
    assert rty.classify_outcome("error", "usage limit reached") == rty.OUTCOME_QUOTA


def test_classify_queued_from_devins_own_queue_words() -> None:
    assert rty.classify_outcome("error", "Your request is queued.") == rty.OUTCOME_QUEUED
    assert rty.classify_outcome("error", "waiting in the queue for capacity") == (
        rty.OUTCOME_QUEUED
    )


def test_classify_other_stops_the_loop_with_a_reason() -> None:
    assert rty.classify_outcome("error", "Please sign in again") == rty.OUTCOME_OTHER
    assert rty.classify_outcome("error", "devin CLI is not installed") == rty.OUTCOME_OTHER
    assert rty.classify_outcome("cancelled", "") == rty.OUTCOME_OTHER
    assert rty.classify_outcome("error", "") == rty.OUTCOME_OTHER
    assert rty.other_reason("Please sign in again") == "signed_out"
    assert rty.other_reason("something odd") == "failed"


def test_retry_state_round_trip_and_normalization() -> None:
    state = rty.new_retry_state()
    state.update({"tries": 3, "carried": ["a", "b"], "credit_warning": True})
    row = {"retry_state": state}
    out = rty.retry_state(row)
    assert out["tries"] == 3 and out["carried"] == ["a", "b"]
    assert out["credit_warning"] is True and out["in_doubt"] is False
    # A damaged blob degrades to defaults, never raises.
    assert rty.retry_state({"retry_state": "junk"})["tries"] == 0
    assert rty.retry_state(None)["carried"] == []


def test_context_changed_guards_seat_model_account_and_folder() -> None:
    from types import SimpleNamespace

    row = {"provider": "devin", "model": "swe-2", "seat": "acct-1", "runner": ""}
    session = SimpleNamespace(
        provider="devin", model="swe-2", account_id="acct-1", runtime="", cwd="/p"
    )
    assert rty.context_changed(row, session, recorded_cwd="/p") is False
    assert (
        rty.context_changed(row, session, recorded_cwd="/other") is True
    )
    moved = SimpleNamespace(
        provider="devin", model="swe-3", account_id="acct-1", runtime="", cwd="/p"
    )
    assert rty.context_changed(row, moved, recorded_cwd="/p") is True
    # Empty recorded values never block (rows from before the check).
    assert rty.context_changed({"provider": ""}, moved) is False


def test_is_devin_runner_covers_cli_and_cloud() -> None:
    assert rty.is_devin_runner("devin-cli", "devin")
    assert rty.is_devin_runner("", "devin-cloud")
    assert not rty.is_devin_runner("claude-cli", "claude-api")


# ------------------------------------------------------- D2: store round-trip


def test_retry_state_persists_on_the_pending_record(tmp_path: Path) -> None:
    store = AgentChatStore(str(tmp_path / "chat.db"))
    store.create_session(
        provider="devin", model="swe-2", effort="", cwd=".", session_id=SESSION
    )
    record = {
        "id": "r1",
        "session_id": SESSION,
        "turn_id": "t1",
        "provider": "devin",
        "runner": "devin-cli",
        "seat": "",
        "model": "swe-2",
        "resets_at": None,
        "decision": rty.DECISION_RETRY,
        "status": "waiting",
        "question_id": "q1",
        "options": [],
        "retry_state": {**rty.new_retry_state(), "tries": 2, "carried": ["hi"]},
    }
    store.save_pending_resume(record)
    row = store.waiting_pending_resume(SESSION)
    assert row is not None and rty.is_retry(row)
    assert row["retry_state"]["tries"] == 2
    assert row["retry_state"]["carried"] == ["hi"]
    store.update_pending_resume("r1", retry_state={"tries": 4})
    # update merges? No: it replaces the blob — callers pass the full state.
    row = store.pending_resume("r1")
    assert row is not None and row["retry_state"]["tries"] == 4


# ------------------------------------------------- D3/D4: arm and the loop


@pytest.fixture
async def devin_chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(limit_resume, "_TICK_S", 0.02)
    monkeypatch.setattr(limit_resume, "_POLL_S", 0.01)
    monkeypatch.setattr(rty, "RETRY_INTERVAL_S", 0.05)
    monkeypatch.setattr(limit_resume, "enabled", lambda: True)
    health = sh.SeatHealth()
    monkeypatch.setattr(sh, "get_seat_health", lambda: health)
    monkeypatch.setattr(limit_resume, "_alternatives", lambda *a, **k: [])
    monkeypatch.setattr(
        limit_resume.picker,
        "build_picker",
        lambda *a, **k: {
            "version": 1,
            "spent_provider": "",
            "runner": "",
            "model": "",
            "other_account": None,
            "providers": [],
        },
    )
    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "Testo")
    svc.store.create_session(
        provider="devin",
        model="swe-2",
        effort="",
        cwd=str(tmp_path),
        session_id=SESSION,
        surface="agent",
    )
    scheduler = limit_resume._scheduler_for(svc)  # noqa: SLF001
    try:
        yield svc, scheduler
    finally:
        for task in list(scheduler._tasks):  # noqa: SLF001
            task.cancel()
        await asyncio.gather(*scheduler._tasks, return_exceptions=True)  # noqa: SLF001


async def _fail_turn(svc: AgentChatService, turn_id: str, error: str) -> None:
    await svc._emit(SESSION, make_event("turn_started", {"turn_id": turn_id}))  # noqa: SLF001
    await svc._emit(  # noqa: SLF001
        SESSION,
        make_event(
            "turn_finished", {"turn_id": turn_id, "status": "error", "error": error}
        ),
    )


async def _wait_row(svc: AgentChatService):
    for _ in range(100):
        row = svc.store.waiting_pending_resume(SESSION)
        if row is not None and any(
            e.get("kind") == "question_required"
            for e in svc.store.list_events(SESSION)
        ):
            return row
        await asyncio.sleep(0.01)
    raise AssertionError("no pending resume armed")


async def _wait_try(svc: AgentChatService, resume_id: str, turn_id: str) -> None:
    """Wait until the scheduler's try is recorded in flight."""
    for _ in range(200):
        state = rty.retry_state(svc.store.pending_resume(resume_id))
        if state.get("in_flight_turn") == turn_id or state.get("tries", 0) >= 1:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("no retry try was sent")


async def test_a_devin_quota_arms_the_retry_not_the_wait(devin_chat) -> None:
    svc, _scheduler = devin_chat
    await _fail_turn(svc, "t1", QUOTA_ERROR)
    row = await _wait_row(svc)
    assert rty.is_retry(row)
    state = rty.retry_state(row)
    assert state["credit_warning"] is True  # the refusal names on-demand credit
    card = [
        e for e in svc.store.list_events(SESSION) if e.get("kind") == "question_required"
    ]
    assert card, "the limit card still shows"
    spec = card[-1]["payload"]["questions"][0]
    # Retry is the recommended first option; wait and no stay as overrides.
    assert spec["recommended"] == 0
    decisions = [
        o["decision"] for o in (svc.store.pending_resume(row["id"]) or {}).get("options", [])
    ]
    assert decisions[0] == rty.DECISION_RETRY
    assert limit_resume.DECISION_WAIT in decisions
    assert limit_resume.DECISION_NEVER in decisions


async def test_a_non_devin_quota_keeps_the_reset_wait(devin_chat) -> None:
    svc, _scheduler = devin_chat
    svc.store.update_session(SESSION, provider="claude-api")
    await _fail_turn(svc, "t1", "Usage limit reached on claude-opus-5-5.")
    row = await _wait_row(svc)
    assert row["decision"] == limit_resume.DECISION_WAIT


async def test_refused_tries_are_absorbed_and_the_loop_resends(
    devin_chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, scheduler = devin_chat
    await _fail_turn(svc, "t1", QUOTA_ERROR)
    row = await _wait_row(svc)
    assert rty.is_retry(row)

    sent: list[str] = []

    async def send(session_id: str, text: str, **kwargs: Any) -> str:
        if svc.is_running(session_id):
            raise SessionBusy(session_id)
        sent.append(text)
        return f"try-{len(sent)}"

    svc.send = send  # type: ignore[method-assign]
    # The first try goes out on the next tick.
    for _ in range(200):
        if sent:
            break
        await asyncio.sleep(0.01)
    assert len(sent) == 1 and "Continue the original user task" in sent[0]
    # Devin refuses it for quota: absorbed — no new card, no new resume row.
    await _fail_turn(svc, "try-1", QUOTA_ERROR)
    for _ in range(100):
        state = rty.retry_state(svc.store.pending_resume(row["id"]))
        if state["tries"] == 1 and state["next_try_ms"]:
            break
        await asyncio.sleep(0.01)
    assert svc.store.waiting_pending_resume(SESSION) is not None
    assert len(
        [e for e in svc.store.list_events(SESSION) if e.get("kind") == "question_required"]
    ) == 1
    # The next try follows on the 30 s cadence (compressed by the fixture).
    for _ in range(300):
        if len(sent) >= 2:
            break
        await asyncio.sleep(0.01)
    assert len(sent) >= 2


async def test_an_accepted_try_fires_the_resume(devin_chat) -> None:
    svc, _scheduler = devin_chat
    await _fail_turn(svc, "t1", QUOTA_ERROR)
    row = await _wait_row(svc)

    async def send(session_id: str, text: str, **kwargs: Any) -> str:
        return "try-1"

    svc.send = send  # type: ignore[method-assign]
    await _wait_try(svc, row["id"], "try-1")
    await svc._emit(  # noqa: SLF001
        SESSION,
        make_event("turn_finished", {"turn_id": "try-1", "status": "done"}),
    )
    for _ in range(100):
        fresh = svc.store.pending_resume(row["id"])
        if fresh is not None and fresh["status"] == limit_resume.STATUS_FIRED:
            break
        await asyncio.sleep(0.01)
    fresh = svc.store.pending_resume(row["id"])
    assert fresh is not None and fresh["status"] == limit_resume.STATUS_FIRED


async def test_an_other_failure_stops_the_retry_with_a_reason(
    devin_chat,
) -> None:
    svc, _scheduler = devin_chat

    async def send(session_id: str, text: str, **kwargs: Any) -> str:
        return "try-1"

    # Installed before the refusal arms the retry: the first try can fire as soon as the row exists.
    svc.send = send  # type: ignore[method-assign]
    await _fail_turn(svc, "t1", QUOTA_ERROR)
    row = await _wait_row(svc)
    await _wait_try(svc, row["id"], "try-1")
    await _fail_turn(svc, "try-1", "Please sign in again to continue")
    for _ in range(100):
        fresh = svc.store.pending_resume(row["id"])
        if fresh is not None and fresh["status"] == limit_resume.STATUS_STOPPED:
            break
        await asyncio.sleep(0.01)
    fresh = svc.store.pending_resume(row["id"])
    assert fresh is not None
    assert fresh["status"] == limit_resume.STATUS_STOPPED
    assert fresh["retry_state"]["stop_reason"] == "other"
    assert fresh["retry_state"]["stop_detail"] == "signed_out"
