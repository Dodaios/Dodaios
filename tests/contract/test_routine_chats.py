"""Background runs keep identity, persistence and cancellation separate from chat."""

import asyncio

import pytest

from dodaios.agent_chat.store import AgentChatStore
from dodaios.society.routine_runner import run_owned_routine
from dodaios.society.routines import build_task_spec
from dodaios.tasks.runner import _owner_blocks_fallback
from dodaios.tasks.store import TaskStore
from tests.contract.test_society_continuity import world as world


def _beyond_routine_cards(events: list[dict]) -> list[dict]:
    """A run that did not finish leaves only the card that opens it in the agent's one chat."""
    return [
        e for e in events
        if not (e["kind"] == "notice" and e["payload"].get("kind") == "routine_run")
    ]


async def test_persisted_run_links_survive_reopening_without_loading_main_chat(world, tmp_path):
    runtime, service, main, _ = world
    store = TaskStore(tmp_path / "tasks.db")
    await store.init()
    runtime.task_services = lambda: (store, None)
    agent = await runtime.roster.get("mailbox")
    spec = build_task_spec(agent, title="Inbox", prompt="Read mail", schedule={"kind": "every"})
    task_id = str(await store.insert(spec))
    try:
        await run_owned_routine(runtime, task_id, spec.tags, spec.action.prompt)
        await run_owned_routine(runtime, task_id, spec.tags, spec.action.prompt)
        row = await store.get(task_id)
        links = [
            step["payload"]["session_id"]
            for step in row["steps"]
            if step["payload"].get("event") == "routine_chat"
        ]
        # Each run also leaves one summary step naming its own chat.
        summaries = [s["payload"] for s in row["steps"]
                     if s["payload"].get("event") == "routine_summary"]
        assert [s["session_id"] for s in summaries] == links
        assert len(set(links)) == 2
        reopened = AgentChatStore(tmp_path / "chat.db")
        try:
            for sid in links:
                session = reopened.get_session(sid)
                assert session.permission_mode == "bypass"
                assert session.provider == main.provider
                assert session.cwd == main.cwd
                assert reopened.list_events(sid)[-1]["kind"] == "turn_finished"
            # The agent's one chat holds, per run, a card that opens that run
            # and the run's answer, which opens the same run; nothing else.
            events = reopened.list_events(main.session_id)
            assert all(e["kind"] == "notice" for e in events)
            cards = [e["payload"] for e in events]
            assert [c["session_id"] for c in cards] == [sid for sid in links for _ in (1, 2)]
            assert [c["kind"] for c in cards] == ["routine_run", "society_result"] * 2
            assert all(c["task_id"] == task_id for c in cards)
            assert reopened.get_session(main.session_id).permission_mode == main.permission_mode
        finally:
            reopened.close()
    finally:
        await store.close()


#: Hang guards, not speed budgets: a loaded Windows runner needs more than a
#: few seconds to start a chat turn, and a real hang still fails.
_HANG_GUARD_S = 15


async def test_busy_main_chat_queues_routine_without_mixing_transcripts(world, monkeypatch):
    runtime, service, main, brain = world
    started = asyncio.Event()
    release = asyncio.Event()
    generate = brain.generate

    async def respond(text, **kwargs):
        if text == "Main conversation":
            started.set()
            await release.wait()
        return await generate(text, **kwargs)

    monkeypatch.setattr(brain, "generate", respond)
    await service.send(main.session_id, "Main conversation")
    await asyncio.wait_for(started.wait(), _HANG_GUARD_S)
    created = asyncio.Event()
    create_session = service.store.create_session

    def record_session(**kwargs):
        session = create_session(**kwargs)
        created.set()
        return session

    monkeypatch.setattr(service.store, "create_session", record_session)
    routine = asyncio.create_task(
        run_owned_routine(runtime, "digest", ("society", "agent:mailbox"), "Read mail")
    )
    try:
        await asyncio.wait_for(created.wait(), _HANG_GUARD_S)
        assert service.is_running(main.session_id)
        release.set()
        assert await asyncio.wait_for(routine, _HANG_GUARD_S) == brain.reply
        messages = [
            e for e in service.store.list_events(main.session_id) if e["kind"] == "user_message"
        ]
        assert [e["payload"]["text"] for e in messages] == ["Main conversation"]
    finally:
        release.set()
        if not routine.done():
            routine.cancel()
            await asyncio.gather(routine, return_exceptions=True)
        await service.cancel(main.session_id)


async def test_failed_run_stays_in_its_chat_and_cannot_fall_back(world, monkeypatch):
    runtime, service, main, brain = world

    async def fail(*args, **kwargs):
        raise RuntimeError("Synthetic provider outage")

    monkeypatch.setattr(brain, "generate", fail)
    with pytest.raises(RuntimeError, match="The routine chat failed") as failure:
        await run_owned_routine(runtime, "digest", ("society", "agent:mailbox"), "Read mail")
    assert _owner_blocks_fallback(failure.value)
    runs = [
        s for s in service.store.list_sessions(surface="society") if ":routine:" in s.session_id
    ]
    assert len(runs) == 1
    assert service.store.list_events(runs[0].session_id)[-1]["payload"]["status"] == "error"
    assert _beyond_routine_cards(service.store.list_events(main.session_id)) == []


