"""Characterization of ``ToolUseLoop.run``, phase by phase.

These tests pin what one tool-use turn does today: which requests the model
gets, in which order callbacks, events, log records and tool executions
happen, and what ends the turn. They were written against the single long
``run`` and must pass unchanged on the phase methods that replace it.

Everything runs against scripted fakes: a brain that yields deltas, an
executor that records its calls. No provider, tool, file or network is used.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any
from uuid import UUID, uuid4

import pytest

import dodaios.brain.tool_use_loop as mod
from dodaios.brain.iteration_budget import IterationBudget
from dodaios.brain.loop_control import LoopControl, VerifyOutcome, VerifyRequest
from dodaios.brain.tool_use_loop import ToolUseLoop
from dodaios.core.protocols import BrainDelta, BrainMessage, BrainRequest, ToolResult
from dodaios.safety.tool_executor import VOICE_CONFIRM_SENTINEL

LOGGER = "dodaios.brain.tool_use_loop"


class _Tool:
    schema: dict[str, Any] = {}
    description = "a tool"

    def __init__(self, name: str, **attrs: Any) -> None:
        self.name = name
        for key, value in attrs.items():
            setattr(self, key, value)


class _LogTap(logging.Handler):
    """Puts every record of the loop's logger into the shared event list."""

    def __init__(self, events: list[Any]) -> None:
        super().__init__(logging.DEBUG)
        self.events = events

    def emit(self, record: logging.LogRecord) -> None:
        self.events.append(f"log:{record.levelname}:{record.getMessage()}")


class _Brain:
    """Scripted provider. A script item is a list of deltas; inside it an
    exception is raised at that point and an ``asyncio.Event`` is awaited."""

    def __init__(self, events: list[Any], script: list[list[Any]]) -> None:
        self.events = events
        self.script = script
        self.requests: list[dict[str, Any]] = []

    async def complete(self, req: BrainRequest) -> AsyncIterator[BrainDelta]:
        n = len(self.requests)
        self.requests.append({
            "messages": [
                (m.role, copy.deepcopy(m.content), m.tool_call_id, m.name, len(m.images))
                for m in req.messages
            ],
            "tools": [t["name"] for t in req.tools],
            "system": req.system,
            "max_tokens": req.max_tokens,
            "effort": req.reasoning_effort,
        })
        self.events.append(f"brain:call{n + 1}")
        for item in self.script[min(n, len(self.script) - 1)]:
            if isinstance(item, BaseException):
                raise item
            if isinstance(item, asyncio.Event):
                await item.wait()
                continue
            self.events.append(f"brain:yield:{item.content or item.finish_reason or 'tool'}")
            yield item


class _Executor:
    def __init__(self, events: list[Any], results: dict[str, Any] | None = None) -> None:
        self.events = events
        self.results = results or {}
        self.calls: list[tuple[str, Any, dict[str, Any]]] = []
        self.denied: list[tuple[str, str]] = []

    async def execute(self, tool: Any, args: Any, **kw: Any) -> ToolResult:
        self.calls.append((tool.name, args, kw))
        self.events.append(f"exec:{tool.name}")
        outcome = self.results.get(tool.name)
        if outcome is None:
            return ToolResult(success=True, output=f"ok:{tool.name}")
        if isinstance(outcome, BaseException):
            raise outcome
        if callable(outcome):
            return await outcome()
        return outcome  # type: ignore[no-any-return]

    async def publish_guard_denied(self, tool_name: str, reason: str, trace_id: Any = None) -> None:
        self.denied.append((tool_name, reason))
        self.events.append(f"denied:{tool_name}:{reason}")


class _Rig:
    def __init__(
        self,
        script: list[list[Any]],
        tools: list[_Tool],
        results: dict[str, Any] | None = None,
        **loop_kwargs: Any,
    ) -> None:
        self.events: list[Any] = []
        self.brain = _Brain(self.events, script)
        self.executor = _Executor(self.events, results)
        self.tools = {t.name: t for t in tools}
        self.loop = ToolUseLoop(
            self.brain, self.tools, self.executor, **loop_kwargs  # type: ignore[arg-type]
        )
        self.tap = _LogTap(self.events)

    async def run(self, messages: list[BrainMessage] | None = None, **kw: Any) -> Any:
        logger = logging.getLogger(LOGGER)
        old_level = logger.level
        logger.setLevel(logging.DEBUG)
        logger.addHandler(self.tap)
        try:
            return await self.loop.run(messages if messages is not None else [], **kw)
        finally:
            logger.removeHandler(self.tap)
            logger.setLevel(old_level)

    def start(self, **kw: Any) -> asyncio.Task[Any]:
        return asyncio.ensure_future(self.run(**kw))


def _call(name: str, call_id: str, args: dict[str, Any] | None = None, **extra: Any) -> BrainDelta:
    return BrainDelta(tool_call={"id": call_id, "name": name, "input": args or {}, **extra})


def _text(text: str, **kw: Any) -> list[BrainDelta]:
    return [BrainDelta(content=text), BrainDelta(finish_reason="stop", **kw)]


def _tool_round(*calls: BrainDelta, text: str = "") -> list[BrainDelta]:
    head = [BrainDelta(content=text)] if text else []
    return [*head, *calls, BrainDelta(finish_reason="tool_use")]


def _logs(events: list[Any]) -> list[str]:
    return [e for e in events if isinstance(e, str) and e.startswith("log:")]


def _without_logs(events: list[Any]) -> list[Any]:
    return [e for e in events if not (isinstance(e, str) and e.startswith("log:"))]


async def _until(predicate: Callable[[], bool]) -> None:
    for _ in range(500):
        if predicate():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition never became true")


