"""Smart, subscription- and quota-aware default coding-agent selection tests."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from dodaios import agent_accounts, agent_usage
from dodaios.agent_chat import launch_models, model_fallback
from dodaios.agent_chat import service as chat_service
from dodaios.agent_chat.catalog import provider_row
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import (
    chat_threads,
    default_selection,
    library,
    pane_launch,
    resume_store,
    seat_switch,
    task_state,
    ui_prefs,
)
from dodaios.agentic_ide import session as session_mod
from dodaios.agentic_ide.chat_threads import ChatThreads
from dodaios.agentic_ide.default_selection import (
    AUTH_API_KEY,
    AUTH_SELF_MANAGED,
    AUTH_SIGNED_OUT,
    AUTH_SUBSCRIPTION,
    HEALTH_BLOCKED,
    HEALTH_DEGRADED,
    HEALTH_HEALTHY,
    HEALTH_QUOTA_EXHAUSTED,
    HEALTH_RATE_LIMITED,
    ProviderAuth,
    ProviderHealth,
    UsageStats,
    coding_agents_health_note,
    collect_memory_preferences,
    collect_usage,
    probe_auth,
    probe_health,
    rank_coding_agents,
    select_default_coding_agent,
    select_default_model,
)
from dodaios.agentic_ide.folders import probe_project
from dodaios.agentic_ide.orchestration import WorkspaceOrchestrator
from dodaios.agentic_ide.session import Registry, Session, Terminal
from dodaios.brain import seat_health as sh
from dodaios.brain.lead_doctrine import LEAD_TURN
from dodaios.brain.manager import BrainManager
from dodaios.core.config import load_config
from dodaios.core.delegation import current_delegation_origin
from dodaios.live.state import LiveLedger
from dodaios.orchestrator import jobs
from dodaios.society import coding_threads
from tests.fakes.fake_pty_manager import FakePtyManager


@pytest.fixture(autouse=True)
def _isolated_health(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Give every test a clean in-memory seat_health, seat_switch, and model_fallback."""
    prev = sh.get_seat_health()
    sh.set_seat_health(sh.SeatHealth(None))
    monkeypatch.setattr(
        agent_usage, "_remembered_path", lambda: tmp_path / "claude_remembered.json"
    )
    seat_switch.reset()
    model_fallback.reset()
    agent_usage.clear_cache()
    try:
        yield
    finally:
        sh.set_seat_health(prev)
        seat_switch.reset()
        model_fallback.reset()
        agent_usage.clear_cache()


# ------------------------------------------------------- subscription preference


def test_active_subscription_beats_self_managed_and_api_key() -> None:
    installed = {"claude": True, "codex": True, "opencode": True}
    auth = {
        "claude": ProviderAuth(AUTH_API_KEY),
        "codex": ProviderAuth(AUTH_SUBSCRIPTION, ("codex:default",), "codex:default", 1),
        "opencode": ProviderAuth(AUTH_SELF_MANAGED),
    }
    health = {cli: ProviderHealth(HEALTH_HEALTHY) for cli in installed}

    ranked = rank_coding_agents(
        installed=installed,
        usage_by_cli={},
        memory_prefs={},
        auth_by_cli=auth,
        health_by_cli=health,
    )

    assert [c.cli for c in ranked] == ["codex", "opencode", "claude"]
    assert ranked[0].auth_state == AUTH_SUBSCRIPTION


def test_signed_out_managed_cli_ranks_behind_authenticated_and_self_managed() -> None:
    installed = {"claude": True, "codex": True, "antigravity": True}
    auth = {
        "claude": ProviderAuth(AUTH_SIGNED_OUT, (), "claude:default", 1),
        "codex": ProviderAuth(AUTH_SIGNED_OUT, (), "codex:default", 1),
        "antigravity": ProviderAuth(AUTH_SELF_MANAGED),
    }
    health = {cli: ProviderHealth(HEALTH_HEALTHY) for cli in installed}

    ranked = rank_coding_agents(
        installed=installed,
        usage_by_cli={},
        memory_prefs={},
        auth_by_cli=auth,
        health_by_cli=health,
    )

    assert ranked[0].cli == "antigravity"
    assert all(c.auth_state == AUTH_SIGNED_OUT for c in ranked[1:])


