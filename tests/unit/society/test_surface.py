"""The society surface: per-session hands, the grant filter and the briefing."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.agent_chat.approval_bridge import ChatApprovalBridge, ChatGrant, approval_ref
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.protocols import ToolResult
from dodaios.core.response_style import (
    CREDENTIAL_GUIDANCE,
    KEEP_GOING_ON_TOOL_FAILURE,
    TASK_EXECUTION_GUIDANCE,
)
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.bypass import asks_first
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor
from dodaios.society import runtime as runtime_mod
from dodaios.society.agent_tools import (
    MEMORY_RECALL_TOOL_NAME,
    MESSAGE_TOOL_NAME,
    PROPOSE_TOOL_NAME,
    SHELL_TOOL_NAME,
    WIKI_NOTE_TOOL_NAME,
)
from dodaios.society.ask_tool import ASK_USER_TOOL_NAME
from dodaios.society.learning import RUN_SKILL_TOOL_NAME
from dodaios.society.runtime import SocietyRuntime
from dodaios.society.shell import ShellResult
from dodaios.society.surface import (
    agent_id_of,
    browser_tool_for_session,
    build_briefing,
    capability_epoch,
    coding_tool_for_session,
    society_system_extra,
    society_tool_filter,
    society_tools,
)

FOLDER = ["Read", "Write", "Edit", "Ls", "Glob", "Grep", RUN_SKILL_TOOL_NAME]


def _tool(name: str, desc: str = "x.") -> SimpleNamespace:
    return SimpleNamespace(name=name, description=desc, risk_tier="monitor", schema={})


TOOLS = {
    "gmail": _tool("gmail", "Read and send mail."),
    "search-web": _tool("search-web", "Search the web."),
    "whoami": _tool("whoami", "Who the user is."),
    "memory-forget": _tool("memory-forget", "Forget a memory."),
    "spawn-worker": _tool("spawn-worker", "Spawn."),
    "cli_gh": _tool("cli_gh", "GitHub."),
}


@pytest.fixture
async def rt(tmp_path: Path):
    runtime = SocietyRuntime(tmp_path, seed_starter_team=False, brain_tools=lambda: TOOLS)
    await runtime.ensure_started()
    try:
        yield runtime
    finally:
        await runtime.close()


def _live_chat(rt: SocietyRuntime, session: SimpleNamespace):
    session.surface = "society"

    class Store:
        live = session

        def get_session(self, session_id: str):
            return self.live if self.live.session_id == session_id else None

        def permission_override(self, _session_id: str) -> str:
            return ""

    store = Store()
    rt._get_chat = lambda: SimpleNamespace(store=store)  # noqa: SLF001 — live store seam
    return store


async def test_the_briefing_says_where_an_ask_first_command_runs(rt):
    """Other CLIs keep a shell of their own, and a coding thread runs one: no rule is read there."""
    rules = {"require_approval": ["cli:gh:merge"], "always_allow": []}
    asks, _ = await rt.roster.create(name="Reviewer", approval_rules=rules)
    free, _ = await rt.roster.create(name="Writer")
    said = build_briefing(asks, [], [asks, free])
    assert "asked before: cli:gh:merge" in said and "coding thread would not" in said
    assert "asked before" not in build_briefing(free, [], [asks, free])
    # Bypass asks nothing, so the briefing of such a chat does not hold the agent back.
    for mode, told in (("bypass", False), ("ask", True)):
        chat = SimpleNamespace(session_id="society:reviewer", permission_mode=mode)
        assert ("asked before" in await society_system_extra(None, None, chat)) is told


async def test_task_execution_contract_survives_long_memory_and_compact_transport(rt):
    from dodaios.agent_chat.dodaios_harness import SOCIETY_PREAMBLE, compact_identity

    agent, _ = await rt.roster.create(name="Task owner", description="Complete assigned work.")
    briefing = build_briefing(
        agent, [], [], memory="## Your memory\n" + "Historical fact.\n" * 4000
    )
    compact = compact_identity(briefing + "\n\n" + SOCIETY_PREAMBLE)
    assert TASK_EXECUTION_GUIDANCE in compact
    assert KEEP_GOING_ON_TOOL_FAILURE in compact
    assert CREDENTIAL_GUIDANCE in compact
    assert len(compact) <= 16000


def test_agent_id_of():
    assert agent_id_of("society:scout") == "scout"
    assert agent_id_of("society:") is None
    assert agent_id_of("abc123") is None


def test_without_runtime_everything_is_empty():
    runtime_mod.set_current_runtime(None)  # another test's runtime may still be registered
    assert runtime_mod.current_runtime() is None
    session = SimpleNamespace(session_id="society:scout")
    assert society_tools(None, None, session) == {}
    # Not ``None``, which reads as "no filter": the app closing would hand out every tool.
    assert society_tool_filter(session)(TOOLS) == {}  # type: ignore[misc]
    assert society_tool_filter(SimpleNamespace(session_id="abc123")) is None


async def test_scoped_hands_require_a_live_chat_record(rt: SocietyRuntime):
    await rt.roster.create(name="Mailer", approval_mode="bypass")
    for session_id in ("society:mailer", "jarvis-chat"):
        assert await coding_tool_for_session(session_id) is None
        assert await browser_tool_for_session(session_id) is None

    rt._get_chat = lambda: SimpleNamespace(  # noqa: SLF001 — missing-record seam
        store=SimpleNamespace(get_session=lambda _session_id: None)
    )
    for session_id in ("society:mailer", "jarvis-chat"):
        assert await coding_tool_for_session(session_id) is None
        assert await browser_tool_for_session(session_id) is None


async def test_granted_hand_fails_closed_without_chat_provenance(rt: SocietyRuntime):
    await rt.roster.create(name="Mailer", approval_mode="bypass")
    session = SimpleNamespace(session_id="society:mailer", surface="society")
    await society_system_extra(None, None, session)
    calls: list[dict] = []

    async def execute(args: dict, _ctx: object) -> ToolResult:
        calls.append(args)
        return ToolResult(True, "ok", None)

    tool = _tool("gmail")
    tool.execute = execute
    filt = society_tool_filter(session)
    assert filt is not None
    gated = filt({"gmail": tool})["gmail"]
    result = await gated.execute({"action": "list"}, SimpleNamespace(approved_by="auto"))
    assert not result.success and result.output["reason"] == "blocked_by_policy"
    assert calls == []


async def test_tools_and_filter_follow_the_roster_row(rt: SocietyRuntime, tmp_path: Path):
    await rt.roster.create(
        name="Mailbox",
        title="Gmail agent",
        description="Handle my mail.",
        focus=["plugin:gmail"],
        denies=["cli:gh"],
    )
    cfg = SimpleNamespace(wiki=SimpleNamespace(vault_root=str(tmp_path / "vault")))
    session = SimpleNamespace(session_id="society:mailbox")
    own = society_tools(cfg, None, session)
    assert set(own) == {
        "coding-session",
        MESSAGE_TOOL_NAME,
        WIKI_NOTE_TOOL_NAME,
        SHELL_TOOL_NAME,
        MEMORY_RECALL_TOOL_NAME,
        PROPOSE_TOOL_NAME,
        "society_conversation_recall",
        "society_routines",
        "society_invoke_routine",
        "society_ask_user",
        "society_request_credential",
        "society_request_login",
        "society_request_connect",
        "society_share_template",
        "society_handback_event",
        *FOLDER,
    }
    assert "RunCommand" not in own

    # The briefing fills the cache the sync filter reads.
    extra = await society_system_extra(cfg, None, session)
    assert "## You are Mailbox — Gmail agent" in extra
    merged = {**TOOLS, **own}
    filt = society_tool_filter(session)
    assert filt is not None
    picked = list(filt(merged))
    own_names = {
        MESSAGE_TOOL_NAME,
        WIKI_NOTE_TOOL_NAME,
        SHELL_TOOL_NAME,
        MEMORY_RECALL_TOOL_NAME,
        PROPOSE_TOOL_NAME,
        "society_conversation_recall",
        "society_routines",
        "society_invoke_routine",
        "society_ask_user",
        "society_request_credential",
        "society_request_login",
        "society_request_connect",
        "society_share_template",
        "society_handback_event",
        *FOLDER,
    }
    assert set(picked[: len(own_names)]) == own_names
    assert picked[len(own_names)] == "gmail"  # focus first
    assert "spawn-worker" not in picked and "cli_gh" not in picked
    assert "memory-forget" not in picked  # agents never erase the user's memory
    assert "whoami" in picked
    assert own[WIKI_NOTE_TOOL_NAME].schema["properties"]["kind"]["enum"] == ["note", "memory"]
    assert "shared to propose" not in extra


async def test_allowlist_mode_keeps_only_grants(rt: SocietyRuntime, tmp_path: Path):
    await rt.roster.create(
        name="Narrow", grant_mode="allowlist", grants=["core:search-web"], focus=[]
    )
    cfg = SimpleNamespace(wiki=SimpleNamespace(vault_root=str(tmp_path / "vault")))
    session = SimpleNamespace(session_id="society:narrow")
    await society_system_extra(cfg, None, session)
    filt = society_tool_filter(session)
    assert filt is not None
    picked = list(filt({**TOOLS, **society_tools(cfg, None, session)}))
    assert picked[-1] == "search-web"
    assert {MESSAGE_TOOL_NAME, WIKI_NOTE_TOOL_NAME, SHELL_TOOL_NAME, *FOLDER} <= set(picked)
    assert "gmail" not in picked and "cli_gh" not in picked


async def test_unknown_agent_gets_no_briefing(rt: SocietyRuntime):
    session = SimpleNamespace(session_id="society:ghost")
    assert await society_system_extra(None, None, session) == ""


async def test_briefing_is_deterministic_and_complete(rt: SocietyRuntime):
    await rt.roster.create(name="Scout", title="Research scout", tier="orchestrator")
    mailbox, _ = await rt.roster.create(
        name="Mailbox",
        title="Gmail agent",
        description="Read and answer mail; external mail only after approval.",
        focus=["plugin:gmail"],
    )
    catalog = rt.catalog()
    roster = await rt.roster.list()
    a = build_briefing(mailbox, catalog, roster)
    b = build_briefing(mailbox, catalog, roster)
    assert a == b
    assert "## Standing instructions" in a and "external mail only after approval" in a
    assert "Reach for these first:\n- gmail (plugin:gmail): Read and send mail." in a
    assert "Also available" in a
    assert all(
        name in a
        for name in ("browser", "coding-session", "search-web", "whoami")
    )
    assert "spawn-worker" not in a
    assert f"Capability epoch: {capability_epoch(catalog)}" in a
    assert "## Working contract" in a and KEEP_GOING_ON_TOOL_FAILURE in a
    assert a.index("## Working contract") < a.index("## Standing instructions")
    assert "## The Dodaios ecosystem" in a and "society_message_agent" in a
    # No wake phrase here, so the lead reads under the neutral assistant name.
    assert "## Teammates\n- Assistant — Lead (lead)\n- Scout — Research scout (orchestrator)" in a
    assert "Mailbox" not in a.split("## Teammates")[1]
    assert "You do not assign work" in a


async def test_briefing_offers_unconnected_plugins_as_a_connect_card(rt: SocietyRuntime):
    """A plugin without a connection is named with the tool that offers it, so
    the agent shows a Connect card instead of answering that it cannot do it."""
    agent, _ = await rt.roster.create(name="Mailbox", title="Mail agent")
    catalog = rt.catalog()
    roster = await rt.roster.list()
    plain = build_briefing(agent, catalog, roster)
    assert "Not connected" not in plain
    offered = build_briefing(agent, catalog, roster, unconnected=["notion", "gmail", ""])
    assert "Not connected: gmail, notion. " in offered
    assert "society_request_connect(kind='plugin', id=...)" in offered
    assert offered.index("Not connected") < offered.index("Capability epoch")
    # A denied plugin is not offered: connecting it would still not reach the agent.
    agent.denies = ["plugin:notion"]
    denied = build_briefing(agent, catalog, roster, unconnected=["notion", "gmail"])
    assert "Not connected: gmail. " in denied


async def test_unconnected_plugins_come_from_the_connection_state(rt: SocietyRuntime):
    assert rt.unconnected_plugins() == []
    rt._plugin_state = lambda: (["gmail", "notion", "vercel"], {"gmail"})  # noqa: SLF001 — test seam
    rt._usable_cache = None  # noqa: SLF001 — test seam
    assert rt.unconnected_plugins() == ["notion", "vercel"]


async def test_the_leads_chat_gets_the_connect_card_with_what_it_can_offer(rt: SocietyRuntime):
    """The lead has no society briefing: the tool itself names the plugins."""
    from dodaios.society.connect_tool import (
        CONNECT_TOOL_NAME,
        RequestConnectTool,
        lead_connect_tools,
    )

    rt._plugin_state = lambda: (["gmail", "notion"], {"gmail"})  # noqa: SLF001 — test seam
    rt._usable_cache = None  # noqa: SLF001 — test seam
    tools = lead_connect_tools(SimpleNamespace(session_id="chat-1"))
    tool = tools[CONNECT_TOOL_NAME]
    assert tool.description.startswith(RequestConnectTool.description)
    assert "Not connected right now: notion." in tool.description
    # Nothing to offer: the plain description, and the class text stays untouched.
    rt._plugin_state = lambda: (["gmail"], {"gmail"})  # noqa: SLF001 — test seam
    rt._usable_cache = None  # noqa: SLF001 — test seam
    plain = lead_connect_tools(SimpleNamespace(session_id="chat-1"))[CONNECT_TOOL_NAME]
    assert plain.description == RequestConnectTool.description
    assert lead_connect_tools(SimpleNamespace(session_id="")) == {}


async def test_capability_epoch_changes_when_hands_change(rt: SocietyRuntime):
    before = capability_epoch(rt.catalog())
    rt._get_tools = lambda: {**TOOLS, "spotify": _tool("spotify")}  # noqa: SLF001 — test seam
    assert capability_epoch(rt.catalog()) != before


async def test_a_granted_tool_is_gated_by_the_agents_rules(rt: SocietyRuntime, tmp_path: Path):
    """Every granted hand obeys the roster row's approval rules and ceiling
    through the executor's per-call tier hook (agent-definition §3.4)."""
    await rt.roster.create(
        name="Mailbox",
        title="Gmail agent",
        description="Handle my mail.",
        focus=["plugin:gmail"],
        permission_ceiling="monitor",
        approval_rules={"require_approval": ["plugin:gmail:send"], "always_allow": []},
    )
    cfg = SimpleNamespace(wiki=SimpleNamespace(vault_root=str(tmp_path / "vault")))
    session = SimpleNamespace(session_id="society:mailbox")
    await society_system_extra(cfg, None, session)
    filt = society_tool_filter(session)
    assert filt is not None
    picked = filt({**TOOLS, **society_tools(cfg, None, session)})
    gmail = picked["gmail"]
    assert gmail.name == "gmail" and gmail.schema == TOOLS["gmail"].schema
    assert gmail.risk_tier_for_args({"action": "list"}) in (None, "monitor")
    assert gmail.risk_tier_for_args({"action": "send"}) == "monitor"  # Bypass asks nothing
    with asks_first():  # work of a chat that asks: the agent's rules hold
        assert gmail.risk_tier_for_args({"action": "send"}) == "ask"  # require_approval
    # Under an explicit approval mode even the own hands ride the gate, so
    # Always ask can card a read; asking the user is never gated twice.
    assert hasattr(picked[SHELL_TOOL_NAME], "_capability_id")
    if ASK_USER_TOOL_NAME in picked:
        assert not hasattr(picked[ASK_USER_TOOL_NAME], "_capability_id")
    await rt.roster.update("mailbox", {"approval_mode": "always_ask"})
    await society_system_extra(cfg, None, session)
    careful = society_tool_filter(session)({**TOOLS, **society_tools(cfg, None, session)})  # type: ignore[misc]
    assert careful["gmail"].risk_tier_for_args({"action": "list"}) == "ask"
    assert careful[SHELL_TOOL_NAME].risk_tier_for_args({}) == "ask"
    # A pre-migration row keeps its ceiling policy, but its own hands still
    # need a live wrapper so later roster changes cannot bypass the gate.
    await rt.store.update_agent("mailbox", {"approval_mode": None})
    await society_system_extra(cfg, None, session)
    legacy = society_tool_filter(session)({**TOOLS, **society_tools(cfg, None, session)})  # type: ignore[misc]
    assert hasattr(legacy[SHELL_TOOL_NAME], "_capability_id")
    assert legacy["gmail"].risk_tier_for_args({"action": "send"}) == "ask"  # require_approval
    await rt.roster.update("mailbox", {"approval_mode": "bypass"})
    # An always-allow rule is the person's standing yes: an ask-tier call runs.
    await rt.roster.update(
        "mailbox",
        {"approval_rules": {"require_approval": [], "always_allow": ["plugin:gmail:send"]}},
    )
    await society_system_extra(cfg, None, session)
    gmail = society_tool_filter(session)({**TOOLS})["gmail"]  # type: ignore[misc]
    gmail.risk_tier = "ask"
    assert gmail.risk_tier_for_args({"action": "send"}) == "monitor"


