"""A coding thread changes the app itself: every runner, one gate, this thread's card.

The gate is the real one here: tool server, gateway, ToolExecutor and the chat's
approval bridge. Only the app behind it is a stand-in, and the vendor CLIs are planned,
not started.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from dodaios.agent_chat import app_tools, dodaios_harness, runner_api
from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.approval_bridge import ChatApprovalBridge, approval_ref
from dodaios.agent_chat.runner_cli.drive import _Outcome
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.agent_chat.runner_cli.turn import (
    app_actions_bound,
    hosted_turn_meta,
    resume_hosted_cli_turn,
)
from dodaios.agent_chat.store import AgentChatSession
from dodaios.app_actions import history
from dodaios.app_actions import policy as policy_mod
from dodaios.app_actions.catalog import FIND_TOOL, RUN_TOOL, live_catalog
from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
from dodaios.core import control_key, runtime_refs
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.protocols import ChatTurn, current_chat_turn
from dodaios.core.tool_read_only import set_chat_read_only
from dodaios.mcp import dodaios_tools_server as server
from dodaios.plugins.tool.app_action import FindAppActionTool, RunAppActionTool
from dodaios.plugins.tool.app_command import _Runtime, request_headers
from dodaios.safety.action_policy import _app_action
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor

KEY = "made-up-control-key"
URL = "http://127.0.0.1:47821/api/control/mcp/"


class _Pin(BaseModel):
    pinned: bool
    session_ids: list[str] = []


def _app(seen: list[tuple[str, Any]]) -> FastAPI:
    app = FastAPI()

    @app.get("/api/agent-chat/sessions")
    async def list_chats() -> dict[str, Any]:
        """List the chats."""
        seen.append(("list", None))
        return {"sessions": [{"session_id": "one"}]}

    @app.put("/api/agent-chat/chats/{session_id}/pin")
    async def pin_chat(session_id: str, body: _Pin) -> dict[str, Any]:
        """Pin a chat in the sidebar."""
        seen.append(("pin", (session_id, body.session_ids)))
        return {"ok": True}

    @app.delete("/api/agent-chat/sessions/{session_id}")
    async def delete_chat(session_id: str) -> dict[str, Any]:
        """Delete a chat."""
        seen.append(("delete", session_id))
        return {"ok": True}

    @app.delete("/api/agent-chat/groups/{group_id}")
    async def delete_group(group_id: str) -> dict[str, Any]:
        """Delete a chat group."""
        seen.append(("delete_group", group_id))
        return {"ok": True}

    return app


class _Rig:
    """The real gate in front of a stand-in app, and the card of each thread."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.seen: list[tuple[str, Any]] = []
        self.cards: list[tuple[str, str]] = []
        self.answer = "allow"
        #: thread -> the team agent that opened it; every other one is the person's.
        self.owners: dict[str, dict[str, str]] = {}
        app = _app(self.seen)
        monkeypatch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: app)
        monkeypatch.setattr(control_key, "get_control_key", lambda: KEY)
        self.bus = EventBus()
        self.bridge = ChatApprovalBridge(self.bus)
        self.store = SimpleNamespace(
            get_session=lambda _id: SimpleNamespace(surface="agent"), thread_owner=self.owners.get
        )
        self.service = SimpleNamespace(store=self.store, _bridge=self.bridge)
        app.state.agent_chat = self.service
        safety = JarvisConfig().safety
        assert safety.approval_mode == "bypass", "the app default a thread must not fall under"
        run = RunAppActionTool(_Runtime(lambda: app, lambda: KEY))
        manager = SimpleNamespace(
            _tools={t.name: t for t in (FindAppActionTool(), run)} | {"other-tool": _Other()},
            _tool_executor=ToolExecutor(
                self.bus, RiskTierEvaluator(safety), ApprovalWorkflow(self.bus)
            ),
        )
        runtime_refs.set_supervisor_tool_gateway(BrainSupervisorToolGateway(manager))

    def id_of(self, method: str, path_part: str) -> str:
        return next(
            e.id for e in live_catalog().values() if e.method == method and path_part in e.path
        )

    def handle(self, thread: str, mode: str = "default", **kw: Any) -> runner_api.TurnHandle:
        async def ask(_call: str, name: str, _args: dict[str, Any], summary: str) -> str:
            self.cards.append((thread, summary))
            return self.answer

        async def emit(_event: dict[str, Any]) -> None:
            return None

        session = AgentChatSession(
            session_id=thread, title="", provider=kw.pop("provider", "claude-api"), model="",
            effort="", cwd=kw.pop("cwd", ""), permission_mode=mode, vendor_session=None,
            created_ms=0, updated_ms=0, message_count=0, preview="",
            surface=kw.pop("surface", "agent"), computer_id=kw.pop("computer_id", ""),
        )
        return runner_api.TurnHandle(
            session=session, turn_id=f"turn-{thread}", emit=emit, request_approval=ask,
            cancel=asyncio.Event(), bus=self.bus, control_service=self.service, **kw,
        )

    def bound(self, handle: runner_api.TurnHandle, runner: str = "claude-cli", always=None):
        return app_actions_bound(
            handle, runner, self.bridge, always if always is not None else set()
        )

    async def call(self, thread: str, action: str, params: dict[str, Any]) -> tuple[str, bool]:
        """What the CLI of ``thread`` gets back from the tool server."""
        import mcp.types as types

        handler = server.build_server().request_handlers[types.CallToolRequest]
        with server.in_thread(thread):
            request = types.CallToolRequest(
                params=types.CallToolRequestParams(
                    name=RUN_TOOL, arguments={"action_id": action, "params": params}
                )
            )
            # Without an armed card a question would stay open for ten minutes.
            reply = await asyncio.wait_for(handler(request), 20)
        return reply.root.content[0].text, bool(reply.root.isError)