def test_probe_auth_classifies_managed_subscriptions_api_keys_and_signed_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    acc_default = agent_accounts.AgentAccount(
        id="codex:default", platform="codex", label="Default", config_dir=tmp_path, builtin=True
    )
    snap_sub = agent_accounts.AccountSnapshot(
        account=acc_default, connected=True, mode="subscription", message="ok"
    )
    snap_key = agent_accounts.AccountSnapshot(
        account=acc_default, connected=True, mode="api_key", message="key"
    )
    snap_out = agent_accounts.AccountSnapshot(
        account=acc_default, connected=False, mode="unknown", message="out"
    )
    monkeypatch.setattr(agent_accounts, "platforms", lambda: ("codex",))
    monkeypatch.setattr(agent_accounts, "active_account", lambda _p: acc_default)

    monkeypatch.setattr(agent_accounts, "snapshots", lambda _p: [snap_sub])
    assert probe_auth("codex").state == AUTH_SUBSCRIPTION

    monkeypatch.setattr(agent_accounts, "snapshots", lambda _p: [snap_key])
    assert probe_auth("codex").state == AUTH_API_KEY

    monkeypatch.setattr(agent_accounts, "snapshots", lambda _p: [snap_out])
    assert probe_auth("codex").state == AUTH_SIGNED_OUT


# ----------------------------------------------------------- usage weighting


def test_usage_history_lifts_heavily_used_healthy_subscription() -> None:
    installed = {"claude": True, "codex": True, "antigravity": True}
    auth = {
        "claude": ProviderAuth(AUTH_SUBSCRIPTION, ("claude:default",), "claude:default", 1),
        "codex": ProviderAuth(AUTH_SUBSCRIPTION, ("codex:default",), "codex:default", 1),
        "antigravity": ProviderAuth(AUTH_SUBSCRIPTION),
    }
    health = {cli: ProviderHealth(HEALTH_HEALTHY) for cli in installed}
    usage = {
        "claude": UsageStats(session_weight=1.0, recent_sessions=1, indexed_turns=5),
        "codex": UsageStats(session_weight=12.0, recent_sessions=15, indexed_turns=320),
    }

    ranked = rank_coding_agents(
        installed=installed,
        usage_by_cli=usage,
        memory_prefs={},
        auth_by_cli=auth,
        health_by_cli=health,
    )

    assert ranked[0].cli == "codex"
    assert ranked[0].usage_score > ranked[1].usage_score


def test_collect_usage_combines_recent_sessions_and_sqlite_index(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    now = 1_800_000_000.0
    store = AgentChatStore(":memory:")
    for _ in range(3):
        store.create_session(
            provider="openai-codex",
            model="gpt-6.2-sol",
            effort="high",
            cwd=str(tmp_path),
            surface="agent",
        )
    store.create_session(
        provider="claude-api",
        model="claude-opus-5-5",
        effort="high",
        cwd=str(tmp_path),
        surface="agent",
    )
    fake_service = SimpleNamespace(store=store)

    db_path = tmp_path / "cli_usage_index.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE cli_turns (agent TEXT, dedup_key TEXT, ts_ms INTEGER, model TEXT)"
    )
    recent_ms = int((now - 3600) * 1000)
    conn.executemany(
        "INSERT INTO cli_turns VALUES (?, ?, ?, ?)",
        [
            ("codex-cli", f"k{i}", recent_ms, "gpt-6.2-sol") for i in range(40)
        ]
        + [("agy-cli", f"a{i}", recent_ms, "gemini-4-neon") for i in range(10)],
    )
    conn.commit()
    conn.close()

    from dodaios.costs import cli_usage_index

    monkeypatch.setattr(cli_usage_index, "index_db_path", lambda _data_dir=None: db_path)

    stats = collect_usage(fake_service, now=now)
    assert stats["codex"].recent_sessions == 3
    assert stats["codex"].indexed_turns == 40
    assert stats["codex"].top_model() == "gpt-6.2-sol"
    assert stats["antigravity"].indexed_turns == 10
    assert stats["codex"].score() > stats["claude"].score()


# --------------------------------------------------------- memory preferences