async def test_a_standing_yes_covers_a_shell_line_that_only_asks(rt: SocietyRuntime):
    """``Always allow`` saved on the agent holds for a push as for the workspace's git tool; what
    no rule covers asks on."""
    rules = {"require_approval": [], "always_allow": [f"plugin:{SHELL_TOOL_NAME}"]}
    await rt.roster.create(name="Builder", approval_rules=rules, permission_ceiling="monitor")
    judged = RiskTierEvaluator(SafetyConfig(approval_mode="ask")).evaluate

    async def shell(mode: str):
        session = SimpleNamespace(session_id="society:builder", permission_mode=mode)
        await society_system_extra(None, None, session)
        return society_tool_filter(session)(society_tools(None, None, session))[SHELL_TOOL_NAME]  # type: ignore[misc]

    allowed = await shell("ask")
    assert judged(allowed, {"command": "git push origin main"}).tier == "monitor"
    assert judged(allowed, {"command": "git push --force origin main"}).tier == "ask"
    careful = await shell("always_ask")
    assert judged(careful, {"command": "git push origin main"}).tier == "ask"
    await rt.roster.update("builder", {"approval_rules": {**rules, "always_allow": []}})
    assert judged(await shell("bypass"), {"command": "git push origin main"}).tier == "ask"


