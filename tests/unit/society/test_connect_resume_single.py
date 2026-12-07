"""Tests for preserved task context and atomic single-resume on Connect cards."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.accounts import AccountRegistry
from dodaios.agent_chat import connect_resume
from dodaios.agent_chat.approval_bridge import approval_ref
from dodaios.agent_chat.connect_resume import ConnectResume, resume_prompt
from dodaios.agent_chat.credential_requests import PLUGIN
from dodaios.agent_chat.service import AgentChatService, SessionBusy, _Running
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.protocols import ToolResult
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor
from dodaios.society import connect_tool
from dodaios.society import runtime as runtime_mod
from dodaios.society.connect_offer import offer_connect
from dodaios.society.connect_tool import Target, connect_save
from dodaios.society.credentials import CredentialError
from dodaios.ui.web.workflows_routes import router as workflows_router
from dodaios.workflows.runner import WorkflowRunner
from dodaios.workflows.schema import ManualTrigger, ToolCallStep, WorkflowDef
from dodaios.workflows.store import WorkflowStore


@pytest.fixture
async def chat_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    session_id = "lead-single-resume-test"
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
        {
            "kind": "user_message",
            "payload": {
                "text": "Check unread emails in Gmail",
                "typed": "Check unread emails in Gmail",
            },
        },
    )
    run = _Running("turn-1", asyncio.Event())
    run.task = asyncio.create_task(asyncio.sleep(3600))
    svc._running[session_id] = run  # noqa: SLF001

    def resolve(kind: str, raw: str) -> Target | None:
        if kind == PLUGIN and raw == "gmail":
            return Target(PLUGIN, "gmail", "Gmail", False)
        return None

    monkeypatch.setattr(connect_tool, "resolve_target", resolve)
    runtime = SimpleNamespace(
        chat_service=lambda: svc,
        cached_agent=lambda agent_id: SimpleNamespace(name=agent_id.title()),
    )
    monkeypatch.setattr(runtime_mod, "current_runtime", lambda: runtime)
    try:
        yield SimpleNamespace(svc=svc, session_id=session_id, run=run)
    finally:
        run.task.cancel()


async def test_offer_connect_preserves_sanitized_inputs_and_account(chat_env) -> None:
    res = await offer_connect(
        "gmail",
        ToolResult(success=False, output=None, error="Gmail is not connected — connect it."),
        {
            "approval_surface": "interactive",
            "approval_ref": approval_ref(chat_env.session_id),
            "account_email": "krishnarawal156@gmail.com",
        },
        tool_args={"query": "is:unread", "access_token": "SECRET_DO_NOT_KEEP"},
    )
    assert res.output["status"] == "connect_card"
    events = [
        e["payload"]
        for e in chat_env.svc.store.list_events(chat_env.session_id)
        if e["kind"] == "credential_required"
    ]
    assert len(events) == 1
    payload = events[0]
    assert payload["account_email"] == "krishnarawal156@gmail.com"
    ctx = payload["task_context"]
    assert ctx["tool_name"] == "gmail"
    assert ctx["inputs"] == {"query": "is:unread"}
    assert "SECRET_DO_NOT_KEEP" not in str(ctx)


async def test_connect_resume_fires_strictly_once_per_card(tmp_path: Path) -> None:
    store = AgentChatStore(":memory:")
    sid = "sess-once"
    store.create_session(
        provider="fake", model="m", effort="high", cwd=str(tmp_path), session_id=sid
    )
    store.append_event(sid, {"kind": "user_message", "payload": {"text": "List my Drive files"}})
    store.append_event(sid, {"kind": "turn_started", "payload": {"turn_id": "t1"}})

    sent: list[dict[str, Any]] = []

    class FakeSvc:
        def __init__(self) -> None:
            self.store = store
            self._queued_prompts: dict[str, list[Any]] = {}

        def is_running(self, _sid: str) -> bool:
            return False

        async def send(self, session_id: str, prompt: str, **kwargs: Any) -> str:
            sent.append({"session_id": session_id, "prompt": prompt, **kwargs})
            return "turn-2"

    resume = ConnectResume(FakeSvc())
    first = resume.connected(
        sid,
        "t1",
        "Drive",
        request_id="req-1",
        account_email="demovedu1345@gmail.com",
        task_context={
            "tool_name": "google_drive",
            "inputs": {"action": "list_files"},
            "progress": "Step 1",
        },
    )
    second = resume.connected(
        sid,
        "t1",
        "Drive",
        request_id="req-1",
        account_email="demovedu1345@gmail.com",
    )
    assert first is True
    assert second is False
    if resume._tasks:  # noqa: SLF001
        await asyncio.gather(*list(resume._tasks))  # noqa: SLF001
    assert len(sent) == 1
    assert "Verified account: demovedu1345@gmail.com" in sent[0]["prompt"]
    assert "google_drive" in sent[0]["prompt"]


def test_resume_prompt_includes_preserved_context() -> None:
    text = resume_prompt(
        "Gmail",
        "Summarize unread mail",
        account_email="visuals.marketings@gmail.com",
        task_context={
            "tool_name": "gmail",
            "inputs": {"query": "is:unread"},
            "progress": "Paused before gmail",
        },
    )
    assert "visuals.marketings@gmail.com" in text
    assert "Paused before gmail" in text
    assert "Summarize unread mail" in text


async def test_offer_connect_sanitizes_nested_secrets_and_surfaces_options(chat_env) -> None:
    res = await offer_connect(
        "gmail",
        ToolResult(success=False, output=None, error="Gmail is not connected — connect it."),
        {
            "approval_surface": "interactive",
            "approval_ref": approval_ref(chat_env.session_id),
            "account_email": "krishnarawal156@gmail.com",
        },
        tool_args={
            "headers": {"Authorization": "Bearer secret-header-123", "x_note": "ok"},
            "items": [{"api_key": "SECRET_KEY_1", "id": "m-1"}],
            "query": "find sk-proj-abcdefghijklmnopqrstuvwxyz1234",
        },
    )
    assert res.output["status"] == "connect_card"
    payload = [
        e["payload"]
        for e in chat_env.svc.store.list_events(chat_env.session_id)
        if e["kind"] == "credential_required"
    ][0]
    ctx = payload["task_context"]
    dumped = json.dumps(ctx)
    assert "secret-header-123" not in dumped
    assert "SECRET_KEY_1" not in dumped
    assert "sk-proj-abcdefghijklmnopqrstuvwxyz1234" not in dumped
    assert ctx["inputs"]["headers"] == {"x_note": "ok"}
    assert ctx["inputs"]["items"] == [{"id": "m-1"}]
    assert ctx["options"] == ["sign_in", "choose_account", "alternative", "cancel"]


async def test_offer_connect_resolves_character_agent_and_wrong_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chat_env
) -> None:
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_character("krishnarawal156@gmail.com", character_id="creator")
    reg.bind_agent_account("ada", "demovedu1345@gmail.com")
    # Global plugin reports connected, yet error reports wrong account for bound character.
    monkeypatch.setattr(
        connect_tool,
        "resolve_target",
        lambda kind, raw: Target(kind, "gmail", "Gmail", True) if raw == "gmail" else None,
    )
    res = await offer_connect(
        "gmail",
        ToolResult(success=False, output=None, error="Gmail wrong account signed in."),
        {
            "approval_surface": "interactive",
            "approval_ref": approval_ref(chat_env.session_id),
            "character_id": "creator",
        },
        tool_args={"query": "label:inbox"},
    )
    assert res.output["status"] == "connect_card"
    cards = [
        e["payload"]
        for e in chat_env.svc.store.list_events(chat_env.session_id)
        if e["kind"] == "credential_required"
    ]
    assert cards[0]["account_email"] == "krishnarawal156@gmail.com"
    assert cards[0]["task_context"]["account_email"] == "krishnarawal156@gmail.com"

    # Society session resolves agent binding even without explicit config account_email.
    chat_env.svc.store.create_session(
        provider="fakeprov",
        model="m",
        effort="high",
        cwd=str(tmp_path),
        session_id="society:ada",
        surface="society",
    )
    ada_run = _Running("turn-ada", asyncio.Event())
    ada_run.task = asyncio.create_task(asyncio.sleep(3600))
    chat_env.svc._running["society:ada"] = ada_run  # noqa: SLF001
    try:
        ada_res = await offer_connect(
            "gmail",
            ToolResult(success=False, output=None, error="Gmail is not connected."),
            {"approval_surface": "interactive", "approval_ref": approval_ref("society:ada")},
        )
        assert ada_res.output["status"] == "connect_card"
        ada_cards = [
            e["payload"]
            for e in chat_env.svc.store.list_events("society:ada")
            if e["kind"] == "credential_required"
        ]
        assert ada_cards[0]["account_email"] == "demovedu1345@gmail.com"
    finally:
        ada_run.task.cancel()


async def test_connect_save_rejects_mismatch_cancel_and_unverified_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.update_service_status(
        "krishnarawal156@gmail.com",
        "gmail",
        status="failed",
        verified_email="demovedu1345@gmail.com",
        identity_mismatch=True,
        mismatch_message="Signed in as demovedu1345@gmail.com",
    )
    reg.update_service_status(
        "demovedu1345@gmail.com",
        "gmail",
        status="verified",
        verified_email="demovedu1345@gmail.com",
        identity_mismatch=False,
    )
    # Even if global resolve_target reports connected=True, mismatched/unverified account fails.
    monkeypatch.setattr(
        connect_tool,
        "resolve_target",
        lambda kind, raw: Target(kind, raw, "Gmail", True),
    )
    save = connect_save(PLUGIN, "gmail", expected_account="krishnarawal156@gmail.com")
    bad_payload = json.dumps(
        {"status": "connected", "account_email": "krishnarawal156@gmail.com"}
    )
    with pytest.raises(CredentialError):
        await save(bad_payload)
    with pytest.raises(CredentialError):
        await save(json.dumps({"status": "declined", "account_email": "demovedu1345@gmail.com"}))
    with pytest.raises(CredentialError):
        await save("connected")
    with pytest.raises(CredentialError):
        await save(json.dumps({"status": "connected", "account_email": "rawal.mahesh3@gmail.com"}))
    await save(json.dumps({"status": "connected", "account_email": "demovedu1345@gmail.com"}))


async def test_submit_credential_scoping_no_resume_on_cancel_mismatch_or_duplicate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chat_env
) -> None:
    monkeypatch.setattr(connect_resume, "_POLL_S", 0.01)
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.update_service_status(
        "krishnarawal156@gmail.com",
        "gmail",
        status="failed",
        verified_email="other@gmail.com",
        identity_mismatch=True,
    )
    reg.update_service_status(
        "demovedu1345@gmail.com",
        "gmail",
        status="verified",
        verified_email="demovedu1345@gmail.com",
        identity_mismatch=False,
    )
    sent: list[dict[str, Any]] = []

    async def fake_send(session_id: str, text: str, **kwargs: Any) -> str:
        if chat_env.svc.is_running(session_id):
            raise SessionBusy(session_id)
        sent.append({"session_id": session_id, "text": text, **kwargs})
        return "turn-resumed"

    chat_env.svc.send = fake_send
    res = await offer_connect(
        "gmail",
        ToolResult(success=False, output=None, error="Gmail is not connected."),
        {
            "approval_surface": "interactive",
            "approval_ref": approval_ref(chat_env.session_id),
            "account_email": "krishnarawal156@gmail.com",
        },
        tool_args={"query": "is:unread"},
    )
    rid = res.output["request_id"]
    chat_env.run.task.cancel()
    await asyncio.gather(chat_env.run.task, return_exceptions=True)

    # Identity mismatch must reject and trigger zero resumes.
    with pytest.raises(CredentialError):
        await chat_env.svc.submit_credential(
            chat_env.session_id,
            rid,
            json.dumps({"status": "connected", "account_email": "krishnarawal156@gmail.com"}),
        )
    assert sent == []

    # Cancel/decline closes card without resuming, and later submit returns False.
    assert await chat_env.svc.decline_credential(chat_env.session_id, rid) is True
    assert (
        await chat_env.svc.submit_credential(
            chat_env.session_id,
            rid,
            json.dumps({"status": "connected", "account_email": "demovedu1345@gmail.com"}),
        )
        is False
    )
    assert sent == []

    # Open a fresh card in turn-2, pick verified alternative account -> single resume only.
    run2 = _Running("turn-2", asyncio.Event())
    run2.task = asyncio.create_task(asyncio.sleep(3600))
    chat_env.svc._running[chat_env.session_id] = run2  # noqa: SLF001
    res2 = await offer_connect(
        "gmail",
        ToolResult(success=False, output=None, error="Gmail is not connected."),
        {
            "approval_surface": "interactive",
            "approval_ref": approval_ref(chat_env.session_id),
            "account_email": "krishnarawal156@gmail.com",
        },
        tool_args={"query": "is:unread"},
    )
    rid2 = res2.output["request_id"]
    run2.task.cancel()
    await asyncio.gather(run2.task, return_exceptions=True)

    payload_ok = json.dumps({"status": "connected", "account_email": "demovedu1345@gmail.com"})
    assert await chat_env.svc.submit_credential(chat_env.session_id, rid2, payload_ok) is True
    assert await chat_env.svc.submit_credential(chat_env.session_id, rid2, payload_ok) is True
    resume_obj = getattr(chat_env.svc, "_connect_resume", None)
    if resume_obj is not None and resume_obj._tasks:  # noqa: SLF001
        await asyncio.gather(*list(resume_obj._tasks))  # noqa: SLF001
    assert len(sent) == 1
    assert "Verified account: demovedu1345@gmail.com" in sent[0]["text"]


async def test_workflow_account_and_agent_isolation_roundtrip_and_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile("krishnarawal156@gmail.com", profile_dir="Profile 1")
    reg.bind_chrome_profile("demovedu1345@gmail.com", profile_dir="Profile 2")
    reg.bind_agent_account("agent-beta", "demovedu1345@gmail.com")

    async with WorkflowStore(tmp_path / "workflows.db") as store:
        app = FastAPI()
        app.state.workflow_store = store
        app.include_router(workflows_router)
        client = TestClient(app)

        body_a = {
            "name": "Krishna Mail Sync",
            "trigger": {"type": "manual"},
            "steps": [{"kind": "tool_call", "tool_name": "probe", "args": {}}],
            "account_email": "krishnarawal156@gmail.com",
            "agent_id": "agent-alpha",
        }
        post_resp = client.post("/api/workflows", json=body_a)
        assert post_resp.status_code == 201
        wid_a = post_resp.json()["id"]

        listed = client.get("/api/workflows")
        assert listed.status_code == 200
        wf_summary = listed.json()["workflows"][0]
        assert wf_summary["account_email"] == "krishnarawal156@gmail.com"
        assert wf_summary["agent_id"] == "agent-alpha"

        loaded = await store.get_def(wid_a)
        assert loaded is not None
        assert loaded.account_email == "krishnarawal156@gmail.com"
        assert loaded.agent_id == "agent-alpha"

        seen_configs: list[dict[str, Any]] = []

        class ProbeTool:
            name = "probe"
            description = "probe"
            risk_tier: Literal["safe", "monitor", "ask", "block"] = "safe"
            schema: dict[str, Any] = {"type": "object", "properties": {}}

            async def execute(self, _args: dict[str, Any], ctx: Any) -> ToolResult:
                seen_configs.append(dict(ctx.config))
                return ToolResult(success=True, output={"ok": True})

        bus = EventBus()
        executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
        runner = WorkflowRunner(
            store=store, bus=bus, tool_registry={"probe": ProbeTool()}, tool_executor=executor
        )

        # Workflow 1: explicit account_email resolves chrome_profile_dir into ToolExecutor ctx.
        run_a = await runner.trigger(wid_a)
        # Workflow 2: agent_id only resolves account_email + chrome_profile_dir via AccountRegistry.
        wf_b = WorkflowDef(
            name="Beta Agent Task",
            trigger=ManualTrigger(),
            steps=(ToolCallStep(tool_name="probe", args={}),),
            agent_id="agent-beta",
        )
        wid_b = await store.upsert_workflow(wf_b)
        run_b = await runner.trigger(wid_b)

        for rid in (run_a, run_b):
            for _ in range(100):
                row = await store.get_run(rid)
                if row and row["state"] in ("completed", "failed"):
                    break
                await asyncio.sleep(0.01)
            done_row = await store.get_run(rid)
            assert done_row is not None and done_row["state"] == "completed"

        assert len(seen_configs) == 2
        by_agent = {cfg.get("agent_id"): cfg for cfg in seen_configs}
        assert by_agent["agent-alpha"]["account_email"] == "krishnarawal156@gmail.com"
        assert by_agent["agent-alpha"]["chrome_profile_dir"] == "Profile 1"
        assert by_agent["agent-beta"]["account_email"] == "demovedu1345@gmail.com"
        assert by_agent["agent-beta"]["chrome_profile_dir"] == "Profile 2"


async def test_tool_executor_resolves_account_from_approval_ref(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_chrome_profile("visuals.marketings@gmail.com", profile_dir="Profile 5")
    reg.bind_agent_account("ada", "visuals.marketings@gmail.com")

    seen: list[dict[str, Any]] = []

    class ProbeTool:
        name = "probe"
        description = "probe"
        risk_tier: Literal["safe", "monitor", "ask", "block"] = "safe"
        schema: dict[str, Any] = {"type": "object", "properties": {}}

        async def execute(self, _args: dict[str, Any], ctx: Any) -> ToolResult:
            seen.append(dict(ctx.config))
            return ToolResult(success=True, output={"ok": True})

    bus = EventBus()
    executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
    caller_snap = {"approval_surface": "interactive", "approval_ref": approval_ref("society:ada")}
    res = await executor.execute(ProbeTool(), {}, config_snapshot=caller_snap)
    assert res.success is True
    assert seen[0]["account_email"] == "visuals.marketings@gmail.com"
    assert seen[0]["chrome_profile_dir"] == "Profile 5"
    assert "account_email" not in caller_snap


async def test_tool_executor_scopes_token_store_by_session_account(tmp_path: Path) -> None:
    from dodaios.accounts import remember_session_account
    from dodaios.core.plugin_token_store import InMemoryBackend, Tokens, TokenStore

    backend = InMemoryBackend()
    store = TokenStore(backend)
    store.save("gmail", Tokens(access="tok-alpha"), account="krishnarawal156@gmail.com")
    store.save("gmail", Tokens(access="tok-beta"), account="demovedu1345@gmail.com")
    remember_session_account("sess-tok-1", "demovedu1345@gmail.com")

    loaded_tokens: list[str | None] = []

    class TokenProbeTool:
        name = "gmail_probe"
        description = "probe"
        risk_tier: Literal["safe", "monitor", "ask", "block"] = "safe"
        schema: dict[str, Any] = {"type": "object", "properties": {}}

        async def execute(self, _args: dict[str, Any], _ctx: Any) -> ToolResult:
            tok = store.load("gmail")
            loaded_tokens.append(tok.access if tok else None)
            return ToolResult(success=True, output={"ok": True})

    try:
        bus = EventBus()
        executor = ToolExecutor(bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(bus))
        res = await executor.execute(
            TokenProbeTool(),
            {},
            config_snapshot={
                "approval_surface": "interactive",
                "approval_ref": "agent-chat:sess-tok-1",
            },
        )
        assert res.success is True
        assert loaded_tokens == ["tok-beta"]
    finally:
        remember_session_account("sess-tok-1", None)


async def test_non_account_registry_plugin_respects_global_connect_on_scoped_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chat_env
) -> None:
    from dodaios.accounts import remember_session_account
    from dodaios.society.connect_tool import RequestConnectTool

    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    reg.bind_agent_account("ada", "krishnarawal156@gmail.com")

    slack_state = {"connected": True}
    monkeypatch.setattr(
        connect_tool,
        "resolve_target",
        lambda kind, raw: Target(kind, raw, "Slack", slack_state["connected"])
        if raw == "slack"
        else None,
    )
    tool = RequestConnectTool(
        SimpleNamespace(
            chat_service=lambda: chat_env.svc,
            cached_agent=lambda agent_id: SimpleNamespace(name=agent_id.title()),
        ),
        "ada",
        session_id="society:ada",
    )
    already = await tool.execute(
        {"kind": PLUGIN, "id": "slack", "reason": "Post update"}, None
    )
    assert already.success is True
    assert already.output["status"] == "connected"

    slack_state["connected"] = False
    save = connect_save(PLUGIN, "slack", expected_account="krishnarawal156@gmail.com")
    with pytest.raises(CredentialError):
        await save(
            json.dumps({"status": "connected", "account_email": "krishnarawal156@gmail.com"})
        )
    slack_state["connected"] = True
    try:
        await save(
            json.dumps({"status": "connected", "account_email": "krishnarawal156@gmail.com"})
        )
    finally:
        remember_session_account(chat_env.session_id, None)


async def test_detached_http_cancel_during_submit_still_auto_resumes_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chat_env
) -> None:
    from dodaios.agent_chat.credential_requests import CredentialSpec

    monkeypatch.setattr(connect_resume, "_POLL_S", 0.01)
    sent: list[dict[str, Any]] = []

    async def fake_send(session_id: str, text: str, **kwargs: Any) -> str:
        if chat_env.svc.is_running(session_id):
            raise SessionBusy(session_id)
        sent.append({"session_id": session_id, "text": text, **kwargs})
        return "turn-resumed"

    chat_env.svc.send = fake_send
    gate = asyncio.Event()

    async def slow_save(_value: str) -> None:
        await gate.wait()

    rid = await chat_env.svc.open_credential_request(
        chat_env.session_id,
        CredentialSpec.build(
            "gmail", "Gmail", kind=PLUGIN, account_email="krishnarawal156@gmail.com"
        ),
        slow_save,
    )
    chat_env.run.task.cancel()
    await asyncio.gather(chat_env.run.task, return_exceptions=True)

    caller = asyncio.create_task(
        chat_env.svc.submit_credential(chat_env.session_id, rid, "connected")
    )
    await asyncio.sleep(0)
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller

    gate.set()
    await asyncio.sleep(0.05)
    resume_obj = getattr(chat_env.svc, "_connect_resume", None)
    if resume_obj is not None and resume_obj._tasks:  # noqa: SLF001
        await asyncio.gather(*list(resume_obj._tasks))  # noqa: SLF001
    assert len(sent) == 1
    assert "Verified account: krishnarawal156@gmail.com" in sent[0]["text"]


async def test_same_turn_different_account_supersedes_and_redacts_progress(chat_env) -> None:
    from dodaios.agent_chat.credential_requests import CredentialSpec
    from dodaios.core.plugin_token_store import InMemoryBackend, TokenStore

    rid_a = await chat_env.svc.open_credential_request(
        chat_env.session_id,
        CredentialSpec.build(
            "gmail", "Gmail", kind=PLUGIN, account_email="krishnarawal156@gmail.com"
        ),
        lambda _v: None,
        renew=True,
    )
    rid_b = await chat_env.svc.open_credential_request(
        chat_env.session_id,
        CredentialSpec.build("gmail", "Gmail", kind=PLUGIN, account_email="demovedu1345@gmail.com"),
        lambda _v: None,
        renew=True,
    )
    assert rid_b != rid_a
    assert chat_env.svc.pending_credential_requests(chat_env.session_id) == [rid_b]

    prompt = resume_prompt(
        "Gmail",
        "Check inbox",
        task_context={"progress": "Using sk-proj-abcdefghijklmnopqrstuvwxyz1234"},
    )
    assert "sk-proj-abcdefghijklmnopqrstuvwxyz1234" not in prompt

    backend = InMemoryBackend()
    backend.set("plugin_gmail_tokens", '{"refresh":"only"}')
    with pytest.raises(RuntimeError, match="corrupted token blob"):
        TokenStore(backend).load("gmail")
