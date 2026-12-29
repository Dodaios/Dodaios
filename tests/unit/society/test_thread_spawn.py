"""A coding thread opens other coding agents (dodaios/society/thread_spawn.py).

The chat service and its store are real; a scripted runner stands in for every
coding CLI, so no binary runs and nothing is billed.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator, Callable
from contextvars import Context
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from dodaios.agent_chat import app_tools, dodaios_harness, launch_models
from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat import service as chat_service
from dodaios.agent_chat.approval_bridge import approval_ref
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli.plans import _PLANNERS
from dodaios.agent_chat.runner_cli.turn import _arm_approval_bridge
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.subagent_events import is_spawn_tool
from dodaios.agent_runtimes.acp import AcpTurn
from dodaios.agentic_ide import thread_folders
from dodaios.core import control_key, runtime_refs
from dodaios.core.bus import EventBus
from dodaios.core.mcp_names import OPEN_AGENTS_CALL
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.safety.bypass import ORDER, OUTSIDE, asks_first
from dodaios.society import coding_threads, thread_spawn
from dodaios.ui.web.mcp_server_routes import build_mcp_asgi_app
from dodaios.ui.web.surface_security import SurfaceSecurity

KEY = "jctl_fixture-key"
THREAD, CHAT = dodaios_harness.THREAD_HEADER_NAME, dodaios_harness.HEADER_NAME


def named(thread: str, key: str = KEY) -> str:
    """The name of a thread as the app signs it."""
    return control_key.turn_key(key, thread, "")


def own_key(thread: str, key: str = KEY) -> str:
    """The key of a thread to the threads surface."""
    return control_key.turn_key(key, thread, control_key.OPENS_AGENTS)


TASK = "Write unit tests for the date parser in src/dates.py and run them until they pass."


class Service(AgentChatService):
    """The real service; a turn records its prompt and then waits to be released."""

    def __init__(self) -> None:
        super().__init__(AgentChatStore(":memory:"))
        self.bridge: Any = self._bridge_for(EventBus())
        self.prompts: dict[str, str] = {}
        self.release = asyncio.Event()

    async def send(self, session_id: str, text: str, *args: Any, **kwargs: Any) -> str:
        async def runner(handle: Any, prompt: str) -> None:
            ref = approval_ref(session_id)
            _arm_approval_bridge(
                self.bridge, ref, chat_service.session_runner(handle.session), handle, None
            )
            self.prompts[session_id] = prompt
            try:
                await self.release.wait()
            finally:
                self.bridge.disarm(ref)
            await handle.emit(
                make_event("turn_finished", {"turn_id": handle.turn_id, "status": "done"})
            )

        kwargs.setdefault("control_runner", runner)
        return await super().send(session_id, text, *args, **kwargs)

    async def working_thread(
        self, folder: Path, *, ordered: str = "", permission_mode: str = "bypassPermissions",
        **session: Any,
    ) -> str:
        """A thread the person gave a task, with its turn running. ``ordered``: the mark of
        work that asks and gave it the task instead."""
        made = self.create_session(
            provider=session.pop("provider", "claude-api"), cwd=str(folder), surface="agent",
            permission_mode=permission_mode, **session,
        )
        with asks_first(ordered):
            await self.send(made.session_id, "Fix the parser and let another agent write tests")
        async with asyncio.timeout(10):
            while made.session_id not in self.prompts:  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        return made.session_id

    def yes_on_the_clis_own_card(self, caller: str, agents: list[Any]) -> None:
        """What the runner notes when the person allows Claude Code's own card for the call."""
        self.bridge.note_cli_approval(
            approval_ref(caller), OPEN_AGENTS_CALL, {"agents": agents}
        )

    def cards(self, caller: str) -> int:
        events = self.store.list_events(caller)
        return sum(event["kind"] == "approval_required" for event in events)

    def order_of(self, session_id: str) -> str:
        """The mark the running turn of a thread keeps."""
        [start] = self.store.list_events_of(session_id, ("turn_started",))
        return str(start["payload"].get("asks_first") or "")

    def opened_by(self, caller: str) -> list[Any]:
        return [
            row for row in self.store.list_sessions(surface="agent")
            if row.started_by == f"thread:{caller}"
        ]