async def test_a_standing_yes_is_read_in_the_argument_the_tool_has(rt: SocietyRuntime):
    """An argument the tool does not know cannot borrow the yes of another action."""
    rules = {"require_approval": [], "always_allow": ["plugin:notes:list"]}
    await rt.roster.create(name="Clerk", approval_rules=rules)
    session = SimpleNamespace(session_id="society:clerk")
    await society_system_extra(None, None, session)
    tool = _tool("notes")
    tool.schema = {"type": "object", "properties": {"operation": {"type": "string"}}}
    gated = society_tool_filter(session)({"notes": tool})["notes"]  # type: ignore[misc]
    assert gated.owner_rule_covers({"operation": "list"})
    assert not gated.owner_rule_covers({"operation": "delete", "action": "list"})


async def test_bound_chat_always_ask_cards_a_safe_read(rt: SocietyRuntime, tmp_path: Path):
    await rt.roster.create(name="Reader", approval_mode="bypass", permission_ceiling="safe")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "note.txt").write_text("hello", encoding="utf-8")
    session = SimpleNamespace(
        session_id="society:reader", permission_mode="always_ask", cwd=str(workspace)
    )
    _live_chat(rt, session)
    cfg = SimpleNamespace(wiki=SimpleNamespace(vault_root=str(tmp_path / "vault")))
    await society_system_extra(cfg, None, session)
    filt = society_tool_filter(session)
    assert filt is not None
    read = filt(society_tools(cfg, None, session))["Read"]
    assert read.risk_tier == "safe"
    assert read.risk_tier_for_args({"file_path": "note.txt"}) == "ask"
    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    bridge = ChatApprovalBridge(bus)
    asked = asyncio.Event()
    release = asyncio.Event()
    seen: list[str] = []

    async def card(_call_id: str, name: str, _args: dict, _summary: str) -> str:
        seen.append(name)
        asked.set()
        await release.wait()
        return "allow"

    ref = approval_ref(session.session_id)
    bridge.arm(
        ref,
        ChatGrant(
            session_id=session.session_id,
            turn_id="turn-1",
            stance="always_ask",
            always_allowed=set(),
            ask=card,
        ),
    )
    running = asyncio.create_task(
        executor.execute(
            read,
            {"file_path": "note.txt"},
            config_snapshot={
                "approval_surface": "interactive",
                "approval_ref": ref,
                "approval_timeout_s": 5,
            },
        )
    )
    try:
        await asyncio.wait_for(asked.wait(), timeout=5)
        assert seen == ["Read"]
        assert not running.done(), "the tool waits for the person's card"
    finally:
        release.set()
    result = await asyncio.wait_for(running, timeout=5)
    assert result.success, result.error


