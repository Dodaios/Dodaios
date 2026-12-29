"""An app action runs its own route, whatever its arguments are.

An action is judged by its path template (excluded, blocked, its tier), while the
server routes the finished path. ``..``, a slash or a sibling's name in a value
used to lead to another route: the control key, a session token, a blocked action.
"""

from __future__ import annotations

import inspect
import re
from typing import Any

import httpx
import pytest
from fastapi import APIRouter, FastAPI

from dodaios.app_actions import catalog as catalog_mod
from dodaios.app_actions.catalog import build_catalog
from dodaios.app_actions.policy import set_mode
from dodaios.brain.lead_api import call_app_api
from dodaios.brain.team_thread_tool import TeamThreadTool
from dodaios.commands.registry import get_command, get_registry
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig, SafetyConfig
from dodaios.plugins.tool.app_action import RunAppActionTool
from dodaios.plugins.tool.app_command import RegistryCommandTool
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor
from dodaios.ui.web.server import WebServer


class _Runtime:
    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def resolve_transport(self) -> httpx.ASGITransport:
        return httpx.ASGITransport(app=self._app)

    def control_key(self) -> None:
        return None


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> FastAPI:
    application, router = FastAPI(), APIRouter(prefix="/api")
    hits: list[str] = []
    application.state.hits = hits

    def route(method: str, path: str, name: str) -> None:
        async def handler(**_values: str) -> dict[str, str]:
            hits.append(name)
            return {"value": "made-up"}

        handler.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
            [
                inspect.Parameter(field, inspect.Parameter.KEYWORD_ONLY, annotation=str)
                for field in re.findall(r"\{(\w+)", path)
            ]
        )
        router.add_api_route(path, handler, methods=[method], operation_id=name)

    route("GET", "/control/api-key", "control-key")  # kept from the assistant
    route("GET", "/friends/all", "everyone")
    route("GET", "/friends/{friend_id}", "friend")
    route("GET", "/friends/{friend_id}/messages", "messages")
    route("GET", "/friends/{friend_id}/token", "token")  # kept from the assistant
    route("GET", "/skills/{name}/resources/{kind}/{filename:path}", "resource")
    route("DELETE", "/friends/{friend_id}", "unfriend")
    route("DELETE", "/trust/vault/secrets/{env}", "vault")  # kept from the assistant
    route("POST", "/designs", "design")
    route("DELETE", "/skills/{name}", "skill-delete")
    route("DELETE", "/skills/{name}/history", "skill-history")
    route("GET", "/team-threads/{team_id}", "team")
    route("POST", "/team-threads/{team_id}/stop", "team-stop")
    route("POST", "/trust/resume-everything", "resume")  # kept from the assistant
    application.include_router(router)
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    monkeypatch.setattr(catalog_mod, "_cache", {})
    monkeypatch.setattr(catalog_mod, "_pointer_cache", {})
    monkeypatch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: application)
    monkeypatch.setattr("dodaios.core.control_key.get_control_key", lambda: None)
    return application


def _executor(*whitelist: str) -> ToolExecutor:
    safety = SafetyConfig()
    safety.whitelist.commands = list(whitelist)
    bus = EventBus()
    return ToolExecutor(
        bus, RiskTierEvaluator(safety), ApprovalWorkflow(bus), default_timeout_s=0.1
    )


async def _run(app: FastAPI, action: str, **params: str) -> Any:
    assert action in build_catalog(app.openapi())
    return await _executor().execute(
        RunAppActionTool(runtime=_Runtime(app)), {"action_id": action, "params": params}
    )


@pytest.mark.parametrize(
    ("action", "params"),
    [
        ("resource", {"name": "..", "kind": "..", "filename": "control/api-key"}),
        ("resource", {"name": "x", "kind": "docs", "filename": "../../../../control/api-key"}),
        ("friend", {"friend_id": "f1/token"}),
        ("friend", {"friend_id": "f1/messages"}),
        ("friend", {"friend_id": "../control/api-key"}),
        ("friend", {"friend_id": "all"}),
        ("unfriend", {"friend_id": "../trust/vault/secrets/OWNER_TOKEN"}),
    ],
)
async def test_a_value_never_leads_to_another_route(app: FastAPI, action, params) -> None:
    result = await _run(app, action, **params)
    assert app.state.hits == []
    assert not result.success and "nothing ran" in str(result.error)


async def test_ordinary_values_still_run(app: FastAPI) -> None:
    for value in ("f 1%", "a.b", "..notes", "what?", "#1", "f%2Fmessages", "é"):
        assert (await _run(app, "friend", friend_id=value)).success, value
    nested = await _run(app, "resource", name="s", kind="docs", filename="a/b.md")
    assert nested.success
    assert app.state.hits == ["friend"] * 7 + ["resource"]


async def test_a_registry_command_stays_on_its_route(app: FastAPI) -> None:
    tool = RegistryCommandTool(get_command("skill-delete"), _Runtime(app))
    result = await tool.execute({"name": "notes/history"}, None)
    assert not result.success and app.state.hits == []
    assert (await tool.execute({"name": "notes"}, None)).success


async def test_a_blocked_endpoint_stays_blocked_for_a_whitelisted_command(app: FastAPI) -> None:
    set_mode("design", "block")
    tool = RegistryCommandTool(get_command("design-save"), _Runtime(app))
    result = await _executor("design-save*").execute(tool, {})
    assert app.state.hits == []
    assert not result.success


_TO_RESUME = [
    "x/../../trust/resume-everything?",
    "x/../../trust/resume-everything#",
    "../trust/resume-everything?",
    "x/%2e%2e/%2E./trust/resume-everything?",
]


@pytest.mark.parametrize("team_id", _TO_RESUME)
async def test_a_team_id_never_leads_to_another_route(app: FastAPI, team_id: str) -> None:
    for args in ({"action": "stop"}, {"action": "status"}, {"action": "answer", "text": "go"}):
        result = await _executor().execute(TeamThreadTool(), {**args, "team_id": team_id})
        assert not result.success and app.state.hits == []
    # The one door of every tool that wraps a route, whatever its caller built.
    status, reason = await call_app_api("POST", f"/api/team-threads/{team_id}/stop")
    assert status is None and "nothing was sent" in reason
    assert app.state.hits == []


async def test_an_ordinary_team_id_reaches_its_thread(app: FastAPI) -> None:
    for args in ({"action": "stop"}, {"action": "status"}):
        assert (await _executor().execute(TeamThreadTool(), {**args, "team_id": "tm-1"})).success
    assert app.state.hits == ["team-stop", "team"]


def test_a_command_finds_its_route_before_the_routes_are_loaded(monkeypatch, tmp_path) -> None:
    """The desktop app loads a group of routes with the first request to it."""
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path)
    server = WebServer(JarvisConfig(), bus=EventBus(), defer_feature_routes=True)
    server._finish_app_setup(server.app)
    monkeypatch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: server.app)
    commands = [c for c in get_registry() if c.path_params]
    assert {"mission-result", "skill-enable"} <= {c.id for c in commands}
    for command in commands:
        values = dict.fromkeys(command.path_params, "m1")
        finished = re.sub(r"\{\w+\}", "m1", command.path)
        assert catalog_mod.fill_path(command.method, command.path, values) == finished
        for value in ("..", "../x", "m1/other"):
            with pytest.raises(ValueError, match="nothing ran"):
                other = {**values, command.path_params[0]: value}
                catalog_mod.fill_path(command.method, command.path, other)
    assert not any(group.materialized for group in server._lazy_route_manager.groups)