def _tool_msgs(request: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [m for m in request["messages"] if m[0] == "tool"]


def _payload(msg: tuple[Any, ...]) -> dict[str, Any]:
    return json.loads(msg[1][0]["content"])  # type: ignore[no-any-return]


# --------------------------------------------------------------------------
# Answers, rounds and the history sent to each model call
# --------------------------------------------------------------------------


async def test_answer_without_tools_orders_stream_callbacks_and_phases() -> None:
    phases: list[tuple[str, str]] = []
    rig: _Rig

    async def on_phase(phase: str, detail: str) -> None:
        phases.append((phase, detail))
        rig.events.append(f"phase:{phase}:{detail}")

    rig = _Rig(
        [[
            BrainDelta(content="Hel"),
            BrainDelta(content="lo"),
            BrainDelta(usage={"input_tokens": 10, "output_tokens": 3}, finish_reason="stop"),
        ]],
        [],
        loop_control=LoopControl(on_phase=on_phase),
    )
    caller_messages = [BrainMessage(role="user", content="hi")]

    out = await rig.run(
        caller_messages,
        text_consumer=lambda t: rig.events.append(f"consume:{t}"),
        on_progress=lambda: rig.events.append("progress"),
    )

    assert out.text == "Hello"
    assert out.finish_reason == "stop"
    assert out.usage == {"input_tokens": 10, "output_tokens": 3}
    assert out.tool_calls == [] and out.executed_tool_names == set()
    assert out.voice_confirm is None
    assert rig.events == [
        "phase:gather:round 1",
        "brain:call1",
        "brain:yield:Hel",
        "progress",
        "consume:Hel",
        "brain:yield:lo",
        "progress",
        "consume:lo",
        "brain:yield:stop",
        "progress",
        "progress",
    ]
    assert rig.loop._budget.turns_used == 1
    # The caller's list is never mutated; the loop works on its own copy.
    assert len(caller_messages) == 1
    assert rig.brain.requests[0]["messages"] == [("user", "hi", None, None, 0)]
    assert rig.brain.requests[0]["max_tokens"] == 32_768


async def test_one_tool_call_history_pairs_call_and_result_and_orders_effects() -> None:
    tid = uuid4()
    rig = _Rig(
        [
            _tool_round(_call("wiki", "c1", {"q": "x"}), text="Checking. "),
            [
                BrainDelta(content="Done."),
                BrainDelta(usage={"input_tokens": 7, "output_tokens": 2}, finish_reason="stop"),
            ],
        ],
        [_Tool("wiki")],
        tool_context={"k": "v"},
    )

    out = await rig.run(
        [BrainMessage(role="user", content="look it up")],
        trace_id=tid,
        user_utterance="look it up",
        voice_confirm=True,
        on_progress=lambda: rig.events.append("progress"),
    )

    assert out.text == "Checking. Done."
    assert out.finish_reason == "stop"
    assert out.usage == {"input_tokens": 7, "output_tokens": 2}
    assert out.tool_calls == [{"id": "c1", "name": "wiki", "input": {"q": "x"}}]
    assert out.executed_tool_names == {"wiki"}
    first, second = rig.brain.requests
    assert first["messages"] == [("user", "look it up", None, None, 0)]
    assert second["messages"] == [
        ("user", "look it up", None, None, 0),
        (
            "assistant",
            [
                {"type": "text", "text": "Checking. "},
                {"type": "tool_use", "id": "c1", "name": "wiki", "input": {"q": "x"}},
            ],
            None,
            None,
            0,
        ),
        (
            "tool",
            [{
                "type": "tool_result",
                "tool_use_id": "c1",
                "content": '{"success":true,"output":"ok:wiki","error":null}',
            }],
            "c1",
            "wiki",
            0,
        ),
    ]
    name, args, kw = rig.executor.calls[0]
    assert (name, args) == ("wiki", {"q": "x"})
    assert kw["trace_id"] == tid
    assert kw["user_utterance"] == "look it up"
    assert kw["rationale"] == "Checking. "
    assert kw["config_snapshot"]["k"] == "v"
    assert kw["config_snapshot"]["voice_confirm"] is True
    assert "output_language" in kw["config_snapshot"]
    # Without a text consumer there is no per-delta ping: one per round, one per tool.
    assert _without_logs(rig.events) == [
        "brain:call1",
        "brain:yield:Checking. ",
        "brain:yield:tool",
        "brain:yield:tool_use",
        "progress",
        "exec:wiki",
        "progress",
        "brain:call2",
        "brain:yield:Done.",
        "brain:yield:stop",
        "progress",
    ]


async def test_several_tool_calls_in_one_turn_run_in_model_order_and_ack_once() -> None:
    acks: list[tuple[str, dict[str, Any]]] = []
    rig: _Rig

    async def ack(name: str, args: dict[str, Any]) -> None:
        acks.append((name, args))
        rig.events.append(f"ack:{name}")

    rig = _Rig(
        [
            _tool_round(_call("a", "c1", {"n": 1}), _call("b", "c2", {"n": 2}), _call("c", "c3")),
            _tool_round(_call("a", "c4")),
            _text("fin"),
        ],
        [_Tool("a", is_action_tool=True), _Tool("b", is_action_tool=True), _Tool("c")],
    )

    out = await rig.run([], user_utterance="do things", ack_emitter=ack)

    assert [e for e in rig.events if e.startswith(("exec:", "ack:", "brain:call"))] == [
        "brain:call1", "ack:a", "exec:a", "exec:b", "exec:c",
        "brain:call2", "exec:a", "brain:call3",
    ]
    assert acks == [("a", {"n": 1})]
    assert out.text == "fin"
    assert [c["id"] for c in out.tool_calls] == ["c1", "c2", "c3", "c4"]
    third = rig.brain.requests[2]["messages"]
    assert [m[0] for m in third] == ["assistant", "tool", "tool", "tool", "assistant", "tool"]
    assert [m[2] for m in third if m[0] == "tool"] == ["c1", "c2", "c3", "c4"]
    assert [m[1][0]["tool_use_id"] for m in third if m[0] == "tool"] == ["c1", "c2", "c3", "c4"]
    assert rig.loop._budget.turns_used == 3


async def test_phases_follow_the_rounds() -> None:
    seen: list[tuple[str, str]] = []

    async def on_phase(phase: str, detail: str) -> None:
        seen.append((phase, detail))

    rig = _Rig(
        [
            _tool_round(_call("a", "c1"), _call("b", "c2"), _call("c", "c3"), _call("d", "c4")),
            _text("fin"),
        ],
        [_Tool("a"), _Tool("b"), _Tool("c"), _Tool("d")],
        loop_control=LoopControl(on_phase=on_phase),
    )
    await rig.run([], user_utterance="go")
    assert seen == [
        ("gather", "round 1"),
        ("act", "a, b, c"),
        ("gather", "round 2"),
    ]


@pytest.mark.parametrize("id_field", [{}, {"id": ""}, {"id": None}])
async def test_a_tool_call_without_an_id_gets_a_shared_id_for_its_result(
    id_field: dict[str, Any],
) -> None:
    rig = _Rig(
        [[BrainDelta(tool_call={"name": "a", "input": {}, **id_field}),
          BrainDelta(finish_reason="tool_use")],
         _text("x")],
        [_Tool("a")],
    )
    outcome = await rig.run([], user_utterance="go")
    assistant, tool_msg = rig.brain.requests[1]["messages"]
    generated = assistant[1][0]["id"]
    assert generated
    assert outcome.tool_calls[0]["id"] == tool_msg[2] == tool_msg[1][0]["tool_use_id"] == generated


async def test_a_new_call_can_reuse_a_provider_id_from_the_input_history() -> None:
    history = [
        BrainMessage(role="assistant", content=[
            {"type": "tool_use", "id": "c1", "name": "a", "input": {"n": 1}},
        ]),
        BrainMessage(role="tool", content="first", tool_call_id="c1", name="a"),
        BrainMessage(role="user", content="check again"),
    ]
    rig = _Rig(
        [_tool_round(_call("a", "c1", {"n": 2})), _text("done")],
        [_Tool("a")],
    )

    await rig.run(history, user_utterance="check again")

    assert [args for _, args, _ in rig.executor.calls] == [{"n": 2}]
    initial, replay = (request["messages"] for request in rig.brain.requests)
    assert replay[:3] == initial
    call, result = replay[3:]
    new_id = call[1][0]["id"]
    assert new_id and new_id != "c1"
    assert result[2] == result[1][0]["tool_use_id"] == new_id


async def test_thought_signature_is_replayed_verbatim() -> None:
    rig = _Rig(
        [_tool_round(_call("a", "c1", thought_signature="sig-1")), _text("x")],
        [_Tool("a")],
    )
    await rig.run([], user_utterance="go")
    part = rig.brain.requests[1]["messages"][0][1][0]
    assert part["thought_signature"] == "sig-1"


async def test_iteration_limit_before_execution_skips_calls_and_forces_final_round() -> None:
    rig = _Rig(
        [_tool_round(_call("a", "c1")), _tool_round(_call("a", "c2")), _text("synth")],
        [_Tool("a")],
        budget=IterationBudget(max_turns=2),
    )

    out = await rig.run([], user_utterance="go")

    assert out.text == "synth"
    assert [c for c in rig.executor.calls] and len(rig.executor.calls) == 1
    third = rig.brain.requests[2]
    assert third["tools"] == []
    assert third["messages"][-1] == ("user", mod._BUDGET_FINAL_DIRECTIVE, None, None, 0)
    # The skipped call of round 2 never reaches the history.
    assert [m[2] for m in _tool_msgs(third)] == ["c1"]
    assert out.tool_calls == [{"id": "c1", "name": "a", "input": {}}]
    warnings = [e for e in _logs(rig.events) if e.startswith("log:WARNING:IterationBudget")]
    assert len(warnings) == 1


async def test_budget_spent_by_a_tool_forces_the_final_round_after_its_result() -> None:
    holder: list[_Rig] = []

    async def spends_the_budget() -> ToolResult:
        holder[0].loop._budget.tokens_used = 10**9
        return ToolResult(success=True, output="ok")

    rig = _Rig(
        [_tool_round(_call("a", "c1")), _text("synth")],
        [_Tool("a")],
        {"a": spends_the_budget},
    )
    holder.append(rig)

    out = await rig.run([], user_utterance="go")

    assert out.text == "synth"
    second = rig.brain.requests[1]
    assert second["tools"] == []
    assert [m[0] for m in second["messages"]] == ["assistant", "tool", "user"]
    assert second["messages"][-1][1] == mod._BUDGET_FINAL_DIRECTIVE
    assert any(
        e.startswith("log:WARNING:tool_use_loop: iteration budget exhausted after 1")
        for e in rig.events
    )


async def test_token_budget_stops_tools_and_forces_a_final_round() -> None:
    rig = _Rig(
        [
            [
                _call("a", "c1"),
                BrainDelta(
                    usage={"input_tokens": 1, "output_tokens": 50}, finish_reason="tool_use"
                ),
            ],
            _text("synth"),
        ],
        [_Tool("a")],
        budget=IterationBudget(max_tokens_total=50),
    )
    out = await rig.run([], user_utterance="go")
    assert rig.executor.calls == []
    assert rig.brain.requests[1]["tools"] == []
    assert out.text == "synth"
    assert out.usage == {"input_tokens": 1, "output_tokens": 50}


async def test_input_token_backstop_stops_tools_too() -> None:
    rig = _Rig(
        [
            [
                _call("a", "c1"),
                BrainDelta(
                    usage={"input_tokens": 99, "output_tokens": 1}, finish_reason="tool_use"
                ),
            ],
            _text("synth"),
        ],
        [_Tool("a")],
        budget=IterationBudget(max_input_tokens_total=99),
    )
    await rig.run([], user_utterance="go")
    assert rig.executor.calls == []
    assert rig.brain.requests[1]["messages"][-1][1] == mod._BUDGET_FINAL_DIRECTIVE


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def monotonic(self) -> float:
        return self.now


async def test_deadline_forces_one_tool_less_round_after_the_tools_ran(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _Clock()
    monkeypatch.setattr(mod, "time", clock)

    async def slow() -> ToolResult:
        clock.now += 30.0
        return ToolResult(success=True, output="late")

    rig = _Rig(
        [_tool_round(_call("a", "c1")), _text("quick answer")],
        [_Tool("a")],
        {"a": slow},
        deadline_s=20.0,
    )
    out = await rig.run([], user_utterance="go")
    assert out.text == "quick answer"
    second = rig.brain.requests[1]
    assert second["tools"] == []
    assert second["messages"][-1][1] == mod._DEADLINE_FINAL_DIRECTIVE
    deadline_logs = [e for e in _logs(rig.events) if "deadline reached" in e]
    assert deadline_logs == [
        "log:WARNING:tool_use_loop: 20.0s deadline reached after 30.0s / 1 round(s) "
        "— forcing a final tool-less answer round"
    ]


async def test_a_tool_call_in_the_forced_final_round_ends_the_turn_unexecuted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _Clock()
    monkeypatch.setattr(mod, "time", clock)

    async def slow() -> ToolResult:
        clock.now += 30.0
        return ToolResult(success=True, output="late")

    rig = _Rig(
        [_tool_round(_call("a", "c1")), [BrainDelta(content="part"), _call("a", "c2"),
                                          BrainDelta(finish_reason="tool_use")]],
        [_Tool("a")],
        {"a": slow},
        deadline_s=20.0,
    )
    out = await rig.run([], user_utterance="go")
    assert len(rig.executor.calls) == 1
    assert len(rig.brain.requests) == 2
    assert out.text == "part"
    assert out.finish_reason == "tool_use"
    assert _logs(rig.events)[-1] == (
        "log:WARNING:tool_use_loop: provider emitted a tool call in the "
        "deadline-forced tool-less round — ending the turn"
    )


# --------------------------------------------------------------------------
# Duplicate and text-serialized calls
# --------------------------------------------------------------------------


async def test_duplicate_call_id_in_a_round_runs_once_and_the_rest_continue() -> None:
    rig = _Rig(
        [_tool_round(_call("a", "c1"), _call("a", "c1"), _call("b", "c2")), _text("x")],
        [_Tool("a"), _Tool("b")],
    )
    out = await rig.run([], user_utterance="go")
    assert [c[0] for c in rig.executor.calls] == ["a", "b"]
    assert [c["id"] for c in out.tool_calls] == ["c1", "c2"]
    assert "log:WARNING:tool_use_loop: skipped duplicate tool-call id c1" in rig.events


async def test_a_round_of_only_repeated_ids_forces_a_tool_less_synthesis() -> None:
    rig = _Rig(
        [_tool_round(_call("a", "c1")), _tool_round(_call("a", "c1")), _text("synth")],
        [_Tool("a")],
    )
    out = await rig.run([], user_utterance="go")
    assert len(rig.executor.calls) == 1
    third = rig.brain.requests[2]
    assert third["tools"] == []
    assert third["messages"][-1] == (
        "user", mod._DUPLICATE_CALL_FINAL_DIRECTIVE, None, None, 0,
    )
    assert out.text == "synth"
    assert (
        "log:WARNING:tool_use_loop: duplicate-only round; forcing final tool-less synthesis"
        in rig.events
    )


async def test_a_text_serialized_call_is_recovered_and_the_text_dropped() -> None:
    leaked = '<tool_call>{"name": "a", "arguments": {"n": 1}}</tool_call>'
    rig = _Rig(
        [[BrainDelta(content=leaked), BrainDelta(finish_reason="stop")], _text("fin")],
        [_Tool("a")],
    )
    out = await rig.run([], user_utterance="go")
    assert len(rig.executor.calls) == 1
    assert rig.executor.calls[0][:2] == ("a", {"n": 1})
    assert out.text == "fin"
    assert any(
        e.startswith("log:WARNING:tool_use_loop: recovered 1 text-serialized")
        for e in rig.events
    )


async def test_no_recovery_in_a_forced_tool_less_round(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []
    real = mod.extract_leaked_tool_calls

    def spy(text: str, payload: Any) -> Any:
        seen.append(list(payload))
        return real(text, payload)

    monkeypatch.setattr(mod, "extract_leaked_tool_calls", spy)
    leaked = '<tool_call>{"name": "a", "arguments": {}}</tool_call>'
    rig = _Rig(
        [_tool_round(_call("a", "c1")),
         [BrainDelta(content=leaked), BrainDelta(finish_reason="stop")]],
        [_Tool("a")],
        budget=IterationBudget(max_turns=1),
    )
    out = await rig.run([], user_utterance="go")
    assert rig.executor.calls == []
    assert out.text == leaked
    # Looked up through the module on round 1 only (round 2 was forced tool-less).
    assert len(seen) == 1 and seen[0][0]["name"] == "a"


# --------------------------------------------------------------------------
# Safety: guards run before any execution, and a blocked call never executes
# --------------------------------------------------------------------------


async def test_how_to_guard_publishes_denial_then_feeds_back_without_executing() -> None:
    rig = _Rig(
        [_tool_round(_call("run_shell", "c1", {"cmd": "ls"})), _text("explained")],
        [_Tool("run_shell")],
    )
    out = await rig.run([], user_utterance="How do I open Spotify?")
    assert rig.executor.calls == []
    assert rig.executor.denied == [
        ("run_shell", "guard: how-to question — side-effect tool not executed")
    ]
    assert out.executed_tool_names == set()
    assert out.tool_calls == [{"id": "c1", "name": "run_shell", "input": {"cmd": "ls"}}]
    plain = _without_logs(rig.events)
    denial = "denied:run_shell:guard: how-to question — side-effect tool not executed"
    assert plain.index(denial) < plain.index("brain:call2")
    assert (
        "log:INFO:tool_use_loop: side-effect tool 'run_shell' blocked for a how-to question"
        in rig.events
    )
    payload = _payload(_tool_msgs(rig.brain.requests[1])[0])
    assert payload["success"] is False and payload["output"] is None
    assert "how-to" in payload["error"] and "blocked" not in payload


async def test_self_identification_guard_blocks_a_side_effect_tool() -> None:
    rig = _Rig(
        [_tool_round(_call("remember", "c1")), _text("nice to meet you")],
        [_Tool("remember")],
    )
    out = await rig.run([], user_utterance="My name is Anna")
    assert rig.executor.calls == []
    assert rig.executor.denied[0][1].startswith("guard: self-identification turn")
    assert out.text == "nice to meet you"
    payload = _payload(_tool_msgs(rig.brain.requests[1])[0])
    assert payload["success"] is False and "introducing" in payload["error"]


async def test_a_safe_tool_passes_the_how_to_guard() -> None:
    rig = _Rig([_tool_round(_call("wiki", "c1")), _text("x")], [_Tool("wiki")])
    await rig.run([], user_utterance="How do I open Spotify?")
    assert [c[0] for c in rig.executor.calls] == ["wiki"]


async def test_unknown_tool_ends_on_the_anti_silence_phrase_when_nothing_ran() -> None:
    rig = _Rig([_tool_round(_call("ghost", "c1"))], [_Tool("b"), _Tool("a")])
    out = await rig.run([], user_utterance="do the thing", reply_language="en")
    assert rig.executor.calls == []
    assert len(rig.brain.requests) == 1
    assert out.text == mod._anti_silence_phrase("do the thing", "en", "")
    assert out.finish_reason == "suppress_response"
    assert rig.executor.denied == [(
        "ghost",
        "unknown tool name — not in this turn's tool set "
        "(model-invented or gated off this turn)",
    )]
    assert (
        "log:WARNING:tool_use_loop: tool 'ghost' not in the router tool set — "
        "anti-silence fallback instead of an empty response"
    ) in rig.events


async def test_unknown_tool_names_the_available_ones_to_the_model() -> None:
    rig = _Rig(
        [_tool_round(_call("ghost", "c1")), _text("x")],
        [_Tool("b"), _Tool("a")],
        tool_context={"unattended": True},
    )
    out = await rig.run([], user_utterance="do the thing")
    # An unattended turn takes another round instead of ending on the phrase.
    assert len(rig.brain.requests) == 2 and out.text == "x"
    payload = _payload(_tool_msgs(rig.brain.requests[1])[0])
    assert payload == {
        "error": "Tool 'ghost' is not available in this turn. Available tools: a, b. "
        "Continue with those and answer from what they return."
    }


async def test_unknown_tool_does_not_overwrite_a_call_that_ran_in_the_round() -> None:
    rig = _Rig(
        [_tool_round(_call("a", "c1"), _call("ghost", "c2")), _text("partial")],
        [_Tool("a")],
    )
    out = await rig.run([], user_utterance="do the thing")
    assert out.text == "partial"
    assert [c[0] for c in rig.executor.calls] == ["a"]
    assert [m[2] for m in _tool_msgs(rig.brain.requests[1])] == ["c1", "c2"]


async def test_hyphen_spelling_resolves_to_the_registered_tool() -> None:
    rig = _Rig([_tool_round(_call("wiki-recall", "c1")), _text("x")], [_Tool("wiki_recall")])
    out = await rig.run([], user_utterance="go")
    assert [c[0] for c in rig.executor.calls] == ["wiki_recall"]
    # History keeps the registered name on the result, the raw one on the request.
    assert out.tool_calls[0]["name"] == "wiki-recall"
    assert _tool_msgs(rig.brain.requests[1])[0][3] == "wiki_recall"
    assert out.executed_tool_names == {"wiki_recall"}


async def test_spawn_gate_blocks_without_an_explicit_request_and_runs_with_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def gate(utterance: str) -> bool:
        asked.append(utterance)
        return len(asked) > 1

    monkeypatch.setattr(mod, "llm_spawn_allowed", gate)
    rig = _Rig(
        [_tool_round(_call("spawn_worker", "c1"), _call("spawn_worker", "c2")), _text("x")],
        [_Tool("spawn_worker")],
    )
    out = await rig.run([], user_utterance="chat with me")
    assert asked == ["chat with me", "chat with me"]
    # Blocked once (denial published, nothing executed), allowed the second time.
    assert rig.executor.denied == [
        ("spawn_worker", "guard: no explicit delegation request — spawn not executed")
    ]
    assert [c[0] for c in rig.executor.calls] == ["spawn_worker"]
    plain = _without_logs(rig.events)
    denial = "denied:spawn_worker:guard: no explicit delegation request — spawn not executed"
    assert plain.index(denial) < plain.index("exec:spawn_worker")
    blocked = _payload(_tool_msgs(rig.brain.requests[1])[0])
    assert blocked["success"] is False and blocked["blocked"] is True and blocked["output"] is None
    assert out.executed_tool_names == {"spawn_worker"}


async def test_computer_use_gate_blocks_and_marks_the_result_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mod, "llm_computer_use_allowed", lambda _u: False)
    rig = _Rig([_tool_round(_call("computer_use", "c1")), _text("x")], [_Tool("computer_use")])
    await rig.run([], user_utterance="the capital of France")
    assert rig.executor.calls == []
    assert rig.executor.denied == [
        ("computer_use", "guard: no explicit desktop request — computer_use not executed")
    ]
    payload = _payload(_tool_msgs(rig.brain.requests[1])[0])
    assert payload["blocked"] is True and payload["error"] == mod.CU_BLOCKED_MODEL_FEEDBACK


async def test_stt_hallucination_guard_uses_the_module_level_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mod, "_is_stt_hallucinated", lambda n, a: (True, "patched reason"))
    rig = _Rig([_tool_round(_call("wiki", "c1")), _text("x")], [_Tool("wiki")])
    await rig.run([], user_utterance="go")
    assert rig.executor.calls == []
    assert rig.executor.denied == [
        ("wiki", "guard: STT-hallucination suspect args — patched reason")
    ]
    payload = _payload(_tool_msgs(rig.brain.requests[1])[0])
    assert payload["blocked"] is True and "patched reason" in payload["error"]


async def test_stt_hallucination_guard_blocks_an_overlong_argument() -> None:
    rig = _Rig(
        [_tool_round(_call("open_app", "c1", {"app_name": "x" * 81})), _text("x")],
        [_Tool("open_app")],
    )
    await rig.run([], user_utterance="open it")
    assert rig.executor.calls == []
    assert rig.executor.denied[0][1].startswith("guard: STT-hallucination suspect args")


async def test_research_guard_redirects_an_action_tool() -> None:
    rig = _Rig(
        [_tool_round(_call("cli_cloud", "c1")), _text("x")],
        [_Tool("cli_cloud")],
    )
    await rig.run([], user_utterance="research cloud pricing")
    assert rig.executor.calls == []
    assert rig.executor.denied == [
        ("cli_cloud", "guard: research intent — action tool redirected to search_web")
    ]
    payload = _payload(_tool_msgs(rig.brain.requests[1])[0])
    assert payload["blocked"] is True and "search_web" in payload["error"]


async def test_research_guard_stands_down_for_the_mandated_tool() -> None:
    rig = _Rig([_tool_round(_call("cli_cloud", "c1")), _text("x")], [_Tool("cli_cloud")])
    await rig.run([], user_utterance="research cloud pricing", evidence_required_tool="cli_cloud")
    assert [c[0] for c in rig.executor.calls] == ["cli_cloud"]


async def test_meta_debug_block_ends_on_the_canned_line_only_when_nothing_else_ran() -> None:
    utterance = "Your api key fallback is broken again"
    rig = _Rig([_tool_round(_call("spawn_worker", "c1"))], [_Tool("spawn_worker")])
    out = await rig.run([], user_utterance=utterance, reply_language="en")
    assert rig.executor.calls == []
    assert out.text == mod._meta_debug_ack_phrase(utterance, "en", "")
    assert out.finish_reason == "suppress_response"
    assert rig.executor.denied == [
        ("spawn_worker", "guard: meta/debug utterance — spawn_worker not executed")
    ]
    assert len(rig.brain.requests) == 1

    other = _Rig(
        [_tool_round(_call("wiki", "c1"), _call("spawn_worker", "c2")), _text("real")],
        [_Tool("wiki"), _Tool("spawn_worker")],
    )
    out2 = await other.run([], user_utterance=utterance, reply_language="en")
    assert out2.text == "real" and len(other.brain.requests) == 2


async def test_denied_and_approval_results_are_fed_back_not_executed_again() -> None:
    denied = ToolResult(success=False, output=None, error="denied by the owner")
    pending = ToolResult(success=False, output=None, error="approval timed out")
    rig = _Rig(
        [_tool_round(_call("a", "c1"), _call("b", "c2")), _text("x")],
        [_Tool("a"), _Tool("b")],
        {"a": denied, "b": pending},
    )
    out = await rig.run([], user_utterance="go")
    assert [c[0] for c in rig.executor.calls] == ["a", "b"]
    assert out.executed_tool_names == set()
    payloads = [_payload(m) for m in _tool_msgs(rig.brain.requests[1])]
    assert payloads == [
        {"success": False, "output": None, "error": "denied by the owner"},
        {"success": False, "output": None, "error": "approval timed out"},
    ]


async def test_a_lookup_only_tool_is_not_recorded_as_executed() -> None:
    rig = _Rig(
        [_tool_round(_call("find", "c1")), _text("x")],
        [_Tool("find", is_lookup_only=True)],
    )
    out = await rig.run([], user_utterance="go")
    assert len(rig.executor.calls) == 1 and out.executed_tool_names == set()


async def test_voice_confirm_ends_the_turn_before_later_calls_and_without_a_result() -> None:
    pending = ToolResult(
        success=False,
        output={"tool_name": "run_shell", "trace_id": "t-9", "impact": {"level": "high"}},
        error=VOICE_CONFIRM_SENTINEL,
    )
    spoken: list[str] = []
    rig = _Rig(
        [_tool_round(_call("run_shell", "c1"), _call("wiki", "c2"))],
        [_Tool("run_shell"), _Tool("wiki")],
        {"run_shell": pending},
    )
    out = await rig.run([], user_utterance="delete it", text_consumer=spoken.append)
    assert [c[0] for c in rig.executor.calls] == ["run_shell"]
    assert len(rig.brain.requests) == 1
    assert out.finish_reason == "voice_confirm_pending"
    assert out.voice_confirm == {"trace_id": "t-9", "tool_name": "run_shell"}
    assert out.text and spoken[-1] == out.text
    assert out.executed_tool_names == set()


async def test_voice_confirm_survives_a_failing_text_consumer() -> None:
    pending = ToolResult(
        success=False, output={"tool_name": "run_shell", "trace_id": "t"},
        error=VOICE_CONFIRM_SENTINEL,
    )
    rig = _Rig(
        [_tool_round(_call("run_shell", "c1"))], [_Tool("run_shell")], {"run_shell": pending}
    )

    def boom(_t: str) -> None:
        raise RuntimeError("consumer down")

    out = await rig.run([], user_utterance="x", text_consumer=boom)
    assert out.finish_reason == "voice_confirm_pending"
    assert "log:DEBUG:text_consumer failed on confirm question" in rig.events


async def test_suppress_response_tool_ends_the_turn_and_streams_its_text() -> None:
    spoken: list[str] = []
    rig = _Rig(
        [_tool_round(_call("fire", "c1"), _call("wiki", "c2"))],
        [_Tool("fire", suppress_response=True), _Tool("wiki")],
        {"fire": ToolResult(success=True, output="Started it.")},
    )
    out = await rig.run([], user_utterance="go", text_consumer=spoken.append)
    assert out.text == "Started it."
    assert out.finish_reason == "suppress_response"
    assert spoken == ["Started it."]
    # Both calls of the round ran before the turn ended.
    assert [c[0] for c in rig.executor.calls] == ["fire", "wiki"]
    assert len(rig.brain.requests) == 1


async def test_a_failing_text_consumer_cannot_stop_the_suppressed_return() -> None:
    rig = _Rig(
        [_tool_round(_call("fire", "c1"))],
        [_Tool("fire", suppress_response=True)],
        {"fire": ToolResult(success=True, output="Started it.")},
    )

    def boom(_t: str) -> None:
        raise RuntimeError("down")

    out = await rig.run([], user_utterance="go", text_consumer=boom)
    assert out.text == "Started it."


# --------------------------------------------------------------------------
# Errors, empty answers, big results, media
# --------------------------------------------------------------------------


async def test_a_raising_tool_propagates_and_no_second_model_call_follows() -> None:
    rig = _Rig(
        [_tool_round(_call("a", "c1"), _call("b", "c2"))],
        [_Tool("a"), _Tool("b")],
        {"a": RuntimeError("tool exploded")},
    )
    caller = [BrainMessage(role="user", content="go")]
    with pytest.raises(RuntimeError, match="tool exploded"):
        await rig.run(caller, user_utterance="go")
    assert [c[0] for c in rig.executor.calls] == ["a"]
    assert len(rig.brain.requests) == 1
    assert len(caller) == 1


async def test_a_tool_timeout_error_propagates_unchanged() -> None:
    rig = _Rig([_tool_round(_call("a", "c1"))], [_Tool("a")], {"a": TimeoutError("slow")})
    with pytest.raises(TimeoutError, match="slow"):
        await rig.run([], user_utterance="go")


async def test_provider_error_before_the_stream_runs_no_tool() -> None:
    rig = _Rig([[RuntimeError("provider down")]], [_Tool("a")])
    with pytest.raises(RuntimeError, match="provider down"):
        await rig.run([], user_utterance="go")
    assert rig.executor.calls == [] and len(rig.brain.requests) == 1


async def test_provider_error_mid_stream_never_runs_the_call_it_already_sent() -> None:
    seen: list[str] = []
    rig = _Rig(
        [[BrainDelta(content="par"), _call("a", "c1"), RuntimeError("cut off")]],
        [_Tool("a")],
    )
    with pytest.raises(RuntimeError, match="cut off"):
        await rig.run([], user_utterance="go", text_consumer=seen.append)
    assert seen == ["par"]
    assert rig.executor.calls == []


async def test_provider_error_in_round_two_does_not_rerun_the_tool_or_retry() -> None:
    rig = _Rig([_tool_round(_call("a", "c1")), [RuntimeError("later failure")]], [_Tool("a")])
    with pytest.raises(RuntimeError, match="later failure"):
        await rig.run([], user_utterance="go")
    assert [c[0] for c in rig.executor.calls] == ["a"]
    assert len(rig.brain.requests) == 2


async def test_empty_answers_return_empty_text() -> None:
    rig = _Rig([[BrainDelta(finish_reason="stop")]], [])
    out = await rig.run([], user_utterance="hi")
    assert out.text == "" and out.finish_reason == "stop" and len(rig.brain.requests) == 1
    nothing = _Rig([[]], [])
    out2 = await nothing.run([], user_utterance="hi")
    assert out2.text == "" and out2.finish_reason is None and out2.usage == {}


async def test_a_huge_structured_result_is_bounded_but_stays_valid_json() -> None:
    big = ToolResult(success=True, output={"rows": ["x" * 1000] * 400, "note": "n"})
    rig = _Rig([_tool_round(_call("a", "c1")), _text("x")], [_Tool("a")], {"a": big})
    await rig.run([], user_utterance="go")
    raw = _tool_msgs(rig.brain.requests[1])[0][1][0]["content"]
    assert len(raw) <= mod._MAX_TOOL_RESULT_CHARS + 500
    assert json.loads(raw)["truncated"] is True


async def test_image_artifacts_and_inline_image_ride_on_a_user_message_after_the_result() -> None:
    result = ToolResult(
        success=True,
        output={"text": "seen", "_image": {"mime": "image/png", "data": "QUJD"}},
    )
    picture = {"type": "image", "mime": "image/jpeg", "data": "REVG"}
    object.__setattr__(result, "artifacts", (picture, "skip"))
    rig = _Rig([_tool_round(_call("shot", "c1")), _text("x")], [_Tool("shot")], {"shot": result})
    await rig.run([], user_utterance="go")
    msgs = rig.brain.requests[1]["messages"]
    assert [m[0] for m in msgs] == ["assistant", "tool", "user"]
    assert _payload(msgs[1])["output"] == {"text": "seen"}
    assert msgs[2][1] == "(Tool screenshot — describe or use it as needed.)"
    assert msgs[2][4] == 2


async def test_a_refused_call_adds_no_image_message() -> None:
    rig = _Rig([_tool_round(_call("ghost", "c1")), _text("x")], [_Tool("a")],
               tool_context={"unattended": True})
    await rig.run([], user_utterance="go")
    assert [m[0] for m in rig.brain.requests[1]["messages"]] == ["assistant", "tool"]


async def test_tool_log_for_the_verifier_records_every_kind_of_outcome() -> None:
    seen: list[VerifyRequest] = []

    async def verify(req: VerifyRequest, ask: Any) -> VerifyOutcome:
        seen.append(req)
        return VerifyOutcome(accepted=True)

    ran = ToolResult(success=True, output="y" * 300, receipt={"state": "backed"})
    rig = _Rig(
        [_tool_round(_call("a", "c1"), _call("run_shell", "c2"), _call("ghost", "c3")),
         _text("done")],
        [_Tool("a"), _Tool("run_shell")],
        {"a": ran},
        loop_control=LoopControl(verify=verify),
    )
    await rig.run([], user_utterance="How do I open Spotify?")
    records = seen[0].tool_log
    assert [(r.name, r.ok, r.blocked) for r in records] == [
        ("a", True, False), ("run_shell", False, False), ("ghost", False, False),
    ]
    assert records[0].preview == "y" * 200 and records[0].receipt == "backed"
    assert records[1].receipt == ""
    assert "how-to" in records[1].preview.lower()


async def test_no_tool_log_without_loop_control() -> None:
    rig = _Rig([_tool_round(_call("a", "c1")), _text("x")], [_Tool("a")])
    out = await rig.run([], user_utterance="go")
    assert out.text == "x"


# --------------------------------------------------------------------------
# Callbacks that must never break the turn
# --------------------------------------------------------------------------


async def test_ack_emitter_failure_is_logged_and_the_tool_still_runs() -> None:
    async def ack(name: str, args: dict[str, Any]) -> None:
        raise RuntimeError("no ack")

    rig = _Rig([_tool_round(_call("a", "c1")), _text("x")], [_Tool("a")])
    await rig.run([], user_utterance="go", ack_emitter=ack)
    assert "log:WARNING:ack_emitter failed: no ack" in rig.events
    plain = rig.events
    assert plain.index("log:WARNING:ack_emitter failed: no ack") < plain.index("exec:a")


async def test_ack_is_not_sent_for_a_round_the_budget_skipped() -> None:
    sent: list[str] = []

    async def ack(name: str, args: dict[str, Any]) -> None:
        sent.append(name)

    skipped = _Rig(
        [_tool_round(_call("a", "c1")), _text("x")],
        [_Tool("a")],
        budget=IterationBudget(max_turns=1),
    )
    await skipped.run([], user_utterance="go", ack_emitter=ack)
    assert sent == [] and skipped.executor.calls == []

    normal = _Rig([_tool_round(_call("a", "c1")), _text("x")], [_Tool("a")])
    await normal.run([], user_utterance="go", ack_emitter=ack)
    assert sent == ["a"]


async def test_a_raising_progress_callback_is_ignored() -> None:
    def boom() -> None:
        raise RuntimeError("ui gone")

    rig = _Rig([_tool_round(_call("a", "c1")), _text("x")], [_Tool("a")])
    out = await rig.run([], user_utterance="go", on_progress=boom)
    assert out.text == "x"
    assert "log:DEBUG:on_progress callback raised (ignored)" in rig.events


async def test_a_raising_phase_listener_is_ignored_but_cancellation_is_not() -> None:
    async def bad(phase: str, detail: str) -> None:
        raise RuntimeError("listener")

    rig = _Rig([_text("x")], [], loop_control=LoopControl(on_phase=bad))
    assert (await rig.run([], user_utterance="go")).text == "x"

    async def cancel(phase: str, detail: str) -> None:
        raise asyncio.CancelledError

    rig2 = _Rig([_text("x")], [], loop_control=LoopControl(on_phase=cancel))
    with pytest.raises(asyncio.CancelledError):
        await rig2.run([], user_utterance="go")
    assert rig2.brain.requests == []


# --------------------------------------------------------------------------
# Streaming order
# --------------------------------------------------------------------------


async def test_each_chunk_reaches_the_consumer_before_the_next_is_produced() -> None:
    deltas = [BrainDelta(content="A"), BrainDelta(content="B"), BrainDelta(finish_reason="stop")]
    rig = _Rig([deltas], [])
    await rig.run([], user_utterance="x", text_consumer=lambda t: rig.events.append(f"consume:{t}"))
    assert [e for e in rig.events if e.startswith(("brain:yield", "consume"))] == [
        "brain:yield:A", "consume:A", "brain:yield:B", "consume:B", "brain:yield:stop",
    ]


async def test_pre_tool_text_is_streamed_and_kept_in_the_final_text() -> None:
    chunks: list[str] = []
    rig = _Rig([_tool_round(_call("a", "c1"), text="One moment. "), _text("Done.")], [_Tool("a")])
    out = await rig.run([], user_utterance="go", text_consumer=chunks.append)
    assert chunks == ["One moment. ", "Done."]
    assert out.text == "One moment. Done."


# --------------------------------------------------------------------------
# Cancellation: the turn stops, nothing runs afterwards
# --------------------------------------------------------------------------


async def test_cancel_while_the_model_is_called() -> None:
    hold = asyncio.Event()
    rig = _Rig([[hold]], [_Tool("a")])
    task = rig.start(user_utterance="go", on_progress=lambda: rig.events.append("progress"))
    await _until(lambda: "brain:call1" in rig.events)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert rig.executor.calls == [] and "progress" not in rig.events


async def test_cancel_while_the_answer_streams() -> None:
    hold = asyncio.Event()
    rig = _Rig([[BrainDelta(content="part"), _call("a", "c1"), hold]], [_Tool("a")])
    chunks: list[str] = []
    task = rig.start(user_utterance="go", text_consumer=chunks.append)
    await _until(lambda: chunks == ["part"])
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert rig.executor.calls == [] and len(rig.brain.requests) == 1


async def test_cancel_while_an_approval_is_pending_leaves_the_tool_unrun() -> None:
    gate = asyncio.Event()
    cleaned: list[str] = []

    async def waiting_for_approval() -> ToolResult:
        try:
            await gate.wait()
        finally:
            cleaned.append("approval wait closed")
        return ToolResult(success=True, output="never")

    rig = _Rig(
        [_tool_round(_call("a", "c1"), _call("b", "c2")), _text("x")],
        [_Tool("a"), _Tool("b")],
        {"a": waiting_for_approval},
    )
    task = rig.start(user_utterance="go")
    await _until(lambda: "exec:a" in rig.events)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cleaned == ["approval wait closed"]
    assert [c[0] for c in rig.executor.calls] == ["a"]
    assert len(rig.brain.requests) == 1


async def test_cancel_between_iterations_stops_before_the_next_model_call() -> None:
    rig: _Rig

    async def on_phase(phase: str, detail: str) -> None:
        if detail == "round 2":
            raise asyncio.CancelledError

    rig = _Rig(
        [_tool_round(_call("a", "c1")), _text("x")],
        [_Tool("a")],
        loop_control=LoopControl(on_phase=on_phase),
    )
    with pytest.raises(asyncio.CancelledError):
        await rig.run([], user_utterance="go")
    assert [c[0] for c in rig.executor.calls] == ["a"]
    assert len(rig.brain.requests) == 1


async def test_cancel_while_the_verifier_runs() -> None:
    async def verify(req: VerifyRequest, ask: Any) -> VerifyOutcome:
        raise asyncio.CancelledError

    rig = _Rig([_text("answer")], [], loop_control=LoopControl(verify=verify))
    with pytest.raises(asyncio.CancelledError):
        await rig.run([], user_utterance="go")


async def test_cancel_while_prefetched_reads_run_raises_and_adds_no_result() -> None:
    gate = asyncio.Event()

    async def slow() -> ToolResult:
        await gate.wait()
        return ToolResult(success=True, output="late")

    reads = [
        _Tool("r1", read_only=True, risk_tier="safe"),
        _Tool("r2", read_only=True, risk_tier="safe"),
    ]
    rig = _Rig(
        [_tool_round(_call("r1", "c1"), _call("r2", "c2")), _text("x")],
        reads,
        {"r1": slow, "r2": slow},
    )
    task = rig.start(user_utterance="status please")
    await _until(lambda: rig.events.count("exec:r1") + rig.events.count("exec:r2") == 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(rig.brain.requests) == 1
    gate.set()
    await asyncio.sleep(0)


# --------------------------------------------------------------------------
# Calls running at the same time keep their own state
# --------------------------------------------------------------------------


class _EchoBrain:
    """Per conversation: one tool call named after the user text, then an answer."""

    def __init__(self) -> None:
        self.requests: list[BrainRequest] = []

    async def complete(self, req: BrainRequest) -> AsyncIterator[BrainDelta]:
        self.requests.append(req)
        who = str(req.messages[0].content)
        await asyncio.sleep(0)
        if not any(m.role == "tool" for m in req.messages):
            yield BrainDelta(tool_call={"id": f"id-{who}", "name": "t", "input": {"who": who}})
            yield BrainDelta(finish_reason="tool_use")
            return
        yield BrainDelta(content=f"done-{who}")
        yield BrainDelta(usage={"output_tokens": len(who)}, finish_reason="stop")


class _SlowExecutor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, UUID]] = []

    async def execute(self, tool: Any, args: Any, **kw: Any) -> ToolResult:
        await asyncio.sleep(0.01 if args["who"] == "one" else 0)
        self.calls.append((args["who"], kw["trace_id"]))
        return ToolResult(success=True, output=args["who"])


