"""Unit tests for STOP tickets and generation fencing (ADR-0058)."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.control import (
    KillSwitch,
    StaleStopTicketError,
    StopGenerationFence,
    get_stop_fence,
    reset_stop_fence,
    should_discard_late_output,
)
from dodaios.ui.web.agent_chat_routes import router


def test_ticket_valid_until_stop_advances_generation() -> None:
    fence = StopGenerationFence()
    ticket = fence.issue_ticket(scope="chat_turn", owner_id="sess-1")

    assert ticket.generation == 0
    assert ticket.is_valid()
    ticket.assert_valid()
    assert not fence.should_discard_late_output(ticket)
    assert not should_discard_late_output(ticket)

    receipt = fence.trigger_stop(reason="user_emergency_stop")
    assert receipt.generation == 1
    assert receipt.reason == "user_emergency_stop"
    assert fence.generation == 1
    assert fence.last_reason == "user_emergency_stop"
    assert fence.last_stopped_at is not None

    assert not ticket.is_valid()
    assert fence.should_discard_late_output(ticket)
    assert should_discard_late_output(ticket)
    with pytest.raises(StaleStopTicketError) as exc_info:
        ticket.assert_valid()
    assert exc_info.value.current_generation == 1
    assert exc_info.value.reason == "user_emergency_stop"

    fresh = fence.issue_ticket(scope="chat_turn", owner_id="sess-1")
    assert fresh.generation == 1
    assert fresh.is_valid()
    fresh.assert_valid()


def test_late_outputs_across_async_scopes_discarded_after_stop() -> None:
    fence = StopGenerationFence()
    parked = fence.issue_ticket("parked_chat_result", "sess-a")
    scheduled = fence.issue_ticket("scheduled_task_tick", "cron-daily")
    approval = fence.issue_ticket("armed_approval", "appr-9")
    mission = fence.issue_ticket("mission_callback", "mission-42")

    fence.trigger_stop("emergency_stop")

    for stale in (parked, scheduled, approval, mission):
        assert should_discard_late_output(stale)
        assert not stale.is_valid()


def test_trigger_stop_cancels_callbacks_and_reports_verified_vs_unverified_pids() -> None:
    alive_pids = {4001, 4002}
    cancelled_reasons: list[tuple[str, str]] = []

    fence = StopGenerationFence(pid_alive_fn=lambda pid: pid in alive_pids)

    def kill_4001(reason: str) -> None:
        cancelled_reasons.append(("worker-1", reason))
        alive_pids.discard(4001)

    def stuck_4002(reason: str) -> None:
        cancelled_reasons.append(("worker-2", reason))
        # Intentionally leaves 4002 alive to verify honest reporting.

    def broken_cb(_reason: str) -> None:
        raise RuntimeError("callback boom")

    fence.register_scope("worker-1", callback=kill_4001, pid=4001)
    fence.register_scope("worker-2", callback=stuck_4002, pid=4002)
    fence.register_scope("broken-scope", callback=broken_cb)
    fence.register_pid_verifier(lambda: [9999])

    receipt = fence.trigger_stop("panic_button")
    assert receipt.generation == 1
    assert receipt.stopped_count == 1
    assert set(receipt.unverified_pids) == {4002, 9999}
    assert receipt.failed_callbacks == ("broken-scope",)
    assert not receipt.all_verified
    assert ("worker-1", "panic_button") in cancelled_reasons
    assert ("worker-2", "panic_button") in cancelled_reasons

    # Once PID 4002 finally exits, a second STOP verifies it stopped.
    alive_pids.discard(4002)
    receipt2 = fence.trigger_stop("cleanup_stop")
    assert receipt2.generation == 2
    assert 4002 not in receipt2.unverified_pids
    assert 9999 in receipt2.unverified_pids
    assert receipt2.stopped_count == 1
    assert receipt2.to_dict()["generation"] == 2


def test_concurrent_ticket_issuance_and_stop_is_thread_safe() -> None:
    fence = StopGenerationFence()
    errors: list[BaseException] = []
    issued: list[int] = []
    lock = threading.Lock()

    def issuer() -> None:
        try:
            for _ in range(50):
                t = fence.issue_ticket("concurrent")
                with lock:
                    issued.append(t.generation)
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    def stopper() -> None:
        try:
            for idx in range(25):
                fence.trigger_stop(f"stop-{idx}")
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=issuer), threading.Thread(target=stopper)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=5.0)

    assert not errors
    assert fence.generation == 25
    assert all(0 <= g <= 25 for g in issued)


def test_kill_switch_trip_advances_stop_fence() -> None:
    fence = StopGenerationFence()
    ks = KillSwitch(stop_fence=fence)
    ticket = ks.issue_stop_ticket("brain_stream", owner_id="turn-1")

    assert ticket.is_valid()
    asyncio.run(ks.trip(reason="budget_exceeded"))

    assert not ticket.is_valid()
    assert fence.generation == 1
    assert ks.last_receipt is not None
    assert ks.last_receipt.reason == "budget_exceeded"


def test_emergency_stop_route_advances_global_stop_fence(tmp_path: Path) -> None:
    fence = reset_stop_fence()
    ticket = get_stop_fence().issue_ticket("parked_reply", owner_id="sess-99")
    assert ticket.is_valid()

    svc = AgentChatService(
        AgentChatStore(tmp_path / "stop_fence.sqlite"), default_cwd=lambda: str(tmp_path)
    )
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = svc

    with TestClient(app) as client:
        res = client.post("/api/agent-chat/stop-all", headers={"x-jarvis-stop-via": "topbar"})

    assert res.status_code == 200
    assert res.json() == {"stopped": 0}
    assert res.headers.get("X-Stop-Generation") == "1"
    assert fence.generation == 1
    assert should_discard_late_output(ticket)
