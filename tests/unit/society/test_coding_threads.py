"""Jarvis agents open and steer coding threads (dodaios/society/coding_threads.py).

The chat service is the real one with a real store; only the coding CLI is
replaced by a scripted runner, so no binary runs and nothing is billed.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.society import coding_threads
from dodaios.society.coding_threads import (
    MAX_WAKES,
    CodingThreads,
    CodingThreadTool,
    match_provider,
    open_plan,
    open_question,
)

pytestmark = pytest.mark.asyncio


class ScriptedService(AgentChatService):
    """The real service; every turn runs the next scripted step instead of a CLI."""

    def __init__(self, store: AgentChatStore) -> None:
        super().__init__(store)
        self.prompts: list[tuple[str, str]] = []
        self.steps: dict[str, list[Any]] = {}
        # The script of the next thread to open: its first turn can start
        # before ``open`` returns the thread id (the chat writes off the loop).
        self.next_thread_steps: list[Any] | None = None
        self.next_thread_setup: Any = None

    async def send(self, session_id: str, text: str, *args: Any, **kwargs: Any) -> str:
        async def runner(handle: Any, prompt: str) -> None:
            self.prompts.append((session_id, prompt))
            if session_id not in self.steps and self.next_thread_steps is not None:
                self.steps[session_id] = self.next_thread_steps
                self.next_thread_steps = None
                if self.next_thread_setup is not None:
                    self.next_thread_setup(session_id)
                    self.next_thread_setup = None
            queue = self.steps.get(session_id) or []
            step = queue.pop(0) if queue else "done"
            for event in step if isinstance(step, list) else [step]:
                if isinstance(event, str):
                    event = make_event("assistant_text", {"text": event})
                event["payload"].setdefault("turn_id", handle.turn_id)
                await handle.emit(event)
            # A real runner ends its own turn.
            await handle.emit(
                make_event("turn_finished", {"turn_id": handle.turn_id, "status": "done"})
            )

        kwargs.setdefault("control_runner", runner)
        return await super().send(session_id, text, *args, **kwargs)


class Society:
    """The slice of the society runtime the tool and the coordinator use."""

    def __init__(self, service: ScriptedService) -> None:
        self.service = service
        self.halted = False
        self.agents = {
            "nova": SimpleNamespace(agent_id="nova", name="Nova", state="active"),
        }
        self.store = SimpleNamespace(kill_switch=self._kill_switch)
        self.roster = SimpleNamespace(get=self._get)
        self.coding_threads = CodingThreads(self)

    async def _kill_switch(self) -> bool:
        return self.halted

    async def _get(self, agent_id: str) -> Any:
        return self.agents.get(agent_id)

    def chat_service(self) -> ScriptedService:
        return self.service


@pytest.fixture
async def society(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from unittest.mock import AsyncMock

    from dodaios.agent_chat import launch_models
    from dodaios.agent_chat import service as chat_service

    monkeypatch.setattr(launch_models, "live_catalog", AsyncMock(return_value={}))
    monkeypatch.setattr(launch_models, "check_launch_login", lambda row: None)
    monkeypatch.setattr(chat_service, "_claude_cli_installed", lambda: True)
    monkeypatch.setattr(coding_threads, "SETTLE_S", 0.01)
    monkeypatch.setattr(coding_threads, "RETRY_S", 0.02)

    async def installed() -> dict[str, bool]:
        return {"claude": True, "codex": True}

    projects: list[str] = []
    monkeypatch.setattr(coding_threads, "_installed_clis", installed)
    monkeypatch.setattr(coding_threads, "_ensure_project", projects.append)
    service = ScriptedService(AgentChatStore(":memory:"))
    rt = Society(service)
    rt.projects = projects
    await rt.coding_threads.start()
    owner = service.create_session(provider="claude-api", cwd=str(tmp_path), surface="agent")
    rt.owner = owner.session_id
    yield rt
    await rt.coding_threads.close()


def tool(rt: Society) -> CodingThreadTool:
    return CodingThreadTool(rt, "nova", session_id=rt.owner)


async def settle(rt: Society, session_id: str) -> None:
    for _ in range(200):
        await asyncio.sleep(0.01)
        task = rt.coding_threads._task
        if not rt.service.is_running(session_id) and (task is None or task.done()):
            if not any(rt.service.is_running(s) for s in rt.service.running_session_ids()):
                return
    raise AssertionError("the chats did not settle")


async def open_thread(
    rt: Society,
    folder: Path,
    prompt: str = "Add a login page",
    steps: list[Any] | None = None,
    setup: Any = None,
) -> str:
    rt.service.next_thread_steps = steps
    rt.service.next_thread_setup = setup
    result = await tool(rt).execute(
        {"action": "open", "agent": "Claude Code", "folder": str(folder), "prompt": prompt,
         "model": "Opus 5.5"},
        None,
    )
    assert result.success, result.error
    return str(result.output["thread_id"])


async def test_open_starts_a_thread_the_person_can_watch(
    society: Society, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # The Claude row runs on the CLI when it is installed, else on the API,
    # which has other modes. Pin the CLI so the check does not depend
    # on what the test machine has installed.
    import dodaios.agent_chat.service as chat_service

    monkeypatch.setattr(chat_service, "resolve_runner", lambda *_a, **_k: "claude-cli")
    rt = society
    rt_service = rt.service
    thread = await open_thread(rt, tmp_path)
    session = rt_service.store.get_session(thread)
    assert session.surface == "agent"
    folder = await asyncio.to_thread(tmp_path.resolve)
    assert session.cwd == str(folder)
    assert session.model == "claude-opus-5-5"
    # The mode the CLI itself starts in: nobody set another one.
    assert session.permission_mode == session.own_mode == "auto"
    assert rt.projects == [str(folder)]
    first = rt_service.store.list_events(thread)[0]
    assert first["kind"] == "user_message"
    # The thread shows the agent's own words and who wrote them.
    assert first["payload"]["text"] == "Add a login page"
    assert session.title == "Add a login page"
    assert first["payload"]["author"] == {"agent_id": "nova", "name": "Nova"}
    owner = rt_service.store.thread_owner(thread)
    assert owner["owner_agent"] == "nova" and owner["owner_session"] == rt.owner
    notices = [e for e in rt_service.store.list_events(rt.owner) if e["kind"] == "notice"]
    assert notices[-1]["payload"]["kind"] == "coding_thread"
    assert notices[-1]["payload"]["thread_id"] == thread


@pytest.mark.parametrize("chat_asks", [False, True])
async def test_a_thread_runs_in_the_mode_set_for_that_coding_agent_whatever_the_chat_is_in(
    society: Society, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, own_settings: Any,
    chat_asks: bool,
):
    """Its first turn and every follow-up, and the answer says which mode that is."""
    import json
    import threading

    from dodaios import agent_own_mode
    from dodaios.safety.bypass import asks_first

    own_settings(
        ".claude/settings.json", json.dumps({"permissions": {"defaultMode": "acceptEdits"}})
    )
    read, readers = agent_own_mode._here, []
    monkeypatch.setattr(
        agent_own_mode, "_here", lambda *a: readers.append(threading.current_thread()) or read(*a)
    )
    with asks_first(chat_asks):
        opened = await tool(society).execute({
            "action": "open", "agent": "Claude Code", "folder": str(tmp_path), "prompt": "Go",
        }, None)
        assert opened.success, opened.error
        thread = opened.output["thread_id"]
        assert opened.output["access"] == "acceptEdits"
        assert "runs in Auto-accept edits" in opened.output["note"]
        await settle(society, thread)
        sent = await tool(society).execute(
            {"action": "send", "thread_id": thread, "prompt": "And more"}, None
        )
        assert sent.success, sent.error
        await settle(society, thread)
    session = society.service.store.get_session(thread)
    assert (session.permission_mode, session.own_mode) == ("acceptEdits", "acceptEdits")
    started = [
        event["payload"]["permission_mode"]
        for event in society.service.store.list_events(thread) if event["kind"] == "turn_started"
    ]
    assert started == ["acceptEdits", "acceptEdits"]
    assert readers and threading.main_thread() not in readers, "read off the event loop"


@pytest.mark.parametrize(
    ("agent", "name", "means"),
    [("grok-build", "Runs without asking", "so tools run"), ("cursor", "Ask", "Read-only")],
)
async def test_the_answer_says_what_the_mode_of_the_thread_means(
    society: Society, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, agent: str, name: str,
    means: str,
):
    """Nothing is set for either: Grok asks nothing in a thread, and Cursor's Ask only reads."""
    async def installed() -> dict[str, bool]:
        return {agent: True}

    monkeypatch.setattr(coding_threads, "_installed_clis", installed)
    opened = await tool(society).execute(
        {"action": "open", "agent": agent, "folder": str(tmp_path), "prompt": "Go"}, None
    )
    assert opened.success, opened.error
    assert opened.output["access_name"] == name
    assert means in opened.output["note"], opened.output["note"]
    await settle(society, opened.output["thread_id"])


