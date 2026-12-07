"""Regression tests for Anthropic signed thinking blocks and parallel round image flushing."""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from dodaios.brain.iteration_budget import IterationBudget
from dodaios.brain.tool_use_loop import ToolUseLoop
from dodaios.core.protocols import (
    BrainDelta,
    BrainMessage,
    BrainRequest,
    ToolResult,
)
from dodaios.plugins.brain._anthropic_base import _to_anthropic_messages
from dodaios.plugins.brain._openai_base import _to_openai_messages
from dodaios.plugins.brain.gemini import _to_gemini_contents


class _Tool:
    def __init__(self, name: str) -> None:
        self.name = name
        self.description = f"tool {name}"
        self.parameters: dict[str, Any] = {"type": "object", "properties": {}}
        self.schema: dict[str, Any] = {
            "name": name,
            "description": self.description,
            "input_schema": self.parameters,
        }


class _ScriptedBrain:
    def __init__(self, rounds: list[list[BrainDelta]]) -> None:
        self._rounds = list(rounds)
        self.requests: list[BrainRequest] = []

    async def complete(self, request: BrainRequest) -> AsyncIterator[BrainDelta]:
        self.requests.append(request)
        deltas = self._rounds.pop(0) if self._rounds else []
        for delta in deltas:
            yield delta


class _Executor:
    def __init__(self, results: dict[str, ToolResult]) -> None:
        self._results = results
        self.calls: list[str] = []

    async def execute(self, tool: Any, args: Any, **kwargs: Any) -> ToolResult:
        self.calls.append(tool.name)
        return self._results.get(tool.name, ToolResult(success=True, output="ok"))


@pytest.mark.asyncio
async def test_anthropic_thinking_blocks_replayed_verbatim_on_round_2() -> None:
    """Adaptive-thinking signed blocks stay intact ahead of tool_use on round 2."""
    thinking_block = {
        "type": "thinking",
        "thinking": "Need to check the calendar first.",
        "signature": "sig-abc-123",
    }
    text_block = {"type": "text", "text": "Checking now."}
    tool_block = {"type": "tool_use", "id": "toolu_1", "name": "lookup", "input": {"q": "today"}}
    response_blocks = [thinking_block, text_block, tool_block]

    brain = _ScriptedBrain([
        [
            BrainDelta(content="Checking now."),
            BrainDelta(
                tool_call={
                    "id": "toolu_1",
                    "name": "lookup",
                    "input": {"q": "today"},
                    "_anthropic_blocks": response_blocks,
                }
            ),
            BrainDelta(finish_reason="tool_use"),
        ],
        [BrainDelta(content="All clear."), BrainDelta(finish_reason="stop")],
    ])
    loop = ToolUseLoop(
        brain=brain,  # type: ignore[arg-type]
        tools={"lookup": _Tool("lookup")},  # type: ignore[dict-item]
        executor=_Executor({"lookup": ToolResult(success=True, output={"events": []})}),  # type: ignore[arg-type]
        budget=IterationBudget(max_turns=4),
    )

    agg = await loop.run(
        [BrainMessage(role="user", content="What is on today?")],
        user_utterance="What is on today?",
    )

    assert agg.text == "Checking now.All clear."
    assert len(brain.requests) == 2
    round2_msgs = brain.requests[1].messages
    assistant_msg = round2_msgs[1]
    assert assistant_msg.role == "assistant"
    assert isinstance(assistant_msg.content, list)
    assert assistant_msg.content == response_blocks
    assert assistant_msg.content[0] is not thinking_block

    # Wire payload for Anthropic carries signed thinking FIRST and no internal key.
    wire = _to_anthropic_messages(round2_msgs)
    assert wire[1]["role"] == "assistant"
    assert [b["type"] for b in wire[1]["content"]] == ["thinking", "text", "tool_use"]
    assert wire[1]["content"][0]["signature"] == "sig-abc-123"
    assert all("_anthropic_blocks" not in b for b in wire[1]["content"])


@pytest.mark.asyncio
async def test_anthropic_redacted_thinking_and_parallel_calls_preserved() -> None:
    """redacted_thinking + parallel tool_use blocks replay in exact wire order."""
    redacted = {"type": "redacted_thinking", "data": "opaque-encrypted-blob"}
    call1 = {"type": "tool_use", "id": "toolu_a", "name": "alpha", "input": {}}
    call2 = {"type": "tool_use", "id": "toolu_b", "name": "beta", "input": {}}
    response_blocks = [redacted, call1, call2]

    brain = _ScriptedBrain([
        [
            BrainDelta(tool_call={**call1, "_anthropic_blocks": response_blocks}),
            BrainDelta(tool_call={**call2, "_anthropic_blocks": response_blocks}),
            BrainDelta(finish_reason="tool_use"),
        ],
        [BrainDelta(content="Done."), BrainDelta(finish_reason="stop")],
    ])
    loop = ToolUseLoop(
        brain=brain,  # type: ignore[arg-type]
        tools={"alpha": _Tool("alpha"), "beta": _Tool("beta")},  # type: ignore[dict-item]
        executor=_Executor({}),  # type: ignore[arg-type]
        budget=IterationBudget(max_turns=4),
    )

    await loop.run([BrainMessage(role="user", content="Run both")], user_utterance="Run both")

    assistant_msg = brain.requests[1].messages[1]
    assert assistant_msg.content == response_blocks