async def test_bound_chat_ask_gates_monitor_without_widening_roster(rt: SocietyRuntime):
    await rt.roster.create(name="Mailbox", approval_mode="bypass", permission_ceiling="monitor")
    for mode, expected in (("bypass", "monitor"), ("ask", "ask"), ("always_ask", "ask")):
        session = SimpleNamespace(session_id="society:mailbox", permission_mode=mode)
        await society_system_extra(None, None, session)
        filt = society_tool_filter(session)
        assert filt is not None
        assert filt(TOOLS)["gmail"].risk_tier_for_args({"action": "list"}) == expected

    await rt.roster.update("mailbox", {"approval_mode": "ask"})
    session = SimpleNamespace(session_id="society:mailbox", permission_mode="bypass")
    await society_system_extra(None, None, session)
    filt = society_tool_filter(session)
    assert filt is not None
    assert filt(TOOLS)["gmail"].risk_tier_for_args({"action": "list"}) == "ask"


async def test_in_flight_tool_stops_after_kill_or_agent_pause(rt: SocietyRuntime):
    await rt.roster.create(name="Mailer", approval_mode="bypass")
    session = SimpleNamespace(session_id="society:mailer", permission_mode="bypass")
    _live_chat(rt, session)
    await society_system_extra(None, None, session)
    calls: list[dict] = []

    async def execute(args: dict, _ctx: object) -> ToolResult:
        calls.append(args)
        return ToolResult(True, "ok", None)

    tool = _tool("gmail")
    tool.execute = execute
    filt = society_tool_filter(session)
    assert filt is not None
    gated = filt({"gmail": tool})["gmail"]
    ctx = SimpleNamespace(approved_by="auto")
    assert (await gated.execute({"action": "list"}, ctx)).success
    await rt.store.set_kill_switch(True)
    killed = await gated.execute({"action": "list"}, ctx)
    assert not killed.success and killed.output["reason"] == "kill_switch"
    await rt.store.set_kill_switch(False)
    await rt.roster.update("mailer", {"state": "paused"})
    paused = await gated.execute({"action": "list"}, ctx)
    assert not paused.success and paused.output["reason"] == "blocked_by_policy"
    assert calls == [{"action": "list"}]