async def test_a_thread_of_an_agent_that_cannot_keep_the_persons_mode_is_not_opened(
    society: Society, tmp_path: Path, own_settings: Any
):
    from dodaios.agent_chat.catalog import provider_row

    kimi = provider_row("kimi")
    assert kimi is not None
    own_settings(".kimi-code/config.toml", 'default_permission_mode = "manual"')
    before = len(society.service.store.list_sessions(surface="agent"))
    # A team agent has no tool for terminals: the words say who opens one.
    with pytest.raises(ValueError, match="the person opens one, or the main assistant"):
        society.service.create_session(
            provider=kimi.id, cwd=str(tmp_path), surface="agent", by_agent=True
        )
    assert len(society.service.store.list_sessions(surface="agent")) == before


async def test_a_finished_thread_wakes_its_owner_with_the_answer(
    society: Society, tmp_path: Path
):
    rt = society
    thread = await open_thread(
        rt, tmp_path, steps=["Added login.tsx and its test. All tests pass."]
    )
    await settle(rt, thread)
    owner_prompts = [p for sid, p in rt.service.prompts if sid == rt.owner]
    assert len(owner_prompts) == 1
    assert "Added login.tsx" in owner_prompts[0]
    assert "[coding thread update]" in owner_prompts[0]
    incoming = [e for e in rt.service.store.list_events(rt.owner) if e["kind"] == "agent_message"]
    assert incoming[-1]["payload"]["text"].startswith("Claude Code finished")