def test_memory_preferences_lift_preferred_and_demote_avoided_clis() -> None:
    prefs = collect_memory_preferences(
        [
            "- User prefers Antigravity as their default coding agent.",
            "- Avoid Codex for frontend tasks unless asked.",
            "- Mentioned Claude Code in passing yesterday.",
        ]
    )
    assert prefs.get("antigravity", 0.0) > 0
    assert prefs.get("codex", 0.0) < 0
    assert "claude" not in prefs

    installed = {"claude": True, "codex": True, "antigravity": True}
    auth = {
        "claude": ProviderAuth(AUTH_SUBSCRIPTION, ("claude:default",), "claude:default", 1),
        "codex": ProviderAuth(AUTH_SUBSCRIPTION, ("codex:default",), "codex:default", 1),
        "antigravity": ProviderAuth(AUTH_SUBSCRIPTION),
    }
    health = {cli: ProviderHealth(HEALTH_HEALTHY) for cli in installed}

    ranked = rank_coding_agents(
        installed=installed,
        usage_by_cli={},
        memory_prefs=prefs,
        auth_by_cli=auth,
        health_by_cli=health,
    )
    assert ranked[0].cli == "antigravity"
    assert ranked[-1].cli == "codex"


# --------------------------------------------- quota / cooldown / fallback


def test_quota_exhausted_provider_is_skipped_for_healthy_frontier_peer() -> None:
    now = time.time()
    sh.get_seat_health().record_failure(
        "claude-api",
        "claude:default",
        "You've hit your 5-hour limit; try again in 2 hours.",
    )
    installed = {"claude": True, "codex": True, "opencode": True}
    auth = {
        "claude": ProviderAuth(AUTH_SUBSCRIPTION, ("claude:default",), "claude:default", 1),
        "codex": ProviderAuth(AUTH_SUBSCRIPTION, ("codex:default",), "codex:default", 1),
        "opencode": ProviderAuth(AUTH_SELF_MANAGED),
    }
    usage = {
        "claude": UsageStats(session_weight=30.0, recent_sessions=30, indexed_turns=900),
        "codex": UsageStats(session_weight=2.0, recent_sessions=2, indexed_turns=20),
    }

    ranked = rank_coding_agents(
        installed=installed,
        usage_by_cli=usage,
        memory_prefs={"claude": 25.0},
        auth_by_cli=auth,
        now=now,
    )

    assert ranked[0].cli == "codex"
    assert ranked[0].health_state == HEALTH_HEALTHY
    claude = next(c for c in ranked if c.cli == "claude")
    assert claude.health_state == HEALTH_QUOTA_EXHAUSTED
    assert ranked[-1].cli == "claude"


def test_rate_limited_and_auth_blocked_providers_rank_below_healthy() -> None:
    now = time.time()
    sh.get_seat_health().record_failure("claude-api", "", "429 Too Many Requests rate limit")
    sh.get_seat_health().record_failure("openai-codex", "", "401 authentication failed")

    installed = {"claude": True, "codex": True, "antigravity": True}
    auth = {
        "claude": ProviderAuth(AUTH_SUBSCRIPTION, (), "", 1),
        "codex": ProviderAuth(AUTH_SUBSCRIPTION, (), "", 1),
        "antigravity": ProviderAuth(AUTH_SUBSCRIPTION),
    }

    ranked = rank_coding_agents(
        installed=installed,
        usage_by_cli={},
        memory_prefs={},
        auth_by_cli=auth,
        now=now,
    )

    assert [c.cli for c in ranked] == ["antigravity", "claude", "codex"]
    assert ranked[0].health_state == HEALTH_HEALTHY
    assert ranked[1].health_state == HEALTH_RATE_LIMITED
    assert ranked[2].health_state == HEALTH_BLOCKED


def test_multi_account_subscription_stays_healthy_while_second_seat_has_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    now = time.time()
    seat1 = agent_accounts.AgentAccount(
        id="claude:default",
        platform="claude",
        label="Personal",
        config_dir=tmp_path / "a",
        builtin=True,
    )
    seat2 = agent_accounts.AgentAccount(
        id="claude:work",
        platform="claude",
        label="Work",
        config_dir=tmp_path / "b",
        builtin=False,
    )
    by_id = {seat1.id: seat1, seat2.id: seat2}
    monkeypatch.setattr(agent_accounts, "resolve", lambda aid: by_id.get(aid or ""))
    monkeypatch.setattr(
        agent_accounts,
        "auto_switch",
        lambda: agent_accounts.AutoSwitch(enabled=True, at_percent=97.0),
    )
    # Seat 1 is exhausted, seat 2 has 25% spent.
    seat_switch._STATE.exhausted[seat1.id] = now + 3600.0
    agent_usage._CACHE.put(
        seat2,
        agent_usage.AccountUsage(
            account_id=seat2.id,
            platform="claude",
            status="ok",
            windows=(agent_usage.UsageWindow(kind="session", percent=25.0, severity="normal"),),
        ),
    )

    auth = ProviderAuth(AUTH_SUBSCRIPTION, (seat1.id, seat2.id), seat1.id, 2)
    h = probe_health("claude", "claude-api", "claude-cli", auth, now=now)
    assert h.state == HEALTH_HEALTHY
    assert h.quota_percent == 25.0

    # Once seat 2 also crosses threshold, the whole provider becomes quota_exhausted.
    agent_usage._CACHE.put(
        seat2,
        agent_usage.AccountUsage(
            account_id=seat2.id,
            platform="claude",
            status="ok",
            windows=(agent_usage.UsageWindow(kind="session", percent=99.0, severity="critical"),),
        ),
    )
    h2 = probe_health("claude", "claude-api", "claude-cli", auth, now=now)
    assert h2.state == HEALTH_QUOTA_EXHAUSTED


