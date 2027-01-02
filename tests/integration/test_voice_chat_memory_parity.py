"""Run the lead chat and live voice against one isolated SQLite vault."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from dodaios.agent_chat import dodaios_harness
from dodaios.agent_chat import folder_tools as chat_folder_tools
from dodaios.agent_chat import service as chat_service
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.voice_mirror import VoiceChatMirror
from dodaios.brain.manager import BrainManager
from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig
from dodaios.core.events import ActionExecuted
from dodaios.live import native
from dodaios.memory.learning import loop as learning
from dodaios.memory.learning.notebook import JarvisNotebook
from dodaios.memory.vault import runtime as vault_runtime
from dodaios.memory.vault.store import MemoryVault
from dodaios.plugins.tool.memory_vault import MemorySearchTool
from dodaios.realtime.factory import build_realtime_session
from dodaios.realtime.protocol import RealtimeEvent
from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor
from tests.fakes.fake_native_voice import gemini_like_provider, local_voice_like_provider


async def _discard(_frame):
    pass


@pytest.fixture
async def world(tmp_path, monkeypatch):
    path = tmp_path / "vault.db"
    vault_runtime.set_active(MemoryVault(path))
    bus = EventBus()
    reviews = []

    async def review(prompt):
        parsed = json.loads(prompt)
        reviews.append(parsed)
        return [
            {"op": "add", "kind": "preference", "text": "The user prefers golden notebooks.",
             "evidence": "I prefer golden notebooks."}
            for turn in parsed["turns"] if turn["user"] == "I prefer golden notebooks."
        ]

    loop = learning.JarvisLearningLoop(
        JarvisNotebook(tmp_path / "notebook"), review, vault_reviewer=review,
        idle_review_seconds=0.02,
    )
    loop.start(bus)
    monkeypatch.setattr(learning, "_loop", loop)
    monkeypatch.setattr(native, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr("dodaios.agent_chat.screen_reference._switch_on", lambda: False)
    # These checks assert prompt content. A loaded runner may schedule the SQLite worker late.
    monkeypatch.setattr("dodaios.live.identity._RECALL_BUDGET_S", 5.0)

    config = JarvisConfig()
    config.safety.approval_mode = "ask"
    search = MemorySearchTool()
    write = chat_folder_tools.folder_tools(tmp_path)["Write"]
    brain = BrainManager(
        config, bus, tools={search.name: search, write.name: write},
        tool_executor=ToolExecutor(bus, RiskTierEvaluator(config.safety), ApprovalWorkflow(bus)),
    )
    gateway = BrainSupervisorToolGateway(brain)
    monkeypatch.setattr(native, "get_supervisor_tool_gateway", lambda: gateway)

    svc = chat_service.AgentChatService(AgentChatStore(tmp_path / "chat.db"))
    lead = svc.create_session(
        provider="claude-api", model="fixture", effort="", cwd=str(tmp_path),
        permission_mode="ask", surface="jarvis",
    )
    svc.store.set_lead_session_id(lead.session_id)
    VoiceChatMirror(lambda: svc).attach(bus)
    brain.set_voice_history_source(svc.voice_chat_history)
    monkeypatch.setattr(dodaios_harness, "_brain", lambda: brain)
    monkeypatch.setattr(chat_service, "resolve_runner", lambda *_a, **_kw: "claude-cli")

    async def seat(provider):
        return provider, "claude-cli"

    monkeypatch.setattr("dodaios.brain.task_seats.subscription_seat_off_loop", seat)
    prompts = []

    async def run_cli(handle, prompt, runner, **kwargs):
        identity, _ = await brain.render_surface_prompt(user_text=prompt, lead=True)
        prompts.append((prompt, identity))
        if "marigold" in prompt:
            await handle.emit(make_event("tool_call", {
                "turn_id": handle.turn_id, "call_id": "bad-save", "name": "remember",
            }))
            await handle.emit(make_event("tool_result", {
                "turn_id": handle.turn_id, "call_id": "bad-save", "is_error": True,
                "output": "The tool failed.",
            }))
        await handle.emit(make_event("assistant_text", {
            "turn_id": handle.turn_id, "text": "I hear you.",
        }))
        await handle.emit(make_event("turn_finished", {
            "turn_id": handle.turn_id, "status": "done",
        }))

    monkeypatch.setattr(chat_service, "run_cli_turn", run_cli)

    async def typed(text):
        await svc.send(lead.session_id, text)
        await asyncio.wait_for(svc._running[lead.session_id].task, 10)

    async def open_call(provider, call_id):
        monkeypatch.setattr(
            "dodaios.realtime.factory._provider_candidates", lambda *_a, **_kw: [provider]
        )
        call = build_realtime_session(
            cfg=config, bus=bus, session_id=call_id, send_binary=_discard,
            send_json=_discard, brain=brain,
        )
        await call.handle_control({"type": "audio_start", "sample_rate": 48000})
        return call

    try:
        yield SimpleNamespace(
            path=path, bus=bus, loop=loop, typed=typed, open_call=open_call, prompts=prompts,
            reviews=reviews, history=lambda: svc.voice_chat_history(),
        )
    finally:
        await loop.stop()
        svc.store.close()
        await brain.aclose()
        vault_runtime.set_active(None)


async def _event(call, kind, text="", **kwargs):
    await call._native_event(RealtimeEvent(type=kind, text=text, **kwargs))


async def _until(predicate):
    async with asyncio.timeout(10):
        while not predicate():  # noqa: ASYNC110 — wait for an observable SQLite write
            await asyncio.sleep(0.01)


async def test_saved_memory_flows_from_chat_to_voice_and_back(world):
    typed_fact = "I prefer amber labels for the heliotrope project."
    await world.typed(f"Remember that {typed_fact}")
    await _until(lambda: bool(vault_runtime.active().search("heliotrope")))
    first = vault_runtime.active().search("heliotrope")[0].memory
    vault_runtime.active().pin(first.id, True)
    vault_runtime.set_active(None)
    vault_runtime.set_active(MemoryVault(world.path))
    lookup_fact = "The heliodor loading bay has a violet door."
    vault_runtime.active().remember(lookup_fact, "episode")

    provider = local_voice_like_provider()
    call = await world.open_call(provider, "memory-proof")
    voice_fact = "The azurite package ships on Thursdays."
    requested = "Remember that we ship the azurite package every Thursday."
    try:
        opening = provider.opened_with[0]
        assert typed_fact in opening.instructions
        assert lookup_fact not in opening.instructions
        assert any(typed_fact in item["text"] for item in opening.history)
        assert "remember" in {tool["name"] for tool in opening.tools}
        await _event(call, "input_transcript", requested, is_final=True)
        provider.connection.tool_result_sent.clear()
        await _event(
            call, "tool_call", call_id="save-1", tool_name="remember",
            tool_args={"fact": voice_fact},
        )
        await asyncio.wait_for(provider.connection.tool_result_sent.wait(), 10)
        assert provider.connection.tool_results[-1][2]["success"]
        assert len(vault_runtime.active().search("azurite")) == 1
        await _event(call, "output_transcript_delta", "I saved it.")
        await _event(call, "turn_complete")
        await _event(
            call, "input_transcript", "When does azurite ship from heliodor?", is_final=True,
        )
        await _until(
            lambda: provider.connection.names().count("request_response") >= 2
        )
        update = [
            changes for name, changes in provider.connection.calls if name == "update_session"
        ][-1]
        assert voice_fact in update["instructions"]
        assert lookup_fact in update["instructions"]
        await _event(call, "input_transcript", "Good afternoon.", is_final=True)
        await _until(lambda: provider.connection.names().count("request_response") >= 3)
        last_update = [
            changes for name, changes in provider.connection.calls if name == "update_session"
        ][-1]
        assert lookup_fact not in last_update["instructions"]
    finally:
        await call.end()

    await _until(lambda: len(world.loop._tasks) == 1)
    await world.typed("Which azurite package ships on Thursdays?")
    assert voice_fact in world.prompts[-1][1]
    assert any(requested in message.content for message in world.history())
    assert len(vault_runtime.active().search("azurite")) == 1


async def test_learning_at_voice_hangup_preserves_turn_boundaries(world):
    call = await world.open_call(gemini_like_provider(), "learning-proof")
    try:
        for user, answer in (
            ("I prefer golden notebooks.", "Understood."),
            ("Please always label the top left corner.", "I can do that."),
        ):
            await _event(call, "input_transcript", user, is_final=True)
            await _event(call, "output_transcript_delta", answer)
            await _event(call, "turn_complete")
        await _event(call, "input_transcript", "I prefer provisional text.", is_final=False)
        assert not world.reviews
    finally:
        await call.end()
    await _until(lambda: bool(world.reviews))
    assert world.reviews[0]["turns"] == [
        {"user": "I prefer golden notebooks."},
        {"user": "Please always label the top left corner.", "assistant_before": "Understood."},
    ]
    await _until(lambda: bool(vault_runtime.active().search("golden")))
    await world.typed("I prefer golden notebooks.")
    await _until(lambda: len(world.reviews) == 2)
    await _until(lambda: len(world.loop._tasks) == 1)  # The scheduled vault upkeep remains.
    assert len(vault_runtime.active().search("golden")) == 1


async def test_failed_chat_remember_tool_does_not_drop_the_request(world):
    await world.typed("Remember that marigold is my project color.")
    await _until(lambda: bool(vault_runtime.active().search("marigold")))
    assert world.reviews == []


async def test_voice_lookup_for_an_automatic_response_model_uses_the_real_search_tool(world):
    fact = "The jasper catalogue is kept in the blue cabinet."
    vault_runtime.active().remember(fact, "episode")
    provider = gemini_like_provider()
    call = await world.open_call(provider, "lookup-proof")
    try:
        assert fact not in provider.opened_with[0].instructions
        assert "jarvis_memory_search" in {tool["name"] for tool in provider.opened_with[0].tools}
        await _event(call, "input_transcript", "Where is the jasper catalogue?", is_final=True)
        await _event(
            call, "tool_call", call_id="lookup-1", tool_name="jarvis_memory_search",
            tool_args={"query": "jasper catalogue"},
        )
        await asyncio.wait_for(provider.connection.tool_result_sent.wait(), 10)
        result = provider.connection.tool_results[-1][2]
        assert result["success"]
        assert result["output"]["memories"][0]["text"] == fact
    finally:
        await call.end()

    await world.typed("Where is the jasper catalogue?")
    assert fact in world.prompts[-1][1]


async def test_voice_tool_result_requires_fresh_approval_and_applies_once(world):
    provider = gemini_like_provider()
    target = world.path.with_name("receipt.txt")
    executed = []

    async def record(event):
        if event.tool_name == "Write" and event.success:
            executed.append(event)

    world.bus.subscribe(ActionExecuted, record)
    call = await world.open_call(provider, "approval-proof")

    async def invoke(call_id, name, args):
        connection = provider.connection
        connection.tool_result_sent.clear()
        await _event(call, "tool_call", call_id=call_id, tool_name=name, tool_args=args)
        await asyncio.wait_for(connection.tool_result_sent.wait(), 10)
        return connection.tool_results[-1][2]

    try:
        await _event(call, "input_transcript", "Write a receipt file.", is_final=True)
        receipt = await invoke("propose", "call_tool", {
            "name": "Write",
            "arguments_json": json.dumps({"file_path": target.name, "content": "Verified."}),
        })
        assert receipt.get("confirmation_required") and not target.exists(), receipt
        approval = {"approval_id": receipt["approval_id"]}
        early = await invoke("too-early", "confirm_action", approval)
        assert not early["success"] and not target.exists()
        await _event(call, "output_transcript_delta", "May I write it?")
        await _event(call, "input_transcript", "Yes.", is_final=True)
        approved = await invoke("yes", "confirm_action", approval)
        assert approved["success"] and target.read_text(encoding="utf-8") == "Verified."
        repeat = await invoke("yes-again", "confirm_action", approval)
        assert not repeat["success"] and len(executed) == 1
    finally:
        await call.end()
