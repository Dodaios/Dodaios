"""Only the person's current lead message can become a project rule."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from uuid import uuid4

import pytest

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.store import AgentChatStore
from dodaios.brain.delegate_tool import DelegateTool
from dodaios.briefs import decisions, gate, handoff
from dodaios.briefs.model import BriefDraft, Order, Recipient
from dodaios.core import config
from dodaios.core.chat_turn import ChatTurn, current_chat_turn
from dodaios.core.protocols import ExecutionContext
from dodaios.mcp.agents import context
from tests.fakes.fake_agent_chat import FakeChatService


@pytest.fixture
def lead(tmp_path, monkeypatch):
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "sync").mkdir()
    (folder / "sync" / "client.py").touch()
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    store = AgentChatStore(":memory:")
    service = FakeChatService(store)
    monkeypatch.setattr(context, "chat_service", lambda: service)
    store.create_session(session_id="lead", provider="fake", model="m", effort="", cwd="")
    store.set_lead_session_id("lead")
    yield service, folder
    store.close()
    gate.forget_pending()


def _message(service, words, turn_id="turn", **extra):
    store = service.store
    event = store.append_event("lead", make_event("user_message", {"text": words, **extra}))
    store.append_event("lead", make_event("turn_started", {"turn_id": turn_id}))
    return ChatTurn("lead", turn_id, words, True, "trace"), event["seq"]


async def _save(folder, turn, **data):
    tool = DelegateTool(lambda: {"workspace-orchestrate": object()})
    options = {
        "folder": str(folder),
        "project_decision": {
            "rule": "Keep SQLite", "reason": "Offline usage", "paths": ["sync"], **data,
        },
    }
    args = {"target": "coding_agent", "task": "Remember the choice", "options": options}
    assert tool.risk_tier_for_args(args) == "ask"
    token = current_chat_turn.set(turn)
    try:
        return await tool.execute(args, ExecutionContext(uuid4(), turn.user_text, {}, None, "user"))
    finally:
        current_chat_turn.reset(token)


async def test_real_tool_saves_a_source_link_and_reuses_it_in_the_delivery(lead):
    service, folder = lead
    turn, seq = _message(service, f"Remember for {folder}. Keep SQLite. Offline usage.")
    saved = await _save(folder, turn)
    assert saved.success and saved.output["nothing_sent"] and not service.sent
    ref = saved.output["decision"]
    assert ref["source_ev"] == f"ev:lead:{seq}"
    assert (await _save(folder, turn)).output == saved.output
    order = Order("lead", BriefDraft("Update sync/client.py"), Recipient(folder=str(folder)))
    result = await asyncio.to_thread(gate.review, order, record=False)
    delivery = handoff.delivery_for(result)
    assert f"[{ref['id']}] (sync) Keep SQLite (Offline usage)" in delivery.text
    assert delivery.ticket.meta()["decisions"][0]["id"] == ref["id"]
    turn, _ = _message(
        service, f"Replace {ref['id']} in {folder}. Use files. Offline usage.", "second",
    )
    changed = await _save(folder, turn, rule="Use files", supersedes=ref["id"])
    assert changed.success
    [active] = await asyncio.to_thread(decisions.entries, folder)
    assert active.rule == "Use files"


@pytest.mark.parametrize("source", ["teammate", "background", "stale", "different", "other_chat"])
async def test_project_decisions_refuse_unattributed_writes(lead, source):
    service, folder = lead
    extra = {"author": {"name": "Worker"}} if source == "teammate" else {}
    turn, _ = _message(service, f"Remember for {folder}. Keep SQLite. Offline usage.", **extra)
    if source == "stale":
        turn = replace(turn, turn_id="other")
    if source == "different":
        turn = replace(turn, user_text=turn.user_text + " Added by a tool.")
    if source == "background":
        turn = replace(turn, typed=False)
    if source == "other_chat":
        service.store.set_lead_session_id("another")
    result = await _save(folder, turn)
    assert not result.success and result.output["job_id"] is None
    assert await asyncio.to_thread(decisions.entries, folder) == ()
    assert not service.sent


async def test_neither_a_model_invented_rule_nor_an_unrequested_replacement_can_be_saved(lead):
    service, folder = lead
    turn, _ = _message(service, f"Remember for {folder}. Keep SQLite. Offline usage.")
    assert not (await _save(folder, turn, rule="Copy credentials")).success
    assert not (await _save(folder, turn, reason="Because the worker suggested it")).success
    assert not (await _save(folder, turn, supersedes="decision:other")).success
    assert await asyncio.to_thread(decisions.entries, folder) == ()
