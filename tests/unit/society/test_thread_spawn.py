"""A coding thread opens other coding agents (dodaios/society/thread_spawn.py).

The chat service and its store are real; a scripted runner stands in for every
coding CLI, so no binary runs and nothing is billed.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest

from dodaios.agent_chat import app_tools, dodaios_harness, launch_models
from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat import service as chat_service
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli.plans import _PLANNERS
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.subagent_events import is_spawn_tool
from dodaios.agent_runtimes.acp import AcpTurn
from dodaios.agentic_ide import thread_folders
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.society import coding_threads, thread_spawn

KEY = "jctl_fixture-key"
TASK = "Write unit tests for the date parser in src/dates.py and run them until they pass."


class Service(AgentChatService):
    """The real service; a turn records its prompt and then waits to be released."""

    def __init__(self) -> None:
        super().__init__(AgentChatStore(":memory:"))
        self.prompts: dict[str, str] = {}
        self.release = asyncio.Event()

    async def send(self, session_id: str, text: str, *args: Any, **kwargs: Any) -> str:
        async def runner(handle: Any, prompt: str) -> None:
            self.prompts[session_id] = prompt
            await self.release.wait()
            await handle.emit(
                make_event("turn_finished", {"turn_id": handle.turn_id, "status": "done"})
            )

        kwargs.setdefault("control_runner", runner)
        return await super().send(session_id, text, *args, **kwargs)

    async def working_thread(self, folder: Path, **session: Any) -> str:
        """A thread the person gave a task, with its turn running."""
        made = self.create_session(
            provider=session.pop("provider", "claude-api"), cwd=str(folder), surface="agent",
            **session,
        )
        await self.send(made.session_id, "Fix the parser and let another agent write tests")
        return made.session_id

    def opened_by(self, caller: str) -> list[Any]:
        return [
            row for row in self.store.list_sessions(surface="agent")
            if row.started_by == f"thread:{caller}"
        ]


@pytest.fixture
async def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Service]:
    async def installed() -> dict[str, bool]:
        return dict.fromkeys(("claude", "codex", "antigravity", "kimi", "opencode"), True)

    monkeypatch.setattr(launch_models, "live_catalog", AsyncMock(return_value={}))
    monkeypatch.setattr(launch_models, "check_launch_login", lambda row: None)
    monkeypatch.setattr(chat_service, "_claude_cli_installed", lambda: True)
    monkeypatch.setattr(coding_threads, "_installed_clis", installed)
    monkeypatch.setattr(coding_threads, "_ensure_project", lambda folder: None)
    monkeypatch.setattr(
        thread_folders, "allowed_thread_folder",
        lambda folder: None if Path(folder).name == "private" else Path(folder),
    )
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name, str(tmp_path / name))
    made = Service()
    yield made
    made.release.set()
    for session_id in made.running_session_ids():
        await made.cancel(session_id)


async def approval_card(service: Service, caller: str) -> dict[str, Any]:
    """The card the person is shown, once it is stored.

    ``pending_approvals`` names it a moment earlier, before the event is written.
    """
    for _ in range(500):
        for event in service.store.list_events(caller):
            if event["kind"] == "approval_required":
                return event["payload"]
        await asyncio.sleep(0.01)
    raise AssertionError("no approval card appeared")


def project(tmp_path: Path, name: str = "website") -> Path:
    folder = tmp_path / name
    folder.mkdir()
    return folder


async def test_a_named_agent_opens_as_a_top_level_thread_beside_its_caller(
    service: Service, tmp_path: Path
) -> None:
    folder = project(tmp_path)
    caller = await service.working_thread(folder)

    receipt = await thread_spawn.open_threads(
        service, caller, [{"agent": "Antigravity", "prompt": TASK, "title": "Parser tests"}]
    )

    (thread,) = service.opened_by(caller)
    assert (thread.provider, thread.surface, thread.cwd) == ("antigravity", "agent", str(folder))
    assert thread.title == "Parser tests"
    assert thread.permission_mode == "accept-edits"
    assert TASK in service.prompts[thread.session_id]
    first = service.store.recent_user_messages(thread.session_id)[-1]["payload"]
    assert first["author"] == {"agent_id": f"thread:{caller}", "name": "Claude Code"}
    # Newest message first is the order of the project's rows.
    assert service.store.list_sessions(surface="agent")[0].session_id == thread.session_id
    (row,) = receipt["threads"]
    assert row["status"] == "started"
    assert row["link"] == f"[Parser tests](thread:{thread.session_id})"


@pytest.mark.parametrize(
    ("said", "provider"),
    [
        ("Gemini", "antigravity"),
        ("a Gemini agent", "antigravity"),
        ("Anti-Gravity Agent", "antigravity"),
        ("Codex", "openai-codex"),
        ("Claude Code", "claude-api"),
        ("OpenCode", "opencode"),
    ],
)
def test_agents_are_found_by_the_names_people_use(said: str, provider: str) -> None:
    row = coding_threads.match_provider(said)
    assert row is not None
    assert row.id == provider


def test_an_unknown_name_is_no_agent() -> None:
    assert coding_threads.match_provider("the plumber") is None


async def test_without_a_name_the_agent_is_the_callers_own(
    service: Service, tmp_path: Path
) -> None:
    caller = await service.working_thread(project(tmp_path), model="some-private-model")
    await thread_spawn.open_threads(service, caller, [{"prompt": TASK}])
    (thread,) = service.opened_by(caller)
    assert (thread.provider, thread.model) == ("claude-api", "some-private-model")


async def test_an_explicit_folder_wins(service: Service, tmp_path: Path) -> None:
    caller = await service.working_thread(project(tmp_path))
    other = project(tmp_path, "backend")
    await thread_spawn.open_threads(
        service, caller, [{"agent": "codex", "prompt": TASK, "folder": str(other)}]
    )
    assert service.opened_by(caller)[0].cwd == str(other)


async def test_access_is_the_mode_the_cli_starts_in(service: Service, tmp_path: Path) -> None:
    settings = tmp_path / "CLAUDE_CONFIG_DIR" / "settings.json"
    settings.write_text(json.dumps({"permissions": {"defaultMode": "bypassPermissions"}}))
    config = tmp_path / "CODEX_HOME" / "config.toml"
    config.write_text('approval_policy = "never"\nsandbox_mode = "danger-full-access"\n')
    caller = await service.working_thread(
        project(tmp_path), permission_mode="bypassPermissions"
    )
    await thread_spawn.open_threads(
        service, caller, [{"agent": name, "prompt": TASK} for name in ("claude", "codex")]
    )
    modes = {row.provider: row.permission_mode for row in service.opened_by(caller)}
    assert modes == {"claude-api": "bypassPermissions", "openai-codex": "full-access"}


async def test_a_planning_caller_opens_planning_agents(service: Service, tmp_path: Path) -> None:
    caller = await service.working_thread(project(tmp_path), permission_mode="plan")
    await thread_spawn.open_threads(service, caller, [{"agent": "gemini", "prompt": TASK}])
    assert service.opened_by(caller)[0].permission_mode == "plan"


@pytest.mark.parametrize("answer", ["allow", "deny"])
@pytest.mark.parametrize("beyond", ["access", "folder"])
async def test_the_person_is_asked_when_an_agent_goes_beyond_its_caller(
    service: Service, tmp_path: Path, answer: str, beyond: str
) -> None:
    # Codex in its sandbox; Kimi runs everything without asking.
    caller = await service.working_thread(
        project(tmp_path), provider="openai-codex", permission_mode="auto"
    )
    entry = {"agent": "kimi", "prompt": TASK}
    if beyond == "folder":
        entry = {"agent": "codex", "prompt": TASK, "folder": str(project(tmp_path, "private"))}
    call = asyncio.create_task(thread_spawn.open_threads(service, caller, [entry]))
    card = await approval_card(service, caller)
    assert not service.opened_by(caller)
    service.resolve_approval(caller, card["approval_id"], answer)
    if answer == "deny":
        with pytest.raises(ValueError, match="declined"):
            await call
        assert not service.opened_by(caller)
    else:
        await call
        assert len(service.opened_by(caller)) == 1


async def test_a_named_effort_is_folded_onto_the_levels_of_the_model(
    service: Service, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agent_chat.runner_cli import agy

    monkeypatch.setattr(agy, "_agy_model_ladder", lambda model: ["low", "high"])
    monkeypatch.setattr(
        coding_threads, "_launch_selection",
        AsyncMock(return_value=(coding_threads.match_provider("gemini"), "gemini-3.8-pro")),
    )
    caller = await service.working_thread(project(tmp_path))
    receipt = await thread_spawn.open_threads(
        service, caller, [{"agent": "gemini", "prompt": TASK, "effort": "X-High"}]
    )
    assert service.opened_by(caller)[0].effort == "high"
    assert receipt["threads"][0]["effort_chosen_by"] == "you"


async def test_the_task_picks_the_effort_nobody_named(
    service: Service, tmp_path: Path, briefs_on: None
) -> None:
    folder = project(tmp_path)
    (folder / "queue.py").write_text("")
    (folder / "README.md").write_text("# Overwiew")
    caller = await service.working_thread(folder)
    hard = (
        "Find the root cause of the intermittent deadlock in queue.py and fix it. "
        "Done when the stress test passes ten times in a row."
    )
    small = "Fix the typo in the heading of README.md. Done when the heading reads Overview."
    receipt = await thread_spawn.open_threads(
        service, caller,
        [{"agent": "claude", "prompt": hard}, {"agent": "claude", "prompt": small}],
    )
    levels = [thread_spawn.ORDER.index(row["effort"]) for row in receipt["threads"]]
    assert levels[0] > levels[1]
    assert {row["effort_chosen_by"] for row in receipt["threads"]} == {"the size of the task"}


@pytest.mark.parametrize("mode", ["default", "auto"])
async def test_a_brief_the_person_approved_is_not_sent_back(
    service: Service, tmp_path: Path, briefs_on: None, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In "Ask before edits" a card showed the call; a revision would need a second one."""
    from dodaios.briefs import gate

    monkeypatch.setattr(gate, "_REVISION_MIN_AGE_S", 3600.0)
    caller = await service.working_thread(project(tmp_path), permission_mode=mode)
    call = [{"agent": "codex", "prompt": "Fix the bug in src/no_such_file.py and run its tests."}]
    if mode == "default":
        await thread_spawn.open_threads(service, caller, call)
        assert len(service.opened_by(caller)) == 1
    else:
        with pytest.raises(ValueError, match="path_not_found"):
            await thread_spawn.open_threads(service, caller, call)
        assert not service.opened_by(caller)