@pytest.fixture
async def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Service]:
    async def installed() -> dict[str, bool]:
        names = (
            "claude", "codex", "antigravity", "kimi", "opencode", "devin", "deepseek-harness"
        )
        return dict.fromkeys(names, True)

    monkeypatch.setattr(launch_models, "live_catalog", AsyncMock(return_value={}))
    monkeypatch.setattr(launch_models, "check_launch_login", lambda row: None)
    monkeypatch.setattr(chat_service, "_claude_cli_installed", lambda: True)
    monkeypatch.setattr(coding_threads, "_installed_clis", installed)
    monkeypatch.setattr(coding_threads, "_ensure_project", lambda folder: None)
    monkeypatch.setattr(
        thread_folders, "allowed_thread_folder",
        lambda folder: None if Path(folder).name == "private" else Path(folder),
    )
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


CLAUDE, CODEX = ".claude/settings.json", ".codex/config.toml"
KIMI = ".kimi-code/config.toml"
DEVIN = "AppData/Roaming/devin/config.json" if os.name == "nt" else ".config/devin/config.json"


def claude_mode(mode: str) -> str:
    return json.dumps({"permissions": {"defaultMode": mode}})


#: The agent, its settings file, what stands there, and the mode of the thread that opens.
#: ``""``: that coding agent has to ask, a thread of it cannot, and none opens.
OWN_MODES = [
    ("claude", CLAUDE, None, "auto"),
    ("claude", CLAUDE, claude_mode("bypassPermissions"), "bypassPermissions"),
    ("claude", CLAUDE, claude_mode("acceptEdits"), "acceptEdits"),
    ("claude", CLAUDE, claude_mode("dontAsk"), "dontAsk"),
    ("claude", CLAUDE, "{ broken", "default"),
    ("codex", CODEX, None, "auto"),
    ("codex", CODEX, 'approval_policy = "never"\nsandbox_mode = "danger-full-access"',
     "full-access"),
    ("codex", CODEX, 'approval_policy = "untrusted"\nsandbox_mode = "workspace-write"',
     "sandbox-read-only"),
    ("codex", CODEX, "{ broken", "sandbox-read-only"),
    ("kimi", KIMI, None, "auto"),
    ("kimi", KIMI, 'default_permission_mode = "manual"', ""),
    ("kimi", KIMI, "{ broken", ""),
    ("devin", DEVIN, '{"permission_mode": "normal"}', ""),
    ("devin", DEVIN, '{"permission_mode": "dangerous"}', "bypass"),
]


@pytest.mark.parametrize("ordered", ["", ORDER])
@pytest.mark.parametrize(("agent", "name", "text", "mode"), OWN_MODES)
async def test_an_opened_agent_runs_in_the_persons_own_default_mode_of_it(
    service: Service, tmp_path: Path, own_settings: Callable[[str, str], Path],
    agent: str, name: str, text: str | None, mode: str, ordered: str,
) -> None:
    """Neither the thread that opens it nor what that thread names changes it."""
    if text is not None:
        own_settings(name, text)
    caller = await service.working_thread(project(tmp_path), ordered=ordered)
    entry = {"agent": agent, "prompt": TASK}
    service.yes_on_the_clis_own_card(caller, [entry])
    call = thread_spawn.open_threads(service, caller, [entry])
    if not mode:
        # A sentence the calling agent can pass on as it is: who, why and what instead.
        with pytest.raises(ValueError, match="not opened as a thread.*cannot ask in a chat") as no:
            await call
        assert str(no.value).startswith({"kimi": "Kimi Code", "devin": "Devin"}[agent])
        assert "Or pick another coding agent." in str(no.value)
        assert not service.opened_by(caller)
        return
    [row] = (await call)["threads"]
    [thread] = service.opened_by(caller)
    assert (thread.permission_mode, thread.own_mode) == (mode, mode)
    assert (row["access"], row["access_note"]) == (
        coding_threads.access_label(thread), coding_threads.access_note(thread)
    )
    assert row["access_note"]


