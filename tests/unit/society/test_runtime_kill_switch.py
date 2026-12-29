"""The Society kill switch stops only Society-owned chat turns."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.agent_chat.store import AgentChatStore
from dodaios.society.events import MsgType
from dodaios.society.runtime import SocietyRuntime
from tests.fakes.fake_agent_chat import FakeChatService


class CancellableChat(FakeChatService):
    def __init__(self, store: AgentChatStore) -> None:
        super().__init__(store)
        self._running: dict[str, SimpleNamespace] = {}
        self.signaled: list[str] = []
        self.cancelled: list[str] = []

    def signal_cancel(self, session_id: str) -> bool:
        self.signaled.append(session_id)
        return True

    async def cancel(self, session_id: str) -> bool:
        self.cancelled.append(session_id)
        return True


async def test_kill_switch_cancels_active_society_chats_only(tmp_path: Path):
    chat_store = AgentChatStore(tmp_path / "chat.db")
    chat = CancellableChat(chat_store)
    ids = (
        ("society:scout", "society"),
        ("society:scout:routine:one", "society"),
        ("agent:ordinary", "agent"),
    )
    for session_id, surface in ids:
        chat_store.create_session(
            session_id=session_id,
            surface=surface,
            provider="openai",
            model="test",
            effort="",
            cwd=str(tmp_path),
            permission_mode="ask",
        )
        chat._running[session_id] = SimpleNamespace(task=object())
    runtime = SocietyRuntime(
        tmp_path, seed_starter_team=False, chat_service=lambda: chat
    )
    await runtime.ensure_started()
    try:
        result = await runtime.engage_kill_switch()
        assert result["engaged"]
        assert await runtime.store.kill_switch()
        assert set(chat.signaled) == {"society:scout", "society:scout:routine:one"}
        assert set(chat.cancelled) == set(chat.signaled)
    finally:
        await runtime.close()
        chat_store.close()


@pytest.mark.parametrize("released", [False, True])
@pytest.mark.parametrize("window", ["preflight", "dispatch"])
async def test_no_mission_runs_on_after_the_stop_answered(
    tmp_path: Path, monkeypatch, window, released
):
    """A mission that was on its way when the stop was pressed is refused or cancelled."""
    entered, go = asyncio.Event(), asyncio.Event()
    started: list[str] = []
    cancelled: list[str] = []

    async def dispatch(**_kwargs) -> str:
        entered.set()
        await go.wait()
        started.append("m-1")
        return "m-1"

    async def cancel(mission_id: str) -> None:
        cancelled.append(mission_id)

    missions = SimpleNamespace(dispatch=dispatch, cancel=cancel)
    runtime = SocietyRuntime(tmp_path, seed_starter_team=False, mission_manager=lambda: missions)
    await runtime.ensure_started()

    async def slow_preflight(*_seat) -> None:
        entered.set()
        await go.wait()

    seat = {"provider": "openai", "model": "m"} if window == "preflight" else {}
    monkeypatch.setattr(runtime.scheduler, "_preflight", slow_preflight)
    try:
        await runtime.roster.create(name="Scout", **seat)
        job = asyncio.create_task(
            runtime.say(
                from_agent="user", to_agent="scout", text="Refactor", msg_type=MsgType.ASSIGN,
                payload={"runner": "mission"},
            )
        )
        await asyncio.wait_for(entered.wait(), 10)
        assert (await runtime.engage_kill_switch())["engaged"]
        if released:  # the stop still counts for what was on its way
            await runtime.release_kill_switch()
        go.set()
        trail = [e.msg_type for e in await runtime.store.events_for_trace((await job).trace_id)]
        assert started == cancelled and (await runtime.status())["active_runs"] == 0
        assert MsgType.CLAIM not in trail and MsgType.VETO in trail
    finally:
        go.set()
        await runtime.close()


@pytest.mark.parametrize("payload", [{"runner": "mission"}, {}], ids=["asked", "no-chat"])
async def test_a_sandbox_agents_work_never_becomes_a_host_mission(tmp_path: Path, payload):
    prompts: list[str] = []

    async def dispatch(**kwargs) -> str:
        prompts.append(kwargs["prompt"])
        return "m-1"

    runtime = SocietyRuntime(
        tmp_path, seed_starter_team=False,
        mission_manager=lambda: SimpleNamespace(dispatch=dispatch),
    )
    await runtime.ensure_started()
    try:
        await runtime.roster.create(
            name="Box", provider="openai", execution_environment="sandbox"
        )
        sent = await runtime.say(
            from_agent="user", to_agent="box", text="Run it", msg_type=MsgType.ASSIGN,
            payload=payload,
        )
        veto = (await runtime.store.events_for_trace(sent.trace_id))[-1]
        assert prompts == [] and veto.msg_type is MsgType.VETO
        assert veto.payload["reason"] == "blocked_by_policy"
    finally:
        await runtime.close()
