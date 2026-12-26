"""`/api/agentic-ide/debug`: the routes over a session that needs no program."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from dodaios.agentic_ide.debugging import manager as debug_manager
from dodaios.ui.web import agentic_ide_debug_routes as routes
from tests.fakes.fake_debug_session import FakeDebugSession


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "blog.py").write_text("print(1)\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    return tmp_path.resolve()


@pytest.fixture
def client(project: Path, monkeypatch) -> Iterator[TestClient]:
    def root_of(workspace_id: str) -> Path:
        if workspace_id != "w":
            raise HTTPException(status_code=404, detail="That workspace is not open.")
        return project

    monkeypatch.setattr(routes, "_workspace_root", root_of)
    monkeypatch.setitem(debug_manager.LANGUAGES, ".py", FakeDebugSession)
    debug_manager.reset_for_tests(debug_manager.DebugManager())
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as test_client:
        yield test_client
    debug_manager.reset_for_tests(None)


def start(client: TestClient, **body) -> dict:
    answer = client.post("/api/agentic-ide/debug/sessions", json={"workspace_id": "w", **body})
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_a_started_program_is_listed_with_its_pause(client, project) -> None:
    started = start(
        client,
        program="blog.py",
        args='--name "two words" x',
        breakpoints=[{"path": "blog.py", "line": 1}],
    )
    assert started["status"] == "paused"
    assert started["label"] == "blog.py"
    assert started["args"] == ["--name", "two words", "x"]
    assert started["breakpoints"][0]["path"] == "blog.py"
    assert started["pause"]["exception"]["type"] == "AttributeError"
    assert started["pause"]["frames"][0]["path"] == "blog.py"

    listed = client.get("/api/agentic-ide/debug/sessions").json()
    assert [item["id"] for item in listed["sessions"]] == [started["id"]]
    assert listed["revision"] > 0
    other = client.get("/api/agentic-ide/debug/sessions", params={"workspace_id": "other"})
    assert other.json()["sessions"] == []


def test_a_waiting_request_answers_at_once_when_it_is_behind(client) -> None:
    start(client, program="blog.py")
    answer = client.get("/api/agentic-ide/debug/sessions", params={"since": -1, "wait": 20})
    assert answer.status_code == 200
    assert len(answer.json()["sessions"]) == 1


def test_refusals_carry_a_code_the_panel_can_act_on(client) -> None:
    def refused(body: dict) -> tuple[int, object]:
        answer = client.post("/api/agentic-ide/debug/sessions", json=body)
        detail = answer.json()["detail"]
        return answer.status_code, detail["code"] if isinstance(detail, dict) else detail

    assert refused({"workspace_id": "nope", "program": "blog.py"})[0] == 404
    assert refused({"workspace_id": "w", "program": "notes.txt"}) == (422, "unsupported")
    assert refused({"workspace_id": "w", "program": "gone.py"}) == (422, "bad_target")
    assert refused({"workspace_id": "w", "program": "blog.py", "args": '"open'}) == (
        422,
        "bad_request",
    )
    gone = client.post("/api/agentic-ide/debug/sessions/none/resume", json={"action": "next"})
    assert (gone.status_code, gone.json()["detail"]["code"]) == (404, "unknown_session")


def test_steering_reading_and_ending_a_session(client, project) -> None:
    session_id = start(client, program="blog.py")["id"]
    base = f"/api/agentic-ide/debug/sessions/{session_id}"

    inside = client.post(f"{base}/expand", json={"ref": 1}).json()["variables"]
    assert [item["name"] for item in inside] == ["title", "location"]
    assert client.post(f"{base}/evaluate", json={"frame": 0, "expression": "1"}).json() == {
        "variable": {"name": "1", "type": "int", "value": "42", "kind": "data", "ref": 0}
    }
    failed = client.post(f"{base}/evaluate", json={"frame": 0, "expression": "boom"})
    assert (failed.status_code, failed.json()["detail"]["code"]) == (422, "eval_failed")

    context = client.post(f"{base}/context", json={"kind": "session"}).json()
    assert context["text"].startswith("[Debug Session]")
    assert context["label"]["kind"] == "session"

    placed = client.put(
        f"{base}/breakpoints", json={"breakpoints": [{"path": "blog.py", "line": 1}]}
    )
    assert placed.json()["breakpoints"][0]["line"] == 1
    session = debug_manager.get_manager().get(session_id)
    assert ("breakpoints", [(str(project / "blog.py"), 1)]) in session.sent

    assert client.post(f"{base}/resume", json={"action": "continue"}).json()["status"] == "running"
    again = client.post(f"{base}/resume", json={"action": "next"})
    assert (again.status_code, again.json()["detail"]["code"]) == (409, "not_paused")
    late = client.post(f"{base}/context", json={"kind": "session"})
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "not_paused")
    assert client.post(f"{base}/resume", json={"action": "pause"}).json()["status"] == "paused"
    assert client.post(f"{base}/resume", json={"action": "fly"}).status_code == 422

    assert client.post(f"{base}/stop").json()["status"] == "exited"
    assert client.delete(base).json() == {"removed": True}
    assert client.get("/api/agentic-ide/debug/sessions").json()["sessions"] == []


def test_a_new_run_replaces_the_ended_runs_of_the_same_program(client, project) -> None:
    (project / "other.py").write_text("print(2)\n", encoding="utf-8")
    first = start(client, program="blog.py")["id"]
    other = start(client, program="other.py")["id"]
    for session_id in (first, other):
        client.post(f"/api/agentic-ide/debug/sessions/{session_id}/stop")

    second = start(client, program="blog.py")["id"]

    listed = client.get("/api/agentic-ide/debug/sessions").json()["sessions"]
    assert [item["id"] for item in listed] == [other, second]


def test_arguments_keep_quoted_words_together() -> None:
    assert routes.split_args("") == []
    assert routes.split_args('a "b c" d') == ["a", "b c", "d"]