@pytest.mark.parametrize(
    ("agent", "name", "text", "mode"),
    [
        ("claude", CLAUDE, claude_mode("bypassPermissions"), "default"),
        ("claude", CLAUDE, claude_mode("plan"), "plan"),
        ("codex", CODEX, 'approval_policy = "never"\nsandbox_mode = "danger-full-access"',
         "approve-for-me"),
        # Nothing set, and a thread of it runs without asking.
        ("kimi", KIMI, None, ""),
    ],
)
async def test_what_work_from_outside_opens_asks_and_keeps_that_mark(
    service: Service, tmp_path: Path, own_settings: Callable[[str, str], Path],
    agent: str, name: str, text: str | None, mode: str,
) -> None:
    if text is not None:
        own_settings(name, text)
    caller = await service.working_thread(project(tmp_path), ordered=OUTSIDE)
    call = [{"agent": agent, "prompt": TASK}]
    with asks_first(OUTSIDE):  # as the tool server knows of the turn (THREAD_REF)
        if not mode:
            with pytest.raises(ValueError, match="Kimi Code was not opened.*cannot ask"):
                await thread_spawn.open_threads(service, caller, call)
            assert not service.opened_by(caller)
            return
        await thread_spawn.open_threads(service, caller, call)
    [thread] = service.opened_by(caller)
    assert thread.permission_mode == mode
    assert service.order_of(thread.session_id) == OUTSIDE
    assert service.cards(caller) == 0


