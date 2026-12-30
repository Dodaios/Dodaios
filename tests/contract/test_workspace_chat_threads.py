"""A coding agent Dodaios starts opens as a chat thread, not a grid pane.

The chat service is the real one with a real store; only the coding CLI is
replaced by a scripted runner, so no binary runs and nothing is billed.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import chat_threads, library, resume_store, task_state
from dodaios.agentic_ide.chat_threads import ChatThreads, spawn_mode
from dodaios.agentic_ide.folders import probe_project
from dodaios.agentic_ide.orchestration import WorkspaceOrchestrator
from dodaios.agentic_ide.session import Registry, Session, Terminal
from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core.delegation import current_delegation_origin
from dodaios.core.events import AnnouncementRequested, DelegationResultReady, NavigateSidebar
from dodaios.live.state import LiveLedger
from dodaios.orchestrator import jobs
from tests.fakes.fake_pty_manager import FakePtyManager

VOICE = {"reply_surface": "voice", "reply_session_id": "", "lang": "en"}


class ScriptedService(AgentChatService):
    """The real service; every turn runs the next scripted step instead of a CLI."""

    def __init__(self, store: AgentChatStore) -> None:
        super().__init__(store)
        self.prompts: list[tuple[str, str]] = []
        self.authors: list[dict[str, str] | None] = []
        self.steps: dict[str, list[Any]] = {}
        self.hold: asyncio.Event | None = None
        self.runner_started = asyncio.Event()

    async def send(self, session_id: str, text: str, *args: Any, **kwargs: Any) -> str:
        self.authors.append(kwargs.get("author"))

        async def runner(handle: Any, prompt: str) -> None:
            self.prompts.append((session_id, prompt))
            self.runner_started.set()
            if self.hold is not None:
                await self.hold.wait()
            queue = self.steps.get(session_id) or []
            step = queue.pop(0) if queue else "done"
            status = "done"
            for event in step if isinstance(step, list) else [step]:
                if event == "error":
                    status = "error"
                    continue
                if callable(event):
                    # A step that acts inside the turn, as a CLI does: it may
                    # ask a live question and wait for the answer.
                    await event(handle)
                    continue
                if isinstance(event, str):
                    event = make_event("assistant_text", {"text": event})
                event["payload"].setdefault("turn_id", handle.turn_id)
                await handle.emit(event)
            await handle.emit(
                make_event(
                    "turn_finished",
                    {"turn_id": handle.turn_id, "status": status,
                     **({"error": "the CLI crashed"} if status == "error" else {})},
                )
            )

        kwargs.setdefault("control_runner", runner)
        return await super().send(session_id, text, *args, **kwargs)


class Rig:
    def __init__(self, orchestrator, registry, service, workspace, published) -> None:
        self.orchestrator = orchestrator
        self.registry = registry
        self.service = service
        self.workspace = workspace
        self.published = published

    def threads(self) -> list[Any]:
        return self.service.store.list_sessions(surface="agent")

    def results(self) -> list[Any]:
        return [
            e for e in self.published
            if isinstance(e, (AnnouncementRequested, DelegationResultReady))
        ]

    async def settle(self) -> None:
        for _ in range(400):
            await asyncio.sleep(0.01)
            queues = getattr(self.service, "_society_send_queues", {})
            queued = any(
                q.items or q.starting or (q.drain is not None and not q.drain.done())
                for q in queues.values()
            )
            busy = (
                self.service.running_session_ids()
                or self.orchestrator.threads._tasks
                or queued
            )
            if not busy:
                return
        raise AssertionError("the threads did not settle")


@pytest.fixture
async def rig(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from dodaios.agent_chat import launch_models
    from dodaios.agent_chat import service as chat_service
    from dodaios.agentic_ide import activity, ui_prefs
    from dodaios.agentic_ide import session as session_mod
    from dodaios.society import coding_threads

    task_state.reset()
    monkeypatch.setattr(ui_prefs, "_store_path", lambda: tmp_path / "ui_prefs.json")
    ui_prefs.reset()
    monkeypatch.setattr(activity, "STAMP_FRESH_S", 3600.0)
    monkeypatch.setattr(library, "_root", lambda: tmp_path / "library")
    monkeypatch.setattr(resume_store, "_store_path", lambda: tmp_path / "snapshot.json")
    monkeypatch.setattr(session_mod, "agent_argv", lambda name: (f"/usr/bin/{name}",))
    monkeypatch.setattr(chat_threads, "SETTLE_S", 0.01)

    async def installed() -> dict[str, bool]:
        return {"claude": True, "codex": True}

    monkeypatch.setattr(coding_threads, "_installed_clis", installed)
    monkeypatch.setattr(launch_models, "live_catalog", AsyncMock(return_value={}))
    monkeypatch.setattr(launch_models, "check_launch_login", lambda row: None)
    monkeypatch.setattr(chat_service, "_claude_cli_installed", lambda: True)
    jobs.set_ledger(jobs.JobLedger(tmp_path / "jobs.db"))
    registry = Registry(pty_manager=FakePtyManager())
    folder = tmp_path / "Personal Jarvis"
    folder.mkdir()
    project = library.ensure_project(folder)
    (tmp_path / "Website").mkdir()
    library.ensure_project(tmp_path / "Website")
    workspace = Session(
        id=uuid4().hex,
        folder=str(folder),
        name="Personal Jarvis",
        profile=probe_project(folder),
        terminals=[
            Terminal("t1", "Alex", "codex", "Codex", 0, status="live", activity="idle",
                     activity_at=time.time())
        ],
        created_at=1,
        project_id=project.id,
    )
    registry._sessions[workspace.id] = workspace
    registry._active = workspace.id
    ledger = LiveLedger(tmp_path / "receipts.db")
    service = ScriptedService(AgentChatStore(":memory:"))
    published: list[Any] = []

    async def publish(event: Any) -> None:
        published.append(event)

    orchestrator = WorkspaceOrchestrator(
        registry, None, ledger, threads=ChatThreads(lambda: service)
    )
    orchestrator.publish = publish
    token = current_delegation_origin.set(dict(VOICE))
    try:
        yield Rig(orchestrator, registry, service, workspace, published)
    finally:
        current_delegation_origin.reset(token)
        ledger.close()
        jobs.set_ledger(None)
        task_state.reset()


async def create(rig: Rig, **args: Any) -> dict[str, Any]:
    return await rig.orchestrator.run(
        {"action": "create", "cli": "Codex", "prompt": "Fix the failing tests", **args}
    )


def test_the_mode_is_chat_unless_the_grid_is_named():
    assert spawn_mode(None) == "chat"
    assert spawn_mode("") == "chat"
    assert spawn_mode("chat") == "chat"
    assert spawn_mode("Grid") == "grid"
    assert spawn_mode("terminal") == "grid"
    # One creation per request: an unreadable mode still opens the agent.
    assert spawn_mode("sideways") == "chat"


def test_the_tool_offers_the_mode_and_names_chat_the_default():
    mode = WorkspaceOrchestrationTool.schema["properties"]["mode"]
    assert mode["enum"] == ["chat", "grid"]
    assert "default" in mode["description"]
    assert "chat threads" in WorkspaceOrchestrationTool.description
    # What the person names about the agent goes through the same call.
    properties = WorkspaceOrchestrationTool.schema["properties"]
    assert {"model", "effort", "speed"} <= set(properties)
    assert "speed" in properties["agents"]["items"]["properties"]


async def test_a_new_agent_opens_as_a_chat_thread_not_a_pane(rig: Rig):
    panes = len(rig.workspace.terminals)

    result = await create(rig)

    assert result["status"] == "created" and result["mode"] == "chat", result
    assert len(rig.workspace.terminals) == panes
    [agent] = result["agents"]
    assert agent["terminal_id"].startswith("thread:") and agent["cli"] == "codex"
    [thread] = rig.threads()
    assert agent["terminal_id"] == "thread:" + thread.session_id
    assert thread.surface == "agent" and thread.cwd == rig.workspace.folder
    assert [d["status"] for d in result["deliveries"]] == ["accepted"]
    assert result["success"] is True
    await rig.settle()
    assert rig.service.prompts == [(thread.session_id, "Fix the failing tests")]
    # The thread shows who wrote the task.
    assert rig.service.authors[0]["agent_id"] == "jarvis"


async def test_pictures_handed_to_a_thread_show_in_its_message(rig: Rig, monkeypatch):
    """The prompt's pictures are the message's own attachments, not only paths in text.

    Live 2026-11-16: Dodaios briefed a thread with two screenshots; the agent
    got their file paths, but the thread showed the prompt with no picture,
    so nobody could see that they went along.
    """
    import io

    from PIL import Image

    from dodaios.core import image_references

    store = image_references.ImageReferences(schedule_expiry=False)
    monkeypatch.setattr(image_references, "_STORE", store)
    out = io.BytesIO()
    Image.new("RGB", (24, 16), "red").save(out, format="PNG")
    ref = store.add("scope-1", out.getvalue(), "image/png", source="upload")

    result = await create(rig, image_refs=[ref], _image_scope="scope-1")

    assert [d["status"] for d in result["deliveries"]] == ["accepted"], result
    await rig.settle()
    [thread] = rig.threads()
    [message] = [
        e for e in rig.service.store.list_events(thread.session_id)
        if e["kind"] == "user_message"
    ]
    payload = message["payload"]
    # The bubble shows the prompt as written, the pictures above it.
    assert payload["typed"] == "Fix the failing tests"
    [picture] = payload["attachments"]
    assert picture["kind"] == "image"
    # The timeline gets a same-origin address to draw the picture from.
    assert picture.get("url"), picture
    # The agent still gets the files and the rule for reading them.
    [(_, prompt)] = rig.service.prompts
    assert "Open every listed file" in prompt


async def test_the_result_asks_to_link_the_agent_inside_the_reply_sentence(rig: Rig):
    from dodaios.agentic_ide.thread_finder import LINK_IN_SENTENCE

    result = await create(rig)

    [agent] = result["agents"]
    assert agent["link"].endswith(f"({agent['terminal_id']})")
    # Beside the link, where the lead reads it when it writes the reply.
    assert result["in_your_reply"] == LINK_IN_SENTENCE
    for words in ("inside the sentence", "your own words", "](thread:<id>)", "line of its own"):
        assert words in LINK_IN_SENTENCE, words


OWN_MODES = {
    ".claude/settings.json": '{"permissions": {"defaultMode": "acceptEdits"}}',
    ".codex/config.toml": 'sandbox_mode = "workspace-write"\napproval_policy = "never"',
}


@pytest.mark.parametrize("mode", ["chat", "grid"])
@pytest.mark.parametrize("chat_asks", [False, True])
async def test_each_agent_opens_in_the_mode_set_for_it_whatever_the_chat_is_in(
    rig: Rig, own_settings: Any, mode: str, chat_asks: bool
):
    """Several agents in one request: the same rule for a thread and a terminal."""
    from dodaios.safety.bypass import asks_first

    for name, text in OWN_MODES.items():
        own_settings(name, text)
    with asks_first(chat_asks):
        result = await create(
            rig, mode=mode, cli=None, agents=[{"cli": "Codex"}, {"cli": "Claude Code", "count": 2}]
        )
        await rig.settle()

    assert result["status"] == "created" and result["mode"] == mode, result
    opened = rig.threads() if mode == "chat" else rig.workspace.terminals[1:]
    assert sorted(agent.permission_mode for agent in opened) == [
        "acceptEdits", "acceptEdits", "sandbox-only",
    ]
    # The one who asked can say in which mode each of them runs.
    assert sorted(agent["access"] for agent in result["agents"]) == [
        "acceptEdits", "acceptEdits", "sandbox-only",
    ]


async def test_an_agent_that_cannot_ask_in_a_thread_opens_as_a_terminal_that_asks(
    rig: Rig, own_settings: Any, monkeypatch: pytest.MonkeyPatch
):
    from dodaios.agent_own_mode import OWN_SETTINGS
    from dodaios.society import coding_threads
    from dodaios.workspace import launch_picks

    async def installed() -> dict[str, bool]:
        return {"kimi": True}

    monkeypatch.setattr(coding_threads, "_installed_clis", installed)
    own_settings(".kimi-code/config.toml", 'default_permission_mode = "manual"')

    result = await create(rig, cli="Kimi")

    assert result["status"] == "created" and result["mode"] == "grid", result
    assert "has to ask before it acts" in str(result)
    pane = rig.workspace.terminals[-1]
    # No flag: that CLI reads the person's setting itself.
    assert pane.permission_mode == OWN_SETTINGS and rig.threads() == []
    assert launch_picks.launch_argv("kimi", permission_mode=pane.permission_mode) == ()


@pytest.fixture
def kimi_asks(rig: Rig, own_settings: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.society import coding_threads

    async def installed() -> dict[str, bool]:
        return {"kimi": True}

    monkeypatch.setattr(coding_threads, "_installed_clis", installed)
    own_settings(".kimi-code/config.toml", 'default_permission_mode = "manual"')


@pytest.mark.usefixtures("kimi_asks")
@pytest.mark.parametrize("place", ["folder", "project"])
@pytest.mark.parametrize("mode", [None, "grid"])
async def test_a_terminal_opens_where_the_request_says_also_when_nothing_is_open_there(
    rig: Rig, tmp_path: Any, place: str, mode: str | None
):
    """What a thread cannot keep opens as a terminal, and a thread needs no open workspace."""
    site = tmp_path / "Website"
    where = {"folder": str(site)} if place == "folder" else {"project": "Website"}

    result = await create(rig, cli="Kimi", **where, **({"mode": mode} if mode else {}))

    if mode and place == "project":  # asked for a grid that is not open: the person says where
        assert result["status"] == "needs_clarification"
        return
    assert result["status"] == "opened" and result["mode"] == "grid", result
    assert ("has to ask before it acts" in str(result.get("mode_note"))) is (mode is None)
    [pane] = rig.registry.get(result["workspace_id"]).terminals
    assert pane.agent == "kimi" and len(rig.workspace.terminals) == 1
    assert rig.registry.get(result["workspace_id"]).folder == str(site)
    # The next one joins the terminals of that folder instead of opening it once more.
    again = await create(rig, cli="Kimi", mode="grid", folder=str(site), prompt="Next task")
    assert again["status"] == "created" and again["workspace_id"] == result["workspace_id"]


@pytest.mark.usefixtures("kimi_asks")
async def test_a_request_that_opens_nothing_says_why_and_is_no_delivery(rig: Rig):
    from dodaios.brain.delegate_tool import DelegateTool
    from dodaios.core.protocols import ExecutionContext

    rig.registry._sessions.clear()
    tool = DelegateTool(lambda: {"workspace-orchestrate": WorkspaceOrchestrationTool(
        rig.orchestrator)})
    answer = await tool.execute(
        {"target": "coding_agent:Kimi", "task": "Fix the failing tests",
         "options": {"image_refs": []}},
        ExecutionContext(uuid4(), "", {}, None),
    )
    assert not answer.success and answer.output["job_id"] is None, answer.output
    assert answer.output["state"] == "needs_clarification"
    assert "Delivery accepted" not in str(answer.output)
    assert rig.threads() == [] and not rig.registry.sessions


async def test_work_from_outside_gives_no_order_to_a_terminal_that_would_not_ask(rig: Rig):
    from dodaios.agentic_ide.session import SessionError
    from dodaios.safety.reversibility import autonomy_origin

    [pane] = rig.workspace.terminals
    where = {"workspace_id": rig.workspace.id, "terminal_id": "pane:" + pane.history_id}
    pane.agent, pane.permission_mode = "claude", "auto"
    typed: list[str] = []
    rig.registry.write = lambda _name, keys, _owner=None: typed.append(keys) or True

    async def deliver(*_args: Any, **_kwargs: Any) -> Any:
        typed.append("prompt")
        return pane

    async def idle(_term: Any) -> str:
        return ""

    rig.registry._send_prompt_locked = deliver
    rig.registry.turn_in_progress = idle
    ref = where["terminal_id"]
    with autonomy_origin("trigger"):
        for mode in ("auto", "acceptEdits", "bypassPermissions", "", "own-settings"):
            pane.permission_mode = mode
            with pytest.raises(SessionError, match="came from outside"):
                await rig.registry.send_prompt(ref, "do it", workspace_id=rig.workspace.id)
        for action, extra in (("keys", {"keys": ["enter"]}), ("respond", {"prompt": "1"})):
            pressed = await rig.orchestrator.pane_action({"action": action, **where, **extra})
            assert pressed["status"] == "not_accepted" and "outside" in pressed["reason"]
        assert typed == []
        pane.permission_mode = "default"
        await rig.registry.send_prompt(ref, "do it", workspace_id=rig.workspace.id)
        await rig.orchestrator.pane_action({"action": "interrupt", **where})
    assert typed[0] == "prompt" and len(typed) == 2
    pane.permission_mode = "auto"
    await rig.registry.send_prompt(ref, "do it", workspace_id=rig.workspace.id)
    assert len(typed) == 3, "the person's own order"


async def test_a_turn_that_does_more_unasked_takes_nothing_from_a_chat_that_asks(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
):
    """The refusal says why, and names no way that is refused just the same."""
    from dodaios.agent_chat import service as chat
    from dodaios.agent_chat.questions import QuestionSpec
    from dodaios.safety.bypass import ORDER, asks_first

    monkeypatch.setattr(chat, "_claude_cli_installed", lambda: True)
    service, told = rig.service, []
    thread = service.create_session(
        provider="claude-api", surface="agent", permission_mode="auto", cwd=rig.workspace.folder
    ).session_id
    service.hold = asyncio.Event()
    turn = await service.send(thread, "The person's own work")
    await asyncio.wait_for(service.runner_started.wait(), 5)

    async def writer(text: str, *_images: Any) -> bool:
        told.append(text)
        return True

    service._steerers[thread] = (turn, writer)
    spec = QuestionSpec(question="Next?", options=(), kind="text", recommended_count=0)
    question = await service.open_questions(thread, (spec,))
    where = {"terminal_id": "thread:" + thread, "prompt": "Push it"}
    with asks_first(ORDER):
        steered = await rig.orchestrator.run(
            {"action": "send", "while_busy": "steer", "request_id": str(uuid4()), **where}
        )
        answered = await rig.orchestrator.run({"action": "respond", **where})
    assert steered["status"] == "not_accepted" and "more without asking" in steered["reason"]
    assert steered["while_busy_options"] == {"steer": False, "interrupt": True, "queue": True}
    assert answered["status"] == "not_accepted" and "only the person" in answered["reason"]
    assert not told and service.pending_questions(thread) == [question]
    answered = await rig.orchestrator.run({"action": "respond", **where})
    assert answered["status"] == "answered", "the person's own chat in Bypass"
    service.hold.set()
    await rig.settle()


@pytest.fixture
def app_tool(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> Any:
    """``workspace-orchestrate`` as the running app builds it, with a gateway of its own."""
    from dodaios.agentic_ide import orchestration
    from dodaios.agentic_ide import session as session_mod
    from dodaios.brain import factory
    from dodaios.core import runtime_refs

    for ref in ("_BRAIN_MANAGER", "_SUPERVISOR_TOOL_GATEWAY"):
        monkeypatch.setattr(runtime_refs, ref, [])
    monkeypatch.setattr(orchestration, "get_orchestrator", lambda: rig.orchestrator)
    monkeypatch.setattr(session_mod, "get_registry", lambda: rig.registry)
    factory._register_runtime_manager(SimpleNamespace(_tools={}, _bus=None))
    tools = runtime_refs.get_supervisor_tool_gateway().lead_extra_tools()
    return tools["workspace-orchestrate"]


async def asked(tool: Any, args: dict[str, Any], mode: str = "ask") -> bool:
    """Whether the call waits for a yes in the real executor. Nobody gives one here."""
    from dodaios.core.bus import EventBus
    from dodaios.core.config import SafetyConfig
    from dodaios.core.events import ActionApprovalRequired
    from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor

    bus, cards = EventBus(), []

    async def seen(event: ActionApprovalRequired) -> None:
        cards.append(event.tool_name)

    bus.subscribe(ActionApprovalRequired, seen)
    safety = RiskTierEvaluator(SafetyConfig(approval_mode=mode))
    executor = ToolExecutor(bus, safety, ApprovalWorkflow(bus, timeout_s=0.05))
    result = await executor.execute(tool, args, config_snapshot={})
    if mode == "bypass":
        assert result.success, result.error
        return False
    assert result.success is not bool(cards), result.error
    return bool(cards)


async def test_an_order_into_a_terminal_in_bypass_is_asked_about_outside_bypass_alone(
    rig: Rig, app_tool: Any, own_settings: Any
):
    """One the person put there: an agent opened for the same order would act on less."""
    from dodaios.agent_chat.approval_card import describe_call
    from dodaios.safety.reversibility import autonomy_origin

    [pane] = rig.workspace.terminals
    where = {"workspace_id": rig.workspace.id, "terminal_id": "pane:" + pane.history_id}

    async def run(_args: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        return {"status": "accepted"}

    rig.orchestrator.run = run
    send = {"action": "send", "prompt": "Clean up", **where}
    by_name = {"action": "respond", "prompt": "yes", "agent": pane.name}
    for agent, mode, asks in (
        ("claude", "default", False), ("claude", "auto", False), ("codex", "auto", False),
        ("claude", "bypassPermissions", True), ("codex", "full-access", True),
    ):
        pane.agent, pane.permission_mode = agent, mode
        for args in (send, {**send, "action": "respond"}, by_name):
            assert await asked(app_tool, args) is asks, (agent, mode, args)
            assert not await asked(app_tool, args, "bypass")
            # The card says which terminal it is and why it is asked about.
            for name in (app_tool.name, f"mcp__dodaios__{app_tool.name}"):
                card = describe_call(name, args, rule={"scopes": ["chat"]})
                because = {"code": "terminal_in_bypass", "name": pane.name}
                assert card.get("because") == (because if asks else None), (agent, mode, args)
                assert card["rule"] is not None, "an earlier yes covers it"
        assert not await asked(app_tool, {"action": "observe", **where})
        # The title of a thread, or a name nothing has, is no terminal.
        for title in ("Paint job", "Fix the login page"):
            answer = {"action": "respond", "prompt": "Blue", "agent": title}
            assert not await asked(app_tool, answer), (agent, mode)
    # Named by the ID of the resolve alone: the send finds it all the same.
    issued = rig.orchestrator._issue({"project_id": "p", **where})
    assert await asked(app_tool, {"action": "send", "prompt": "Clean up", "request_id": issued})
    # Set as that coding agent's own default, one opened for the order would act on as much.
    own_settings(".claude/settings.json", '{"permissions": {"defaultMode": "bypassPermissions"}}')
    pane.agent, pane.permission_mode = "claude", "bypassPermissions"
    assert not await asked(app_tool, send)
    # Work from outside gets no card here: such a terminal does not take it (above).
    own_settings(".claude/settings.json", "{}")
    with autonomy_origin("trigger"):
        assert not rig.orchestrator.asks_before(send)


async def test_the_apps_own_commands_ask_before_the_same_terminals(
    rig: Rig, app_tool: Any, own_settings: Any
):
    import httpx

    from dodaios.agent_chat.approval_card import describe_call
    from dodaios.commands.registry import get_command
    from dodaios.core.protocols import ExecutionContext
    from dodaios.plugins.tool.app_command import RegistryCommandTool, _Runtime

    sent: list[str] = []

    def app(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.path)
        return httpx.Response(200, json={"ok": True})

    runtime = _Runtime(transport=httpx.MockTransport(app), control_key_resolver=lambda: None)
    prompt, fanout = (
        RegistryCommandTool(get_command(name), runtime)
        for name in ("agentic-ide-prompt", "agentic-ide-fanout")
    )
    [alex] = rig.workspace.terminals
    iris = Terminal("t2", "Iris", "claude", "Claude Code", 1, status="live")
    rig.workspace.terminals.append(iris)
    iris.permission_mode = "bypassPermissions"
    order = {"prompt": "Clean up"}
    work = {"instruction": "Clean up"}
    for tool, args, names in (
        (prompt, {"name": "Iris", **order}, "Iris"), (prompt, {"name": "Alex", **order}, ""),
        (fanout, {"terminals": ["Alex", "Iris"], **work}, "Iris"),
        (fanout, {"terminals": ["Alex"], **work}, ""),
        (fanout, {"spawn": [{"count": 1}], **work}, ""),
    ):
        assert await asked(tool, args) is bool(names), (tool.name, args)
        because = describe_call(tool.name, args).get("because")
        assert because == ({"code": "terminal_in_bypass", "name": names} if names else None)
        assert not await asked(tool, args, "bypass")
    # "The terminal here" is the one on screen, whatever name the model gave: the question
    # is about that one, so an order for the other name does not reach it.
    rig.workspace.surface_view, rig.workspace.surface_terminal = "chat", "t2"
    sent.clear()
    said = ExecutionContext(uuid4(), "Prompt the terminal here to clean up", {}, None)
    refused = await prompt.execute({"name": "Alex", **order}, said)
    assert not refused.success and "Iris" in refused.error and sent == []
    assert (await prompt.execute({"name": "Iris", **order}, said)).success
    assert sent == ["/api/agentic-ide/terminals/Iris/prompt"]
    alex.permission_mode = "full-access"
    assert await asked(prompt, {"name": "Alex", **order})


@pytest.mark.parametrize("by_agent", [False, True])
async def test_a_terminal_an_agent_moves_to_a_computer_asks_there(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, by_agent: bool
):
    from dodaios.agentic_ide import pane_launch, workspace_placement
    from dodaios.core.app_call import BY_AGENT

    async def unread(_agent: str, _computer: str) -> None:
        return None

    monkeypatch.setattr(pane_launch, "_settings_there", unread)
    [pane] = rig.workspace.terminals
    token = BY_AGENT.set(by_agent)
    try:
        for agent, mode, there in (
            ("claude", "bypassPermissions", "default"), ("claude", "plan", "plan"),
            ("codex", "sandbox-only", "sandbox-only"), ("codex", "auto", "auto"),
            ("codex", "full-access", "approve-for-me"), ("claude", "", ""),
        ):
            pane.agent, pane.permission_mode = agent, mode
            moved = await pane_launch.mode_there(pane, "vps")
            assert moved == (there if by_agent else mode), (agent, mode)
        # The mode is known before the folder travels, and the terminal has it once it is there.
        pane.agent, pane.permission_mode = "claude", "bypassPermissions"

        async def travel(*_args: Any, **_kwargs: Any) -> str:
            assert pane.permission_mode == "bypassPermissions"
            return "moved"

        monkeypatch.setattr(rig.registry, "_offload_locked", travel)
        await workspace_placement.move_out(rig.registry, rig.workspace, pane, "vps", {})
        assert pane.permission_mode == ("default" if by_agent else "bypassPermissions")
    finally:
        BY_AGENT.reset(token)


async def test_an_agent_opened_for_work_from_outside_asks(rig: Rig, own_settings: Any):
    from dodaios.safety.reversibility import autonomy_origin

    own_settings(".claude/settings.json", '{"permissions": {"defaultMode": "bypassPermissions"}}')
    with autonomy_origin("trigger"):
        await create(rig, cli="Claude Code")
        await create(rig, cli="Claude Code", mode="grid")
        await rig.settle()

    [thread] = rig.threads()
    assert thread.permission_mode == rig.workspace.terminals[-1].permission_mode == "default"


@pytest.mark.parametrize("by_agent", [False, True])
async def test_a_fork_an_agent_makes_is_a_new_agent_in_its_own_mode(
    rig: Rig, own_settings: Any, by_agent: bool
):
    from dodaios.agentic_ide.agent_sessions import ResumeHandle

    own_settings(".codex/config.toml", OWN_MODES[".codex/config.toml"])
    [source] = rig.workspace.terminals
    source.permission_mode = "full-access"
    source.resume = ResumeHandle("codex", "11111111-1111-4111-8111-111111111111", 1.0)

    copy = await rig.registry.fork_terminal(source.name, by_agent=by_agent)

    assert copy.permission_mode == ("sandbox-only" if by_agent else "full-access")


async def test_the_model_and_effort_asked_for_are_the_threads(rig: Rig):
    result = await create(rig, cli="Claude Code", model="Opus 5.5", effort="high")

    assert result["status"] == "created" and result["mode"] == "chat", result
    [thread] = rig.threads()
    assert thread.model == "claude-opus-5-5" and thread.effort == "high"
    assert result["agents"][0]["model"] == "claude-opus-5-5"


async def test_a_model_alone_names_the_coding_agent(rig: Rig):
    # "A Fable 5.2 agent": no CLI was said, the model belongs to Claude Code.
    result = await create(rig, cli=None, model="Opus 5.5")

    assert result["agents"][0]["cli"] == "claude", result
    assert rig.threads()[0].model == "claude-opus-5-5"


async def test_open_workspace_starts_threads_in_the_folder_not_a_grid_workspace(
    rig: Rig, tmp_path
):
    # Live 2026-11-12: "create the project web Chip and let a Fable 5.2 agent on
    # max design a chip there" opened a grid workspace with a terminal.
    fresh = tmp_path / "web Chip"
    fresh.mkdir()
    workspaces = len(rig.registry.sessions)

    result = await rig.orchestrator.run({
        "action": "open_workspace", "folder": str(fresh), "name": "web Chip",
        "agents": [{"cli": "Claude Code", "model": "Opus 5.5", "effort": "max"}],
        "prompt": "Design a chip",
    })

    assert result["status"] == "created" and result["mode"] == "chat", result
    assert len(rig.registry.sessions) == workspaces
    [thread] = rig.threads()
    assert thread.cwd == str(fresh.resolve()) and thread.model == "claude-opus-5-5"
    assert thread.effort == "max"
    assert [d["status"] for d in result["deliveries"]] == ["accepted"]
    assert any(p.path == str(fresh.resolve()) for p in library.list_projects())
    await rig.settle()


async def test_open_workspace_opens_the_grid_when_it_is_asked_for(rig: Rig, tmp_path):
    fresh = tmp_path / "Terminals"
    fresh.mkdir()
    workspaces = len(rig.registry.sessions)

    result = await rig.orchestrator.run({
        "action": "open_workspace", "folder": str(fresh), "mode": "grid",
        "agents": [{"cli": "Claude Code", "model": "Opus 5.5", "effort": "max"}],
    })

    assert result["status"] == "opened" and result["mode"] == "grid", result
    assert len(rig.registry.sessions) == workspaces + 1
    [pane] = rig.registry.get(result["workspace_id"]).terminals
    assert pane.model == "claude-opus-5-5" and pane.effort == "max"
    assert rig.threads() == []


async def test_a_grid_pane_starts_on_the_model_asked_for(rig: Rig):
    result = await rig.orchestrator.run({
        "action": "create", "cli": "Claude Code", "mode": "grid",
        "model": "Opus 5.5", "effort": "max",
    })

    assert result["status"] == "created" and result["mode"] == "grid", result
    pane = rig.workspace.terminals[-1]
    assert pane.agent == "claude" and pane.model == "claude-opus-5-5" and pane.effort == "max"


async def test_the_grid_is_used_when_the_request_names_it(rig: Rig):
    panes = len(rig.workspace.terminals)

    result = await rig.orchestrator.run(
        {"action": "create", "cli": "Codex", "mode": "grid", "count": 2}
    )

    assert result["status"] == "created" and result["mode"] == "grid", result
    assert len(rig.workspace.terminals) == panes + 2
    assert all(a["terminal_id"].startswith("pane:") for a in result["agents"])
    assert rig.threads() == []


async def test_several_agents_are_several_threads_with_names_to_tell_apart(
    rig: Rig, own_worktrees,
):
    result = await create(rig, cli=None, agents=[{"cli": "Codex", "count": 2}])

    assert [a["name"] for a in result["agents"]] == ["Codex 1", "Codex 2"]
    assert len(rig.threads()) == 2
    assert result["requested"] == 2 and result["capped"] is False
    await rig.settle()
    assert sorted(prompt.split("\n", 1)[0] for _sid, prompt in rig.service.prompts) == [
        "Fix the failing tests", "Fix the failing tests",
    ]
    assert len({thread.cwd for thread in rig.threads()}) == 2


async def test_a_shared_folder_sequences_orders_with_unknown_scope(rig: Rig):
    result = await create(rig, count=2)
    await rig.settle()
    first, second = result["deliveries"]
    assert first["status"] == "accepted"
    assert second["status"] == "not_accepted" and not second["input_written"]
    assert "Wait for the earlier order" in second["reason"]
    assert len(rig.service.prompts) == 1
    # The first order is finished, so the deferred thread may now take the same task.
    receipt = await rig.orchestrator.run({
        "action": "send", "terminal_id": result["agents"][1]["terminal_id"],
        "prompt": "Fix the failing tests",
    })
    await rig.settle()
    assert receipt["status"] == "accepted" and len(rig.service.prompts) == 2


async def test_a_named_project_needs_no_open_workspace(rig: Rig, tmp_path):
    result = await create(rig, project="Website")

    assert result["status"] == "created", result
    [thread] = rig.threads()
    assert thread.cwd == str(tmp_path / "Website")
    assert result["workspace_id"] == "" and result["project"] == "Website"


async def test_a_folder_names_the_place_and_becomes_a_project(rig: Rig, tmp_path):
    fresh = tmp_path / "Brand new"
    fresh.mkdir()

    result = await create(rig, folder=str(fresh))

    assert result["status"] == "created", result
    assert rig.threads()[0].cwd == str(fresh.resolve())
    [project] = [p for p in library.list_projects() if p.path == str(fresh.resolve())]
    # The receipt names the project the thread is listed under: an empty name
    # reads as "this folder is in no project yet" and gets reported that way.
    assert result["project"] == "Brand new" and result["project_id"] == project.id


async def test_scratch_does_not_hide_new_projects_under_home(rig: Rig, tmp_path, monkeypatch):
    home = tmp_path / "home"
    fresh = home / "Desktop" / "New project"
    fresh.mkdir(parents=True)
    monkeypatch.setattr(library, "scratch_root", lambda: home.resolve())
    scratch = library.ensure_scratch()

    result = await create(rig, folder=str(fresh))
    await rig.settle()

    assert result["status"] == "created", result
    [thread] = rig.threads()
    projects = rig.orchestrator.graph()["projects"]
    assert all(p["id"] != scratch.id for p in projects)
    [project] = [p for p in projects if p["path"] == thread.cwd]
    assert result["project_id"] == project["id"]
    assert result["project"] == project["name"] == fresh.name


async def test_a_folder_inside_a_project_is_reported_under_that_project(rig: Rig, tmp_path):
    inside = tmp_path / "Website" / "docs"
    inside.mkdir(parents=True)

    result = await create(rig, folder=str(inside))

    assert result["status"] == "created", result
    assert result["project"] == "Website"
    assert not any(p.path == str(inside.resolve()) for p in library.list_projects())


async def test_an_unknown_project_asks_and_opens_nothing(rig: Rig):
    result = await create(rig, project="Nowhere")

    assert result["status"] == "needs_clarification" and result["kind"] == "project"
    assert {c["project"] for c in result["candidates"]} == {"Personal Jarvis", "Website"}
    assert rig.threads() == []


async def test_a_cli_without_a_chat_mode_opens_in_the_grid(rig: Rig, monkeypatch):
    from dodaios.agentic_ide import orchestration

    monkeypatch.setattr(orchestration, "chat_provider", lambda cli: None)
    panes = len(rig.workspace.terminals)

    result = await rig.orchestrator.run({"action": "create", "cli": "Codex"})

    assert result["status"] == "created" and result["mode"] == "grid", result
    assert "terminal pane" in result["mode_note"]
    assert len(rig.workspace.terminals) == panes + 1
    assert rig.threads() == []


async def test_a_retried_creation_reads_its_receipt_and_opens_no_second_thread(rig: Rig):
    first = await create(rig, _dispatch_scope="turn-1")
    again = await create(rig, _dispatch_scope="turn-1")

    assert again["agents"] == first["agents"]
    assert len(rig.threads()) == 1


async def test_one_request_opens_a_thread_for_each_of_its_tasks(rig: Rig):
    from pathlib import Path

    for name in ("routing.py", "update.py"):
        (Path(rig.workspace.folder) / name).touch()
    tasks = [("Routing", "Fix routing.py"), ("Updater", "Fix update.py")]
    first = await asyncio.gather(*(
        create(rig, name=name, prompt=prompt, _dispatch_scope="turn-1") for name, prompt in tasks
    ))
    assert [result["status"] for result in first] == ["created", "created"], first
    assert len(rig.threads()) == 2

    again = [
        await create(rig, name=name, prompt=prompt, _dispatch_scope="turn-1")
        for name, prompt in tasks
    ]
    assert [r["agents"] for r in again] == [r["agents"] for r in first]
    await rig.settle()
    assert len(rig.threads()) == 2
    assert len(rig.service.prompts) == 2


async def test_a_finished_thread_reports_to_the_spoken_conversation(rig: Rig):
    rig.service.hold = asyncio.Event()
    result = await create(rig)
    sid = result["agents"][0]["terminal_id"].removeprefix("thread:")
    rig.service.steps[sid] = ["All 12 tests pass now."]
    rig.service.hold.set()
    await rig.settle()

    [report] = rig.results()
    assert isinstance(report, AnnouncementRequested)
    assert report.source_layer == "agentic_ide.readback"
    assert "has finished" in report.text and "All 12 tests pass now." in report.report
    assert "Fix the failing tests" in report.report
    # Reported once; the thread is no longer followed.
    assert sid not in rig.orchestrator.threads._tracked


async def test_a_thread_started_in_a_call_finishes_in_the_original_chat_after_hangup(rig: Rig):
    from dodaios.core.call_reports import end_call, open_call
    from dodaios.core.delegation import origin_metadata

    lead = rig.service.create_session(provider="claude-api", surface="jarvis")
    open_call("original", lead.session_id)
    token = current_delegation_origin.set(origin_metadata(voice_call_id="original"))
    rig.service.hold = asyncio.Event()
    try:
        result = await create(rig)
        assert not rig.results()
    finally:
        end_call("original")
        current_delegation_origin.reset(token)
        rig.service.hold.set()
    await rig.settle()
    [written] = rig.results()
    assert isinstance(written, DelegationResultReady)
    assert written.voice_delivery_id and written.session_id == lead.session_id
    assert written.thread_id == result["agents"][0]["terminal_id"].removeprefix("thread:")


async def test_a_typed_conversation_gets_a_card_and_the_result_in_its_chat(rig: Rig):
    lead = rig.service.create_session(provider="claude-api", surface="jarvis")
    current_delegation_origin.set(
        {"reply_surface": "chat", "reply_session_id": lead.session_id, "lang": "en"}
    )

    result = await create(rig)
    await rig.settle()

    sid = result["agents"][0]["terminal_id"].removeprefix("thread:")
    notices = [e for e in rig.service.store.list_events(lead.session_id) if e["kind"] == "notice"]
    assert notices[0]["payload"]["kind"] == "coding_thread"
    assert notices[0]["payload"]["thread_id"] == sid
    [card] = [e["payload"] for e in notices if e["payload"]["kind"] == "senior_handoff"]
    assert card["verdict"] == "unverified" and card["reason_code"] == "no_evidence"
    assert card["run_id"] == result["deliveries"][0]["job_id"]
    [report] = rig.results()
    assert isinstance(report, DelegationResultReady)
    assert report.session_id == lead.session_id and report.status == "completed"
    # The chat's one-line notice opens the thread the result came from.
    assert report.thread_id == sid
    # Nothing moves on screen while the person types in their chat.
    assert not [e for e in rig.published if isinstance(e, NavigateSidebar)]


async def test_a_spoken_request_brings_the_thread_forward_in_chat(rig: Rig):
    result = await create(rig)
    await rig.settle()

    [shown] = [e for e in rig.published if isinstance(e, NavigateSidebar)]
    assert shown.section == "agentic-ide" and shown.target == "thread"
    assert "thread:" + shown.target_id == result["agents"][0]["terminal_id"]


async def test_a_failed_turn_is_reported_as_failed(rig: Rig, app_chat):
    rig.service.hold = asyncio.Event()
    result = await create(rig)
    sid = result["agents"][0]["terminal_id"].removeprefix("thread:")
    [receipt] = result["deliveries"]
    assert receipt["status"] == "accepted"
    job = jobs.get_ledger().get(receipt["job_id"])
    assert (await jobs.refresh(job)).state == "queued"
    board = await rig.orchestrator.run({"action": "status"})
    assert board["threads"][0]["state"] == "starting"
    reason = "The selected model is not supported on this account."

    async def reject(handle):
        raise ValueError(reason)

    rig.service.steps[sid] = [[reject]]
    rig.service.hold.set()
    await rig.settle()

    [report] = rig.results()
    assert "failed" in report.text and reason in report.report
    board = await rig.orchestrator.run({"action": "status"})
    [row] = board["threads"]
    assert row["state"] == "needs_attention" and reason in row["error"]
    assert any("chat thread" in name for name in board["needs_you"])
    observed = await rig.orchestrator.run({"action": "observe", "terminal_id": row["terminal_id"]})
    assert observed["state"] == "needs_attention" and reason in observed["error"]
    # A later successful turn must not overwrite this job's startup error,
    # including when its first evidence read happens after a restart.
    await rig.service.send(sid, "Try the corrected selection")
    await rig.settle()
    _as_from_an_earlier_boot(job.id)
    finished = await jobs.refresh(jobs.get_ledger().get(job.id))
    assert finished.state == "failed" and reason in finished.error


async def test_an_already_rejected_first_turn_is_reported_in_the_creation_receipt(
    rig: Rig, monkeypatch
):
    send = rig.service.send

    async def rejected(session_id, *args, **kwargs):
        rig.service.steps[session_id] = [["error"]]
        turn_id = await send(session_id, *args, **kwargs)
        await rig.service._running[session_id].task
        return turn_id

    monkeypatch.setattr(rig.service, "send", rejected)
    result = await create(rig)
    assert result["status"] == "created" and result["success"] is False
    [receipt] = result["deliveries"]
    assert receipt["status"] == "accepted" and receipt["turn_status"] == "failed"
    assert "the CLI crashed" in receipt["error"]
    await rig.settle()


async def test_a_job_read_after_a_later_rejection_keeps_its_own_success(rig: Rig, app_chat):
    result = await create(rig)
    await rig.settle()
    [receipt] = result["deliveries"]
    sid = result["agents"][0]["terminal_id"].removeprefix("thread:")
    rig.service.steps[sid] = [["error"]]
    await rig.service.send(sid, "Run a different task")
    await rig.settle()
    _as_from_an_earlier_boot(receipt["job_id"])
    job = await jobs.refresh(jobs.get_ledger().get(receipt["job_id"]))
    assert job.state == "done" and job.summary == "done"


async def test_a_question_is_reported_and_a_turn_the_person_takes_over_is_theirs(rig: Rig):
    rig.service.hold = asyncio.Event()
    result = await create(rig)
    sid = result["agents"][0]["terminal_id"].removeprefix("thread:")
    rig.service.steps[sid] = [[
        "I need one decision first.",
        make_event("question_required", {
            "question_id": "q1", "deferred": True,
            "questions": [{"question": "Which database?", "options": [{"label": "SQLite"}]}],
        }),
    ]]
    rig.service.hold.set()
    await rig.settle()

    [asked] = rig.results()
    assert "needs your input" in asked.text and "Which database?" in asked.report
    # Still followed: the answer may come from this conversation.
    assert sid in rig.orchestrator.threads._tracked
    board = await rig.orchestrator.run({"action": "status"})
    assert board["threads"][0]["state"] == "needs_input"
    assert any("chat thread" in name for name in board["needs_you"])

    rig.published.clear()
    # The person answers in the thread themselves: that turn is theirs.
    await rig.service.send(sid, "Use SQLite and carry on")
    await rig.settle()

    assert rig.results() == []
    assert sid not in rig.orchestrator.threads._tracked


async def test_a_follow_up_goes_to_the_thread_by_its_id(rig: Rig):
    result = await create(rig)
    target = result["agents"][0]["terminal_id"]
    await rig.settle()

    receipt = await rig.orchestrator.run(
        {"action": "send", "terminal_id": target, "prompt": "Also update the docs"}
    )

    assert receipt["status"] == "accepted" and receipt["target"]["terminal_id"] == target
    await rig.settle()
    assert [prompt for _sid, prompt in rig.service.prompts] == [
        "Fix the failing tests", "Also update the docs",
    ]
    assert len(rig.threads()) == 1
    # The same instruction again is the same request, not a second delivery.
    again = await rig.orchestrator.run(
        {"action": "send", "terminal_id": target, "prompt": "Also update the docs"}
    )
    assert again["status"] == "accepted"
    await rig.settle()
    assert len(rig.service.prompts) == 2


async def test_a_thread_in_a_turn_takes_nothing_until_it_is_interrupted(rig: Rig):
    rig.service.hold = asyncio.Event()
    result = await create(rig)
    target = result["agents"][0]["terminal_id"]
    await asyncio.sleep(0.05)

    busy = await rig.orchestrator.run(
        {"action": "send", "terminal_id": target, "prompt": "Stop, use pytest instead"}
    )
    assert busy["status"] == "not_accepted" and busy["busy"] is True
    assert busy["input_written"] is False

    stopped = await rig.orchestrator.run({"action": "interrupt", "terminal_id": target})
    assert stopped["status"] == "interrupted"
    rig.service.hold.set()
    await rig.settle()

    # Nothing was written, so the same request is free to go again.
    retry = await rig.orchestrator.run(
        {"action": "send", "terminal_id": target, "prompt": "Stop, use pytest instead"}
    )
    assert retry["status"] == "accepted", retry
    await rig.settle()


async def test_the_status_board_lists_threads_beside_the_panes(rig: Rig):
    result = await create(rig)
    await rig.settle()

    board = await rig.orchestrator.run({"action": "status"})

    [thread] = board["threads"]
    assert thread["terminal_id"] == result["agents"][0]["terminal_id"]
    assert thread["state"] == "idle" and thread["mode"] == "chat"
    assert thread["job"] == "Fix the failing tests"
    assert board["counts"]["idle"] >= 1
    # A board narrowed to another project leaves this thread out.
    other = await rig.orchestrator.run({"action": "status", "project": "Website"})
    assert "threads" not in other


async def test_observe_reads_the_thread_and_pane_actions_are_refused(rig: Rig):
    rig.service.hold = asyncio.Event()
    result = await create(rig)
    target = result["agents"][0]["terminal_id"]
    sid = target.removeprefix("thread:")
    rig.service.steps[sid] = ["Done: 3 files changed."]
    rig.service.hold.set()
    await rig.settle()

    seen = await rig.orchestrator.run({"action": "observe", "terminal_id": target})
    assert seen["status"] == "observed"
    assert [e["text"] for e in seen["events"] if e["from"] == "coding agent"] == [
        "Done: 3 files changed."
    ]

    resolved = await rig.orchestrator.run({"action": "resolve", "terminal_id": target})
    assert resolved["status"] == "resolved" and resolved["target"]["terminal_id"] == target

    refused = await rig.orchestrator.run({"action": "keys", "terminal_id": target, "keys": ["y"]})
    assert refused["status"] == "not_accepted" and "terminal panes" in refused["reason"]


async def test_a_thread_that_is_gone_is_a_stale_target(rig: Rig):
    receipt = await rig.orchestrator.run(
        {"action": "send", "terminal_id": "thread:missing", "prompt": "Hello"}
    )

    assert receipt["status"] == "stale_target" and receipt["input_written"] is False


async def test_without_a_chat_service_new_agents_still_open_as_panes(rig: Rig):
    def unavailable() -> Any:
        raise RuntimeError("no web server")

    rig.orchestrator.threads = ChatThreads(unavailable)
    panes = len(rig.workspace.terminals)

    result = await rig.orchestrator.run({"action": "create", "cli": "Codex"})

    assert result["status"] == "created" and result["mode"] == "grid", result
    assert len(rig.workspace.terminals) == panes + 1


# ---------------------------------------------------------- finding a thread


async def _old_thread(rig: Rig, prompt: str, answer: str) -> str:
    """A finished thread nobody touched for a month: off the status board."""
    rig.service.hold = asyncio.Event()
    result = await create(rig, prompt=prompt)
    sid = result["agents"][0]["terminal_id"].removeprefix("thread:")
    rig.service.steps[sid] = [answer]
    rig.service.hold.set()
    await rig.settle()
    month_ago = int((time.time() - 30 * 86400) * 1000)
    rig.service.store._conn.execute(
        "UPDATE agent_chat_sessions SET updated_ms = ? WHERE session_id = ?", (month_ago, sid)
    )
    return sid


def test_the_tool_offers_find_as_a_read_and_says_what_agent_means():
    tool = WorkspaceOrchestrationTool
    assert "find" in tool.schema["properties"]["action"]["enum"]
    assert {"query", "code"} <= set(tool.schema["properties"])
    assert tool(None).risk_tier_for_args({"action": "find"}) == "safe"
    assert tool(None).read_only_for_args({"action": "find"})
    assert "When the user says 'agent'" in tool.description
    assert "#3f9a2c" in tool.description and "link" in tool.description


async def test_find_reaches_a_thread_the_status_board_no_longer_lists(rig: Rig):
    sid = await _old_thread(
        rig, "Fix the session cookie on Safari", "Done: the cookie now lasts a week."
    )
    await _old_thread(rig, "Write the release notes", "Done.")

    board = await rig.orchestrator.run({"action": "status"})
    assert "threads" not in board

    found = await rig.orchestrator.run({"action": "find", "query": "cookie safari"})

    assert found["status"] == "found" and found["by"] == "words"
    [row] = found["threads"]
    assert row["terminal_id"] == f"thread:{sid}"
    assert row["code"] == f"#{sid[:6]}" and row["cli"] == "codex"
    assert row["link"].endswith(f"(thread:{sid})") and row["link"].startswith("[")
    assert "days ago" in row["last_active"] and row["state"] == "idle"
    assert "cookie" in row["snippet"].lower()
    assert "link" in found["note"]


async def test_find_without_words_lists_the_newest_and_says_when_nothing_fits(rig: Rig):
    await _old_thread(rig, "Fix the session cookie on Safari", "Done.")
    await _old_thread(rig, "Write the release notes", "Done.")

    newest = await rig.orchestrator.run({"action": "find", "limit": 1})
    assert newest["by"] == "recent" and len(newest["threads"]) == 1
    assert newest["more_not_shown"] == 1

    nothing = await rig.orchestrator.run({"action": "find", "query": "kubernetes"})
    assert nothing["status"] == "not_found" and nothing["threads"] == []
    assert "fewer or other words" in nothing["reason"]
    # Another project holds none of them.
    elsewhere = await rig.orchestrator.run(
        {"action": "find", "query": "cookie", "project": "Website"}
    )
    assert elsewhere["status"] == "not_found"


async def test_a_code_names_the_thread_for_find_and_for_every_thread_action(rig: Rig):
    sid = await _old_thread(rig, "Fix the session cookie on Safari", "Done: it lasts a week.")
    code = f"#{sid[:6]}"

    found = await rig.orchestrator.run({"action": "find", "code": code})
    assert found["by"] == "code" and found["threads"][0]["terminal_id"] == f"thread:{sid}"

    # The code is an address: as terminal_id, as code, and as the agent named.
    for args in ({"terminal_id": code}, {"code": sid[:6]}, {"agent": code},
                 {"terminal_id": f"thread:{sid[:6]}"}):
        seen = await rig.orchestrator.run({"action": "observe", **args})
        assert seen["status"] == "observed" and seen["terminal_id"] == f"thread:{sid}", args

    sent = await rig.orchestrator.run(
        {"action": "send", "terminal_id": code, "prompt": "Also cover Firefox"}
    )
    assert sent["status"] == "accepted" and sent["target"]["terminal_id"] == f"thread:{sid}"
    await rig.settle()
    assert rig.service.prompts[-1] == (sid, "Also cover Firefox")

    unknown = await rig.orchestrator.run({"action": "observe", "terminal_id": "#000000"})
    assert unknown["status"] == "stale_target" and "find" in unknown["reason"]
    assert (await rig.orchestrator.run({"action": "find", "code": "#000000"}))["status"] == (
        "not_found"
    )


async def test_context_reads_a_long_thread_in_pages_newest_first(rig: Rig):
    rig.service.hold = asyncio.Event()
    result = await create(rig, prompt="Step 0")
    target = result["agents"][0]["terminal_id"]
    sid = target.removeprefix("thread:")
    rig.service.steps[sid] = [f"Answer {n}" for n in range(6)]
    rig.service.hold.set()
    await rig.settle()
    for n in range(1, 6):
        await rig.orchestrator.run(
            {"action": "send", "terminal_id": target, "prompt": f"Step {n}"}
        )
        await rig.settle()

    def said(page: dict) -> list[str]:
        return [e["text"] for e in page["events"] if e["from"] == "coding agent"]

    first = await rig.orchestrator.run({"action": "context", "terminal_id": target, "limit": 6})
    assert first["status"] == "observed" and first["has_more"] is True
    assert said(first) == ["Answer 4", "Answer 5"]

    pages, page = [first], first
    while page.get("has_more"):
        page = await rig.orchestrator.run(
            {"action": "context", "terminal_id": target, "limit": 6, "cursor": page["cursor"]}
        )
        pages.append(page)
    everything = [text for page in reversed(pages) for text in said(page)]
    assert everything == [f"Answer {n}" for n in range(6)]
    assert "cursor" not in pages[-1] and pages[-1]["earlier_events_omitted"] == 0
    # observe stays what it was: the newest messages, no paging keys.
    seen = await rig.orchestrator.run({"action": "observe", "terminal_id": target, "limit": 6})
    assert "has_more" not in seen and seen["earlier_events_omitted"] > 0
    assert "context" in seen["earlier"]


async def test_a_new_thread_comes_back_with_its_code_and_link(rig: Rig):
    result = await create(rig)
    [agent] = result["agents"]
    sid = agent["terminal_id"].removeprefix("thread:")
    assert agent["code"] == f"#{sid[:6]}"
    assert agent["link"].endswith(f"(thread:{sid})")
    await rig.settle()


async def test_an_order_to_a_thread_is_recorded_and_judged_as_a_run(
    rig: Rig, tmp_path, monkeypatch
):
    """The real hand-off path: the turn starts inside the send, the order is noted after it."""
    from dodaios.orchestrator.verification import recorder as run_recorder
    from dodaios.orchestrator.verification.store import ENDED, VerificationStore
    from dodaios.rsi import harness_probe
    from dodaios.rsi.harness_probe import Harness
    from dodaios.rsi.policy import DEFAULT

    monkeypatch.setattr(harness_probe, "for_runner", lambda runner: Harness(runner, "1.2.3", "1.2"))
    store = VerificationStore(tmp_path / "verification.db")
    made = run_recorder.RunRecorder(
        store, rig.service, probe=lambda runner: Harness(runner, "1.2.3", "1.2")
    )
    rig.service.add_event_listener(made.on_event)
    run_recorder.set_recorder(made)
    try:
        result = await create(rig, prompt="Fix the failing tests in tests/unit/test_app.py")
        await rig.settle()
        assert not rig.results()
        made.process_pending()
        await rig.settle()
        job_id = result["deliveries"][0]["job_id"]
        run = store.get(job_id)
        assert run is not None
        assert run["state"] == ENDED
        assert run["turn_status"] == "done"
        assert run["session_id"] == rig.threads()[0].session_id
        assert run["workdir"] == rig.workspace.folder
        assert run["primary_domain"] == "testing"
        assert run["turn_id"]
        assert run["harness_version"] == "1.2.3"
        # The default holds until the verdict, even when the folder is not a repository.
        assert [s["step"] for s in store.steps(job_id)] == [
            "bound", "turn_started", "turn_finished", "gates", "self_checks", "verdict",
        ]
        assert (run["policy_id"], run["verdict"]) == (DEFAULT.id, "unverified")
        assert len(rig.results()) == 1
    finally:
        run_recorder.set_recorder(None)
        store.close()


# ------------------------------------------------- a worktree of its own per thread


def _as_repository(folder: str) -> None:
    import subprocess
    from pathlib import Path

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "T")
    Path(folder, "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "first")


@pytest.fixture
def own_worktrees(rig: Rig, tmp_path):
    """The project is a repository, and the app gives each new thread a worktree."""
    from dodaios.orchestrator.verification import workdir
    from dodaios.orchestrator.verification.store import VerificationStore

    _as_repository(rig.workspace.folder)
    store = VerificationStore(tmp_path / "verification.db")
    idle: dict[str, int] = {}
    dirs = workdir.WorkDirs(
        store,
        thread_exists=lambda sid: rig.service.store.get_session(sid) is not None,
        idle_ms=lambda sid: idle.get(sid, 0),
        # The machine's own free space is not what these tests are about.
        free_bytes=lambda _folder: 100 * 1024**3,
    )
    workdir.set_dirs(dirs)
    try:
        yield dirs, store, idle
    finally:
        workdir.set_dirs(None)
        store.close()


async def test_a_new_thread_works_in_a_worktree_of_its_own_and_is_told_so(
    rig: Rig, own_worktrees, tmp_path
):
    from pathlib import Path

    from dodaios.orchestrator.verification import recorder as run_recorder
    from dodaios.rsi.harness_probe import Harness

    _dirs, store, _idle = own_worktrees
    made = run_recorder.RunRecorder(
        store, rig.service, probe=lambda runner: Harness(runner, "1.2.3", "1.2")
    )
    rig.service.add_event_listener(made.on_event)
    run_recorder.set_recorder(made)
    project = rig.workspace.folder
    try:
        result = await create(
            rig, agents=[{"cli": "Codex", "count": 2}],
            prompt=f"Fix the value in {Path(project) / 'app.py'}",
        )
        await rig.settle()
        made.process_pending()
    finally:
        run_recorder.set_recorder(None)

    assert result["success"] is True, result
    # The receipt still names the project; each agent's row names where it works.
    assert result["folder"] == project
    threads = {t.session_id: t for t in rig.threads()}
    assert len(threads) == 2
    folders = set()
    for agent, delivery in zip(result["agents"], result["deliveries"], strict=True):
        thread = threads[agent["terminal_id"].removeprefix("thread:")]
        folder = Path(thread.cwd)
        folders.add(thread.cwd)
        assert folder.parent.resolve() == (Path(project) / ".worktrees").resolve()
        assert agent["folder"] == thread.cwd
        assert agent["branch"].startswith("agent/codex-")
        assert (folder / "app.py").is_file()
        [prompt] = [text for sid, text in rig.service.prompts if sid == thread.session_id]
        assert prompt.startswith(f"Fix the value in {folder / 'app.py'}\n\n")
        assert f"on the new branch `{agent['branch']}`: {thread.cwd}" in prompt
        assert store.workdir(thread.cwd)["session_id"] == thread.session_id
        # The run is on record as one with a checkout of its own.
        run = store.get(delivery["job_id"])
        assert run is not None
        assert (run["workdir"], run["isolated"]) == (thread.cwd, 1)
    assert len(folders) == 2


async def test_a_thread_whose_worktree_was_put_away_has_it_back_for_its_next_turn(
    rig: Rig, own_worktrees
):
    from pathlib import Path

    from dodaios.orchestrator.verification.workdir import REST_AFTER_MS
    from dodaios.rsi import repo_identity

    dirs, _store, idle = own_worktrees
    result = await create(rig)
    target = result["agents"][0]["terminal_id"]
    await rig.settle()
    [thread] = rig.threads()
    idle[thread.session_id] = REST_AFTER_MS
    project = rig.workspace.folder
    put_away = await asyncio.to_thread(dirs.sweep, repo_identity.repo_id(project), project)
    assert put_away == [thread.cwd]
    assert not await asyncio.to_thread(Path(thread.cwd).exists)

    there: list[bool] = []

    class Seen(list):
        def append(self, item: Any) -> None:
            there.append(Path(thread.cwd, "app.py").is_file())
            super().append(item)

    rig.service.prompts = Seen(rig.service.prompts)
    receipt = await rig.orchestrator.run(
        {"action": "send", "terminal_id": target, "prompt": "Also update the docs"}
    )
    await rig.settle()

    assert receipt["status"] == "accepted", receipt
    assert there == [True]


async def test_a_project_that_is_no_repository_keeps_its_threads_in_the_folder(
    rig: Rig, tmp_path
):
    """The worktree maker is on, the folder is not a repository: all as before."""
    from dodaios.orchestrator.verification import workdir
    from dodaios.orchestrator.verification.store import VerificationStore

    store = VerificationStore(tmp_path / "verification.db")
    workdir.set_dirs(workdir.WorkDirs(store, free_bytes=lambda _folder: 100 * 1024**3))
    try:
        result = await create(rig)
        await rig.settle()
    finally:
        workdir.set_dirs(None)
        store.close()
    [thread] = rig.threads()
    assert thread.cwd == rig.workspace.folder
    assert "folder" not in result["agents"][0] and "branch" not in result["agents"][0]
    assert rig.service.prompts == [(thread.session_id, "Fix the failing tests")]


# ------------------------------------- checked runs: held or judged in the background


def _checking(rig: Rig, own_worktrees, monkeypatch, *, hold: bool) -> Any:
    """The app checks what each turn left; GitHub and the scan are stand-ins the test sets.

    ``hold`` selects the fresh policy or a stored observing control.
    """
    import json
    from dataclasses import replace

    from dodaios.orchestrator.verification import evidence, gates
    from dodaios.orchestrator.verification import recorder as run_recorder
    from dodaios.rsi import bind, harness_probe
    from dodaios.rsi.harness_probe import Harness
    from dodaios.rsi.policy import Policy

    _dirs, store, _idle = own_worktrees
    github = {
        "now": evidence.Evidence("pr_open", "running", pr=4, reason="pull request #4 is open")
    }
    sent: list[tuple[str, str]] = []

    def scan(row: dict[str, Any], _events: Any, **_kwargs: Any) -> Any:
        # The agent committed a change in its own worktree.
        return gates.GateResult(
            gates.CLEAN,
            area=gates.WorkArea(folder=row["workdir"], base=row["base_sha"], how="thread_worktree"),
            tree_id=f"tree-{row.get('iteration') or 0}", files=["app.py"], added=1,
            head_sha="c" * 40, committed=True,
        )

    def follow_up(session_id: str, prompt: str, _run_id: str, _output: int) -> str:
        sent.append((session_id, prompt))
        return "never-started"

    policy = Policy(hold=hold)

    def binding(_cell: str, _root: str) -> dict[str, Any]:
        return {"policy_id": policy.id, "arm": "active", "policy_json": policy.to_text()}

    monkeypatch.setattr(gates, "check_run", scan)
    # The sender binds the policy before the order goes out (``bind.before_send``).
    monkeypatch.setattr(bind, "binding_fields", binding)
    monkeypatch.setattr(harness_probe, "for_runner", lambda runner: Harness(runner, "1.2.3", "1.2"))
    made = run_recorder.RunRecorder(
        store, rig.service, policy_for=binding,
        probe=lambda runner: Harness(runner, "1.2.3", "1.2"),
        read_evidence=lambda _repo, sha: replace(github["now"], head_sha=sha),
        send_follow_up=follow_up,
    )
    rig.service.add_event_listener(made.on_event)
    run_recorder.set_recorder(made)
    return SimpleNamespace(recorder=made, store=store, github=github, sent=sent, json=json)


@pytest.fixture
def enforcing(rig: Rig, own_worktrees, monkeypatch):
    from dodaios.orchestrator.verification import recorder as run_recorder

    try:
        yield _checking(rig, own_worktrees, monkeypatch, hold=True)
    finally:
        run_recorder.set_recorder(None)


@pytest.fixture
def judging(rig: Rig, own_worktrees, monkeypatch):
    from dodaios.orchestrator.verification import recorder as run_recorder

    try:
        yield _checking(rig, own_worktrees, monkeypatch, hold=False)
    finally:
        run_recorder.set_recorder(None)


async def test_with_an_observing_policy_the_result_is_told_at_once_and_judged_later(
    rig: Rig, judging
):
    from dodaios.orchestrator.verification import evidence

    judging.github["now"] = evidence.Evidence(
        "pr_open", "failing", pr=4, failing=("unit",), reason="pull request #4 is open"
    )
    result = await create(rig)
    await rig.settle()
    judging.recorder.process_pending()
    await rig.settle()
    job_id = result["deliveries"][0]["job_id"]

    # The lead hears the thread's own result when its turn ends, as without the record.
    [told] = rig.results()
    assert enforcing_free(judging.json.loads(told.report))
    job = await jobs.refresh(jobs.get_ledger().get(job_id))
    assert job.state == "done"
    # The run was judged all the same; the follow-up order was withheld, not sent.
    run = judging.store.get(job_id)
    assert (run["state"], run["verdict"]) == ("ended", "failed")
    assert "follow_up_withheld" in [s["step"] for s in judging.store.steps(job_id)]
    assert judging.sent == []
    assert len(rig.service.prompts) == 1


def enforcing_free(material: dict[str, Any]) -> bool:
    """A report that is the thread's own word, not a verdict of the app's check."""
    return material["status"] == "completed" and not str(
        material.get("evidence") or ""
    ).startswith(("Checked by the app", "Not verified by the app"))


async def test_with_enforced_checks_the_result_waits_for_the_apps_verdict(rig: Rig, enforcing):
    from dodaios.orchestrator.verification import evidence

    result = await create(rig)
    await rig.settle()
    enforcing.recorder.process_pending()
    await rig.settle()
    job_id = result["deliveries"][0]["job_id"]

    # The turn is over, its checks still run: nothing is reported, the job runs on.
    run = enforcing.store.get(job_id)
    assert run["state"] == "checking"
    assert rig.results() == []
    job = await jobs.refresh(jobs.get_ledger().get(job_id))
    assert job.state == "running"

    enforcing.github["now"] = evidence.Evidence(
        "merged", "passing", pr=4, reason="pull request #4 is merged"
    )
    enforcing.recorder.tick(run["evidence_due_ms"])
    await rig.settle()

    [told] = rig.results()
    material = enforcing.json.loads(told.report)
    assert material["status"] == "completed"
    assert material["evidence"].startswith("Checked by the app")
    assert "pull request #4 is merged" in material["evidence"]
    job = await jobs.refresh(jobs.get_ledger().get(job_id))
    assert (job.state, job.detail) == ("done", "verified")
    assert enforcing.sent == []


async def test_with_enforced_checks_a_failure_brings_one_order_and_no_report(rig: Rig, enforcing):
    from dodaios.orchestrator.verification import evidence

    enforcing.github["now"] = evidence.Evidence(
        "pr_open", "failing", pr=4, failing=("unit",), reason="pull request #4 is open"
    )
    result = await create(rig)
    await rig.settle()
    enforcing.recorder.process_pending()
    await rig.settle()

    [(sid, prompt)] = enforcing.sent
    assert sid == rig.threads()[0].session_id
    assert "- unit" in prompt
    assert rig.results() == []
    job_id = result["deliveries"][0]["job_id"]
    assert enforcing.store.get(job_id)["state"] == "running"
    job = await jobs.refresh(jobs.get_ledger().get(job_id))
    assert job.state == "running"


# --------------------------------------------- a thread's job after an app restart


@pytest.fixture
def app_chat(rig: Rig, monkeypatch):
    """The app's own chat service, as a rebuilt probe looks it up."""
    monkeypatch.setattr(chat_threads, "_default_chat", lambda: rig.service)


