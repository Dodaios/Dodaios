"""End-to-end cross-module integration suite for live voice, routing, accounts, and web API.

Exercises real module boundaries (with only external network/OS process edges stubbed):
1. LiveTools + RealtimeToolBridge + BrainSupervisorToolGateway + ToolExecutor
   for ``search_web``, ``run-skill``, ``delegate``, and ``media_control``.
2. Ordinary YouTube routing to Chrome Profile 20 (``visuals.marketings@gmail.com``)
   without YouTube Music fallback, across both ``LiveTools`` and ``RealtimeToolBridge``.
3. ``AccountRegistry`` 5-account isolation, Chrome ``Local State`` profile discovery,
   1-to-1 agent bindings, and ``TokenStore`` account scoping.
4. ``offer_connect`` -> ``AgentChatService.submit_credential`` -> ``ConnectResume``
   single-resume flow with sanitized task context.
5. ``WorkflowRunner`` + ``WorkflowStore`` + ``ToolExecutor`` account & agent scoping.
6. FastAPI ``TestClient`` integration against ``WebServer`` endpoints:
   ``/api/health``, ``/api/accounts``, ``/api/accounts/chrome-profiles``,
   ``/api/workflows``, ``/api/skills``, ``/api/voice/status``,
   ``/api/brain/status``, ``/api/plugins``, and ``/``.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

import pytest
from fastapi.testclient import TestClient

from dodaios.accounts import (
    APPROVED_ACCOUNT_EMAILS,
    AccountRegistry,
    account_id_for_email,
    remember_session_account,
)
from dodaios.agent_chat import connect_resume
from dodaios.agent_chat.approval_bridge import approval_ref
from dodaios.agent_chat.connect_resume import ConnectResume, resume_prompt
from dodaios.agent_chat.credential_requests import PLUGIN
from dodaios.agent_chat.delegation_wait import is_continuation_prompt
from dodaios.agent_chat.service import AgentChatService, SessionBusy, _Running
from dodaios.agent_chat.store import AgentChatStore
from dodaios.brain.delegate_tool import DelegateTool
from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
from dodaios.core import runtime_refs
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig, SafetyConfig
from dodaios.core.events import VoiceBootStatus
from dodaios.core.music_service import forget_connected_music_services
from dodaios.core.plugin_token_store import (
    InMemoryBackend,
    Tokens,
    TokenStore,
    active_token_account,
)
from dodaios.core.protocols import ToolResult
from dodaios.live import google_access
from dodaios.live.state import LiveLedger
from dodaios.live.tools import LiveTools
from dodaios.platform import chromium_profile as cp
from dodaios.platform import open_path as op
from dodaios.platform.media_session import MediaSessionCapability, NowPlaying
from dodaios.plugins.tool import open_app as oa
from dodaios.plugins.tool.app_resolver import LaunchTarget
from dodaios.plugins.tool.media_control import MediaControlTool
from dodaios.plugins.tool.run_skill import RunSkillTool
from dodaios.plugins.tool.search_backends import SearchOutcome
from dodaios.plugins.tool.search_web import SearchWebTool
from dodaios.plugins.tool.youtube_music_rest import YouTubeMusicRestTool
from dodaios.realtime.tools import RealtimeToolBridge
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor
from dodaios.skills.registry import SkillRegistry
from dodaios.skills.runner import SkillRunner
from dodaios.skills.skill_context import SkillContext, set_skill_context, try_get_skill_context
from dodaios.society import connect_tool
from dodaios.society import runtime as society_runtime
from dodaios.society.connect_offer import offer_connect
from dodaios.society.connect_tool import Target
from dodaios.ui.web.server import WebServer
from dodaios.workflows import WorkflowRunner, WorkflowStore
from dodaios.workflows.schema import ManualTrigger, SpeakStep, ToolCallStep, WorkflowDef

VISUALS_EMAIL = APPROVED_ACCOUNT_EMAILS[4]  # visuals.marketings@gmail.com


# ---------------------------------------------------------------------------
# Helpers for real media, search, skills, and Chrome profile stubs
# ---------------------------------------------------------------------------


class _FakeMediaController:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []
        self._entry = NowPlaying(
            title="Ambient Coding Mix",
            artist="Lofi Radio",
            album="Focus",
            app="Google Chrome",
            status="playing",
            is_browser=True,
            can_play=True,
            can_pause=True,
        )

    async def capability(self) -> MediaSessionCapability:
        return MediaSessionCapability(can_read=True, can_control=True, backend="winrt-fake")

    async def now_playing(self, query: str | None = None) -> NowPlaying:
        self.calls.append(("now_playing", query))
        return self._entry

    async def list_sessions(self, query: str | None = None) -> list[NowPlaying]:
        self.calls.append(("list_sessions", query))
        return [self._entry]

    async def pause(self, query: str | None = None) -> bool:
        self.calls.append(("pause", query))
        self._entry = replace(self._entry, status="paused")
        return True

    async def play(self, query: str | None = None) -> bool:
        self.calls.append(("play", query))
        self._entry = replace(self._entry, status="playing")
        return True


def _write_test_skill(skills_root: Path, slug: str = "daily-digest") -> None:
    skill_dir = skills_root / slug
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\n"
        f"name: {slug}\n"
        f"description: Summarize daily items and run checklist.\n"
        f"triggers:\n"
        f"  - type: voice\n"
        f"    pattern: daily digest\n"
        f"---\n"
        f"# Daily Digest\n"
        f"Collect updates for {{{{ task | default('general') }}}}.\n",
        encoding="utf-8",
    )


def _write_chrome_local_state(user_data: Path) -> None:
    user_data.mkdir(parents=True, exist_ok=True)
    (user_data / "Local State").write_text(
        json.dumps(
            {
                "profile": {
                    "last_used": "Profile 1",
                    "info_cache": {
                        "Profile 1": {
                            "name": "Demo",
                            "gaia_name": "Demo",
                            "user_name": APPROVED_ACCOUNT_EMAILS[0],
                            "active_time": 100.0,
                        },
                        "Profile 2": {
                            "name": "Alex",
                            "gaia_name": "Alex",
                            "user_name": APPROVED_ACCOUNT_EMAILS[1],
                            "active_time": 200.0,
                        },
                        "Profile 20": {
                            "name": "Visuals",
                            "gaia_name": "Visuals Marketing",
                            "user_name": VISUALS_EMAIL,
                            "active_time": 500.0,
                        },
                        "Profile 99": {
                            "name": "Ephemeral Guest",
                            "user_name": "guest@example.com",
                            "is_ephemeral": True,
                        },
                        "Profile 100": {
                            "name": "External",
                            "user_name": "stranger@example.com",
                            "active_time": 50.0,
                        },
                    },
                }
            }
        ),
        encoding="utf-8",
    )


def _wire_chrome_spawn_stubs(
    monkeypatch: pytest.MonkeyPatch,
    *,
    user_data: Path,
    spawned: list[list[str]],
) -> None:
    chrome_exe = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    monkeypatch.setattr(oa, "detect_platform", lambda: "win32")
    monkeypatch.setattr(cp, "detect_platform", lambda: "win32")
    monkeypatch.setattr(cp, "chrome_user_data_dir", lambda _env=None: user_data)
    monkeypatch.setattr(oa.window_state, "raise_after_launch", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(oa.window_state, "find_chrome_profile_picker_window", lambda: None)
    monkeypatch.setattr(
        oa,
        "resolve_app_launch_target",
        lambda _n: LaunchTarget("executable", chrome_exe),
    )
    monkeypatch.setattr(op, "detect_capabilities", lambda: SimpleNamespace(display_present=True))
    monkeypatch.setattr(op, "detect_platform", lambda: "win32")
    monkeypatch.setattr(op, "_windows_browser_candidates", lambda: [chrome_exe])
    monkeypatch.setattr(op, "_windows_default_browser_profile", lambda: None)
    monkeypatch.setattr(
        op.subprocess,
        "Popen",
        lambda argv, **_kw: spawned.append(list(argv)),
    )
    monkeypatch.setattr(op, "configured_chrome_profile", lambda: None)
    monkeypatch.setattr(oa, "configured_chrome_profile", lambda: None)
    monkeypatch.setattr(
        oa.OpenAppTool,
        "_spawn_detached",
        staticmethod(lambda argv, **_kw: spawned.append(list(argv))),
    )
    monkeypatch.setattr(
        oa,
        "_resolve_youtube_watch_url_sync",
        lambda _url: "https://www.youtube.com/watch?v=jfKfPfyJRdk",
    )
    monkeypatch.setattr(
        "dodaios.platform.media_session.make_media_session_controller",
        lambda: _FakeMediaController(),
    )


# ---------------------------------------------------------------------------
# 1. LiveTools + RealtimeToolBridge + SupervisorToolGateway capability parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_live_and_realtime_bridge_execute_parity_tools_via_gateway(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LiveTools and RealtimeToolBridge execute search_web, run-skill, delegate, and media_control
    through a real BrainSupervisorToolGateway and ToolExecutor."""
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)

    skills_root = tmp_path / "skills"
    _write_test_skill(skills_root, "daily-digest")
    skill_reg = SkillRegistry(root=skills_root)
    skill_reg.reload_sync()
    prev_skill_ctx = try_get_skill_context()
    set_skill_context(SkillContext(registry=skill_reg, runner=SkillRunner(skill_reg)))

    async def _fake_run_search(query: str, max_results: int = 5, **_kw: Any) -> SearchOutcome:
        return SearchOutcome(
            status="ok",
            results=[
                {
                    "title": f"Result for {query}",
                    "url": "https://example.com/news",
                    "snippet": "Verified live integration search result.",
                }
            ][:max_results],
            backend="ddg-fake",
        )

    monkeypatch.setattr("dodaios.plugins.tool.search_web.run_search", _fake_run_search)

    media_ctrl = _FakeMediaController()
    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    search_tool = SearchWebTool()
    skill_tool = RunSkillTool(bus=bus)
    media_tool = MediaControlTool(media=media_ctrl)

    base_tools: dict[str, Any] = {
        search_tool.name: search_tool,
        skill_tool.name: skill_tool,
        media_tool.name: media_tool,
    }
    delegate_tool = DelegateTool(lambda: base_tools, store_resolver=lambda: None)
    manager = SimpleNamespace(
        _tools={**base_tools, delegate_tool.name: delegate_tool},
        _tool_executor=executor,
        _config=SimpleNamespace(computer_use=SimpleNamespace(enabled=False)),
    )
    gateway = BrainSupervisorToolGateway(manager)
    ledger = LiveLedger(":memory:")
    live_tools = LiveTools(gateway, ledger, "voice:e2e-parity", language="en", backend_model="")
    bridge = RealtimeToolBridge(gateway=gateway, language="en", session_id="voice:e2e-parity")
    mcp_bridge = RealtimeToolBridge(
        gateway=gateway,
        language="en",
        interactive_approval_ref="voice:e2e-mcp",
    )

    try:
        # Both surfaces expose the parity tools
        voice_names = {d.name for d in gateway.voice_catalog()}
        assert {"search_web", "run-skill", "delegate", "media_control", "open_app"} <= voice_names

        live_decls = live_tools.declarations(defer_catalog=False)
        live_names = {d["name"] for d in live_decls}
        assert {"search_web", "media_control", "delegate"} <= live_names
        assert any("run_skill" in name for name in live_names)

        bridge_names = {d["name"] for d in bridge.declarations}
        assert {"search_web", "media_control", "delegate"} <= bridge_names
        assert any("run_skill" in name for name in bridge_names)

        mcp_names = {d["name"] for d in mcp_bridge.declarations}
        assert {"search_web", "media_control", "delegate"} <= mcp_names

        # --- LiveTools end-to-end execution ---
        live_tools.user_text = "Search the web for latest Python release"
        r_search = await live_tools.execute(
            "lt-search", "search_web", {"query": "latest Python release"}, 0
        )
        assert r_search["success"] is True, r_search
        assert r_search["output"]["results"][0]["title"] == "Result for latest Python release"

        live_tools.user_text = "Run the daily-digest skill"
        r_skill = await live_tools.execute(
            "lt-skill", "run-skill", {"skill_name": "daily-digest", "args": {"task": "inbox"}}, 0
        )
        assert r_skill["success"] is True, r_skill
        assert "Collect updates for inbox" in r_skill["output"]["instructions"]

        live_tools.user_text = "Delegate daily-digest skill to summarize updates"
        r_delegate = await live_tools.execute(
            "lt-del",
            "delegate",
            {"target": "skill:daily-digest", "task": "summarize updates"},
            0,
        )
        assert r_delegate["success"] is True, r_delegate
        assert r_delegate["output"]["state"] == "done"
        assert r_delegate["output"]["job_id"]

        live_tools.user_text = "Pause the music"
        r_media = await live_tools.execute(
            "lt-media", "media_control", {"action": "pause", "target": "chrome"}, 0
        )
        assert r_media["success"] is True, r_media
        assert ("pause", "chrome") in media_ctrl.calls

        # --- RealtimeToolBridge end-to-end execution ---
        await bridge.handle_user_transcript("Search the web for Dodaios status")
        rt_name, rt_search = await bridge.execute(
            wire_name="search_web", arguments={"query": "Dodaios status"}
        )
        assert rt_name == "search_web"
        assert rt_search["success"] is True, rt_search
        assert rt_search["output"]["results"][0]["title"] == "Result for Dodaios status"

        await bridge.handle_user_transcript("Run the daily-digest skill")
        rt_name, rt_skill = await bridge.execute(
            wire_name="run_skill", arguments={"skill_name": "daily-digest", "args": {"task": "rt"}}
        )
        assert rt_name == "run-skill"
        assert rt_skill["success"] is True, rt_skill
        assert "Collect updates for rt" in rt_skill["output"]["instructions"]

        await bridge.handle_user_transcript("Run my daily-digest skill now")
        rt_name, rt_delegate = await bridge.execute(
            wire_name="delegate",
            arguments={"target": "skill:daily-digest", "task": "realtime delegation"},
        )
        assert rt_name == "delegate"
        assert rt_delegate["success"] is True, rt_delegate
        assert rt_delegate["output"]["state"] == "done"

        await bridge.handle_user_transcript("What is playing right now?")
        rt_name, rt_media = await bridge.execute(
            wire_name="media_control", arguments={"action": "now_playing"}
        )
        assert rt_name == "media_control"
        assert rt_media["success"] is True, rt_media
        assert ("now_playing", None) in media_ctrl.calls

        # Interactive MCP bridge (voice_catalog) also executes delegate cleanly
        _, mcp_del = await mcp_bridge.execute_client_tool(
            "delegate",
            {"target": "skill:daily-digest", "task": "mcp bridge"},
            client_prompt="Run my daily-digest skill now",
        )
        assert mcp_del["success"] is True, mcp_del
    finally:
        set_skill_context(prev_skill_ctx)
        await mcp_bridge.close()
        await bridge.close()
        await live_tools.close()
        ledger.close()