def test_cached_usage_never_hits_network_and_penalizes_near_limit_seats(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    now = time.time()
    seat_claude = agent_accounts.AgentAccount(
        id="claude:default",
        platform="claude",
        label="Claude",
        config_dir=tmp_path / "c",
        builtin=True,
    )
    seat_codex = agent_accounts.AgentAccount(
        id="codex:default",
        platform="codex",
        label="Codex",
        config_dir=tmp_path / "x",
        builtin=True,
    )
    by_id = {seat_claude.id: seat_claude, seat_codex.id: seat_codex}
    monkeypatch.setattr(agent_accounts, "resolve", lambda aid: by_id.get(aid or ""))
    monkeypatch.setattr(
        agent_accounts,
        "auto_switch",
        lambda: agent_accounts.AutoSwitch(enabled=True, at_percent=97.0),
    )
    monkeypatch.setattr(
        agent_usage,
        "_http_get_json",
        lambda *args, **kwargs: pytest.fail("default selection must never call the network"),
    )

    agent_usage._CACHE.put(
        seat_claude,
        agent_usage.AccountUsage(
            account_id=seat_claude.id,
            platform="claude",
            status="ok",
            windows=(agent_usage.UsageWindow(kind="weekly", percent=91.0, severity="warning"),),
        ),
    )
    agent_usage._CACHE.put(
        seat_codex,
        agent_usage.AccountUsage(
            account_id=seat_codex.id,
            platform="codex",
            status="ok",
            windows=(agent_usage.UsageWindow(kind="weekly", percent=20.0, severity="normal"),),
        ),
    )

    assert agent_usage.cached_usage(seat_claude) is not None
    ranked = rank_coding_agents(
        installed={"claude": True, "codex": True},
        usage_by_cli={},
        memory_prefs={},
        auth_by_cli={
            "claude": ProviderAuth(AUTH_SUBSCRIPTION, (seat_claude.id,), seat_claude.id, 1),
            "codex": ProviderAuth(AUTH_SUBSCRIPTION, (seat_codex.id,), seat_codex.id, 1),
        },
        now=now,
    )

    assert ranked[0].cli == "codex"
    assert ranked[1].cli == "claude"
    assert ranked[1].health_state == HEALTH_DEGRADED


def test_per_model_limit_steps_down_within_chain_and_all_limited_switches_provider() -> None:
    now = time.time()
    claude_row = provider_row("claude-api")
    assert claude_row is not None
    auth_claude = ProviderAuth(AUTH_SUBSCRIPTION, ("claude:default",), "claude:default", 1)

    # Only Fable is limited: Claude stays healthy and picks Opus 5.5 automatically.
    model_fallback.note_limited(
        "claude-cli",
        "claude:default",
        "claude-fable-5-2",
        model_fallback.LimitHit(kind="usage", family="Fable", resets_at=now + 3600),
    )
    h = probe_health("claude", "claude-api", "claude-cli", auth_claude, now=now)
    assert h.state == HEALTH_HEALTHY
    assert h.fallback_model == "claude-opus-5-5"
    picked = select_default_model(claude_row, health=h, usage=UsageStats(), now=now)
    assert picked == "claude-opus-5-5"

    # Once every model in Claude's fallback chain is limited, Claude is quota_exhausted.
    for mid, fam in (("claude-opus-5-5", "Opus"), ("claude-sonnet-5-5", "Sonnet")):
        model_fallback.note_limited(
            "claude-cli",
            "claude:default",
            mid,
            model_fallback.LimitHit(kind="usage", family=fam, resets_at=now + 3600),
        )
    h_all = probe_health("claude", "claude-api", "claude-cli", auth_claude, now=now)
    assert h_all.state == HEALTH_QUOTA_EXHAUSTED


# ------------------------------------------- end-to-end orchestration & parity


class _ScriptedService(AgentChatService):
    def __init__(self, store: AgentChatStore) -> None:
        super().__init__(store)
        self.prompts: list[tuple[str, str]] = []

    async def send(self, session_id: str, text: str, *args: Any, **kwargs: Any) -> str:
        from dodaios.agent_chat.events import make_event

        async def runner(handle: Any, prompt: str) -> None:
            self.prompts.append((session_id, prompt))
            await handle.emit(
                make_event("turn_finished", {"turn_id": handle.turn_id, "status": "done"})
            )

        kwargs.setdefault("control_runner", runner)
        return await super().send(session_id, text, *args, **kwargs)


@pytest.fixture
async def ide_rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    task_state.reset()
    monkeypatch.setattr(ui_prefs, "_store_path", lambda: tmp_path / "ui_prefs.json")
    ui_prefs.reset()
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
    monkeypatch.setattr(default_selection, "_collect_index_usage", lambda out, *, now: None)
    monkeypatch.setattr(default_selection, "_memory_preference_texts", lambda: [])
    monkeypatch.setattr(
        default_selection,
        "probe_auth",
        lambda cli: ProviderAuth(AUTH_SUBSCRIPTION, (f"{cli}:default",), f"{cli}:default", 1),
    )

    jobs.set_ledger(jobs.JobLedger(tmp_path / "jobs.db"))
    registry = Registry(pty_manager=FakePtyManager())
    folder = tmp_path / "Project"
    folder.mkdir()
    project = library.ensure_project(folder)
    workspace = Session(
        id=uuid4().hex,
        folder=str(folder),
        name="Project",
        profile=probe_project(folder),
        terminals=[
            Terminal(
                "t1",
                "Alex",
                "codex",
                "Codex",
                0,
                status="live",
                activity="idle",
                activity_at=time.time(),
            )
        ],
        created_at=1,
        project_id=project.id,
    )
    registry._sessions[workspace.id] = workspace
    registry._active = workspace.id
    ledger = LiveLedger(tmp_path / "receipts.db")
    service = _ScriptedService(AgentChatStore(":memory:"))
    orchestrator = WorkspaceOrchestrator(
        registry, None, ledger, threads=ChatThreads(lambda: service)
    )
    token = current_delegation_origin.set(
        {"reply_surface": "voice", "reply_session_id": "", "lang": "en"}
    )
    try:
        yield orchestrator, service, folder
    finally:
        current_delegation_origin.reset(token)
        ledger.close()
        jobs.set_ledger(None)
        task_state.reset()


async def test_orchestrator_skips_exhausted_default_but_honors_explicit_choice(ide_rig) -> None:
    orchestrator, service, _folder = ide_rig
    # Claude is the user's most-used provider, but its quota is currently exhausted.
    for _ in range(4):
        service.store.create_session(
            provider="claude-api",
            model="claude-opus-5-5",
            effort="high",
            cwd=str(_folder),
            surface="agent",
        )
    sh.get_seat_health().record_failure(
        "claude-api", "claude:default", "You've hit your 5-hour limit; resets in 2 hours"
    )

    # Implicit launch (no cli, no model) must skip exhausted Claude and choose healthy Codex.
    auto = await orchestrator.run({"action": "create", "prompt": "Fix the bug"})
    assert auto["status"] == "created", auto
    assert auto["agents"][0]["cli"] == "codex"

    # Explicit user request for Claude Code must still be respected.
    explicit = await orchestrator.run(
        {"action": "create", "cli": "Claude Code", "model": "Opus 5.5", "prompt": "Run tests"}
    )
    assert explicit["status"] == "created", explicit
    assert explicit["agents"][0]["cli"] == "claude"
    assert explicit["agents"][0]["model"] == "claude-opus-5-5"


async def test_orchestrator_status_surfaces_coding_provider_health(ide_rig) -> None:
    orchestrator, _service, _folder = ide_rig
    sh.get_seat_health().record_failure(
        "claude-api", "claude:default", "You've hit your weekly limit"
    )
    status = await orchestrator.run({"action": "status"})
    assert status["status"] == "ok"
    providers = {row["cli"]: row for row in status["coding_providers"]}
    assert providers["codex"]["health"] == HEALTH_HEALTHY
    assert providers["codex"]["recommended"] is True
    assert providers["claude"]["health"] == HEALTH_QUOTA_EXHAUSTED
    assert providers["claude"]["recommended"] is False


def test_pane_launch_default_cli_skips_exhausted_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        session_mod,
        "agent_argv",
        lambda name: (f"/usr/bin/{name}",) if name in ("claude", "codex") else None,
    )
    monkeypatch.setattr(session_mod, "accepts_prompts", lambda name: name in ("claude", "codex"))
    monkeypatch.setattr(default_selection, "_collect_index_usage", lambda out, *, now: None)
    monkeypatch.setattr(default_selection, "_memory_preference_texts", lambda: [])
    monkeypatch.setattr(
        default_selection,
        "probe_auth",
        lambda cli: ProviderAuth(AUTH_SUBSCRIPTION, (f"{cli}:default",), f"{cli}:default", 1),
    )

    # Healthy default picks Claude first.
    assert pane_launch.default_cli() == "claude"

    # Once Claude hits its usage limit, default_cli skips it in favor of Codex.
    sh.get_seat_health().record_failure(
        "claude-api", "claude:default", "You've hit your usage limit"
    )
    assert pane_launch.default_cli() == "codex"


