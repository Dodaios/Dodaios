"""Every app action for Jarvis, under the person's per-action policy."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI, UploadFile
from pydantic import BaseModel

from dodaios.app_actions import catalog as catalog_mod
from dodaios.app_actions import history
from dodaios.app_actions.catalog import build_catalog, default_tier
from dodaios.app_actions.policy import effective_tier, load_policy, set_mode
from dodaios.plugins.tool.app_action import FindAppActionTool, RunAppActionTool
from dodaios.ui.web.app_actions_routes import router as app_actions_router


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(app_actions_router)
    seen: dict[str, Any] = {}

    @app.post("/api/workspace/panes/{pane_id}/rename", tags=["agentic-ide"])
    async def rename_pane(pane_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Give a terminal pane a new title."""
        seen["rename"] = (pane_id, body)
        return {"ok": True, "title": body.get("title")}

    @app.get("/api/skills", tags=["skills"])
    async def list_skills(limit: int = 10) -> dict[str, Any]:
        """List installed skills."""
        return {"skills": [], "limit": limit}

    @app.delete("/api/skills/{name}", tags=["skills"])
    async def delete_skill(name: str) -> dict[str, Any]:
        """Delete one skill."""
        return {"deleted": name}

    @app.post("/api/secrets/{key}", tags=["settings"])
    async def store_secret(key: str) -> dict[str, Any]:
        return {"ok": True}

    app.state.seen = seen
    return app


class _Runtime:
    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def resolve_transport(self) -> httpx.ASGITransport:
        return httpx.ASGITransport(app=self._app)

    def control_key(self) -> None:
        return None


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    application = _app()
    monkeypatch.setattr(catalog_mod, "_cache", {})
    monkeypatch.setattr(catalog_mod, "_pointer_cache", {})
    monkeypatch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: application, raising=False)
    harmless = "POST /api/workspace/panes/{pane_id}/rename"  # a made-up route needs a class too
    monkeypatch.setattr(catalog_mod, "RUNS_FREELY", catalog_mod.RUNS_FREELY | {harmless})
    return application


def _id(app: FastAPI, path: str, method: str) -> str:
    for entry in build_catalog(app.openapi()).values():
        if entry.path == path and entry.method == method:
            return entry.id
    raise AssertionError(f"{method} {path} not in catalog")


def test_catalog_offers_actions_but_never_secrets_or_its_own_policy(app: FastAPI) -> None:
    catalog = build_catalog(app.openapi())
    paths = {e.path for e in catalog.values()}
    assert "/api/workspace/panes/{pane_id}/rename" in paths
    assert "/api/secrets/{key}" not in paths
    assert not any(p.startswith("/api/app-actions") for p in paths)


def test_remote_commands_ask_and_the_brain_switch_is_never_offered() -> None:
    """A prompt-injected page must not reach a shell on the person's server or
    flip the user-only main-brain switch through run-app-action."""
    from dodaios.ui.web.computers_routes import router as computers_router

    application = FastAPI()
    application.include_router(computers_router)

    @application.post("/api/brain/switch", tags=["providers"])
    async def brain_switch() -> dict[str, Any]:
        return {"ok": True}

    catalog = build_catalog(application.openapi())
    by_route = {(e.method, e.path): e for e in catalog.values()}
    for path in ("run", "power", "install"):
        entry = by_route[("POST", f"/api/computers/{{computer_id}}/{path}")]
        assert default_tier(entry) == "ask", path
    assert ("POST", "/api/brain/switch") not in by_route