async def test_two_calls_on_one_loop_do_not_share_state() -> None:
    brain = _EchoBrain()
    executor = _SlowExecutor()
    loop = ToolUseLoop(brain, {"t": _Tool("t")}, executor)  # type: ignore[arg-type]
    t1, t2 = uuid4(), uuid4()
    one, two = await asyncio.gather(
        loop.run([BrainMessage(role="user", content="one")], trace_id=t1, user_utterance="one"),
        loop.run([BrainMessage(role="user", content="two!")], trace_id=t2, user_utterance="two"),
    )
    assert (one.text, two.text) == ("done-one", "done-two!")
    assert one.tool_calls == [{"id": "id-one", "name": "t", "input": {"who": "one"}}]
    assert two.tool_calls == [{"id": "id-two!", "name": "t", "input": {"who": "two!"}}]
    assert one.usage == {"output_tokens": 3} and two.usage == {"output_tokens": 4}
    assert {c[0]: c[1] for c in executor.calls} == {"one": t1, "two!": t2}
    for req in brain.requests:
        who = str(req.messages[0].content)
        assert all(who in str(m.content) for m in req.messages if m.role in ("assistant", "tool"))


# --------------------------------------------------------------------------
# Steering and verification keep their place in the round
# --------------------------------------------------------------------------