def _as_from_an_earlier_boot(job_id: str) -> None:
    """What a restart leaves: the job's row from another boot, and no probe in memory."""
    ledger = jobs.get_ledger()
    with ledger._lock:
        ledger._conn.execute("UPDATE jobs SET boot_id = 'earlier' WHERE id = ?", (job_id,))
        ledger._conn.commit()
    jobs._probes.pop(job_id, None)


def test_the_wait_key_of_a_thread_turn_names_its_job():
    from dodaios.agent_chat.parked_work import job_id_for_key

    assert job_id_for_key("coding-thread:job_0123456789ab") == "job_0123456789ab"
    assert job_id_for_key("coding-thread:") is None


async def test_after_a_restart_the_job_of_a_thread_is_read_from_the_thread(rig: Rig, app_chat):
    from dodaios.agent_chat.parked_work import _ledger_work

    rig.service.hold = asyncio.Event()
    result = await create(rig)
    job_id = result["deliveries"][0]["job_id"]
    _as_from_an_earlier_boot(job_id)
    # The turn was carried across the restart and ends now.
    rig.service.hold.set()
    await rig.settle()

    work = _ledger_work(f"coding-thread:{job_id}", "Codex")
    assert work is not None
    answer = await work.probe()

    assert answer["status"] == "done", answer
    job = jobs.get_ledger().get(job_id)
    assert (job.state, job.boot_id) == ("done", "earlier")
    assert "done" in (job.summary or "")


