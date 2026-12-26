"""A finished coding turn tells its thread which files it changed."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import turn_file_report
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.ui.web import checkpoint_routes


@pytest.fixture
def service(tmp_path: Path) -> AgentChatService:
    return AgentChatService(AgentChatStore(tmp_path / "chat.db"))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(
        ["git", "init"],
        cwd=root,
        capture_output=True,
        check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    return root.resolve()


async def _finish(service: AgentChatService, session_id: str, status: str = "done") -> list[dict]:
    for kind, payload in (
        ("turn_started", {"turn_id": "t1"}),
        (
            "tool_call",
            {"turn_id": "t1", "call_id": "c", "name": "RunCommand", "input": {"command": "make"}},
        ),
        ("tool_result", {"turn_id": "t1", "call_id": "c", "output": "ok"}),
        ("turn_finished", {"turn_id": "t1", "status": status}),
    ):
        await service._emit(session_id, make_event(kind, payload))
    await asyncio.gather(*turn_file_report._tasks)
    return service.store.list_events_of(session_id, (turn_file_report.KIND,))


def _session(service: AgentChatService, cwd: Path, surface: str = "agent") -> str:
    return service.store.create_session(
        provider="openai-codex", model="", effort="", cwd=str(cwd), title="", surface=surface
    ).session_id


@pytest.mark.parametrize("status", ["done", "cancelled", "error"])
async def test_every_ending_reports_the_files_and_serves_their_diff(
    service: AgentChatService, repo: Path, status: str
) -> None:
    (repo / "made.txt").write_text("a\n", encoding="utf-8")
    session_id = _session(service, repo)
    [event] = await _finish(service, session_id, status)
    [item] = event["payload"]["files"]
    assert (event["payload"]["turn_id"], item["path"], item["added"]) == ("t1", "made.txt", 1)

    app = FastAPI()
    app.include_router(checkpoint_routes.router)
    app.state.agent_chat = service
    url = f"/api/agent-chat/sessions/{session_id}/turns/t1/file-diff"
    http = TestClient(app)
    diff = http.get(url, params={"folder": item["folder"], "path": "made.txt"})
    assert diff.status_code == 200, diff.text
    assert diff.json()["hunks"][0]["lines"][0]["text"] == "a"
    other = http.get(url, params={"folder": item["folder"], "path": "secret.txt"})
    assert other.status_code == 404


async def test_a_turn_that_changed_nothing_and_a_plain_chat_report_nothing(
    service: AgentChatService, repo: Path
) -> None:
    assert await _finish(service, _session(service, repo)) == []
    (repo / "made.txt").write_text("a\n", encoding="utf-8")
    assert await _finish(service, _session(service, repo, surface="jarvis")) == []
