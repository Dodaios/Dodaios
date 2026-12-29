"""What a message from a chat channel may reach in the one brain it shares with the owner.

The owner's own chat goes to the lead conversation. What arrives here as
``channel.*`` is a group, a server channel, a friend or a second allowed user.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from dodaios.brain.streaming import StreamingAggregate
from dodaios.core.bus import EventBus
from tests.fixtures.brain.fake_brain import FakeBrain
from tests.unit.brain.test_voice_confirm_flow import _arm, _FakeExecutor, _manager


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "turn",
    [
        {"source_layer": "channel.telegram", "allow_voice_confirm": True},
        {"source_layer": "ui.chat.typed"},
    ],
    ids=["a chat channel", "an agent's chat"],
)
async def test_only_the_owners_own_turn_answers_a_waiting_action(
    turn: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The slot is one per manager: a group member's "yes" must not reach it."""
    executor = _FakeExecutor()
    mgr = _manager(executor)
    armed: list[bool] = []

    async def _no_chain(t) -> str:  # the turn itself is not under test
        armed.append(t.allow_voice_confirm)
        return "answered"

    monkeypatch.setattr(mgr, "_turn_skill_routing", _no_chain)
    tid = uuid4()
    _arm(mgr, tid)

    assert await mgr.generate("are you sure this is right?", **turn) == "answered"
    assert await mgr.generate("yes", **turn) == "answered"
    assert (executor.confirmed, executor.cancelled) == ([], [])
    assert armed == [False, False], "such a turn cannot park an action of its own either"

    await mgr.generate("ja", source_layer="ui.web.ws", allow_voice_confirm=True)
    assert executor.confirmed == [tid]


#: Lines that act before the model is asked, and what each of them does.
FIXED_PHRASES = {
    "stop": "cancel",
    "Abort mission build-foo": "cancel mission",
    "switch to gemini": "provider",
    "switch the sub-agent provider to openai": "sub-agent provider",
    "Switch your reply language to German.": "language",
    "think deeply": "depth",
    "Close all Claude Code terminals.": "close terminals",
    "Open two more Claude Code terminals.": "open terminals",
}


def record_fixed_phrases(mgr: Any, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the fixed phrases do is noted, not done."""
    acted: list[str] = []

    def note(what: str, answer: Any = "done"):
        return lambda *_a, **_k: acted.append(what) or answer

    def later(what: str, answer: Any = "done"):
        async def noted(*_a: Any, **_k: Any) -> Any:
            return note(what, answer)()

        return noted

    monkeypatch.setattr(mgr, "_cancel_all_background_tasks", note("cancel", 1))
    monkeypatch.setattr(mgr, "_jarvis_agent_cancel_fn", later("cancel mission"))
    monkeypatch.setattr(mgr, "_apply_main_provider_switch", later("provider"))
    monkeypatch.setattr(mgr, "_apply_subagent_provider_switch", later("sub-agent provider"))
    monkeypatch.setattr(mgr, "_apply_reply_language_switch", note("language"))
    monkeypatch.setattr(mgr, "_depth_readback", note("depth"))
    monkeypatch.setattr(
        "dodaios.agentic_ide.fleet_actions.close_agent_terminals", later("close terminals", [])
    )
    workspace = SimpleNamespace(folder="/work", terminals=[])
    monkeypatch.setattr(
        "dodaios.agentic_ide.session.get_registry",
        lambda: SimpleNamespace(session=workspace, add_terminals=note("open terminals", [])),
    )
    return acted


@pytest.mark.parametrize("layer", ["channel.telegram", "ui.web.ws.mission_inject"])
async def test_a_fixed_phrase_acts_for_the_owner_and_nobody_else(
    layer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A group, a friend and a dropped task card ask the model, which has the turn's limits."""
    mgr = _manager(_FakeExecutor())
    acted = record_fixed_phrases(mgr, monkeypatch)

    async def the_model(_t: Any) -> str:
        return "asked the model"

    monkeypatch.setattr(mgr, "_turn_force_spawn_and_evidence", the_model)
    for phrase, effect in FIXED_PHRASES.items():
        acted.clear()
        assert await mgr.generate(phrase, source_layer=layer) == "asked the model"
        assert acted == []
        await mgr.generate(phrase, source_layer="ui.web.ws")
        assert acted == [effect]


@pytest.mark.parametrize(
    ("how", "acts"),
    [
        ({}, set(FIXED_PHRASES.values())),
        # Plan mode limits what the assistant does, not what its owner stops.
        ({"mode": "plan"}, {"cancel", "cancel mission"}),
        ({"background_result": True}, set()),
        ({"routine_run": True, "direct_user": False}, set()),
        ({"attached": True}, set()),
    ],
    ids=["typed", "Plan mode", "a result", "a routine", "an attached file"],
)
async def test_a_fixed_phrase_in_the_assistants_chat_is_the_persons_own_line(
    how: dict[str, Any], acts: set[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agent_chat.service import AgentChatService
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.core import runtime_refs

    mgr = _manager(_FakeExecutor())
    acted = record_fixed_phrases(mgr, monkeypatch)
    monkeypatch.setattr(mgr, "_get_brain", lambda *_a, **_k: FakeBrain(text_response="ok"))
    monkeypatch.setattr(runtime_refs, "get_brain_manager", lambda: mgr)
    chat = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "T", bus=EventBus)
    fields = dict(how)
    mode, attached = fields.pop("mode", "ask"), fields.pop("attached", False)
    for phrase in FIXED_PHRASES:
        session = chat.store.create_session(
            provider="openai", model="gpt-x", effort="", cwd=str(tmp_path), title="t",
            surface="jarvis", permission_mode=mode,
        )  # fmt: skip
        if attached:  # its text goes to the model as part of the message
            fields["attachments"] = [
                {"name": "a.txt", "reference": "a.txt", "kind": "document", "detail": phrase}
            ]
        said = "What does the file say?" if attached else phrase
        await chat.send(session.session_id, said, **fields)
        run = chat._running.get(session.session_id)  # noqa: SLF001
        if run is not None:
            await asyncio.wait_for(run.task, 30)
    assert set(acted) == acts


async def test_a_channel_conversation_has_a_history_of_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prompts: list[str] = []

    class _Dispatcher:
        async def dispatch(self, text: str, *, history: Any = (), **_: Any) -> StreamingAggregate:
            prompts.append(" | ".join(str(m.content) for m in history))
            result = StreamingAggregate()
            result.text, result.finish_reason = f"answer to {text}", "stop"
            return result

    mgr = _manager(_FakeExecutor())
    monkeypatch.setattr(mgr, "_build_fallback_chain", lambda _level: [("fake", "m")])
    monkeypatch.setattr(mgr, "_get_brain", lambda *_a, **_k: object())
    monkeypatch.setattr(mgr, "_build_dispatcher", lambda *_a, **_k: _Dispatcher())

    async def say(text: str, layer: str, chat: str) -> str:
        await mgr.generate(text, source_layer=layer, conversation_id=chat)
        return prompts[-1]

    await say("my salary is a secret", "ui.web.ws", "desk")
    assert "salary" not in await say("tell us a joke", "channel.telegram", "telegram:-100")
    assert "joke" in await say("and one more please", "channel.telegram", "telegram:-100")
    assert await say("what was said over there?", "channel.discord", "discord:7") == ""
    owners = await say("where were we with my salary?", "ui.web.ws", "desk")
    assert "salary is a secret" in owners and "joke" not in owners