async def test_after_a_restart_a_turn_that_never_came_back_is_interrupted(
    rig: Rig, app_chat, monkeypatch
):
    # A thread at rest, and the job of a turn that died with the process.
    result = await create(rig, prompt="")
    sid = result["agents"][0]["terminal_id"].removeprefix("thread:")
    jobs.start("ide_submission", job_id="job_lost00000001", target=f"thread:{sid}", title="x")
    _as_from_an_earlier_boot("job_lost00000001")

    # The first look waits: the turn host may still bring the turn back.
    job = await jobs.refresh(jobs.get_ledger().get("job_lost00000001"))
    assert job.state == "running"
    monkeypatch.setattr(chat_threads, "_REATTACH_GRACE_S", 0.0)
    job = await jobs.refresh(job)

    assert job.state == "interrupted"
    assert "did not come back" in (job.summary or "")


async def test_after_a_restart_a_pane_submission_is_still_interrupted(rig: Rig):
    jobs.start("ide_submission", job_id="job_pane000001", target="pane:t1", title="A pane")
    _as_from_an_earlier_boot("job_pane000001")
    job = await jobs.refresh(jobs.get_ledger().get("job_pane000001"))
    assert job.state == "interrupted"


async def test_before_the_chat_is_up_a_rebuilt_probe_says_nothing(rig: Rig, monkeypatch):
    result = await create(rig, prompt="")
    sid = result["agents"][0]["terminal_id"].removeprefix("thread:")
    jobs.start("ide_submission", job_id="job_early0000001", target=f"thread:{sid}", title="x")
    _as_from_an_earlier_boot("job_early0000001")

    def not_up() -> Any:
        raise RuntimeError("the web server is still starting")

    monkeypatch.setattr(chat_threads, "_default_chat", not_up)
    monkeypatch.setattr(chat_threads, "_REATTACH_GRACE_S", 0.0)
    job = await jobs.refresh(jobs.get_ledger().get("job_early0000001"))
    # Not "deleted", not "interrupted": it is simply not known yet.
    assert job.state == "running"


