"""Unit tests for 5-account voice & chat binding, Chrome isolation, and verification."""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any, Literal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.accounts import (
    APPROVED_ACCOUNT_EMAILS,
    AccountConnectManager,
    AccountRegistry,
    account_id_for_email,
    remember_session_account,
    resolve_approved_email,
    session_account_for,
)
from dodaios.core.bus import EventBus
from dodaios.core.plugin_token_store import InMemoryBackend, Tokens, TokenStore
from dodaios.core.protocols import ToolResult
from dodaios.google_cli.auth_service import GoogleCliAuthService, GoogleCliAuthStatus
from dodaios.live import google_access
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator, SafetyConfig
from dodaios.safety.tool_executor import ToolExecutor
from dodaios.ui.web.accounts_routes import router as accounts_router


def _assert_secret_free(payload: Any) -> None:
    text = json.dumps(payload, sort_keys=True).lower()
    for forbidden in (
        "access_token",
        "refresh_token",
        "cookie",
        "password",
        "authorization",
        "bearer ",
        "secret",
    ):
        assert forbidden not in text


def test_resolve_approved_email_and_registry_voice_chat_persistence(tmp_path: Path) -> None:
    acct_a = APPROVED_ACCOUNT_EMAILS[0]
    acct_b = APPROVED_ACCOUNT_EMAILS[1]
    id_b = account_id_for_email(acct_b)

    assert resolve_approved_email(acct_a.upper()) == acct_a
    assert resolve_approved_email(id_b) == acct_b
    assert resolve_approved_email("stranger@example.com") is None

    reg_path = tmp_path / "accounts" / "registry.json"
    reg = AccountRegistry(reg_path)
    reg.bind_chrome_profile(acct_a, profile_dir="Profile 2", profile_name="Work A")
    reg.bind_chrome_profile(acct_b, profile_dir="Profile 5", profile_name="Work B")

    with pytest.raises(ValueError, match="approved"):
        reg.bind_voice_account("stranger@example.com")

    bound_a = reg.bind_voice_account(acct_a)
    assert bound_a["account_email"] == acct_a
    assert bound_a["chrome_profile_dir"] == "Profile 2"
    assert bound_a["voice_bound"] is True
    assert reg.get_account(acct_a)["voice_bound"] is True
    assert reg.get_account(acct_b)["voice_bound"] is False

    # Rebinding voice to acct_b strictly unbinds acct_a.
    reg.bind_voice_account(id_b)
    assert reg.get_account(acct_a)["voice_bound"] is False
    assert reg.get_account(acct_b)["voice_bound"] is True

    try:
        chat_bind = reg.bind_chat_account("chat-sess-1", acct_a)
        assert chat_bind["account_email"] == acct_a
        assert chat_bind["chrome_profile_dir"] == "Profile 2"
        assert session_account_for("chat-sess-1") == acct_a

        reg.bind_chat_account("chat-sess-2", acct_b)
        assert session_account_for("chat-sess-2") == acct_b

        with pytest.raises(ValueError, match="approved"):
            reg.bind_chat_account("chat-sess-1", "stranger@example.com")
        # Failed bind must not clobber the valid binding.
        assert session_account_for("chat-sess-1") == acct_a

        reloaded = AccountRegistry(reg_path)
        voice_ctx = reloaded.resolve_voice_account_context()
        assert voice_ctx.account_id == id_b
        assert voice_ctx.account_email == acct_b
        assert voice_ctx.chrome_profile_dir == "Profile 5"

        c1 = reloaded.resolve_chat_account_context("chat-sess-1")
        c2 = reloaded.resolve_chat_account_context("chat-sess-2")
        c3 = reloaded.resolve_chat_account_context("chat-sess-unknown")
        assert c1.account_email == acct_a
        assert c1.chrome_profile_dir == "Profile 2"
        assert c2.account_email == acct_b
        assert c2.chrome_profile_dir == "Profile 5"
        assert c3.account_email is None
        assert c3.chrome_profile_dir is None

        summary = reloaded.wizard_summary()
        assert summary["voice_account_id"] == id_b
        assert summary["voice_account_email"] == acct_b
        assert summary["chat_bindings_count"] == 2
        _assert_secret_free(summary)

        # Unbind cleanly.
        reloaded.bind_voice_account(None)
        assert reloaded.resolve_voice_account_context().account_email is None
        reloaded.bind_chat_account("chat-sess-1", None)
        assert session_account_for("chat-sess-1") is None
        assert reloaded.resolve_chat_account_context("chat-sess-1").account_email is None

        raw_text = reg_path.read_text(encoding="utf-8")
        _assert_secret_free(json.loads(raw_text))
    finally:
        remember_session_account("chat-sess-1", None)
        remember_session_account("chat-sess-2", None)


