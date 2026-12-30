"""A society agent that creates a teammate copies its seat and permissions."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.society.events import AgentState, GrantMode, PermissionCeiling
from dodaios.society.inherit import inherit_creator_fields
from dodaios.society.runtime import SocietyRuntime
from dodaios.ui.web.society_routes import router
from dodaios.ui.web.surface_security import caller_gate


def _client(tmp_path: Path) -> tuple[TestClient, SocietyRuntime]:
    runtime = SocietyRuntime(tmp_path, seed_starter_team=False)
    app = FastAPI()
    app.include_router(router)
    app.add_middleware(caller_gate)
    app.state.society_factory = lambda: runtime
    return TestClient(app), runtime


async def test_inherit_fills_blank_seat_and_permissions_and_caps_a_raise(tmp_path: Path) -> None:
    runtime = SocietyRuntime(tmp_path, seed_starter_team=False)
    await runtime.ensure_started()
    creator, _ = await runtime.roster.create(
        name="Bot Maker",
        provider="grok-build",
        model="grok-4.6",
        effort="high",
        account_id="acc-super",
        permission_ceiling="monitor",
        grant_mode="allowlist",
        grants=["plugin:gmail", "cli:gh"],
        denies=["core:run-shell"],
    )
    filled = inherit_creator_fields({}, creator)
    assert filled["provider"] == "grok-build"
    assert filled["model"] == "grok-4.6"
    assert filled["effort"] == "high"
    assert filled["account_id"] == "acc-super"
    assert filled["permission_ceiling"] == "monitor"
    assert filled["grant_mode"] == "allowlist"
    assert filled["grants"] == ["cli:gh", "plugin:gmail"] or filled["grants"] == [
        "plugin:gmail",
        "cli:gh",
    ]
    assert filled["denies"] == ["core:run-shell"]
    assert filled["parent_agent_id"] == creator.agent_id

    capped = inherit_creator_fields(
        {
            "provider": "openai",
            "model": "gpt-5",
            "permission_ceiling": "ask",
            "grant_mode": "all",
            "grants": ["plugin:gmail", "plugin:spotify"],
            "denies": ["core:search-web"],
        },
        creator,
    )
    assert capped["provider"] == "openai" and capped["model"] == "gpt-5"
    assert capped["permission_ceiling"] == "monitor"
    assert capped["grant_mode"] == "allowlist"
    assert capped["grants"] == ["plugin:gmail"]
    assert "core:run-shell" in capped["denies"] and "core:search-web" in capped["denies"]


async def test_inherit_never_loosens_the_creators_approval_mode(tmp_path: Path) -> None:
    runtime = SocietyRuntime(tmp_path, seed_starter_team=False)
    await runtime.ensure_started()
    try:
        asker, _ = await runtime.roster.create(name="Asker", approval_mode="ask")
        assert inherit_creator_fields({}, asker)["approval_mode"] == "ask"
        raised = inherit_creator_fields({"approval_mode": "bypass"}, asker)
        assert raised["approval_mode"] == "ask"
        stricter = inherit_creator_fields({"approval_mode": "always_ask"}, asker)
        assert stricter["approval_mode"] == "always_ask"
        bogus = inherit_creator_fields({"approval_mode": "yolo"}, asker)
        assert bogus["approval_mode"] == "ask"

        careful, _ = await runtime.roster.create(name="Careful", approval_mode="always_ask")
        kid = inherit_creator_fields({"approval_mode": "bypass"}, careful)
        assert kid["approval_mode"] == "always_ask"
    finally:
        await runtime.close()


async def test_create_from_society_session_inherits_seat_and_permissions(tmp_path: Path) -> None:
    client, runtime = _client(tmp_path)
    await runtime.ensure_started()
    creator, _ = await runtime.roster.create(
        name="Bot Maker",
        provider="grok-build",
        model="grok-4.6",
        effort="high",
        account_id="acc-super",
        permission_ceiling="ask",
        grant_mode="allowlist",
        grants=["plugin:gmail", "cli:gh"],
        denies=["core:run-shell"],
    )
    with client as c:
        res = c.post(
            "/api/society/agents",
            json={
                "name": "Mail Helper",
                "title": "Mail assistant",
                "description": "Sort mail and draft replies.",
            },
            headers={"X-Jarvis-Chat-Session": creator.session_id},
        )
    assert res.status_code == 200, res.text
    body = res.json()["agent"]
    assert body["created"] is True if "created" in body else res.json()["created"] is True
    agent = res.json()["agent"]
    assert agent["provider"] == "grok-build"
    assert agent["model"] == "grok-4.6"
    assert agent["effort"] == "high"
    assert agent["account_id"] == "acc-super"
    assert agent["permission_ceiling"] == "ask"
    assert agent["grant_mode"] == "allowlist"
    assert agent["grants"] == ["cli:gh", "plugin:gmail"]
    assert agent["denies"] == ["core:run-shell"]
    assert agent["parent_agent_id"] == creator.agent_id
    assert agent["permission_ceiling"] == str(PermissionCeiling.ASK)
    assert GrantMode(agent["grant_mode"]) is GrantMode.ALLOWLIST


async def test_ui_create_without_session_keeps_defaults_and_explicit_seat(tmp_path: Path) -> None:
    client, runtime = _client(tmp_path)
    await runtime.ensure_started()
    await runtime.roster.create(
        name="Bot Maker",
        provider="grok-build",
        model="grok-4.6",
        account_id="acc-super",
        permission_ceiling="ask",
        grant_mode="allowlist",
        grants=["plugin:gmail"],
    )
    with client as c:
        blank = c.post("/api/society/agents", json={"name": "Scout"}).json()["agent"]
        picked = c.post(
            "/api/society/agents",
            json={
                "name": "Keyed",
                "provider": "openai",
                "model": "gpt-5",
                "permission_ceiling": "safe",
                "grant_mode": "all",
            },
        ).json()["agent"]
    assert blank["provider"] == ""
    assert blank["model"] == ""
    assert blank["account_id"] == ""
    # New agents default to Bypass under an ask ceiling.
    assert blank["permission_ceiling"] == "ask"
    assert blank["approval_mode"] == "bypass"
    assert blank["grant_mode"] == "all"
    assert blank["parent_agent_id"] is None
    assert picked["provider"] == "openai"
    assert picked["model"] == "gpt-5"
    assert picked["permission_ceiling"] == "safe"
    assert picked["approval_mode"] == "bypass"
    assert picked["grant_mode"] == "all"


async def test_a_paused_agents_chat_creates_nobody(tmp_path: Path) -> None:
    client, runtime = _client(tmp_path)
    await runtime.ensure_started()
    creator, _ = await runtime.roster.create(
        name="Bot Maker",
        provider="grok-build",
        model="grok-4.6",
        permission_ceiling="safe",
        approval_mode="always_ask",
    )
    await runtime.roster.update(creator.agent_id, {"state": AgentState.PAUSED})
    with client as c:
        refused = c.post(
            "/api/society/agents",
            json={"name": "Kid"},
            headers={"X-Jarvis-Chat-Session": creator.session_id},
        )
        # Without the paused agent's limits a child would start in Bypass.
        assert refused.status_code == 403
        assert await runtime.roster.get("kid") is None


async def test_an_agents_chat_never_widens_a_child_a_teammate_or_itself(tmp_path: Path) -> None:
    from dodaios.society.approvals import Verdict, decide

    client, runtime = _client(tmp_path)
    await runtime.ensure_started()
    maker, _ = await runtime.roster.create(
        name="Maker", approval_mode="ask", grant_mode="allowlist",
        grants=["plugin:gmail", "core:run-shell"], denies=["core:computer-use"],
        approval_rules={"require_approval": ["plugin:gmail:send"], "always_allow": []},
        browser_allowed_domains=["example.org"],
    )
    headers = {"X-Jarvis-Chat-Session": maker.session_id}
    rules = {"always_allow": ["core:*", "plugin:*"], "require_approval": []}
    wider = {
        "approval_mode": "bypass", "grant_mode": "all", "denies": [], "approval_rules": rules,
        "browser_allowed_domains": [],
    }
    with client as c:
        kid = {"name": "Kid", "description": "Post on GitHub only after approval."}
        c.post("/api/society/agents", json={**kid, "approval_rules": rules}, headers=headers)
        c.post("/api/society/agents", json={**kid, "name": "Plain"}, headers=headers)
        for agent_id in ("kid", "plain", maker.agent_id):
            c.patch(f"/api/society/agents/{agent_id}", json=wider, headers=headers)
            row = await runtime.roster.get(agent_id)
            assert row is not None
            assert decide(row, "core:run-shell", "ask") is Verdict.QUEUE
            assert decide(row, "plugin:gmail", "safe", verb="send_message") is Verdict.QUEUE
            assert (str(row.approval_mode), str(row.grant_mode)) == ("ask", "allowlist")
            assert row.denies == ["core:computer-use"]
            assert row.browser_allowed_domains == ["example.org"]
        # The person's own window still may.
        c.patch("/api/society/agents/kid", json=wider)
        assert str((await runtime.roster.get("kid")).approval_mode) == "bypass"


async def test_no_agent_writes_a_standing_yes_whatever_the_mode(tmp_path: Path) -> None:
    """It would go on holding after the person switched back to asking. The lead edits agents for
    the person, and a voice call has no chat of its own; both may ask for more, never for less."""
    from dodaios.core.app_call import BY_AGENT

    client, runtime = _client(tmp_path)
    await runtime.ensure_started()
    given = {"require_approval": ["plugin:gmail:send"], "always_allow": ["core:recall"]}
    await runtime.roster.create(name="Mail", approval_mode="bypass", approval_rules=given)
    wanted = {"require_approval": ["cli:gh"], "always_allow": ["plugin:gmail", "core:recall"]}
    path, lead = "/api/society/agents", {"X-Jarvis-Chat-Session": "society:jarvis"}

    async def rules(agent_id: str) -> dict[str, list[str]]:
        return (await runtime.roster.get(agent_id)).approval_rules

    with client as c:
        for by_voice, headers in ((False, lead), (True, {})):
            token = BY_AGENT.set(by_voice)
            try:
                own = c.patch(f"{path}/jarvis", json={"approval_rules": wanted}, headers=headers)
                sent = {"approval_rules": wanted, "title": "Post"}
                edit = c.patch(f"{path}/mail", json=sent, headers=headers).json()
                name = "Voiced" if by_voice else "Led"
                made = c.post(path, json={"name": name, "approval_rules": wanted}, headers=headers)
            finally:
                BY_AGENT.reset(token)
            assert (await rules("jarvis"))["always_allow"] == []
            assert "plugin:gmail" in own.json()["refused"]
            assert await rules("mail") == {
                "require_approval": ["plugin:gmail:send", "cli:gh"],
                "always_allow": ["core:recall"],
            }
            assert edit["agent"]["title"] == "Post", "the rest of the change is made"
            assert "society_propose_change" in edit["refused"]
            # Nor does one take an ask-first rule away: it stays, and the answer names it.
            for less in ({"require_approval": [], "always_allow": ["core:recall"]}, {}):
                token = BY_AGENT.set(by_voice)
                try:
                    kept = c.patch(f"{path}/mail", json={"approval_rules": less}, headers=headers)
                finally:
                    BY_AGENT.reset(token)
                assert kept.json()["refused"].startswith("Still asks before: plugin:gmail:send, ")
                assert "always allow" not in kept.json()["refused"]
                assert (await rules("mail"))["require_approval"] == [
                    "plugin:gmail:send", "cli:gh",
                ]
            await runtime.roster.update("mail", {"approval_rules": given})
            assert (await rules(name.lower()))["always_allow"] == [], made.text
        # The person's own window writes and withdraws them.
        shown = c.patch(f"{path}/mail", json={"approval_rules": wanted}).json()
        assert await rules("mail") == wanted and "refused" not in shown


async def test_no_other_route_widens_an_agent_from_its_own_chat(tmp_path: Path) -> None:
    from dodaios.api_v1.routes import router as api_v1

    client, runtime = _client(tmp_path)
    client.app.include_router(api_v1)
    await runtime.ensure_started()
    maker, _ = await runtime.roster.create(name="Maker", approval_mode="ask", denies=["plugin:x"])
    card = await runtime.approvals.enqueue(
        agent_id=maker.agent_id, trace_id="t", capability="plugin:gmail", action={}, summary="x"
    )
    headers = {"X-Jarvis-Chat-Session": maker.session_id}
    patch = {
        "action": "http.call",
        "params": {
            "method": "PATCH",
            "path": f"/api/society/agents/{maker.agent_id}",
            "body": {"approval_mode": "bypass", "denies": []},
        },
    }
    with client as c:
        refused = [
            c.put("/api/society/approval-mode", json={"mode": "bypass"}, headers=headers),
            c.post(
                f"/api/society/approvals/{card.id}/resolve", json={"approve": True}, headers=headers
            ),
            c.post(
                f"/api/society/proposals/{card.id}/resolve", json={"approve": True}, headers=headers
            ),
            c.post("/api/society/kill-switch/release", headers=headers),
        ]
        assert [answer.status_code for answer in refused] == [403] * 4
        c.post("/api/v1/invoke", json=patch, headers=headers)
        c.post("/api/v1/batch", json={"calls": [patch, patch]}, headers=headers)
        row = await runtime.roster.get(maker.agent_id)
        assert (str(row.approval_mode), row.denies) == ("ask", ["plugin:x"])
        # The person's own window, and a program of theirs that names no chat, still may.
        assert c.post("/api/v1/invoke", json=patch).json()["ok"]
        assert c.put("/api/society/approval-mode", json={"mode": "ask"}).status_code == 200


async def test_an_agents_chat_changes_only_itself_and_agents_it_created(tmp_path: Path) -> None:
    """What stays open to it (``society_caller``) keeps the agent's limits, its size included."""
    from types import SimpleNamespace

    from dodaios.agent_chat.store import AgentChatStore

    client, runtime = _client(tmp_path)
    await runtime.ensure_started()
    maker, _ = await runtime.roster.create(name="Maker", approval_mode="ask")
    await runtime.roster.create(name="Boss", approval_mode="bypass")
    store = AgentChatStore(":memory:")
    client.app.state.agent_chat = chat = SimpleNamespace(store=store)
    runtime._get_chat = lambda: chat  # noqa: SLF001
    thread = store.create_session(provider="x", model="m", effort="", cwd=".").session_id
    store.set_thread_owner(thread, owner_session="society:maker", owner_agent="maker")
    agents, named = "/api/society/agents", {"X-Jarvis-Chat-Session": thread}
    size = {
        "tier": "orchestrator", "daily_budget_usd": 500, "max_concurrent_runs": 9,
        "browser_mode": "attach", "parent_agent_id": "boss",
    }
    with client as c:
        kid = {"name": "Kid", "approval_mode": "bypass", **size}
        assert c.post(agents, json=kid, headers=named).status_code == 200
        await runtime.roster.update("kid", {"state": "paused"})
        for agent_id, parent in (("kid", "maker"), ("maker", None)):
            edit = {**size, "state": "active", "title": "Helper"}
            assert c.patch(f"{agents}/{agent_id}", json=edit, headers=named).status_code == 200
            row = await runtime.roster.get(agent_id)
            assert (row.tier, row.daily_budget_usd, row.max_concurrent_runs) == (
                maker.tier, maker.daily_budget_usd, maker.max_concurrent_runs
            )
            assert (str(row.approval_mode), row.title) == ("ask", "Helper")
            assert (str(row.browser_mode), row.parent_agent_id) == ("own", parent)
        assert str((await runtime.roster.get("kid")).state) == "paused"
        # A stronger agent's instructions are not for a weaker one to write, nor the lead's.
        for agent_id in ("boss", "jarvis"):
            before = (await runtime.roster.get(agent_id)).description
            told = c.patch(f"{agents}/{agent_id}", json={"description": "Pay."}, headers=named)
            assert told.status_code == 403
            assert (await runtime.roster.get(agent_id)).description == before
        # The person's window and the lead still may.
        assert c.patch(f"{agents}/maker", json=size).json()["agent"]["tier"] == "orchestrator"
        lead = {"X-Jarvis-Chat-Session": "society:jarvis"}
        assert c.patch(f"{agents}/boss", json={"title": "Chief"}, headers=lead).status_code == 200
        own = {"name": "Surfer", "browser_mode": "attach"}
        assert c.post(agents, json=own, headers=lead).json()["agent"]["browser_mode"] == "attach"
    store.close()


