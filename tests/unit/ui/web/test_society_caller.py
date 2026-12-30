"""Who may call a route: one table for the whole app (``dodaios.ui.web.society_caller``)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient

from dodaios.agent_chat.store import AgentChatStore
from dodaios.app_actions.catalog import is_excluded
from dodaios.app_actions.route_classes import AT_THE_WINDOW, LIFTS_A_STOP, route_patterns
from dodaios.core import control_key, runtime_refs
from dodaios.core.app_call import ASSISTANT, FIXED, MARK
from dodaios.core.route_safety import ASSISTANT_CALL_HEADER
from dodaios.memory.vault import runtime as vault_runtime
from dodaios.memory.vault.store import MemoryVault
from dodaios.ui.web.society_caller import TEAM_AGENT, refusal
from dodaios.ui.web.surface_security import caller_gate

KEY = {"Authorization": "Bearer jctl_made-up-key-0123"}


def _chat(session_id: str) -> dict[str, str]:
    return {**KEY, "X-Jarvis-Chat-Session": session_id}


@pytest.fixture(autouse=True)
def _made_up_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(control_key, "get_control_key", lambda: "jctl_made-up-key-0123")


def _routes(routes: Any) -> Iterator[tuple[str, str]]:
    for route in routes:
        if type(route).__name__ == "_IncludedRouter":
            yield from _routes(route.effective_candidates())
            yield from _routes(route.effective_low_priority_routes())
            continue
        own = getattr(route, "original_route", route)
        for method in getattr(own, "methods", None) or ("WS",):
            yield method, getattr(route, "path", None) or getattr(own, "path", "")


async def test_an_agents_chat_reaches_only_the_listed_routes_of_the_whole_app() -> None:
    """Also over a WebSocket, and never a route added tomorrow."""
    from dodaios.core.bus import EventBus
    from dodaios.core.config import JarvisConfig
    from dodaios.ui.web.server import WebServer

    app = WebServer(JarvisConfig(), bus=EventBus()).app
    app.add_api_route("/api/society/tomorrow", lambda: {}, methods=["GET", "POST"])

    async def closed(method: str, path: str, chat: str) -> bool:
        headers = [(b"x-jarvis-chat-session", chat.encode())]
        scope = {"type": "http", "method": method, "path": path, "headers": headers, "app": app}
        return await refusal(scope) is not None

    routes = {(m, re.sub(r"\{[^}]+\}", "x", path)) for m, path in _routes(app.router.routes)}
    assert len(routes) > 1000
    others = {route for route in routes if not await closed(*route, "society:maker")}
    own = {route for route in routes if not await closed(*route, "society:x")} - others
    listed = {tuple(re.sub(r"\{\w+\}", "x", e).split(" ", 1)) for e in TEAM_AGENT if "**" not in e}
    # Every entry is a route that exists, and what is about one agent is open to that agent.
    assert others | own == listed | {("WS", "/api/control/mcp")}
    assert own == {(m, p) for m, p in listed if "/agents/x/" in p and "readiness" not in p}
    for method, path in (
        ("PUT", "/api/settings/approval-modes"), ("POST", "/api/tasks"), ("GET", "/api/chats"),
        ("POST", "/api/memory/facts"), ("PUT", "/api/soul/file"), ("GET", "/api/profile"),
        ("POST", "/api/v1/invoke"), ("WS", "/api/society/agents/x/browser/live"),
        ("WS", "/api/society/browser/panel/live"), ("POST", "/api/society/tomorrow"),
        ("GET", "/api/society/tomorrow"),
    ):
        assert (method, path) in routes and (method, path) not in others | own
        for chat in ("society:jarvis", "a1b2"):  # the lead's chat, a thread of the person
            assert not await closed(method, path, chat)


async def test_logins_and_keys_move_at_the_window_only_and_no_tool_lifts_a_stop() -> None:
    """One entry closes a route for every other caller, and as an app action too."""
    from dodaios.core.bus import EventBus
    from dodaios.core.config import JarvisConfig
    from dodaios.ui.web.server import WebServer

    app = WebServer(JarvisConfig(), bus=EventBus()).app
    app.add_api_route("/api/trust/vault/tomorrow", lambda: {}, methods=["GET", "POST"])
    routes = {f"{m} {re.sub(r'[{][^}]+[}]', 'x', path)}" for m, path in _routes(app.router.routes)}

    async def closed(request: str, headers: dict[str, str], **more: Any) -> bool:
        method, path = request.split(" ", 1)
        sent = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
        scope = {"type": "http", "method": method, "path": path, "headers": sent, "app": app}
        return await refusal({**scope, **more}) is not None

    window = {"Sec-Fetch-Site": "same-origin"}
    cli = {**KEY, ASSISTANT_CALL_HEADER: "cli"}
    tools = [(cli, {}), (KEY, {MARK: ASSISTANT}), ({}, {MARK: FIXED})]
    # A client with the key, one that names the window as well, one without any key.
    others: list[Any] = [(KEY, {}), ({**KEY, **window}, {}), ({}, {})]

    for entry, callers in (
        *((e, [*others, *tools]) for e in AT_THE_WINDOW), *((e, tools) for e in LIFTS_A_STOP)
    ):
        [pattern] = route_patterns([entry])
        mine = {route for route in routes if pattern.fullmatch(route)}
        assert mine, f"{entry} names no route any more."
        for route in mine:
            method, path = route.split(" ", 1)
            assert is_excluded(path, method)
            assert not await closed(route, window)
            for headers, more in callers:
                assert await closed(route, headers, **more), (route, headers, more)
                # A route's own pattern also takes a path with a line break behind it.
                assert await closed(route + "\n", headers, **more), route
    # What is added below the vault is closed as well; reading and the person's terminal are not.
    assert await closed("POST /api/trust/vault/tomorrow", KEY)
    assert not await closed("GET /api/trust/vault/tomorrow", KEY)
    for entry in LIFTS_A_STOP:
        assert not await closed(entry, KEY)


async def _socket(app: FastAPI, headers: dict[str, str]) -> list[dict[str, Any]]:
    """What a client that opens ``/live`` with ``headers`` gets sent."""
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "websocket.connect" if not sent else "websocket.disconnect"}

    async def send(message: Any) -> None:
        sent.append(message)

    named = {**headers, "host": "127.0.0.1"}
    scope = {
        "type": "websocket", "path": "/live", "query_string": b"", "client": ("127.0.0.1", 5),
        "headers": [(k.lower().encode(), v.encode()) for k, v in named.items()],
    }
    await app(scope, receive, send)
    return sent


async def test_the_boundary_of_the_app_asks_the_table() -> None:
    from dodaios.ui.web.surface_security import SurfaceSecurity

    app = FastAPI()

    @app.websocket("/live")
    async def live(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.send_text("driven")

    @app.post("/write")
    def write() -> dict[str, bool]:
        return {"ok": True}

    app.add_middleware(SurfaceSecurity)
    store = AgentChatStore(":memory:")
    app.state.agent_chat = SimpleNamespace(store=store)
    thread = store.create_session(provider="x", model="m", effort="", cwd=".").session_id
    store.set_thread_owner(thread, owner_session="society:maker", owner_agent="maker")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        for chat in ("society:maker", "society:maker:with:bob", thread):
            assert (await client.post("/write", headers=_chat(chat))).status_code == 403
            closed = (await _socket(app, _chat(chat)))[-1]
            assert closed["code"] == 4403 and "agent's chat" in closed["reason"]
        assert (await client.post("/write", headers=_chat("society:jarvis"))).status_code == 200
        assert "driven" in [message.get("text") for message in await _socket(app, KEY)]
    store.close()


@pytest.fixture
def memory_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FastAPI]:
    from dodaios.ui.web import personal_memory_routes, soul_routes
    from dodaios.ui.web.mcp_server_routes import build_mcp_asgi_app

    app = FastAPI()
    app.include_router(personal_memory_routes.router)
    app.include_router(soul_routes.router)
    app.mount("/api/control/mcp", build_mcp_asgi_app())
    app.add_middleware(caller_gate)
    store = AgentChatStore(":memory:")
    app.state.agent_chat = SimpleNamespace(store=store)
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: app)
    vault = MemoryVault(tmp_path / "vault.db")
    vault_runtime.set_active(vault)
    app.state.vault = vault
    yield app
    vault_runtime.set_active(None)
    store.close()


async def test_the_assistants_app_actions_keep_the_memory_and_a_key_from_outside_does_not(
    memory_app: FastAPI,
) -> None:
    from dodaios.api_v1.registry import get_registry
    from dodaios.mcp.dodaios_tools_server import CHAT_SESSION_REF
    from dodaios.plugins.tool.app_action import RunAppActionTool

    fact = memory_app.state.vault.remember("Lives in Lisbon.", "profile").memory
    items = "/api/memory/vault/items"
    calls: list[tuple[str, str, Any]] = [
        ("PUT", "/api/memory/vault/pause", {"minutes": 5}),
        ("GET", "/api/memory/vault", None),
        ("GET", items, None),
        ("GET", f"{items}/{fact.id}/history", None),
        ("POST", f"{items}/{fact.id}/pin", {"pinned": True}),
        ("GET", "/api/memory/vault/export", None),
        ("PUT", f"{items}/{fact.id}", {"text": "Lives in Oslo."}),
    ]

    async def as_chat(chat: str | None) -> tuple[set[int | None], list[str]]:
        token = CHAT_SESSION_REF.set(chat)
        try:
            tool = RunAppActionTool()
            answers = {(await tool._request(m, p, {}, body))[0] for m, p, body in calls}
            _, soul = await tool._request("GET", "/api/soul", {}, None)
            by_v1 = await get_registry().invoke("memory.search", {"q": "Lisbon"}, app=memory_app)
            assert by_v1["ok"] is (chat is None)
        finally:
            CHAT_SESSION_REF.reset(token)
        return answers, [page["id"] for page in soul.get("files", ())]

    assert await as_chat("society:maker") == ({403}, [])
    assert [m.text for m in memory_app.state.vault.list()] == ["Lives in Lisbon."]
    # A spoken turn names no chat.
    assert await as_chat(None) == ({200}, ["soul", "instructions", "memory", "user"])
    assert [m.text for m in memory_app.state.vault.list()] == ["Lives in Oslo."]

    outside = httpx.ASGITransport(app=memory_app)
    async with httpx.AsyncClient(transport=outside, base_url="http://127.0.0.1") as client:
        for named in (KEY, _chat("society:jarvis"), {**KEY, "dodaios.app_call": "assistant"}):
            for method, path, body in calls:
                answer = await client.request(method, path, headers=named, json=body)
                assert answer.status_code == 403
            files = (await client.get("/api/soul", headers=named)).json()["files"]
            assert [page["id"] for page in files] == ["soul", "instructions"]


async def test_a_tool_with_its_own_routes_works_in_an_agents_chat(
    memory_app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``artifacts`` and its like: the agent's tool rules decided, the model picks no route."""
    from dodaios.brain.lead_api import call_app_api
    from dodaios.mcp.dodaios_tools_server import CHAT_SESSION_REF
    from dodaios.plugins.tool.app_action import RunAppActionTool

    memory_app.add_api_route("/api/outputs", lambda: {"runs": []}, methods=["GET"])
    token = CHAT_SESSION_REF.set("society:maker")
    try:
        assert await call_app_api("GET", "/api/outputs") == (200, {"runs": []})
        assert (await RunAppActionTool()._request("GET", "/api/outputs", {}, None))[0] == 403
    finally:
        CHAT_SESSION_REF.reset(token)


