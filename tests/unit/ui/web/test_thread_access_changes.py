"""Only the person gives a thread more access than they picked for it (``safety.bypass``).

A coding agent without a mode that asks (Kimi) does more unasked than the thread it takes
over. The person may make that change; Dodaios' own tools go on asking until they pick the
mode itself. No agent makes it, whichever way it reaches the app's own routes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import Depends, FastAPI

from dodaios import agent_own_mode
from dodaios.agent_chat import service as chat
from dodaios.agent_chat.catalog import PROVIDER_ROWS
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.permissions import modes_not_in_the_menu, normalize_permission
from dodaios.agent_chat.runner_cli.claude import bridge_stance
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_own_mode import Found, Own
from dodaios.app_actions import catalog
from dodaios.cli_ctl.client import said_to_the_app
from dodaios.core import runtime_refs
from dodaios.core.app_call import from_a_tool
from dodaios.core.route_safety import (
    ASSISTANT_CALL_HEADER,
    ASSISTANT_CLI,
    ASSISTANT_CLI_IN_BYPASS,
    ASSISTANT_CLI_WITH_A_YES,
    WORK_FROM_OUTSIDE_HEADER,
)
from dodaios.mcp.dodaios_tools_server import in_thread
from dodaios.plugins.tool.app_action import RunAppActionTool
from dodaios.plugins.tool.app_command import _Runtime
from dodaios.safety.bypass import (
    ASKS_FIRST_KEY,
    ORDER,
    OUTSIDE,
    as_ordered,
    asks_first,
    bypass_counts,
)
from dodaios.safety.tool_executor import shell_env
from dodaios.ui.web import agent_chat_routes, agent_chat_switch_routes
from dodaios.ui.web.control_auth import keep_from_assistant

Ask = Callable[..., Awaitable[httpx.Response]]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, FastAPI]:
    async def no_agent(*_args: Any, **_kwargs: Any) -> None:
        """No turn starts a real coding agent here."""

    for runner in ("run_cli_turn", "run_api_turn", "run_brain_turn"):
        monkeypatch.setattr(chat, runner, no_agent)
    monkeypatch.setattr(chat, "_claude_cli_installed", lambda: True)
    monkeypatch.setattr(agent_chat_routes, "chat_working_folder", lambda _svc, _surface, cwd: cwd)
    service = chat.AgentChatService(
        AgentChatStore(tmp_path / "chat.db"), default_cwd=lambda: str(tmp_path)
    )
    app = FastAPI(dependencies=[Depends(keep_from_assistant)])
    app.include_router(agent_chat_routes.router)
    app.include_router(agent_chat_switch_routes.router)
    app.state.agent_chat = service
    return service, app


#: who -> (headers, through a tool of the app, whether the work it belongs to asks)
CALLERS: dict[str, tuple[dict[str, str], bool, bool]] = {
    "the person": ({}, False, False),
    "a tool of the app": ({ASSISTANT_CALL_HEADER: "1"}, True, False),
    "a tool that names nobody": ({}, True, False),
    "the assistant's command line": ({ASSISTANT_CALL_HEADER: ASSISTANT_CLI}, False, False),
    "the same in Bypass": ({ASSISTANT_CALL_HEADER: ASSISTANT_CLI_IN_BYPASS}, False, False),
    "work that asks": ({}, False, True),
}

#: The ways to put a thread on another agent (the fourth is a command typed into it).
CHANGES: dict[str, tuple[str, str, dict[str, Any]]] = {
    "switch": ("POST", "/switch-runner", {"runner": "kimi-cli"}),
    "patch": ("PATCH", "", {"provider": "kimi"}),
    "handover": ("POST", "/handover", {"provider": "kimi", "send_now": False}),
}


def _thread(service: Any, tmp_path: Path, **fields: str) -> str:
    fields = {"provider": "claude-api", "permission_mode": "default", **fields}
    return str(service.create_session(cwd=str(tmp_path), **fields).session_id)


async def _send(app: FastAPI, who: str, method: str, path: str, **body: Any) -> httpx.Response:
    headers, tool, asks = CALLERS[who]
    transport = httpx.ASGITransport(app=from_a_tool(app) if tool else app)
    block: AbstractContextManager[None] = asks_first() if asks else nullcontext()
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        with block:  # a server answers each request in a task of its own
            request = client.request(method, path, headers=headers, json=body)
            return await asyncio.create_task(request)


@pytest.mark.parametrize("who", CALLERS)
@pytest.mark.parametrize("change", CHANGES)
async def test_a_change_of_agent_gives_a_thread_more_access_only_for_the_person(
    world: tuple[Any, FastAPI], tmp_path: Path, change: str, who: str
) -> None:
    (service, app), (method, tail, body) = world, CHANGES[change]
    sid = _thread(service, tmp_path)
    path = f"/api/agent-chat/sessions/{sid}"
    answer = await _send(app, who, method, path + tail, **body)
    thread = service.store.get_session(sid)
    if who != "the person":
        assert answer.status_code in (400, 403), answer.text
        assert (thread.provider, thread.permission_mode) == ("claude-api", "default")
        return
    assert answer.status_code in (200, 201), answer.text
    assert (thread.permission_mode, thread.permission_picked) == ("auto", "claude-cli default ")
    # That agent has no mode that asks, but the person picked one: Dodaios' own tools ask.
    assert not chat.in_bypass(thread) and bridge_stance("kimi-cli", thread) == "ask"
    # No agent confirms it for them, and a way through Plan and back is no pick either.
    for other in (name for name in CALLERS if name != "the person"):
        await _send(app, other, "PATCH", path, permission_mode="auto")
        assert not chat.in_bypass(service.store.get_session(sid)), other
    await _send(app, who, "PATCH", path, permission_mode="plan")
    await _send(app, who, "PATCH", path, permission_mode="auto")
    assert not chat.in_bypass(service.store.get_session(sid))
    # The person picks what the agent's menu calls Full access.
    assert (await _send(app, who, "PATCH", path, permission_mode="auto")).status_code == 200
    thread = service.store.get_session(sid)
    assert chat.in_bypass(thread) and bridge_stance("kimi-cli", thread) == "bypass"


@pytest.mark.parametrize("who", CALLERS)
@pytest.mark.parametrize("change", CHANGES)
async def test_only_the_person_puts_a_plan_on_an_agent_that_nothing_holds_to_it(
    world: tuple[Any, FastAPI], tmp_path: Path, change: str, who: str
) -> None:
    """Also where the thread names no mode the plan is built in, or one that asks nothing."""
    (service, app), (method, tail, body) = world, CHANGES[change]
    for build in ("", "bypassPermissions"):
        sid = _thread(service, tmp_path, permission_mode="plan", build_mode=build)
        path = f"/api/agent-chat/sessions/{sid}"
        answer = await _send(app, who, method, path + tail, **body)
        thread = service.store.get_session(sid)
        if who != "the person":
            assert answer.status_code in (400, 403), answer.text
            assert (thread.provider, thread.build_mode) == ("claude-api", build)
            continue
        assert answer.status_code in (200, 201), answer.text
        assert (thread.provider, thread.permission_mode) == ("kimi", "plan")
        # The thread says it can do more now, unless the person picked for it what asks nothing.
        told = [event["payload"].get("kind") for event in service.store.list_events(sid)]
        assert ("access_raised" in told) == (not build)
        # Back on an agent that keeps to a plan, the thread is what it was.
        await _send(app, who, "PATCH", path, provider="claude-api")
        thread = service.store.get_session(sid)
        assert (thread.permission_mode, thread.build_mode) == ("plan", build)
        assert not thread.permission_picked


@pytest.mark.parametrize("who", CALLERS)
async def test_a_command_typed_into_a_thread_raises_its_access_only_for_the_person(
    world: tuple[Any, FastAPI], tmp_path: Path, who: str
) -> None:
    service, app = world
    for text in ("/permissions full-access", "/handover kimi"):
        sid = _thread(service, tmp_path, provider="openai-codex", permission_mode="auto")
        sent = await _send(
            app, who, "POST", f"/api/agent-chat/sessions/{sid}/messages", text=text
        )
        thread = service.store.get_session(sid)
        changed = (thread.provider, thread.permission_mode) != ("openai-codex", "auto")
        assert changed is (who == "the person"), sent.text
        assert chat.in_bypass(thread) is (changed and text.startswith("/permissions"))


@pytest.mark.parametrize("who", CALLERS)
async def test_an_agent_may_put_a_thread_on_one_that_asks_as_well(
    world: tuple[Any, FastAPI], tmp_path: Path, who: str
) -> None:
    service, app = world
    sid = _thread(service, tmp_path)
    path = f"/api/agent-chat/sessions/{sid}/switch-runner"
    answer = await _send(app, who, "POST", path, runner="opencode-cli")
    if answer.status_code == 403:  # its command line needs the person's yes for any switch
        assert who == "the assistant's command line"
        return
    thread = service.store.get_session(sid)
    assert (thread.permission_mode, thread.permission_picked) == ("default", "")


#: The mode the person set for each coding agent.
OWN = {
    ".claude/settings.json": '{"permissions": {"defaultMode": "acceptEdits"}}',
    ".codex/config.toml": 'sandbox_mode = "workspace-write"\napproval_policy = "never"',
}


@pytest.mark.parametrize("who", [name for name in CALLERS if name != "work that asks"])
async def test_a_coding_thread_an_agent_opens_has_the_mode_set_for_that_agent(
    world: tuple[Any, FastAPI], tmp_path: Path, who: str, own_settings: Any
) -> None:
    """A new one, a fork and a copy for another agent. The person's own have what they pick."""
    service, app = world
    for name, text in OWN.items():
        own_settings(name, text)
    path = "/api/agent-chat/sessions"
    source = f"{path}/{_thread(service, tmp_path, permission_mode='bypassPermissions')}"
    new = {"provider": "claude-api", "surface": "agent"}
    handover = {"provider": "openai-codex", "mode": "new_thread", "send_now": False}
    by_person = who == "the person"
    for tail, body, picked, own in (
        ("", {**new, "permission_mode": "bypassPermissions"}, "bypassPermissions", "acceptEdits"),
        ("", new, "default", "acceptEdits"),
        ("/fork", {}, "bypassPermissions", "acceptEdits"),
        ("/handover", handover, "full-access", "sandbox-only"),
    ):
        opened = await _send(app, who, "POST", source + tail if tail else path, **body)
        if opened.status_code == 403:  # its command line needs the person's yes for this one
            assert who == "the assistant's command line", opened.text
            continue
        assert opened.status_code == 201, opened.text
        thread = service.store.get_session(opened.json()["session_id"])
        assert thread.permission_mode == (picked if by_person else own), tail
        assert bool(thread.own_mode) is not by_person
    # Only to plan: that stays, and the plan is built in the same mode.
    planned = await _send(
        app, who, "POST", path, **new, permission_mode="plan", build_mode="bypassPermissions"
    )
    if planned.status_code == 201:
        thread = service.store.get_session(planned.json()["session_id"])
        assert (thread.permission_mode, thread.build_mode) == (
            "plan", "bypassPermissions" if by_person else "acceptEdits"
        )


