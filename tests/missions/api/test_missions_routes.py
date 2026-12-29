"""REST route tests for the Phase-6 Mission API.

Pattern: FastAPI ``TestClient`` + a fresh ``MissionManager`` per test
(via the ``tmp_path`` fixture). Covers:
- 503 when ``app.state.mission_manager`` is not set.
- Listing empty / with entries / with a state filter.
- Detail with events + verdicts.
- Dispatch without a Controller (mission lands in PENDING, ``started=false``).
- Dispatch with a stub Controller (BackgroundTask gets scheduled).
- Cancel happy + 404 + 409 (terminal state).
- Kill 503 without a Controller.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.missions.events import (
    CriticVerdictReady,
    EventEnvelope,
    MissionApproved,
    WorkerKilled,
    WorkerSpawned,
    now_ms,
)
from dodaios.missions.manager import MissionManager
from dodaios.missions.state_machine import MissionState
from dodaios.ui.web.missions_routes import router as missions_router

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def manager(tmp_path: Path):
    """Frischer MissionManager mit eigenem tmp-DB-Path."""
    mgr = MissionManager(tmp_path / "missions.db")
    await mgr.start()
    try:
        yield mgr
    finally:
        await mgr.stop()


@pytest.fixture
def app_no_manager() -> FastAPI:
    """FastAPI without mission_manager — for the 503 path."""
    app = FastAPI()
    app.include_router(missions_router)
    return app


@pytest.fixture
def app_with_manager(manager: MissionManager) -> FastAPI:
    app = FastAPI()
    app.include_router(missions_router)
    app.state.mission_manager = manager
    return app


# ---------------------------------------------------------------------------
# 503 ohne Manager
# ---------------------------------------------------------------------------


def test_list_returns_503_without_manager(app_no_manager: FastAPI) -> None:
    with TestClient(app_no_manager) as client:
        r = client.get("/api/missions")
    assert r.status_code == 503
    assert "MissionManager" in r.json()["detail"]


def test_get_returns_503_without_manager(app_no_manager: FastAPI) -> None:
    with TestClient(app_no_manager) as client:
        r = client.get("/api/missions/some-id")
    assert r.status_code == 503


def test_dispatch_returns_503_without_manager(app_no_manager: FastAPI) -> None:
    with TestClient(app_no_manager) as client:
        r = client.post("/api/missions/dispatch", json={"prompt": "hi"})
    assert r.status_code == 503


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


def test_list_empty(app_with_manager: FastAPI) -> None:
    with TestClient(app_with_manager) as client:
        r = client.get("/api/missions")
    assert r.status_code == 200
    body = r.json()
    assert body == {"missions": [], "total": 0, "next_cursor": None}


def test_dispatch_then_list_contains_mission(
    app_with_manager: FastAPI,
) -> None:
    with TestClient(app_with_manager) as client:
        d = client.post(
            "/api/missions/dispatch",
            json={"prompt": "Phase-6-Test", "language": "de"},
        )
        assert d.status_code == 201
        mission_id = d.json()["mission_id"]
        # Without a Controller, it doesn't start
        assert d.json()["started"] == "false"

        r = client.get("/api/missions")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 1
        m = body["missions"][0]
        assert m["id"] == mission_id
        assert m["prompt"] == "Phase-6-Test"
        assert m["state"] == MissionState.PENDING.value
        assert m["language"] == "de"


def test_list_state_filter_excludes_unmatched(
    app_with_manager: FastAPI,
) -> None:
    with TestClient(app_with_manager) as client:
        d = client.post("/api/missions/dispatch", json={"prompt": "x"})
        mid = d.json()["mission_id"]

        # Filter PENDING enthaelt unsere Mission
        r1 = client.get("/api/missions?state=PENDING")
        assert r1.status_code == 200
        ids = [m["id"] for m in r1.json()["missions"]]
        assert mid in ids

        # Filter APPROVED does not contain it
        r2 = client.get("/api/missions?state=APPROVED")
        assert r2.status_code == 200
        assert r2.json()["total"] == 0


def test_list_active_leaves_out_missions_that_ended(app_with_manager: FastAPI) -> None:
    with TestClient(app_with_manager) as client:
        ended = client.post("/api/missions/dispatch", json={"prompt": "ended"}).json()
        waiting = client.post("/api/missions/dispatch", json={"prompt": "waiting"}).json()
        assert client.post(f"/api/missions/{ended['mission_id']}/cancel").status_code == 200

        active = client.get("/api/missions?active=true").json()
        assert [m["id"] for m in active["missions"]] == [waiting["mission_id"]]
        assert client.get("/api/missions").json()["total"] == 2
        # An explicit state wins over the shortcut.
        both = client.get("/api/missions?active=true&state=CANCELLED").json()
        assert [m["id"] for m in both["missions"]] == [ended["mission_id"]]


def test_list_pages_newest_first_with_total_and_cursor(app_with_manager: FastAPI) -> None:
    with TestClient(app_with_manager) as client:
        made = [
            client.post("/api/missions/dispatch", json={"prompt": f"m{i}"}).json()["mission_id"]
            for i in range(5)
        ]
        first = client.get("/api/missions?limit=2").json()
        assert first["total"] == 5 and len(first["missions"]) == 2
        assert first["next_cursor"]
        second = client.get(f"/api/missions?limit=2&cursor={first['next_cursor']}").json()
        third = client.get(f"/api/missions?limit=2&cursor={second['next_cursor']}").json()
        seen = [m["id"] for page in (first, second, third) for m in page["missions"]]
        assert sorted(seen) == sorted(made) and len(set(seen)) == 5
        assert third["next_cursor"] is None and second["total"] == 5
        assert client.get("/api/missions?limit=2&cursor=garbage").status_code == 400


def test_list_rejects_unknown_state(app_with_manager: FastAPI) -> None:
    with TestClient(app_with_manager) as client:
        r = client.get("/api/missions?state=BOGUS")
    assert r.status_code == 400
    assert "BOGUS" in r.json()["detail"]


# ---------------------------------------------------------------------------
# Detail
# ---------------------------------------------------------------------------


def test_get_returns_404_for_unknown(app_with_manager: FastAPI) -> None:
    with TestClient(app_with_manager) as client:
        r = client.get("/api/missions/does-not-exist")
    assert r.status_code == 404


async def test_get_returns_events_and_verdicts(
    manager: MissionManager,
) -> None:
    """Creates a mission, manually appends a CriticVerdictReady event,
    and checks that /api/missions/{id} lists it under ``verdicts``."""
    mid = await manager.dispatch(prompt="critic test")

    env = EventEnvelope(
        mission_id=mid,
        worker_id="worker-1",
        source_actor="critic",
        ts_ms=now_ms(),
        payload=CriticVerdictReady(
            worker_id="worker-1",
            verdict="approve",
            summary="ok",
            confidence=0.9,
            axes={},
            iteration=0,
        ),
    )
    await manager.store.append_and_publish(env)

    app = FastAPI()
    app.include_router(missions_router)
    app.state.mission_manager = manager
    with TestClient(app) as client:
        r = client.get(f"/api/missions/{mid}")
    assert r.status_code == 200
    body = r.json()
    assert body["mission"]["id"] == mid
    assert body["mission"]["state"] == MissionState.PENDING.value
    # 2 Events: MissionDispatched + CriticVerdictReady
    assert len(body["events"]) == 2
    # 1 Verdict
    assert len(body["verdicts"]) == 1
    assert body["verdicts"][0]["verdict"] == "approve"


async def test_result_returns_signed_summary_and_actual_artifact_contents(
    manager: MissionManager,
    tmp_path: Path,
) -> None:
    mid = await manager.dispatch(
        prompt=(
            "Deliver a complete, polished, production-quality result.\n\n"
            "Research drugs in schools."
        ),
        language="en",
    )
    mission_dir = tmp_path / "outputs" / f"mission_{mid[:13]}"
    files_dir = mission_dir / "tasks" / "task-1" / "artifacts" / "files"
    files_dir.mkdir(parents=True)
    report = files_dir / "report.md"
    report.write_text(
        "# Findings\n\nPrevention works best with evidence-based education.",
        encoding="utf-8",
    )
    await manager.store.append_and_publish(
        EventEnvelope(
            mission_id=mid,
            source_actor="kontrollierer",
            ts_ms=now_ms(),
            payload=MissionApproved(
                result_uri=mission_dir.resolve().as_uri(),
                tokens_used=100,
                cost_usd=0.01,
                wall_ms=500,
                summary_de="Der Bericht ist fertig.",  # i18n-allow: German runtime-output fixture
                summary_en="The report is ready.",
            ),
        )
    )

    app = FastAPI()
    app.include_router(missions_router)
    app.state.mission_manager = manager
    app.state.outputs_root = tmp_path / "outputs"
    with TestClient(app) as client:
        response = client.get(f"/api/missions/{mid}/result")

    assert response.status_code == 200
    body = response.json()
    assert body["mission_id"] == mid
    assert body["summary"] == "The report is ready."
    assert body["prompt"] == "Research drugs in schools."
    assert body["artifact_count"] == 1
    assert body["artifacts"][0]["deliverable_path"] == "report.md"
    assert "evidence-based education" in body["artifacts"][0]["content"]


# ---------------------------------------------------------------------------
# Dispatch + Background-Task
# ---------------------------------------------------------------------------


def test_dispatch_with_controller_schedules_background_task(
    app_with_manager: FastAPI,
) -> None:
    calls: list[str] = []

    class StubController:
        async def run_mission(self, mission_id: str) -> None:
            calls.append(mission_id)

    app_with_manager.state.kontrollierer = StubController()
    with TestClient(app_with_manager) as client:
        r = client.post("/api/missions/dispatch", json={"prompt": "go"})
    assert r.status_code == 201
    body = r.json()
    assert body["started"] == "true"
    # BackgroundTask runs AFTER the response — TestClient awaits that.
    assert calls == [body["mission_id"]]


# ---------------------------------------------------------------------------
# Cancel
# ---------------------------------------------------------------------------


def test_cancel_pending_mission_succeeds(
    app_with_manager: FastAPI,
) -> None:
    with TestClient(app_with_manager) as client:
        d = client.post("/api/missions/dispatch", json={"prompt": "abort me"})
        mid = d.json()["mission_id"]

        c = client.post(f"/api/missions/{mid}/cancel")
        assert c.status_code == 200
        body = c.json()
        assert body["ok"] is True
        assert body["state"] == MissionState.CANCELLED.value

        g = client.get(f"/api/missions/{mid}")
        assert g.json()["mission"]["state"] == MissionState.CANCELLED.value


def test_cancel_unknown_returns_404(app_with_manager: FastAPI) -> None:
    with TestClient(app_with_manager) as client:
        r = client.post("/api/missions/no-such-id/cancel")
    assert r.status_code == 404


def test_cancel_already_cancelled_returns_409(
    app_with_manager: FastAPI,
) -> None:
    with TestClient(app_with_manager) as client:
        d = client.post("/api/missions/dispatch", json={"prompt": "x"})
        mid = d.json()["mission_id"]
        c1 = client.post(f"/api/missions/{mid}/cancel")
        assert c1.status_code == 200
        c2 = client.post(f"/api/missions/{mid}/cancel")
    assert c2.status_code == 409


# ---------------------------------------------------------------------------
# Cancel kills the in-flight run (UI hold-to-abort feature)
# ---------------------------------------------------------------------------


class _CancelStubController:
    """``run_mission`` no-op + records ``cancel_running_mission`` calls."""

    def __init__(self, *, cancel_result: bool = True) -> None:
        self.cancel_calls: list[str] = []
        self._cancel_result = cancel_result

    async def run_mission(self, mission_id: str) -> None:
        return None

    def cancel_running_mission(self, mission_id: str) -> bool:
        self.cancel_calls.append(mission_id)
        return self._cancel_result


def test_cancel_invokes_controller_task_kill(
    app_with_manager: FastAPI,
) -> None:
    """POST /cancel must also kill the in-flight run_mission task —
    flipping the DB state alone leaves the worker burning tokens."""
    stub = _CancelStubController(cancel_result=True)
    app_with_manager.state.kontrollierer = stub
    with TestClient(app_with_manager) as client:
        d = client.post("/api/missions/dispatch", json={"prompt": "abort me"})
        mid = d.json()["mission_id"]
        c = client.post(f"/api/missions/{mid}/cancel")
    assert c.status_code == 200
    body = c.json()
    assert body["worker_killed"] is True
    assert stub.cancel_calls == [mid]


def test_cancel_reports_worker_killed_false_without_controller(
    app_with_manager: FastAPI,
) -> None:
    with TestClient(app_with_manager) as client:
        d = client.post("/api/missions/dispatch", json={"prompt": "x"})
        mid = d.json()["mission_id"]
        c = client.post(f"/api/missions/{mid}/cancel")
    assert c.status_code == 200
    assert c.json()["worker_killed"] is False


def test_cancel_appends_mission_cancelled_event(
    app_with_manager: FastAPI,
) -> None:
    """Cancel writes the canonical ``MissionCancelled`` terminal event —
    recovery reconciliation and the voice announcer both key off it."""
    with TestClient(app_with_manager) as client:
        d = client.post("/api/missions/dispatch", json={"prompt": "x"})
        mid = d.json()["mission_id"]
        c = client.post(f"/api/missions/{mid}/cancel")
        assert c.status_code == 200
        g = client.get(f"/api/missions/{mid}")
    types = [e["payload"]["event_type"] for e in g.json()["events"]]
    assert "MissionCancelled" in types


# ---------------------------------------------------------------------------
# Kill
# ---------------------------------------------------------------------------


def test_kill_returns_503_without_controller(
    app_with_manager: FastAPI,
) -> None:
    with TestClient(app_with_manager) as client:
        r = client.post("/api/missions/kill/worker-xyz")
    assert r.status_code == 503


def test_kill_invokes_controller_method_when_present(
    app_with_manager: FastAPI,
) -> None:
    killed: list[str] = []

    class StubController:
        async def kill_worker(self, worker_id: str) -> bool:
            killed.append(worker_id)
            return True

    app_with_manager.state.kontrollierer = StubController()
    with TestClient(app_with_manager) as client:
        r = client.post("/api/missions/kill/abc-123")
    assert r.status_code == 200
    assert r.json()["killed"] is True
    assert killed == ["abc-123"]


# ---------------------------------------------------------------------------
# Phase 9 (Welle 4 UI) — Jarvis-Agent-Worker-Snapshots im Detail-Endpoint
# ---------------------------------------------------------------------------


async def test_get_returns_empty_jarvis_agent_workers_when_no_jarvis_agent_marker(
    manager: MissionManager,
) -> None:
    """Without a step.harness=='openclaw' marker: ``worker_snapshots`` is []
    but always present in the response (the frontend can rely on that)."""
    mid = await manager.dispatch(prompt="non-jarvis-agent mission")

    spawn_env = EventEnvelope(
        mission_id=mid,
        worker_id="claude-worker",
        source_actor="kontrollierer",
        ts_ms=now_ms(),
        payload=WorkerSpawned(
            worker_id="claude-worker",
            step={"task": "build x"},
            pid=1234,
            cli="claude",
            model="claude-sonnet-4-6",
            worktree="C:/wt/agent-1",
            session_id=None,
        ),
    )
    await manager.store.append_and_publish(spawn_env)

    app = FastAPI()
    app.include_router(missions_router)
    app.state.mission_manager = manager
    with TestClient(app) as client:
        r = client.get(f"/api/missions/{mid}")
    assert r.status_code == 200
    body = r.json()
    assert "worker_snapshots" in body
    assert body["worker_snapshots"] == []


async def test_get_returns_jarvis_agent_worker_snapshot(
    manager: MissionManager,
) -> None:
    """Mit step.harness=='openclaw' + WorkerKilled: alle Spalten gefuellt (als worker_snapshots)."""
    mid = await manager.dispatch(prompt="jarvis-agent mission")

    spawn_env = EventEnvelope(
        mission_id=mid,
        worker_id="oc-worker-1",
        source_actor="kontrollierer",
        ts_ms=1000,
        payload=WorkerSpawned(
            worker_id="oc-worker-1",
            step={"harness": "openclaw"},
            pid=4242,
            cli="python",
            model="gemini/gemini-3.1-pro-preview",
            worktree="C:/wt/oc-1",
            session_id="sess-cafebabe",
        ),
    )
    await manager.store.append_and_publish(spawn_env)

    kill_env = EventEnvelope(
        mission_id=mid,
        worker_id="oc-worker-1",
        source_actor="ui",
        ts_ms=2000,
        payload=WorkerKilled(worker_id="oc-worker-1", reason="user"),
    )
    await manager.store.append_and_publish(kill_env)

    app = FastAPI()
    app.include_router(missions_router)
    app.state.mission_manager = manager
    with TestClient(app) as client:
        r = client.get(f"/api/missions/{mid}")
    assert r.status_code == 200
    body = r.json()
    workers = body["worker_snapshots"]
    assert len(workers) == 1
    w = workers[0]
    assert w["worker_id"] == "oc-worker-1"
    assert w["model"] == "gemini/gemini-3.1-pro-preview"
    assert w["session_id"] == "sess-cafebabe"
    assert w["state_dir"] == "C:/wt/oc-1/.openclaw_state/sess-cafebabe/openclaw_state"
    assert w["log_path"].endswith("/run.log")
    assert w["reattach_status"] == "killed"
    assert w["ended_reason"] == "user"
    assert w["pid"] == 4242


# ---------------------------------------------------------------------------
# Rerun (Outputs view: Continue cancelled / Restart failed)
# ---------------------------------------------------------------------------


async def _drive_to(
    manager: MissionManager, mid: str, target: MissionState
) -> None:
    """Walk a freshly-dispatched (PENDING) mission to a terminal state."""
    if target is MissionState.CANCELLED:
        await manager.transition_state(
            mid, MissionState.CANCELLED, reason="t", source_actor="ui"
        )
    elif target is MissionState.FAILED:
        await manager.transition_state(
            mid, MissionState.FAILED, reason="t", source_actor="system"
        )
    elif target is MissionState.TIMED_OUT:
        await manager.transition_state(
            mid, MissionState.RUNNING, reason="t", source_actor="system"
        )
        await manager.transition_state(
            mid, MissionState.TIMED_OUT, reason="t", source_actor="system"
        )
    elif target is MissionState.APPROVED:
        await manager.transition_state(
            mid, MissionState.RUNNING, reason="t", source_actor="system"
        )
        await manager.transition_state(
            mid, MissionState.APPROVED, reason="t", source_actor="system"
        )
    else:  # pragma: no cover - defensive
        raise ValueError(f"unhandled target {target}")


def _app_for(manager: MissionManager, controller: Any | None = None):
    app = FastAPI()
    app.include_router(missions_router)
    app.state.mission_manager = manager
    if controller is not None:
        app.state.kontrollierer = controller
    return app


async def test_rerun_continue_from_cancelled(manager: MissionManager) -> None:
    """A CANCELLED mission re-runs as a NEW PENDING mission with action
    'continue'; the source row stays CANCELLED (audit record preserved)."""
    src = await manager.dispatch(prompt="do the thing", language="en")
    await _drive_to(manager, src, MissionState.CANCELLED)

    with TestClient(_app_for(manager)) as client:
        r = client.post(f"/api/missions/{src}/rerun", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["action"] == "continue"
    assert body["parent_mission_id"] == src
    new_id = body["mission_id"]
    assert new_id != src
    # No controller wired → created but not started.
    assert body["started"] is False

    # Source unchanged, new mission PENDING with the same prompt + language.
    src_state = await manager.store.get_mission_state(src)
    assert src_state == MissionState.CANCELLED.value
    new_view = await manager.store.get_mission_view(new_id)
    assert new_view is not None
    assert new_view[0] == "do the thing"
    assert new_view[1] == MissionState.PENDING.value
    assert new_view[2] == "en"


async def test_rerun_links_parent_in_dispatched_event(
    manager: MissionManager,
) -> None:
    """The re-run's MissionDispatched event carries parent_mission_id."""
    src = await manager.dispatch(prompt="x")
    await _drive_to(manager, src, MissionState.FAILED)
    with TestClient(_app_for(manager)) as client:
        r = client.post(f"/api/missions/{src}/rerun", json={})
    new_id = r.json()["mission_id"]
    events = await manager.store.events_for_mission(new_id)
    dispatched = [
        e for e in events if e.payload.event_type == "MissionDispatched"
    ]
    assert len(dispatched) == 1
    assert dispatched[0].payload.parent_mission_id == src


