"""Follow-ups on delegated Live checks use receipts across turns and model call IDs."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from dodaios.core.http_pool import HttpClientPool
from dodaios.core.live_config import LiveConfig
from dodaios.core.protocols import SupervisorToolDescriptor, ToolResult
from dodaios.live import subscription, tools
from dodaios.live.config import build_session_config
from dodaios.live.session import LiveVoiceSession
from dodaios.live.state import LiveLedger
from dodaios.live.subscription_auth import SubscriptionCredentials
from dodaios.live.subscription_reasoning import SubscriptionReasoning
from dodaios.plugins.tool.run_shell import RunShellTool
from tests.fakes.fake_native_voice import FakeToolGateway
from tests.fakes.fake_subscription_session import (
    SubscriptionConnection,
    completed_response,
    spoken_result,
    subscription_provider,
)

_COMMAND = {"command": "python -m pytest"}
_OUTPUT = {"exit_code": 1, "stdout": "test_save failed: missing directory"}


def _call(identifier, name, args):
    return {
        "type": "function_call", "call_id": identifier, "name": name,
        "arguments": json.dumps(args),
    }


@pytest.fixture
def gateway():
    fake = FakeToolGateway((SupervisorToolDescriptor(
        RunShellTool.name, RunShellTool.description, RunShellTool.schema, "monitor",
        describe_args=RunShellTool().describe_args,
    ),))
    fake.results["run_shell"] = ToolResult(False, _OUTPUT, "exit 1")
    return fake


async def _send(_frame):
    pass


def _config():
    return SimpleNamespace(
        live=LiveConfig(
            configured=True, backend_model="api-model", subscription_backend_model="plan-model",
        ),
        brain=SimpleNamespace(reply_language="en"),
    )


async def test_subscription_follows_up_on_the_spoken_result_and_its_receipt(gateway, monkeypatch):
    requests = []
    rounds = [
        completed_response("read", [_call("check", "run_shell", _COMMAND)]),
        [
            {"type": "response.output_text.delta", "delta": "The save test "},
            {"type": "response.output_text.delta", "delta": "failed."},
            {"type": "response.completed", "response": {"id": "answer", "output": []}},
        ],
        completed_response("why", [spoken_result("The directory was missing.")]),
    ]

    async def credentials(**_kwargs):
        return SubscriptionCredentials("fixture", "fixture")

    async def recall(_query):
        return ""

    def respond(request):
        requests.append(json.loads(request.content))
        data = "".join(f"data: {json.dumps(item)}\n\n" for item in rounds.pop(0))
        return httpx.Response(200, text=data)

    pool = HttpClientPool(timeout_s=1, transport=httpx.MockTransport(respond))
    reasoning = SubscriptionReasoning(credentials, http_pool=pool)
    monkeypatch.setattr(subscription, "SubscriptionReasoning", lambda **_kwargs: reasoning)
    monkeypatch.setattr(subscription, "recall_memory", recall)
    session = subscription.SubscriptionLiveVoiceSession(
        session_id="follow", send_binary=_send, send_json=_send,
        providers=[subscription_provider()], config=_config(),
    )
    session._connection = SubscriptionConnection()
    session._ledger = LiveLedger(":memory:")
    session._tools = tools.LiveTools(
        gateway, session._ledger, session.session_id, language="en",
        backend_model="plan-model", model_selection=session._tool_model_selection,
    )
    try:
        # The delegation may precede every caption. Replayed events and a late
        # final transcript must not start another request or replace its result.
        start = {
            "type": "session.delegation.created", "delegation": {"id": "first"},
            "prompt": "Run the release tests.",
        }
        release = gateway.hold("run_shell")
        await session._event(start)
        await asyncio.wait_for(gateway.execution_started.wait(), 10)
        await session._event(start)
        await session._event({
            "type": "session.input_transcript.done", "segment_id": "order",
            "snapshot": True, "transcript": "Test the release.", "is_final": True,
        })
        release.set()
        await asyncio.gather(*session._jobs)
        assert session._tools.revision == 1
        assert requests[0]["input"][-1]["content"][0]["text"] == start["prompt"]
        assert any(t["name"] == "run_shell" for t in requests[0]["tools"])
        await session._event({
            "type": "session.delegation.created", "delegation": {"id": "second"},
            "prompt": "Why did that one fail?",
        })
        await asyncio.gather(*session._jobs)
        assert [r["model"] for r in requests] == ["plan-model"] * 3
        followup = requests[2]["input"]
        assert followup[-1]["content"][0]["text"] == "Why did that one fail?"
        receipt, = [i for i in followup if i.get("type") == "function_call_output"]
        assert json.loads(receipt["output"])["output"] == _OUTPUT
        answers = [i["content"][0]["text"] for i in followup if i.get("role") == "assistant"]
        assert answers == ["The save test failed."]
        assert gateway.calls == [("run_shell", _COMMAND)]
        assert [m["content"] for m in session._connection.sent
                if m["type"] == "session.commentary.append"] == [
            "The save test failed.", "The directory was missing.",
        ]
    finally:
        release.set()
        await asyncio.gather(*session._jobs, *session._background_work)
        session._ledger.close()
        await reasoning.aclose()


async def test_api_status_reuses_a_running_command_and_keeps_its_receipt(gateway, monkeypatch):
    session = LiveVoiceSession(
        session_id="api", providers=[SimpleNamespace(name="openai-live")], config=_config(),
        send_binary=_send, send_json=_send,
    )
    session._connection = SubscriptionConnection()
    session._ledger = LiveLedger(":memory:")
    runtime = tools.LiveTools(
        gateway, session._ledger, "api", language="en", backend_model="api-model",
    )
    session._tools = runtime
    session._input_active = True  # Hold reports while inspecting the returned tool results.
    release = gateway.hold("run_shell")

    async def invoke(identifier, name, args):
        await asyncio.wait_for(
            session._run_calls([_call(identifier, name, args)], runtime.revision), 10,
        )
        item = session._connection.sent[-2]["item"]
        assert item["call_id"] == identifier
        return json.loads(item["output"])

    try:
        config = build_session_config(
            session._config.live, language="en", tools=runtime.declarations(defer_catalog=True),
        )
        backend = config["delegation"]["responses"]
        assert backend["model"] == "api-model"
        assert any(t.get("name") == "run_shell" for t in backend["tools"])
        runtime.note_user_caption("Run the tests.", "order", is_final=True)
        with monkeypatch.context() as patch:
            patch.setattr(tools, "VOICE_TOOL_BUDGET_S", 0)
            pending = await invoke("start", "run_shell", _COMMAND)
        await asyncio.wait_for(gateway.execution_started.wait(), 10)
        assert pending["pending"] and not pending["success"]
        runtime.note_user_caption("How far along is it?", "follow", is_final=True)
        runtime.revision += 1
        status = await invoke("status", "task_status", {"scope": "call"})
        task, = status["tasks"]
        assert task["status"] == "running" and task["task_id"] == pending["task_id"]
        # A newly proposed call can use the discovery wrapper for the same command.
        again = await invoke("again", "call_tool", {
            "name": "run_shell",
            "arguments_json": json.dumps({**_COMMAND, "timeout_s": "30", "cwd": ""}),
        })
        assert again["executed"] is False and again["task_id"] == pending["task_id"]
        release.set()
        await asyncio.gather(*session._background_work)
        assert gateway.calls == [("run_shell", _COMMAND)]
        assert session._ledger.operation("api", "0:start")["output"] == _OUTPUT
        done = await invoke("result", "task_status", {"scope": "call"})
        task, = done["tasks"]
        assert task["status"] == "failed" and task["result"]["output"] == _OUTPUT
        # Once the command has settled, a fresh order may legitimately repeat it.
        runtime.revision += 1
        runtime.note_user_caption("Run it again.", "repeat", is_final=True)
        assert (await invoke("new", "run_shell", _COMMAND))["output"] == _OUTPUT
        assert len(gateway.calls) == 2
    finally:
        release.set()
        await asyncio.gather(*session._background_work)
        session._ledger.close()


async def test_second_proposal_before_a_command_moves_to_the_board(gateway):
    ledger = LiveLedger(":memory:")
    runtime = tools.LiveTools(gateway, ledger, "test", language="en", backend_model="")
    release = gateway.hold("run_shell")
    first = asyncio.create_task(runtime.execute("one", "run_shell", _COMMAND, 0))
    try:
        await asyncio.wait_for(gateway.execution_started.wait(), 10)
        again = await asyncio.wait_for(
            runtime.execute("two", "run_shell", {**_COMMAND, "timeout_s": 30}, 0), 10,
        )
        assert again["status"] == "already_running" and again["executed"] is False
        assert gateway.calls == [("run_shell", _COMMAND)]
    finally:
        release.set()
        await first
        ledger.close()


async def test_late_lookup_is_available_on_request_without_interrupting_a_new_turn(monkeypatch):
    gateway = FakeToolGateway()
    ledger = LiveLedger(":memory:")
    runtime = tools.LiveTools(gateway, ledger, "test", language="en", backend_model="model")
    release = gateway.hold("search_web")
    reported = []
    runtime.on_task_finished = reported.append
    monkeypatch.setattr(tools, "VOICE_TOOL_BUDGET_S", 0)
    try:
        pending = await runtime.execute_releasable("lookup", "search_web", {"query": "May"}, 0)
        task = runtime.tasks.get(pending["task_id"])
        await asyncio.wait_for(gateway.execution_started.wait(), 10)
        runtime.revision += 1
        release.set()
        await task.work
        assert not reported
        assert ledger.operation("test", "lookup")["success"]
        state = await runtime.execute("board", "task_status", {"scope": "call"}, runtime.revision)
        assert state["tasks"][0]["result"]["success"]
    finally:
        release.set()
        await asyncio.gather(*(t.work for t in runtime.tasks.running()))
        ledger.close()