# ----------------------------------------------------------- lead visibility


def test_lead_health_note_and_turn_context_visibility(monkeypatch: pytest.MonkeyPatch) -> None:
    now = time.time()
    sh.get_seat_health().record_failure(
        "claude-api", "claude:default", "You've hit your 5-hour limit; resets in 2 hours"
    )
    ranked = rank_coding_agents(
        installed={"claude": True, "codex": True},
        usage_by_cli={},
        memory_prefs={},
        auth_by_cli={
            "claude": ProviderAuth(AUTH_SUBSCRIPTION, ("claude:default",), "claude:default", 1),
            "codex": ProviderAuth(AUTH_SUBSCRIPTION, ("codex:default",), "codex:default", 1),
        },
        now=now,
    )
    note = coding_agents_health_note(ranked=ranked)
    assert "Auto-pick default: Codex (subscription)" in note
    assert "Healthy: Codex (subscription)" in note
    assert "Limited/unavailable: Claude Code" in note
    assert "quota_exhausted" in note
    assert coding_agents_health_note(ranked=[]) == ""

    # Lead turn gets the health note in _build_turn_context (not cached system prompt).
    monkeypatch.setattr(
        default_selection, "coding_agents_health_note", lambda **kwargs: note
    )
    m = BrainManager.__new__(BrainManager)
    m._soul = None
    m._user_profile = None
    m._people = None
    m._core_memory = None
    m._system_prompt_extra = ""
    m._memory_context_suffix = ""
    m._reply_language = "auto"
    m._active_turn_identity = None
    cfg = load_config()
    cfg.performance.cache_optimized_prompt = True
    m._config = cfg
    m._upcoming_block = lambda: ""  # type: ignore[method-assign]
    m._agentic_focus_block = lambda: ""  # type: ignore[method-assign]

    # Non-lead turn omits the coding-agent health block.
    assert "[Coding agents, live]" not in m._build_turn_context()
    token = LEAD_TURN.set(True)
    try:
        assert "[Coding agents, live]" not in m._build_system_prompt()
        ctx = m._build_turn_context()
        assert "[Coding agents, live]" in ctx
        assert "Auto-pick default: Codex" in ctx
        assert "Claude Code" in ctx
    finally:
        LEAD_TURN.reset(token)


def test_select_default_coding_agent_falls_back_cleanly_when_empty() -> None:
    picked = select_default_coding_agent(installed={}, fallback_cli=None, chat_only=True)
    assert picked is None


def test_a_plan_on_another_clis_binary_needs_its_own_key(monkeypatch) -> None:
    """That binary being installed or signed in says nothing about the plan."""
    monkeypatch.setattr("dodaios.workspace.agents.glm_spawn_env", lambda: None)
    assert default_selection.login_state("glm") == default_selection.LOGIN_NEEDED
    monkeypatch.setattr("dodaios.workspace.agents.glm_spawn_env", lambda: {"K": "v"})
    assert default_selection.login_state("glm") == default_selection.LOGIN_READY