def test_a_tool_client_that_names_no_chat_is_not_the_assistant(
    memory_app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It holds the key; ``run-app-action`` stays offered to it, without the memory."""
    from dodaios.mcp import dodaios_tools_server as server
    from dodaios.plugins.tool.app_action import RunAppActionTool

    class Gateway:
        def catalog(self, **_: Any) -> list[Any]:
            return [SimpleNamespace(name="pause", description="", input_schema={}, risk_tier="ask")]

        async def execute(self, _name: str, _args: Any, _request: Any) -> Any:
            status, _ = await RunAppActionTool()._request("GET", "/api/memory/vault", {}, None)
            return SimpleNamespace(success=True, output={"status": status}, error=None)

    monkeypatch.setattr(server, "_gateway", Gateway)
    call = {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "pause", "arguments": {}},
    }
    accept = {"accept": "application/json, text/event-stream"}
    with TestClient(memory_app) as client:
        for named, status in ((KEY, "403"), (_chat("society:jarvis"), "200")):
            answer = client.post("/api/control/mcp/", headers={**named, **accept}, json=call)
            assert answer.status_code == 200 and status in answer.text, answer.text


def test_a_coding_thread_of_the_person_keeps_the_memory_and_can_hand_work_over(
    memory_app: FastAPI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The planned CLI turn names its thread; an agent's thread and a made-up one get nothing."""
    import json

    from dodaios.agent_chat import dodaios_harness, runner_cli
    from dodaios.mcp import dodaios_tools_server as server

    kept = {
        "memory-search", "memory-forget", "remember", "update_profile", "recall",
        "delegate-to-agent", "agentic-ide-fanout", "agentic-ide-spawn-terminals",
    }
    names = [*sorted(kept), "set_config_value", "society_ask_user", "spawn-worker"]
    called = ("recall", "delegate-to-agent", "agentic-ide-fanout", "agentic-ide-spawn-terminals")
    ran: list[tuple[str, Any]] = []

    class Gateway:
        def catalog(self, **_: Any) -> list[Any]:
            return [
                SimpleNamespace(name=name, description="", input_schema={}, risk_tier="safe")
                for name in names
            ]

        async def execute(self, name: str, _args: Any, request: Any) -> Any:
            ran.append((name, request.config_snapshot))
            return SimpleNamespace(success=True, output="found", error=None)

    monkeypatch.setattr(server, "_gateway", Gateway)
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(runner_cli, "codex_argv_prefix", lambda: ["codex"])
    monkeypatch.setattr(runner_cli, "read_codex_models", lambda **_: None)
    monkeypatch.setattr(runner_cli, "_registry_env", lambda agent, base: dict(base))
    monkeypatch.setattr(dodaios_harness, "endpoint", lambda: "http://127.0.0.1:1/mcp/")
    store = memory_app.state.agent_chat.store
    mine, theirs = (
        store.create_session(provider="x", model="m", effort="", cwd=".").session_id
        for _ in range(2)
    )
    store.set_thread_owner(theirs, owner_session="society:maker", owner_agent="maker")

    def sent(planner: Any, thread: str) -> dict[str, str]:
        with dodaios_harness.for_thread(thread):
            argv = planner(
                prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="", resume=None
            ).argv
        if "--mcp-config" in argv:
            config = json.loads(argv[argv.index("--mcp-config") + 1])
            headers = config["mcpServers"]["dodaios"]["headers"]
            return {k: v for k, v in headers.items() if k != "Authorization"}
        table = next((a for a in argv if ".http_headers=" in a), "")
        return dict(re.findall(r'"([^"]+)"="([^"]+)"', table))

    def rpc(client: TestClient, headers: dict[str, str], method: str, **params: Any) -> Any:
        accept = {**KEY, **headers, "accept": "application/json, text/event-stream"}
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return client.post("/api/control/mcp/", headers=accept, json=body).json()["result"]

    with TestClient(memory_app) as client:
        for planner in (runner_cli.plan_claude, runner_cli.plan_glm, runner_cli.plan_codex):
            for thread, offered in (
                (mine, kept), (theirs, set()), ("made-up", set()), ("society:maker", set()),
                ("", set()),
            ):
                headers = sent(planner, thread)
                assert set(headers) == ({"X-Dodaios-Thread"} if thread else set())
                named = control_key.turn_of_key(headers.get("X-Dodaios-Thread"))
                assert named == ((thread, "") if thread else None), "signed by the app"
                tools = {tool["name"] for tool in rpc(client, headers, "tools/list")["tools"]}
                assert tools == offered | {"society_ask_user"}
                for name in called:
                    answer = rpc(client, headers, "tools/call", name=name, arguments={"id": "x"})
                    assert answer["isError"] is not bool(offered)
    # Only the offer differs: no approval card waits in such a turn, as in any other client's.
    assert ran == [(name, {}) for name in called] * 3


def test_only_a_threads_own_signed_name_gives_its_bypass_to_a_call(
    memory_app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every coding thread holds the app's key, so a bare name may be another thread's."""
    from dodaios.agent_chat.approval_bridge import ChatApprovalBridge, ChatGrant, approval_ref
    from dodaios.core.bus import EventBus
    from dodaios.mcp import dodaios_tools_server as server
    from dodaios.safety.bypass import bypass_counts

    ran: list[tuple[str, bool]] = []

    class Gateway:
        def catalog(self, **_: Any) -> list[Any]:
            return [SimpleNamespace(name="pay", description="", input_schema={}, risk_tier="ask")]

        async def execute(self, _name: str, _args: Any, request: Any) -> Any:
            ran.append((request.config_snapshot.get("approval_ref", ""), bypass_counts()))
            return SimpleNamespace(success=True, output="ok", error=None)

    async def card(*_args: Any) -> str:
        return "deny"

    monkeypatch.setattr(server, "_gateway", Gateway)
    chat = memory_app.state.agent_chat
    free, asking = (
        chat.store.create_session(provider="x", model="m", effort="", cwd=".").session_id
        for _ in range(2)
    )
    bridge = ChatApprovalBridge(EventBus())
    monkeypatch.setattr(chat, "_bridge", bridge, raising=False)
    for thread, stance in ((free, "bypass"), (asking, "ask")):
        bridge.arm(approval_ref(thread), ChatGrant(thread, "t", stance, set(), card))
    key = control_key.get_control_key() or ""
    named = {thread: control_key.turn_key(key, thread, "") for thread in (free, asking)}
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "pay", "arguments": {}}}
    forged = control_key.turn_key("another key", free, "")
    with TestClient(memory_app) as client:
        for name in (named[free], free, named[asking], forged):
            headers = {**KEY, "accept": "application/json, text/event-stream"}
            answer = client.post(
                "/api/control/mcp/", headers={**headers, "X-Dodaios-Thread": name}, json=call
            )
            assert answer.status_code == 200, answer.text
        # The name is no key: it opens nothing by itself.
        bare = {"Authorization": f"Bearer {named[free]}", "accept": "*/*"}
        assert client.post("/api/control/mcp/", headers=bare, json=call).status_code == 401
    assert ran == [
        (approval_ref(free), True), ("", False), (approval_ref(asking), False), ("", False),
    ], "a name the app did not sign borrows no thread's Bypass, and no thread's card"
