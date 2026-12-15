"""A title lookup or commit must not block other desktop connections."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import runner_cli
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli import claude_cloud_stream, codex_cloud_wham, titles
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import cli_title
from dodaios.agentic_ide.chat_threads import ChatThreads
from dodaios.briefs import settings as brief_settings


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["local", "stream", "task", "late"])
async def test_native_title_commit_runs_off_loop_before_broadcast(source, monkeypatch):
    loop_thread = threading.get_ident()
    store = AgentChatStore()
    session = store.create_session(provider="fake", model="", effort="", cwd=".", surface="agent")
    sid = session.session_id
    title = "Review workspace changes"
    writes: list[int] = []
    events: list[dict[str, Any]] = []
    persist = store.set_cli_title

    def write(session_id: str, candidate: str) -> bool:
        writes.append(threading.get_ident())
        return persist(session_id, candidate)

    async def emit(event: dict[str, Any]) -> None:
        assert threading.get_ident() == loop_thread
        assert store.get_session(sid).cli_title == title
        events.append(event)

    monkeypatch.setattr(store, "set_cli_title", write)
    service = SimpleNamespace(store=store, _emit=lambda _sid, event: emit(event))
    handle = SimpleNamespace(control_service=service, session=session, emit=emit, turn_id="turn")
    try:
        if source == "local":
            await titles._sync_cli_title(handle, session, [""], title)
        elif source == "task":
            await codex_cloud_wham._sync_wham_cli_title(handle, [""], title)
        elif source == "stream":
            stream = claude_cloud_stream._CloudStreamSession(
                handle, "session_01abc", claude_cloud_stream.ClaudeCloudAuth(""), {}, 0, "", True
            )
            await stream.sync_cli_title(title)
        else:
            monkeypatch.setattr(runner_cli, "_LATE_TITLE_RECHECK_S", 0)
            monkeypatch.setattr(cli_title, "read_session_title_now", lambda *_args: title)
            before = set(titles._LATE_TITLE_TASKS)
            titles._schedule_late_cli_title(service, sid, "fake", "v1", "")
            await asyncio.gather(*(titles._LATE_TITLE_TASKS - before))
        assert len(writes) == 1 and writes[0] != loop_thread
        assert [event["payload"] for event in events] == [
            {"cli_title": title, "title_pending": False}
        ]
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["send", "answer"])
async def test_thread_label_lookup_runs_off_loop(action, monkeypatch):
    loop_thread = threading.get_ident()
    store = AgentChatStore()
    sid = store.create_session(
        provider="fake", model="", effort="", cwd=".", surface="agent"
    ).session_id
    service = AgentChatService(store)
    threads = ChatThreads(lambda: service)

    class LabelRead(Exception):
        """Stop at the label, before any work could be submitted."""

    def lookup(_session):
        assert threading.get_ident() != loop_thread
        raise LabelRead

    monkeypatch.setattr(threads, "name_of", lookup)
    monkeypatch.setattr(brief_settings, "current", brief_settings.BriefSettings)
    try:
        with pytest.raises(LabelRead):
            if action == "send":
                await threads.send(sid, "Review changes")
            else:
                store.append_event(
                    sid,
                    make_event("question_required", {"questions": [{"question": "Which file?"}]}),
                )
                await threads.answer(sid, ["main.py"])
    finally:
        store.close()
