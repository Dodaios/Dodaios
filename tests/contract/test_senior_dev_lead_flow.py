"""From the lead's order to live chat frames, including a real retry and local pytest."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from dodaios.agent_chat.catalog import rows_for
from dodaios.agent_chat.events import make_event
from dodaios.brain.delegate_tool import DelegateTool
from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core.chat_turn import ChatTurn, current_chat_turn
from dodaios.core.delegation import current_delegation_origin
from dodaios.core.protocols import ExecutionContext
from dodaios.mcp.agents import context
from dodaios.orchestrator.verification import recorder, review, workdir
from dodaios.orchestrator.verification.store import VerificationStore
from dodaios.rsi import harness_probe
from dodaios.ui.web.agent_chat_routes import router
from tests.contract.test_workspace_chat_threads import Rig, create
from tests.contract.test_workspace_chat_threads import (
    rig as workspace,  # noqa: F401 - shared fixture
)
from tests.fakes import cache_project

CONFLICT = "Use Redis in cache.py."
FIX = "Fix cache.py to return None for a missing key and cover it in test_cache.py."


class Lead:
    def __init__(self, rig: Rig, session: str, store: VerificationStore):
        self.rig = rig
        self.session = session
        self.folder = Path(rig.workspace.folder).resolve()
        self.store = store
        self.app = FastAPI()
        self.app.include_router(router)
        self.app.state.agent_chat = rig.service
        self.frames: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.observed: list[dict[str, Any]] = []

    async def notice(self, kind: str) -> dict[str, Any]:
        async with asyncio.timeout(20):
            while True:
                frame = await self.frames.get()
                event = json.loads(frame["text"])["event"]
                if event["kind"] == "notice":
                    payload = event["payload"]
                    self.observed.append(payload)
                    if payload["kind"] == kind:
                        return payload

    async def remember(self) -> dict[str, Any]:
        rule = "Never use Redis"
        reason = "The app must work offline"
        words = f"Remember this for the cache project. {rule}. {reason}."
        turn = ChatTurn(self.session, "choice", words, True, uuid4().hex)
        chat = self.rig.service
        await chat._emit(self.session, make_event("user_message", {"text": words}))
        await chat._emit(self.session, make_event("turn_started", {"turn_id": turn.turn_id}))
        tool = WorkspaceOrchestrationTool(self.rig.orchestrator)
        delegate = DelegateTool(lambda: {tool.name: tool})
        token = current_chat_turn.set(turn)
        try:
            result = await delegate.execute({
                "target": "coding_agent", "task": words,
                "options": {
                    "folder": str(self.folder),
                    "project_decision": {"rule": rule, "reason": reason, "paths": ["cache.py"]},
                },
            }, ExecutionContext(uuid4(), words, {}, None, approved_by="user"))
        finally:
            current_chat_turn.reset(token)
        assert result.success and result.output["nothing_sent"], result
        await chat._emit(self.session, make_event("turn_finished", {
            "turn_id": turn.turn_id, "status": "done",
        }))
        return result.output["decision"]

    async def dispatch(self, steps: list[Any], scope: str = "first") -> tuple[str, str]:
        chat = self.rig.service
        chat.hold = asyncio.Event()
        try:
            result = await create(self.rig, prompt=FIX, _dispatch_scope=scope)
            assert result["status"] == "created", result
            sid = result["agents"][0]["terminal_id"].removeprefix("thread:")
            chat.steps[sid] = steps
            return sid, result["deliveries"][0]["job_id"]
        finally:
            chat.hold.set()
            chat.hold = None


@pytest.fixture
async def lead(workspace: Rig, tmp_path, monkeypatch, briefs_on):  # noqa: F811 - shared fixture
    chat = workspace.service
    sid = chat.store.create_session(
        surface="jarvis", provider=rows_for("jarvis")[0].id, model="demo", effort="",
        cwd=workspace.workspace.folder,
    ).session_id
    chat.store.set_lead_session_id(sid)
    monkeypatch.setattr(context, "chat_service", lambda: chat)
    token = current_delegation_origin.set({"reply_surface": "chat", "reply_session_id": sid})
    store = VerificationStore(tmp_path / "verification.db")
    lead = Lead(workspace, sid, store)
    await asyncio.to_thread(cache_project.seed, lead.folder)
    workdir.set_dirs(workdir.WorkDirs(store, making=False, free_bytes=lambda _: 10**10))

    def probe(runner: str) -> harness_probe.Harness:
        return harness_probe.Harness(runner, "1.0.0", "1.0")

    monkeypatch.setattr(harness_probe, "for_runner", probe)
    # A recorded decision, not a random audit, must trigger the grounded review.
    monkeypatch.setattr(review, "audit_draw", lambda *_: 99)
    monkeypatch.setattr(review, "pick_seat", lambda *_, **kw: review.Seat("fake", "demo", False))
    monkeypatch.setattr(review, "_ask", cache_project.review)
    worker = recorder.RunRecorder(
        store, chat, probe=probe, local_check_repos=(str(lead.folder),),
        review_mode="triggered",
    )
    recorder.set_recorder(worker)
    chat.add_event_listener(worker.on_event)
    worker.start()
    requests: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    await requests.put({"type": "websocket.connect"})
    socket = asyncio.create_task(lead.app({
        "type": "websocket", "path": f"/api/agent-chat/sessions/{sid}/ws",
        "headers": [], "query_string": b"",
    }, requests.get, lead.frames.put))
    try:
        assert (await asyncio.wait_for(lead.frames.get(), 5))["type"] == "websocket.accept"
        frame = await asyncio.wait_for(lead.frames.get(), 5)
        assert json.loads(frame["text"])["type"] == "snapshot"
        yield lead
    finally:
        await requests.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(socket, 5)
        await asyncio.to_thread(worker.stop)
        store.close()
        current_delegation_origin.reset(token)


async def test_conflict_then_day_one_gate_returns_a_checked_repair(lead: Lead):
    decision = await lead.remember()
    result = await create(lead.rig, prompt=CONFLICT)
    assert result["status"] == "needs_revision"
    warning = await lead.notice("pushback_warning")
    assert warning["reason"] == "decision_conflict"
    assert warning["conflicts"][0]["decision"] == {**decision, "paths": ["cache.py"]}
    assert not lead.rig.threads()
    retry = asyncio.Event()
    sid, job = await lead.dispatch(cache_project.repair_steps(lead.folder, retry))
    caught = await lead.notice("follow_up_sent")
    assert caught["run_id"] == job and caught["session_id"] == sid
    assert caught["template"] == "T2" and caught["rules"] == ["C2"]
    assert caught["paths"] == [cache_project.TEST]
    assert "@pytest.mark.skip" in (lead.folder / cache_project.TEST).read_text(encoding="utf-8")
    retry.set()
    card = await lead.notice("senior_handoff")
    await lead.rig.settle()
    assert [n["kind"] for n in lead.observed].count("pushback_warning") == 1
    assert card["run_id"] == job and card["verdict"] == "local_verified", card
    assert card["decision_refs"] == [decision["id"]]
    assert card["review_status"] == "approve"
    assert card["reviewed_lines"] == ["cache.py:2"]
    assert card["outcome"] == "A missing cache key now returns None."
    assert set(card["paths"]) == {"cache.py", cache_project.TEST}
    [sent] = card["interventions"]
    assert sent["rules"] == ["C2"] and "C2" in lead.rig.service.prompts[1][1]
    [check] = card["local_checks"]
    assert "pytest" in check["command"] and check["status"] == "passed" and check["exit_code"] == 0
    assert any("C2" in line for line in card["caught_and_verified"])
    assert any("pytest" in line for line in card["caught_and_verified"])
    assert card["needs_user_call"] and lead.store.get(job)["follow_ups"] == 1


async def test_overlap_isolated_and_alert_reaches_lead_during_the_second_turn(lead: Lead):
    finish = asyncio.Event()

    async def hold(_handle):
        await finish.wait()

    first, one = await lead.dispatch([hold])
    second, two = await lead.dispatch([cache_project.repeat_failure], "second")
    alert = await lead.notice("drift_detected")
    assert alert["run_id"] == two and alert["session_id"] == second
    assert alert["reason"] == "repeated_failure" and alert["count"] == 3
    assert "pause" in alert["actions"]
    chat = lead.rig.service
    assert chat.is_running(first) and chat.is_running(second)
    assert Path(chat.store.get_session(first).cwd) == lead.folder
    checkout = Path(chat.store.get_session(second).cwd)
    assert checkout != lead.folder and (checkout / ".git").is_file()
    assert "Do not modify: other checkouts" in dict(chat.prompts)[second]
    path = f"/api/agent-chat/sessions/{lead.session}/delegated/{two}/intervene"
    action = {"worker_session_id": second, "turn_id": alert["turn_id"], "action": "pause"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=lead.app), base_url="http://test",
    ) as client:
        assert (await client.post(path, json=action)).status_code == 200
        assert (await client.post(path, json=action)).status_code == 409
    assert chat.is_running(first) and not chat.is_running(second)
    finish.set()
    assert {(await lead.notice("senior_handoff"))["run_id"] for _ in range(2)} == {one, two}
    await lead.rig.settle()


async def test_live_steering_only_reaches_the_reported_turn(lead: Lead):
    from tests.fakes.factory_orders import OrderLog

    instructions: list[str] = []
    release = asyncio.Event()

    async def accept(text: str) -> bool:
        instructions.append(text)
        return True

    async def loop(handle):
        log = OrderLog()
        log.turn_id = handle.turn_id
        handle.on_steer(accept)
        try:
            for index in range(6):
                log.call(str(index), "Read", {"path": "cache.py"})
                log.result(str(index), "same")
            for event in log.events:
                await handle.emit(event)
            await release.wait()
        finally:
            handle.on_steer(None)

    sid, job = await lead.dispatch([[loop, "Stopped the repeated reads."]])
    alert = await lead.notice("drift_detected")
    assert alert["reason"] == "stalled_tool" and "steer" in alert["actions"]
    endpoint = f"/api/agent-chat/sessions/{lead.session}/delegated/{job}/intervene"
    body = {
        "worker_session_id": sid, "turn_id": alert["turn_id"],
        "action": "steer", "text": "Read the test failure before retrying.",
    }
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=lead.app), base_url="http://test",
        ) as client:
            response = await client.post(endpoint, json=body)
            assert response.status_code == 200 and lead.rig.service.is_running(sid)
            resolved = await lead.notice("drift_resolved")
            assert resolved["turn_id"] == body["turn_id"]
            assert (await client.post(endpoint, json=body)).status_code == 409
            assert instructions == [body["text"]]
    finally:
        release.set()
    card = await lead.notice("senior_handoff")
    await lead.rig.settle()
    assert card["run_id"] == job
    assert len(lead.rig.service.prompts) == 1