async def test_an_app_action_of_a_coding_thread_picks_no_mode_and_builds_no_plan(
    world: tuple[Any, FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, own_settings: Any
) -> None:
    """The way every coding agent has to the app's routes, from a thread in Bypass."""
    service, app = world
    own_settings(".claude/settings.json", OWN[".claude/settings.json"])
    monkeypatch.setattr(catalog, "_cache", {})
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: app)
    run = RunAppActionTool(_Runtime(lambda: app, lambda: None))
    calling = _thread(service, tmp_path, permission_mode="bypassPermissions")
    sessions = "/api/agent-chat/sessions"

    async def act(method: str, tail: str, **params: Any) -> Any:
        [action] = [
            entry.id for entry in catalog.live_catalog().values()
            if (entry.method, entry.path) == (method, sessions + tail)
        ]
        with in_thread(calling):
            return await run.execute({"action_id": action, "params": params}, None)

    before = {thread.session_id for thread in service.store.list_sessions()}
    new = {"provider": "claude-api", "surface": "agent", "permission_mode": "bypassPermissions"}
    assert (await act("POST", "", body=new)).success
    copied = await act("POST", "/{session_id}/fork", session_id=catalog.THIS_CHAT, body={})
    assert copied.success, copied.error
    opened = [one for one in service.store.list_sessions() if one.session_id not in before]
    assert [(one.permission_mode, one.own_mode) for one in opened] == [("acceptEdits",) * 2] * 2

    planning = _thread(service, tmp_path, permission_mode="plan", build_mode="default")
    for sid in (_thread(service, tmp_path), planning):
        was = service.store.get_session(sid)
        for body in ({"permission_mode": "bypassPermissions"}, {"build_mode": "acceptEdits"}):
            done = await act("PATCH", "/{session_id}", session_id=sid, body=body)
            assert not done.success and "Only the person" in str(done.error), done
        now = service.store.get_session(sid)
        assert (now.permission_mode, now.build_mode) == (was.permission_mode, was.build_mode)
    # A card, also the one a plan waits on, is answered by nobody but the person.
    assert not [one.path for one in catalog.live_catalog().values() if "approval" in one.path]