async def test_an_opened_thread_counts_as_one_an_agent_opened(
    service: Service, tmp_path: Path, own_settings: Callable[[str, str], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its follow-ups run in its own mode, a usage limit gives it no more than the person set
    for the next coding agent, and its programs are known as an agent's. Its row names the
    thread that opened it, which is what leaves the mark of Dodaios away."""
    from types import SimpleNamespace

    from dodaios.cli_ctl.client import ASSISTANT_CALLER_ENV, ASSISTANT_IN_BYPASS

    own_settings(CLAUDE, claude_mode("bypassPermissions"))
    own_settings(CODEX, 'sandbox_mode = "read-only"\napproval_policy = "never"')
    caller = await service.working_thread(project(tmp_path))
    await thread_spawn.open_threads(service, caller, [{"prompt": TASK}])
    [thread] = service.opened_by(caller)
    assert thread.started_by == f"thread:{caller}"
    with asks_first(ORDER):
        assert chat_service.runs_as_it_stands(thread)
        assert service.taken_mid_turn(thread.session_id) == ""
    with asks_first(OUTSIDE):
        assert not chat_service.runs_as_it_stands(thread)
        assert service.taken_mid_turn(thread.session_id) is None
    moved = chat_service.failover_access(thread, "codex-cli")
    assert moved["permission_mode"] == "sandbox-read-only"
    env: dict[str, str] = {}
    dodaios_harness.name_chat(env, SimpleNamespace(
        session=thread, control_service=service, started_by=thread.started_by, by_agent=True,
    ))
    assert env[ASSISTANT_CALLER_ENV] == ASSISTANT_IN_BYPASS


async def test_a_planning_caller_opens_planning_agents(service: Service, tmp_path: Path) -> None:
    caller = await service.working_thread(project(tmp_path), permission_mode="plan")
    await thread_spawn.open_threads(service, caller, [{"agent": "gemini", "prompt": TASK}])
    [thread] = service.opened_by(caller)
    # An approved plan goes on in that coding agent's own mode.
    assert (thread.permission_mode, thread.build_mode) == ("plan", "accept-edits")
    with pytest.raises(ValueError, match="You are in Plan and DeepSeek Harness has no plan mode"):
        await thread_spawn.open_threads(
            service, caller, [{"agent": "deepseek-harness", "prompt": TASK}]
        )


@pytest.mark.parametrize("answer", ["allow", "deny"])
@pytest.mark.parametrize("beyond", ["access", "folder", "settings"])
async def test_the_person_is_asked_when_an_agent_goes_beyond_its_caller(
    service: Service, tmp_path: Path, answer: str, beyond: str,
    own_settings: Callable[[str, str], Path],
) -> None:
    # Codex in its sandbox; Kimi runs everything without asking.
    caller = await service.working_thread(
        project(tmp_path), provider="openai-codex", permission_mode="auto"
    )
    entry = {"agent": "kimi", "prompt": TASK}
    if beyond == "folder":
        entry = {"agent": "codex", "prompt": TASK, "folder": str(project(tmp_path, "private"))}
    if beyond == "settings":  # connected or not: the settings of the coding agents lie below it
        home = own_settings(CODEX, "").parents[1]
        entry = {"agent": "codex", "prompt": TASK, "folder": str(home)}
    call = asyncio.create_task(thread_spawn.open_threads(service, caller, [entry]))
    card = await approval_card(service, caller)
    assert not service.opened_by(caller)
    # Why the app asks, and that no "Always allow" covers it, is said for that folder alone.
    assert (card.get("because"), card["rule"] is None) == (
        ({"code": "safety_records"}, True) if beyond == "settings" else (None, False)
    )
    said = "Not there, please." if beyond == "folder" and answer == "deny" else ""
    service.resolve_approval(caller, card["approval_id"], answer, feedback=said)
    if answer == "deny":
        with pytest.raises(ValueError, match=f"{said or 'declined this.'} Nothing was opened."):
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
        service.yes_on_the_clis_own_card(caller, call)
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


async def test_a_yes_counts_for_the_access_the_card_named(
    service: Service, tmp_path: Path, own_settings: Callable[[str, str], Path]
) -> None:
    """The settings of the coding agent change while the card is open."""
    own_settings(CODEX, "")
    caller = await service.working_thread(
        project(tmp_path), provider="openai-codex", permission_mode="auto"
    )
    entry = {"agent": "codex", "prompt": TASK, "folder": str(project(tmp_path, "private"))}
    call = asyncio.create_task(thread_spawn.open_threads(service, caller, [entry]))
    card = await approval_card(service, caller)
    assert "[Auto]" in card["summary"]
    own_settings(CODEX, 'approval_policy = "never"\nsandbox_mode = "danger-full-access"')
    service.resolve_approval(caller, card["approval_id"], "allow")
    with pytest.raises(ValueError, match="has just changed. Nothing was opened"):
        await call
    assert not service.opened_by(caller)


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


@pytest.mark.parametrize("before", [0, 90])
async def test_no_card_and_no_tool_row_shows_a_key_from_the_task(
    service: Service, tmp_path: Path, before: int
) -> None:
    """Nor the part of one that is left where a long task is cut."""
    from dodaios.agent_chat.runner_cli.base import _cli_tool_summary

    key = "sk-ant-" + "api03-" + "Zk4" * 30
    entry = {"agent": "kimi", "prompt": f"{'x' * before} use {key} for the tests"}
    assert "Zk4Zk4" not in _cli_tool_summary(OPEN_AGENTS_CALL, {"agents": [entry]})
    caller = await service.working_thread(
        project(tmp_path), provider="openai-codex", permission_mode="auto"
    )
    call = asyncio.create_task(thread_spawn.open_threads(service, caller, [entry]))
    card = await approval_card(service, caller)
    assert "Kimi Code [Full access]" in card["summary"]
    assert "Zk4Zk4" not in json.dumps(card)
    service.resolve_approval(caller, card["approval_id"], "deny")
    with pytest.raises(ValueError, match="declined"):
        await call


@pytest.mark.parametrize("runner", ["claude-api", "openai-codex"])
async def test_always_allow_on_the_card_holds_for_that_thread(
    service: Service, tmp_path: Path, runner: str
) -> None:
    mode = "auto"
    caller = await service.working_thread(
        project(tmp_path), provider=runner, permission_mode=mode
    )
    call = asyncio.create_task(
        thread_spawn.open_threads(service, caller, [{"agent": "kimi", "prompt": TASK}])
    )
    card = await approval_card(service, caller)
    service.resolve_approval(caller, card["approval_id"], "allow_always")
    await call
    await thread_spawn.open_threads(service, caller, [{"agent": "kimi", "prompt": f"{TASK} Now."}])
    assert (len(service.opened_by(caller)), service.cards(caller)) == (2, 1)


async def test_a_yes_on_the_clis_own_card_counts_once_and_for_that_call_alone(
    service: Service, tmp_path: Path
) -> None:
    caller = await service.working_thread(project(tmp_path), permission_mode="default")
    first, second = ([{"agent": "kimi", "prompt": f"{TASK} {n}"}] for n in ("One.", "Two."))
    service.yes_on_the_clis_own_card(caller, first)
    await thread_spawn.open_threads(service, caller, first)
    assert service.cards(caller) == 0
    call = asyncio.create_task(thread_spawn.open_threads(service, caller, second))
    card = await approval_card(service, caller)
    service.resolve_approval(caller, card["approval_id"], "deny")
    with pytest.raises(ValueError, match="declined"):
        await call
    assert len(service.opened_by(caller)) == 1


@pytest.mark.parametrize(
    ("caller_in", "ordered", "picked", "asks"),
    [
        ("bypassPermissions", "", "", False),
        # Work that asks ordered the turn, or a change of coding agent gave the thread more
        # than the person picked for it: then its Bypass answers for nothing.
        ("bypassPermissions", ORDER, "", True),
        ("bypassPermissions", OUTSIDE, "", True),
        ("bypassPermissions", "", "claude-cli default ", True),
        ("auto", "", "", True),
    ],
)
async def test_in_bypass_nothing_asks_and_only_the_persons_bypass_counts(
    service: Service, tmp_path: Path, own_settings: Callable[[str, str], Path],
    caller_in: str, ordered: str, picked: str, asks: bool,
) -> None:
    """The folder is not connected and holds the settings of the coding agents."""
    home = own_settings(CODEX, "").parents[1]
    private = home / "private"
    private.mkdir()
    caller = await service.working_thread(
        project(tmp_path), permission_mode=caller_in, ordered=ordered
    )
    if picked:
        service.store.update_session(caller, permission_picked=picked)
    agents = [
        {"agent": "codex", "prompt": TASK, "folder": str(folder)} for folder in (home, private)
    ]
    with asks_first(ordered):
        call = asyncio.create_task(thread_spawn.open_threads(service, caller, agents))
    if asks:
        card = await approval_card(service, caller)
        assert (len(card["input"]["agents"]), service.opened_by(caller)) == (2, [])
        service.resolve_approval(caller, card["approval_id"], "allow")
    await call
    assert (len(service.opened_by(caller)), service.cards(caller)) == (2, int(asks))


def test_the_call_is_not_drawn_as_a_sub_agent() -> None:
    assert not is_spawn_tool(f"mcp__dodaios-threads__{thread_spawn.TOOL_NAME}")


# ----------------------------------------------------------------- transport


@pytest.fixture
def app_is_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(control_key, "get_control_key", lambda: KEY)
    monkeypatch.setattr(control_key, "verify_control_key", lambda key: key == KEY)
    monkeypatch.setattr(runtime_refs, "get_api_base_url", lambda: "http://127.0.0.1:47821")


def _plan(runner: str, folder: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    """Everything a planned CLI is told: its command line, and its environment and ACP setup."""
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
    return " ".join(plan.argv), json.dumps(plan.env) + acp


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
    before = "".join(_plan(runner, tmp_path, monkeypatch))
    assert surface not in before
    with dodaios_harness.use_coding_thread("thread42"):
        argv, aside = _plan(runner, tmp_path, monkeypatch)
    assert surface in argv + aside
    # A CLI that gets none of the person's tools gets no key to them for this either, but one of
    # its own; no key stands on a command line, where every program can read it.
    assert (argv + aside).count(KEY) == before.count(KEY)
    assert KEY not in argv and own_key("thread42") not in argv
    assert (named("thread42") in argv) is not (own_key("thread42") in aside)
    assert not list(tmp_path.iterdir()), "nothing is written into the person's project"


def test_a_planning_opencode_thread_keeps_the_tool(app_is_up: None) -> None:
    """An agent it opens plans as well; every other server's tools are closed there."""
    with dodaios_harness.use_coding_thread("thread42"):
        env = dodaios_harness.apply_opencode_thread_env({})
    env = dodaios_harness.apply_opencode_read_only_env(env)
    agent = json.loads(env["OPENCODE_CONFIG_CONTENT"])["agent"]
    rules = agent[dodaios_harness.OPENCODE_READ_ONLY_AGENT]["permission"]
    assert rules["*_*"] == "deny"
    assert list(rules)[-1] == "dodaios-threads_*" and rules["dodaios-threads_*"] == "allow"


@pytest.mark.parametrize("runner", sorted(dodaios_harness.THREAD_TOOL_RUNNERS - {"glm-cli"}))
def test_opening_agents_and_changing_the_app_stand_side_by_side(
    runner: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_is_up: None
) -> None:
    bound = app_tools.bind("thread42")
    try:
        with dodaios_harness.use_coding_thread("thread42"):
            told = "".join(_plan(runner, tmp_path, monkeypatch))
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
    assert f"authorization: bearer {own_key('thread42')}".lower() in asked[0].lower()
    assert KEY not in json.dumps([entry.headers, entry.env])


def test_the_record_of_a_hosted_turn_holds_no_control_key(app_is_up: None) -> None:
    with dodaios_harness.use_coding_thread("thread42"):
        servers = dodaios_harness.acp_thread_servers()
    meta = AcpTurn("t", "/w", "hi", mcp_servers=servers).to_hosted_meta()
    assert KEY not in json.dumps(meta)
    assert AcpTurn.from_hosted_meta("t", meta).mcp_servers == servers


class App:
    """The app's own boundary and tool route in front of the service, called by programs that
    share nothing with it."""

    def __init__(self, service: Service) -> None:
        self.api = FastAPI()
        self.api.mount("/api/control/mcp", build_mcp_asgi_app())
        self.api.add_middleware(SurfaceSecurity)
        self.api.state.agent_chat = service

    async def post(
        self, method: str, headers: dict[str, str], params: dict[str, Any] | None = None,
        *, surface: str = "threads",
    ) -> httpx.Response:
        async def send() -> httpx.Response:
            transport = httpx.ASGITransport(app=self.api)
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as cli:
                return await cli.post(
                    f"/api/control/mcp/{surface}",
                    headers={"accept": "application/json, text/event-stream", **headers},
                    json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                )

        return await asyncio.create_task(send(), context=Context())

    async def open(self, headers: dict[str, str], agents: list[Any]) -> tuple[bool, str]:
        """Whether the call was refused, and what the calling agent reads."""
        params = {"name": thread_spawn.TOOL_NAME, "arguments": {"agents": agents}}
        answer = await self.post("tools/call", headers, params)
        assert answer.status_code == 200, answer.text
        result = answer.json()["result"]
        return result["isError"], str(result["content"][0]["text"])


@pytest.fixture
def app(service: Service, monkeypatch: pytest.MonkeyPatch, app_is_up: None) -> App:
    made = App(service)
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: made.api)
    return made


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}