@pytest.mark.asyncio
async def test_anthropic_blocks_omit_duplicate_dropped_tool_use() -> None:
    """A duplicate call dropped by dedup is not replayed without a matching tool_result."""
    thinking = {"type": "thinking", "thinking": "step 2", "signature": "sig-2"}
    dup_call = {"type": "tool_use", "id": "toolu_1", "name": "alpha", "input": {}}
    new_call = {"type": "tool_use", "id": "toolu_2", "name": "beta", "input": {}}
    round2_blocks = [thinking, dup_call, new_call]

    brain = _ScriptedBrain([
        [
            BrainDelta(tool_call={"id": "toolu_1", "name": "alpha", "input": {}}),
            BrainDelta(finish_reason="tool_use"),
        ],
        [
            BrainDelta(tool_call={**dup_call, "_anthropic_blocks": round2_blocks}),
            BrainDelta(tool_call={**new_call, "_anthropic_blocks": round2_blocks}),
            BrainDelta(finish_reason="tool_use"),
        ],
        [BrainDelta(content="Finished."), BrainDelta(finish_reason="stop")],
    ])
    loop = ToolUseLoop(
        brain=brain,  # type: ignore[arg-type]
        tools={"alpha": _Tool("alpha"), "beta": _Tool("beta")},  # type: ignore[dict-item]
        executor=_Executor({}),  # type: ignore[arg-type]
        budget=IterationBudget(max_turns=5),
    )

    await loop.run([BrainMessage(role="user", content="Go")], user_utterance="Go")

    round3_msgs = brain.requests[2].messages
    second_assistant = round3_msgs[3]
    assert second_assistant.role == "assistant"
    assert second_assistant.content == [thinking, new_call]
    assert round3_msgs[4].role == "tool"
    assert round3_msgs[4].tool_call_id == "toolu_2"


@pytest.mark.asyncio
async def test_parallel_tool_images_flush_once_after_all_tool_responses() -> None:
    """Images returned mid-round stay buffered until every parallel tool result is appended."""
    shot_result = ToolResult(
        success=True,
        output={"ok": True, "_image": {"mime": "image/png", "data": "QUJD"}},
    )
    other_result = ToolResult(success=True, output={"text": "status ok"})
    brain = _ScriptedBrain([
        [
            BrainDelta(tool_call={"id": "call_1", "name": "screenshot", "input": {}}),
            BrainDelta(tool_call={"id": "call_2", "name": "status", "input": {}}),
            BrainDelta(finish_reason="tool_use"),
        ],
        [BrainDelta(content="Saw screen and status."), BrainDelta(finish_reason="stop")],
    ])
    loop = ToolUseLoop(
        brain=brain,  # type: ignore[arg-type]
        tools={"screenshot": _Tool("screenshot"), "status": _Tool("status")},  # type: ignore[dict-item]
        executor=_Executor({"screenshot": shot_result, "status": other_result}),  # type: ignore[arg-type]
        budget=IterationBudget(max_turns=4),
    )

    await loop.run([BrainMessage(role="user", content="Check")], user_utterance="Check")

    round2_msgs = brain.requests[1].messages
    assert [m.role for m in round2_msgs] == ["user", "assistant", "tool", "tool", "user"]
    assert len(round2_msgs[-1].images) == 1
    assert round2_msgs[-1].images[0].data_b64 == "QUJD"

    # OpenAI: both tool messages stay contiguous right after assistant(tool_calls).
    openai_wire = _to_openai_messages(round2_msgs, None, supports_vision=True)
    assert [m["role"] for m in openai_wire] == ["user", "assistant", "tool", "tool", "user"]

    # Gemini: both parallel functionResponse parts merge into ONE user turn before the image.
    gemini_wire = _to_gemini_contents(round2_msgs)
    assert [c["role"] for c in gemini_wire] == ["user", "model", "user", "user"]
    fn_parts = gemini_wire[2]["parts"]
    assert len(fn_parts) == 2
    assert all("functionResponse" in p for p in fn_parts)
    assert any("inline_data" in p for p in gemini_wire[3]["parts"])

    # Anthropic: both tool_result blocks precede the image user message.
    anthropic_wire = _to_anthropic_messages(round2_msgs)
    assert [m["role"] for m in anthropic_wire] == ["user", "assistant", "user", "user", "user"]
    assert anthropic_wire[2]["content"][0]["type"] == "tool_result"
    assert anthropic_wire[3]["content"][0]["type"] == "tool_result"
    assert any(b.get("type") == "image" for b in anthropic_wire[4]["content"])


@pytest.mark.asyncio
async def test_multiple_parallel_image_tools_combine_into_single_user_message() -> None:
    """Two parallel image-returning calls flush together on ONE user message in call order."""
    shot_a = ToolResult(
        success=True,
        output={"id": 1, "_image": {"mime": "image/png", "data": "QUFB"}},
    )
    shot_b = ToolResult(
        success=True,
        output={"id": 2, "_image": {"mime": "image/jpeg", "data": "QkJC"}},
    )
    brain = _ScriptedBrain([
        [
            BrainDelta(tool_call={"id": "c1", "name": "shot_a", "input": {}}),
            BrainDelta(tool_call={"id": "c2", "name": "shot_b", "input": {}}),
            BrainDelta(finish_reason="tool_use"),
        ],
        [BrainDelta(content="Got both."), BrainDelta(finish_reason="stop")],
    ])
    loop = ToolUseLoop(
        brain=brain,  # type: ignore[arg-type]
        tools={"shot_a": _Tool("shot_a"), "shot_b": _Tool("shot_b")},  # type: ignore[dict-item]
        executor=_Executor({"shot_a": shot_a, "shot_b": shot_b}),  # type: ignore[arg-type]
        budget=IterationBudget(max_turns=4),
    )

    await loop.run([BrainMessage(role="user", content="Both")], user_utterance="Both")

    round2_msgs = brain.requests[1].messages
    assert [m.role for m in round2_msgs] == ["user", "assistant", "tool", "tool", "user"]
    assert [img.data_b64 for img in round2_msgs[-1].images] == ["QUFB", "QkJC"]