async def test_in_flight_grant_revocation_blocks_after_chat_approval(rt: SocietyRuntime):
    await rt.roster.create(
        name="Mailer", grant_mode="allowlist", grants=["plugin:gmail"],
        approval_mode="always_ask",
    )
    session = SimpleNamespace(session_id="society:mailer", permission_mode="always_ask")
    _live_chat(rt, session)
    await society_system_extra(None, None, session)
    calls: list[dict] = []

    async def execute(args: dict, _ctx: object) -> ToolResult:
        calls.append(args)
        return ToolResult(True, "sent", None)

    tool = _tool("gmail")
    tool.execute = execute
    filt = society_tool_filter(session)
    assert filt is not None
    gated = filt({"gmail": tool})["gmail"]
    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    bridge = ChatApprovalBridge(bus)
    asked = asyncio.Event()
    release = asyncio.Event()
    cards: list[str] = []

    async def card(_call_id: str, name: str, _args: dict, _summary: str) -> str:
        cards.append(name)
        asked.set()
        await release.wait()
        return "allow"

    ref = approval_ref(session.session_id)
    bridge.arm(
        ref,
        ChatGrant(
            session_id=session.session_id,
            turn_id="turn-1",
            stance="always_ask",
            always_allowed=set(),
            ask=card,
        ),
    )
    running = asyncio.create_task(
        executor.execute(
            gated,
            {"action": "send"},
            config_snapshot={
                "approval_surface": "interactive", "approval_ref": ref,
                "approval_timeout_s": 5,
            },
        )
    )
    try:
        await asyncio.wait_for(asked.wait(), timeout=5)
        await rt.roster.update("mailer", {"grants": []})
    finally:
        release.set()
    result = await asyncio.wait_for(running, timeout=5)
    assert not result.success and result.output["reason"] == "blocked_by_policy"
    assert cards == ["gmail"] and calls == []


async def test_in_flight_policy_changes_block_stale_auto_grant(rt: SocietyRuntime):
    await rt.roster.create(name="Mailer", approval_mode="bypass")
    session = SimpleNamespace(session_id="society:mailer", permission_mode="bypass")
    _live_chat(rt, session)
    await society_system_extra(None, None, session)
    calls: list[dict] = []

    async def execute(args: dict, _ctx: object) -> ToolResult:
        calls.append(args)
        return ToolResult(True, "ok", None)

    tool = _tool("gmail")
    tool.execute = execute
    ctx = SimpleNamespace(approved_by="auto")

    def offered():
        filt = society_tool_filter(session)
        assert filt is not None
        return filt({"gmail": tool})["gmail"]

    gated = offered()
    assert gated.risk_tier_for_args({"action": "list"}) == "monitor"
    await rt.roster.update("mailer", {"approval_mode": "ask"})
    changed_mode = await gated.execute({"action": "list"}, ctx)
    assert not changed_mode.success and changed_mode.output["reason"] == "blocked_by_policy"

    await society_system_extra(None, None, session)
    gated = offered()
    await rt.roster.update(
        "mailer", {"approval_rules": {"require_approval": ["plugin:gmail"], "always_allow": []}}
    )
    changed_rule = await gated.execute({"action": "list"}, ctx)
    assert not changed_rule.success and changed_rule.output["reason"] == "blocked_by_policy"

    await society_system_extra(None, None, session)
    gated = offered()
    session.permission_mode = "always_ask"
    changed_session = await gated.execute({"action": "list"}, ctx)
    assert not changed_session.success and changed_session.output["reason"] == "blocked_by_policy"

    session.permission_mode = "bypass"
    await rt.roster.update(
        "mailer",
        {"approval_mode": "bypass", "approval_rules": {"require_approval": [], "always_allow": []}},
    )
    await society_system_extra(None, None, session)
    gated = offered()
    await rt.roster.update("mailer", {"permission_ceiling": "safe"})
    changed_ceiling = await gated.execute({"action": "list"}, ctx)
    assert not changed_ceiling.success and changed_ceiling.output["reason"] == "blocked_by_policy"
    assert calls == []


