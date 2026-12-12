"""``GET /api/status-light`` folds the sources and never fails the app."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.orchestrator import jobs
from dodaios.ui.web import status_light_routes as routes


def _client(monkeypatch, *, board, cards) -> TestClient:
    async def fake_board():
        return board

    async def fake_cards(_request):
        return cards

    monkeypatch.setattr(routes, "_board", fake_board)
    monkeypatch.setattr(routes, "_attention_cards", fake_cards)
    monkeypatch.setattr(routes, "_cache", None)
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def test_route_returns_the_summary(monkeypatch) -> None:
    board = {"missions": [{"mission_id": "m1", "state": "RUNNING", "request": "Report"}]}
    cards = [{"kind": "approval", "agent_id": "a", "session_id": "s", "ref_id": "r",
              "summary": "Run a command", "since_ms": 1}]
    body = _client(monkeypatch, board=board, cards=cards).get("/api/status-light").json()
    assert body["counts"]["running"] >= 1
    assert body["counts"]["needs_you"] == 1
    assert body["needs_you"][0]["link"]["agent_id"] == "a"
    assert body["tone"] in {"calm", "warn"}


def test_route_answers_without_any_source(monkeypatch) -> None:
    body = _client(monkeypatch, board={}, cards=[]).get("/api/status-light").json()
    assert body["counts"] == {"running": 0, "needs_you": 0, "prepared": 0}


def test_two_reads_within_the_window_share_one_fold(monkeypatch) -> None:
    calls = []

    async def counting_board():
        calls.append(1)
        return {}

    client = _client(monkeypatch, board={}, cards=[])
    monkeypatch.setattr(routes, "_board", counting_board)
    client.get("/api/status-light")
    client.get("/api/status-light")
    assert len(calls) == 1


def test_a_row_names_who_it_is_about(monkeypatch) -> None:
    board = {"coding_agents": {"workspaces": [{
        "workspace": "Library", "workspace_id": "w1",
        "agents": [{"terminal_id": "t2", "name": "T2", "cli": "claude", "state": "needs_input"}],
    }]}}
    cards = [{"kind": "question", "agent_id": "a1", "agent_name": "Researcher",
              "session_id": "s", "ref_id": "q1", "summary": "Which database?", "since_ms": 1}]
    body = _client(monkeypatch, board=board, cards=cards).get("/api/status-light").json()
    card, pane = body["needs_you"]
    assert card["agent_name"] == "Researcher"
    # The CLI's product name stands beside its id, so the app need not know the products.
    assert pane["agent"] == "claude"
    assert pane["agent_label"] == "Claude Code"
    assert pane["link"] == {"section": "agentic-ide", "workspace_id": "w1", "pane": "T2"}


def test_an_unknown_coding_cli_keeps_its_id_as_its_name(monkeypatch) -> None:
    board = {"coding_agents": {"workspaces": [{
        "workspace": "api",
        "agents": [
            {"terminal_id": "t9", "name": "T9", "cli": "no-such-cli", "state": "needs_input"},
        ],
    }]}}
    body = _client(monkeypatch, board=board, cards=[]).get("/api/status-light").json()
    assert body["needs_you"][0]["agent_label"] == "no-such-cli"


def test_recent_task_history_includes_prerequisite_states_without_changing_live_count(
    monkeypatch,
) -> None:
    ledger = jobs.JobLedger(":memory:")
    try:
        ledger.create("mission_task", job_id="first", title="Draft", state="done")
        ledger.create("mission_task", job_id="second", title="Review")
        ledger.add_dependency("second", "first")
        ledger.update("second", state="failed", error="Review failed")
        monkeypatch.setattr(jobs, "get_ledger", lambda: ledger)
        body = _client(monkeypatch, board={}, cards=[]).get("/api/status-light").json()
        assert body["counts"]["running"] == 0
        review = next(row for row in body["jobs"] if row["job_id"] == "second")
        assert review["state"] == "failed"
        assert review["dependencies"] == ["first"]
        assert review["dependency_states"] == {"first": "done"}
        assert review["error"] == "Review failed"
    finally:
        ledger.close()


def test_activity_reconciles_mission_tasks_left_running_by_a_previous_boot(monkeypatch) -> None:
    ledger = jobs.JobLedger(":memory:")
    try:
        ledger.create("mission_task", job_id="stale-task", state="running")
        ledger.create("mission_task", job_id="finished-task", state="done")
        monkeypatch.setattr(jobs, "BOOT_ID", "next-boot")
        ledger.create("mission_task", job_id="current-task", state="running")
        monkeypatch.setattr(jobs, "get_ledger", lambda: ledger)

        response = _client(monkeypatch, board={}, cards=[]).get("/api/status-light")

        assert response.status_code == 200
        body = response.json()
        activity = {row["job_id"]: row for row in body["jobs"]}
        assert activity["stale-task"]["state"] == "interrupted"
        assert activity["finished-task"]["state"] == "done"
        assert activity["current-task"]["state"] == "running"
        assert body["counts"]["running"] == 1
        assert [row["job_id"] for row in body["running"]] == ["current-task"]
        assert ledger.get("stale-task").state == "interrupted"
    finally:
        ledger.close()


def test_task_activity_lists_only_its_existing_archived_deliverables(monkeypatch, tmp_path):
    ledger = jobs.JobLedger(":memory:")
    mission_id = "12345678-abcd-1234"
    archive = tmp_path / f"mission_{mission_id[:13]}"
    report = archive / "tasks" / "12345678-task" / "artifacts" / "files" / "report one.pdf"
    report.parent.mkdir(parents=True)
    report.write_bytes(b"PDF")
    other = archive / "tasks" / "task-two" / "artifacts" / "files" / "other.txt"
    other.parent.mkdir(parents=True)
    other.write_text("other", encoding="utf-8")
    try:
        ledger.create("mission_task", job_id="task", state="running",
                      meta={"mission_id": mission_id, "task_id": "12345678-task-extra"})
        ledger.update("task", state="done", summary="Reviewed report")
        monkeypatch.setattr(jobs, "get_ledger", lambda: ledger)
        client = _client(monkeypatch, board={}, cards=[])
        client.app.state.outputs_root = tmp_path
        row = next(row for row in client.get("/api/status-light").json()["jobs"]
                   if row["job_id"] == "task")
        assert row["summary"] == "Reviewed report"
        assert row["artifact_links"] == [{
            "label": "report one.pdf",
            "href": (
                f"/api/outputs/mission_{mission_id[:13]}/files/tasks/"
                "12345678-task/artifacts/files/report%20one.pdf/download"
            ),
        }]
    finally:
        ledger.close()


def test_task_artifact_scan_caps_links_and_keeps_status_when_unreadable(monkeypatch, tmp_path):
    import os
    from types import SimpleNamespace

    from starlette.requests import Request

    mission_id = "12345678-abcd-1234"
    task_dir = tmp_path / f"mission_{mission_id[:13]}" / "tasks" / "task" / "artifacts" / "files"
    task_dir.mkdir(parents=True)
    for index in range(20):
        (task_dir / f"report-{index}.pdf").write_bytes(b"PDF")
    request = Request({
        "type": "http", "app": SimpleNamespace(state=SimpleNamespace(outputs_root=tmp_path)),
    })
    job = SimpleNamespace(
        kind="mission_task", id="job", meta={"mission_id": mission_id, "task_id": "task"},
    )
    assert len(routes._task_artifacts(request, {"job": job})["job"]) == 16

    def unavailable(_path):
        raise PermissionError("archive unavailable")

    monkeypatch.setattr(os, "scandir", unavailable)
    assert routes._task_artifacts(request, {"job": job}) == {}