async def test_a_steer_message_joins_the_next_round_and_a_late_one_forces_another() -> None:
    inbox = [["first correction"], [], ["late correction"], []]

    def drain() -> list[str]:
        return inbox.pop(0) if inbox else []

    rig = _Rig([_tool_round(_call("a", "c1")), _text("one"), _text("two")], [_Tool("a")],
               loop_control=LoopControl(drain_steer=drain))
    out = await rig.run([BrainMessage(role="user", content="start")], user_utterance="start")
    msgs0 = rig.brain.requests[0]["messages"]
    assert msgs0[-1][1] == mod._STEER_PREFIX + "first correction"
    # The late steer (seen where the answer would stand) triggers one more round.
    assert len(rig.brain.requests) == 3
    assert rig.brain.requests[2]["messages"][-1][1] == mod._STEER_PREFIX + "late correction"
    assert out.text == "onetwo"
    assert "log:INFO:tool_use_loop: 1 steer message(s) folded in" in rig.events


async def test_a_revision_keeps_the_draft_in_history_and_replaces_the_answer() -> None:
    async def verify(req: VerifyRequest, ask: Any) -> VerifyOutcome:
        if req.attempt == 0:
            return VerifyOutcome(accepted=False, instruction="fix it")
        return VerifyOutcome(accepted=True)

    rig = _Rig([_text("draft"), _text("better")], [], loop_control=LoopControl(verify=verify))
    out = await rig.run([BrainMessage(role="user", content="q")])
    assert out.text == "better"
    second = rig.brain.requests[1]["messages"]
    assert second[-2] == ("assistant", "draft", None, None, 0)
    assert second[-1] == ("user", mod._VERIFY_DIRECTIVE + "fix it", None, None, 0)
    assert "log:INFO:tool_use_loop: verification asked for a revision (1/2)" in rig.events


