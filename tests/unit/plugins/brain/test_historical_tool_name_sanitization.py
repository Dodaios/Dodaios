"""Historical MCP tool names must stay wire-sanitized even without req.tools.

Regression guard for #6.4: ToolUseLoop clears ``req.tools = ()`` on deadline-,
budget-, and duplicate-forced final synthesis rounds, and deferred MCP tools
(namespaced ``server/tool``) can appear in history while absent from ``req.tools``.
Both OpenAI-compatible and Gemini adapters must sanitize unseen historical tool
names consistently so illegal characters like ``/`` never trigger HTTP 400.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.core.protocols import BrainMessage, BrainRequest
from dodaios.plugins.brain._openai_base import _to_openai_messages, stream_complete
from dodaios.plugins.brain.gemini import GeminiBrain, _to_gemini_contents


def _mcp_history() -> tuple[BrainMessage, ...]:
    return (
        BrainMessage(role="user", content="Find matching code and notify Slack."),
        BrainMessage(
            role="assistant",
            content=[
                {"type": "text", "text": "Checking now."},
                {
                    "type": "tool_use",
                    "id": "call_1",
                    "name": "github/search_code",
                    "input": {"query": "cli_prompt_context"},
                    "thought_signature": "c2lnMQ==",
                },
                {
                    "type": "tool_use",
                    "id": "call_2",
                    "name": "slack:post.message",
                    "input": {"channel": "dev", "text": "done"},
                },
            ],
        ),
        BrainMessage(
            role="tool",
            content=[
                {
                    "type": "tool_result",
                    "tool_use_id": "call_1",
                    "content": '{"hits": 3}',
                }
            ],
            tool_call_id="call_1",
            name="github/search_code",
        ),
        BrainMessage(
            role="tool",
            content='{"ok": true}',
            tool_call_id="call_2",
            name="slack:post.message",
        ),
    )


def test_openai_messages_sanitize_historical_mcp_tool_names_without_name_map() -> None:
    for name_map in (None, {}):
        wire = _to_openai_messages(_mcp_history(), None, tool_name_map=name_map)
        assistant = next(m for m in wire if m["role"] == "assistant")
        names = [tc["function"]["name"] for tc in assistant["tool_calls"]]
        assert names == ["github_search_code", "slack_post_message"]
        assert all("/" not in name and ":" not in name and "." not in name for name in names)


@pytest.mark.asyncio
async def test_openai_stream_complete_sanitizes_toolless_synthesis_and_deferred_tools() -> None:
    captured_calls: list[dict[str, Any]] = []

    class _FakeCompletions:
        def __init__(self, emit_deferred_call: bool = False) -> None:
            self._emit_deferred_call = emit_deferred_call

        async def create(self, **kwargs: Any) -> AsyncIterator[Any]:
            captured_calls.append(kwargs)

            async def _stream() -> AsyncIterator[Any]:
                if self._emit_deferred_call:
                    yield SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                delta=SimpleNamespace(
                                    content=None,
                                    tool_calls=[
                                        SimpleNamespace(
                                            index=0,
                                            id="call_3",
                                            function=SimpleNamespace(
                                                name="github_search_code",
                                                arguments='{"query":"again"}',
                                            ),
                                        )
                                    ],
                                ),
                                finish_reason="tool_calls",
                            )
                        ],
                        usage=None,
                    )
                else:
                    yield SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                delta=SimpleNamespace(content="Found 3 hits.", tool_calls=[]),
                                finish_reason="stop",
                            )
                        ],
                        usage=None,
                    )

            return _stream()

    # 1. Tool-less final synthesis round (req.tools == ())
    synth_client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))
    synth_req = BrainRequest(messages=_mcp_history(), tools=())
    deltas = [d async for d in stream_complete(synth_client, "gpt-5.5", synth_req)]
    assert any(d.content == "Found 3 hits." for d in deltas)
    assistant_msg = next(m for m in captured_calls[0]["messages"] if m["role"] == "assistant")
    assert [tc["function"]["name"] for tc in assistant_msg["tool_calls"]] == [
        "github_search_code",
        "slack_post_message",
    ]

    # 2. Deferred MCP tool round: req.tools lists only search_web, not github/search_code
    deferred_client = SimpleNamespace(
        chat=SimpleNamespace(completions=_FakeCompletions(emit_deferred_call=True))
    )
    deferred_req = BrainRequest(
        messages=_mcp_history(),
        tools=({"name": "search_web", "description": "web", "input_schema": {"type": "object"}},),
    )
    deferred_deltas = [d async for d in stream_complete(deferred_client, "gpt-5.5", deferred_req)]
    tool_calls = [d.tool_call for d in deferred_deltas if d.tool_call]
    assert tool_calls and tool_calls[0]["name"] == "github/search_code"


def test_gemini_contents_sanitize_historical_mcp_tool_names_without_name_map() -> None:
    for name_map in (None, {}):
        contents = _to_gemini_contents(_mcp_history(), name_map)
        model_parts = [p for p in contents[1]["parts"] if "functionCall" in p]
        call_names = [p["functionCall"]["name"] for p in model_parts]
        resp_names = [p["functionResponse"]["name"] for p in contents[2]["parts"]]
        assert call_names == resp_names
        assert call_names[0] == "github_search_code"
        assert all("/" not in name for name in call_names)


def test_gemini_contents_keep_colliding_historical_names_paired() -> None:
    messages = (
        BrainMessage(
            role="assistant",
            content=[
                {"type": "tool_use", "id": "c1", "name": "foo/bar", "input": {}},
                {"type": "tool_use", "id": "c2", "name": "foo bar", "input": {}},
            ],
        ),
        BrainMessage(role="tool", content="r1", tool_call_id="c1", name="foo/bar"),
        BrainMessage(role="tool", content="r2", tool_call_id="c2", name="foo bar"),
    )
    contents = _to_gemini_contents(messages, {})
    call_names = [p["functionCall"]["name"] for p in contents[0]["parts"]]
    resp_names = [p["functionResponse"]["name"] for p in contents[1]["parts"]]
    assert call_names == ["foo_bar", "foo_bar_1"]
    assert resp_names == ["foo_bar", "foo_bar_1"]


@pytest.mark.asyncio
async def test_gemini_complete_sanitizes_toolless_synthesis_and_deferred_tools() -> None:
    captured: list[list[dict[str, Any]]] = []

    class _FakeGeminiClient:
        def __init__(self, emit_deferred_call: bool = False) -> None:
            self._emit_deferred_call = emit_deferred_call
            self.aio = SimpleNamespace(models=self)

        async def generate_content_stream(
            self, *, model: str, contents: list[dict[str, Any]], config: dict[str, Any]
        ) -> AsyncIterator[Any]:
            del model, config
            captured.append(contents)

            async def _stream() -> AsyncIterator[Any]:
                if self._emit_deferred_call:
                    fc = SimpleNamespace(name="github_search_code", args={"query": "again"})
                    part = SimpleNamespace(function_call=fc, thought_signature=None)
                    cand = SimpleNamespace(
                        content=SimpleNamespace(parts=[part]),
                        finish_reason="STOP",
                    )
                    yield SimpleNamespace(text=None, candidates=[cand], usage_metadata=None)
                else:
                    yield SimpleNamespace(text="Synthesized.", candidates=[], usage_metadata=None)

            return _stream()

    # 1. Tool-less synthesis round (tools=())
    brain = GeminiBrain(model="gemini-3-flash")
    brain._client = _FakeGeminiClient()  # type: ignore[assignment]
    deltas = [d async for d in brain.complete(BrainRequest(messages=_mcp_history(), tools=()))]
    assert any(d.content == "Synthesized." for d in deltas)
    model_calls = [
        p["functionCall"]["name"] for p in captured[0][1]["parts"] if "functionCall" in p
    ]
    tool_resps = [p["functionResponse"]["name"] for p in captured[0][2]["parts"]]
    assert model_calls == tool_resps
    assert model_calls[0] == "github_search_code"
    assert all("/" not in name for name in model_calls)

    # 2. Deferred MCP tool round: inbound sanitized call maps back to github/search_code
    brain2 = GeminiBrain(model="gemini-3-flash")
    brain2._client = _FakeGeminiClient(emit_deferred_call=True)  # type: ignore[assignment]
    deferred_req = BrainRequest(
        messages=_mcp_history(),
        tools=({"name": "search_web", "description": "web", "input_schema": {"type": "object"}},),
    )
    deltas2 = [d async for d in brain2.complete(deferred_req)]
    tool_calls = [d.tool_call for d in deltas2 if d.tool_call]
    assert tool_calls and tool_calls[0]["name"] == "github/search_code"