ONE = [{"agent": "Gemini", "prompt": TASK}]


async def test_a_coding_thread_with_a_running_turn_opens_an_agent_over_the_route(
    service: Service, tmp_path: Path, app: App
) -> None:
    """With its signed name beside the control key, or with its own key alone. Also one that the
    assistant opened, whose programs the app knows as the assistant's."""
    for n, credentials in enumerate((
        lambda thread: {**bearer(KEY), THREAD: named(thread)},
        lambda thread: bearer(own_key(thread)),
        lambda thread: {**bearer(own_key(thread)), CHAT: "society:jarvis"},
    )):
        caller = await service.working_thread(project(tmp_path, f"site{n}"))
        if n == 2:
            service.store.set_thread_owner(
                caller, owner_session="society:jarvis", owner_agent="jarvis"
            )
        listed = await app.post("tools/list", credentials(caller))
        [tool] = listed.json()["result"]["tools"]
        assert tool["name"] == thread_spawn.TOOL_NAME
        assert "Antigravity" in tool["description"]
        refused, said = await app.open(credentials(caller), ONE)
        assert not refused, said
        assert (await app.open(credentials(caller), []))[0]
        assert [row.provider for row in service.opened_by(caller)] == ["antigravity"]


async def test_another_caller_opens_nothing(service: Service, tmp_path: Path, app: App) -> None:
    """A program below the shell of an agent holds the app's key perhaps, but no thread's name."""
    busy = await service.working_thread(project(tmp_path))
    idle = service.create_session(provider="claude-api", cwd=str(tmp_path), surface="agent")
    chat = service.create_session(provider="claude-api", surface="jarvis")
    team = await service.working_thread(project(tmp_path, "team"))
    service.store.set_thread_owner(team, owner_session="society:maker", owner_agent="maker")
    before = len(service.store.list_sessions(surface="agent"))
    for headers in (
        bearer(KEY),
        {**bearer(KEY), THREAD: busy},
        {**bearer(KEY), CHAT: busy},
        {**bearer(KEY), THREAD: named(busy, "another key")},
        {**bearer(KEY), THREAD: named(idle.session_id)},
        {**bearer(KEY), THREAD: named(chat.session_id)},
        {**bearer(KEY), THREAD: named("made-up")},
        # A team agent opens its coding agents itself: not from a thread of its own, and no
        # program of it from somebody else's.
        {**bearer(KEY), THREAD: named(team)},
        {**bearer(KEY), THREAD: named(busy), CHAT: "society:maker"},
        {**bearer(own_key(busy)), CHAT: team},
        bearer(own_key(team)),
        bearer(own_key(idle.session_id)),
    ):
        refused, said = await app.open(headers, ONE)
        assert refused and "Only a coding thread with a running turn" in said, headers
    assert len(service.store.list_sessions(surface="agent")) == before
    # A thread's key opens this surface alone, and its name, which others can read, none.
    for token, surface in (
        ("wrong", "threads"), (own_key(busy, "another key"), "threads"),
        (named(busy), "threads"), (control_key.turn_key(KEY, busy, "turn"), "threads"),
        (own_key(busy), ""), (own_key(busy), "agents"), (named(busy), ""),
    ):
        answer = await app.post("tools/list", bearer(token), surface=surface)
        assert answer.status_code == 401, (token, surface)


