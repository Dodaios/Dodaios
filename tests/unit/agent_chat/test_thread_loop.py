"""Exercise the schedule and chat dispatch together without a provider."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.thread_loop import dispatch, loop_id
from dodaios.core.bus import EventBus
from dodaios.core.route_safety import ASSISTANT_CALL_HEADER
from dodaios.safety import stop_hold
from dodaios.safety.reversibility import origin_refs, unattended_origin
from dodaios.tasks.runner import TaskRunner
from dodaios.tasks.scheduler import TaskScheduler
from dodaios.tasks.store import TaskStore
from dodaios.ui.web.agent_chat_routes.queue import LoopChange, change_loop, thread_loop
from tests.fakes.team_chat import TeamChatFake


@pytest.mark.asyncio
async def test_loop_lifecycle(tmp_path, monkeypatch):
    holds = stop_hold.StopHolds(tmp_path / "holds.json")
    monkeypatch.setattr(stop_hold, "stop_holds", lambda: holds)
    monkeypatch.setattr("dodaios.tasks.scheduler.stop_holds", lambda: holds)
    chat = TeamChatFake(AgentChatStore())
    sid = chat.store.create_session(provider="fake", model="", effort="", cwd="").session_id
    key = str(loop_id(sid))

    origins = []

    async def note_origin(_text, _kwargs):
        origins.append((unattended_origin(None), origin_refs()))
        return "ok"

    chat.scripts[sid] = note_origin

    async def send(task_id, tags, prompt, cancel):
        return await dispatch(chat, task_id, tags, prompt)

    async with TaskStore(tmp_path / "tasks.db") as store:
        bus = EventBus()
        runner = TaskRunner(store, bus, owned_agent_runner=send)
        scheduler = TaskScheduler(store, bus, runner=runner)
        state = SimpleNamespace(agent_chat=chat, task_store=store, task_scheduler=scheduler)
        request = SimpleNamespace(app=SimpleNamespace(state=state), headers={})

        async def change(operation, **fields):
            body = LoopChange(operation=operation, **fields)
            return (await change_loop(sid, body, request))["loop"]

        assert await thread_loop(sid, request) == {"loop": None}
        saved = await change("save", prompt="Check {files}", minutes=1)
        assert saved["minutes"] == 1 and saved["next"] > 0
        scheduler = TaskScheduler(store, bus, runner=runner)
        await scheduler.hydrate()
        state.task_scheduler = scheduler
        chat.busy.add(sid)
        await scheduler._drain_due_tasks(scheduler._heap[0][0])
        await asyncio.gather(*scheduler._runner_tasks)
        assert not chat.sent
        chat.busy.clear()
        await scheduler._drain_due_tasks(scheduler._heap[0][0])
        await asyncio.gather(*scheduler._runner_tasks)
        assert chat.prompts(sid) == ["Check {files}"]
        assert chat.sent[0][2] == {"direct_user": False, "routine_run": True}
        await chat.wait_turn(sid)
        # Nobody is there when it fires, and its tools know that (ADR-0040).
        assert origins == [("routine", {"task_id": key, "session_id": sid})]
        assert (await change("pause"))["state"] == "paused"
        assert not scheduler._heap
        assert (await change("save", prompt="Review", minutes=90))["state"] == "paused"
        # The assistant's own call does not lift the owner's pause.
        request.headers = {ASSISTANT_CALL_HEADER: "1"}
        with pytest.raises(HTTPException) as refused:
            await change("resume")
        assert refused.value.status_code == 409 and holds.blocking(routine=key)
        request.headers = {}
        assert (await change("resume"))["minutes"] == 90
        await change("pause")
        assert await change("remove") is None
        assert not scheduler._heap and not holds.blocking(routine=key)
        assert await store.get(key) is None
        # The assistant removes a loop the owner paused; the owner's next one runs.
        await change("save", prompt="Old")
        await change("pause")
        request.headers = {ASSISTANT_CALL_HEADER: "1"}
        assert await change("remove") is None and holds.blocking(routine=key)
        await change("save", prompt="The assistant's")
        assert holds.blocking(routine=key)
        assert await change("remove") is None
        request.headers = {}
        assert (await change("save", prompt="New loop"))["state"] == "scheduled"
        assert not holds.blocking(routine=key)
        await scheduler._drain_due_tasks(scheduler._heap[0][0])
        await asyncio.gather(*scheduler._runner_tasks)
        assert chat.prompts(sid)[-1] == "New loop"
    chat.store.close()


def test_loop_interval_bounds():
    for value in (0, -1, 527041):
        with pytest.raises(ValidationError):
            LoopChange(operation="save", prompt="Check", minutes=value)
