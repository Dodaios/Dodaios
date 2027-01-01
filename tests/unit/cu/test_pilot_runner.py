"""Pilot runs through the direct computer, one receipted mutation per response."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.core.events import CUControlEnded, CUControlStarted
from dodaios.core.nelson_receipts import ReceiptLedger
from dodaios.cu.direct import DirectComputer
from dodaios.cu.pilot import PilotRunner
from dodaios.harness.computer_use_context import cancel_active_cu, register_active_cu_token
from tests.fakes.fake_computer import (
    FakeActuator,
    FakeBus,
    FakeForeground,
    FakeFrame,
    FakeScreen,
    probes,
)

SCOPE = "home"
SESSION = "pilot-1"


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("dodaios.cu.geometry.list_monitors", lambda: [])
    register_active_cu_token(None)
    yield
    register_active_cu_token(None)


async def _no_wait(seconds: float) -> None:
    if seconds >= 5:
        await asyncio.Event().wait()


class Model:
    """A model response delivered in chunks; records how much was read."""

    def __init__(self, *lines: dict[str, Any] | str, chunk: int = 7) -> None:
        data = "".join(
            (line if isinstance(line, str) else json.dumps(line)) + "\n" for line in lines
        ).encode()
        self.chunks = [data[i : i + chunk] for i in range(0, len(data), chunk)]
        self.read = 0
        self.closed = False

    def __aiter__(self) -> AsyncIterator[bytes]:
        return self._gen()

    async def _gen(self) -> AsyncIterator[bytes]:
        try:
            for part in self.chunks:
                self.read += 1
                yield part
        finally:
            self.closed = True


def _setup(tmp_path: Path, *, enabled: bool = True, actuator: Any = None, **computer_kw: Any):
    actuator = actuator or FakeActuator()
    foreground = FakeForeground()
    computer = DirectComputer(
        probes=computer_kw.pop("probes", probes()),
        capture=FakeScreen(FakeFrame(shade=0), FakeFrame(shade=90)),
        actuator=lambda: actuator,
        foreground=foreground,
        config=lambda: SimpleNamespace(enabled=True),
        desktop_lock=lambda: None,
        sleep=_no_wait,
    )
    ledger = ReceiptLedger(tmp_path / "receipts.sqlite3")
    generation = ledger.activate(SCOPE, SESSION)
    runner = PilotRunner(computer, ledger, scope=SCOPE, enabled=lambda: enabled)
    return SimpleNamespace(
        runner=runner, computer=computer, ledger=ledger, generation=generation,
        actuator=actuator, foreground=foreground,
    )


async def _frame(env: SimpleNamespace) -> str:
    shot = await env.computer.run("s1", {"steps": [{"action": "screenshot"}]})
    return shot["frame"]["frame_id"]


async def _pilot(env: SimpleNamespace, model: Model, frame_id: str, turn: str = "t1", **kw: Any):
    return await env.runner.run(
        owner="s1", session=SESSION, generation=kw.pop("generation", env.generation),
        turn_id=turn, chunks=model, frame_id=frame_id, **kw,
    )


CLICK = {"action": "click", "x": 5, "y": 5}


@pytest.mark.asyncio
async def test_off_by_default_reads_and_presses_nothing(tmp_path: Path) -> None:
    env = _setup(tmp_path, enabled=False)
    model = Model(CLICK)

    result = await _pilot(env, model, "")

    assert result["blocked"] == "pilot_disabled"
    assert model.read == 0
    assert env.actuator.events == []


@pytest.mark.asyncio
async def test_the_first_mutation_runs_at_once_and_the_rest_is_dropped(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    frame_id = await _frame(env)
    model = Model(CLICK, {"action": "type", "text": "planned on the old screen"}, chunk=4)

    result = await _pilot(env, model, frame_id)

    assert result["success"] is True
    assert result["receipt"] == "VERIFIED"
    assert result["replan"] is True
    assert [event[0] for event in env.actuator.events] == ["click"]
    assert result["frame"]["frame_id"] != frame_id
    assert "_image" in result
    assert model.read < len(model.chunks)
    assert model.closed


@pytest.mark.asyncio
async def test_a_retried_turn_is_not_pressed_twice(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    frame_id = await _frame(env)
    await _pilot(env, Model(CLICK), frame_id)

    again = await _pilot(env, Model(CLICK), frame_id)

    assert again["replayed"] is True
    assert again["receipt"] == "VERIFIED"
    assert len(env.actuator.events) == 1


@pytest.mark.asyncio
async def test_the_same_turn_with_another_action_is_rejected(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    frame_id = await _frame(env)
    await _pilot(env, Model(CLICK), frame_id)

    changed = await _pilot(env, Model({"action": "click", "x": 9, "y": 9}), frame_id)

    assert changed["success"] is False
    assert changed["error_code"] == "operation_conflict"
    assert len(env.actuator.events) == 1


@pytest.mark.asyncio
async def test_a_stale_frame_presses_nothing_and_is_denied(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    old = await _frame(env)
    await _frame(env)

    result = await _pilot(env, Model(CLICK), old)

    assert result["success"] is False
    assert result["receipt"] == "DENIED"
    assert env.actuator.events == []
    assert "_image" in result


@pytest.mark.asyncio
async def test_a_focus_change_presses_nothing(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    frame_id = await _frame(env)
    env.foreground.signature = ("handle", 2, (0, 0, 800, 600))

    result = await _pilot(env, Model(CLICK), frame_id)

    assert result["receipt"] == "DENIED"
    assert env.actuator.events == []


@pytest.mark.asyncio
async def test_a_failure_during_input_is_uncertain(tmp_path: Path) -> None:
    class Refusing(FakeActuator):
        def type_text(self, text: str, *, delay_s: float = 0.02) -> None:
            raise OSError("SendInput injected 3 of 10 events")

    env = _setup(tmp_path, actuator=Refusing())
    frame_id = await _frame(env)

    result = await _pilot(env, Model({"action": "type", "text": "hello"}), frame_id)

    assert result["success"] is False
    assert result["receipt"] == "UNCERTAIN"


@pytest.mark.asyncio
async def test_after_a_crash_the_dispatched_action_is_not_replayed(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    frame_id = await _frame(env)
    original = env.runner.digest(_step(CLICK), frame_id)
    env.ledger.reserve(SCOPE, SESSION, "t1", original, env.generation)
    env.ledger.claim(SCOPE, SESSION, "t1", env.generation)
    env.ledger.recover()

    result = await _pilot(env, Model(CLICK), frame_id)

    assert result["receipt"] == "UNCERTAIN"
    assert result["replayed"] is True
    assert env.actuator.events == []


@pytest.mark.asyncio
async def test_a_cancelled_session_presses_nothing(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    frame_id = await _frame(env)
    env.ledger.cancel(SCOPE, SESSION, env.generation)

    result = await _pilot(env, Model(CLICK), frame_id)

    assert result["success"] is False
    assert result["error_code"] == "inactive_generation"
    assert env.actuator.events == []


@pytest.mark.asyncio
async def test_stop_cancels_a_pending_model_stream_before_dispatch(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    frame_id = await _frame(env)
    started = asyncio.Event()

    async def stalled_model() -> AsyncIterator[bytes]:
        started.set()
        await asyncio.Event().wait()
        yield b'{"action":"key","keys":"enter"}\n'

    waiting = asyncio.create_task(_pilot(env, stalled_model(), frame_id))
    await asyncio.wait_for(started.wait(), 1)
    assert cancel_active_cu("user_stop", suppress_new=False)

    result = await asyncio.wait_for(waiting, 1)
    assert result["stopped"] is True
    assert env.actuator.events == []
    assert not cancel_active_cu("late_stop", suppress_new=False)
    late = await _pilot(env, Model({"action": "key", "keys": "enter"}), frame_id)
    assert late["error_code"] == "inactive_generation"
    assert env.actuator.events == []


@pytest.mark.asyncio
async def test_stop_after_dispatch_reports_uncertain_effect(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    frame_id = await _frame(env)
    original = env.computer._with_frame

    async def stop_before_verification(*args, **kwargs):
        assert cancel_active_cu("user_stop", suppress_new=False)
        return await original(*args, **kwargs)

    env.computer._with_frame = stop_before_verification
    result = await _pilot(env, Model({"action": "key", "keys": "enter"}), frame_id)

    assert env.actuator.events == [("key", ("enter",))]
    assert result["stopped"] is True
    assert result["receipt"] == "UNCERTAIN"


@pytest.mark.asyncio
async def test_stream_arms_and_releases_the_existing_escape_indicator(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    frame_id = await _frame(env)
    bus = FakeBus()
    started = asyncio.Event()

    async def stalled_model() -> AsyncIterator[bytes]:
        started.set()
        await asyncio.Event().wait()
        yield b'{"action":"key","keys":"enter"}\n'

    waiting = asyncio.create_task(_pilot(env, stalled_model(), frame_id, bus=bus))
    await asyncio.wait_for(started.wait(), 1)
    assert any(isinstance(event, CUControlStarted) for event in bus.events)
    assert cancel_active_cu("user_escape", suppress_new=False)
    await asyncio.wait_for(waiting, 1)
    assert any(isinstance(event, CUControlEnded) for event in bus.events)


@pytest.mark.asyncio
async def test_a_malformed_line_runs_nothing(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    frame_id = await _frame(env)

    result = await _pilot(env, Model('{"action": "click", "x": 5, "y": 5, "eval": 1}'), frame_id)

    assert result["success"] is False
    assert result["error_code"] == "invalid_envelope"
    assert env.actuator.events == []


@pytest.mark.asyncio
async def test_a_wait_ends_the_response_before_any_mutation(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    frame_id = await _frame(env)

    result = await _pilot(env, Model({"action": "wait", "seconds": 1}, CLICK), frame_id)

    assert result["success"] is True
    assert result["replan"] is True
    assert "receipt" not in result
    assert env.actuator.events == []


@pytest.mark.asyncio
async def test_looking_only_returns_a_fresh_screen(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    frame_id = await _frame(env)

    result = await _pilot(env, Model({"action": "screenshot"}, {"action": "finish"}), frame_id)

    assert result["success"] is True
    assert result["finished"] is True
    assert "_image" in result
    assert env.actuator.events == []


@pytest.mark.asyncio
async def test_a_headless_host_is_blocked_before_dispatch(tmp_path: Path) -> None:
    env = _setup(tmp_path, probes=probes(platform="linux", display=False))

    result = await _pilot(env, Model(CLICK), "f1")

    assert result["blocked"] == "headless"
    assert result["receipt"] == "DENIED"
    assert env.actuator.events == []


def _step(item: dict[str, Any]):
    from dodaios.cu.direct import parse_steps

    (step,) = parse_steps({"steps": [item]})
    return step