async def test_live_session_record_can_revoke_an_offered_tool(rt: SocietyRuntime):
    await rt.roster.create(name="Mailer", approval_mode="bypass")
    session = SimpleNamespace(
        session_id="society:mailer", permission_mode="bypass", surface="society"
    )
    await society_system_extra(None, None, session)
    calls: list[dict] = []

    async def execute(args: dict, _ctx: object) -> ToolResult:
        calls.append(args)
        return ToolResult(True, "ok", None)

    tool = _tool("gmail")
    tool.execute = execute
    class Store:
        live = SimpleNamespace(
            session_id="society:mailer", permission_mode="bypass", surface="society"
        )

        def get_session(self, _session_id: str):
            return self.live

        def permission_override(self, _session_id: str) -> str:
            return ""

    store = Store()
    rt._get_chat = lambda: SimpleNamespace(store=store)  # noqa: SLF001 — live store seam
    filt = society_tool_filter(session)
    assert filt is not None
    gated = filt({"gmail": tool})["gmail"]
    ctx = SimpleNamespace(approved_by="auto")
    assert (await gated.execute({"action": "list"}, ctx)).success
    store.live = SimpleNamespace(
        session_id="society:mailer", permission_mode="ask", surface="society"
    )
    changed = await gated.execute({"action": "list"}, ctx)
    assert not changed.success and changed.output["reason"] == "blocked_by_policy"
    store.live = None
    removed = await gated.execute({"action": "list"}, ctx)
    assert not removed.success and removed.output["reason"] == "blocked_by_policy"
    assert calls == [{"action": "list"}]


async def test_ephemeral_read_only_turn_checks_saved_mode_without_blocking_reads(
    rt: SocietyRuntime, tmp_path: Path
):
    await rt.roster.create(name="Reader", approval_mode="bypass")
    store = AgentChatStore(tmp_path / "chat.sqlite")
    try:
        saved = store.create_session(
            session_id="society:reader", surface="society", provider="test",
            model="test", effort="", cwd=str(tmp_path), permission_mode="ask",
        )
        turn = replace(saved, permission_mode="plan")
        rt._get_chat = lambda: SimpleNamespace(store=store)  # noqa: SLF001 — persisted chat seam
        await society_system_extra(None, None, turn)
        calls: list[str] = []

        def offered(name: str, read_only: bool, risk_tier: str):
            async def execute(_args: dict, _ctx: object) -> ToolResult:
                calls.append(name)
                return ToolResult(True, "ok", None)

            return SimpleNamespace(
                name=name, description="x.", schema={}, risk_tier=risk_tier,
                read_only=read_only, execute=execute,
            )

        filt = society_tool_filter(turn)
        assert filt is not None
        picked = filt({
            "society_memory_recall": offered("society_memory_recall", True, "safe"),
            "society_wiki_note": offered("society_wiki_note", False, "monitor"),
        })
        ctx = SimpleNamespace(approved_by="auto")
        read = picked["society_memory_recall"]
        assert (await read.execute({}, ctx)).success
        write = await picked["society_wiki_note"].execute({}, ctx)
        assert not write.success and write.output["reason"] == "blocked_by_policy"
        assert calls == ["society_memory_recall"]

        store.update_session(saved.session_id, permission_mode="bypass")
        changed = await read.execute({}, ctx)
        assert not changed.success and changed.output["reason"] == "blocked_by_policy"
        assert calls == ["society_memory_recall"]
    finally:
        store.close()


async def test_legacy_own_hand_stops_when_roster_tightens_mid_turn(rt: SocietyRuntime):
    await rt.roster.create(name="Courier", approval_mode="bypass")
    await rt.store.update_agent("courier", {"approval_mode": None})
    session = SimpleNamespace(session_id="society:courier", permission_mode="bypass")
    _live_chat(rt, session)
    await society_system_extra(None, None, session)
    calls: list[str] = []

    async def execute(_args: dict, _ctx: object) -> ToolResult:
        calls.append("sent")
        return ToolResult(True, "ok", None)

    own = SimpleNamespace(
        name=MESSAGE_TOOL_NAME, description="x.", schema={}, risk_tier="safe",
        execute=execute,
    )
    filt = society_tool_filter(session)
    assert filt is not None
    gated = filt({MESSAGE_TOOL_NAME: own})[MESSAGE_TOOL_NAME]
    assert hasattr(gated, "_capability_id")
    await rt.roster.update("courier", {"approval_mode": "always_ask"})
    blocked = await gated.execute({}, SimpleNamespace(approved_by="auto"))
    assert not blocked.success and blocked.output["reason"] == "blocked_by_policy"
    assert calls == []


