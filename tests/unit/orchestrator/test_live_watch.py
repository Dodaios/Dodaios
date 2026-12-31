"""Delegated tool events go to the right lead, without taking over the thread."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_runtimes.acp import AcpTurn
from dodaios.orchestrator.verification import live_watch
from dodaios.orchestrator.verification.senior_contracts import DriftAlert, notice
from tests.fakes.factory_orders import OrderLog, normal_run
from tests.fakes.fake_agent_chat import FakeChatService


class _Chat(FakeChatService):
    add_event_listener: Any = AgentChatService.add_event_listener
    _deliver_event: Any = AgentChatService._deliver_event
    _live_watch: Any
    _event_listeners: list[Any]

    def __init__(self) -> None:
        super().__init__(None)
        self._running: dict[str, Any] = {}
        self._subscribers: dict[str, Any] = {}
        self.current = "t"
        self.steerable = True
        self.log = OrderLog()
        self.log.turn_id = "t"

    def running_turn_id(self, sid: str) -> str:
        return self.current

    def can_steer(self, sid: str) -> bool:
        assert threading.current_thread() is not threading.main_thread()
        return self.steerable

    async def cancel(self, sid: str) -> None:
        pytest.fail("A notice must never stop the worker")

    def watch(self, **kwargs: Any):
        return live_watch.watching(
            self, run_id="run", session_id="worker", lead_session_id="lead",
            folder="C:/project", **kwargs,
        )

    def start(self, **kwargs: Any) -> None:
        with self.watch(**kwargs):
            self._deliver_event("worker", self.log.start_turn("t"))

    async def emit(self, event: dict[str, Any]) -> None:
        self._deliver_event("worker", event)

    async def write(self, frame: dict[str, Any]) -> None:
        pytest.fail("No frames should be written to a runner")

    async def ask(self, call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
        pytest.fail("The observer cannot answer an approval")

    async def drain(self) -> None:
        await asyncio.gather(*self._live_watch.tasks)


async def _step(chat: _Chat, acp: AcpTurn | None, key: str, kind: str, value: str, ok=True):
    name, args = {
        "execute": ("RunCommand", {"command": value}),
        "edit": ("Edit", {"changes": [{"path": value}]}),
        "read": ("Read", {"path": value}),
    }[kind]
    if acp is None:
        await chat.emit(chat.log.call(key, name, args))
        await chat.emit(chat.log.result(key, "private output", is_error=not ok))
        return
    call: dict[str, Any] = {"sessionUpdate": "tool_call", "kind": kind, "toolCallId": key}
    if kind == "edit":
        call.update(locations=[{"path": value}], title="write_file: source")
    else:
        call.update(rawInput=args)
    finish = {
        "sessionUpdate": "tool_call_update", "toolCallId": key, "rawOutput": "private output",
        "status": "completed" if ok else "failed",
    }
    for update in (call, finish):
        await acp.on_message(
            {"jsonrpc": "2.0", "method": "session/update", "params": {"update": update}}, chat
        )


@pytest.fixture(params=["cli", "acp"])
def stream(request):
    if request.param == "acp":
        return AcpTurn(turn_id="t", cwd="C:/project", prompt_text="fix it")
    return None


async def test_twenty_workers_share_one_listener_but_never_each_others_progress():
    chat = _Chat()
    workers = [f"worker-{i}" for i in range(20)]
    for sid in workers:
        with live_watch.watching(
            chat, run_id=f"job-{sid}", session_id=sid, lead_session_id="lead",
            folder="/project", paths=("src",),
        ):
            chat._deliver_event(sid, chat.log.start_turn("t"))
    watch = chat._live_watch
    assert len(chat._event_listeners) == 1 and len(watch.active) == 20
    assert not watch.pending and not watch.tasks

    # Real runners may restart call ids at one in every thread. Replay the
    # same ids across all workers, long enough to evict the oldest receipts.
    for i in range(live_watch._MAX_CALLS + 32):
        call = chat.log.call(str(i), "Read", {"path": f"src/file-{i}.py"})
        result = chat.log.result(str(i), "read")
        for sid in workers:
            chat._deliver_event(sid, call)
            chat._deliver_event(sid, result)
    assert all(len(worker.calls) == live_watch._MAX_CALLS for worker in watch.active.values())
    assert not watch.tasks and not chat.notices

    for i in range(3):
        key = f"check-{i}"
        call = chat.log.call(key, "RunCommand", {"command": "pytest"})
        passed = chat.log.result(key, "passed")
        failed = chat.log.result(key, "failed", is_error=True)
        for sid in [*workers, "interactive"]:
            chat._deliver_event(sid, call)
            chat._deliver_event(sid, failed if sid in {workers[7], "interactive"} else passed)
    await chat.drain()
    [(lead, alert)] = chat.notices
    assert lead == "lead" and alert["run_id"] == "job-worker-7"
    assert alert["reason"] == "repeated_failure" and alert["count"] == 3
    for sid in workers:
        chat._deliver_event(sid, chat.log.finish())
    await chat.drain()
    assert not watch.active and not watch.runs and not watch.pending
    assert [item["kind"] for _, item in chat.notices] == ["drift_detected", "drift_resolved"]


async def test_failure_after_three_only_and_only_for_the_owning_turn(stream):
    chat = _Chat()
    with chat.watch():
        await chat.emit(chat.log.start_turn("t"))
        for i in range(2):
            await _step(chat, stream, str(i), "execute", "pytest private-argument", ok=False)
    await chat.drain()
    assert not chat.notices
    for i in range(2, 8):
        await _step(chat, stream, str(i), "execute", "pytest private-argument", ok=False)
    await chat.drain()
    alert = DriftAlert(
        "run", "worker", "t", "repeated_failure", 3, actions=("pause", "steer", "switch_model"),
    )
    assert chat.notices == [("lead", notice(alert))]
    assert await asyncio.to_thread(live_watch.latest, chat, "run") == alert
    assert live_watch.allows(chat, "run", "worker", "t", "steer", "lead")
    assert not live_watch.allows(chat, "run", "worker", "t", "pause", "different")
    assert not live_watch.allows(chat, "old", "worker", "t", "pause", "lead")
    chat.current = "interactive"
    assert not live_watch.allows(chat, "run", "worker", "t", "pause", "lead")
    assert not chat.sent


async def test_counts_only_successful_outside_writes_and_normalizes_paths(stream):
    chat = _Chat()
    chat.start(paths=("src",), excluded=("src/other",))
    await _step(chat, stream, "0", "edit", "src/other/x.py", ok=False)
    await _step(chat, stream, "1", "edit", "C:\\project\\src\\a.py")
    await _step(chat, stream, "2", "edit", "src/other/x.py")
    await chat.drain()
    assert not chat.notices
    await _step(chat, stream, "3", "edit", "src/../src2/x.py")
    await chat.drain()
    alert = live_watch.latest(chat, "run")
    assert alert and alert.reason == "outside_scope" and alert.count == 2
    assert alert.paths == ("src/other/x.py", "src2/x.py")


async def test_sensitive_or_external_even_without_scope(stream):
    chat = _Chat()
    chat.start()
    await _step(chat, stream, "1", "edit", "C:/outside/private.txt")
    await _step(chat, stream, "2", "edit", ".github/workflows/check.yml")
    await chat.drain()
    assert chat.notices[0][1]["paths"] == (".github/workflows/check.yml",)


async def test_stalled_reads_with_no_new_result_and_no_steering_capability(stream):
    chat = _Chat()
    chat.steerable = False
    chat.start()
    for i in range(6):
        await _step(chat, stream, str(i), "read", "a.py")
    await chat.drain()
    alert = live_watch.latest(chat, "run")
    assert alert and alert.reason == "stalled_tool" and alert.count == 6
    assert alert.actions == ("pause", "switch_model")
    assert not live_watch.allows(chat, "run", "worker", "t", "steer", "lead")


async def test_progress_or_different_commands_reset_the_streak(stream):
    chat = _Chat()
    chat.start(paths=("src",))
    for i in range(8):
        await _step(chat, stream, f"a{i}", "execute", "pytest", ok=False)
        await _step(chat, stream, f"b{i}", "execute", "pytest", ok=False)
        if i % 2:
            await _step(chat, stream, f"c{i}", "execute", "pytest")
        else:
            await _step(chat, stream, f"d{i}", "execute", "ruff", ok=False)
        await _step(chat, stream, f"e{i}", "read", f"src/file{i}.py")
        await _step(chat, stream, f"f{i}", "edit", f"src/file{i}.py")
    await chat.drain()
    assert not chat.notices


async def test_normal_run_and_duplicate_receipts_are_quiet():
    chat = _Chat()
    chat.current = "turn-1"
    with chat.watch(paths=("src", "tests")):
        for event in normal_run():
            await chat.emit(event)
            await chat.emit(event)
    await chat.drain()
    assert not chat.notices
    assert not chat._live_watch.runs


@pytest.mark.parametrize("kind", ["error", "turn_finished", "user_message", "turn_started"])
async def test_release_on_failure_end_or_user_takeover(kind):
    chat = _Chat()
    chat.start()
    for i in range(3):
        chat.log.run(str(i), "pytest", "failed", is_error=True)
        for event in chat.log.events[-2:]:
            await chat.emit(event)
    await chat.drain()
    assert live_watch.latest(chat, "run")
    await chat.emit(chat.log.add(kind, turn_id="next" if kind == "turn_started" else "t"))
    assert not live_watch.latest(chat, "run")
    assert not live_watch.allows(chat, "run", "worker", "t", "pause", "lead")
    assert not chat._live_watch.active
    await chat.drain()
    assert chat.notices[-1] == ("lead", {
        "kind": "drift_resolved", "run_id": "run", "session_id": "worker", "turn_id": "t",
    })


@pytest.mark.parametrize("started", [False, True])
async def test_cancelled_send_does_not_watch_a_future_interactive_turn(started):
    chat = _Chat()
    with pytest.raises(asyncio.CancelledError), chat.watch():
        if started:
            await chat.emit(chat.log.start_turn("t"))
        raise asyncio.CancelledError
    await chat.emit(chat.log.start_turn("interactive"))
    assert not chat._live_watch.active and not chat._live_watch.pending
    chat.start()
    live_watch.release(chat, "run")
    assert not chat._live_watch.active
    assert len(chat._event_listeners) == 1


async def test_user_taking_over_before_the_notice_disables_actions():
    chat = _Chat()
    chat.start()
    for i in range(3):
        await _step(chat, None, str(i), "execute", "pytest", ok=False)
    await chat.emit(chat.log.say("I'm taking over", steered=True, turn_id="t"))
    await chat.drain()
    assert not chat.notices
    assert not live_watch.allows(chat, "run", "worker", "t", "pause", "lead")


async def test_different_results_and_routine_polling_are_not_stalls():
    chat = _Chat()
    chat.start()
    for tool in ("read", "command_status"):
        for i in range(8):
            key = f"{tool}-{i}"
            await chat.emit(chat.log.call(key, tool, {"path": "notes"}))
            await chat.emit(chat.log.result(key, str(i) if tool == "read" else "pending"))
    await chat.drain()
    assert not chat.notices


async def test_duplicate_or_foreign_results_do_not_count_as_failures():
    chat = _Chat()
    chat.start()
    for i in range(2):
        call = chat.log.call(str(i), "run_command", {"CommandLine": "pytest"})
        result = chat.log.result(str(i), exit_code=1)
        for event in (call, result, call, result):
            await chat.emit(event)
    await chat.emit(chat.log.call("3", "terminal", {"cmd": ["pytest"]}))
    result = chat.log.result("3", exit_code=1)
    chat._deliver_event("other", result)
    await chat.emit(chat.log.add("tool_result", turn_id="old", call_id="3", is_error=True))
    await chat.drain()
    assert not chat.notices
    await chat.emit(result)
    await chat.drain()
    assert chat.notices[0][1]["reason"] == "repeated_failure"


async def test_relative_paths_follow_the_turns_working_subfolder():
    chat = _Chat()
    with chat.watch(paths=("src/lib",)):
        await chat.emit(chat.log.add("turn_started", turn_id="t", cwd="C:/project/src"))
    await _step(chat, None, "1", "edit", "lib/a.py")
    await _step(chat, None, "2", "edit", "C:/Project/SRC/LIB/b.py")
    await _step(chat, None, "3", "edit", "../other.py")
    await chat.drain()
    assert not chat.notices


async def test_a_fast_finished_turn_still_reports_drift_without_actions():
    chat = _Chat()
    chat.start()
    for i in range(3):
        await _step(chat, None, str(i), "execute", "pytest", ok=False)
    await chat.emit(chat.log.finish())
    await chat.drain()
    alert = DriftAlert("run", "worker", "t", "repeated_failure", 3)
    assert chat.notices == [("lead", notice(alert))]
    assert live_watch.latest(chat, "run") is None


async def test_large_tool_arguments_and_outputs_do_not_share_a_truncated_fingerprint():
    chat = _Chat()
    chat.start(paths=("src",))
    for i in range(8):
        await chat.emit(chat.log.call(str(i), "read", {"path": "x" * 15000 + str(i)}))
        await chat.emit(chat.log.result(str(i), "same"))
        await chat.emit(chat.log.call(f"b{i}", "read", {"path": "x"}))
        await chat.emit(chat.log.result(f"b{i}", "x" * 200000 + str(i)))
    await chat.drain()
    assert not chat.notices
    for i in range(2):
        await chat.emit(chat.log.call(f"c{i}", "write", {"path": "other", "content": "x" * 90000}))
        await chat.emit(chat.log.result(f"c{i}"))
    await chat.drain()
    assert chat.notices[0][1]["reason"] == "outside_scope"