async def test_after_a_restart_the_wait_sees_a_carried_turn_move(rig: Rig, app_chat):
    from dodaios.agent_chat.parked_work import _ledger_work

    rig.service.hold = asyncio.Event()
    result = await create(rig)
    job_id = result["deliveries"][0]["job_id"]
    _as_from_an_earlier_boot(job_id)
    work = _ledger_work(f"coding-thread:{job_id}", "Codex")
    assert work is not None

    first = await work.probe()
    [thread] = rig.threads()
    turn_id = result["deliveries"][0]["turn_id"]
    rig.service.store.append_event(
        thread.session_id, make_event("assistant_text", {"turn_id": turn_id, "text": "still at it"})
    )
    second = await work.probe()

    assert first["status"] == second["status"] == "running"
    assert first["progress"] != second["progress"]
    board = await rig.orchestrator.run({"action": "status"})
    assert board["threads"][0]["state"] == "busy"
    rig.service.hold.set()
    await rig.settle()


# ------------------------------------- an approved domain block in the first brief


async def test_an_approved_domain_block_rides_in_the_first_brief_and_not_in_the_bubble(
    rig: Rig, tmp_path, monkeypatch
):
    from dodaios.agent_chat.service import resolve_runner
    from dodaios.orchestrator.verification import recorder as run_recorder
    from dodaios.orchestrator.verification.store import VerificationStore
    from dodaios.rsi import bind, domains, harness_probe, selector
    from dodaios.rsi.policy import ACTIVE, Policy, PolicyStore, target_for

    monkeypatch.setattr(
        harness_probe, "for_runner", lambda runner: harness_probe.Harness(runner, "1.2.3", "1.2")
    )
    store = VerificationStore(tmp_path / "verification.db")
    policies = PolicyStore(tmp_path / "rsi.db")
    made = run_recorder.RunRecorder(store, rig.service)
    rig.service.add_event_listener(made.on_event)
    run_recorder.set_recorder(made)
    bind.set_store(policies)
    prompt = "Fix the failing tests"
    cell = selector.cell_of({
        "primary_domain": domains.pre_classify(prompt)[1], "model_requested": "",
        "runner": resolve_runner("openai-codex", surface="agent"), "harness_line": "1.2",
    })
    block = "Run the tests that cover your change before you commit, and make them pass."
    policies.write(target_for(cell, ACTIVE), Policy(domain_block=block).to_text())
    try:
        result = await create(rig, prompt=prompt)
        await rig.settle()
        made.process_pending()
    finally:
        bind.set_store(None)
        run_recorder.set_recorder(None)

    [(sid, sent)] = rig.service.prompts
    assert sent == f"{prompt}\n\n{block}"
    [shown] = [
        e["payload"] for e in rig.service.store.list_events(sid) if e["kind"] == "user_message"
    ]
    # The bubble draws what was typed; the agent got the brief with the block.
    assert shown["typed"] == prompt
    assert shown["text"] == f"{prompt}\n\n{block}"
    run = store.get(result["deliveries"][0]["job_id"])
    assert run["policy_id"] == Policy(domain_block=block).id
    store.close()
    policies.close()