@pytest.mark.parametrize(
    ("ordered", "mode", "asks"),
    [
        ("", "bypassPermissions", False),
        (ORDER, "bypassPermissions", True),
        (OUTSIDE, "default", False),
    ],
)
async def test_what_a_thread_opens_over_the_route_keeps_the_mark_of_its_order(
    service: Service, tmp_path: Path, app: App, own_settings: Callable[[str, str], Path],
    ordered: str, mode: str, asks: bool,
) -> None:
    """The route knows how the calling turn asks from the app's own record of it."""
    own_settings(CLAUDE, claude_mode("bypassPermissions"))
    caller = await service.working_thread(project(tmp_path), ordered=ordered)
    call = asyncio.create_task(app.open(bearer(own_key(caller)), [{"prompt": TASK}]))
    if asks:  # Bypass is more than a turn may do that a chat that asks ordered
        card = await approval_card(service, caller)
        service.resolve_approval(caller, card["approval_id"], "allow")
    refused, said = await call
    assert not refused, said
    [thread] = service.opened_by(caller)
    assert thread.permission_mode == mode
    assert service.order_of(thread.session_id) == (OUTSIDE if ordered == OUTSIDE else "")
    assert service.cards(caller) == int(asks)


async def test_the_agent_hears_why_none_was_opened(
    service: Service, tmp_path: Path, app: App, own_settings: Callable[[str, str], Path]
) -> None:
    own_settings(KIMI, 'default_permission_mode = "manual"')
    caller = await service.working_thread(project(tmp_path))
    refused, said = await app.open(bearer(own_key(caller)), [{"agent": "kimi", "prompt": TASK}])
    assert refused and said.startswith("Kimi Code was not opened as a thread.")
    assert "\n" not in said and "Traceback" not in said