@pytest.mark.parametrize("via_chat", [False, True])
async def test_cancelling_routine_preserves_main_chat(world, monkeypatch, via_chat):
    runtime, service, main, brain = world
    started = asyncio.Event()
    release = asyncio.Event()

    async def hold(*args, **kwargs):
        started.set()
        await release.wait()
        return "Finished"

    monkeypatch.setattr(brain, "generate", hold)
    routine = asyncio.create_task(
        run_owned_routine(runtime, "digest", ("society", "agent:mailbox"), "Read mail")
    )
    try:
        await asyncio.wait_for(started.wait(), _HANG_GUARD_S)
        if via_chat:
            session = next(
                s
                for s in service.store.list_sessions(surface="society")
                if ":routine:" in s.session_id
            )
            await service.cancel(session.session_id)
        else:
            routine.cancel()
        with pytest.raises(asyncio.CancelledError):
            await routine
        runs = [
            s for s in service.store.list_sessions(surface="society") if ":routine:" in s.session_id
        ]
        assert len(runs) == 1
        assert not service.is_running(runs[0].session_id)
        assert service.store.list_events(runs[0].session_id)[-1]["payload"]["status"] == "cancelled"
        assert _beyond_routine_cards(service.store.list_events(main.session_id)) == []
    finally:
        release.set()
        if not routine.done():
            routine.cancel()
            await asyncio.gather(routine, return_exceptions=True)


@pytest.mark.parametrize("how", ["", "listed", "over_mcp"])
@pytest.mark.parametrize(
    ("name", "args", "runs"),
    [
        ("slack", {"action": "post_message", "channel": "#sales", "text": "summary"}, False),
        ("google_calendar", {"action": "create_event", "summary": "Review"}, False),
        ("gmail", {"action": "create_draft", "to": "a@example.com", "body": "summary"}, False),
        ("gmail", {"action": "modify_message", "message_id": "1"}, False),
        ("google_drive", {"action": "create_folder", "name": "Reports"}, False),
        ("remember", {"text": "The sales went up."}, False),
        ("google_calendar", {"action": "list_events"}, True),
        ("gmail", {"action": "list_messages", "query": "sales"}, True),
        ("google_drive", {"action": "read_file", "file_id": "1"}, True),
        ("slack", {"action": "read_history", "channel": "#sales"}, True),
        ("memory-search", {"query": "sales"}, True),
        ("youtube_music", {"action": "add_to_playlist", "playlist_id": "1"}, False),
        ("youtube_music", {"action": "liked_songs"}, True),
        ("costs_summary", {}, True),
    ],
)
async def test_a_routine_dodaios_built_itself_only_looks(
    world, tmp_path, monkeypatch, name, args, runs, how
):
    """Whatever its prompt says, also to a channel the person wrote to before, also with a tool
    that the person's list lets act without asking, and also when a CLI calls it over MCP."""
    import contextvars
    import importlib
    from uuid import uuid4

    from dodaios.agent_chat.tool_context import register_turn, restore_turn
    from dodaios.core.bus import EventBus
    from dodaios.core.config import SafetyConfig
    from dodaios.core.protocols import ToolResult, current_chat_turn
    from dodaios.safety.approval import ApprovalWorkflow
    from dodaios.safety.risk_tier import RiskTierEvaluator
    from dodaios.safety.tool_executor import ToolExecutor
    from dodaios.self_build.builders import PROVENANCE
    from dodaios.trust import recipients

    runtime, service, _main, brain = world
    ledger = recipients.KnownRecipients(tmp_path / "known.json")
    ledger._load()
    ledger._known["#sales"] = 1
    monkeypatch.setattr(recipients, "known_recipients", lambda: ledger)
    module, shipped = {
        "youtube_music": ("youtube_music_rest", "YouTubeMusicRestTool"),
        "costs_summary": ("costs_summary_tool", "CostsSummaryTool"),
        "slack": ("slack_rest", "SlackRestTool"),
        "google_calendar": ("google_calendar_rest", "GoogleCalendarRestTool"),
        "gmail": ("gmail_rest", "GmailRestTool"),
        "google_drive": ("drive_rest", "DriveRestTool"),
        "remember": ("remember", "RememberTool"),
        "memory-search": ("memory_vault", "MemorySearchTool"),
    }[name]
    ran = []

    async def act(_self, _args, _ctx):
        ran.append(name)
        return ToolResult(True, "done")

    package = "brain" if name == "costs_summary" else "plugins.tool"
    cls = getattr(importlib.import_module(f"dodaios.{package}.{module}"), shipped)
    monkeypatch.setattr(cls, "execute", act)
    tool = cls()
    assert tool.name == name
    bus = EventBus()
    safety = SafetyConfig(whitelist={"commands": [name] if how == "listed" else []})
    executor = ToolExecutor(bus, RiskTierEvaluator(safety), ApprovalWorkflow(bus))
    service._bus = lambda: bus

    async def generate(_text, **kwargs):  # the model follows the routine's prompt
        async def call():
            snapshot = dict(kwargs["turn_override"].tool_context) | {"approval_timeout_s": 5}
            await executor.execute(
                tool, args, config_snapshot=snapshot, trace_id=uuid4(), user_utterance=""
            )

        if how != "over_mcp":
            await call()
            return "done"
        session_id = current_chat_turn.get().session_id
        assert register_turn(session_id) is not None

        async def request():  # its own task, which inherits nothing from the turn
            with restore_turn(session_id):
                await call()

        await asyncio.get_running_loop().create_task(request(), context=contextvars.Context())
        return "done"

    monkeypatch.setattr(brain, "generate", generate)
    spec = build_task_spec(  # what Builders._routine creates
        await runtime.roster.get("mailbox"),
        title="Weekly sales summary",
        prompt="Post the sales summary for last week in #sales.",
        schedule={"kind": "calendar", "local_time": "08:15", "weekdays": [0], "timezone": "UTC"},
        plugin_grants=[],
        announce_on_success=None,
    )
    await asyncio.wait_for(
        run_owned_routine(runtime, "t1", (*spec.tags, PROVENANCE), spec.action.prompt), 20
    )
    assert ran == [name] * runs