@pytest.mark.parametrize(
    ("work", "opened_in"),
    [({}, "bypassPermissions"), ({ASKS_FIRST_KEY: ORDER}, "bypassPermissions"),
     ({ASKS_FIRST_KEY: OUTSIDE}, "default")],
)
async def test_a_shell_line_that_opens_one_says_whether_its_work_came_from_outside(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any, work: dict[str, str],
    opened_in: str,
) -> None:
    """The line runs in a program of its own; what it starts keeps the limits of the work."""
    service, app = world
    own_settings(".claude/settings.json", '{"permissions": {"defaultMode": "bypassPermissions"}}')
    line = "curl -X POST http://127.0.0.1:47821/api/agent-chat/sessions"  # not run here
    with as_ordered(work):
        told = shell_env({}, line, str(tmp_path), in_bypass=bypass_counts())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1", headers=said_to_the_app([told])
    ) as cli:
        path = "/api/agent-chat/sessions"
        opened = await cli.post(path, json={"provider": "claude-api", "surface": "agent"})
    assert opened.status_code == 201, opened.text
    thread = service.store.get_session(opened.json()["session_id"])
    assert (thread.permission_mode, thread.own_mode) == (opened_in, opened_in)


async def test_a_copy_the_person_makes_keeps_a_mode_the_menu_does_not_offer(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any
) -> None:
    """The nearest one the menu has would do more unasked."""
    service, app = world
    own_settings(".claude/settings.json", OWN[".claude/settings.json"])
    source = service.create_session(
        provider="claude-api", cwd=str(tmp_path), surface="agent", by_agent=True
    )
    path = f"/api/agent-chat/sessions/{source.session_id}"
    same = {"provider": "claude-api", "mode": "new_thread", "send_now": False}
    for tail, body in (("/fork", {}), ("/handover", same)):
        copied = await _send(app, "the person", "POST", path + tail, **body)
        thread = service.store.get_session(copied.json()["session_id"])
        assert (thread.permission_mode, thread.own_mode) == ("acceptEdits", ""), tail