async def test_verification_is_skipped_in_a_forced_final_round() -> None:
    calls: list[int] = []

    async def verify(req: VerifyRequest, ask: Any) -> VerifyOutcome:
        calls.append(req.attempt)
        return VerifyOutcome(accepted=False, instruction="again")

    rig = _Rig(
        [_tool_round(_call("a", "c1")), _text("synth")],
        [_Tool("a")],
        budget=IterationBudget(max_turns=1),
        loop_control=LoopControl(verify=verify),
    )
    out = await rig.run([], user_utterance="go")
    assert calls == [] and out.text == "synth"


async def test_reasoning_effort_system_prompt_and_max_tokens_reach_every_request() -> None:
    rig = _Rig(
        [_tool_round(_call("a", "c1")), _text("x")],
        [_Tool("a")],
        system_prompt="be brief",
        max_tokens=123,
        reasoning_effort="low",
    )
    await rig.run([], user_utterance="go")
    assert [(r["system"], r["max_tokens"], r["effort"]) for r in rig.brain.requests] == [
        ("be brief", 123, "low")
    ] * 2


async def test_tools_revealed_during_a_round_show_up_in_the_next_request() -> None:
    rig = _Rig(
        [_tool_round(_call("a", "c1")), _text("x")],
        [_Tool("a"), _Tool("hidden_one")],
        deferred_tools=["hidden_one"],
    )
    real_exec = rig.executor.execute

    async def reveal(tool: Any, args: Any, **kw: Any) -> ToolResult:
        rig.loop._reveal_tools(["hidden_one"])
        return await real_exec(tool, args, **kw)

    rig.executor.execute = reveal  # type: ignore[method-assign]
    await rig.run([], user_utterance="go")
    assert rig.brain.requests[0]["tools"] == ["a"]
    assert rig.brain.requests[1]["tools"] == ["a", "hidden_one"]