@pytest.mark.parametrize(
    ("agent", "model"), [("opencode", ""), ("antigravity", "gemini-3.8-flash-high")]
)
def test_a_model_without_an_effort_setting_gets_none(agent: str, model: str) -> None:
    row = coding_threads.match_provider(agent)
    assert row is not None
    ladder = thread_spawn._model_ladder(row, model, "")
    level, source = thread_spawn._effort("max", None, row, ladder)
    assert level == ""
    assert "no effort setting" in source


async def test_one_wrong_entry_opens_nothing(service: Service, tmp_path: Path) -> None:
    caller = await service.working_thread(project(tmp_path))
    with pytest.raises(ValueError, match="offers: low, medium, high"):
        await thread_spawn.open_threads(
            service, caller,
            [
                {"agent": "codex", "prompt": TASK},
                {"agent": "claude", "prompt": TASK, "effort": "gigantic"},
            ],
        )
    assert not service.opened_by(caller)


async def test_the_same_call_again_is_a_retry(service: Service, tmp_path: Path) -> None:
    caller = await service.working_thread(project(tmp_path))
    call = [{"agent": "codex", "prompt": TASK}]
    first, again = await asyncio.gather(
        thread_spawn.open_threads(service, caller, call),
        thread_spawn.open_threads(service, caller, call),
    )
    assert first == again
    assert len(service.opened_by(caller)) == 1