def test_voice_account_resolution_isolation_and_chrome_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acct_a, acct_b, acct_c = (
        APPROVED_ACCOUNT_EMAILS[0],
        APPROVED_ACCOUNT_EMAILS[1],
        APPROVED_ACCOUNT_EMAILS[2],
    )
    user_data = tmp_path / "User Data"
    user_data.mkdir(parents=True)
    (user_data / "Local State").write_text(
        json.dumps(
            {
                "profile": {
                    "last_used": "Default",
                    "info_cache": {
                        "Default": {"name": "Other", "user_name": "other@example.com"},
                        "Profile 3": {"name": "Mahesh", "user_name": acct_c},
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(acct_a, profile_dir="Profile 1", profile_name="A")
    reg.bind_chrome_profile(acct_b, profile_dir="Profile 2", profile_name="B")
    reg.bind_agent_account("agent-alpha", acct_a)
    google_access.bind_voice_account(acct_b, registry=reg)

    try:
        # Global voice binding resolves acct_b.
        ctx_default = google_access.resolve_voice_account(registry=reg, user_data=user_data)
        assert ctx_default.account_email == acct_b
        assert ctx_default.chrome_profile_dir == "Profile 2"

        # Agent-scoped resolution stays strictly isolated
        # (unbound agent never leaks global/sibling).
        ctx_alpha = google_access.resolve_voice_account(
            agent_id="agent-alpha", registry=reg, user_data=user_data
        )
        assert ctx_alpha.account_email == acct_a
        assert ctx_alpha.chrome_profile_dir == "Profile 1"

        ctx_beta = google_access.resolve_voice_account(
            agent_id="agent-beta", registry=reg, user_data=user_data
        )
        assert ctx_beta.account_email is None
        assert ctx_beta.chrome_profile_dir is None

        # Session-scoped voice binding (with "voice:" prefix) overrides global voice account.
        google_access.bind_voice_account(acct_c, session_id="voice:call-42", registry=reg)
        ctx_call = google_access.resolve_voice_account(
            session_id="voice:call-42", registry=reg, user_data=user_data
        )
        assert ctx_call.account_email == acct_c
        # Fallback to metadata-only Local State exact email match (never "Default" last_used).
        assert ctx_call.chrome_profile_dir == "Profile 3"

        opened: list[tuple[str, str | None]] = []
        monkeypatch.setattr(
            google_access,
            "open_url",
            lambda url, *, chrome_profile=None: opened.append((url, chrome_profile)) or True,
        )
        res_open = google_access.open_voice_signin(
            session_id="voice:call-42", registry=reg, user_data=user_data
        )
        assert res_open["opened_by_server"] is True
        assert res_open["chrome_profile_dir"] == "Profile 3"
        assert opened == [("https://gemini.google.com", "Profile 3")]

        # Unbinding session returns empty context instead of leaking acct_b.
        unbound_call = google_access.bind_voice_account(
            None, session_id="voice:call-42", registry=reg
        )
        assert unbound_call.account_email is None
    finally:
        remember_session_account("voice:call-42", None)


def test_voice_token_scope_isolates_token_store_per_account(tmp_path: Path) -> None:
    acct_a, acct_b = APPROVED_ACCOUNT_EMAILS[0], APPROVED_ACCOUNT_EMAILS[1]
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    store = TokenStore(InMemoryBackend())
    store.save("gmail", Tokens(access="tok-voice-a"), account=acct_a)
    store.save("gmail", Tokens(access="tok-voice-b"), account=acct_b)

    google_access.bind_voice_account(acct_a, registry=reg)
    with google_access.voice_token_scope(registry=reg) as ctx_a:
        assert ctx_a.account_email == acct_a
        loaded = store.load("gmail")
        assert loaded is not None and loaded.access == "tok-voice-a"

    google_access.bind_voice_account(acct_b, registry=reg)
    with google_access.voice_token_scope(registry=reg) as ctx_b:
        assert ctx_b.account_email == acct_b
        loaded = store.load("gmail")
        assert loaded is not None and loaded.access == "tok-voice-b"

    google_access.bind_voice_account(None, registry=reg)
    with google_access.voice_token_scope(registry=reg) as ctx_none:
        assert ctx_none.account_email is None
        assert store.load("gmail") is None


@pytest.mark.asyncio
async def test_voice_verify_and_subscription_fail_closed_on_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acct_expected = APPROVED_ACCOUNT_EMAILS[1]
    acct_wrong = APPROVED_ACCOUNT_EMAILS[0]
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(acct_expected, profile_dir="Profile 7", profile_name="Krishna")
    google_access.bind_voice_account(acct_expected, registry=reg)

    # 1. Google CLI signed into the WRONG approved account -> mismatch & fail closed.
    monkeypatch.setattr(
        GoogleCliAuthService,
        "status",
        lambda _self: GoogleCliAuthStatus(
            installed=True,
            connected=True,
            mode="oauth-personal",
            cli_kind="agy",
            user_email=acct_wrong,
        ),
    )
    handoff_called = False

    async def fake_run_voice_client(*_args: Any, **_kwargs: Any) -> None:
        nonlocal handoff_called
        handoff_called = True

    monkeypatch.setattr("dodaios.live.antigravity_handoff.run_voice_client", fake_run_voice_client)
    monkeypatch.setattr(google_access, "client_path", lambda: "C:\\bin\\agy.exe")

    res_mismatch = await google_access.verify_voice_account(registry=reg)
    assert res_mismatch["bound"] is True
    assert res_mismatch["verified"] is False
    assert res_mismatch["status"] == "failed"
    assert res_mismatch["identity_mismatch"] is True
    assert res_mismatch["verified_email"] == acct_wrong
    assert acct_wrong in (res_mismatch["mismatch_message"] or "")
    _assert_secret_free(res_mismatch)

    # check_subscription must refuse with "identity_mismatch" without running client.
    sub_mismatch = await google_access.check_subscription(registry=reg)
    assert sub_mismatch == "identity_mismatch"
    assert handoff_called is False

    # client_models must not expose models while the bound account is mismatched.
    assert await google_access.client_models(registry=reg) == ()

    # 2. Google CLI signed into the MATCHING account -> verified & check_subscription proceeds.
    monkeypatch.setattr(
        GoogleCliAuthService,
        "status",
        lambda _self: GoogleCliAuthStatus(
            installed=True,
            connected=True,
            mode="oauth-personal",
            cli_kind="agy",
            user_email=acct_expected,
        ),
    )

    async def fake_run_ok(_mgr: Any, _exe: str, report: Any, **_kw: Any) -> None:
        await report("eligible")

    monkeypatch.setattr("dodaios.live.antigravity_handoff.run_voice_client", fake_run_ok)
    res_ok = await google_access.verify_voice_account(registry=reg)
    assert res_ok["verified"] is True
    assert res_ok["status"] == "verified"
    assert res_ok["identity_mismatch"] is False
    assert res_ok["verified_email"] == acct_expected

    assert await google_access.check_subscription(registry=reg) == "eligible"


def test_accounts_routes_voice_and_chat_binding_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acct_a = APPROVED_ACCOUNT_EMAILS[0]
    acct_b = APPROVED_ACCOUNT_EMAILS[3]
    id_a = account_id_for_email(acct_a)

    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(acct_a, profile_dir="Profile 1", profile_name="Demo")
    reg.bind_chrome_profile(acct_b, profile_dir="Profile 4", profile_name="Abhay")
    mgr = AccountConnectManager(registry=reg, token_store=TokenStore(InMemoryBackend()))

    app = FastAPI()
    app.state.account_registry = reg
    app.state.account_connect_manager = mgr
    app.include_router(accounts_router)
    client = TestClient(app)

    try:
        # Initial voice context is unbound.
        ctx0 = client.get("/api/accounts/voice/context")
        assert ctx0.status_code == 200
        assert ctx0.json()["account_email"] is None

        # Reject unapproved account & invalid fields.
        bad_voice = client.put(
            "/api/accounts/voice/binding",
            json={"account_id": "stranger@example.com"},
        )
        assert bad_voice.status_code == 400

        extra_field = client.put(
            "/api/accounts/voice/binding",
            json={"account_id": id_a, "access_token": "leaked"},
        )
        assert extra_field.status_code == 422

        # Bind voice account & verify against matching Google CLI status.
        monkeypatch.setattr(
            GoogleCliAuthService,
            "status",
            lambda _self: GoogleCliAuthStatus(
                installed=True,
                connected=True,
                mode="oauth-personal",
                cli_kind="agy",
                user_email=acct_a,
            ),
        )
        bind_voice = client.put(
            "/api/accounts/voice/binding",
            json={"account_id": id_a, "verify": True},
        )
        assert bind_voice.status_code == 200
        vbody = bind_voice.json()
        assert vbody["ok"] is True
        assert vbody["binding"]["account_email"] == acct_a
        assert vbody["binding"]["chrome_profile_dir"] == "Profile 1"
        assert vbody["binding"]["google_service_status"] == "verified"
        assert vbody["verification"]["verified"] is True
        assert vbody["summary"]["voice_account_email"] == acct_a
        _assert_secret_free(vbody)

        # Verify mismatch detection through POST /api/accounts/voice/verify.
        monkeypatch.setattr(
            GoogleCliAuthService,
            "status",
            lambda _self: GoogleCliAuthStatus(
                installed=True,
                connected=True,
                mode="oauth-personal",
                cli_kind="agy",
                user_email=acct_b,
            ),
        )
        verify_resp = client.post("/api/accounts/voice/verify", json={"service_id": "gemini"})
        assert verify_resp.status_code == 200
        ver_json = verify_resp.json()
        assert ver_json["verification"]["identity_mismatch"] is True
        assert ver_json["verification"]["status"] == "failed"
        assert ver_json["context"]["identity_mismatch"] is True
        _assert_secret_free(ver_json)

        bad_svc = client.post("/api/accounts/voice/verify", json={"service_id": "codex"})
        assert bad_svc.status_code == 400

        # Chat session binding routes & strict cross-session isolation.
        chat_bind = client.put(
            "/api/accounts/chats/chat-ws5-1/binding",
            json={"account_id": acct_b},
        )
        assert chat_bind.status_code == 200
        assert chat_bind.json()["binding"]["account_email"] == acct_b
        assert chat_bind.json()["binding"]["chrome_profile_dir"] == "Profile 4"

        chat_ctx = client.get("/api/accounts/chats/chat-ws5-1/context")
        assert chat_ctx.status_code == 200
        assert chat_ctx.json()["account_email"] == acct_b
        assert chat_ctx.json()["chrome_profile_dir"] == "Profile 4"
        _assert_secret_free(chat_ctx.json())

        other_chat = client.get("/api/accounts/chats/chat-ws5-2/context")
        assert other_chat.status_code == 200
        assert other_chat.json()["account_email"] is None

        # Voice context with session_id resolves chat-ws5-1 cleanly without leaking acct_a.
        voice_chat_ctx = client.get("/api/accounts/voice/context?session_id=chat-ws5-1")
        assert voice_chat_ctx.status_code == 200
        assert voice_chat_ctx.json()["account_email"] == acct_b
        assert voice_chat_ctx.json()["chrome_profile_dir"] == "Profile 4"

        # Unbind chat & voice.
        unbind_chat = client.put(
            "/api/accounts/chats/chat-ws5-1/binding", json={"account_id": None}
        )
        assert unbind_chat.status_code == 200
        assert client.get("/api/accounts/chats/chat-ws5-1/context").json()["account_email"] is None
        assert (
            client.put("/api/accounts/voice/binding", json={"account_id": None}).status_code == 200
        )
        assert client.get("/api/accounts/voice/context").json()["account_email"] is None
    finally:
        remember_session_account("chat-ws5-1", None)


@pytest.mark.asyncio
async def test_tool_executor_isolates_voice_session_account_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    acct_a, acct_b = APPROVED_ACCOUNT_EMAILS[0], APPROVED_ACCOUNT_EMAILS[4]
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(acct_a, profile_dir="Profile 1")
    reg.bind_chrome_profile(acct_b, profile_dir="Profile 8")

    store = TokenStore(InMemoryBackend())
    store.save("gmail", Tokens(access="voice-tok-a"), account=acct_a)
    store.save("gmail", Tokens(access="voice-tok-b"), account=acct_b)

    google_access.bind_voice_account(acct_b, session_id="voice:call-99", registry=reg)

    seen_snaps: list[dict[str, Any]] = []
    seen_tokens: list[str | None] = []

    class VoiceProbeTool:
        name = "gmail_voice_probe"
        description = "probe"
        risk_tier: Literal["safe", "monitor", "ask", "block"] = "safe"
        schema: dict[str, Any] = {"type": "object", "properties": {}}

        async def execute(self, _args: dict[str, Any], ctx: Any) -> ToolResult:
            seen_snaps.append(dict(ctx.config))
            tok = store.load("gmail")
            seen_tokens.append(tok.access if tok else None)
            return ToolResult(success=True, output={"ok": True})

    try:
        bus = EventBus()
        executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
        res = await executor.execute(
            VoiceProbeTool(),
            {},
            config_snapshot={"approval_surface": "interactive", "approval_ref": "voice:call-99"},
        )
        assert res.success is True
        assert seen_snaps[0]["account_email"] == acct_b
        assert seen_snaps[0]["chrome_profile_dir"] == "Profile 8"
        assert seen_tokens == ["voice-tok-b"]
    finally:
        remember_session_account("voice:call-99", None)


@pytest.mark.asyncio
async def test_connect_start_google_cli_includes_chrome_profile_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acct_a = APPROVED_ACCOUNT_EMAILS[2]
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(acct_a, profile_dir="Profile 6", profile_name="Work")
    mgr = AccountConnectManager(registry=reg, token_store=TokenStore(InMemoryBackend()))

    monkeypatch.setattr(
        GoogleCliAuthService,
        "status",
        lambda _self: GoogleCliAuthStatus(installed=True, connected=False),
    )
    monkeypatch.setattr(
        GoogleCliAuthService,
        "start_login",
        lambda _self: types.SimpleNamespace(mode="external_terminal"),
    )

    started = await mgr.start_connect(acct_a, "gemini")
    assert started["ok"] is True
    assert started["kind"] == "cli_isolated"
    assert started["expected_email"] == acct_a
    assert started["chrome_profile_dir"] == "Profile 6"
    assert started["state"]["status"] == "waiting_for_sign_in"
    _assert_secret_free(started)


@pytest.mark.asyncio
async def test_live_tools_and_realtime_bridge_isolate_voice_accounts_and_chrome_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
    from dodaios.live.state import LiveLedger
    from dodaios.live.tools import LiveTools
    from dodaios.realtime.tools import RealtimeToolBridge

    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    acct_global, acct_session = APPROVED_ACCOUNT_EMAILS[0], APPROVED_ACCOUNT_EMAILS[3]
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(acct_global, profile_dir="Profile 2")
    reg.bind_chrome_profile(acct_session, profile_dir="Profile 20")

    store = TokenStore(InMemoryBackend())
    store.save("gmail", Tokens(access="tok-global-2"), account=acct_global)
    store.save("gmail", Tokens(access="tok-session-20"), account=acct_session)

    google_access.bind_voice_account(acct_global, registry=reg)
    google_access.bind_voice_account(acct_session, session_id="voice:call-20", registry=reg)

    observed: list[tuple[str | None, str | None, str | None]] = []

    class _AccountProbeTool:
        name = "account_probe"
        description = "Probe active account scope and chrome profile."
        risk_tier: Literal["safe", "monitor", "ask", "block"] = "safe"
        is_action_tool = False
        schema: dict[str, Any] = {"type": "object", "properties": {}}

        async def execute(self, _args: dict[str, Any], ctx: Any) -> ToolResult:
            tok = store.load("gmail")
            observed.append(
                (
                    ctx.config.get("account_email"),
                    ctx.config.get("chrome_profile_dir"),
                    tok.access if tok else None,
                )
            )
            return ToolResult(success=True, output={"ok": True})

    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    manager = types.SimpleNamespace(
        _tools={"account_probe": _AccountProbeTool()},
        _tool_executor=executor,
        _config=types.SimpleNamespace(computer_use=types.SimpleNamespace(enabled=False)),
    )
    gateway = BrainSupervisorToolGateway(manager)
    ledger = LiveLedger(":memory:")
    live_session = LiveTools(gateway, ledger, "voice:call-20", language="en", backend_model="")
    live_global = LiveTools(gateway, ledger, "voice:call-other", language="en", backend_model="")
    bridge_session = RealtimeToolBridge(
        gateway=gateway, language="en", session_id="voice:call-20"
    )
    bridge_global = RealtimeToolBridge(
        gateway=gateway, language="en", session_id="voice:call-other"
    )
    try:
        res1 = await live_session.execute("c1", "account_probe", {}, 0)
        res2 = await live_global.execute("c2", "account_probe", {}, 0)
        _, res3 = await bridge_session.execute(wire_name="account_probe", arguments={})
        _, res4 = await bridge_global.execute(wire_name="account_probe", arguments={})
        assert res1["success"] and res2["success"]
        assert res3["success"] and res4["success"]
        assert observed == [
            (acct_session, "Profile 20", "tok-session-20"),
            (acct_global, "Profile 2", "tok-global-2"),
            (acct_session, "Profile 20", "tok-session-20"),
            (acct_global, "Profile 2", "tok-global-2"),
        ]
    finally:
        remember_session_account("voice:call-20", None)
        await live_session.close()
        await live_global.close()
        ledger.close()


@pytest.mark.asyncio
async def test_tool_use_loop_and_local_fast_path_propagate_voice_account_and_profile_20(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from collections.abc import AsyncIterator

    from dodaios.brain.local_action_gate import (
        LocalActionMode,
        LocalActionPlan,
        LocalToolCall,
    )
    from dodaios.brain.manager import BrainManager
    from dodaios.brain.tool_use_loop import ToolUseLoop
    from dodaios.core.protocols import BrainDelta, BrainMessage

    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    acct_global, acct_session = APPROVED_ACCOUNT_EMAILS[0], APPROVED_ACCOUNT_EMAILS[4]
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile(acct_global, profile_dir="Profile 2")
    reg.bind_chrome_profile(acct_session, profile_dir="Profile 20")

    store = TokenStore(InMemoryBackend())
    store.save("gmail", Tokens(access="tok-loop-global"), account=acct_global)
    store.save("gmail", Tokens(access="tok-loop-20"), account=acct_session)

    google_access.bind_voice_account(acct_global, registry=reg)
    google_access.bind_voice_account(acct_session, session_id="voice:loop-20", registry=reg)

    observed: list[tuple[str | None, str | None, str | None]] = []

    class _ProbeTool:
        name = "account_probe"
        description = "Probe active voice account and chrome profile."
        risk_tier: Literal["safe", "monitor", "ask", "block"] = "safe"
        is_action_tool = False
        schema: dict[str, Any] = {"type": "object", "properties": {}}

        async def execute(self, _args: dict[str, Any], ctx: Any) -> ToolResult:
            tok = store.load("gmail")
            observed.append(
                (
                    ctx.config.get("account_email"),
                    ctx.config.get("chrome_profile_dir"),
                    tok.access if tok else None,
                )
            )
            return ToolResult(success=True, output="done")

    class _TwoRoundBrain:
        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, _req: Any) -> AsyncIterator[BrainDelta]:
            self.calls += 1
            if self.calls == 1:
                yield BrainDelta(
                    tool_call={"id": "tc-1", "name": "account_probe", "input": {}}
                )
                yield BrainDelta(finish_reason="tool_use")
                return
            yield BrainDelta(content="Done.")
            yield BrainDelta(finish_reason="stop")

    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    probe = _ProbeTool()
    loop = ToolUseLoop(
        _TwoRoundBrain(),
        {"account_probe": probe},
        executor,
        tool_context={"live_session_id": "voice:loop-20", "approval_ref": "voice:loop-20"},
    )
    try:
        agg = await loop.run(
            [BrainMessage(role="user", content="check my bound voice account")],
            user_utterance="check my bound voice account",
            voice_confirm=True,
        )
        assert "Done" in agg.text
        assert observed == [(acct_session, "Profile 20", "tok-loop-20")]

        observed.clear()
        google_access.bind_voice_account(acct_session, registry=reg)
        mgr = BrainManager.__new__(BrainManager)
        mgr._config = types.SimpleNamespace(
            local_action=types.SimpleNamespace(
                enabled=True, harness_timeout_s=30.0, direct_timeout_s=3.0
            )
        )
        mgr._bus = bus
        mgr._tool_executor = executor
        mgr._local_action_tools = {"open_app": probe}
        mgr._cost_meter = None
        mgr._reply_language = "en"
        mgr._turn_detected_lang = "en"
        mgr._voice_confirm_enabled = True
        monkeypatch.setattr(
            "dodaios.brain.manager.match_local_action",
            lambda _text, **_kw: LocalActionPlan(
                mode=LocalActionMode.DIRECT,
                tool_calls=(LocalToolCall(name="open_app", args={"app_name": "youtube"}),),
            ),
        )
        reply = await mgr._run_local_action_fast_path("open youtube")
        assert reply == "done"
        assert observed == [(acct_session, "Profile 20", "tok-loop-20")]
    finally:
        remember_session_account("voice:loop-20", None)