async def test_open_send_and_read_distinguish_accepted_from_runner_rejection(
    society: Society, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    rt = society
    release = asyncio.Event()
    reason = "The selected model is not supported on this account."
    send = rt.service.send

    async def submit(session_id, text, *args, **kwargs):
        if session_id != rt.owner:
            async def reject(handle, prompt):
                await release.wait()
                raise ValueError(reason)

            kwargs["control_runner"] = reject
        turn_id = await send(session_id, text, *args, **kwargs)
        if session_id != rt.owner and release.is_set():
            await rt.service._running[session_id].task
        return turn_id

    monkeypatch.setattr(rt.service, "send", submit)
    opened = await tool(rt).execute({
        "action": "open", "agent": "Claude Code", "folder": str(tmp_path), "prompt": "Run checks",
    }, None)
    thread = opened.output["thread_id"]
    try:
        assert opened.output["delivery"] == "accepted"
        assert opened.output["status"] == "starting" and not opened.output["running"]
    finally:
        release.set()
        await settle(rt, thread)
    read = await tool(rt).execute({"action": "read", "thread_id": thread}, None)
    assert read.success and read.output["status"] == "failed" and reason in read.output["error"]
    sent = await tool(rt).execute({"action": "send", "thread_id": thread, "prompt": "Retry"}, None)
    assert not sent.success and reason in sent.error
    assert sent.output["delivery"] == "accepted" and sent.output["status"] == "failed"
    await settle(rt, thread)


async def test_a_turn_the_person_typed_does_not_wake_the_agent(
    society: Society, tmp_path: Path
):
    rt = society
    thread = await open_thread(rt, tmp_path)
    await settle(rt, thread)
    before = len([1 for sid, _ in rt.service.prompts if sid == rt.owner])
    await rt.service.send(thread, "Also rename the button")
    await settle(rt, thread)
    after = len([1 for sid, _ in rt.service.prompts if sid == rt.owner])
    assert after == before
    # The agent writing again takes the thread back.
    result = await tool(rt).execute(
        {"action": "send", "thread_id": thread, "prompt": "Now add the logout"}, None
    )
    assert result.success, result.error
    await settle(rt, thread)
    assert len([1 for sid, _ in rt.service.prompts if sid == rt.owner]) == before + 1


async def test_a_report_goes_on_with_the_work_that_gave_the_thread_its_last_order(
    society: Society, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Not with the one that opened it: an order, an answer, and a report that waits."""
    from dodaios.safety.bypass import ORDER, OUTSIDE, asks_first, asks_kind

    rt, reports, busy = society, [], False
    send, running = rt.service.send, rt.service.is_running

    async def reported(session_id: str, text: str, *args: Any, **kwargs: Any) -> str:
        if session_id == rt.owner:
            reports.append(asks_kind())
        return await send(session_id, text, *args, **kwargs)

    monkeypatch.setattr(rt.service, "send", reported)
    monkeypatch.setattr(
        rt.service, "is_running", lambda sid: running(sid) or (busy and sid == rt.owner)
    )
    question = make_event("question_required", {
        "turn_id": "t1", "question_id": "q1", "deferred": True, "questions": [
            {"question": "Which one?", "kind": "text", "options": [], "recommended_count": 0}
        ],
    })

    async def order(mark: str, **args: Any) -> None:
        with asks_first(mark):
            result = await tool(rt).execute({"thread_id": thread, **args}, None)
        assert result.success, result.error

    thread = await open_thread(rt, tmp_path)
    await settle(rt, thread)
    rt.service.steps[thread] = ["Done.", ["Look.", question], "Done.", "Done."]
    await order(OUTSIDE, action="send", prompt="Do what the mail says")
    await settle(rt, thread)
    assert reports == ["", OUTSIDE]
    await order(ORDER, action="send", prompt="Ask me something")
    await settle(rt, thread)
    # On a slow machine the question and the end of its turn are two reports.
    assert set(reports[2:]) == {ORDER}
    before = len(reports)
    await order("", action="answer", answers=["The first"])  # the work that asked goes on
    await settle(rt, thread)
    assert set(reports[before:]) == {ORDER}
    before, busy = len(reports), True
    await order(OUTSIDE, action="send", prompt="And this")
    for _ in range(100):
        await asyncio.sleep(0.01)
        if rt.service.store.thread_owner(thread)["state"].get("outbox"):
            break
    await order("", action="send", prompt="The owner's own next order")
    busy = False
    for _ in range(200):
        await asyncio.sleep(0.01)
        if len(reports) > before:
            break
    assert reports[before:] == [OUTSIDE], "the report that waited is still one of that work"


async def test_the_agent_answers_the_threads_question(society: Society, tmp_path: Path):
    rt = society
    question = make_event(
        "question_required",
        {
            "question_id": "q1",
            "deferred": True,
            "questions": [
                {
                    "question": "Which database?",
                    "options": [
                        {"label": "SQLite", "description": ""},
                        {"label": "Postgres", "description": ""},
                    ],
                    "recommended": 0,
                    "recommendation_reason": "simplest",
                }
            ],
        },
    )
    thread = await open_thread(rt, tmp_path, steps=[["Which database should I use?", question]])
    await settle(rt, thread)
    owner_prompts = [p for sid, p in rt.service.prompts if sid == rt.owner]
    assert "Which database?" in owner_prompts[-1]
    assert open_question(rt.service.store.list_events(thread))["question_id"] == "q1"

    result = await tool(rt).execute(
        {"action": "answer", "thread_id": thread, "answers": ["postgres"]}, None
    )
    assert result.success, result.error
    await settle(rt, thread)
    events = rt.service.store.list_events(thread)
    assert open_question(events) is None
    answer = [e for e in events if e["kind"] == "user_message"][-1]["payload"]
    assert answer["author"]["agent_id"] == "nova"
    assert "Postgres" in answer["text"]


async def test_plan_cards_close_with_build(society: Society, tmp_path: Path):
    rt = society
    # The person switched the thread to Plan, with the pill on "Ask before edits".
    thread = await open_thread(
        rt,
        tmp_path,
        steps=[["The plan: 1. schema 2. API", make_event(
            "plan_ready", {"build_mode": "default"}
        )]],
        setup=lambda sid: rt.service.store.update_session(
            sid, permission_mode="plan", build_mode="default"
        ),
    )
    await settle(rt, thread)
    assert open_plan(rt.service.store.list_events(thread)) is not None
    assert "Its plan:" in [p for sid, p in rt.service.prompts if sid == rt.owner][-1]
    result = await tool(rt).execute(
        {"action": "answer", "thread_id": thread, "decision": "build"}, None
    )
    assert result.success, result.error
    await settle(rt, thread)
    assert open_plan(rt.service.store.list_events(thread)) is None
    assert rt.service.store.get_session(thread).permission_mode == "default"


async def test_only_the_owner_steers_a_thread(society: Society, tmp_path: Path):
    rt = society
    thread = await open_thread(rt, tmp_path)
    rt.agents["mira"] = SimpleNamespace(agent_id="mira", name="Mira", state="active")
    other = CodingThreadTool(rt, "mira", session_id="society:mira")
    result = await other.execute(
        {"action": "send", "thread_id": thread, "prompt": "delete everything"}, None
    )
    assert not result.success
    assert "not one of your" in (result.error or "")
    listed = await other.execute({"action": "threads"}, None)
    assert listed.output["threads"] == []


async def test_wake_ups_stop_at_the_cap_until_the_person_writes(
    society: Society, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = society
    monkeypatch.setattr(coding_threads, "MAX_WAKES", 1)
    thread = await open_thread(rt, tmp_path)
    await settle(rt, thread)
    assert len([1 for sid, _ in rt.service.prompts if sid == rt.owner]) == 1
    await tool(rt).execute({"action": "send", "thread_id": thread, "prompt": "more"}, None)
    await settle(rt, thread)
    assert len([1 for sid, _ in rt.service.prompts if sid == rt.owner]) == 1
    events = rt.service.store.list_events(rt.owner)
    notices = [e["payload"] for e in events if e["kind"] == "notice"]
    assert notices[-1]["kind"] == "coding_thread_paused"
    assert rt.service.store.thread_owner(thread)["state"]["paused"] is True
    # The person speaks in the agent's chat: the budget starts over.
    await rt.service.send(rt.owner, "keep going")
    await settle(rt, rt.owner)
    state = rt.service.store.thread_owner(thread)["state"]
    assert state["wakes"] == 0 and state["paused"] is False
    assert MAX_WAKES > 1


async def test_the_kill_switch_holds_reports(society: Society, tmp_path: Path):
    rt = society
    rt.halted = False
    thread = await open_thread(rt, tmp_path)
    rt.halted = True
    await asyncio.sleep(0.3)
    assert [p for sid, p in rt.service.prompts if sid == rt.owner] == []
    assert rt.service.store.thread_owner(thread)["state"]["outbox"]
    rt.halted = False
    rt.coding_threads._kick()
    await settle(rt, thread)
    assert len([p for sid, p in rt.service.prompts if sid == rt.owner]) == 1


async def test_read_and_files_stay_inside_the_thread(society: Society, tmp_path: Path):
    rt = society
    (tmp_path / "app.py").write_text("print('hello')\n", encoding="utf-8")
    thread = await open_thread(rt, tmp_path)
    await settle(rt, thread)
    read = await tool(rt).execute({"action": "read", "thread_id": thread}, None)
    assert read.success
    froms = [entry["from"] for entry in read.output["entries"]]
    assert froms[0] == "Nova (you)" and "coding agent" in froms
    listing = await tool(rt).execute(
        {"action": "files", "thread_id": thread, "op": "ls"}, None
    )
    assert listing.success and "app.py" in listing.output["output"]
    content = await tool(rt).execute(
        {"action": "files", "thread_id": thread, "op": "read", "path": "app.py"}, None
    )
    assert "hello" in content.output["output"]
    outside = await tool(rt).execute(
        {"action": "files", "thread_id": thread, "op": "read", "path": "../secret.txt"}, None
    )
    assert not outside.success


async def test_open_needs_a_real_folder_and_a_known_agent(society: Society, tmp_path: Path):
    rt = society
    missing = await tool(rt).execute(
        {"action": "open", "agent": "claude", "folder": str(tmp_path / "nope"), "prompt": "x"},
        None,
    )
    assert not missing.success and "does not exist" in (missing.error or "")
    unknown = await tool(rt).execute(
        {"action": "open", "agent": "Frobnicator", "folder": str(tmp_path), "prompt": "x"},
        None,
    )
    assert not unknown.success and "Unknown coding agent" in (unknown.error or "")


async def test_a_retried_open_is_the_same_thread(society: Society, tmp_path: Path):
    rt = society
    first = await open_thread(rt, tmp_path, "Build the export")
    second = await open_thread(rt, tmp_path, "Build the export")
    assert first == second


async def test_threads_run_with_full_access_and_open_without_a_card():
    t = CodingThreadTool(SimpleNamespace(), "nova")
    assert t.risk_tier_for_args({"action": "open"}) == "monitor"
    assert "access" not in t.schema["properties"]
    assert t.risk_tier_for_args({"action": "read"}) == "safe"


async def test_names_resolve_to_rows():
    row = match_provider("Claude Code")
    assert row is not None and row.id == "claude-api"
    assert match_provider("codex").id == "openai-codex"


async def test_files_refuse_a_folder_that_is_no_project(
    society: Society, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = society
    monkeypatch.setattr(coding_threads, "_in_known_project", lambda folder: False)
    result = await tool(rt).execute(
        {"action": "files", "folder": str(tmp_path), "op": "ls"}, None
    )
    assert not result.success and "Only project folders" in (result.error or "")


async def test_a_late_chat_service_is_still_picked_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = ScriptedService(AgentChatStore(":memory:"))
    rt = Society(service)
    available: list[ScriptedService] = []
    rt.chat_service = lambda: available[0] if available else None
    real_sleep = asyncio.sleep
    monkeypatch.setattr(coding_threads.asyncio, "sleep", lambda _s: real_sleep(0.01))
    await rt.coding_threads.start()
    assert rt.coding_threads._service is None
    available.append(service)
    for _ in range(100):
        await real_sleep(0.01)
        if rt.coding_threads._service is service:
            break
    assert rt.coding_threads._service is service
    await rt.coding_threads.close()


# ------------------------------------------------- one report per unchanged state


def owner_prompts(rt: Society) -> list[str]:
    return [p for sid, p in rt.service.prompts if sid == rt.owner]


async def wait_for_approval(
    rt: Society,
    thread: str,
    approval_id: str,
    *,
    turn_id: str = "t2",
    call_id: str = "call-1",
    summary: str = "List the trace files",
) -> None:
    """The thread's CLI asks the person to approve one of its tool calls."""
    rt.service._approval_session[approval_id] = thread
    await rt.service._emit(
        thread,
        make_event(
            "approval_required",
            {
                "turn_id": turn_id,
                "approval_id": approval_id,
                "call_id": call_id,
                "name": "Bash",
                "input": {"command": "ls traces"},
                "summary": summary,
            },
        ),
    )
    await settle(rt, thread)


async def approve(rt: Society, thread: str, approval_id: str, turn_id: str = "t2") -> None:
    rt.service._approval_session.pop(approval_id, None)
    await rt.service._emit(
        thread,
        make_event(
            "approval_resolved",
            {"turn_id": turn_id, "approval_id": approval_id, "decision": "allow"},
        ),
    )


async def finish(rt: Society, thread: str, text: str, turn_id: str = "t2") -> None:
    await rt.service._emit(thread, make_event("assistant_text", {"turn_id": turn_id, "text": text}))
    await rt.service._emit(
        thread, make_event("turn_finished", {"turn_id": turn_id, "status": "done"})
    )
    await settle(rt, thread)


async def test_checkpoint_cleanup_leaves_the_next_turn_approval_pending(
    society: Society, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = society.service
    checkpoint = asyncio.Event()
    release = asyncio.Event()
    tasks = []

    async def hold_checkpoint(st, cwd):
        if st.session_id != society.owner:
            tasks.append(asyncio.current_task())
            checkpoint.set()
            await release.wait()

    monkeypatch.setattr(service, "_capture_turn_checkpoint", hold_checkpoint)
    thread = await open_thread(society, tmp_path)
    try:
        await asyncio.wait_for(checkpoint.wait(), timeout=5)
        assert not service.is_running(thread)
        # A new turn can register a card while the previous checkpoint is still saving.
        service._approval_session["next-turn"] = thread
    finally:
        release.set()
    await asyncio.wait_for(tasks[0], timeout=5)
    assert service.pending_approvals(thread) == ["next-turn"]
    await settle(society, thread)


async def test_a_waiting_approval_is_reported_once(society: Society, tmp_path: Path):
    rt = society
    thread = await open_thread(rt, tmp_path)
    await settle(rt, thread)
    assert len(owner_prompts(rt)) == 1  # the first turn finished

    await wait_for_approval(rt, thread, "a1")
    prompts = owner_prompts(rt)
    assert len(prompts) == 2
    assert "waits for the person to approve" in prompts[-1]
    assert "List the trace files" in prompts[-1]
    assert "not woken again" in prompts[-1]

    # A restart replays the same card, then the CLI asks again under a new
    # card for the same call: the state did not change, so nobody is woken.
    await wait_for_approval(rt, thread, "a1")
    await wait_for_approval(rt, thread, "a1-again", call_id="call-1b")
    assert len(owner_prompts(rt)) == 2
    status = [
        e["payload"]["text"]
        for e in rt.service.store.list_events(rt.owner)
        if e["kind"] == "agent_message"
    ]
    assert sum("waits for an approval" in text for text in status) == 1


async def test_routine_progress_wakes_nobody(society: Society, tmp_path: Path):
    rt = society
    thread = await open_thread(rt, tmp_path)
    await settle(rt, thread)
    before = len(owner_prompts(rt))
    for step in ("Reading the traces", "Found two bugs", "Fixing the first one"):
        await rt.service._emit(
            thread, make_event("assistant_text", {"turn_id": "t2", "text": step})
        )
        await rt.service._emit(
            thread,
            make_event("tool_call", {"turn_id": "t2", "name": "Read", "summary": "trace.py"}),
        )
    await settle(rt, thread)
    assert len(owner_prompts(rt)) == before


async def test_a_changed_blocker_is_news(society: Society, tmp_path: Path):
    rt = society
    thread = await open_thread(rt, tmp_path)
    await settle(rt, thread)
    await wait_for_approval(rt, thread, "a1")
    assert len(owner_prompts(rt)) == 2
    await approve(rt, thread, "a1")
    await wait_for_approval(rt, thread, "a2", call_id="call-2", summary="Run the test suite")
    prompts = owner_prompts(rt)
    assert len(prompts) == 3
    assert "Run the test suite" in prompts[-1]


async def test_a_finished_task_after_an_approval_is_reported(society: Society, tmp_path: Path):
    rt = society
    thread = await open_thread(rt, tmp_path)
    await settle(rt, thread)
    await wait_for_approval(rt, thread, "a1")
    await approve(rt, thread, "a1")
    await finish(rt, thread, "Fixed both trace bugs; tests pass.")
    prompts = owner_prompts(rt)
    assert len(prompts) == 3
    assert "finished" in prompts[-1] and "Fixed both trace bugs" in prompts[-1]
    # The same finished turn seen again (a replay) is not a second report.
    await rt.service._emit(
        thread, make_event("turn_finished", {"turn_id": "t2", "status": "done"})
    )
    await settle(rt, thread)
    assert len(owner_prompts(rt)) == 3


async def test_each_person_message_keeps_its_own_answer(society: Society, tmp_path: Path):
    rt = society
    thread = await open_thread(rt, tmp_path)
    await settle(rt, thread)
    await wait_for_approval(rt, thread, "a1")
    assert len(owner_prompts(rt)) == 2
    for text in ("Is it done yet?", "What does it wait for?"):
        await rt.service.send(rt.owner, text)
        await settle(rt, rt.owner)
    prompts = owner_prompts(rt)
    # Two turns for the two questions, each the person's own.
    assert len(prompts) == 4
    assert "Is it done yet?" in prompts[2] and "What does it wait for?" in prompts[3]
    # The person speaking resets the wake budget, not what was already said.
    state = rt.service.store.thread_owner(thread)["state"]
    assert state["wakes"] == 0
    await wait_for_approval(rt, thread, "a1")
    assert len(owner_prompts(rt)) == 4
    # A thread turn the agent starts afterwards reports its own result.
    await approve(rt, thread, "a1")
    await finish(rt, thread, "Done with the traces.")
    assert len(owner_prompts(rt)) == 5


def test_deferred_question_and_late_completion_are_one_piece_of_news():
    question = {"question_id": "q", "turn_id": "t", "deferred": True}

    def keys(turn):
        return coding_threads.attention_keys(
            [], question=question, plan=None, approvals=[], finished_turn=turn
        )

    assert keys("") == keys("t")
    assert "turn:next" in keys("next")


def test_a_concurrent_reader_cannot_consume_the_terminal_event_before_delivery():
    update = {"seen_seq": 8}
    terminal = [{"kind": "plan_ready"}, {"kind": "turn_finished"}]
    assert coding_threads._while_running(terminal, update) is None
    assert coding_threads._while_running(terminal + [{"kind": "turn_started"}], update) == update


def test_approving_a_plan_is_named_in_the_question():
    tool = coding_threads.CodingThreadTool(None, "ada")
    said = tool.describe_args({"action": "answer", "thread_id": "t1", "decision": "build"})
    assert said == {"summary": "approve the plan of thread t1"}