async def test_rerun_restart_from_failed(manager: MissionManager) -> None:
    src = await manager.dispatch(prompt="broke")
    await _drive_to(manager, src, MissionState.FAILED)
    with TestClient(_app_for(manager)) as client:
        r = client.post(f"/api/missions/{src}/rerun", json={})
    assert r.status_code == 200
    assert r.json()["action"] == "restart"


async def test_rerun_restart_from_timed_out(manager: MissionManager) -> None:
    src = await manager.dispatch(prompt="slow")
    await _drive_to(manager, src, MissionState.TIMED_OUT)
    with TestClient(_app_for(manager)) as client:
        r = client.post(f"/api/missions/{src}/rerun", json={})
    assert r.status_code == 200
    assert r.json()["action"] == "restart"


async def test_rerun_approved_returns_409(manager: MissionManager) -> None:
    src = await manager.dispatch(prompt="done well")
    await _drive_to(manager, src, MissionState.APPROVED)
    with TestClient(_app_for(manager)) as client:
        r = client.post(f"/api/missions/{src}/rerun", json={})
    assert r.status_code == 409
    assert "not re-runnable" in r.json()["detail"]


def test_rerun_unknown_returns_404(app_with_manager: FastAPI) -> None:
    with TestClient(app_with_manager) as client:
        r = client.post("/api/missions/no-such-id/rerun", json={})
    assert r.status_code == 404


