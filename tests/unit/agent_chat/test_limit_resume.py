"""A thread a usage limit stopped goes on by itself: chat service, scheduler and routes together."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from fastapi import HTTPException

from dodaios.agent_chat import limit_resume, model_fallback, runner_cli, service
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.model_fallback import LimitSignal, Spent, exhausted_error, iso_utc
from dodaios.agent_chat.runner_cli.drive import _Outcome
from dodaios.agent_chat.runner_cli.turn import _limit_fields
from dodaios.agent_chat.thread_state import ThreadStates
from dodaios.agentic_ide import seat_switch
from dodaios.core.bus import EventBus
from dodaios.safety import stop_hold
from dodaios.tasks.runner import TaskRunner
from dodaios.tasks.scheduler import TaskScheduler
from dodaios.tasks.store import TaskStore
from dodaios.ui.web.agent_chat_routes.queue import LimitResumeChange, change_limit_resume
from tests.unit.agent_chat.send_rig import Rig
from tests.unit.agent_chat.test_ide_cli_seats import _fake_cli


class World:
    """One coding thread whose scripted CLI answers each turn as ``outcomes`` says."""

    def __init__(self, rig: Rig, store: TaskStore) -> None:
        self.rig, self.svc, self.tasks = rig, rig.svc, store
        self.thread = rig.session()
        self.sid = self.thread.session_id
        #: Per turn: the error it ends with ("" = it answers) and whether it worked first.
        self.outcomes: list[tuple[str, bool]] = []
        rig.finish_status = None
        rig.on_run = self._run
        self.bus = EventBus()
        self.state = SimpleNamespace(agent_chat=self.svc, task_store=store, task_scheduler=None)
        self.restart_scheduler()
        limit_resume.install(self.svc, self.state, self.bus)

    def restart_scheduler(self) -> None:
        async def owned(_task_id: str, tags: tuple[str, ...], _prompt: str, _cancel: Any) -> str:
            return await limit_resume.dispatch(self.svc, tags)

        runner = TaskRunner(self.tasks, self.bus, owned_agent_runner=owned)
        self.state.task_scheduler = TaskScheduler(self.tasks, self.bus, runner=runner)

    async def _run(self, call: Any) -> None:
        error, worked = self.outcomes.pop(0) if self.outcomes else ("", True)
        turn = {"turn_id": call.handle.turn_id}
        if worked:
            call_made = {**turn, "call_id": "c", "name": "Bash"}
            await call.handle.emit(make_event("tool_call", call_made))
        end = {**turn, "status": "error" if error else "done", "error": error or None}
        await call.handle.emit(make_event("turn_finished", end))

    async def say(self, text: str = "fix the bug", **kw: Any) -> str:
        turn_id = await self.rig.turn(self.thread, text, **kw)
        await self.settle()
        return turn_id

    async def settle(self) -> None:
        """Until everything the last step started has ended."""
        for _ in range(200):
            busy = [*limit_resume._tasks, *self.state.task_scheduler._runner_tasks]
            run = self.svc._running.get(self.sid)
            if run is not None and run.task is not None:
                busy.append(run.task)
            if not busy:
                return
            await asyncio.wait(busy)
        raise AssertionError("the thread never came to rest")

    async def ask(self, operation: str, turn_id: str) -> dict[str, Any]:
        request = SimpleNamespace(app=SimpleNamespace(state=self.state))
        body = LimitResumeChange(operation=operation, turn_id=turn_id)
        return await change_limit_resume(self.sid, body, request)

    def due(self) -> list[float]:
        """Seconds until each task the scheduler holds."""
        return [at / 1e9 - time.time() for at, _ in sorted(self.state.task_scheduler._heap)]

    async def reset_comes(self) -> None:
        scheduler = self.state.task_scheduler
        await scheduler._drain_due_tasks(scheduler._heap[0][0])
        await self.settle()

    def steps(self) -> list[str]:
        events = self.svc.store.list_events_of(self.sid, ("limit_resume",))
        return [event["payload"]["state"] for event in events]

    def prompts(self) -> list[str]:
        return [call["prompt"] for call in self.rig.calls]


@pytest_asyncio.fixture
async def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> AsyncIterator[World]:
    holds = stop_hold.StopHolds(tmp_path / "holds.json")
    monkeypatch.setattr(stop_hold, "stop_holds", lambda: holds)
    monkeypatch.setattr("dodaios.tasks.scheduler.stop_holds", lambda: holds)
    monkeypatch.setattr(limit_resume, "enabled", lambda: False)
    rig = Rig(monkeypatch, tmp_path)
    async with TaskStore(tmp_path / "tasks.db") as store:
        yield World(rig, store)
    rig.close()


def limited(seconds: float = 3600.0) -> str:
    return f"Usage limit reached. It resets at {iso_utc(time.time() + seconds)}."


async def test_codex_clock_only_limit_resumes_once_after_restart(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # #2816, with the real turn driver and a scripted process instead of a login.
    refusal = (
        "You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), "
        "visit https://chatgpt.com/settings/usage to purchase more credits or try again at 9:57 PM."
    )
    now = datetime(2026, 12, 31, 20).timestamp()
    due = datetime(2026, 12, 31, 21, 57).timestamp() + limit_resume.GRACE_S
    thread_id = "0199d1f0-5a3e-7c21-9b1f-2f4f5f0c7a11"
    resumes: list[str | None] = []

    def plan(*, resume: str | None, **kwargs: Any) -> runner_cli.CliPlan:
        resumes.append(resume)
        lines = [
            {"type": "thread.started", "thread_id": thread_id},
            {"type": "turn.failed", "error": {"message": refusal}}
            if not resume
            else {"type": "turn.completed", "usage": {}},
        ]
        env = {**os.environ, "CODEX_HOME": str(tmp_path / "empty")}
        return runner_cli.CliPlan(_fake_cli(lines, int(not resume)), env, None, "codex", resume)

    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(limit_resume, "enabled", lambda: True)
    monkeypatch.setattr(seat_switch, "ensure_watch", lambda: None)
    monkeypatch.setattr(seat_switch, "_cached_usage", lambda platform: {})
    monkeypatch.setattr(model_fallback, "_LIMITED", {})
    monkeypatch.setattr(runner_cli, "_account_env", lambda *args, **kw: dict(os.environ))
    # The app-server could open a thread before the scripted CLI's first turn.
    monkeypatch.setattr(runner_cli, "codex_argv_prefix", lambda: [str(tmp_path / "no-codex")])
    monkeypatch.setattr(runner_cli, "read_codex_models", lambda **kw: [{"id": "m"}])
    monkeypatch.setattr(runner_cli, "_LATE_TITLE_RECHECK_S", 0)
    monkeypatch.setattr(service, "run_cli_turn", runner_cli.run_cli_turn)
    monkeypatch.setitem(runner_cli._PLANNERS, "codex-cli", plan)
    world.thread = world.rig.session(provider="openai-codex")
    world.sid = world.thread.session_id
    await world.say()
    assert world.steps() == ["scheduled"] and world.due() == [due - now]
    world.restart_scheduler()
    scheduler = world.state.task_scheduler
    await scheduler.hydrate()
    await scheduler._drain_due_tasks(int((due - 1) * 1e9))
    assert resumes == [None]
    now = due
    await world.reset_comes()
    await scheduler._drain_due_tasks(int((due + 1) * 1e9))
    assert world.steps() == ["scheduled", "started"] and world.due() == []
    assert resumes == [None, thread_id]
    messages = world.svc.store.list_events_of(world.sid, ("user_message",))
    assert [row["payload"]["text"] for row in messages] == ["fix the bug", "fix the bug"]
    finished = world.svc.store.list_events_of(world.sid, ("turn_finished",))
    assert [row["payload"]["status"] for row in finished] == ["error", "done"]


async def test_the_person_asks_and_the_thread_goes_on_at_the_reset(world: World) -> None:
    world.outcomes = [(limited(), True)]
    turn = await world.say()
    assert world.steps() == [] and world.due() == []  # nothing happens unasked

    answer = await world.ask("schedule", turn)
    assert 3500 < answer["at_ms"] / 1000 - time.time() < 3700
    state = ThreadStates().read(world.svc.store, world.thread, running=False)
    assert (state.needs, state.outcome, state.resumes_ms) == ("", "error", answer["at_ms"])

    # The app restarts while it waits: the schedule is still there.
    world.restart_scheduler()
    await world.state.task_scheduler.hydrate()
    await world.reset_comes()

    assert world.prompts()[1].startswith(limit_resume.CONTINUE_PROMPT)
    assert world.steps() == ["scheduled", "started"]
    messages = world.svc.store.list_events_of(world.sid, ("user_message",))
    assert messages[1]["payload"]["origin"] == "background"  # no bubble the person never typed
    state = ThreadStates().read(world.svc.store, world.thread, running=False)
    assert (state.outcome, state.resumes_ms) == ("done", 0)


async def test_a_message_refused_outright_is_sent_again_with_its_author(world: World) -> None:
    author = {"agent_id": "a1", "name": "Nova"}
    world.outcomes = [(limited(), False)]
    turn = await world.say("build the page", author=author)
    await world.ask("schedule", turn)
    await world.reset_comes()

    assert "build the page" in world.prompts()[1]
    assert limit_resume.CONTINUE_PROMPT not in world.prompts()[1]
    messages = world.svc.store.list_events_of(world.sid, ("user_message",))
    assert messages[1]["payload"]["author"] == author  # whoever follows the thread still does


async def test_the_clis_own_error_text_is_not_progress(world: World) -> None:
    async def refused(call: Any) -> None:
        body = {"turn_id": call.handle.turn_id, "text": limited(), "from_error": True}
        await call.handle.emit(make_event("assistant_text", body))
        await world._run(call)

    world.rig.on_run = refused
    world.outcomes = [(limited(), False)]
    await world.ask("schedule", await world.say("build the page"))
    world.rig.on_run = world._run
    await world.reset_comes()
    assert "build the page" in world.prompts()[1]
    assert limit_resume.CONTINUE_PROMPT not in world.prompts()[1]


async def test_calling_it_off_leaves_the_thread_stopped_and_it_can_be_asked_again(
    world: World,
) -> None:
    world.outcomes = [(limited(), True)]
    turn = await world.say()
    await world.ask("schedule", turn)
    assert await world.ask("cancel", turn) == {"cancelled": True}
    assert world.steps() == ["scheduled", "cancelled"] and world.due() == []
    state = ThreadStates().read(world.svc.store, world.thread, running=False)
    assert (state.needs, state.resumes_ms) == ("failed", 0)

    await world.ask("schedule", turn)
    await world.ask("schedule", turn)  # a second window presses it as well
    assert world.steps() == ["scheduled", "cancelled", "scheduled"] and len(world.due()) == 1


async def test_a_thread_that_moved_on_is_left_alone(world: World) -> None:
    world.outcomes = [(limited(), True), ("", True)]
    turn = await world.say()
    await world.ask("schedule", turn)
    await world.say("never mind, do this instead")
    await world.reset_comes()

    assert len(world.prompts()) == 2
    assert world.steps() == ["scheduled", "cancelled"]
    with pytest.raises(HTTPException) as refused:
        await world.ask("schedule", turn)
    assert refused.value.status_code == 409


async def test_a_reset_missed_for_days_waits_for_the_person(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.outcomes = [(limited(), True)]
    await world.ask("schedule", await world.say())
    later = time.time() + 3 * 86400
    monkeypatch.setattr(limit_resume.time, "time", lambda: later)
    await world.reset_comes()
    assert len(world.prompts()) == 1 and world.steps() == ["scheduled", "cancelled"]


async def test_with_the_setting_on_every_limited_thread_goes_on(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limit_resume, "enabled", lambda: True)
    world.outcomes = [(limited(), True), (limited(7200), True), ("", True)]
    await world.say()
    assert world.steps() == ["scheduled"]
    await world.reset_comes()  # works on, then meets the next limit
    assert world.steps() == ["scheduled", "started", "scheduled"]
    assert 7100 < world.due()[0] < 7300
    await world.reset_comes()
    assert len(world.prompts()) == 3 and world.due() == []


async def test_a_thread_another_agent_drives_is_left_to_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limit_resume, "enabled", lambda: True)
    world.outcomes = [(limited(), True)] * 2
    await world.say("next step", author={"agent_id": "folio", "name": "Dodaios"})
    assert world.steps() == []
    await world.say("next step", author={"agent_id": "jarvis", "name": "Dodaios"})
    assert world.steps() == ["scheduled"]


async def test_a_refused_continuation_is_tried_a_few_times_and_then_left(world: World) -> None:
    refusal = ("You have reached your usage limit.", False)  # no reset time this time
    world.outcomes = [(limited(), True), *[refusal] * 4]
    await world.ask("schedule", await world.say())
    pauses = []
    while world.state.task_scheduler._heap:
        await world.reset_comes()
        pauses += [round(left, -1) for left in world.due()]

    assert pauses == [120, 300, 900]
    assert len(world.prompts()) == 5 and world.steps()[-1] == "started"


async def test_other_background_work_is_never_taken_for_a_continuation(world: World) -> None:
    world.outcomes = [(limited(), True), ("", True), ("", True), (limited(), False)]
    await world.ask("schedule", await world.say())
    await world.reset_comes()
    await world.say("and now the docs")
    # An approved call runs, and the provider refuses it. The setting is off.
    await world.say("[The person approved it]", background_result=True)
    assert world.steps() == ["scheduled", "started"] and world.due() == []


async def test_other_failures_and_surfaces_never_wait(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limit_resume, "enabled", lambda: True)
    world.outcomes = [("The CLI crashed.", True)]
    turn = await world.say()
    with pytest.raises(HTTPException):
        await world.ask("schedule", turn)
    world.thread = world.rig.session("side")
    world.sid = world.thread.session_id
    world.outcomes = [(limited(), True)]
    await world.say()
    assert world.due() == [] and world.steps() == []


async def test_deleting_the_thread_takes_the_wait_along(world: World) -> None:
    world.outcomes = [(limited(), True)]
    await world.ask("schedule", await world.say())
    await limit_resume.forget(world.svc, world.state, world.sid)
    assert world.due() == [] and await world.tasks.list(limit=10) == []


def test_the_limit_on_a_finished_turn_names_the_first_reset() -> None:
    now = time.time()
    signal = LimitSignal(rejected=True, resets_at=now + 90_000)
    first = exhausted_error([Spent("a", "Fable", now + 90_000), Spent("b", "Opus", now + 3600)])
    assert _limit_fields(_Outcome("done", None, {}, None, None)) == {}
    limit = _limit_fields(_Outcome("error", first, {}, None, None, signal))["usage_limit"]
    assert abs(limit["resets_at"] - now - 3600) < 61  # written to the minute
    # What a tool printed is not the agent's own limit.
    quoted = _Outcome("error", "usage limit reached", {}, None, None, None, tool_error=True)
    assert _limit_fields(quoted) == {"usage_limit": None}


def test_a_display_clock_never_shortens_a_structured_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 12, 31, 20).timestamp()
    monkeypatch.setattr(model_fallback, "time", SimpleNamespace(time=lambda: now))
    exact = datetime(2026, 12, 31, 21, 57, 55).timestamp()
    signal = LimitSignal(usage_limit=True, resets_at=exact)
    text = "You've hit your usage limit. Try again at 9:57 PM."
    assert limit_resume.usage_limit(text, signal) == {"resets_at": exact}
    summary = exhausted_error([Spent("a", "A", exact), Spent("b", "B", exact + 3600)])
    assert limit_resume.usage_limit(summary, signal) == {"resets_at": exact}


def test_a_malformed_clock_cannot_break_a_failed_turn() -> None:
    assert limit_resume.usage_limit("You've hit your limit · resets 12:99 pm") == {
        "resets_at": None
    }