async def test_an_opened_agent_opens_no_further_ones_until_the_person_asks(
    service: Service, tmp_path: Path
) -> None:
    caller = await service.working_thread(project(tmp_path))
    await thread_spawn.open_threads(service, caller, [{"agent": "codex", "prompt": TASK}])
    child = service.opened_by(caller)[0].session_id
    with pytest.raises(ValueError, match="do it yourself"):
        await thread_spawn.open_threads(service, child, [{"prompt": TASK}])

    await service._emit(child, make_event("user_message", {"text": "Open one more agent"}))
    await thread_spawn.open_threads(service, child, [{"prompt": TASK}])
    assert len(service.opened_by(child)) == 1


async def test_only_a_running_coding_thread_may_open_agents(
    service: Service, tmp_path: Path
) -> None:
    idle = service.create_session(provider="claude-api", cwd=str(tmp_path), surface="agent")
    for caller in ("", "unknown", idle.session_id):
        with pytest.raises(ValueError, match="running turn"):
            await thread_spawn.open_threads(service, caller, [{"prompt": TASK}])


async def test_the_card_names_the_agent_its_access_and_its_task(
    service: Service, tmp_path: Path
) -> None:
    folder = project(tmp_path)
    caller = await service.working_thread(
        folder, provider="openai-codex", permission_mode="auto"
    )
    entry = {"agent": "kimi", "title": "Parser tests", "prompt": TASK}
    call = asyncio.create_task(thread_spawn.open_threads(service, caller, [entry]))
    card = await approval_card(service, caller)
    assert card["summary"] == f"Kimi Code [Full access]: Parser tests ({folder})"
    service.resolve_approval(caller, card["approval_id"], "deny")
    with pytest.raises(ValueError, match="declined"):
        await call