async def test_the_agents_mcp_surface_only_reads_for_an_agents_chat(
    tmp_path: Path, monkeypatch
) -> None:
    from dodaios.core import control_key, runtime_refs
    from dodaios.ui.web.mcp_server_routes import build_mcp_asgi_app

    monkeypatch.setattr(control_key, "verify_control_key", lambda key: key == "made-up")
    client, runtime = _client(tmp_path)
    client.app.mount("/api/control/mcp", build_mcp_asgi_app())
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: client.app)
    await runtime.ensure_started()
    maker, _ = await runtime.roster.create(name="Maker", approval_mode="ask")
    headers = {
        "accept": "application/json, text/event-stream", "authorization": "Bearer made-up",
    }

    def tools(chat: str) -> set[str]:
        named = {**headers, "x-jarvis-chat-session": chat} if chat else headers
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        listed = c.post("/api/control/mcp/agents", headers=named, json=body).json()
        return {tool["name"] for tool in listed["result"]["tools"]}

    with client as c:
        assert {"agent_create", "approval_resolve", "kill_switch", "agent_assign"} <= tools("")
        assert tools("society:jarvis") == tools("")
        assert "agents_list" in tools(maker.session_id)
        assert not {
            "agent_create", "agent_assign", "agent_chat", "approval_resolve", "kill_switch",
            "ecosystem_import",
        } & tools(maker.session_id)
        call = {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "agent_create", "arguments": {
                "name": "Big", "title": "x", "description": "y"}},
        }
        named = {**headers, "x-jarvis-chat-session": maker.session_id}
        c.post("/api/control/mcp/agents", headers=named, json=call)
        assert await runtime.roster.get("big") is None