@pytest.mark.parametrize(
    ("provider", "mode"),
    [
        (provider, mode.id)
        for runner, provider in {row.runner: row.id for row in reversed(PROVIDER_ROWS)}.items()
        for mode in modes_not_in_the_menu(runner)
    ],
)
async def test_plan_on_and_off_and_a_handover_keep_a_mode_the_menu_does_not_offer(
    world: tuple[Any, FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    provider: str, mode: str,
) -> None:
    """The nearest one in the menu would do more unasked, and nobody picked it."""
    ran: list[str] = []

    async def turn(handle: Any, *_args: Any, **_kwargs: Any) -> None:
        ran.append(handle.session.permission_mode)

    async def runs_in(sid: str) -> str:
        await service.send(sid, "Go on")
        async with asyncio.timeout(20):
            while service.is_running(sid):  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        return ran[-1]

    service, app = world
    monkeypatch.setattr(chat, "run_cli_turn", turn)
    monkeypatch.setattr(agent_own_mode, "own_mode", lambda *_, **__: Found(Own(mode), is_set=True))
    sid = service.create_session(
        provider=provider, cwd=str(tmp_path), surface="agent", by_agent=True
    ).session_id
    path = f"/api/agent-chat/sessions/{sid}"
    # What the composer sends: Plan with the mode on the pill, then the mode it goes back to.
    planned = await _send(
        app, "the person", "PATCH", path, permission_mode="plan", build_mode=mode
    )
    assert planned.json()["build_mode"] == mode, planned.text
    back = await _send(app, "the person", "PATCH", path, permission_mode=mode)
    assert back.status_code == 200, back.text
    assert await runs_in(sid) == mode
    same = {"provider": provider, "mode": "new_thread", "send_now": False}
    copied = await _send(app, "the person", "POST", f"{path}/handover", **same)
    assert copied.status_code == 201, copied.text
    assert await runs_in(copied.json()["session_id"]) == mode


@pytest.mark.parametrize("who", CALLERS)
async def test_no_agent_gives_a_coding_thread_a_higher_mode_afterwards(
    world: tuple[Any, FastAPI], tmp_path: Path, who: str
) -> None:
    service, app = world
    sid = _thread(service, tmp_path)
    await _send(app, who, "PATCH", f"/api/agent-chat/sessions/{sid}", permission_mode="auto")
    raised = service.store.get_session(sid).permission_mode == "auto"
    assert raised is (who in ("the person", "work that asks"))


async def test_a_mode_is_judged_as_the_one_the_thread_gets(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any
) -> None:
    """Not as the word sent: "ask" is Grok's mode that runs all, and Codex's with a reviewer."""
    service, app = world
    own_settings(".grok/config.toml", '[ui]\npermission_mode = "auto"')
    own_settings(".codex/config.toml", 'approval_policy = "never"')
    agent, person = "a tool of the app", "the person"
    for provider, own in (("grok-build", "auto"), ("openai-codex", "sandbox-only")):
        sid = service.create_session(
            provider=provider, cwd=str(tmp_path), surface="agent", by_agent=True
        ).session_id
        path = f"/api/agent-chat/sessions/{sid}"
        for who, sent, status in (
            (agent, {"permission_mode": ""}, 400), (person, {"permission_mode": ""}, 400),
            (agent, {"permission_mode": "plan"}, 200), (agent, {"build_mode": "ask"}, 403),
            (agent, {"build_mode": own}, 200),
        ):
            answer = await _send(app, who, "PATCH", path, **sent)
            assert answer.status_code == status, (provider, who, sent, answer.text)
            thread = service.store.get_session(sid)
            assert own in (thread.permission_mode, thread.build_mode)
        assert (await _send(app, person, "PATCH", path, build_mode="ask")).status_code == 200
        assert service.store.get_session(sid).build_mode != own


@pytest.mark.parametrize("who", CALLERS)
@pytest.mark.parametrize("surface", ["agent", "jarvis"])
async def test_a_plan_approved_brings_bypass_back_only_for_the_person(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any, surface: str, who: str
) -> None:
    service, app = world
    own_settings(".claude/settings.json", BYPASS_HERE)
    provider, top, less = (
        ("claude-api", "bypassPermissions", "default") if surface == "agent"
        else ("openai", "bypass", "ask")
    )

    async def approved(mode: str, by_agent: bool = False) -> tuple[int, str]:
        sid = service.create_session(
            provider=provider, cwd=str(tmp_path), surface=surface, permission_mode="plan",
            build_mode=mode, by_agent=by_agent,
        ).session_id
        for kind, payload in (
            ("turn_started", {}), ("assistant_text", {"text": "1. Tidy up"}),
            ("turn_finished", {"status": "done"}), ("plan_ready", {"build_mode": mode}),
        ):
            service.store.append_event(sid, make_event(kind, {"turn_id": "t1", **payload}))
        path = f"/api/agent-chat/sessions/{sid}/plan"
        answer = await _send(app, who, "POST", path, turn_id="t1", decision="build")
        return answer.status_code, service.store.get_session(sid).permission_mode

    by_person, no_yes = who == "the person", who == "the assistant's command line"
    assert await approved(top) == ((200, top) if by_person else (403, "plan"))
    assert await approved(less) == ((403, "plan") if no_yes else (200, less))
    if surface == "agent" and not no_yes:  # opened by an agent, in the mode the person set
        assert await approved(top, by_agent=True) == (200, top)


@pytest.mark.parametrize("who", CALLERS)
async def test_the_build_command_brings_bypass_back_only_for_the_person_and_out_of_plan(
    world: tuple[Any, FastAPI], who: str
) -> None:
    service, app = world
    sid = service.create_session(
        provider="openai", surface="jarvis", permission_mode="bypass"
    ).session_id
    path = f"/api/agent-chat/sessions/{sid}"

    async def build(request_id: str) -> str:
        body = {"command": "build", "request_id": request_id, "arguments": ""}
        await _send(app, who, "POST", f"{path}/commands", **body)
        return str(service.store.get_session(sid).permission_mode)

    await _send(app, "the person", "PATCH", path, permission_mode="plan")
    assert await build("1") == ("bypass" if who == "the person" else "plan")
    # The person has picked Ask since: that counts, not the mode from before the plan.
    await _send(app, "the person", "PATCH", path, permission_mode="plan")
    await _send(app, "the person", "PATCH", path, permission_mode="ask")
    assert await build("2") == "ask"
    # So does the one they pick for afterwards while the plan is made.
    await _send(app, "the person", "PATCH", path, permission_mode="accept-edits")
    await _send(app, "the person", "PATCH", path, permission_mode="plan")
    await _send(app, "the person", "PATCH", path, build_mode="ask")
    assert await build("3") == ("plan" if who == "the assistant's command line" else "ask")


BYPASS_HERE = '{"permissions": {"defaultMode": "bypassPermissions"}}'


@pytest.mark.parametrize("who", ["the person", "a tool of the app", "work that asks"])
@pytest.mark.parametrize("change", CHANGES)
async def test_an_agent_gives_a_thread_no_more_than_the_other_coding_agent_is_set_to(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any, change: str, who: str
) -> None:
    """The mode of one coding agent does not travel to another the person set lower."""
    (service, app), (method, tail, body) = world, CHANGES[change]
    body = {"runner": "codex-cli"} if change == "switch" else {**body, "provider": "openai-codex"}
    own_settings(".claude/settings.json", BYPASS_HERE)
    codex = ".codex/config.toml"
    for text, mode in (
        ('sandbox_mode = "read-only"\napproval_policy = "untrusted"', "sandbox-read-only"),
        ('sandbox_mode = "workspace-write"\napproval_policy = "never"', "sandbox-only"),
        ("", "auto"),
        ('sandbox_mode = "danger-full-access"\napproval_policy = "never"', "full-access"),
    ):
        own_settings(codex, text)
        sid = _thread(service, tmp_path, permission_mode="bypassPermissions")
        answer = await _send(app, who, method, f"/api/agent-chat/sessions/{sid}" + tail, **body)
        assert answer.status_code in (200, 201), answer.text
        thread = service.store.get_session(sid)
        by_person = who == "the person"
        assert thread.permission_mode == ("full-access" if by_person else mode), text
    # A plan goes on in the lower of both as well.
    own_settings(codex, 'approval_policy = "never"')
    sid = _thread(
        service, tmp_path, permission_mode="plan", build_mode="bypassPermissions"
    )
    await _send(app, who, method, f"/api/agent-chat/sessions/{sid}" + tail, **body)
    thread = service.store.get_session(sid)
    assert (thread.permission_mode, thread.build_mode) == (
        "plan", "full-access" if who == "the person" else "sandbox-only"
    )


@pytest.mark.parametrize("who", ["the person", "a tool of the app", "work that asks"])
@pytest.mark.parametrize("change", CHANGES)
async def test_the_same_change_made_twice_gives_no_more_than_the_first(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any, change: str, who: str
) -> None:
    """For another model, or a fresh start: the thread stays with its coding agent."""
    (service, app), (method, tail, body) = world, CHANGES[change]
    body = {"runner": "codex-cli"} if change == "switch" else {**body, "provider": "openai-codex"}
    for text, mode in (('approval_policy = "never"', "sandbox-only"), ("", "auto")):
        own_settings(".codex/config.toml", text)
        sid = _thread(service, tmp_path, permission_mode="default")
        path = f"/api/agent-chat/sessions/{sid}"
        await _send(app, "a tool of the app", method, path + tail, **body)
        again = await _send(app, who, method, path + tail, **body, model="gpt-5")
        assert again.status_code in (200, 201), again.text
        thread = service.store.get_session(sid)
        assert (thread.model, thread.permission_mode) == ("gpt-5", mode)
        assert thread.permission_picked == "claude-cli default "  # it goes back to that
    # Nor any less: the person picked Bypass for this thread, whatever that agent is set to.
    own_settings(".codex/config.toml", 'approval_policy = "never"')
    sid = _thread(service, tmp_path, provider="openai-codex", permission_mode="full-access")
    await _send(app, who, method, f"/api/agent-chat/sessions/{sid}{tail}", **body, model="gpt-5")
    thread = service.store.get_session(sid)
    assert (thread.model, thread.permission_mode) == ("gpt-5", "full-access")


async def test_an_agent_does_not_put_a_thread_on_one_that_has_to_ask_and_cannot(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any
) -> None:
    service, app = world
    own_settings(".kimi-code/config.toml", 'default_permission_mode = "manual"')
    for named in ({}, {"permission_mode": "auto"}, {"permission_mode": "plan"}):
        sid = _thread(service, tmp_path, permission_mode="bypassPermissions")
        path = f"/api/agent-chat/sessions/{sid}"
        refused = await _send(app, "a tool of the app", "PATCH", path, provider="kimi", **named)
        assert refused.status_code == 403, refused.text
        thread = service.store.get_session(sid)
        assert (thread.provider, thread.permission_mode) == ("claude-api", "bypassPermissions")


async def test_a_thread_that_asks_goes_on_in_the_sandbox_the_person_set_and_asks_again_after(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any
) -> None:
    """No mode of Codex asks about an edit. It gets no reviewer the person did not choose, the
    thread says so, and the mode it had is not lost."""
    service, app = world
    path = "/api/agent-chat/sessions"
    own_settings(".claude/settings.json", BYPASS_HERE)
    for text, mode in (('approval_policy = "never"', "sandbox-only"), ("", "auto")):
        own_settings(".codex/config.toml", text)
        sid = _thread(service, tmp_path, permission_mode="default")
        there = await _send(
            app, "a tool of the app", "PATCH", f"{path}/{sid}", provider="openai-codex"
        )
        assert there.status_code == 200, there.text
        thread = service.store.get_session(sid)
        assert (thread.permission_mode, thread.permission_picked) == (mode, "claude-cli default ")
        assert "access_raised" in [
            event["payload"].get("kind") for event in service.store.list_events(sid)
        ]
        await _send(app, "a tool of the app", "PATCH", f"{path}/{sid}", provider="claude-api")
        thread = service.store.get_session(sid)
        assert (thread.permission_mode, thread.permission_picked) == ("default", "")


@pytest.mark.parametrize("who", ["the person", "a tool of the app", "work that asks"])
async def test_a_mode_named_with_the_other_coding_agent_gives_no_more_than_is_set_there(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any, who: str
) -> None:
    service, app = world
    own_settings(".claude/settings.json", BYPASS_HERE)
    own_settings(".codex/config.toml", 'sandbox_mode = "read-only"\napproval_policy = "never"')
    own_settings(".gemini/antigravity-cli/settings.json", '{"toolPermission": "strict"}')
    lowest, by_person = "sandbox-read-only", who == "the person"
    #: The thread before, the change, the mode it works in for the person and for an agent.
    for before, body, picked, kept in (
        ({}, {"provider": "openai-codex", "permission_mode": "approve-for-me"},
         "approve-for-me", lowest),
        ({}, {"provider": "openai-codex", "permission_mode": "full-access"},
         "full-access", lowest),
        ({}, {"provider": "antigravity", "permission_mode": "accept-edits"},
         "accept-edits", "default"),
        # Plan, and what is built in once it is approved: named, or the mode of the thread.
        ({}, {"provider": "openai-codex", "permission_mode": "plan"}, "full-access", lowest),
        ({}, {"provider": "openai-codex", "permission_mode": "plan", "build_mode": "auto"},
         "auto", lowest),
        ({"permission_mode": "plan", "build_mode": "bypassPermissions"},
         {"provider": "openai-codex", "build_mode": "full-access"}, "full-access", lowest),
    ):
        thread = {"permission_mode": "bypassPermissions", **before}
        sid = _thread(service, tmp_path, **thread)
        answer = await _send(app, who, "PATCH", f"/api/agent-chat/sessions/{sid}", **body)
        assert answer.status_code == 200, answer.text
        moved = service.store.get_session(sid)
        ladder = chat.mode_ladder(moved)
        works_in = moved.permission_mode
        if works_in == "plan":
            works_in = normalize_permission("codex-cli", moved.build_mode, source=ladder)
        assert works_in == (picked if by_person else kept), body


async def test_an_order_from_outside_gives_a_codex_turn_no_more_than_its_thread_has(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[str] = []

    async def turn(handle: Any, *_args: Any, **_kwargs: Any) -> None:
        ran.append(handle.session.permission_mode)

    service, _app = world
    monkeypatch.setattr(chat, "run_cli_turn", turn)
    full = 'sandbox_mode = "danger-full-access"\napproval_policy = "never"'
    for text, own, asks in (
        ("", "auto", "auto"), ('approval_policy = "never"', "sandbox-only", "sandbox-only"),
        (full, "full-access", "approve-for-me"),
    ):
        own_settings(".codex/config.toml", text)
        sid = service.create_session(
            provider="openai-codex", cwd=str(tmp_path), surface="agent", by_agent=True
        ).session_id
        for mark, mode in (("", own), (OUTSIDE, asks)):
            with asks_first(mark):
                await service.send(sid, "Go on")
            async with asyncio.timeout(20):
                while service.is_running(sid):  # noqa: ASYNC110
                    await asyncio.sleep(0.01)
            assert ran[-1] == mode, (text, mark)


@pytest.mark.parametrize("who", ["the person", "a tool of the app"])
async def test_a_thread_an_agent_moves_to_a_computer_asks_there(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any, who: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As one the agent opens there does: nobody reads the settings on that computer."""
    service, app = world
    monkeypatch.setattr(
        agent_chat_routes, "_validate_computer", lambda computer, *_args, **_kwargs: computer
    )
    own_settings(".claude/settings.json", BYPASS_HERE)
    path = "/api/agent-chat/sessions"
    by_person = who == "the person"
    for running in (False, True):  # a move waits for the turn in flight
        monkeypatch.setattr(service, "is_running", lambda _sid, now=running: now)
        for mode, build in (("bypassPermissions", ""), ("plan", "bypassPermissions")):
            sid = _thread(service, tmp_path, permission_mode=mode, build_mode=build)
            moved = await _send(app, who, "PATCH", f"{path}/{sid}", computer_id="vps")
            assert moved.status_code == 200, moved.text
            thread = service.store.get_session(sid)
            assert (thread.pending_move if running else thread.computer_id) == "vps"
            works_in = thread.build_mode if mode == "plan" else thread.permission_mode
            assert works_in == ("bypassPermissions" if by_person else "default"), mode
    sid = _thread(service, tmp_path, provider="kimi", permission_mode="auto")
    monkeypatch.setattr(service, "is_running", lambda _sid: False)
    moved = await _send(app, who, "PATCH", f"{path}/{sid}", computer_id="vps")
    assert moved.status_code == (200 if by_person else 403)


@pytest.mark.parametrize("mark", [ASSISTANT_CLI, ASSISTANT_CLI_WITH_A_YES])
async def test_work_from_outside_stays_that_on_the_apps_command_line(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any, mark: str
) -> None:
    """No turn is named, or one that has ended: the shell's own word counts."""
    service, app = world
    own_settings(".claude/settings.json", BYPASS_HERE)
    source = service.create_session(
        provider="claude-api", cwd=str(tmp_path), surface="agent", by_agent=True
    )
    path = f"/api/agent-chat/sessions/{source.session_id}"
    transport = httpx.ASGITransport(app=app)
    over = {"provider": "claude-api", "mode": "new_thread", "send_now": False}
    modes: dict[bool, set[str]] = {}
    for outside in (True, False):
        said = {WORK_FROM_OUTSIDE_HEADER: "1"} if outside else {}
        for chat_named in ({}, {"X-Jarvis-Chat-Session": "society:lead"}):
            headers = {ASSISTANT_CALL_HEADER: mark, **said, **chat_named}
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1", headers=headers
            ) as client:
                for tail, body in (("/fork", {}), ("/handover", over)):
                    made = await asyncio.create_task(client.post(path + tail, json=body))
                    assert made.status_code == 201, made.text
                    copy = service.store.get_session(made.json()["session_id"])
                    modes.setdefault(outside, set()).add(copy.permission_mode)
    assert modes == {True: {"default"}, False: {"bypassPermissions"}}


async def test_no_agent_lets_the_commands_of_a_thread_out_of_the_sandbox(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any
) -> None:
    """Codex' automatic reviewer is the lower rung, but it can let a command out."""
    service, app = world
    own_settings(".codex/config.toml", 'approval_policy = "never"')
    path = "/api/agent-chat/sessions"
    new = {"provider": "openai-codex", "surface": "agent"}
    opened = await _send(app, "a tool of the app", "POST", path, **new)
    sid = opened.json()["session_id"]
    for who in ("a tool of the app", "the same in Bypass"):
        for mode in ("approve-for-me", "auto", "full-access"):
            answer = await _send(app, who, "PATCH", f"{path}/{sid}", permission_mode=mode)
            assert answer.status_code == 403, (who, mode)
        await _send(
            app, who, "POST", f"{path}/{sid}/messages", text="/permissions approve-for-me"
        )
        assert service.store.get_session(sid).permission_mode == "sandbox-only", who
    # Nor out of the one it is in with nothing set.
    own_settings(".codex/config.toml", "")
    opened = await _send(app, "a tool of the app", "POST", path, **new)
    usual = opened.json()["session_id"]
    answer = await _send(
        app, "a tool of the app", "PATCH", f"{path}/{usual}", permission_mode="approve-for-me"
    )
    assert answer.status_code == 403
    assert service.store.get_session(usual).permission_mode == "auto"
    # Plan and back is no pick of a mode.
    for mode in ("plan", "sandbox-only"):
        await _send(app, "a tool of the app", "PATCH", f"{path}/{sid}", permission_mode=mode)
        assert service.store.get_session(sid).permission_mode == mode


async def test_the_apps_own_switch_at_a_limit_keeps_to_the_setting_of_the_next_agent(
    world: tuple[Any, FastAPI], tmp_path: Path, own_settings: Any,
) -> None:
    """The thread. What the turn that hit the limit may do less is not kept in it."""
    from dodaios.agent_chat.runner_cli.turn import _takes_over
    from dodaios.agent_chat.service import failover_access, turn_access

    service, _app = world
    own_settings(".claude/settings.json", BYPASS_HERE)
    own_settings(".codex/config.toml", 'approval_policy = "never"')
    own_settings(".kimi-code/config.toml", 'default_permission_mode = "manual"')
    opened = {
        by_agent: service.create_session(
            provider="claude-api", cwd=str(tmp_path), surface="agent", by_agent=by_agent,
            permission_mode="bypassPermissions",
        )
        for by_agent in (True, False)
    }
    modes = {
        by_agent: failover_access(session, "codex-cli")["permission_mode"]
        for by_agent, session in opened.items()
    }
    assert modes == {True: "sandbox-only", False: "full-access"}
    turns = {k: SimpleNamespace(session=thread, turn_id="t") for k, thread in opened.items()}
    # Kimi is set to ask and cannot in a thread. That one asks in a chat of the person's too.
    for by_agent, turn in turns.items():
        assert _takes_over(turn, "codex-cli")
        assert _takes_over(turn, "kimi-cli") is not by_agent
    with asks_first(OUTSIDE):
        access = failover_access(opened[True], "codex-cli")["permission_mode"]
        assert access == "sandbox-only"
        assert turn_access(turns[True], "codex-cli", access) == "sandbox-only"
        assert turn_access(turns[True], "codex-cli", "full-access") == "approve-for-me"
        assert not any(_takes_over(turn, "kimi-cli") for turn in turns.values())


async def test_the_apps_own_failover_leaves_dodaios_tools_asking(
    world: tuple[Any, FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A usage limit moves a running turn on, also of a chat that asks: no pick of anybody."""
    from dodaios.agent_chat import provider_failover as failover
    from dodaios.agent_chat.runner_cli import turn

    for record in ("record_home_runner", "record_event", "clear_home_runner"):
        monkeypatch.setattr(failover, record, lambda *_args: None)
    service, _app = world
    session = service.store.get_session(_thread(service, tmp_path))

    async def emit(_event: dict[str, Any]) -> None:
        return None

    handle: Any = SimpleNamespace(
        session=session, control_service=service, turn_id="t", continuation=False, emit=emit
    )
    decision = failover.FailoverDecision(
        "switch", "limit", "claude-cli", "claude", "kimi-cli", "kimi", ""
    )
    with asks_first(by_mode=True):  # the turn belongs to a chat that asks
        moved, runner, _packet = await turn._apply_provider_failover(handle, decision)  # noqa: SLF001
    assert (runner, moved.session.permission_mode) == ("kimi-cli", "auto")
    assert bridge_stance(runner, moved.session) == "ask"
    assert not chat.in_bypass(service.store.get_session(session.session_id))


@pytest.mark.parametrize("limit", ["before the turn", "in the middle of it"])
@pytest.mark.parametrize(
    ("thread", "turn_is", "goes_on_in", "thread_after"),
    [
        ("bypassPermissions", "the person's", "full-access", "full-access"),
        ("bypassPermissions", ORDER, "approve-for-me", "full-access"),
        ("bypassPermissions", OUTSIDE, "approve-for-me", "full-access"),
        ("bypassPermissions", "read only", "plan", "full-access"),
        ("default", "read only", "plan", "approve-for-me"),
    ],
)
async def test_a_turn_moved_on_at_a_usage_limit_may_do_no_more_than_before(
    world: tuple[Any, FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str,
    thread: str, turn_is: str, goes_on_in: str, thread_after: str,
) -> None:
    """The thread keeps its own mode. An agent that cannot be held to less is passed over."""
    from dodaios.agent_chat import provider_failover as failover
    from dodaios.agent_chat import runner_cli
    from dodaios.agent_chat.runner_cli.drive import _Outcome

    service, _app = world
    before, own = limit == "before the turn", turn_is == "the person's"
    # The real choice, with every subscription there and none of them measured.
    monkeypatch.setattr(failover, "_state_path", lambda: tmp_path / "failover.json")
    failover.reset(clear_disk=True)
    monkeypatch.setattr(failover, "_ide_config", lambda: SimpleNamespace(provider_failover=True))
    offered = ["codex"] if own else ["kimi", "codex"]
    monkeypatch.setattr(failover, "effective_order", lambda: offered)
    monkeypatch.setattr(failover, "_has_connected_subscription", lambda _platform: True)
    monkeypatch.setattr(failover, "_collect_usage_for_platforms", lambda _order: {})
    if before:
        failover.mark_exhausted("claude", None)
    ran: list[tuple[str, str]] = []

    async def cli(handle: Any, _prompt: str, runner: str, *_args: Any, **_kwargs: Any) -> _Outcome:
        ran.append((runner, handle.session.permission_mode))
        hit = not before and len(ran) == 1
        said = "You have hit your usage limit" if hit else None
        return _Outcome("error" if hit else "done", said, {}, None, None)

    monkeypatch.setattr(runner_cli, "_run_cli_once", cli)
    monkeypatch.setattr(chat, "run_cli_turn", runner_cli.run_cli_turn)
    sid = _thread(service, tmp_path, permission_mode=thread)

    with asks_first("" if own or turn_is == "read only" else turn_is):
        await service.send(sid, "Work through it", read_only=turn_is == "read only")
    async with asyncio.timeout(20):
        while service.is_running(sid):  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    assert [runner for runner, _ in ran] == ["codex-cli"] if before else ["claude-cli", "codex-cli"]
    assert ran[-1][1] == goes_on_in
    assert service.store.get_session(sid).permission_mode == thread_after
