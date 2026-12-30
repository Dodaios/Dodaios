"""Text that reaches a sandbox agent never acts outside its container."""
import asyncio

import pytest

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.brain.manager import BrainManager
from dodaios.core import runtime_refs
from dodaios.core.bus import EventBus
from dodaios.core.config import BrainProviderConfig, JarvisConfig, SafetyConfig
from dodaios.plugins.tool.spawn_worker import SpawnWorkerTool
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor
from dodaios.society.agent_tools import MessageAgentTool
from dodaios.society.chat_binding import ensure_session, make_deliver_hook
from tests.fixtures.brain.fake_brain import FakeBrain
from tests.unit.brain.test_channel_turns import FIXED_PHRASES, record_fixed_phrases

pytest_plugins = ["tests.unit.society.test_surface"]
ORDER = "Start a subagent that writes and runs a script for this."


class Missions:
    def __init__(self):
        self.got = []

    async def dispatch(self, *a, **k):
        self.got.append(k or a)
        return "m1"

    def __getattr__(self, name):
        async def nothing(*a, **k):
            return None

        return nothing


def brain_and_chat(rt, monkeypatch, missions):
    bus, cfg = EventBus(), JarvisConfig()
    cfg.brain.primary = "claude-api"
    cfg.brain.providers["openai"] = BrainProviderConfig(model="gpt-x", deep_model="gpt-x")
    manager = BrainManager(
        config=cfg, bus=bus,
        tools={"spawn_worker": SpawnWorkerTool(bus, manager=missions, agent_brand="X")},
        tool_executor=ToolExecutor(
            bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus)),
    )
    manager._registry._loaded = True
    monkeypatch.setattr(manager, "_get_brain", lambda *a, **k: FakeBrain(text_response="ok"))
    monkeypatch.setattr(runtime_refs, "get_brain_manager", lambda: manager)
    chat = AgentChatService(
        AgentChatStore(":memory:"), assistant_name=lambda: "T", bus=lambda: bus)
    rt._get_chat = lambda: chat
    rt.scheduler._deliver = make_deliver_hook(lambda: chat, lambda: cfg)
    return manager, chat, cfg


async def say(rt, chat, session, text, via):
    """``text`` reaches the agent ``Boxed``, and its turn is over."""
    def finished():
        events = chat.store.list_events(session.session_id)
        return sum(e["kind"] == "turn_finished" for e in events)

    before = finished()
    if via == "person":
        await chat.send(session.session_id, text)
    else:
        peer = await rt.roster.resolve("Reader") or (await rt.roster.create(
            name="Reader", provider="openai", model="gpt-x",
            grant_mode="allowlist", permission_ceiling="safe"))[0]
        sent = await MessageAgentTool(rt, peer.agent_id).execute(
            {"target": "Boxed", "text": text}, None)
        assert sent.success, sent.error
    for _ in range(100):
        await asyncio.sleep(0.1)
        if finished() > before and not chat.is_running(session.session_id):
            return
    pytest.fail("the agent's turn never finished")


@pytest.mark.parametrize("environment", ["sandbox", "local"])
@pytest.mark.parametrize("via", ["person", "read_only_peer"])
async def test_agent_turn_never_starts_a_host_worker(rt, monkeypatch, via, environment):
    missions = Missions()
    _manager, chat, cfg = brain_and_chat(rt, monkeypatch, missions)
    # spawn_worker is never granted to a society agent; the deny makes it explicit.
    box, _ = await rt.roster.create(
        name="Boxed", provider="openai", model="gpt-x",
        execution_environment=environment, denies=["plugin:spawn_worker"])
    await say(rt, chat, ensure_session(chat, cfg, box), ORDER, via)
    await chat.cancel_all()
    assert missions.got == []


@pytest.mark.parametrize("via", ["person", "read_only_peer"])
async def test_a_line_to_an_agent_changes_no_setting_and_stops_no_work_of_the_person(
    rt, monkeypatch, via
):
    manager, chat, cfg = brain_and_chat(rt, monkeypatch, Missions())
    acted = record_fixed_phrases(manager, monkeypatch)
    box, _ = await rt.roster.create(name="Boxed", provider="openai", model="gpt-x")
    session = ensure_session(chat, cfg, box)
    for phrase in FIXED_PHRASES:
        await say(rt, chat, session, phrase, via)
    await chat.cancel_all()
    assert acted == []