async def test_without_a_run_recorder_the_brief_goes_out_as_the_lead_wrote_it(rig: Rig):
    await create(rig)
    await rig.settle()
    assert [text for _sid, text in rig.service.prompts] == ["Fix the failing tests"]


async def test_omitted_mode_follows_active_grid_view_and_spawns_pane(rig: Rig):
    """When the person is in Grid view, an agent spawned without mode opens in Grid."""
    from dodaios.agentic_ide import ui_prefs

    panes = len(rig.workspace.terminals)
    ui_prefs.set_ide_view("grid", on_screen=True)
    result = await rig.orchestrator.run({"action": "create", "cli": "Codex"})
    assert result["status"] == "created" and result["mode"] == "grid", result
    assert len(rig.workspace.terminals) == panes + 1
    assert all(a["terminal_id"].startswith("pane:") for a in result["agents"])
    assert rig.threads() == []


async def test_omitted_mode_follows_remembered_grid_view_when_away_from_ide(rig: Rig):
    """When the person left Grid view for another page, new agents still open in Grid."""
    from dodaios.agentic_ide import ui_prefs

    panes = len(rig.workspace.terminals)
    ui_prefs.set_ide_view("grid", on_screen=True)
    ui_prefs.set_ide_view("grid", on_screen=False)
    result = await rig.orchestrator.run({"action": "create", "cli": "Codex"})
    assert result["status"] == "created" and result["mode"] == "grid", result
    assert len(rig.workspace.terminals) == panes + 1
    assert rig.threads() == []