class _Other:
    name = "other-tool"
    description = "Something else the assistant has."
    schema: dict[str, Any] = {"type": "object", "properties": {}}
    risk_tier = "safe"

    async def execute(self, args: dict[str, Any], ctx: Any) -> Any:
        raise AssertionError("not called here")


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> AsyncIterator[_Rig]:
    from dodaios.app_actions import catalog

    monkeypatch.setattr(catalog, "_cache", {})
    monkeypatch.setattr(catalog, "_pointer_cache", {})
    monkeypatch.setattr(history, "history_path", lambda: tmp_path / "state" / "history.json")
    monkeypatch.setattr(policy_mod, "policy_path", lambda: tmp_path / "state" / "policy.json")
    history.reset_for_tests()
    yield _Rig(monkeypatch)
    history.reset_for_tests()
    runtime_refs._reset_for_tests()


# ------------------------------------------------------------- every runner


def test_every_runner_of_a_coding_thread_has_a_route() -> None:
    """A new runner without one fails here: the feature ships for all of them."""
    assert set(app_tools.ROUTES) == CLI_RUNNERS | {"api"}
    assert set(app_tools.ROUTES.values()) == set(app_tools._GUIDES)
    for guide in app_tools._GUIDES.values():
        # Travels on a command line that a Windows shim reads (see thread_visuals).
        assert not {"%", '"', "\n"} & set(guide)
        assert "group chats in the sidebar" in guide


