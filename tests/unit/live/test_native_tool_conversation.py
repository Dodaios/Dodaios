"""A native call can follow one command from corrected speech to a status check."""

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from dodaios.core.protocols import SupervisorToolDescriptor, ToolResult
from dodaios.live import native, tools
from dodaios.live.state import LiveLedger
from dodaios.plugins.realtime.gemini_live import _GeminiLiveSession
from dodaios.plugins.realtime.grok_realtime import GrokRealtimeSession
from dodaios.plugins.tool.run_shell import RunShellTool
from dodaios.realtime.protocol import RealtimeEvent
from tests.fakes.fake_native_voice import (
    FakeNativeConnection,
    FakeNativeProvider,
    FakeToolGateway,
    catalog_of,
    local_voice_like_provider,
)


async def _captions(provider):
    preview, order, followup = "Test the preview", "Test the release", "Test the release, any news?"
    if provider in {"gemini-live", "vertex-live"}:
        # Both routes use the same adapter. The preview has no stable wire ID.
        adapter = _GeminiLiveSession(session=None, client=None, connection_cm=None, session_id="s")

        def caption(text, *, interim=False):
            field = "interim_input_transcription" if interim else "input_transcription"
            part = SimpleNamespace(text=text, finished=not interim)
            return adapter._input_caption(SimpleNamespace(**{field: part}))

        return caption(preview, interim=True), caption(order), caption(followup)
    if provider == "grok-realtime":
        stream = GrokRealtimeSession(None, model="test")
        return (
            *(await stream._on_input_updated({"transcript": preview, "item_id": "first"})),
            *(await stream._on_input_completed({"transcript": order, "item_id": "first"})),
            *(await stream._on_input_completed({"transcript": followup, "item_id": "second"})),
        )
    return (
        RealtimeEvent(type="input_transcript", text=preview),
        RealtimeEvent(type="input_transcript", text=order, is_final=True),
        RealtimeEvent(type="input_transcript", text=followup, is_final=True),
    )


async def _invoke(session, call_id, name, args):
    await session._native_event(RealtimeEvent(
        type="tool_call", call_id=call_id, tool_name=name, tool_args=args,
    ))
    await asyncio.wait_for(asyncio.gather(*session._jobs), 10)
    received, tool, result = session._connection.tool_results[-1]
    assert (received, tool) == (call_id, name)
    return result


@pytest.mark.parametrize("name", ["gemini-live", "vertex-live", "grok-realtime", "local-voice"])
async def test_native_status_follows_the_original_test_without_restarting_it(name, monkeypatch):
    async def send(_frame):
        return None

    provider = local_voice_like_provider() if name == "local-voice" else FakeNativeProvider(
        name, creates_responses_automatically=True,
        input_sample_rate=24000 if name == "grok-realtime" else 16000,
    )
    session = native.NativeLiveVoiceSession(
        session_id=name, providers=[provider], send_json=send, send_binary=send,
        config=SimpleNamespace(brain=SimpleNamespace(reply_language="en")),
    )
    session._connection = FakeNativeConnection(creates_responses_automatically=provider._creates)
    # This fake has no context updates or memory service.
    session._connection.update_session = None
    session._ledger = LiveLedger(":memory:")
    # Enough earlier names to push an unprioritized shell out of the direct set.
    fillers = tuple(replace(d, name=f"extra_{i}") for i, d in enumerate(catalog_of(70)))
    gateway = FakeToolGateway((*fillers, SupervisorToolDescriptor(
        RunShellTool.name, RunShellTool.description, RunShellTool.schema, "monitor",
    )))
    gateway.results["run_shell"] = ToolResult(True, {"exit_code": 0, "stdout": "17 passed"})
    release = gateway.hold("run_shell")
    session._tools = tools.LiveTools(
        gateway, session._ledger, name, language="en", backend_model="",
    )
    monkeypatch.setattr(tools, "MOVE_ON_GRACE_S", 0)
    monkeypatch.setattr(native, "_TOOL_DEADLINE_S", 30)
    try:
        declarations = {t["name"] for t in session._tool_declarations()}
        preview, order, followup = await _captions(name)
        await session._native_event(preview)
        await session._native_event(order)
        args = {"command": "python -m pytest"}
        action, payload = "jarvis_run_shell", args
        if provider.tool_declaration_budget_tokens:
            assert action not in declarations
            found = await _invoke(session, "find", "discover_tools", {"query": "run_shell"})
            assert found["tools"][0]["parameters"] == RunShellTool.schema
            action, payload = "call_tool", {"name": "run_shell", "arguments_json": json.dumps(args)}
        assert action in declarations
        await session._native_event(RealtimeEvent(
            type="tool_call", call_id="run", tool_name=action, tool_args=payload,
        ))
        await asyncio.wait_for(gateway.execution_started.wait(), 10)
        await session._native_event(followup)
        await asyncio.wait_for(asyncio.gather(*session._jobs), 10)
        pending = session._connection.tool_results[-1][2]
        assert pending["pending"]
        assert session._tools.request_text == f"{order.text} {followup.text}"
        status = await _invoke(session, "progress", "task_status", {"scope": "call"})
        [task] = status["tasks"]
        assert task["task_id"] == pending["task_id"] and task["status"] == "running"
        assert task["requested"] == order.text
        release.set()
        await asyncio.gather(*session._background_work)
        final = await _invoke(session, "result", "task_status", {"scope": "call"})
        [finished] = final["tasks"]
        assert finished["task_id"] == task["task_id"] and finished["status"] == "done"
        assert finished["result"]["output"]["stdout"] == "17 passed"
        assert gateway.calls == [("run_shell", args)]
    finally:
        release.set()
        await asyncio.gather(*session._jobs, *session._background_work, *session._control_tasks)
        session._cancel_report_timeout()
        session._ledger.close()