async def test_explicit_chat_mode_still_spawns_thread_while_in_grid_view(rig: Rig):
    """Explicit mode='chat' opens a thread even when the user's active view is Grid."""
    from dodaios.agentic_ide import ui_prefs

    ui_prefs.set_ide_view("grid", on_screen=True)
    result = await create(rig, mode="chat", prompt="Check the build in chat")
    await rig.settle()
    assert result["success"] is True
    assert len(rig.threads()) == 1
    assert str(result["agents"][0]["terminal_id"]).startswith("thread:")


# ----------------------------------------- while_busy='queue' on chat threads


def _make_png_ref(monkeypatch, *, scope: str = "scope-1") -> tuple[Any, str]:
    import io

    from PIL import Image

    from dodaios.core import image_references

    store = image_references.ImageReferences(schedule_expiry=False)
    monkeypatch.setattr(image_references, "_STORE", store)
    out = io.BytesIO()
    Image.new("RGB", (24, 16), "blue").save(out, format="PNG")
    ref = store.add(scope, out.getvalue(), "image/png", source="upload")
    return store, ref


async def test_busy_thread_refuse_still_refuses_and_advertises_queue_true(rig: Rig):
    from dodaios.core.protocols import ExecutionContext

    rig.service.hold = asyncio.Event()
    result = await create(rig)
    target = result["agents"][0]["terminal_id"]
    await asyncio.sleep(0.05)

    tool = WorkspaceOrchestrationTool(rig.orchestrator)
    ctx = ExecutionContext("t-refuse", "follow up", {}, None)
    tool_result = await tool.execute(
        {
            "action": "send",
            "terminal_id": target,
            "prompt": "Wait until done",
            "while_busy": "refuse",
        },
        ctx,
    )

    assert tool_result.success is False
    refused = tool_result.output
    assert refused["status"] == "not_accepted"
    assert refused["busy"] is True
    assert refused["input_written"] is False
    assert refused["completed"] is False
    assert refused["while_busy_options"] == {"steer": False, "interrupt": True, "queue": True}
    assert "while_busy='queue'" in refused["next"]

    rig.service.hold.set()
    await rig.settle()
    assert [prompt for _sid, prompt in rig.service.prompts] == ["Fix the failing tests"]