async def test_the_call_goes_through_the_turn_host_and_the_stdio_bridge(
    service: Service, tmp_path: Path, app: App
) -> None:
    """As for an agent whose protocol takes no HTTP server: the bridge as its own process, the
    turn host's proxy, and the app on a real socket."""
    import uvicorn

    from dodaios.agent_chat.turn_host_mcp_proxy import TurnHostMcpProxy

    caller = await service.working_thread(project(tmp_path))
    server = uvicorn.Server(uvicorn.Config(app.api, port=0, log_level="error"))
    serving = asyncio.create_task(server.serve())
    proxy = TurnHostMcpProxy()
    process = None
    try:
        async with asyncio.timeout(60):
            while not server.started:  # noqa: ASYNC110
                await asyncio.sleep(0.02)
            port = server.servers[0].sockets[0].getsockname()[1]
            assert proxy.set_upstream(f"http://127.0.0.1:{port}")
            base = f"http://127.0.0.1:{await proxy.start()}"
            with (
                dodaios_harness.use_mcp_base(base), dodaios_harness.use_coding_thread(caller)
            ):
                [entry] = dodaios_harness.acp_thread_servers()
            process = await asyncio.create_subprocess_exec(
                entry.command, *entry.args, env={**os.environ, **entry.env},
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
            assert process.stdin is not None and process.stdout is not None
            hello = {"protocolVersion": "2025-06-18", "capabilities": {},
                     "clientInfo": {"name": "agent", "version": "1"}}
            params = {"name": thread_spawn.TOOL_NAME, "arguments": {"agents": ONE}}
            for frame in (
                {"id": 1, "method": "initialize", "params": hello},
                {"method": "notifications/initialized"},
                {"id": 2, "method": "tools/list", "params": {}},
                {"id": 3, "method": "tools/call", "params": params},
            ):
                process.stdin.write((json.dumps({"jsonrpc": "2.0", **frame}) + "\n").encode())
            answers = {}
            while 3 not in answers:
                answer = json.loads(await process.stdout.readline())
                answers[answer.get("id")] = answer.get("result")
        assert [tool["name"] for tool in answers[2]["tools"]] == [thread_spawn.TOOL_NAME]
        assert '"started"' in answers[3]["content"][0]["text"]
        assert [row.provider for row in service.opened_by(caller)] == ["antigravity"]
    finally:
        if process is not None:
            process.kill()
            await process.wait()
        await proxy.close()
        server.should_exit = True
        await serving


def test_the_turn_host_proxy_lets_the_surface_through() -> None:
    from dodaios.agent_chat.turn_host_mcp_proxy import _allowed_mcp_path

    assert _allowed_mcp_path(dodaios_harness._THREADS_PATH)