def test_what_belongs_to_the_owner_is_no_free_action() -> None:
    """The owner's cards, stops, switches and logins are not the assistant's to
    settle; what lasts or cannot be undone asks as its neighbours do."""
    from dodaios.ui.web import (
        agent_chat_routes,
        chat_library_routes,
        computers_routes,
        notify_routes,
        provider_routes,
        settings_routes,
        skills_routes,
        society_routes,
        trust_routes,
    )

    application = FastAPI()
    for module in (
        agent_chat_routes, chat_library_routes, computers_routes, notify_routes, provider_routes,
        settings_routes, skills_routes, society_routes, trust_routes,
    ):  # fmt: skip
        application.include_router(module.router)
    spec = application.openapi()
    tiers = {(e.method, e.path): default_tier(e) for e in build_catalog(spec).values()}
    chat = "/api/agent-chat/sessions/{session_id}"
    for method, path in (
        ("PUT", "/api/settings/team-proxy"),
        ("PUT", "/api/providers/{provider_id}/base-url"),
        ("POST", "/api/trust/resume-everything"),
        ("DELETE", "/api/trust/stop-holds"),
        ("POST", "/api/agent-chat/lead/standing"),
        ("PATCH", "/api/agent-chat/lead/standing/{standing_id}"),
        ("POST", "/api/agent-chat/lead/standing/{standing_id}/{action}"),
        ("POST", "/api/agent-chat/lead/triggers/policies/{policy_id}/promote"),
        ("POST", f"{chat}/questions/{{question_id}}"),
        ("POST", f"{chat}/questions/{{question_id}}/submit"),
        ("POST", f"{chat}/questions/{{question_id}}/skip"),
        ("POST", f"{chat}/reply-to-question"),
        ("POST", f"{chat}/drafts/{{draft_id}}"),
        ("POST", "/api/computers/{computer_id}/github"),
        ("POST", "/api/computers/{computer_id}/copy-login"),
        ("POST", "/api/computers/{computer_id}/claude-token"),
    ):
        assert method.lower() in spec["paths"][path], path
        assert (method, path) not in tiers, path
    for method, path in (
        ("POST", "/api/society/agents"),
        ("POST", "/api/society/templates/install"),
        ("POST", "/api/society/starters/install"),
        ("POST", "/api/society/seeds/apply"),
        ("PUT", "/api/agent-chat/lead/triggers"),
        ("PUT", "/api/notify/settings"),
        ("POST", "/api/chat-library/projects"),
        ("POST", "/api/skills/catalog/install"),
        ("POST", "/api/skills/bulk-delete"),
    ):
        assert tiers[(method, path)] == "ask", path
    # Reading stays free, and so does the stop itself.
    assert tiers[("GET", "/api/notify/settings")] == "safe"
    assert tiers[("GET", "/api/agent-chat/lead/standing")] == "safe"
    assert tiers[("POST", "/api/trust/stop-everything")] == "monitor"


def test_what_stands_for_the_persons_own_click_or_words_is_kept_back() -> None:
    """A sent draft goes out as approved by the person, and a posted message arrives
    as theirs and starts a turn. The control-plane call ran the project scripts that
    are left out under their own path."""
    from dodaios.ui.web.agent_chat_routes import router as chat_router
    from dodaios.ui.web.agentic_ide_git_routes import router as git_router
    from dodaios.ui.web.control_plane_mcp_routes import router as control_plane_router

    application = FastAPI()
    for router in (chat_router, control_plane_router, git_router):
        application.include_router(router)
    routes = {(m.upper(), p) for p, item in application.openapi()["paths"].items() for m in item}
    offered = {(e.method, e.path): e for e in build_catalog(application.openapi()).values()}
    chat = "/api/agent-chat/sessions/{session_id}"
    for route in (
        ("POST", chat + "/drafts/{draft_id}"),
        ("PATCH", chat + "/queue/{queue_id}"),
        ("POST", "/api/agentic-ide/control-plane/call"),
        ("POST", "/api/agentic-ide/git/project-scripts/run"),
    ):
        assert route in routes and route not in offered, route
    for route in (("POST", chat + "/messages"), ("POST", chat + "/queue/resume")):
        assert default_tier(offered[route]) == "ask", route
    # Neighbours keep what they had.
    assert default_tier(offered[("GET", chat + "/queue")]) == "safe"
    assert ("POST", "/api/agentic-ide/control-plane/verify-visual") in offered


def test_coding_panes_are_reached_only_through_the_addressed_workspace_tool() -> None:
    """The pane prompt and fan-out routes pick a pane by call-sign in the front
    workspace, with no delivery receipt; voice removed the tools wrapping them
    for that reason, and run-app-action must not hand them back."""
    from dodaios.ui.web.agentic_ide_routes import router as ide_router

    application = FastAPI()
    application.include_router(ide_router)
    by_route = {(e.method, e.path) for e in build_catalog(application.openapi()).values()}
    assert ("POST", "/api/agentic-ide/terminals/{name}/prompt") not in by_route
    assert ("POST", "/api/agentic-ide/fanout") not in by_route
    # Nor the routes that open a grid workspace or grid terminals: a new coding
    # agent is workspace-orchestrate create, which opens a chat thread unless
    # the person asked for the grid (live 2026-11-12: the lead opened a grid
    # workspace through "Open an Agentic-IDE workspace" instead).
    assert ("POST", "/api/agentic-ide/session") not in by_route
    assert ("POST", "/api/agentic-ide/terminals") not in by_route
    assert ("POST", "/api/agentic-ide/terminals/batch") not in by_route
    # Other pane actions stay offered under the person's policy.
    assert ("POST", "/api/agentic-ide/terminals/{name}/interrupt") in by_route


