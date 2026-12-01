"""Characterization of ``SendMixin.send`` under failure and cancellation.

Every await of ``send`` is a point where the call may fail or be cancelled. For each point
this runs the call twice, once failing and once cancelled, and pins what is left behind: the
journal of stored events, runner starts and hooks, the reservation, the running table, the
read-only flag and the tasks. The pinned values in ``send_matrix_expected`` were taken from
the single long ``send`` and must stay the same on the phase methods that replace it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import service as svc_mod
from dodaios.agent_chat.service import SessionBusy
from dodaios.agent_chat.tool_catalog import ToolChoice
from dodaios.core.tool_read_only import chat_is_read_only
from dodaios.society.delivery import IncomingMessage
from tests.unit.agent_chat.send_matrix_expected import EXPECTED
from tests.unit.agent_chat.send_rig import Rig


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Rig]:
    made = Rig(monkeypatch, tmp_path)
    try:
        yield made
    finally:
        made.close()


def _incoming() -> IncomingMessage:
    return IncomingMessage(
        message_id="m1",
        sender_id="x",
        sender_name="X",
        sender_kind="agent",
        text="hi",
        prompt="hi",
        trace_id="tr1",
    )


def _choice() -> ToolChoice:
    return ToolChoice(
        id="tool:a", label="a", description="", category="cli", group="g", tool_names=("a1",)
    )


Setup = Callable[[Rig], tuple[Any, str, dict[str, Any]]]


def _agent(rig: Rig, **kw: Any) -> Any:
    rig.cli_installed = True
    return rig.session("agent", session_id="chat-1", **kw)


# What each case needs; the first element is the point the rig fails or blocks at.
def _seat(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    return rig.session("jarvis", provider="openai", session_id="chat-1"), "hello", {}


def _bind(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.cli_installed = True
    return rig.session("society", session_id="society:scout"), "hello", {}


def _controls_user(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.controls().on_user_message = rig.hook_async("controls_user")
    return _seat(rig)


def _controls_rejected(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.controls()
    return rig.session("jarvis", provider="openai", session_id="chat-1"), "  ", {}


def _receive(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.cli_installed = True
    session = rig.session("society", session_id="society:scout")
    rig.mp.setattr(rig.svc, "receive_message", rig.hook_async("receive", {"status": "queued"}))
    return session, "hi", {"incoming": _incoming(), "direct_user": False}


def _mentions(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.mp.setattr(
        "dodaios.agent_chat.thread_mentions.expand_thread_mentions", rig.hook_thread("mentions")
    )
    return _agent(rig), "hello", {}


def _image_paths(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.cli_installed = True
    shot = {
        "name": "a.png",
        "reference": "@a.png",
        "kind": "image",
        "detail": "d",
        "described_by": "vision",
    }
    return rig.session("side", session_id="chat-1"), "hello", {"attachments": [shot]}


def _refresh(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    return _seat(rig)


def _screen(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.screen_block = "SCREEN"
    return _seat(rig)


def _catalog(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.mp.setattr(
        "dodaios.agent_chat.tool_catalog.live_catalog", rig.hook_thread("catalog", [_choice()])
    )
    return _seat(rig)[0], "hello", {"tool_choices": ["tool:a"]}


def _history(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    real = rig.store.list_events

    def list_events(*args: Any, **kw: Any) -> Any:
        if "after_seq" in kw:
            rig.block_thread("history")
        return real(*args, **kw)

    rig.mp.setattr(rig.store, "list_events", list_events)
    return _agent(rig), "hello", {}


def _note(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    return _agent(rig), "hello", {}


def _emit_user(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.hook_emit("user_message", "emit_user")
    return _agent(rig), "hello", {}


def _emit_started(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.hook_emit("turn_started", "emit_started")
    return _agent(rig), "hello", {}


def _emit_status(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.hook_emit("agent_message_status", "emit_status")
    rig.cli_installed = True
    session = rig.session("society", session_id="society:scout")
    return session, "hi", {"incoming": _incoming(), "direct_user": False}


def _lead_prepare(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.cli_installed = True
    return rig.session("jarvis", session_id="chat-1"), "hello", {}


def _language(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    return _agent(rig), "hello", {"author": {"agent_id": "a1", "name": "Ann"}}


def _plain(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.cli_installed = True
    return rig.session("side", session_id="chat-1"), "hello", {}


def _restore(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.mp.setattr("dodaios.orchestrator.verification.workdir.away", lambda folder: True)
    rig.mp.setattr(
        "dodaios.orchestrator.verification.workdir.restore", rig.hook_thread("restore", False)
    )
    return _agent(rig), "hello", {}


def _command(rig: Rig) -> tuple[Any, str, dict[str, Any]]:
    rig.mp.setattr("dodaios.agent_chat.thread_commands.handles", lambda *a, **k: True)
    outcome = SimpleNamespace(handled=False, prompt=None, display_text=None)
    rig.mp.setattr("dodaios.agent_chat.thread_commands.execute", rig.hook_async("command", outcome))
    return _agent(rig), "/review now", {}


# (case name, point, skip, setup)
SEND_CASES: dict[str, tuple[str, int, Setup]] = {
    "seat": ("seat", 0, _seat),
    "bind": ("bind", 0, _bind),
    "controls_user": ("controls_user", 0, _controls_user),
    "controls_rejected": ("controls_rejected", 0, _controls_rejected),
    "receive": ("receive", 0, _receive),
    "mentions": ("mentions", 0, _mentions),
    "image_paths": ("image_paths", 0, _image_paths),
    "refresh": ("refresh_handoffs", 0, _refresh),
    "screen": ("screen", 0, _screen),
    "catalog": ("catalog", 0, _catalog),
    "bind_again": ("bind", 1, _bind),
    "history": ("history", 0, _history),
    "note_turn_start": ("note_turn_start", 0, _note),
    "emit_user": ("emit_user", 0, _emit_user),
    "emit_started": ("emit_started", 0, _emit_started),
    "emit_status": ("emit_status", 0, _emit_status),
    "lead_prepare": ("lead_prepare", 0, _lead_prepare),
    "language": ("person_language", 0, _language),
    "plain_chat": ("plain_chat", 0, _plain),
    "restore": ("restore", 0, _restore),
    "command": ("command", 0, _command),
}


def _normal(value: Any) -> Any:
    if isinstance(value, (tuple, list)):
        return [_normal(v) for v in value]
    if isinstance(value, dict):
        return {k: _normal(v) for k, v in value.items()}
    return value


async def _settle() -> list[str]:
    await asyncio.sleep(0.05)
    me = asyncio.current_task()
    return sorted(
        (t.get_name().split("-")[0] + "-" + t.get_name().split("-")[1])
        if t.get_name().startswith("agent-chat-")
        else "other"
        for t in asyncio.all_tasks()
        if t is not me and not t.done()
    )


def _leftovers(rig: Rig, session_id: str, reservation: Any) -> list[Any]:
    return [
        "state",
        sorted(rig.svc._preparing),
        sorted(rig.svc._running),
        chat_is_read_only(session_id),
        reservation.ready.is_set() if reservation is not None else None,
        rig.stored(session_id) and [e["kind"] for e in rig.stored(session_id)],
    ]


async def run_send_case(rig: Rig, name: str, mode: str) -> list[Any]:
    point, skip, setup = SEND_CASES[name]
    session, text, kw = setup(rig)
    sid = session.session_id
    if mode == "cancel":
        reached = rig.arm(point, skip)
    else:
        rig.fail[point] = RuntimeError("boom")
        rig._loop = asyncio.get_running_loop()
    task = asyncio.create_task(rig.svc.send(sid, text, **kw), name="caller")
    reservation: Any = None
    if mode == "cancel":
        await asyncio.wait_for(reached.wait(), 5)
        reservation = rig.svc._preparing.get(sid) or rig.svc._running.get(sid)
        task.cancel()
        rig.release.set()
    await asyncio.wait({task}, timeout=5)
    if task.cancelled():
        outcome: Any = ["cancelled"]
    elif task.exception() is not None:
        exc = task.exception()
        outcome = ["raised", type(exc).__name__, str(exc)]
    else:
        outcome = ["returned", bool(task.result())]
    still = await _settle()
    run = rig.svc._running.get(sid)
    if run is not None and run.task is not None and not run.task.done():
        run.task.cancel()
    return _normal([outcome, *rig.journal, _leftovers(rig, sid, reservation), still])


@pytest.mark.parametrize("mode", ["fail", "cancel"])
@pytest.mark.parametrize("name", sorted(SEND_CASES))
async def test_send_fails_or_is_cancelled_at_every_await_the_same_way(
    rig: Rig, name: str, mode: str
) -> None:
    result = await run_send_case(rig, name, mode)
    assert result == EXPECTED[f"send/{name}/{mode}"]


# ----------------------------------------------------------------- inside the turn task


async def _task_agent(rig: Rig) -> tuple[Any, dict[str, Any]]:
    rig.cli_installed = True
    return rig.session("agent", session_id="chat-1"), {}


async def _task_run(rig: Rig) -> tuple[Any, dict[str, Any]]:
    return await _task_agent(rig)


async def _task_next_prompt(rig: Rig) -> tuple[Any, dict[str, Any]]:
    rig.next_prompts = ["again", None]
    return rig.session("society", provider="openai", session_id="society:scout"), {}


async def _task_stop_browser(rig: Rig) -> tuple[Any, dict[str, Any]]:
    return rig.session("jarvis", provider="openai", session_id="chat-1"), {}


async def _task_kit_done(rig: Rig) -> tuple[Any, dict[str, Any]]:
    return await _task_agent(rig)


async def _task_open_prompts(rig: Rig) -> tuple[Any, dict[str, Any]]:
    return await _task_agent(rig)


async def _task_controls(rig: Rig) -> tuple[Any, dict[str, Any]]:
    rig.controls()
    return await _task_agent(rig)


TASK_CASES: dict[str, tuple[str, Callable[[Rig], Awaitable[tuple[Any, dict[str, Any]]]]]] = {
    "run": ("run", _task_run),
    "next_prompt": ("next_prompt", _task_next_prompt),
    "stop_browser": ("stop_browser", _task_stop_browser),
    "kit_done": ("kit_done", _task_kit_done),
    "open_prompts": ("open_prompts", _task_open_prompts),
    "controls_done": ("controls_done", _task_controls),
}


async def run_task_case(rig: Rig, name: str, mode: str) -> list[Any]:
    point, setup = TASK_CASES[name]
    session, kw = await setup(rig)
    sid = session.session_id
    if mode == "cancel":
        reached = rig.arm(point)
    else:
        rig.fail[point] = RuntimeError("boom")
    await rig.svc.send(sid, "hello", **kw)
    run = rig.svc._running[sid]
    assert run.task is not None
    if mode == "cancel":
        await asyncio.wait_for(reached.wait(), 5)
        run.task.cancel()
    await asyncio.wait({run.task}, timeout=5)
    if run.task.cancelled():
        outcome: Any = ["cancelled"]
    elif run.task.exception() is not None:
        exc = run.task.exception()
        outcome = ["raised", type(exc).__name__, str(exc)]
    else:
        outcome = ["returned"]
    still = await _settle()
    return _normal([outcome, *rig.journal, _leftovers(rig, sid, run), still])


@pytest.mark.parametrize("mode", ["fail", "cancel"])
@pytest.mark.parametrize("name", sorted(TASK_CASES))
async def test_the_turn_task_fails_or_is_cancelled_at_every_await_the_same_way(
    rig: Rig, name: str, mode: str
) -> None:
    result = await run_task_case(rig, name, mode)
    assert result == EXPECTED[f"task/{name}/{mode}"]


# ----------------------------------------------------------------- the task cannot start


async def test_a_turn_task_that_cannot_be_created_frees_the_seat_and_surfaces_the_error(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _agent(rig)
    sid = session.session_id
    real = asyncio.create_task

    def create_task(coro: Any, **kw: Any) -> Any:
        if str(kw.get("name", "")).startswith("agent-chat-"):
            coro.close()
            raise RuntimeError("no task")
        return real(coro, **kw)

    monkeypatch.setattr(asyncio, "create_task", create_task)
    with pytest.raises(RuntimeError, match="no task"):
        await rig.svc.send(sid, "hello")
    assert not rig.svc._running and not rig.svc._preparing
    assert rig.kinds(sid) == ["user_message", "turn_started"]
    assert rig.calls == []


async def test_the_same_internal_message_sent_twice_starts_one_turn(rig: Rig) -> None:
    rig.cli_installed = True
    session = rig.session("society", session_id="society:scout")
    sid = session.session_id
    first = await rig.turn(session, "hi", incoming=_incoming(), direct_user=False)
    again = await rig.svc.send(sid, "hi", incoming=_incoming(), direct_user=False)
    assert again == first and len(rig.calls) == 1
    assert rig.kinds(sid).count("turn_started") == 1


async def test_two_sends_to_one_session_leave_one_reservation_whatever_the_order(
    rig: Rig,
) -> None:
    rig.cli_installed = True
    rig.hold = asyncio.Event()
    session = _agent(rig)
    sid = session.session_id
    results = await asyncio.gather(
        *(rig.svc.send(sid, f"m{n}") for n in range(5)), return_exceptions=True
    )
    assert sum(isinstance(r, str) for r in results) == 1
    assert all(isinstance(r, SessionBusy) for r in results if not isinstance(r, str))
    assert not rig.svc._preparing and list(rig.svc._running) == [sid]
    rig.hold.set()
    await rig.svc._running[sid].task
    assert len(rig.calls) == 1 and svc_mod is not None