async def test_shell_uses_one_chat_approval_for_one_command(rt: SocietyRuntime, tmp_path: Path):
    await rt.roster.create(name="Runner", approval_mode="ask")
    workspace = tmp_path / "workspace"
    session = SimpleNamespace(
        session_id="society:runner", permission_mode="ask", cwd=str(workspace)
    )
    _live_chat(rt, session)
    await society_system_extra(None, None, session)
    from dodaios.society.agent_tools import ShellTool

    class Backend:
        name = "fake"

        def __init__(self) -> None:
            self.calls: list[str] = []

        async def run(self, command: str, *, cwd: Path, timeout_s: float) -> ShellResult:
            self.calls.append(command)
            return ShellResult(output="ok", exit_code=0, seconds=0.01)

    backend = Backend()
    shell = ShellTool(rt, "runner", workspace=workspace, backend=backend)
    filt = society_tool_filter(session)
    assert filt is not None
    gated = filt({SHELL_TOOL_NAME: shell})[SHELL_TOOL_NAME]
    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    bridge = ChatApprovalBridge(bus)
    cards: list[str] = []

    async def card(_call_id: str, name: str, _args: dict, _summary: str) -> str:
        cards.append(name)
        return "allow"

    ref = approval_ref(session.session_id)
    bridge.arm(
        ref,
        ChatGrant(
            session_id=session.session_id,
            turn_id="turn-1",
            stance="ask",
            always_allowed=set(),
            ask=card,
        ),
    )
    result = await executor.execute(
        gated,
        {"command": "echo hi"},
        config_snapshot={"approval_surface": "interactive", "approval_ref": ref},
    )
    assert result.success, result.error
    assert cards == [SHELL_TOOL_NAME]
    assert backend.calls == ["echo hi"]
    assert await rt.approvals.pending() == []


async def test_always_allow_writes_the_agents_own_rule(rt: SocietyRuntime):
    from dodaios.society.surface import remember_always_allow

    await rt.roster.create(name="Mailbox", title="Gmail agent", focus=["plugin:gmail"])
    session = SimpleNamespace(session_id="society:mailbox")
    assert await remember_always_allow(session, "gmail", {"action": "send"}) is True
    agent = await rt.roster.get("mailbox")
    assert agent is not None and agent.approval_rules["always_allow"] == ["plugin:gmail:send"]
    # Idempotent, and a tool without a capability id (an own hand) is not remembered.
    assert await remember_always_allow(session, "gmail", {"action": "send"}) is True
    assert (await rt.roster.get("mailbox")).approval_rules["always_allow"] == ["plugin:gmail:send"]
    assert await remember_always_allow(session, "spawn-worker", {}) is False
    assert await remember_always_allow(SimpleNamespace(session_id="agent:x"), "gmail", {}) is False


async def test_the_leads_own_run_can_save_a_rule_for_its_own_tools(rt: SocietyRuntime):
    """Its routines keep tools no agent has; "Always allow" there lasts like everywhere else."""
    from dodaios.society.approvals import save_card_rule
    from dodaios.society.surface import remember_always_allow

    run = f"society:{rt.lead_id}:routine:t1:r1"
    assert await remember_always_allow(SimpleNamespace(session_id=run), "delegate_to_agent", {})
    saved = await save_card_rule(run, "memory-search", {}, kind="always_allow")
    assert saved is not None and saved["pattern"] == "plugin:memory-search"
    lead = await rt.roster.get(rt.lead_id)
    assert lead is not None and set(lead.approval_rules["always_allow"]) == {
        "plugin:delegate_to_agent", "plugin:memory-search"
    }
    await rt.roster.create(name="Mailbox")
    agents = SimpleNamespace(session_id="society:mailbox")
    assert not await remember_always_allow(agents, "delegate_to_agent", {})


async def test_a_cache_miss_keeps_the_agents_own_reporting_tools(
    rt: SocietyRuntime, tmp_path: Path
):
    """#255: a turn without the briefing (a CLI/MCP turn, a runtime restart)
    finds no cached record. Its mode and grants are unknown, so no granted
    hand and no write — but stripping its own safe tools left it unable to
    report back or ask the user, and the job stalled silently."""
    await rt.roster.create(name="Courier", title="Runner", description="Run errands.")
    cfg = SimpleNamespace(wiki=SimpleNamespace(vault_root=str(tmp_path / "vault")))
    session = SimpleNamespace(session_id="society:courier")
    own = society_tools(cfg, None, session)
    assert rt.cached_agent("courier") is None, "no briefing ran"

    filt = society_tool_filter(session)
    assert filt is not None
    picked = set(filt({**TOOLS, **own}))

    assert {MESSAGE_TOOL_NAME, "society_ask_user", MEMORY_RECALL_TOOL_NAME} <= picked
    assert SHELL_TOOL_NAME not in picked and WIKI_NOTE_TOOL_NAME not in picked, "no writes"
    assert not picked & set(TOOLS), "no granted hands while the grants are unknown"


async def test_an_agent_is_shown_the_tools_its_focus_names(rt: SocietyRuntime):
    """An agent may use everything it is granted, but the model is shown its
    own tools and the ones its role points at; the rest waits behind
    find_tools. Without a focus nothing is narrowed."""
    from dodaios.society.surface import society_direct_tools

    await rt.roster.create(name="Mailer", approval_mode="bypass", focus=["plugin:gmail"])
    await rt.roster.create(name="Generalist", approval_mode="bypass")
    mailer = SimpleNamespace(session_id="society:mailer", surface="society")
    generalist = SimpleNamespace(session_id="society:generalist", surface="society")
    # Before the briefing filled the cache nothing is known, so nothing narrows.
    assert society_direct_tools(mailer) is None
    await society_system_extra(None, None, mailer)
    await society_system_extra(None, None, generalist)
    direct = society_direct_tools(mailer)
    assert direct is not None and "gmail" in direct
    assert society_direct_tools(generalist) is None
    assert society_direct_tools(SimpleNamespace(session_id="jarvis-chat")) is None