async def test_a_search_for_opening_a_coding_agent_answers_with_the_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live 2026-11-12: asked for a new Claude Code agent with a model and an
    effort, the lead searched "add terminal to workspace with model effort".
    The routes are not app actions, so it found nothing and built the agent
    from other raw routes. The search now names the tool that does the job."""
    from dodaios.ui.web.agent_chat_routes import router as chat_router
    from dodaios.ui.web.agentic_ide_routes import router as ide_router

    application = FastAPI()
    application.include_router(ide_router)
    application.include_router(chat_router)
    monkeypatch.setattr(catalog_mod, "_cache", {})
    monkeypatch.setattr(catalog_mod, "_pointer_cache", {})
    monkeypatch.setattr(
        "dodaios.core.runtime_refs.get_web_app", lambda: application, raising=False
    )

    found = await FindAppActionTool().execute(
        {"query": "add terminal to workspace with model effort", "area": "agentic-ide"}, None
    )

    assert found.success
    [pointer] = found.output["use_instead"]
    assert "workspace-orchestrate" in pointer["use"] and "create" in pointer["use"]
    assert "chat thread" in pointer["use"]
    assert "Open one more terminal" in pointer["not_an_app_action"]
    # The pointer is not something to run.
    ids = {action["action_id"] for action in found.output["actions"]}
    assert not ids & set(catalog_mod.live_pointers())
    refused = await RunAppActionTool(_Runtime(application)).execute(
        {"action_id": next(iter(catalog_mod.live_pointers()))}, None
    )
    assert not refused.success

    # The raw thread route stays an action, and says what to use for a coding agent.
    found = await FindAppActionTool().execute({"query": "create chat session"}, None)
    session = next(a for a in found.output["actions"] if a["title"] == "Create a chat session")
    assert "workspace-orchestrate" in session["instead"]


def test_default_tiers_read_safe_change_monitor_delete_ask(app: FastAPI) -> None:
    catalog = build_catalog(app.openapi())
    tiers = {(e.method, e.path): default_tier(e) for e in catalog.values()}
    assert tiers[("GET", "/api/skills")] == "safe"
    assert tiers[("POST", "/api/workspace/panes/{pane_id}/rename")] == "monitor"
    assert tiers[("DELETE", "/api/skills/{name}")] == "ask"


def test_an_agent_that_flips_a_switch_of_the_owner_asks_first() -> None:
    """What may act on an outside event is the owner's to say, whoever types it in."""
    from dodaios.ui.web.agent_chat_routes import router as chat_router

    application = FastAPI()
    application.include_router(chat_router)
    lead = "/api/agent-chat/lead"
    tiers = {
        (e.method, e.path): default_tier(e) for e in build_catalog(application.openapi()).values()
    }
    assert tiers[("GET", f"{lead}/triggers")] == "safe"
    for switch in (("PUT", f"{lead}/triggers"), ("PUT", f"{lead}/prepared/settings")):
        assert tiers[switch] == "ask", switch
    # Nor does it let a policy act alone, not even after a yes.
    assert ("POST", f"{lead}/triggers/policies/{{policy_id}}/promote") not in tiers


def test_the_persons_mode_wins_and_can_be_cleared(app: FastAPI) -> None:
    entry = build_catalog(app.openapi())[_id(app, "/api/skills/{name}", "DELETE")]
    set_mode(entry.id, "allow")
    assert effective_tier(entry) == "monitor"
    set_mode(entry.id, "block")
    assert effective_tier(entry) == "block"
    set_mode(entry.id, None)
    assert entry.id not in load_policy() and effective_tier(entry) == "ask"