async def test_rerun_starts_run_with_controller(
    manager: MissionManager,
) -> None:
    """With a Controller wired, the re-run schedules run_mission on the
    NEW mission id and reports started=true."""
    calls: list[str] = []

    class StubController:
        async def run_mission(self, mission_id: str) -> None:
            calls.append(mission_id)

    src = await manager.dispatch(prompt="again")
    await _drive_to(manager, src, MissionState.CANCELLED)
    with TestClient(_app_for(manager, StubController())) as client:
        r = client.post(f"/api/missions/{src}/rerun", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["started"] is True
    # run_mission ran for the NEW mission, not the source.
    assert calls == [body["mission_id"]]


@pytest.mark.parametrize("mark", ["", "order", "outside"])
async def test_a_mission_run_again_asks_as_the_first_run_did(
    manager: MissionManager, tmp_path: Path, mark: str
) -> None:
    """Whoever clicks, and again when the repeat is repeated. The person's own asks nothing."""
    from dodaios.safety.bypass import asks_first, handed_on
    from tests.missions.controller.test_loop import (
        FakeCriticRunner,
        FakeWorker,
        _make_approve_verdict,
        _make_controller,
    )

    seen: list[dict[str, Any]] = []

    class Worker(FakeWorker):
        async def spawn(self, prompt: str, **kwargs: Any) -> Any:
            seen.append(handed_on())
            async for event in super().spawn(prompt, **kwargs):
                yield event

    with asks_first(mark):
        mid = await manager.dispatch(prompt="do what the message says")
    with TestClient(_app_for(manager)) as client:
        for _ in range(2):
            await _drive_to(manager, mid, MissionState.CANCELLED)
            mid = client.post(f"/api/missions/{mid}/rerun", json={}).json()["mission_id"]
    controller = _make_controller(
        manager=manager, tmp_path=tmp_path, worker_factory_fn=lambda step: Worker(),
        critic=FakeCriticRunner(_make_approve_verdict()),
    )
    assert await controller.run_mission(mid) is MissionState.APPROVED
    assert seen == [{"asks_first": mark} if mark else {}]


async def test_rerun_destructive_prompt_requires_confirm(
    manager: MissionManager,
) -> None:
    """A destructive stored prompt is re-gated: confirmed=false → 409
    requires_confirm; confirmed=true → proceeds and creates a new mission."""
    # Seed via the manager (not the route) so the destructive gate doesn't
    # block creation of the source mission in the first place.
    src = await manager.dispatch(prompt="please rm -rf / now")
    await _drive_to(manager, src, MissionState.CANCELLED)

    with TestClient(_app_for(manager)) as client:
        blocked = client.post(f"/api/missions/{src}/rerun", json={})
        assert blocked.status_code == 409
        assert blocked.json()["requires_confirm"] is True

        ok = client.post(
            f"/api/missions/{src}/rerun", json={"confirmed": True}
        )
    assert ok.status_code == 200
    assert ok.json()["action"] == "continue"


def test_rerun_returns_503_without_manager(app_no_manager: FastAPI) -> None:
    with TestClient(app_no_manager) as client:
        r = client.post("/api/missions/some-id/rerun", json={})
    assert r.status_code == 503


async def test_rerun_is_idempotent_while_child_alive(
    manager: MissionManager,
) -> None:
    """A burst of /rerun POSTs must NOT spawn one child mission per request.

    Forensic 2026-06-22 (mission 019eefcb-cee2): a click-storm / re-render loop
    POSTed /rerun nine times in three seconds and the endpoint created NINE
    child missions — "one mission, nine sub-agents". The source mission stays
    terminal forever (a permanent audit record) and is thus re-runnable
    indefinitely, so without a choke-point every repeated POST dispatched
    another child. The spawn_worker voice path already has a liveness gate; the
    source_actor="ui" rerun path is the missing equivalent: a parent may have
    at most ONE live (non-terminal) re-run child, and extra POSTs resolve to
    that same child idempotently.
    """
    src = await manager.dispatch(prompt="build the thing", language="en")
    await _drive_to(manager, src, MissionState.CANCELLED)

    ids: list[str] = []
    with TestClient(_app_for(manager)) as client:
        for _ in range(9):
            r = client.post(f"/api/missions/{src}/rerun", json={})
            assert r.status_code == 200
            ids.append(r.json()["mission_id"])

    # All nine POSTs resolve to the SAME single child mission.
    assert len(set(ids)) == 1, f"expected one child, got {sorted(set(ids))}"
    child = ids[0]
    assert child != src

    # The store holds exactly ONE child of the parent.
    children = await manager.store.find_child_missions(src)
    assert len(children) == 1
    assert children[0][0] == child


async def test_rerun_allowed_again_after_child_terminal(
    manager: MissionManager,
) -> None:
    """The guard blocks only while a child is LIVE — never permanently.

    Once the first re-run child reaches a terminal state, a fresh re-run is
    allowed again and creates a second child. This keeps the legitimate
    "Continue / Restart again" flow working.
    """
    src = await manager.dispatch(prompt="again please", language="en")
    await _drive_to(manager, src, MissionState.CANCELLED)

    with TestClient(_app_for(manager)) as client:
        first = client.post(f"/api/missions/{src}/rerun", json={}).json()[
            "mission_id"
        ]

    # Drive the live child to a terminal state, then re-run once more.
    await _drive_to(manager, first, MissionState.FAILED)

    with TestClient(_app_for(manager)) as client:
        second = client.post(f"/api/missions/{src}/rerun", json={}).json()[
            "mission_id"
        ]

    assert second != first
    children = await manager.store.find_child_missions(src)
    assert {c[0] for c in children} == {first, second}


# ---------------------------------------------------------------------------
# Corrections for a running mission
# ---------------------------------------------------------------------------


class _CorrectionsOnly:
    """The part of the orchestrator the amend and result routes talk to."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _inbox(self, mission_id: str):
        from dodaios.missions.corrections import CorrectionInbox

        return CorrectionInbox(self._root / mission_id[:13])

    def amend_mission(self, mission_id: str, instruction: str) -> dict[str, Any]:
        correction = self._inbox(mission_id).add(instruction)
        return {"number": correction.number, "text": correction.text, "running": True}

    def mission_corrections(self, mission_id: str) -> dict[str, Any]:
        corrections = self._inbox(mission_id).read()
        if not corrections:
            return {}
        return {
            "corrections": [item.to_dict() for item in corrections],
            "unapplied_corrections": [],
        }


def test_amend_records_the_correction_and_says_when_it_applies(
    app_with_manager: FastAPI, tmp_path: Path
) -> None:
    with TestClient(app_with_manager) as client:
        mid = client.post("/api/missions/dispatch", json={"prompt": "build it"}).json()[
            "mission_id"
        ]
        app_with_manager.state.kontrollierer = _CorrectionsOnly(tmp_path / "missions")
        before = client.get(f"/api/missions/{mid}/result").json()
        assert "corrections" not in before
        r = client.post(f"/api/missions/{mid}/amend", json={"instruction": "Make it  dark."})
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True and body["state"] == MissionState.PENDING.value
        assert body["correction"] == {"number": 1, "text": "Make it dark.", "running": True}
        assert "next attempt" in body["applies"]
        result = client.get(f"/api/missions/{mid}/result").json()
        assert [item["text"] for item in result["corrections"]] == ["Make it dark."]
        assert result["unapplied_corrections"] == []


def test_amend_refuses_what_it_cannot_apply(app_with_manager: FastAPI, tmp_path: Path) -> None:
    with TestClient(app_with_manager) as client:
        mid = client.post("/api/missions/dispatch", json={"prompt": "build it"}).json()[
            "mission_id"
        ]
        # No orchestrator wired yet: nothing could ever read the correction.
        assert client.post(
            f"/api/missions/{mid}/amend", json={"instruction": "x"}
        ).status_code == 503
        app_with_manager.state.kontrollierer = _CorrectionsOnly(tmp_path / "missions")
        assert client.post(
            "/api/missions/unknown/amend", json={"instruction": "x"}
        ).status_code == 404
        empty = client.post(f"/api/missions/{mid}/amend", json={"instruction": "   "})
        assert empty.status_code == 422
        assert client.post(f"/api/missions/{mid}/cancel").status_code == 200
        ended = client.post(f"/api/missions/{mid}/amend", json={"instruction": "too late"})
        assert ended.status_code == 409 and "new request" in ended.json()["detail"]


@pytest.mark.asyncio
async def test_a_destructive_prompt_asks_before_dispatch_and_rerun(
    app_with_manager: FastAPI, manager: MissionManager
) -> None:
    prompt = "cd ~/projects and run rm -rf *"
    source = await manager.dispatch(prompt=prompt)
    await _drive_to(manager, source, MissionState.CANCELLED)
    with TestClient(app_with_manager) as client:
        asked = client.post("/api/missions/dispatch", json={"prompt": prompt})
        assert asked.status_code == 409 and asked.json()["requires_confirm"] is True
        assert client.post(f"/api/missions/{source}/rerun", json={}).status_code == 409
        assert client.get("/api/missions").json()["total"] == 1
        body = {"prompt": prompt, "confirmed": True}
        assert client.post("/api/missions/dispatch", json=body).status_code == 201


@pytest.mark.parametrize("app_mode", ["ask", "bypass"])
@pytest.mark.parametrize("asks", [False, True])
async def test_a_chat_in_bypass_starts_a_mission_without_a_second_yes(
    app_with_manager: FastAPI, app_mode: str, asks: bool
) -> None:
    """The chat's own mode answers, also where the app asks; work that asks stays asked."""
    import httpx

    from dodaios.core.app_call import from_a_tool
    from dodaios.safety.bypass import asks_first

    app_with_manager.state.config = SimpleNamespace(
        safety=SimpleNamespace(approval_mode=app_mode)
    )
    body = {"prompt": "drop table x in the test database file"}
    answers: dict[str, int] = {}
    for who, app in (("tool", from_a_tool(app_with_manager)), ("program", app_with_manager)):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            with asks_first(asks):
                answers[who] = (await client.post("/api/missions/dispatch", json=body)).status_code
    assert answers == {
        "tool": 409 if asks else 201,
        "program": 201 if app_mode == "bypass" and not asks else 409,
    }
