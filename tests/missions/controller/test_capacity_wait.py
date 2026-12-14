"""Tests for WAITING_CAPACITY checkpoint persistence, auto-resume, and API route."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.missions.controller.capacity_wait import (
    CAPACITY_CHECKPOINT_FILENAME,
    can_auto_resume,
    clear_capacity_checkpoint,
    load_capacity_checkpoint,
    park_mission_for_capacity,
    resume_mission_from_capacity_wait,
)
from dodaios.missions.state_machine import MissionState
from dodaios.ui.web.missions_routes import router as missions_router


def test_park_and_reload_capacity_checkpoint(tmp_path: Path) -> None:
    cp = park_mission_for_capacity(
        tmp_path,
        mission_id="m-cap-1",
        reason="provider_quota",
        provider="codex",
        completed_task_ids=["t1"],
        pending_task_ids=["t1", "t2", "t3"],
        cooldown_s=600.0,
        now=1_000.0,
        detail="Subscription quota window exhausted",
    )
    assert (tmp_path / CAPACITY_CHECKPOINT_FILENAME).is_file()
    assert cp.completed_task_ids == ("t1",)
    # Completed task is stripped from pending automatically
    assert cp.pending_task_ids == ("t2", "t3")
    assert cp.paid_override_approved is False
    assert cp.resume_after == 1_600.0

    loaded = load_capacity_checkpoint(tmp_path)
    assert loaded == cp
    assert can_auto_resume(loaded, now=1_599.0) is False
    assert can_auto_resume(loaded, now=1_600.0) is True

    clear_capacity_checkpoint(tmp_path)
    assert load_capacity_checkpoint(tmp_path) is None


def test_resume_blocks_during_cooldown_unless_paid_approved_or_expired(tmp_path: Path) -> None:
    park_mission_for_capacity(
        tmp_path,
        mission_id="m-cap-2",
        reason="provider_quota",
        provider="claude",
        completed_task_ids=["t1"],
        pending_task_ids=["t2"],
        cooldown_s=300.0,
        now=2_000.0,
    )

    # During cooldown without paid approval: stays parked, never enables paid override
    early = resume_mission_from_capacity_wait(
        "m-cap-2",
        mission_dir=tmp_path,
        approve_paid_api=False,
        now=2_100.0,
    )
    assert early.resumed is False
    assert early.reason == "cooldown_active"
    assert early.paid_override_approved is False

    # After cooldown elapses: resumes on subscription with paid_override_approved still False
    after = resume_mission_from_capacity_wait(
        "m-cap-2",
        mission_dir=tmp_path,
        approve_paid_api=False,
        now=2_400.0,
    )
    assert after.resumed is True
    assert after.reason == "subscription_resumed"
    assert after.paid_override_approved is False
    assert after.pending_task_ids == ("t2",)


def test_resume_with_explicit_paid_override_persists_approval(tmp_path: Path) -> None:
    park_mission_for_capacity(
        tmp_path,
        mission_id="m-cap-3",
        reason="provider_quota",
        provider="claude",
        completed_task_ids=["t1"],
        pending_task_ids=["t2"],
        cooldown_s=900.0,
        now=3_000.0,
    )

    res = resume_mission_from_capacity_wait(
        "m-cap-3",
        mission_dir=tmp_path,
        approve_paid_api=True,
        now=3_010.0,
    )
    assert res.resumed is True
    assert res.paid_override_approved is True
    assert res.reason == "paid_override_approved"

    reloaded = load_capacity_checkpoint(tmp_path)
    assert reloaded is not None
    assert reloaded.paid_override_approved is True
    assert can_auto_resume(reloaded, now=3_010.0) is True


def test_resume_missing_and_corrupt_checkpoint_handled_cleanly(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    missing = resume_mission_from_capacity_wait("m-none", mission_dir=tmp_path)
    assert missing.resumed is False
    assert missing.reason == "checkpoint_missing"

    (tmp_path / CAPACITY_CHECKPOINT_FILENAME).write_text("{bad", encoding="utf-8")
    with caplog.at_level("WARNING"):
        assert load_capacity_checkpoint(tmp_path) is None
    assert "unreadable checkpoint" in caplog.text


def test_resume_capacity_api_routes(tmp_path: Path) -> None:
    mission_id = "019f0000-0002-7000-8000-000000000002"
    mission_dir = tmp_path / f"mission_{mission_id[:13]}"
    park_mission_for_capacity(
        mission_dir,
        mission_id=mission_id,
        reason="provider_quota",
        provider="codex",
        completed_task_ids=["t1"],
        pending_task_ids=["t2"],
        cooldown_s=3_600.0,
    )

    transitions: list[tuple[str, MissionState, str]] = []

    class _FakeManager:
        def __init__(self) -> None:
            self.state = MissionState.WAITING_CAPACITY

        async def mission(self, mid: str):
            if mid == mission_id:
                return SimpleNamespace(state=self.state)
            return None

        async def transition_state(
            self, mid: str, to_state: MissionState, *, reason: str, source_actor: str
        ):
            transitions.append((mid, to_state, reason))
            self.state = to_state
            return SimpleNamespace(seq=1)

    mgr = _FakeManager()
    app = FastAPI()
    app.include_router(missions_router)
    app.state.mission_manager = mgr
    app.state.outputs_root = tmp_path

    client = TestClient(app)

    # Read-only checkpoint inspection
    get_resp = client.get(f"/api/missions/{mission_id}/capacity-checkpoint")
    assert get_resp.status_code == 200
    assert get_resp.json()["checkpoint"]["provider"] == "codex"

    # Cooldown active without paid approval or force -> stays parked
    no_paid = client.post(
        f"/api/missions/{mission_id}/resume-capacity",
        json={"approve_paid_api": False},
    )
    assert no_paid.status_code == 200
    assert no_paid.json()["ok"] is False
    assert no_paid.json()["reason"] == "cooldown_active"
    assert mgr.state == MissionState.WAITING_CAPACITY

    # Explicit paid approval resumes and transitions state
    paid = client.post(
        f"/api/missions/{mission_id}/resume-capacity",
        json={"approve_paid_api": True},
    )
    assert paid.status_code == 200
    data = paid.json()
    assert data["ok"] is True
    assert data["resumed"] is True
    assert data["paid_override_approved"] is True
    assert data["state"] == "RUNNING"
    assert transitions == [(mission_id, MissionState.RUNNING, "paid_override_approved")]

    # Second call now rejects with 409 because mission is RUNNING, not WAITING_CAPACITY
    conflict = client.post(
        f"/api/missions/{mission_id}/resume-capacity",
        json={"approve_paid_api": False},
    )
    assert conflict.status_code == 409