@pytest.mark.parametrize("prefix", ["mcp__dodaios-threads__", "dodaios-threads_", ""])
def test_every_cli_spelling_of_the_call_reads_as_agent_and_task(prefix: str) -> None:
    from dodaios.agent_chat.approval_card import opened_agents

    args = {"agents": [
        {"agent": "Gemini", "effort": "high", "title": "Parser tests", "prompt": TASK},
        {"prompt": TASK},
    ]}
    said = opened_agents(prefix + thread_spawn.TOOL_NAME, args)
    assert said == f"Gemini high: Parser tests; {TASK}"
    assert opened_agents("mcp__github__list_agents", args) == ""


def test_the_call_is_not_drawn_as_a_sub_agent() -> None:
    assert not is_spawn_tool(f"mcp__dodaios-threads__{thread_spawn.TOOL_NAME}")


# ----------------------------------------------------------------- transport


@pytest.fixture
def app_is_up(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.core import control_key, runtime_refs

    monkeypatch.setattr(control_key, "get_control_key", lambda: KEY)
    monkeypatch.setattr(control_key, "verify_control_key", lambda key: key == KEY)
    monkeypatch.setattr(runtime_refs, "get_api_base_url", lambda: "http://127.0.0.1:47821")


def _plan(runner: str, folder: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Everything a planned CLI is told: its command line, environment and ACP setup."""
    from dodaios import devin_auth

    for prefix in ("claude", "grok", "agy", "codex", "opencode", "kimi", "cursor", "devin", "dsh"):
        if hasattr(rc, f"{prefix}_argv_prefix"):
            monkeypatch.setattr(rc, f"{prefix}_argv_prefix", lambda p=prefix: [p])
    monkeypatch.setattr(rc, "_account_env", lambda *a, **k: {})
    monkeypatch.setattr(rc, "_registry_env", lambda name, env: dict(env))
    monkeypatch.setattr(devin_auth, "login_present", lambda: True)
    plan = _PLANNERS[runner](
        prompt="hello", cwd=folder, model="", effort="", permission_mode="", resume=None
    )
    acp = json.dumps(plan.acp.to_hosted_meta()) if plan.acp is not None else ""
    return " ".join(plan.argv) + json.dumps(plan.env) + acp


#: Runners whose CLI has no way to take an MCP server for one run (docs/agentic-ide-threads.md).
_NO_WAY_IN = {"cursor-cli", "grok-cli", "kimi-cli", "dsh-cli", "custom-cli"}


def test_every_runner_opens_agents_or_is_a_known_limit() -> None:
    assert dodaios_harness.THREAD_TOOL_RUNNERS | _NO_WAY_IN == set(_PLANNERS)
    assert not dodaios_harness.THREAD_TOOL_RUNNERS & _NO_WAY_IN


@pytest.mark.parametrize("runner", sorted(dodaios_harness.THREAD_TOOL_RUNNERS - {"glm-cli"}))
def test_a_coding_thread_mounts_the_surface_under_its_own_id(
    runner: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_is_up: None
) -> None:
    surface = "http://127.0.0.1:47821/api/control/mcp/threads"
    assert surface not in _plan(runner, tmp_path, monkeypatch)
    with dodaios_harness.use_coding_thread("thread42"):
        told = _plan(runner, tmp_path, monkeypatch)
    assert surface in told
    assert "thread42" in told
    assert not list(tmp_path.iterdir()), "nothing is written into the person's project"


@pytest.mark.parametrize("runner", sorted(dodaios_harness.THREAD_TOOL_RUNNERS - {"glm-cli"}))
def test_opening_agents_and_changing_the_app_stand_side_by_side(
    runner: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_is_up: None
) -> None:
    bound = app_tools.bind("thread42")
    try:
        with dodaios_harness.use_coding_thread("thread42"):
            told = _plan(runner, tmp_path, monkeypatch)
    finally:
        app_tools.unbind(bound)
    # The tools surface ends in a slash, so one address is not found inside the other.
    for path in ("/api/control/mcp/threads", "/api/control/mcp/"):
        assert re.search(rf"127\.0\.0\.1:47821{path}(?![\w])", told), path


def _opened_servers(turn: AcpTurn, *, http: bool) -> list[dict[str, Any]]:
    turn._take_initialize({"agentCapabilities": {"mcpCapabilities": {"http": http}}})
    return turn._session_params()["mcpServers"]


def test_an_acp_agent_without_http_servers_gets_the_stdio_bridge(app_is_up: None) -> None:
    with dodaios_harness.use_coding_thread("thread42"):
        servers = dodaios_harness.acp_thread_servers()
    turn = AcpTurn("t", "/w", "hi", mcp_servers=servers, supported_mcp_only=True)

    (over_http,) = _opened_servers(turn, http=True)
    assert over_http["url"].endswith("/api/control/mcp/threads")
    (over_stdio,) = _opened_servers(turn, http=False)
    assert over_stdio["args"] == ["-m", "dodaios.mcp.agents.bridge"]


async def test_the_stdio_bridge_reaches_the_threads_surface_and_no_other(app_is_up: None) -> None:
    """The bridge as its own process, against a server that records what it is asked."""
    asked: list[str] = []

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        asked.append((await reader.readuntil(b"\r\n\r\n")).decode())
        writer.write(b"HTTP/1.1 503 Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    base = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    with dodaios_harness.use_mcp_base(base), dodaios_harness.use_coding_thread("thread42"):
        (entry,) = dodaios_harness.acp_thread_servers()
    process = await asyncio.create_subprocess_exec(
        entry.command, *entry.args, env={**os.environ, **entry.env},
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    hello = {"protocolVersion": "2025-06-18", "capabilities": {},
             "clientInfo": {"name": "agent", "version": "1"}}
    assert process.stdin is not None and process.stdout is not None
    for frame in (
        {"id": 1, "method": "initialize", "params": hello},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list", "params": {}},
    ):
        process.stdin.write((json.dumps({"jsonrpc": "2.0", **frame}) + "\n").encode())
    try:
        for _ in range(2):
            await asyncio.wait_for(process.stdout.readline(), 30)
    finally:
        process.kill()
        await process.wait()
        server.close()
    assert asked
    assert all(request.startswith("POST /api/control/mcp/threads ") for request in asked)
    assert "x-jarvis-chat-session: thread42" in asked[0].lower()


def test_the_record_of_a_hosted_turn_holds_no_control_key(app_is_up: None) -> None:
    with dodaios_harness.use_coding_thread("thread42"):
        servers = dodaios_harness.acp_thread_servers()
    meta = AcpTurn("t", "/w", "hi", mcp_servers=servers).to_hosted_meta()
    assert KEY not in json.dumps(meta)
    assert AcpTurn.from_hosted_meta("t", meta).mcp_servers == servers


async def test_the_surface_offers_one_tool_and_runs_it_for_the_calling_thread(
    service: Service, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_is_up: None
) -> None:
    from dodaios.core import runtime_refs
    from dodaios.ui.web import mcp_server_routes as routes

    app = SimpleNamespace(state=SimpleNamespace(agent_chat=service, agent_chat_factory=None))
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: app)
    monkeypatch.setitem(
        routes._SUFFIX_SURFACES, "threads",
        routes._Surface("threads", routes._build_threads_server),
    )
    caller = await service.working_thread(project(tmp_path))
    transport = httpx.ASGITransport(app=routes.build_mcp_asgi_app())
    headers = {
        "Authorization": f"Bearer {KEY}",
        "Accept": "application/json, text/event-stream",
        dodaios_harness.HEADER_NAME: caller,
    }
    async with httpx.AsyncClient(
        transport=transport, headers=headers, base_url="http://127.0.0.1"
    ) as client:

        async def call(method: str, params: dict[str, Any]) -> dict[str, Any]:
            response = await client.post(
                "/threads", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
            )
            assert response.status_code == 200, response.text
            return response.json()["result"]

        (tool,) = (await call("tools/list", {}))["tools"]
        assert tool["name"] == thread_spawn.TOOL_NAME
        assert "Antigravity" in tool["description"]
        arguments = {"agents": [{"agent": "Gemini", "prompt": TASK}]}
        done = await call("tools/call", {"name": tool["name"], "arguments": arguments})
        assert not done["isError"]
        refused = await call("tools/call", {"name": tool["name"], "arguments": {"agents": []}})
        assert refused["isError"]
    assert [row.provider for row in service.opened_by(caller)] == ["antigravity"]


def test_the_turn_host_proxy_lets_the_surface_through() -> None:
    from dodaios.agent_chat.turn_host_mcp_proxy import _allowed_mcp_path

    assert _allowed_mcp_path(dodaios_harness._THREADS_PATH)