@pytest.fixture
def planned(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """Plan one turn of a runner the way the driver does, without starting the CLI."""
    from dodaios import devin_auth
    from dodaios.agent_chat import turn_host_client

    for name in ("claude", "codex", "opencode", "kimi", "agy", "grok", "cursor", "dsh", "devin"):
        monkeypatch.setattr(rc, f"{name}_argv_prefix", lambda n=name: [n])
    monkeypatch.setattr(rc, "_which", lambda *names: f"/bin/{names[0]}")
    monkeypatch.setattr(rc, "_account_env", lambda platform: {})
    monkeypatch.setattr(rc, "_registry_env", lambda agent, base: dict(base))
    monkeypatch.setattr(devin_auth, "login_present", lambda: True)
    monkeypatch.setattr(dodaios_harness, "endpoint", lambda: URL)
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: KEY)
    monkeypatch.setattr(
        "dodaios.workspace.custom_clis.get_custom_cli",
        lambda _id: SimpleNamespace(
            id="mine", display_name="Mine", headless_command="mine {prompt}", headless_resume=""
        ),
    )

    async def none(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(turn_host_client, "ensure_mcp_proxy", none)
    monkeypatch.setattr(turn_host_client, "spawn", none)
    plans: list[Any] = []

    def config_files(argv: list[str]) -> str:
        files = [Path(a) for a in argv if a.endswith(".json") and Path(a).is_file()]
        return "".join(f.read_text(encoding="utf-8") for f in files)

    async def spawn(plan: Any, *_a: Any) -> Any:
        plans.append((plan, config_files(plan.argv)))
        return _Outcome("done", None, {}, None, None)

    monkeypatch.setattr(rc, "_spawn_child", spawn)

    async def plan_turn(handle: runner_api.TurnHandle, runner: str, prompt: str = "hi") -> Any:
        outcome = await rc._run_cli_once(handle, prompt, runner, None)
        assert outcome.status == "done", outcome.error
        return plans[-1]

    return plan_turn


def _sent(plan: Any) -> str:
    """Everything the agent reads at the start: its argv, stdin and ACP prompt."""
    prompt = plan.acp.prompt_text if plan.acp else ""
    return " ".join(plan.argv) + (plan.stdin_text or "") + prompt


@pytest.mark.parametrize("runner", sorted(CLI_RUNNERS))
async def test_a_threads_cli_names_its_chat_and_leaves_the_project_alone(
    rig: _Rig, planned: Any, tmp_path: Path, runner: str
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    provider = "custom-mine" if runner == "custom-cli" else "claude-api"
    handle = rig.handle("thread1", cwd=str(project), provider=provider)
    with rig.bound(handle, runner):
        plan, mcp_file = await planned(handle, runner)
    servers = json.dumps(plan.acp.to_hosted_meta()["mcp_servers"]) if plan.acp else ""
    config = " ".join(plan.argv) + json.dumps(plan.env) + mcp_file + servers
    assert control_key.turn_key(KEY, "thread1", "") in config, "its name, signed by the app"
    assert URL in config and KEY not in " ".join(plan.argv)
    assert list(project.iterdir()) == [], "nothing is written into the person's repository"
    assert "change the app itself" in _sent(plan)
    if app_tools.ROUTES[runner] == "cli":
        assert "dodaios actions find" in _sent(plan)
        assert plan.env[app_tools.TURN_KEY_ENV]
    narrow = runner not in ("claude-cli", "glm-cli", "codex-cli")
    if app_tools.ROUTES[runner] != "cli":
        assert (app_tools.TOOL_SET_HEADER in config) is narrow
    if runner in ("opencode-cli", "kimi-cli", "devin-cli"):
        assert KEY not in config, "a CLI that gets these two tools alone gets no more to open"


async def test_a_kimi_thread_keeps_the_persons_own_tool_servers(
    rig: _Rig, planned: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from dodaios.workspace import agents

    own = tmp_path / ".kimi" / "mcp.json"
    own.parent.mkdir()
    own.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(agents, "generation_of", lambda _agent: agents.KIMI_LEGACY)
    handle = rig.handle("thread1")
    with rig.bound(handle, "kimi-cli"):
        plan, _ = await planned(handle, "kimi-cli")
    files = [plan.argv[i + 1] for i, a in enumerate(plan.argv) if a == "--mcp-config-file"]
    assert len(files) == 2 and files[0] == str(own)
    plan.after_turn()
    kept = [f for f in map(Path, files) if f.exists()]
    assert kept == [own], "only the turn's own file goes"


async def test_a_codex_thread_runs_the_two_tools_without_its_own_prompt(
    rig: _Rig, planned: Any
) -> None:
    """``codex exec`` cannot ask; this app's gate does. No other tool is waved through."""
    handle = rig.handle("thread1")
    with rig.bound(handle, "codex-cli"):
        plan, _ = await planned(handle, "codex-cli")
    waved = [a for a in plan.argv if "approval_mode" in a]
    assert sorted(waved) == [
        f'mcp_servers.dodaios.tools.{tool}.approval_mode="approve"'
        for tool in (FIND_TOOL, RUN_TOOL)
    ]
    assert not any("required=true" in a for a in plan.argv), "a thread works on without them"


@pytest.mark.parametrize(
    "kind", ["other computer", "cloud", "society", "side", "no tools", "no card"]
)
async def test_a_turn_that_cannot_have_them_is_neither_armed_nor_told(
    rig: _Rig, planned: Any, kind: str
) -> None:
    from dodaios.agent_chat.runner_cli.base import _REMOTE_PLANNING
    from dodaios.agent_chat.runner_cli.cloud import CLOUD_TARGET

    kwargs: dict[str, Any] = {
        "other computer": {"computer_id": "pc-2"},
        "cloud": {"computer_id": CLOUD_TARGET},
        "society": {"surface": "society"},
        "side": {"surface": "side"},
        "no tools": {"tools_disabled": True},
        "no card": {},
    }[kind]
    handle = rig.handle("thread1", **kwargs)
    bridge = None if kind == "no card" else rig.bridge
    with app_actions_bound(handle, "opencode-cli", bridge, set()):
        assert not rig.bridge.is_armed(approval_ref("thread1"))
        assert app_tools.session_for(None) == ""
        assert app_tools.with_guide(handle, "hi", "opencode-cli", None) == "hi"
        assert app_tools.with_guide(handle, "hi", "grok-cli", None) == "hi"
        if kind == "other computer":
            token = _REMOTE_PLANNING.set(True)
            try:
                plan = rc.plan_claude(
                    prompt="hi", cwd=Path(), model="", effort="", permission_mode="", resume=None
                )
            finally:
                _REMOTE_PLANNING.reset(token)
            assert FIND_TOOL not in " ".join(plan.argv)


def test_the_guide_opens_a_conversation_once_and_never_a_command(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rc, "_which", lambda *_names: None)
    handle = rig.handle("thread1")
    with rig.bound(handle):
        check = rig.handle("thread1", tools_disabled=True)
        assert app_tools.with_guide(check, "hi", "codex-cli", None) == "hi"
        assert app_tools.with_guide(handle, "hi", "codex-cli", None).endswith("\n\nhi")
        assert app_tools.with_guide(handle, "hi", "codex-cli", "vendor-1") == "hi"
        assert app_tools.with_guide(handle, "/review", "codex-cli", None) == "/review"
        # The command is not on this machine's PATH: the agent is not told to use it.
        env: dict[str, str] = {}
        app_tools.tell_child(env, "grok-cli")
        assert app_tools.with_guide(handle, "hi", "grok-cli", None) == "hi" and env == {}


# ------------------------------------------------------------- one gate


async def test_the_threads_own_access_mode_decides(rig: _Rig) -> None:
    delete = rig.id_of("DELETE", "/sessions/")
    asking = rig.handle("thread1", "default")
    rig.answer = "deny"
    with rig.bound(asking):
        text, failed = await rig.call("thread1", delete, {"session_id": "x"})
        assert failed and "declined by the person" in text
    assert rig.cards == [("thread1", "Delete Chat")] and rig.seen == []
    with rig.bound(rig.handle("thread1", "bypassPermissions")):
        _, failed = await rig.call("thread1", delete, {"session_id": "x"})
    assert not failed and rig.seen == [("delete", "x")] and len(rig.cards) == 1
    # Plan: refused by the gate, whatever the CLI thinks of its own mode.
    set_chat_read_only("thread1", True)
    try:
        with rig.bound(rig.handle("thread1", "plan")):
            text, failed = await rig.call("thread1", delete, {"session_id": "y"})
    finally:
        set_chat_read_only("thread1", False)
    assert failed and "Plan mode" in text and len(rig.seen) == 1


async def test_a_blocked_action_stays_blocked_in_every_mode(rig: _Rig) -> None:
    pin = rig.id_of("PUT", "/pin")
    policy_mod.set_mode(pin, "block")
    for mode in ("default", "bypassPermissions"):
        with rig.bound(rig.handle("thread1", mode)):
            params = {"session_id": "x", "body": {"pinned": True}}
            _, failed = await rig.call("thread1", pin, params)
        assert failed
    assert rig.seen == [] and rig.cards == []


async def test_two_threads_at_once_ask_on_their_own_cards(rig: _Rig) -> None:
    delete = rig.id_of("DELETE", "/sessions/")

    async def turn(thread: str) -> None:
        with rig.bound(rig.handle(thread)):
            await asyncio.sleep(0)
            _, failed = await rig.call(thread, delete, {"session_id": "this_chat"})
            assert not failed

    await asyncio.gather(turn("alpha"), turn("beta"))
    assert sorted(rig.cards) == [("alpha", "Delete Chat"), ("beta", "Delete Chat")]
    assert sorted(rig.seen) == [("delete", "alpha"), ("delete", "beta")]
    assert not rig.bridge.is_armed(approval_ref("alpha"))


async def test_always_allow_covers_one_action_not_the_tool(rig: _Rig) -> None:
    """One "Always allow" on a harmless action used to wave every later delete through."""
    group, chat = rig.id_of("DELETE", "/groups/"), rig.id_of("DELETE", "/sessions/")
    always: set[str] = set()
    rig.answer = "allow_always"
    with rig.bound(rig.handle("thread1"), always=always):
        for _ in range(2):
            await rig.call("thread1", group, {"group_id": "g"})
        assert len(rig.cards) == 1 and always == {f"{RUN_TOOL}:{group}"}
        rig.answer = "deny"
        _, failed = await rig.call("thread1", chat, {"session_id": "x"})
        assert failed and len(rig.cards) == 2
        # The same for a card the vendor CLI showed itself.
        rig.bridge.note_cli_approval(
            approval_ref("thread1"), f"mcp__dodaios__{RUN_TOOL}", {"action_id": group}
        )
        _, failed = await rig.call("thread1", chat, {"session_id": "x"})
        assert failed and len(rig.cards) == 3


async def test_a_card_rule_of_the_assistant_covers_one_action(rig: _Rig, tmp_path: Path) -> None:
    from dodaios.agent_chat.service import AgentChatService
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.trust.rules import TrustRules, set_trust_rules, trust_rules

    set_trust_rules(TrustRules(tmp_path / "rules.json"))
    store = AgentChatStore(":memory:")
    svc = AgentChatService(store, bus=lambda: rig.bus)
    try:
        sid = store.create_session(
            provider="claude-api", model="m", effort="", cwd=str(tmp_path),
            surface="jarvis", permission_mode="ask",
        ).session_id
        group, chat = rig.id_of("DELETE", "/groups/"), rig.id_of("DELETE", "/sessions/")

        async def ask(action: str, decision: str) -> str:
            task = asyncio.create_task(
                svc._ask(sid, "t", "", RUN_TOOL, {"action_id": action}, "s")
            )
            for _ in range(200):
                if task.done() or svc.pending_approvals(sid):
                    break
                await asyncio.sleep(0.01)
            for card in svc.pending_approvals(sid):
                scope = "chat" if decision == "allow_always" else ""
                svc.resolve_approval(sid, card, decision, scope=scope)
            return await task

        assert await ask(group, "allow_always") == "allow_always"
        [rule] = trust_rules().items()
        assert (rule["tool"], rule["label"]) == (f"{RUN_TOOL}:{group}", "Delete Group")
        assert await ask(group, "deny") == "allow"
        assert await ask(chat, "deny") == "deny"
        # What is gone for good asks each time, whatever its card was answered with.
        assert await ask(chat, "allow_always") == "allow"
        assert await ask(chat, "deny") == "deny"
        assert trust_rules().items() == [rule]
    finally:
        set_trust_rules(None)
        store.close()


async def test_this_chat_is_the_callers_and_needs_one(rig: _Rig) -> None:
    pin = rig.id_of("PUT", "/pin")
    params = {
        "session_id": "this_chat",
        "body": {"pinned": True, "session_ids": ["this_chat", "other"]},
    }
    with rig.bound(rig.handle("thread1")):
        text, failed = await rig.call("thread1", pin, params)
    assert not failed, text
    assert rig.seen == [("pin", ("thread1", ["thread1", "other"]))]
    with server.in_thread("thread1"):  # what judges a call reads the chat it is about
        [(_, _, judged)] = _app_action(RUN_TOOL, {"action_id": pin, "params": params})
    assert (judged["session_id"], judged["session_ids"]) == ("thread1", ["thread1", "other"])
    text, failed = await rig.call("", pin, params)
    assert failed and "does not come from one" in text and len(rig.seen) == 1


async def test_reading_needs_no_card_and_a_change_does(rig: _Rig) -> None:
    """A GET of the catalog is a read in this app's own gate; the person's mode still wins."""
    read, pin = rig.id_of("GET", "/sessions"), rig.id_of("PUT", "/pin")
    assert await server.wire_read_only("thread1", RUN_TOOL, {"action_id": read}) is True
    assert await server.wire_read_only("thread1", RUN_TOOL, {"action_id": pin}) is False
    assert await server.wire_read_only("thread1", RUN_TOOL, {"action_id": "nope"}) is False
    policy_mod.set_mode(read, "ask")
    assert await server.wire_read_only("thread1", RUN_TOOL, {"action_id": read}) is False


# ------------------------------------------------------------- API runner


async def test_the_api_runner_goes_through_the_same_gate(rig: _Rig) -> None:
    delete = rig.id_of("DELETE", "/sessions/")
    handle = rig.handle("thread1", "ask", provider="openai")
    plain, note = await runner_api._turn_tools(False, "ask")
    assert not {t["name"] for t in plain} & app_tools.APP_ACTION_TOOLS and note == ""
    with rig.bound(handle, "api"):
        tools, note = await runner_api._turn_tools(False, "ask")
        assert app_tools.APP_ACTION_TOOLS <= {t["name"] for t in tools}
        assert "other-tool" not in {t["name"] for t in tools} and "this_chat" in note
        assert await runner_api._turn_tools(True, "ask") == ((), "")
        planning, _ = await runner_api._turn_tools(False, "plan")
        assert not {t["name"] for t in planning} & app_tools.APP_ACTION_TOOLS
        rig.answer = "deny"
        args = {"action_id": delete, "params": {"session_id": "this_chat"}}
        text, failed = await runner_api._run_gated_tool(
            handle, "ask", "c1", RUN_TOOL, args, Path()
        )
        assert failed and "declined by the person" in text
        rig.answer = "allow"
        _, failed = await runner_api._run_gated_tool(handle, "ask", "c2", RUN_TOOL, args, Path())
    assert not failed and rig.seen == [("delete", "thread1")]
    assert rig.cards == [("thread1", "Delete Chat")] * 2, "one card per call, from one gate"


# ------------------------------------------------------------- the service binds the turn


@pytest.mark.parametrize("surface", ["agent", "side"])
async def test_a_sent_message_runs_with_its_card_armed(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, surface: str
) -> None:
    from dodaios.agent_chat import service as service_mod
    from dodaios.agent_chat.service import AgentChatService
    from dodaios.agent_chat.store import AgentChatStore

    during: list[tuple[str, bool, Any]] = []
    store = AgentChatStore(":memory:")
    svc = AgentChatService(store, bus=lambda: rig.bus)

    async def cli_turn(handle: Any, *_a: Any, bridge: Any, **_k: Any) -> None:
        sid = handle.session.session_id
        armed = bridge is not None and bridge.is_armed(approval_ref(sid))
        during.append((app_tools.session_for(None), armed, handle.request_approval))

    monkeypatch.setattr(service_mod, "run_cli_turn", cli_turn)
    monkeypatch.setattr(service_mod, "resolve_runner", lambda *_a, **_k: "codex-cli")
    try:
        sid = store.create_session(
            provider="codex", model="", effort="", cwd=str(tmp_path), surface=surface,
            permission_mode="auto",
        ).session_id
        await svc.send(sid, "Pin this chat")
        await asyncio.wait_for(svc.wait_turn(sid), 20)
        thread = surface == "agent"
        assert [(chat, armed) for chat, armed, _ in during] == [(sid if thread else "", thread)]
        assert svc._bridge is None or not svc._bridge.is_armed(approval_ref(sid))
    finally:
        store.close()


# ------------------------------------------------------------- after a restart


async def test_a_thread_carried_over_a_restart_is_armed_again(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    delete = rig.id_of("DELETE", "/sessions/")
    handle, turn_id = rig.handle("thread1"), "turn-thread1"
    monkeypatch.setattr(dodaios_harness, "endpoint", lambda: URL)
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: KEY)
    turn = ChatTurn("thread1", handle.turn_id, "Delete this chat", True, "trace")
    token = current_chat_turn.set(turn)
    try:
        with rig.bound(handle, "agy-cli"):
            acp = SimpleNamespace(mcp_servers=dodaios_harness.acp_mcp_servers("thread1"))
            from dodaios.agent_runtimes.acp import AcpTurn

            plan = rc.CliPlan(
                [], {}, None, "acp", None, keep_stdin=True,
                acp=AcpTurn("turn-thread1", "/w", "hi", mcp_servers=acp.mcp_servers),
            )
            meta = hosted_turn_meta(handle, "agy-cli", plan, Path(), 1.0)
    finally:
        current_chat_turn.reset(token)
    assert KEY not in json.dumps(meta), "the turn host keeps this record in a file"
    assert not rig.bridge.is_armed(approval_ref("thread1"))
    during: list[Any] = []

    async def drive(_handle: Any, _proc: Any, plan: Any, *_a: Any, **_k: Any) -> Any:
        during.append((app_tools.session_for(None), plan.acp.mcp_servers[0].headers))
        during.append(await rig.call("thread1", delete, {"session_id": "this_chat"}))
        return _Outcome("done", None, {}, None, None)

    monkeypatch.setattr(rc, "_drive_cli", drive)
    proc = SimpleNamespace(meta=meta, detached=False, handed_over=False)
    await resume_hosted_cli_turn(handle, proc, bridge=rig.bridge, always_allowed=set())
    (bound, headers), (_, failed) = during
    assert bound == "thread1"
    assert headers["Authorization"] == f"Bearer {control_key.turn_key(KEY, 'thread1', turn_id)}"
    assert not failed and rig.cards == [("thread1", "Delete Chat")]
    assert rig.seen == [("delete", "thread1")]
    assert not rig.bridge.is_armed(approval_ref("thread1")) and app_tools.session_for(None) == ""


# ------------------------------------------------------------- over the wire


@asynccontextmanager
async def _served(service: Any) -> AsyncIterator[str]:
    """The app's own tool-server mount on a real loopback port."""
    import uvicorn
    from starlette.applications import Starlette
    from starlette.routing import Mount

    from dodaios.ui.web.mcp_server_routes import build_mcp_asgi_app

    app = Starlette(routes=[Mount("/api/control/mcp", app=build_mcp_asgi_app())])
    app.state.agent_chat = service
    config = uvicorn.Config(app, port=0, log_level="error", lifespan="off")
    running = uvicorn.Server(config)
    task = asyncio.create_task(running.serve())
    try:
        while not running.started:  # noqa: ASYNC110 - the server has no event for it
            await asyncio.sleep(0.01)
        port = running.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}/api/control/mcp/"
    finally:
        running.should_exit = True
        await task


async def _rpc(url: str, headers: dict[str, str], method: str, **params: Any) -> Any:
    async with httpx.AsyncClient(timeout=30) as client:
        reply = await client.post(
            url,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            headers={"Accept": "application/json, text/event-stream", **headers},
        )
    return reply.json()["result"] if reply.status_code == 200 else {}


async def _listed(url: str, headers: dict[str, str]) -> set[str]:
    return {tool["name"] for tool in (await _rpc(url, headers, "tools/list")).get("tools", ())}


AUTH = {"Authorization": f"Bearer {KEY}"}


async def test_the_header_only_takes_tools_away(rig: _Rig) -> None:
    narrow = {app_tools.TOOL_SET_HEADER: app_tools.TOOL_SET}
    async with _served(rig.service) as url:
        assert await _listed(url, AUTH) == {FIND_TOOL, RUN_TOOL, "other-tool"}
        assert await _listed(url, AUTH | narrow) == {FIND_TOOL, RUN_TOOL}
        assert await _listed(url, narrow) == set(), "the header opens nothing by itself"


async def test_the_key_of_a_turn_opens_the_two_tools_while_it_runs(rig: _Rig) -> None:
    """What a CLI gets that has no other tool of the person's, in place of the app's own key."""
    handle = rig.handle("thread1")
    own = current_chat_turn.set(ChatTurn("thread1", handle.turn_id, "Pin it", True, "trace"))
    try:
        async with _served(rig.service) as url:
            with rig.bound(handle, "opencode-cli"):
                [given] = dodaios_harness.acp_mcp_servers("thread1") or [None]
                assert given is None, "the stand-in app has no address of its own"
                key = control_key.turn_key(KEY, "thread1", handle.turn_id)
                name = control_key.turn_key(KEY, "thread1", "")
                headers = {
                    "Authorization": f"Bearer {key}", dodaios_harness.THREAD_HEADER_NAME: name
                }
                assert await _listed(url, headers) == {FIND_TOOL, RUN_TOOL}
                other = control_key.turn_key(KEY, "thread2", "")
                headers_of_another = {**headers, dodaios_harness.THREAD_HEADER_NAME: other}
                assert await _listed(url, headers_of_another) == set()
                assert await _listed(url, {**headers, "Authorization": f"Bearer {name}"}) == set()
            assert await _listed(url, headers) == set(), "the turn is over"
    finally:
        current_chat_turn.reset(own)


async def test_a_call_asks_on_no_other_threads_card(rig: _Rig) -> None:
    """A name the app did not sign may be another thread's. It borrows neither its card nor its
    Bypass, and neither does a thread that asks once its own turn is over."""
    delete = rig.id_of("DELETE", "/sessions/")
    call = {"name": RUN_TOOL, "arguments": {"action_id": delete, "params": {"session_id": "x"}}}
    rig.bridge.chat_stance = lambda _thread: "ask"
    async with _served(rig.service) as url:
        for mode in ("default", "bypassPermissions"):
            with rig.bound(rig.handle("thread1", mode)):
                for header in (dodaios_harness.THREAD_HEADER_NAME, dodaios_harness.HEADER_NAME):
                    answer = await _rpc(url, {**AUTH, header: "thread1"}, "tools/call", **call)
                    assert answer["isError"], answer
        name = {dodaios_harness.THREAD_HEADER_NAME: control_key.turn_key(KEY, "thread1", "")}
        answer = await _rpc(url, {**AUTH, **name}, "tools/call", **call)
        assert answer["isError"], answer
    assert rig.cards == [] and rig.seen == []


async def test_a_thread_a_team_agent_opened_has_no_app_actions(rig: _Rig, planned: Any) -> None:
    """As that agent itself. One the assistant opened has them, on its own card."""
    rig.owners["thread1"] = {"owner_session": "society:maker", "owner_agent": "maker"}
    rig.owners["thread2"] = {"owner_session": "society:jarvis", "owner_agent": "jarvis"}
    assert app_tools.offered(rig.handle("thread1")) is False
    assert app_tools.offered(rig.handle("thread2")) is app_tools.offered(rig.handle("mine")) is True
    plan, _ = await planned(rig.handle("thread1"), "claude-cli")
    assert RUN_TOOL not in _sent(plan)
    async with _served(rig.service) as url:
        for thread, tools in (("thread1", set()), ("thread2", {FIND_TOOL, RUN_TOOL})):
            name = control_key.turn_key(KEY, thread, "")
            named = {**AUTH, dodaios_harness.THREAD_HEADER_NAME: name}
            assert await _listed(url, named) == tools | {"other-tool"}
    # What a tool of the app asks for in a thread, it asks for in the thread's name.
    with server.in_thread("thread1"):
        headers = request_headers(_Runtime(lambda: None, lambda: KEY))
    assert headers[dodaios_harness.HEADER_NAME] == "thread1"


async def test_the_command_line_reaches_the_same_gate(rig: _Rig, tmp_path: Path) -> None:
    """The route of a CLI without tool servers, as a real child process."""
    handle = rig.handle("thread1")

    async def dodaios(
        url: str, thread: str, *args: str, stdin: str = "", **told: str
    ) -> tuple[int, str]:
        env = {
            **os.environ,
            app_tools.TOOLS_URL_ENV: url,
            app_tools.TURN_KEY_ENV: (
                control_key.turn_key(KEY, thread, handle.turn_id) if thread else ""
            ),
            **told,
            "JARVISCTL_CONTROL_KEY": KEY,
            "JARVISCTL_CONFIG_HOME": str(tmp_path),
        }
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "dodaios.cli_ctl", "actions", *args,
            env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        out, _ = await asyncio.wait_for(child.communicate(stdin.encode()), 90)
        return child.returncode or 0, out.decode("utf-8", errors="replace")

    delete = rig.id_of("DELETE", "/sessions/")
    # The mark in the shell of a thread the assistant opened: its own tools have no less.
    marked = {"JARVIS_CLI_CALLER": "assistant"}
    current_chat_turn.set(ChatTurn("thread1", handle.turn_id, "Delete it", True, "trace"))
    async with _served(rig.service) as url:
        with rig.bound(handle, "grok-cli"):
            code, out = await dodaios(url, "thread1", "find", "delete", "chat", "group")
            found = {a["title"]: a["action_id"] for a in json.loads(out)["actions"]}
            assert code == 0 and "Delete Group" in found
            for told in ({}, marked):
                code, out = await dodaios(
                    url, "thread1", "run", delete, "--params", "-",
                    stdin='{"session_id": "this_chat"}', **told,
                )
                assert code == 0, out
        assert rig.cards == [("thread1", "Delete Chat")] * 2
        assert rig.seen == [("delete", "thread1")] * 2
        # What still runs of the thread when its turn is over.
        assert (await dodaios(url, "thread1", "run", delete))[0] == 1
        # Outside a thread there is no card, so the person's own --yes is asked for.
        code, out = await dodaios(url, "", "run", delete)
        assert code == 1 and "--yes" in out
        # The shell of an agent that is no thread gets no answer, whatever it says.
        code, out = await dodaios(url, "", "run", delete, "--yes", **marked)
        assert code == 1 and "Only the person" in out
        assert len(rig.seen) == 2