async def test_a_surface_change_never_reopens_tools_in_a_forced_round() -> None:
    rig = _Rig(
        [_tool_round(_call("a", "c1")), _text("x")],
        [_Tool("a"), _Tool("hidden_one")],
        deferred_tools=["hidden_one"],
        budget=IterationBudget(max_turns=1),
    )
    real_exec = rig.executor.execute

    async def reveal(tool: Any, args: Any, **kw: Any) -> ToolResult:
        rig.loop._reveal_tools(["hidden_one"])
        return await real_exec(tool, args, **kw)

    rig.executor.execute = reveal  # type: ignore[method-assign]
    await rig.run([], user_utterance="go")
    assert rig.brain.requests[1]["tools"] == []


async def test_prefetched_reads_get_the_same_executor_arguments_as_sequential_calls() -> None:
    trace = uuid4()
    reads = [
        _Tool("r1", read_only=True, risk_tier="safe"),
        _Tool("r2", read_only=True, risk_tier="safe"),
    ]
    rig = _Rig(
        [_tool_round(_call("r1", "c1", {"n": 1}), _call("r2", "c2", {"n": 2}), text="Reading. "),
         _text("x")],
        reads,
    )
    await rig.run([], trace_id=trace, user_utterance="status please", voice_confirm=True)
    assert [(n, a) for n, a, _ in rig.executor.calls] == [("r1", {"n": 1}), ("r2", {"n": 2})]
    for _, _, kw in rig.executor.calls:
        assert kw["trace_id"] == trace and kw["rationale"] == "Reading. "
        assert kw["user_utterance"] == "status please"
        assert kw["config_snapshot"]["voice_confirm"] is True
    assert [m[2] for m in _tool_msgs(rig.brain.requests[1])] == ["c1", "c2"]
