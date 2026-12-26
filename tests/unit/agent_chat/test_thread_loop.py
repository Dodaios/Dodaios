"""Exercise the schedule and chat dispatch together without a provider."""

import asyncio
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.thread_loop import dispatch, loop_id
from dodaios.core.bus import EventBus
from dodaios.safety import stop_hold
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

    async def send(task_id, tags, prompt, cancel):
        return await dispatch(chat, task_id, tags, prompt)

    async with TaskStore(tmp_path / "tasks.db") as store:
        bus = EventBus()
        runner = TaskRunner(store, bus, owned_agent_runner=send)
        scheduler = TaskScheduler(store, bus, runner=runner)
        state = SimpleNamespace(agent_chat=chat, task_store=store, task_scheduler=scheduler)
        request = SimpleNamespace(app=SimpleNamespace(state=state))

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
        assert (await change("pause"))["state"] == "paused"
        assert not scheduler._heap
        assert (await change("save", prompt="Review", minutes=90))["state"] == "paused"
        assert (await change("resume"))["minutes"] == 90
        await change("pause")
        assert await change("remove") is None
        assert not scheduler._heap and not holds.blocking(routine=key)
        assert await store.get(key) is None
    chat.store.close()


def test_loop_interval_bounds():
    for value in (0, -1, 527041):
        with pytest.raises(ValidationError):
            LoopChange(operation="save", prompt="Check", minutes=value)