async def test_busy_thread_queue_with_image_refs_runs_after_active_turn(
    rig: Rig, monkeypatch
):
    from dodaios.agent_chat import send_queue
    from dodaios.core.protocols import ExecutionContext

    monkeypatch.setattr(send_queue, "_POLL_S", 0.01)
    store, ref = _make_png_ref(monkeypatch, scope="turn:t-queue")
    rig.service.hold = asyncio.Event()
    result = await create(rig)
    target = result["agents"][0]["terminal_id"]
    sid = target.removeprefix("thread:")
    await asyncio.sleep(0.05)

    request_id = uuid4().hex
    tool = WorkspaceOrchestrationTool(rig.orchestrator)
    ctx = ExecutionContext("t-queue", "queue this screenshot", {}, None)
    tool_result = await tool.execute(
        {
            "action": "send",
            "terminal_id": target,
            "prompt": "Inspect the attached layout bug",
            "image_refs": [ref],
            "while_busy": "queue",
            "request_id": request_id,
        },
        ctx,
    )

    assert tool_result.success is True
    queued = tool_result.output
    assert queued["status"] == "queued", queued
    assert queued["input_written"] is False
    assert queued["completed"] is False
    assert queued["queue_id"]
    assert send_queue.queue_state(rig.service, sid)["items"] == [
        {"queue_id": queued["queue_id"], "text": "Inspect the attached layout bug"}
    ]
    # Even while waiting in the queue, the queued notice carries a renderable image URL.
    queued_notices = [
        e["payload"]
        for e in rig.service.store.list_events(sid)
        if e["kind"] == "notice" and e["payload"].get("kind") == "message_queued"
    ]
    assert queued_notices and queued_notices[-1]["attachments"][0]["kind"] == "image"
    assert queued_notices[-1]["attachments"][0].get("url"), queued_notices[-1]

    # Retrying the same request while queued reads the queued receipt without duplicating.
    retry = await rig.orchestrator.run(
        {
            "action": "send",
            "terminal_id": target,
            "prompt": "Inspect the attached layout bug",
            "image_refs": [ref],
            "_image_scope": "turn:t-queue",
            "while_busy": "queue",
            "request_id": request_id,
        }
    )
    assert retry["status"] == "queued"
    assert len(send_queue.queue_state(rig.service, sid)["items"]) == 1

    # Clearing the ephemeral image store while the active turn runs must not break delivery.
    store.clear_scope("turn:t-queue")

    # Release the active turn; the queued prompt runs automatically next.
    rig.service.hold.set()
    await rig.settle()

    assert len(rig.service.prompts) == 2
    assert rig.service.prompts[0] == (sid, "Fix the failing tests")
    assert rig.service.prompts[1][0] == sid
    assert rig.service.prompts[1][1].startswith("Inspect the attached layout bug")
    assert "Open every listed file" in rig.service.prompts[1][1]

    user_messages = [
        e["payload"]
        for e in rig.service.store.list_events(sid)
        if e["kind"] == "user_message"
    ]
    assert len(user_messages) == 2
    assert user_messages[1]["typed"] == "Inspect the attached layout bug"
    assert user_messages[1]["attachments"][0]["kind"] == "image"

    # The ledger receipt is updated from queued to accepted with image receipts.
    final = await rig.orchestrator.run(
        {
            "action": "send",
            "terminal_id": target,
            "prompt": "Inspect the attached layout bug",
            "image_refs": [ref],
            "_image_scope": "turn:t-queue",
            "while_busy": "queue",
            "request_id": request_id,
        }
    )
    assert final["status"] == "accepted" and final["queued"] is True
    assert final["images"][0]["image_ref"] == ref
    assert not rig.orchestrator._queued_threads


async def test_multiple_queued_prompts_on_busy_thread_execute_in_fifo_order(
    rig: Rig, monkeypatch
):
    from dodaios.agent_chat import send_queue

    monkeypatch.setattr(send_queue, "_POLL_S", 0.01)
    rig.service.hold = asyncio.Event()
    result = await create(rig)
    target = result["agents"][0]["terminal_id"]
    sid = target.removeprefix("thread:")
    await asyncio.wait_for(rig.service.runner_started.wait(), timeout=15)

    # Gate each queued turn so we prove they run strictly one-by-one in FIFO order.
    gates = [asyncio.Event(), asyncio.Event(), asyncio.Event()]
    started: list[str] = []
    entered = [asyncio.Event() for _ in gates]

    async def mark_and_wait(idx: int, label: str, _handle: Any) -> None:
        started.append(label)
        entered[idx].set()
        await gates[idx].wait()

    rig.service.steps[sid] = [
        "initial done",
        [lambda h: mark_and_wait(0, "first", h), "done 1"],
        [lambda h: mark_and_wait(1, "second", h), "done 2"],
        [lambda h: mark_and_wait(2, "third", h), "done 3"],
    ]

    for prompt in ("First follow-up", "Second follow-up", "Third follow-up"):
        queued = await rig.orchestrator.run(
            {
                "action": "send",
                "terminal_id": target,
                "prompt": prompt,
                "while_busy": "queue",
                "request_id": uuid4().hex,
            }
        )
        assert queued["status"] == "queued", queued

    # While items are waiting, while_busy='refuse' still refuses with queue=True.
    refused = await rig.orchestrator.run(
        {
            "action": "send",
            "terminal_id": target,
            "prompt": "Should not overtake",
            "while_busy": "refuse",
            "request_id": uuid4().hex,
        }
    )
    assert refused["status"] == "not_accepted"
    assert refused["while_busy_options"]["queue"] is True

    # Release initial turn -> only "first" starts.
    rig.service.hold.set()
    rig.service.hold = None
    try:
        for idx, signal in enumerate(entered):
            await asyncio.wait_for(signal.wait(), timeout=15)
            assert started == ["first", "second", "third"][: idx + 1]
            assert [text for _, text in rig.service.prompts[1:]] == [
                "First follow-up", "Second follow-up", "Third follow-up"
            ][: idx + 1]
            gates[idx].set()
    finally:
        for gate in gates:
            gate.set()
        await rig.settle()

    assert [prompt for _sid, prompt in rig.service.prompts] == [
        "Fix the failing tests",
        "First follow-up",
        "Second follow-up",
        "Third follow-up",
    ]
    assert not rig.orchestrator._queued_threads


async def test_queue_on_idle_thread_delivers_immediately(rig: Rig, monkeypatch):
    _, ref = _make_png_ref(monkeypatch, scope="scope-idle")
    result = await create(rig)
    target = result["agents"][0]["terminal_id"]
    sid = target.removeprefix("thread:")
    await rig.settle()

    sent = await rig.orchestrator.run(
        {
            "action": "send",
            "terminal_id": target,
            "prompt": "Run immediately on idle thread",
            "image_refs": [ref],
            "_image_scope": "scope-idle",
            "while_busy": "queue",
            "request_id": uuid4().hex,
        }
    )

    assert sent["status"] == "accepted", sent
    assert sent["submitted"] is True
    assert sent["input_written"] is True
    assert sent["completed"] is False
    assert sent["images"][0]["image_ref"] == ref
    await rig.settle()
    assert len(rig.service.prompts) == 2
    assert rig.service.prompts[1][1].startswith("Run immediately on idle thread")
    # Nothing was queued, so no message_queued notice was emitted.
    notices = [
        e["payload"]
        for e in rig.service.store.list_events(sid)
        if e["kind"] == "notice" and (e.get("payload") or {}).get("kind") == "message_queued"
    ]
    assert notices == []


async def test_interrupting_thread_with_queued_prompts_cleans_up_without_hanging(
    rig: Rig, monkeypatch
):
    from dodaios.agent_chat import send_queue

    monkeypatch.setattr(send_queue, "_POLL_S", 0.01)
    started = asyncio.Event()

    async def wait_until_cancelled(handle: Any) -> None:
        started.set()
        await handle.cancel.wait()

    result = await create(rig)
    target = result["agents"][0]["terminal_id"]
    sid = target.removeprefix("thread:")
    await rig.settle()

    # Start a live turn that responds to cancel like a real runner.
    rig.service.steps[sid] = [[wait_until_cancelled, "cancelled"]]
    running = await rig.orchestrator.run(
        {
            "action": "send",
            "terminal_id": target,
            "prompt": "Long running task",
            "request_id": uuid4().hex,
        }
    )
    assert running["status"] == "accepted"
    await asyncio.wait_for(started.wait(), timeout=2.0)

    first_req = uuid4().hex
    for req_id, prompt in ((first_req, "Queued A"), (uuid4().hex, "Queued B")):
        queued = await rig.orchestrator.run(
            {
                "action": "send",
                "terminal_id": target,
                "prompt": prompt,
                "while_busy": "queue",
                "request_id": req_id,
            }
        )
        assert queued["status"] == "queued"

    stopped = await asyncio.wait_for(
        rig.orchestrator.run({"action": "interrupt", "terminal_id": target}),
        timeout=3.0,
    )
    assert stopped["status"] == "interrupted"
    assert stopped["stopped"] is True
    assert stopped["dropped_queued"] == 2

    await asyncio.wait_for(rig.settle(), timeout=3.0)

    # Neither queued prompt ran, and all queue state was cleaned up.
    assert [prompt for _sid, prompt in rig.service.prompts] == [
        "Fix the failing tests",
        "Long running task",
    ]
    assert send_queue.queue_state(rig.service, sid)["items"] == []
    assert not rig.orchestrator._queued_threads
    assert not getattr(rig.service, "_society_send_queues", {})

    # The dropped request_id was recorded as expired (not delivered) and can be retried.
    retried = await rig.orchestrator.run(
        {
            "action": "send",
            "terminal_id": target,
            "prompt": "Queued A",
            "while_busy": "queue",
            "request_id": first_req,
        }
    )
    assert retried["status"] == "accepted"
    await rig.settle()
    assert [prompt for _sid, prompt in rig.service.prompts] == [
        "Fix the failing tests",
        "Long running task",
        "Queued A",
    ]