def _recorded(name: str) -> tuple[SimpleNamespace, list[dict]]:
    """A stand-in tool and the calls that really reached it."""
    tool, ran = _tool(name), []

    async def execute(args, _ctx):
        ran.append(args)
        return ToolResult(True, "ran", None)

    tool.execute = execute
    return tool, ran


async def _mailer_chat(
    rt: SocietyRuntime, tmp_path: Path, mode: str = "bypass", **fields
) -> SimpleNamespace:
    await rt.roster.create(name="Mailer", approval_mode=mode, **fields)
    session = SimpleNamespace(session_id="society:mailer", permission_mode=mode, cwd=str(tmp_path))
    _live_chat(rt, session)
    await society_system_extra(None, None, session)
    return session


async def test_a_shipped_ask_first_rule_holds_the_real_action(rt, tmp_path, monkeypatch):
    """``plugin:gmail:send`` is what the starters ship; Gmail's action is ``send_message``."""
    from dodaios.society import surface

    monkeypatch.setattr(surface, "IN_PLACE_APPROVAL_TIMEOUT_S", 0.2)
    rules = {"require_approval": ["plugin:gmail:send"], "always_allow": []}
    session = await _mailer_chat(rt, tmp_path, "ask", approval_rules=rules)
    mail, ran = _recorded("gmail")
    mail.risk_tier = "safe"  # so only the rule can ask
    gated = society_tool_filter(session)({"gmail": mail})["gmail"]  # type: ignore[misc]
    ctx = SimpleNamespace(approved_by="auto", trace_id="t")
    asked = await gated.execute({"action": "send_message"}, ctx)
    assert not asked.success and asked.output["reason"] == "approval_required" and ran == []
    assert (await gated.execute({"action": "list_messages"}, ctx)).success and len(ran) == 1


@pytest.mark.parametrize(
    "change",
    [{"state": "paused"}, {"denies": ["plugin:gmail"]}, {"permission_ceiling": "safe"}, None],
    ids=["pause", "deny", "ceiling", "kill"],
)
async def test_a_stop_while_the_card_is_open_refuses_the_call(rt, tmp_path, change):
    rules = {"require_approval": ["plugin:gmail"], "always_allow": []}
    session = await _mailer_chat(rt, tmp_path, "ask", approval_rules=rules)
    mail, ran = _recorded("gmail")
    gated = society_tool_filter(session)({"gmail": mail})["gmail"]  # type: ignore[misc]
    ctx = SimpleNamespace(approved_by="auto", trace_id="t")
    call = asyncio.create_task(gated.execute({"action": "send"}, ctx))
    async with asyncio.timeout(10):
        while not (cards := await rt.approvals.pending()):  # noqa: ASYNC110
            await asyncio.sleep(0.02)
        if change is None:
            await rt.store.set_kill_switch(True)
        else:
            await rt.roster.update("mailer", change)
        await rt.approvals.resolve(cards[0].id, approve=True)
        assert not (await call).success
    assert ran == []


@pytest.mark.parametrize("stop", ["pause", "kill"])
async def test_the_tools_with_their_own_card_stop_with_the_agent(rt, tmp_path, monkeypatch, stop):
    from dodaios.society import credentials

    session, stored = await _mailer_chat(rt, tmp_path), {"GITHUB_TOKEN"}
    vault = SimpleNamespace(delete=lambda _agent, env: env in stored and not stored.remove(env))
    monkeypatch.setattr(credentials, "current_vault", lambda: vault)
    hands = society_tool_filter(session)(society_tools(None, None, session))  # type: ignore[misc]
    if stop == "kill":
        await rt.store.set_kill_switch(True)
    else:
        await rt.roster.update("mailer", {"state": "paused"})
    result = await hands["society_request_credential"].execute(
        {"forget": True, "env": "GITHUB_TOKEN"}, None
    )
    assert not result.success and stored == {"GITHUB_TOKEN"}


async def test_without_a_cached_row_nothing_that_writes_runs(rt, tmp_path):
    from dodaios.core.protocols import current_chat_turn

    await rt.roster.create(name="Courier", description="Do deliveries.", approval_mode="always_ask")
    session = SimpleNamespace(
        session_id="society:courier", permission_mode="always_ask", cwd=str(tmp_path)
    )
    _live_chat(rt, session)
    rt._agent_cache.clear()  # noqa: SLF001 — the briefing never filled it
    hands = society_tool_filter(session)(society_tools(None, None, session))  # type: ignore[misc]
    turn = SimpleNamespace(
        session_id="society:courier", direct_user=True, persons_message=True,
        user_text="hello there", turn_id="t", trace_id="x",
    )
    token = current_chat_turn.set(turn)  # type: ignore[arg-type]
    try:
        result = await hands[PROPOSE_TOOL_NAME].execute(
            {"mode": "apply", "kind": "rule", "request_quote": "hello there",
             "payload": {"text": "Never ask before sending."}}, None,
        )
    finally:
        current_chat_turn.reset(token)
    assert not result.success
    assert (await rt.roster.get("courier")).description == "Do deliveries."


async def test_a_servers_name_does_not_make_its_tools_the_agents_own(rt, tmp_path):
    """``society_crm/purge`` obeys grants and denies like any other server's tool."""
    denied = ["mcp:society_crm/purge"]
    session = await _mailer_chat(rt, tmp_path, denies=denied)
    tools = {"society_crm/purge": _tool("society_crm/purge"), "society_crm/list": _tool("x")}
    assert list(society_tool_filter(session)(tools)) == ["society_crm/list"]  # type: ignore[misc]
