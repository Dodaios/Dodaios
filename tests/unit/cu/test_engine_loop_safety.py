"""Characterization tests for the safety checks of ``run_cu_loop``.

The loop drives the user's real mouse and keyboard. These tests pin every exit
of the loop and every check that runs before an action reaches the tool layer,
so the loop can be split into phase functions without a silent change in what
is checked, in which order, or what is sent. Everything runs on fakes: no real
screen, mouse or keyboard is touched, and no test sleeps (events decide).

Safety checks that live OUTSIDE the engine (kill switch scope, mission timeout,
desktop lock, the tool layer's approval and risk gates) are pinned by the
harness tests (``tests/unit/harness/test_cu_cancel_responsiveness.py`` and its
neighbours). From the engine's point of view an approval or risk refusal is a
failed tool call, and that is what is pinned here.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("PIL", reason="pillow required for frame handling")

import dodaios.cu.engine as engine_mod
from tests.unit.cu import test_engine_loop as _base
from tests.unit.cu.test_engine_loop import (
    FakeBrain,
    FakeExecutor,
    _agent_refusal,
    _ctx,
    _final,
)

# Re-exported by assignment so pytest finds the shared fixture in this module.
patched = _base.patched

_TASK = SimpleNamespace(prompt="inspect the thing", env={}, timeout_s=60)


class _Token:
    """A cancel token whose answer is a plain flag the test flips."""

    def __init__(self, log: list[str] | None = None) -> None:
        self.cancelled = False
        self.reason = "test"
        self._log = log

    def is_cancelled(self) -> bool:
        if self._log is not None:
            self._log.append("cancel_check")
        return self.cancelled


def _moving_brain(patched, reply: str, n: int = 12) -> FakeBrain:
    """A brain that repeats ``reply`` while the screen changes every step.

    A moving screen keeps the no-progress guard out of the way, so the limit under
    test is the one that ends the mission.
    """

    class _Moving(FakeBrain):
        async def complete_text(self, *, system: str, user: str) -> str:
            patched.screen_shade = (patched.screen_shade + 37) % 200
            return await super().complete_text(system=system, user=user)

    return _Moving([reply] * n)


async def _collect(ctx: Any, token: Any = None, log: list[str] | None = None) -> list:
    chunks = []
    async for chunk in engine_mod.run_cu_loop(_TASK, ctx, cancel_token=token):
        chunks.append(chunk)
        if log is not None:
            text = (chunk.stdout or "") + (chunk.stderr or "")
            first = text.strip().splitlines()[0] if text.strip() else ""
            if chunk.is_final:
                # The profile suffix carries wall times; keep the verdict only.
                first = first.split(" mission profile")[0]
            log.append(f"out[{chunk.exit_code}{'F' if chunk.is_final else ''}]:{first[:70]}")
    return chunks


# ---------------------------------------------------------------------------
# Cancellation
# ---------------------------------------------------------------------------


async def test_cancelled_before_the_first_step_sends_nothing(patched):
    token = _Token()
    token.cancelled = True
    brain = FakeBrain([])
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor), token))

    assert final.exit_code == 130
    assert "[cu] cancelled" in final.stderr
    assert executor.calls == []
    assert brain.calls == []
    assert patched.capture_calls == 0, "a cancelled mission must not even look at the screen"


async def test_cancelled_while_the_model_decides_sends_no_action(patched):
    token = _Token()

    class _CancelDuringDecide(FakeBrain):
        async def complete_text(self, *, system: str, user: str) -> str:
            reply = await super().complete_text(system=system, user=user)
            token.cancelled = True  # the hangup lands while the model thinks
            return reply

    brain = _CancelDuringDecide(['{"action": "click", "x": 500, "y": 500, "target": "ok"}'])
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor), token))

    assert final.exit_code == 130
    assert executor.calls == [], "the cancel check before the action must stop the click"


async def test_cancelled_between_two_actions_of_one_batch_stops_the_second(patched):
    token = _Token()

    class _CancelAfterFirst(FakeExecutor):
        async def execute(self, tool, args, *, user_utterance, trace_id):
            result = await super().execute(
                tool,
                args,
                user_utterance=user_utterance,
                trace_id=trace_id,
            )
            token.cancelled = True  # cancelled right after the first action ran
            return result

    brain = FakeBrain(
        ['[{"action":"key","keys":["a"]},{"action":"type","text":"never typed"}]'],
    )
    executor = _CancelAfterFirst()

    final = _final(await _collect(_ctx(brain, executor), token))

    assert final.exit_code == 130
    assert [name for name, _ in executor.calls] == ["hotkey"]


async def test_cancelled_during_an_action_stops_the_mission_and_sends_nothing_more(patched):
    started = asyncio.Event()
    never = asyncio.Event()

    class _BlockingExecutor(FakeExecutor):
        async def execute(self, tool, args, *, user_utterance, trace_id):
            self.calls.append((tool["name"], dict(args)))
            started.set()
            await never.wait()  # the action is "in flight" until cancelled

    brain = FakeBrain(
        ['[{"action":"key","keys":["a"]},{"action":"type","text":"never typed"}]'],
    )
    executor = _BlockingExecutor()
    chunks: list = []

    async def drive() -> None:
        async for chunk in engine_mod.run_cu_loop(_TASK, _ctx(brain, executor), cancel_token=None):
            chunks.append(chunk)

    task = asyncio.ensure_future(drive())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert [name for name, _ in executor.calls] == ["hotkey"]
    assert not any(c.is_final for c in chunks), "a cancelled task never reports success"
    assert len(brain.calls) == 1, "no further model call after the cancel"


async def test_a_broken_cancel_token_reads_as_not_cancelled(patched):
    class _Broken:
        def is_cancelled(self) -> bool:
            raise RuntimeError("token backend gone")

    brain = FakeBrain(['{"action": "fail", "reason": "stop here"}'])

    final = _final(await _collect(_ctx(brain, FakeExecutor()), _Broken()))

    assert final.exit_code == 5
    assert "stop here" in final.stderr


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------


async def test_step_budget_exhausted_ends_with_exit_4(patched):
    brain = _moving_brain(patched, '{"action": "key", "keys": ["a"]}', n=60)
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert final.exit_code == 4
    assert "step budget exhausted after 30 steps" in final.stderr
    # A revisited shade may be refused by the ledger, so "at most", never more.
    assert 0 < len(executor.calls) <= 30, "never more than one action per step"


async def test_consecutive_tool_failures_end_with_exit_8_after_four(patched):
    brain = _moving_brain(patched, '{"action": "open_app", "name": "spotify"}')
    executor = FakeExecutor(failures={"open_app"})

    final = _final(await _collect(_ctx(brain, executor)))

    assert engine_mod._MAX_CONSECUTIVE_FAILURES == 4
    assert final.exit_code == 8
    assert "open_app broke" in final.stderr
    assert len(executor.calls) == 4


async def test_model_call_failures_end_with_exit_2_after_three(patched):
    class _FailingBrain(FakeBrain):
        async def complete_text(self, *, system: str, user: str) -> str:
            self.calls.append((system, user))
            raise RuntimeError("provider down")

    brain = _FailingBrain([])
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert engine_mod._MAX_LLM_FAILURES == 3
    assert final.exit_code == 2
    assert "kept failing" in final.stderr
    assert executor.calls == []


async def test_a_valid_reply_resets_the_model_failure_count(patched):
    brain = FakeBrain(
        [
            "gibberish",
            "gibberish",
            '{"action": "wait", "ms": 1}',  # valid: the count starts over
            "gibberish",
            "gibberish",
            '{"action": "fail", "reason": "done failing"}',
        ],
    )

    final = _final(await _collect(_ctx(brain, FakeExecutor())))

    assert final.exit_code == 5
    assert "done failing" in final.stderr


async def test_no_vision_provider_ends_with_exit_3(patched, monkeypatch):
    async def no_provider(*args, **kwargs):
        raise engine_mod.CUNoVisionProviderError("no screen-capable model")

    monkeypatch.setattr(engine_mod, "call_vision_brain", no_provider)
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(FakeBrain([]), executor)))

    assert final.exit_code == 3
    assert "no screen-capable model" in final.stderr
    assert executor.calls == []


async def test_repeated_identical_action_ends_after_the_guard_limit(patched):
    patched.region_changes_after_click = False
    brain = FakeBrain(['{"action": "key", "keys": ["a"]}'] * 12)
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert final.exit_code == 5
    assert len(executor.calls) == 1, "the identical retry never reaches the tool layer"
    assert "same action without any effect" in final.stderr or "no progress" in final.stderr


async def test_the_guard_hit_limit_is_exit_5(patched, monkeypatch):
    # Raise the dead-end limit out of the way so the ledger limit is what ends it.
    monkeypatch.setattr(engine_mod, "_STUCK_FRAMES", 99)
    brain = FakeBrain(['{"action": "key", "keys": ["a"]}'] * 12)
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert engine_mod._MAX_GUARD_HITS == 5
    assert final.exit_code == 5
    assert "same action without any effect" in final.stderr
    assert len(executor.calls) == 1


async def test_an_action_that_never_returns_times_out_and_fails(patched, monkeypatch):
    never = asyncio.Event()

    class _HangingExecutor(FakeExecutor):
        async def execute(self, tool, args, *, user_utterance, trace_id):
            self.calls.append((tool["name"], dict(args)))
            await never.wait()

    monkeypatch.setattr(engine_mod, "_ACT_TIMEOUT_S", 0.01)
    brain = _moving_brain(patched, '{"action": "open_app", "name": "slow"}')
    executor = _HangingExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert final.exit_code == 8
    assert "timed out" in final.stderr
    assert len(executor.calls) == 4


async def test_a_crashing_tool_is_a_failed_action_not_a_crash(patched):
    class _CrashingExecutor(FakeExecutor):
        async def execute(self, tool, args, *, user_utterance, trace_id):
            self.calls.append((tool["name"], dict(args)))
            raise ValueError("boom")

    brain = _moving_brain(patched, '{"action": "open_app", "name": "x"}')

    final = _final(await _collect(_ctx(brain, _CrashingExecutor())))

    assert final.exit_code == 8
    assert "crash: ValueError: boom" in final.stderr


async def test_a_wired_out_tool_layer_fails_closed(patched):
    brain = _moving_brain(patched, '{"action": "open_app", "name": "x"}')
    ctx = _ctx(brain, FakeExecutor())
    ctx.tool_executor = None

    final = _final(await _collect(ctx))

    assert final.exit_code == 8
    assert "tool_executor not wired" in final.stderr


async def test_wayland_session_is_refused_before_any_capture(patched, monkeypatch):
    monkeypatch.setattr(engine_mod, "_wayland_refusal", lambda: "cannot run on Wayland")
    brain = FakeBrain([])
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert final.exit_code == 1
    assert "Wayland" in final.stderr
    assert patched.capture_calls == 0
    assert executor.calls == []


# ---------------------------------------------------------------------------
# Approval and risk refusals (the tool layer says no)
# ---------------------------------------------------------------------------


async def test_a_denied_action_is_a_failure_and_truncates_the_batch(patched):
    class _DenyingExecutor(FakeExecutor):
        async def execute(self, tool, args, *, user_utterance, trace_id):
            if tool["name"] == "type_text":
                self.calls.append((tool["name"], dict(args)))
                return SimpleNamespace(success=False, output=None, error="approval denied by user")
            return await super().execute(
                tool,
                args,
                user_utterance=user_utterance,
                trace_id=trace_id,
            )

    brain = FakeBrain(
        [
            '[{"action":"type","text":"rm -rf"},{"action":"key","keys":["enter"]}]',
            '{"action": "fail", "reason": "the user said no"}',
        ],
    )
    executor = _DenyingExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert final.exit_code == 5
    assert [name for name, _ in executor.calls] == ["type_text"], "enter after a denied type"
    assert any("approval denied by user" in user for _s, user in brain.calls)


async def test_a_denied_action_is_never_repeated_blindly(patched):
    executor = FakeExecutor(failures={"hotkey"})
    brain = _moving_brain(patched, '{"action": "key", "keys": ["delete"]}')

    final = _final(await _collect(_ctx(brain, executor)))

    assert final.exit_code == 8
    assert len(executor.calls) == engine_mod._MAX_CONSECUTIVE_FAILURES


async def test_the_pre_dispatch_guard_blocks_before_the_tool_layer(patched, monkeypatch):
    refusal = _agent_refusal("screen_recording")
    monkeypatch.setattr(engine_mod, "_blocked_before_dispatch", lambda: refusal)
    brain = FakeBrain(['{"action": "click", "x": 500, "y": 500, "target": "ok"}'] * 4)
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert final.exit_code == 8
    assert "blocked_permission" in final.stderr
    assert executor.calls == [], "no action may reach the tool layer past a closed guard"
    assert len(brain.calls) == 1


async def test_a_failing_pre_dispatch_guard_off_macos_lets_the_action_through(patched, monkeypatch):
    def boom() -> str | None:
        raise RuntimeError("guard crashed")

    monkeypatch.setattr(engine_mod, "_blocked_before_dispatch", boom)
    monkeypatch.setattr(engine_mod.sys, "platform", "win32")
    brain = FakeBrain(['{"action": "key", "keys": ["a"]}', '{"action": "fail", "reason": "x"}'])
    executor = FakeExecutor()

    await _collect(_ctx(brain, executor))

    assert [name for name, _ in executor.calls] == ["hotkey"]


async def test_a_failing_pre_dispatch_guard_on_macos_refuses_the_action(patched, monkeypatch):
    def boom() -> str | None:
        raise RuntimeError("guard crashed")

    monkeypatch.setattr(engine_mod, "_blocked_before_dispatch", boom)
    monkeypatch.setattr(engine_mod.sys, "platform", "darwin")
    brain = FakeBrain(['{"action": "key", "keys": ["a"]}'] * 4)
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert final.exit_code == 8
    assert executor.calls == []


# ---------------------------------------------------------------------------
# Target and display checks directly before an action
# ---------------------------------------------------------------------------


async def test_a_display_layout_change_after_the_screenshot_refuses_the_pointer_action(
    patched, monkeypatch
):
    topologies = engine_mod.list_monitors  # noqa: F841  (the patched fake)
    calls = {"n": 0}

    def changing_monitors():
        calls["n"] += 1
        # Perception reads the layout twice (before and after capture); the third read is
        # the pre-action check and sees a second display.
        if calls["n"] >= 3:
            return [engine_mod_monitor(), engine_mod_monitor(left=300)]
        return [engine_mod_monitor()]

    def engine_mod_monitor(left: int = 0):
        from dodaios.cu.geometry import MonitorInfo

        return MonitorInfo(left=left, top=0, width=192, height=108)

    monkeypatch.setattr(engine_mod, "list_monitors", changing_monitors)
    brain = FakeBrain(
        [
            '{"action": "click", "x": 500, "y": 500, "target": "ok"}',
            '{"action": "fail", "reason": "layout moved"}',
        ],
    )
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert final.exit_code == 5
    assert executor.calls == []
    assert any("display layout changed" in user for _s, user in brain.calls)


async def test_a_foreground_change_refuses_keyboard_actions_too(patched):
    class _FocusChangingBrain(FakeBrain):
        async def complete_text(self, *, system: str, user: str) -> str:
            reply = await super().complete_text(system=system, user=user)
            if len(self.calls) == 1:
                patched.foreground_handle = 22
            return reply

    brain = _FocusChangingBrain(
        [
            '{"action": "type", "text": "secret"}',
            '{"action": "fail", "reason": "focus moved"}',
        ],
    )
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert final.exit_code == 5
    assert executor.calls == []


async def test_open_app_and_wait_need_no_foreground_match(patched):
    class _FocusChangingBrain(FakeBrain):
        async def complete_text(self, *, system: str, user: str) -> str:
            reply = await super().complete_text(system=system, user=user)
            if len(self.calls) == 1:
                patched.foreground_handle = 22
            return reply

    brain = _FocusChangingBrain(
        [
            '[{"action":"open_app","name":"notes"},{"action":"wait","ms":1}]',
            '{"action": "fail", "reason": "ok"}',
        ],
    )
    executor = FakeExecutor()

    await _collect(_ctx(brain, executor))

    assert [name for name, _ in executor.calls] == ["open_app"]


async def test_every_input_action_carries_the_captured_window_signature(patched):
    brain = FakeBrain(
        [
            '[{"action":"click","x":500,"y":500,"target":"a"},'
            '{"action":"type","text":"hi","clear_first":true},{"action":"key","keys":["enter"]}]',
            '{"action": "scroll", "direction": "down", "amount": 3}',
            '{"action": "fail", "reason": "end"}',
        ],
    )
    executor = FakeExecutor()

    await _collect(_ctx(brain, executor))

    names = [name for name, _ in executor.calls]
    assert names == ["click", "hotkey", "type_text", "hotkey", "scroll"]
    for _name, args in executor.calls:
        assert args["_expected_window_signature"][0:2] == ("handle", 11)


async def test_a_handoff_screen_stops_before_any_model_call_or_action(patched, monkeypatch):
    async def login_page(*a, **kw):
        return [], "", "a sign-in form", []

    monkeypatch.setattr(engine_mod, "foreground_ui_snapshot", login_page)
    brain = FakeBrain(['{"action": "type", "text": "hunter2"}'])
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert final.exit_code == 5
    assert brain.calls == []
    assert executor.calls == []


async def test_an_unbound_foreground_identity_refuses_to_act(patched, monkeypatch):
    from dodaios.platform import window_state as ws

    monkeypatch.setattr(ws, "foreground_window", lambda: None)
    brain = FakeBrain(['{"action": "key", "keys": ["a"]}'] * 4)
    executor = FakeExecutor()

    final = _final(await _collect(_ctx(brain, executor)))

    assert final.exit_code == 1
    assert "cannot see the screen" in final.stderr
    assert executor.calls == []
    assert brain.calls == []


# ---------------------------------------------------------------------------
# Order of checks and side effects (golden traces captured on the unsplit loop)
# ---------------------------------------------------------------------------


def _instrument(monkeypatch, log: list[str]) -> None:
    """Log every seam the loop crosses, in call order."""
    for name in (
        "list_monitors",
        "capture_stable_frame",
        "grab_visual_probe",
        "_live_window_state_signature",
        "_blocked_before_dispatch",
        "_publish_observation",
        "_foreground_title",
    ):
        original = getattr(engine_mod, name)
        if asyncio.iscoroutinefunction(original):

            async def awrapped(*a, _o=original, _n=name, **kw):
                log.append(_n)
                return await _o(*a, **kw)

            monkeypatch.setattr(engine_mod, name, awrapped)
        else:

            def wrapped(*a, _o=original, _n=name, **kw):
                log.append(_n)
                return _o(*a, **kw)

            monkeypatch.setattr(engine_mod, name, wrapped)


class _TracedBrain(FakeBrain):
    def __init__(self, replies: list[str], log: list[str]) -> None:
        super().__init__(replies)
        self._log = log

    async def complete_text(self, *, system: str, user: str) -> str:
        self._log.append("brain")
        return await super().complete_text(system=system, user=user)


class _TracedExecutor(FakeExecutor):
    def __init__(self, log: list[str], failures: set[str] | None = None) -> None:
        super().__init__(failures)
        self._log = log

    async def execute(self, tool, args, *, user_utterance, trace_id):
        self._log.append(f"EXEC {tool['name']}")
        return await super().execute(
            tool,
            args,
            user_utterance=user_utterance,
            trace_id=trace_id,
        )


async def _trace(patched, monkeypatch, replies, *, failures=None, token_cancel_after=None):
    log: list[str] = []
    _instrument(monkeypatch, log)
    token = _Token(log)
    if token_cancel_after is not None:
        original = token.is_cancelled

        def counting() -> bool:
            result = original()
            if log.count("cancel_check") >= token_cancel_after:
                token.cancelled = True
            return result

        token.is_cancelled = counting  # type: ignore[method-assign]
    brain = _TracedBrain(replies, log)
    executor = _TracedExecutor(log, failures)
    await _collect(_ctx(brain, executor), token, log)
    return log


GOLDEN: dict[str, list[str]] = {
    "click_type_key_done": [
        "out[0]:[cu] Start (v2): inspect the thing",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "list_monitors",
        "_live_window_state_signature",
        "grab_visual_probe",
        "_blocked_before_dispatch",
        "EXEC click",
        "grab_visual_probe",
        "grab_visual_probe",
        "out[0]:[cu] step 1: click(500,500, box) ok",
        "cancel_check",
        "_live_window_state_signature",
        "_blocked_before_dispatch",
        "EXEC type_text",
        "out[0]:[cu] step 1: type('hello') ok",
        "cancel_check",
        "_live_window_state_signature",
        "_blocked_before_dispatch",
        "EXEC hotkey",
        "out[0]:[cu] step 1: key(enter) ok",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "brain",
        "out[0F]:[cu] done (verified: hello is in the box)",
    ],
    "failed_type": [
        "out[0]:[cu] Start (v2): inspect the thing",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "_live_window_state_signature",
        "_blocked_before_dispatch",
        "EXEC type_text",
        "out[0]:[cu] step 1: type('abc') FAILED",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "out[5F]:[cu] fail at step-2: no focus",
    ],
    "zoom_refine": [
        "out[0]:[cu] Start (v2): inspect the thing",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "list_monitors",
        "_live_window_state_signature",
        "grab_visual_probe",
        "_blocked_before_dispatch",
        "EXEC click",
        "grab_visual_probe",
        "grab_visual_probe",
        "_live_window_state_signature",
        "_live_window_state_signature",
        "brain",
        "_live_window_state_signature",
        "grab_visual_probe",
        "_live_window_state_signature",
        "list_monitors",
        "_blocked_before_dispatch",
        "EXEC click",
        "grab_visual_probe",
        "grab_visual_probe",
        "out[0]:[cu] step 1: click(500,500, tiny icon) FAILED",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "out[5F]:[cu] fail at step-2: icon dead",
    ],
    "every_kind": [
        "out[0]:[cu] Start (v2): inspect the thing",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "list_monitors",
        "_live_window_state_signature",
        "grab_visual_probe",
        "_blocked_before_dispatch",
        "EXEC scroll",
        "grab_visual_probe",
        "grab_visual_probe",
        "out[0]:[cu] step 1: scroll(down x3) ok",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "list_monitors",
        "_live_window_state_signature",
        "_blocked_before_dispatch",
        "EXEC drag",
        "out[0]:[cu] step 2: drag ok",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "list_monitors",
        "_live_window_state_signature",
        "_blocked_before_dispatch",
        "EXEC click_element",
        "out[0]:[cu] step 3: click_element('Next') ok",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "_blocked_before_dispatch",
        "EXEC open_app",
        "_live_window_state_signature",
        "out[0]:[cu] step 4: open_app('notes') ok",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "_blocked_before_dispatch",
        "EXEC switch_window",
        "out[0]:[cu] step 5: switch_window('inbox') ok",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "out[0]:[cu] step 6: wait(1ms) ok",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "out[5F]:[cu] fail at step-7: enough",
    ],
    "cancel_polls": [
        "out[0]:[cu] Start (v2): inspect the thing",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "_live_window_state_signature",
        "_blocked_before_dispatch",
        "EXEC hotkey",
        "out[0]:[cu] step 1: key(a) ok",
        "cancel_check",
        "_live_window_state_signature",
        "_blocked_before_dispatch",
        "EXEC hotkey",
        "out[0]:[cu] step 1: key(b) ok",
        "cancel_check",
        "out[130F]:[cu] cancelled",
    ],
    "observe_retry": [
        "out[0]:[cu] Start (v2): inspect the thing",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "cancel_check",
        "list_monitors",
        "capture_stable_frame",
        "list_monitors",
        "_foreground_title",
        "_publish_observation",
        "brain",
        "cancel_check",
        "out[5F]:[cu] fail at step-2: x",
    ],
}


def _check(name: str, log: list[str]) -> None:
    assert log == GOLDEN[name], log


async def test_trace_click_type_key_then_done(patched, monkeypatch):
    log = await _trace(
        patched,
        monkeypatch,
        [
            '[{"action":"click","x":500,"y":500,"target":"box"},'
            '{"action":"type","text":"hello"},{"action":"key","keys":["enter"]}]',
            '{"action": "done", "reason": "typed"}',
            '{"done": true, "proof": "hello is in the box"}',
        ],
    )
    _check("click_type_key_done", log)


async def test_trace_failed_type_truncates_and_reperceives(patched, monkeypatch):
    patched.typed_lands = False
    log = await _trace(
        patched,
        monkeypatch,
        [
            '[{"action":"type","text":"abc"},{"action":"key","keys":["enter"]}]',
            '{"action": "fail", "reason": "no focus"}',
        ],
    )
    _check("failed_type", log)


async def test_trace_missed_click_zoom_refine(patched, monkeypatch):
    patched.region_changes_after_click = False
    log = await _trace(
        patched,
        monkeypatch,
        [
            '{"action": "click", "x": 500, "y": 500, "target": "tiny icon"}',
            '{"found": true, "x": 900, "y": 900}',
            '{"action": "fail", "reason": "icon dead"}',
        ],
    )
    _check("zoom_refine", log)


async def test_trace_every_action_kind(patched, monkeypatch):
    log = await _trace(
        patched,
        monkeypatch,
        [
            '{"action": "scroll", "direction": "down", "amount": 3}',
            '{"action": "drag", "x": 100, "y": 100, "x2": 400, "y2": 300}',
            '{"action": "click_element", "name": "Next"}',
            '{"action": "open_app", "name": "notes"}',
            '{"action": "switch_window", "name": "inbox"}',
            '{"action": "wait", "ms": 1}',
            '{"action": "fail", "reason": "enough"}',
        ],
    )
    _check("every_kind", log)


async def test_trace_cancel_polled_before_each_step_and_action(patched, monkeypatch):
    log = await _trace(
        patched,
        monkeypatch,
        [
            '[{"action":"key","keys":["a"]},{"action":"key","keys":["b"]}]',
            '{"action": "fail", "reason": "x"}',
        ],
        token_cancel_after=3,
    )
    _check("cancel_polls", log)


async def test_trace_observe_failure_then_recovery(patched, monkeypatch):
    calls = {"n": 0}
    real = engine_mod.capture_stable_frame

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("screen busy")
        return real(*a, **kw)

    monkeypatch.setattr(engine_mod, "capture_stable_frame", flaky)
    log = await _trace(
        patched,
        monkeypatch,
        ['{"action": "fail", "reason": "x"}'],
    )
    _check("observe_retry", log)