async def test_closing_thread_with_queued_prompts_cleans_up_without_hanging(
    rig: Rig, monkeypatch
):
    from dodaios.agent_chat import send_queue

    monkeypatch.setattr(send_queue, "_POLL_S", 0.01)
    rig.service.hold = asyncio.Event()
    result = await create(rig)
    target = result["agents"][0]["terminal_id"]
    sid = target.removeprefix("thread:")
    await asyncio.sleep(0.05)

    for prompt in ("Queued before close 1", "Queued before close 2"):
        queued = await rig.orchestrator.run(
            {
                "action": "send",
                "terminal_id": target,
                "prompt": prompt,
                "while_busy": "queue",
                "request_id": uuid4().hex,
            }
        )
        assert queued["status"] == "queued"

    # Simulate deleting/closing the thread even while its active turn is still held.
    assert rig.service.store.delete_session(sid) is True
    for _ in range(200):
        if not rig.orchestrator._queued_threads and not getattr(
            rig.service, "_society_send_queues", {}
        ):
            break
        await asyncio.sleep(0.01)

    assert not rig.orchestrator._queued_threads
    assert not getattr(rig.service, "_society_send_queues", {})

    rig.service.hold.set()
    await asyncio.wait_for(rig.settle(), timeout=3.0)
    assert [prompt for _sid, prompt in rig.service.prompts] == ["Fix the failing tests"]


async def test_cancel_all_clears_queued_thread_prompts_without_hanging(rig: Rig, monkeypatch):
    from dodaios.agent_chat import send_queue

    monkeypatch.setattr(send_queue, "_POLL_S", 0.01)
    started = asyncio.Event()

    async def wait_until_cancelled(handle: Any) -> None:
        started.set()
        await handle.cancel.wait()

    result = await create(rig)
    target = result["agents"][0]["terminal_id"]
    sid = target.removeprefix("thread:")
    await rig.settle()

    rig.service.steps[sid] = [[wait_until_cancelled, "cancelled"]]
    running = await rig.orchestrator.run(
        {
            "action": "send",
            "terminal_id": target,
            "prompt": "Active work before shutdown",
            "request_id": uuid4().hex,
        }
    )
    assert running["status"] == "accepted"
    await asyncio.wait_for(started.wait(), timeout=2.0)

    queued = await rig.orchestrator.run(
        {
            "action": "send",
            "terminal_id": target,
            "prompt": "Queued before shutdown",
            "while_busy": "queue",
            "request_id": uuid4().hex,
        }
    )
    assert queued["status"] == "queued"

    await asyncio.wait_for(rig.service.cancel_all(), timeout=3.0)
    await asyncio.wait_for(rig.settle(), timeout=3.0)

    assert [prompt for _sid, prompt in rig.service.prompts] == [
        "Fix the failing tests",
        "Active work before shutdown",
    ]
    assert not rig.orchestrator._queued_threads
    assert not getattr(rig.service, "_society_send_queues", {})


async def test_delegate_and_workspace_forward_selected_images_with_ui_metadata(
    rig: Rig, monkeypatch
):
    """End-to-end: delegate & workspace-orchestrate attach selected image_refs with UI URLs
    and cleanly allow tasks with no relevant images (image_refs=[])."""
    import io

    from PIL import Image

    from dodaios.brain.delegate_tool import DelegateTool
    from dodaios.core import image_references
    from dodaios.core.protocols import ExecutionContext

    store = image_references.ImageReferences(schedule_expiry=False)
    monkeypatch.setattr(image_references, "_STORE", store)
    scope = "chat:lead-img-test"

    def make_png(color: str) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (24, 16), color).save(buf, format="PNG")
        return buf.getvalue()

    bug_ref = store.add(
        scope, make_png("red"), "image/png", source="upload #1 (layout-bug.png)",
        filename="layout-bug.png",
    )
    unrelated_ref = store.add(
        scope, make_png("blue"), "image/png", source="upload #2 (lunch.png)",
        filename="lunch.png",
    )

    workspace_tool = WorkspaceOrchestrationTool(rig.orchestrator)
    delegate_tool = DelegateTool(lambda: {"workspace-orchestrate": workspace_tool})

    def turn_ctx(utterance: str) -> ExecutionContext:
        return ExecutionContext(
            uuid4(), utterance, {"approval_ref": "agent-chat:lead-img-test"}, None
        )

    # 1. Spawn via delegate with only the relevant image_ref.
    spawned = await delegate_tool.execute(
        {
            "target": "coding_agent:Claude Code",
            "task": "Fix the header spacing shown in the screenshot",
            "image_refs": [bug_ref],
            "options": {"project": "Personal Jarvis"},
        },
        turn_ctx("Fix the layout bug"),
    )
    assert spawned.success, spawned
    await rig.settle()
    thread_id = spawned.output["detail"]["agents"][0]["terminal_id"]
    sid = thread_id.removeprefix("thread:")
    [first_msg] = [
        e["payload"]
        for e in rig.service.store.list_events(sid)
        if e["kind"] == "user_message"
    ]
    assert first_msg["typed"] == "Fix the header spacing shown in the screenshot"
    assert first_msg["author"]["name"]
    [pic] = first_msg["attachments"]
    assert pic["kind"] == "image"
    assert pic["name"] == "layout-bug.png"
    assert pic["image_ref"] == bug_ref
    assert pic.get("url", "").startswith("/api/outputs/chat-media-"), pic
    assert unrelated_ref not in first_msg["text"]

    # 2. Follow-up in a subsequent turn via delegate target=pane:<thread_id> with an image_ref.
    followup = await delegate_tool.execute(
        {
            "target": f"pane:{thread_id}",
            "task": "Also check the spacing on mobile",
            "image_refs": [bug_ref],
        },
        turn_ctx("Send follow-up with the screenshot"),
    )
    assert followup.success, followup
    await rig.settle()
    user_msgs = [
        e["payload"]
        for e in rig.service.store.list_events(sid)
        if e["kind"] == "user_message"
    ]
    assert len(user_msgs) == 2
    assert user_msgs[1]["typed"] == "Also check the spacing on mobile"
    assert user_msgs[1]["attachments"][0]["name"] == "layout-bug.png"
    assert user_msgs[1]["attachments"][0]["image_ref"] == bug_ref
    assert user_msgs[1]["attachments"][0].get("url", "").startswith("/api/outputs/chat-media-")

    # 3. Task with NO relevant images via delegate (options.image_refs=[]) succeeds cleanly.
    no_img_delegate = await delegate_tool.execute(
        {
            "target": "coding_agent:Claude Code",
            "task": "Update the changelog for the release",
            "options": {"project": "Personal Jarvis", "image_refs": []},
        },
        turn_ctx("Update changelog"),
    )
    assert no_img_delegate.success, no_img_delegate
    await rig.settle()
    no_img_sid = no_img_delegate.output["detail"]["agents"][0]["terminal_id"].removeprefix(
        "thread:"
    )
    [plain_msg] = [
        e["payload"]
        for e in rig.service.store.list_events(no_img_sid)
        if e["kind"] == "user_message"
    ]
    assert not plain_msg.get("attachments")

    # 4. Direct workspace-orchestrate create with image_refs=[] also succeeds cleanly.
    no_img_ws = await workspace_tool.execute(
        {
            "action": "create",
            "cli": "Claude Code",
            "project": "Personal Jarvis",
            "prompt": "Run the lint check",
            "image_refs": [],
        },
        turn_ctx("Run lint check"),
    )
    assert no_img_ws.success, no_img_ws


def test_acp_turn_attaches_image_blocks_when_agent_advertises_image_capability(tmp_path):
    """ACP runtimes (including agy / Gemini Neon) send native image blocks when
    promptCapabilities.image is true and stay text-only otherwise."""
    import io

    from PIL import Image

    from dodaios.agent_chat import plain_chat
    from dodaios.agent_chat.runner_cli.base import CliPlan
    from dodaios.agent_runtimes.acp import AcpTurn

    img_path = tmp_path / "shot.png"
    buf = io.BytesIO()
    Image.new("RGB", (16, 12), "green").save(buf, format="PNG")
    img_path.write_bytes(buf.getvalue())

    acp = AcpTurn(turn_id="t1", cwd=str(tmp_path), prompt_text="Inspect this UI")
    plan = CliPlan(["agy", "acp"], {}, None, "acp", None, keep_stdin=True, acp=acp)
    assert plain_chat.attach_images(plan, "agy-cli", [img_path]) is True
    assert len(acp.image_blocks) == 1

    # Agent without promptCapabilities.image -> text-only prompt.
    acp._take_initialize({"agentCapabilities": {"loadSession": True}})
    acp._acp_session = "sess-1"
    no_img_req = acp._prompt_request()
    assert no_img_req["params"]["prompt"] == [{"type": "text", "text": "Inspect this UI"}]

    # Agent with promptCapabilities.image: true -> image block before text.
    acp._take_initialize(
        {"agentCapabilities": {"loadSession": True, "promptCapabilities": {"image": True}}}
    )
    with_img_req = acp._prompt_request()
    blocks = with_img_req["params"]["prompt"]
    assert len(blocks) == 2
    assert blocks[0]["type"] == "image"
    assert blocks[0]["mimeType"] == "image/png"
    assert blocks[0]["data"]
    assert blocks[1] == {"type": "text", "text": "Inspect this UI"}


async def test_busy_thread_direct_steer_overtakes_queue_and_allows_user_edit_of_queued(
    rig: Rig, monkeypatch
):
    from dodaios.agent_chat import send_queue

    monkeypatch.setattr(send_queue, "_POLL_S", 0.01)
    rig.service.hold = asyncio.Event()
    result = await create(rig)
    target = result["agents"][0]["terminal_id"]
    sid = target.removeprefix("thread:")
    await asyncio.sleep(0.05)

    steered_calls: list[tuple[str, str]] = []

    async def fake_steer(session_id: str, text: str, attachments=None) -> bool:
        steered_calls.append((session_id, text))
        return True

    monkeypatch.setattr(rig.service, "can_steer", lambda _sid: True)
    monkeypatch.setattr(rig.service, "steer", fake_steer)

    # 1. Queue a Dodaios follow-up while the agent is busy.
    queued = await rig.orchestrator.run(
        {
            "action": "send",
            "terminal_id": target,
            "prompt": "Original queued follow-up",
            "while_busy": "queue",
            "request_id": uuid4().hex,
        }
    )
    assert queued["status"] == "queued"
    queue_id = queued["queue_id"]

    # 2. Dodaios can still send a direct steer mid-turn even while another prompt is queued.
    direct = await rig.orchestrator.run(
        {
            "action": "send",
            "terminal_id": target,
            "prompt": "Direct mid-turn steering prompt",
            "while_busy": "steer",
            "request_id": uuid4().hex,
        }
    )
    assert direct["status"] == "accepted"
    assert direct["mid_turn"] is True
    assert steered_calls == [(sid, "Direct mid-turn steering prompt")]

    # 3. User can edit the Dodaios-queued prompt in the queue tray and the edited text runs next.
    assert await send_queue.edit_waiting(rig.service, sid, queue_id, "User-edited queued follow-up")
    rig.service.hold.set()
    await rig.settle()
    assert [prompt for _sid, prompt in rig.service.prompts] == [
        "Fix the failing tests",
        "User-edited queued follow-up",
    ]