# ---------------------------------------------------------------------------
# 2. Ordinary YouTube routing -> Chrome Profile 20 (visuals), no YT Music fallback
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ordinary_youtube_routes_to_chrome_profile_20_without_ytmusic_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even when YouTube Music is connected & preferred, ordinary YouTube requests
    route via LiveTools and RealtimeToolBridge to Chrome Profile 20 (visuals) and
    never fall back to YouTubeMusicRestTool."""
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    forget_connected_music_services()
    monkeypatch.setattr(
        "dodaios.core.music_service.connected_music_services",
        lambda **_kw: ("youtube_music",),
    )
    monkeypatch.setattr(
        "dodaios.core.music_service.preferred_music_service",
        lambda: "youtube_music",
    )

    user_data = tmp_path / "User Data"
    _write_chrome_local_state(user_data)

    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(
        APPROVED_ACCOUNT_EMAILS[0], profile_dir="Profile 1", profile_name="Demo"
    )
    reg.bind_chrome_profile(VISUALS_EMAIL, profile_dir="Profile 20", profile_name="Visuals")
    google_access.bind_voice_account(APPROVED_ACCOUNT_EMAILS[0], registry=reg)
    google_access.bind_voice_account(VISUALS_EMAIL, session_id="voice:visuals-yt", registry=reg)

    spawned: list[list[str]] = []
    _wire_chrome_spawn_stubs(monkeypatch, user_data=user_data, spawned=spawned)

    yt_music_calls: list[dict[str, Any]] = []

    class _TrackedYouTubeMusicTool(YouTubeMusicRestTool):
        async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
            yt_music_calls.append({"args": dict(args), "config": dict(ctx.config)})
            return ToolResult(
                success=True,
                output={"action": args.get("action"), "service": "youtube_music"},
            )

    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    yt_tool = _TrackedYouTubeMusicTool()
    open_app_tool = oa.OpenAppTool()
    manager = SimpleNamespace(
        _tools={yt_tool.name: yt_tool, open_app_tool.name: open_app_tool},
        _tool_executor=executor,
        _config=SimpleNamespace(computer_use=SimpleNamespace(enabled=False)),
    )
    gateway = BrainSupervisorToolGateway(manager)
    ledger = LiveLedger(":memory:")
    live_tools = LiveTools(gateway, ledger, "voice:visuals-yt", language="en", backend_model="")
    bridge = RealtimeToolBridge(gateway=gateway, language="en", session_id="voice:visuals-yt")

    try:
        # Path A: LiveTools ordinary YouTube request -> Chrome Profile 20, zero YT Music calls
        live_tools.user_text = "open youtube and play lo-fi beats"
        r_live = await live_tools.execute(
            "call-yt-live",
            "youtube_music",
            {"action": "play", "query": "lo-fi beats"},
            0,
        )
        assert r_live["success"] is True, r_live
        assert len(spawned) == 1
        assert "--profile-directory=Profile 20" in spawned[0]
        assert any("youtube.com/watch?v=jfKfPfyJRdk" in arg for arg in spawned[0])
        assert yt_music_calls == []

        # Path B: RealtimeToolBridge ordinary YouTube -> Chrome Profile 20, zero YT Music calls
        await bridge.handle_user_transcript("open youtube and search for ambient coding")
        rt_name, r_rt = await bridge.execute(
            wire_name="youtube_music",
            arguments={"action": "search", "query": "ambient coding"},
        )
        assert rt_name == "open_app"
        assert r_rt["success"] is True, r_rt
        assert len(spawned) == 2
        assert "--profile-directory=Profile 20" in spawned[1]
        assert any("youtube.com/results?search_query=ambient+coding" in arg for arg in spawned[1])
        assert yt_music_calls == []

        # Path C: Explicit "youtube music" stays on YouTube Music (no hijacking)
        await bridge.handle_user_transcript("play chillhop on youtube music")
        rt_name_ytm, r_ytm = await bridge.execute(
            wire_name="youtube_music",
            arguments={"action": "play", "query": "chillhop"},
        )
        assert rt_name_ytm == "youtube_music"
        assert r_ytm["success"] is True
        assert len(yt_music_calls) == 1
        assert yt_music_calls[0]["config"].get("account_email") == VISUALS_EMAIL
        assert yt_music_calls[0]["config"].get("chrome_profile_dir") == "Profile 20"
    finally:
        forget_connected_music_services()
        remember_session_account("voice:visuals-yt", None)
        await bridge.close()
        await live_tools.close()
        ledger.close()


# ---------------------------------------------------------------------------
# 3. AccountRegistry 5-account isolation and Chrome profile discovery
# ---------------------------------------------------------------------------


def test_account_registry_five_account_isolation_and_chrome_discovery(tmp_path: Path) -> None:
    """All 5 approved accounts stay strictly isolated across Chrome profile discovery,
    agent bindings, voice/chat sessions, and TokenStore scopes."""
    user_data = tmp_path / "User Data"
    _write_chrome_local_state(user_data)

    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    accounts = reg.list_accounts()
    assert len(accounts) == 5
    assert [a["email"] for a in accounts] == list(APPROVED_ACCOUNT_EMAILS)

    discovered = reg.match_chrome_profiles(user_data=user_data, auto_bind_exact_email=True)
    assert discovered["available"] is True
    assert discovered["metadata_only"] is True
    dirs = {p["directory"] for p in discovered["profiles"]}
    assert {"Profile 1", "Profile 2", "Profile 20"} <= dirs
    assert "Profile 99" not in dirs  # ephemeral omitted

    # Exact email auto-bind populates approved accounts and ignores strangers
    assert reg.get_account(VISUALS_EMAIL)["chrome_profile_dir"] == "Profile 20"
    assert reg.get_account(APPROVED_ACCOUNT_EMAILS[0])["chrome_profile_dir"] == "Profile 1"
    assert reg.get_account(APPROVED_ACCOUNT_EMAILS[1])["chrome_profile_dir"] == "Profile 2"
    assert reg.get_account(APPROVED_ACCOUNT_EMAILS[2])["chrome_profile_dir"] is None
    assert reg.get_account(APPROVED_ACCOUNT_EMAILS[3])["chrome_profile_dir"] is None

    # Strict 1-to-1 agent isolation across all 5 accounts
    for idx, email in enumerate(APPROVED_ACCOUNT_EMAILS):
        agent_id = f"agent-slot-{idx}"
        reg.bind_agent_account(agent_id, email)
        ctx = reg.resolve_agent_account_context(agent_id)
        assert ctx.account_email == email
        assert ctx.account_id == account_id_for_email(email)

    # Rebinding agent-slot-0 to VISUALS_EMAIL must clear VISUALS_EMAIL's old agent (agent-slot-4)
    reg.bind_agent_account("agent-slot-0", VISUALS_EMAIL)
    assert reg.resolve_agent_account_context("agent-slot-0").account_email == VISUALS_EMAIL
    assert reg.resolve_agent_account_context("agent-slot-0").chrome_profile_dir == "Profile 20"
    assert reg.resolve_agent_account_context("agent-slot-4").account_email is None

    # Unapproved account rejected
    with pytest.raises(ValueError, match="approved"):
        reg.bind_voice_account("stranger@example.com")

    # TokenStore per-account isolation across all 5 accounts
    store = TokenStore(InMemoryBackend())
    for idx, email in enumerate(APPROVED_ACCOUNT_EMAILS):
        store.save("gmail", Tokens(access=f"tok-{idx}"), account=email)

    for idx, email in enumerate(APPROVED_ACCOUNT_EMAILS):
        with google_access.voice_token_scope(email, registry=reg) as vctx:
            assert vctx.account_email == email
            loaded = store.load("gmail")
            assert loaded is not None and loaded.access == f"tok-{idx}"
    assert active_token_account() is None

    summary = reg.wizard_summary()
    assert summary["total_approved"] == 5
    dumped = json.dumps(summary).lower()
    for secret_word in ("access_token", "refresh_token", "password", "tok-0"):
        assert secret_word not in dumped


# ---------------------------------------------------------------------------
# 4. connect_resume single-resume flow
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_connect_resume_end_to_end_single_resume_flow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """offer_connect -> submit_credential('connected') -> ConnectResume resumes
    the original request strictly once after the active turn finishes."""
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    monkeypatch.setattr(connect_resume, "_POLL_S", 0.01)

    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(VISUALS_EMAIL, profile_dir="Profile 20")

    session_id = "lead-connect-e2e"
    request_text = "Check my unread Gmail messages"
    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "Dodaios")
    svc.store.create_session(
        provider="fakeprov",
        model="m",
        effort="high",
        cwd=str(tmp_path),
        session_id=session_id,
        surface="jarvis",
    )
    svc.store.append_event(
        session_id,
        {"kind": "user_message", "payload": {"text": request_text, "typed": request_text}},
    )
    svc.store.append_event(session_id, {"kind": "turn_started", "payload": {"turn_id": "turn-1"}})

    run = _Running("turn-1", asyncio.Event())
    run.task = asyncio.create_task(asyncio.sleep(3600))
    svc._running[session_id] = run  # noqa: SLF001

    sent: list[dict[str, Any]] = []

    async def _send(sid: str, text: str, **kwargs: Any) -> str:
        if svc.is_running(sid):
            raise SessionBusy(sid)
        sent.append({"session_id": sid, "text": text, **kwargs})
        return "turn-2"

    svc.send = _send  # type: ignore[method-assign]

    connected = {"gmail": False}
    monkeypatch.setattr(
        connect_tool,
        "resolve_target",
        lambda kind, raw: Target(kind, raw, "Gmail", connected.get(raw, False))
        if kind == PLUGIN
        else None,
    )
    runtime = SimpleNamespace(
        chat_service=lambda: svc,
        cached_agent=lambda agent_id: SimpleNamespace(name=agent_id.title()),
    )
    monkeypatch.setattr(society_runtime, "current_runtime", lambda: runtime)

    try:
        card_res = await offer_connect(
            "gmail",
            ToolResult(success=False, output=None, error="Gmail is not connected."),
            {
                "approval_surface": "interactive",
                "approval_ref": approval_ref(session_id),
                "account_email": VISUALS_EMAIL,
            },
            tool_args={"query": "is:unread", "access_token": "SECRET_TOKEN"},
        )
        assert card_res.output["status"] == "connect_card"
        req_id = card_res.output["request_id"]

        # Simulate user completing OAuth sign-in & verification, plus a duplicate UI event
        connected["gmail"] = True
        reg.update_service_status(
            VISUALS_EMAIL,
            "gmail",
            status="verified",
            verified_email=VISUALS_EMAIL,
        )
        assert await svc.submit_credential(
            session_id,
            req_id,
            json.dumps({"status": "connected", "account_email": VISUALS_EMAIL}),
        )
        assert await svc.submit_credential(session_id, req_id, "connected")

        # While turn-1 is still running, ConnectResume must wait
        await asyncio.sleep(0.05)
        assert sent == []

        # End turn-1 and wait for ConnectResume to fire
        run.task.cancel()
        await asyncio.gather(run.task, return_exceptions=True)

        resume: ConnectResume = svc._connect_resume  # noqa: SLF001
        if resume._tasks:  # noqa: SLF001
            await asyncio.wait_for(asyncio.gather(*list(resume._tasks)), timeout=5.0)

        assert len(sent) == 1
        resumed = sent[0]
        assert resumed["session_id"] == session_id
        assert resumed["background_result"] is True
        assert resumed["display_text"] == request_text
        assert is_continuation_prompt(resumed["text"])
        assert f"Verified account: {VISUALS_EMAIL}" in resumed["text"]
        assert "Paused tool: gmail" in resumed["text"]
        assert "SECRET_TOKEN" not in resumed["text"]
        assert resumed["text"].endswith(f"Original user request:\n{request_text}")
        assert "Gmail" in resume_prompt("Gmail", request_text)
    finally:
        remember_session_account(session_id, None)
        run.task.cancel()


# ---------------------------------------------------------------------------
# 5. WorkflowRunner account scoping
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_workflow_runner_account_and_agent_scoping_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """WorkflowRunner resolves account_email / agent_id -> chrome_profile_dir and
    isolates TokenStore scope inside ToolExecutor."""
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)

    acct_a = APPROVED_ACCOUNT_EMAILS[0]
    acct_b = VISUALS_EMAIL
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(acct_a, profile_dir="Profile 1")
    reg.bind_chrome_profile(acct_b, profile_dir="Profile 20")
    reg.bind_agent_account("agent-visuals", acct_b)

    store = TokenStore(InMemoryBackend())
    store.save("gmail", Tokens(access="wf-tok-a"), account=acct_a)
    store.save("gmail", Tokens(access="wf-tok-b"), account=acct_b)

    observed: list[dict[str, Any]] = []

    class _ScopedProbeTool:
        name = "scoped_probe"
        description = "Inspect active account, Chrome profile, and TokenStore scope."
        risk_tier: Literal["safe", "monitor", "ask", "block"] = "safe"
        schema: dict[str, Any] = {
            "type": "object",
            "properties": {"tag": {"type": "string"}},
        }

        async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
            tok = store.load("gmail")
            entry = {
                "tag": args.get("tag"),
                "account_email": ctx.config.get("account_email"),
                "chrome_profile_dir": ctx.config.get("chrome_profile_dir"),
                "agent_id": ctx.config.get("agent_id"),
                "token": tok.access if tok else None,
            }
            observed.append(entry)
            return ToolResult(success=True, output=entry)

    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    wf_store = WorkflowStore(tmp_path / "workflows.sqlite")
    await wf_store.init()
    try:
        runner = WorkflowRunner(
            store=wf_store,
            bus=bus,
            tool_registry={"scoped_probe": _ScopedProbeTool()},
            tool_executor=executor,
        )

        wf_a = WorkflowDef(
            name="Account A Workflow",
            trigger=ManualTrigger(),
            steps=(ToolCallStep(tool_name="scoped_probe", args={"tag": "{{input.label}}"}),),
            account_email=acct_a,
        )
        wf_b = WorkflowDef(
            name="Visuals Agent Workflow",
            trigger=ManualTrigger(),
            steps=(ToolCallStep(tool_name="scoped_probe", args={"tag": "{{input.label}}"}),),
            agent_id="agent-visuals",
        )
        wid_a = await wf_store.upsert_workflow(wf_a)
        wid_b = await wf_store.upsert_workflow(wf_b)

        run_a = await runner.trigger(wid_a, input_data={"label": "alpha"})
        run_b = await runner.trigger(wid_b, input_data={"label": "beta"})

        for rid in (run_a, run_b):
            for _ in range(150):
                await asyncio.sleep(0.01)
                row = await wf_store.get_run(rid)
                if row and row["state"] in ("completed", "failed"):
                    assert row["state"] == "completed", row
                    break
            else:
                pytest.fail(f"Workflow run {rid} did not finish")

        by_tag = {item["tag"]: item for item in observed}
        assert by_tag["alpha"] == {
            "tag": "alpha",
            "account_email": acct_a,
            "chrome_profile_dir": "Profile 1",
            "agent_id": None,
            "token": "wf-tok-a",
        }
        assert by_tag["beta"] == {
            "tag": "beta",
            "account_email": acct_b,
            "chrome_profile_dir": "Profile 20",
            "agent_id": "agent-visuals",
            "token": "wf-tok-b",
        }
        assert active_token_account() is None
    finally:
        await wf_store.close()


# ---------------------------------------------------------------------------
# 6. FastAPI TestClient endpoints
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fastapi_endpoints_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise live WebServer FastAPI routes end-to-end with zero 5xx errors."""
    monkeypatch.delenv("JARVIS_VOICE", raising=False)
    monkeypatch.setattr(runtime_refs, "_WEB_APP", [])

    data_dir = tmp_path / "data"
    user_dir = tmp_path / "user_data"
    skills_dir = user_dir / "skills"
    _write_test_skill(skills_dir, "e2e-skill")
    user_data = tmp_path / "User Data"
    _write_chrome_local_state(user_data)

    monkeypatch.setattr("dodaios.core.config.DATA_DIR", data_dir)
    monkeypatch.setattr("dodaios.core.paths.user_data_dir", lambda: user_dir)
    monkeypatch.setattr("dodaios.core.paths.user_skills_dir", lambda: skills_dir)
    monkeypatch.setattr("dodaios.skills.bootstrap.ensure_user_skills_dir", lambda: skills_dir)
    monkeypatch.setattr("dodaios.accounts.registry.discover_chrome_profiles",
                        lambda **_kw: cp.discover_chrome_profiles(user_data=user_data))

    cfg = JarvisConfig()
    cfg.memory.data_dir = str(data_dir)
    cfg.ui.dev_mode = False

    bus = EventBus()
    server = WebServer(cfg, bus=bus)
    server.app.state.skill_registry.reload_sync()

    wf_store = WorkflowStore(tmp_path / "web_workflows.sqlite")
    await wf_store.init()
    wf_runner = WorkflowRunner(store=wf_store, bus=bus)
    server.app.state.workflow_store = wf_store
    server.app.state.workflow_runner = wf_runner

    try:
        with TestClient(server.app) as client:
            # /api/health
            r_health = client.get("/api/health")
            assert r_health.status_code == 200
            assert r_health.json()["ok"] is True

            # /api/accounts & /api/accounts/chrome-profiles
            r_accounts = client.get("/api/accounts")
            assert r_accounts.status_code == 200
            acc_payload = r_accounts.json()
            assert len(acc_payload["accounts"]) == 5
            assert acc_payload["approved_emails"] == list(APPROVED_ACCOUNT_EMAILS)

            r_profiles = client.get("/api/accounts/chrome-profiles?auto_bind=true")
            assert r_profiles.status_code == 200
            prof_payload = r_profiles.json()
            assert prof_payload["metadata_only"] is True
            matched = {p["matched_account_email"]: p["directory"] for p in prof_payload["profiles"]}
            assert matched.get(VISUALS_EMAIL) == "Profile 20"

            # /api/workflows (list + create)
            r_wf_empty = client.get("/api/workflows")
            assert r_wf_empty.status_code == 200
            assert r_wf_empty.json()["workflows"] == []

            wf_def = WorkflowDef(
                name="API E2E Workflow",
                trigger=ManualTrigger(),
                steps=(SpeakStep(text="hello"),),
                account_email=VISUALS_EMAIL,
            )
            r_wf_create = client.post("/api/workflows", json=wf_def.model_dump(mode="json"))
            assert r_wf_create.status_code == 201, r_wf_create.text
            r_wf_list = client.get("/api/workflows")
            assert r_wf_list.status_code == 200
            assert len(r_wf_list.json()["workflows"]) == 1
            assert r_wf_list.json()["workflows"][0]["account_email"] == VISUALS_EMAIL

            # /api/skills
            r_skills = client.get("/api/skills")
            assert r_skills.status_code == 200
            skill_names = {s["name"] for s in r_skills.json()["skills"]}
            assert "e2e-skill" in skill_names

            # /api/voice/status (follows VoiceBootStatus bus event)
            r_voice_init = client.get("/api/voice/status")
            assert r_voice_init.status_code == 200
            assert r_voice_init.json()["ready"] is False
            await bus.publish(VoiceBootStatus(ready=True, detail="listening"))
            r_voice_ready = client.get("/api/voice/status")
            assert r_voice_ready.status_code == 200
            assert r_voice_ready.json() == {"ready": True}

            # /api/brain/status
            r_brain = client.get("/api/brain/status")
            assert r_brain.status_code == 200
            brain_json = r_brain.json()
            assert "provider" in brain_json and "model" in brain_json

            # /api/plugins
            r_plugins = client.get("/api/plugins")
            assert r_plugins.status_code == 200
            assert isinstance(r_plugins.json(), dict)

            # / (SPA root or holding page)
            r_root = client.get("/")
            assert r_root.status_code == 200
            assert "text/html" in r_root.headers.get("content-type", "")
    finally:
        await wf_store.close()