@pytest.mark.parametrize("field", ["recording_microphone", "recording_system_audio"])
def test_what_a_screen_recording_hears_is_a_setting_like_its_quality(
    field: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The assistant may switch it, as every other setting of a recording; the change is logged."""
    from dodaios.ui.web.appshot_routes import SettingsPatch, router

    application = FastAPI()
    application.include_router(router)
    monkeypatch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: application)
    assert field in SettingsPatch.model_fields
    tool = RunAppActionTool(_Runtime(application))
    action = {"action_id": _id(application, "/api/appshot/settings", "PUT")}
    tiers = {
        tool.risk_tier_for_args({**action, "params": {"body": body}})
        for body in ({field: True}, {"recording_fps": 30})
    }
    assert tiers == {"monitor"}


@pytest.mark.parametrize(
    ("path", "sent", "tier"),
    [
        ("/api/appshot/settings", {"enabled": True}, "block"),
        # Keeping only the newest deletes the others.
        ("/api/appshot/settings", {"keep_newest": 1, "recording_fps": 30}, "ask"),
        ("/api/appshot/settings", {"keep_newest": 0}, "monitor"),
        # Whoever answers the phone there says yes to a card.
        ("/api/notify/settings", {"urgent_call": {"phone_number": "+15550100"}}, "block"),
        ("/api/notify/settings", {"quiet_hours": {"enabled": True}}, "ask"),
    ],
)
async def test_one_field_of_a_setting_can_be_the_persons(
    path: str, sent: dict[str, Any], tier: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.ui.web import appshot_routes, notify_routes

    application = FastAPI()
    application.include_router(appshot_routes.router)
    application.include_router(notify_routes.router)
    monkeypatch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: application)
    tool = RunAppActionTool(_Runtime(application))
    call = {"action_id": _id(application, path, "PUT"), "params": {"body": sent}}
    assert tool.risk_tier_for_args(call) == tier
    if tier == "block":
        refused = await tool.execute(call, None)
        assert refused.error == catalog_mod.only_the_person_sets([next(iter(sent))])


def test_the_settings_tool_leaves_screen_looks_alone() -> None:
    from dodaios.core.self_mod.forbidden import is_forbidden

    for name in ("enabled", "include_default_patterns", "ocr_enabled"):
        assert is_forbidden(f"screen_context.{name}"), name
    assert not is_forbidden("appshot.recording_fps")


def test_a_change_without_a_class_asks_first() -> None:
    application = FastAPI()

    @application.post("/api/made-up/publish")
    async def publish() -> dict[str, Any]:
        return {}

    [entry] = build_catalog(application.openapi()).values()
    assert default_tier(entry) == "ask"


@pytest.mark.parametrize(
    "params", [{"body": {"polish_provider": "groq"}}, {"polish_provider": "groq"}]
)
async def test_the_provider_lock_holds_for_app_actions(params: dict[str, Any], monkeypatch) -> None:
    """The other keys of the same route stay free (``core/self_mod/provider_lock.py``)."""
    from dodaios.ui.web.dictation_routes import router

    application = FastAPI()
    application.include_router(router)
    monkeypatch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: application)
    tool = RunAppActionTool(_Runtime(application))
    action = {"action_id": _id(application, "/api/dictation/settings", "PUT")}
    assert tool.risk_tier_for_args({**action, "params": params}) == "block"
    refused = await tool.execute({**action, "params": params}, None)
    assert refused.error == catalog_mod.only_the_person_sets(["polish_provider"])
    assert tool.risk_tier_for_args({**action, "params": {"body": {"language": "de"}}}) == "monitor"


@pytest.mark.parametrize("flat", [True, False])
def test_one_field_or_value_can_decide(flat: bool, monkeypatch) -> None:
    from dodaios.ui.web import agentic_ide_git_routes, agentic_ide_scm_routes, settings_routes

    application = FastAPI()
    application.include_router(settings_routes.router)
    application.include_router(agentic_ide_git_routes.router)
    application.include_router(agentic_ide_scm_routes.router)
    monkeypatch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: application)
    merge = _id(application, "/api/agentic-ide/git/scm/operation", "POST")

    def tier(action_id: str, **body: Any) -> str:
        params = body if flat else {"body": body}
        return RunAppActionTool().risk_tier_for_args({"action_id": action_id, "params": params})

    background = _id(application, "/api/settings/background", "PUT")
    assert tier(background, server_url="https://made-up.example") == "block"
    assert tier(background, keep_agents_running=True, persistent_server=True) == "block"
    assert tier(background, keep_agents_running=True) == "monitor"
    # Aborting a merge throws away the conflicts solved so far; continuing does not.
    assert tier(merge, workspace_id="w", action="abort") == "ask"
    assert tier(merge, workspace_id="w", action="continue") == "monitor"
    # Opening the playground keeps what was made in it; a reset deletes it.
    playground = _id(application, "/api/agentic-ide/git/playground", "POST")
    assert tier(playground, reset=True) == "ask"
    assert tier(playground, reset=False) == "monitor"
    set_mode(merge, "allow")
    assert tier(merge, workspace_id="w", action="abort") == "monitor"


async def test_find_then_run_an_action_in_process(app: FastAPI) -> None:
    found = await FindAppActionTool().execute({"query": "rename pane"}, None)
    assert found.success
    first = found.output["actions"][0]
    assert first["title"] == "Rename Pane" and first["runs"] == "freely"

    tool = RunAppActionTool(runtime=_Runtime(app))
    result = await tool.execute(
        {"action_id": first["action_id"], "params": {"pane_id": "p1", "body": {"title": "API"}}},
        None,
    )
    assert result.success, result.error
    assert app.state.seen["rename"] == ("p1", {"title": "API"})
    assert history.recent(1)[0]["outcome"] == "ran"


async def test_a_blocked_action_never_runs(app: FastAPI) -> None:
    action_id = _id(app, "/api/workspace/panes/{pane_id}/rename", "POST")
    set_mode(action_id, "block")
    tool = RunAppActionTool(runtime=_Runtime(app))
    assert tool.risk_tier_for_args({"action_id": action_id}) == "block"
    result = await tool.execute({"action_id": action_id, "params": {"pane_id": "p1"}}, None)
    assert not result.success and "blocked" in (result.error or "")
    assert "rename" not in app.state.seen
    assert history.recent(1)[0]["outcome"] == "blocked"


def test_a_read_is_described_as_a_read_and_a_change_as_a_change(app: FastAPI) -> None:
    """Live voice keys replay and supersession on this: a GET read as a change
    was answered from an earlier call's result instead of being read again."""
    tool = RunAppActionTool(runtime=_Runtime(app))
    read = {"action_id": _id(app, "/api/skills", "GET")}
    change = {"action_id": _id(app, "/api/workspace/panes/{pane_id}/rename", "POST")}
    delete = {"action_id": _id(app, "/api/skills/{name}", "DELETE")}
    assert tool.describe_args(read)["level"] == "read"
    for args in (change, delete, {"action_id": "nope"}):
        assert tool.describe_args(args)["level"] == "modify"
    # A read-only chat still refuses every app action, reads included.
    from dodaios.core.tool_read_only import allows_read

    assert allows_read(tool, read) is False
    # The person's mode still decides whether a read runs at all.
    set_mode(read["action_id"], "block")
    assert tool.risk_tier_for_args(read) == "block"


async def test_query_parameters_and_unknown_ids(app: FastAPI) -> None:
    tool = RunAppActionTool(runtime=_Runtime(app))
    listed = await tool.execute(
        {"action_id": _id(app, "/api/skills", "GET"), "params": {"limit": 3}}, None
    )
    assert listed.output["response"]["limit"] == 3
    unknown = await tool.execute({"action_id": "nope"}, None)
    assert not unknown.success and "find-app-action" in (unknown.error or "")


async def test_settings_routes_list_set_and_show_history(app: FastAPI) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        listed = (await client.get("/api/app-actions")).json()
        assert listed["count"] == len(build_catalog(app.openapi()))
        action_id = listed["actions"][0]["id"]
        changed = await client.put(f"/api/app-actions/{action_id}/mode", json={"mode": "ask"})
        assert changed.json()["tier"] == "ask"
        assert (await client.put("/api/app-actions/nope/mode", json={})).status_code == 404
        history.record(action_id, "ran", "x")
        rows = (await client.get("/api/app-actions/history")).json()["history"]
        assert rows[0]["action"] == action_id


async def test_history_names_a_voice_command_and_links_its_permission(app: FastAPI) -> None:
    @app.get("/api/skills/brief", tags=["skills"])
    async def skills_brief() -> dict[str, Any]:
        """Brief skill list."""
        return {"skills": []}

    history.record("skills-list", "ran", "x", via="app-command")
    history.record("no-such-command", "failed", "x")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        rows = (await client.get("/api/app-actions/history?limit=2")).json()["history"]
    unknown, command = rows
    assert command["title"] == "List installed skills"
    assert command["area"] == "skills" and command["kind"] == "read"
    assert command["catalog_id"] == _id(app, "/api/skills/brief", "GET")
    assert unknown["title"] == "no-such-command" and unknown["catalog_id"] is None


@pytest.mark.parametrize("area", ["IDE", "IDE panes and workspaces", "agentic-ide", "nonsense"])
async def test_area_is_a_hint_not_an_exact_slug(app: FastAPI, area: str) -> None:
    # Live 2026-10-01: the model passed the human label from the description
    # and an exact slug match hid every action.
    found = await FindAppActionTool().execute({"query": "rename pane", "area": area}, None)
    assert found.success
    assert found.output["actions"][0]["title"] == "Rename Pane"


class _Hook(BaseModel):
    url: str
    webhook_token: str


class _NewComputer(BaseModel):
    host: str
    password: str


class _Usage(BaseModel):
    tokens_in: int
    max_tokens: int


class _Session(BaseModel):
    permission_mode: str


def test_actions_carrying_a_credential_are_never_offered() -> None:
    # AP-2: the URL alone hid neither a webhook route returning its token nor
    # a computer route taking a password.
    application = FastAPI()

    @application.get("/api/tasks/{task_id}/webhook-connection", response_model=_Hook)
    async def hook(task_id: str) -> _Hook:
        return _Hook(url="", webhook_token="")

    @application.post("/api/computers")
    async def add_computer(body: _NewComputer) -> dict[str, Any]:
        return {}

    @application.get("/api/usage", response_model=_Usage)
    async def usage() -> _Usage:
        return _Usage(tokens_in=0, max_tokens=0)

    @application.patch("/api/agent-chat/sessions/{sid}")
    async def patch_session(sid: str, body: _Session) -> dict[str, Any]:
        return {}

    catalog = build_catalog(application.openapi())
    routes = {(e.method, e.path): e for e in catalog.values()}
    assert ("GET", "/api/tasks/{task_id}/webhook-connection") not in routes
    assert ("POST", "/api/computers") not in routes
    assert ("GET", "/api/usage") in routes
    assert default_tier(routes[("PATCH", "/api/agent-chat/sessions/{sid}")]) == "ask"


async def test_a_misspelled_parameter_is_refused_before_anything_runs(app: FastAPI) -> None:
    action_id = _id(app, "/api/skills", "GET")
    tool = RunAppActionTool(runtime=_Runtime(app))
    result = await tool.execute({"action_id": action_id, "params": {"limt": 3}}, None)
    assert not result.success and result.output["executed"] is False
    assert "limt" in (result.error or "") and "limit" in (result.error or "")
    ran = await tool.execute({"action_id": action_id, "params": {"limit": 3}}, None)
    assert ran.success and ran.output["response"]["limit"] == 3


def test_a_long_response_is_shortened_into_valid_json() -> None:
    import json

    from dodaios.plugins.tool.app_action import _MAX_RESPONSE_CHARS, _trim

    big = {"items": [{"name": f"skill-{i}", "notes": "x" * 300} for i in range(500)]}
    trimmed = _trim(big)
    assert trimmed["truncated"] is True
    assert len(json.dumps(trimmed)) <= _MAX_RESPONSE_CHARS + 100
    assert trimmed["data"]["items"][0]["name"] == "skill-0"
    assert trimmed["data"]["items"][-1].endswith("more")


def test_a_file_upload_is_not_offered_as_an_action() -> None:

    application = FastAPI()

    @application.post("/api/skills/upload")
    async def upload(file: UploadFile) -> dict[str, Any]:
        return {}

    paths = {e.path for e in build_catalog(application.openapi()).values()}
    assert "/api/skills/upload" not in paths


def _real_routes() -> dict[tuple[str, str], Any]:
    from dodaios.ui.web import (
        marketplace_routes,
        mcp_routes,
        skills_routes,
        society_routes,
        tasks_routes,
        trust_routes,
    )

    application = FastAPI()
    for module in (
        marketplace_routes, mcp_routes, skills_routes, society_routes, tasks_routes, trust_routes
    ):
        application.include_router(module.router)
    entries = build_catalog(application.openapi()).values()
    return {(e.method, e.path): e for e in entries}


def test_what_a_person_approves_each_time_is_never_an_app_action() -> None:
    """The command asks a person; the raw route behind it would not."""
    from dodaios.commands.registry import get_registry
    from dodaios.safety.risk_tier import _HUMAN_APPROVAL_TOOLS

    offered = _real_routes()
    commands = {(c.method, c.path) for c in get_registry() if c.id in _HUMAN_APPROVAL_TOOLS}
    assert commands
    kept = commands | {
        ("POST", "/api/marketplace/community/plugins/{plugin_id}/install"),
        *(("POST", f"/api/mcps/{{name}}/{verb}") for verb in ("enable", "start", "check")),
        ("POST", "/api/skills/{name}/enable"),
        # It may propose a wider rule for itself, never approve it.
        ("POST", "/api/society/agents/{agent_id}/review/{item_id}/{decision}"),
        # Only the owner lifts the owner's stop (dodaios/safety/stop_hold.py).
        ("POST", "/api/trust/resume-everything"),
        ("DELETE", "/api/trust/stop-holds"),
    }
    assert not kept & set(offered)
    # Reading, switching off and stopping stay app actions.
    for still in (
        ("GET", "/api/mcps"),
        ("POST", "/api/mcps/{name}/disable"),
        ("POST", "/api/skills/{name}/disable"),
        ("DELETE", "/api/marketplace/community/install/{item_id}"),
        ("GET", "/api/trust/stop-holds"),
        ("POST", "/api/trust/stop-everything"),
    ):
        assert still in offered


def test_a_routine_that_pre_authorizes_plugins_asks_first() -> None:
    """``plugin_grants`` answers later approvals of the routine's own calls."""
    assert default_tier(_real_routes()[("POST", "/api/tasks")]) == "ask"


async def test_a_refused_call_leaves_no_argument_in_the_history(app: FastAPI) -> None:
    from fastapi import Body

    @app.put("/api/agent-chat/lead/brief", tags=["agent-chat"], summary="Set the lead brief")
    def put_brief(enabled: bool = Body(embed=True)) -> dict[str, bool]:
        return {"ok": enabled}

    action_id = _id(app, "/api/agent-chat/lead/brief", "PUT")
    result = await RunAppActionTool(_Runtime(app)).execute(
        {"action_id": action_id, "params": {"body": {"enabled": "CANARY private note"}}}, None
    )
    assert not result.success and "CANARY" in str(result.error)  # the caller still learns why
    row = history.recent(1)[0]
    assert (row["action"], row["outcome"]) == (action_id, "failed")
    assert row["detail"] == "HTTP 422: body.enabled bool_parsing"
    history.reset_for_tests()  # the next read comes from the file
    assert history.recent(1)[0]["detail"] == "HTTP 422: body.enabled bool_parsing"


async def test_a_body_beside_params_is_refused_not_dropped(app: FastAPI) -> None:
    hits: list[str] = []

    @app.post("/api/thing/{tid}/start")
    async def start(tid: str) -> dict[str, Any]:
        hits.append(tid)
        return {"ok": True}

    args = {"action_id": _id(app, "/api/thing/{tid}/start", "POST"), "params": {"tid": "1"}}
    tool = RunAppActionTool(_Runtime(app))
    refused = await tool.execute({**args, "body": {"dry_run": True}}, None)
    assert not refused.success and hits == []
    assert (await tool.execute(args, None)).success and hits == ["1"]


async def test_an_endpoint_offered_through_its_command_alone_keeps_the_persons_mode() -> None:
    """``skill-enable`` and ``marketplace-install`` are no app actions any more."""
    from fastapi.testclient import TestClient

    from dodaios.commands.registry import get_command
    from dodaios.plugins.tool.app_command import RegistryCommandTool
    from dodaios.ui.web.skills_routes import router as skills_router

    application = FastAPI()
    application.include_router(app_actions_router)
    application.include_router(skills_router)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: application)
        action = "enable_skill_api_skills__name__enable_post"
        client = TestClient(application)
        answer = client.put(f"/api/app-actions/{action}/mode", json={"mode": "block"}).json()
        assert answer == {"id": action, "mode": "block", "tier": "block"}
        tool = RegistryCommandTool(get_command("skill-enable"), _Runtime(application))
        assert tool.risk_tier_for_args({"name": "x"}) == "block"
        cleared = client.put(f"/api/app-actions/{action}/mode", json={"mode": None}).json()
        assert cleared["mode"] is None
