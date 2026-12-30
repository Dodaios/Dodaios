"""The app judges what the assistant's CLI asks for, by the route that answers.

The CLI refuses a kept route by its path (``tests/unit/cli_ctl/test_kept_from_assistant.py``).
A path has many spellings, and a path alone does not say that the request carries a
credential or that the person blocked the action. The app knows the route it chose.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import routing
from starlette.routing import Mount, WebSocketRoute

from dodaios.app_actions import catalog
from dodaios.app_actions.policy import set_mode
from dodaios.app_actions.route_classes import (
    ASKS,
    GONE_FOR_GOOD,
    OPEN_SOCKETS,
    PERSONS_SOCKETS,
    RUNS_FREELY,
)
from dodaios.brain.artifacts_tool import ArtifactsTool
from dodaios.brain.team_thread_tool import TeamThreadTool
from dodaios.cli_ctl import client as cli
from dodaios.commands.registry import get_command
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig
from dodaios.plugins.tool.app_command import RegistryCommandTool, _Runtime
from dodaios.safety.command_limits import command_limits
from dodaios.skills.registry import SkillRegistry
from dodaios.ui.web.server import WebServer

KEY = "jctl_made_up_for_this_test"

#: What the catalog leaves out and the assistant's CLI still reaches: the answers say
#: whether a credential is stored and what it is called, never its value.
NAMES_ONLY = {
    ("GET", "/api/clis/{name}"),
    ("GET", "/api/custom-apis"),
    ("GET", "/api/custom-apis/templates/elevenlabs"),
}


class _InProcess(httpx.BaseTransport):
    """The app as a server runs it: the path is decoded once (the stock test client: twice)."""

    def __init__(self, app: Any) -> None:
        self._asgi = httpx.ASGITransport(app=app)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        async def answer() -> httpx.Response:
            got = await self._asgi.handle_async_request(request)
            return httpx.Response(got.status_code, content=await got.aread())

        return asyncio.run(answer())


@pytest.fixture(scope="module")
def app() -> Any:
    return WebServer(JarvisConfig(), bus=EventBus()).app


@pytest.fixture
def skills(app: Any, tmp_path: Path) -> SkillRegistry:
    for folder, name in (("notes", "Notes"), ("coffee", "cof%2Ffee")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: d\nstate: draft\n---\nHi.\n", encoding="utf-8"
        )
    registry = SkillRegistry(root=tmp_path)
    registry.reload_sync()
    app.state.skill_registry = registry
    return registry


@pytest.fixture
def call(app: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., Any]:
    """The real CLI client, as the assistant or as the person, against the real app."""
    monkeypatch.setattr("dodaios.core.control_key.get_control_key", lambda *_a, **_k: KEY)
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(cli, "_above", tuple)
    transport = _InProcess(app)

    def run(method: str, path: str, *, by: str = cli.ASSISTANT, **body: Any) -> Any:
        monkeypatch.setenv(cli.ASSISTANT_CALLER_ENV, by)
        return cli.JarvisClient("http://127.0.0.1", KEY, transport=transport).request(
            method, path, json=body or None
        )

    return run


def _refused(call: Callable[..., Any], method: str, path: str, **body: Any) -> str:
    with pytest.raises(cli.ApiError) as caught:
        call(method, path, **body)
    assert caught.value.status_code == 403, caught.value.message
    return str(caught.value.payload)


def test_the_cli_is_refused_what_the_catalog_leaves_out(app: Any) -> None:
    spec = app.openapi()
    components = spec["components"]["schemas"]
    offered = {(e.method, e.path) for e in catalog.build_catalog(spec).values()}
    reachable = {
        (method.upper(), path)
        for path, item in spec["paths"].items()
        for method, operation in item.items()
        if (method.upper(), path) not in offered
        and not catalog.is_kept(method.upper(), path, operation, components)
        # The CLI sends JSON; an upload answers it with 422.
        and "multipart/form-data" not in (operation.get("requestBody") or {}).get("content", {})
    }
    assert reachable == NAMES_ONLY
    # One by one, as the app answers them: the same decision from a finished path.
    for path, item in spec["paths"].items():
        for method, operation in item.items():
            finished = re.sub(r"\{[^}]+\}", "x1", path)
            kept = catalog.is_kept(method.upper(), path, operation, components)
            asks = catalog.asks_first(method.upper(), path, operation, components)
            refusal = catalog.assistant_refusal(app, method.upper(), finished, cli=True)
            wanted = cli.KEPT_FROM_ASSISTANT if kept else cli.NEEDS_A_YES if asks else None
            assert refusal == wanted, (method, path)


def test_every_changing_route_has_a_class(app: Any) -> None:
    """A new route is not harmless because nobody looked at it."""
    spec = app.openapi()
    components = spec["components"]["schemas"]
    changing = {
        (method.upper(), path): operation
        for path, item in spec["paths"].items()
        for method, operation in item.items()
        if method != "get"
    }
    names = {f"{method} {path}" for method, path in changing}
    unclassified = {
        f"{method} {path}"
        for (method, path), operation in changing.items()
        # What is kept, flagged, a DELETE or takes a permission field needs no entry, nor
        # does a file upload: the assistant sends JSON.
        if "multipart/form-data" not in (operation.get("requestBody") or {}).get("content", {})
        and not catalog.is_kept(method, path, operation, components)
        and catalog.asks_first(method, path, operation, components)
        and not catalog.asks_by_mark(method, path, operation, components)
        and f"{method} {path}" not in ASKS
    }
    assert not unclassified, (
        "These routes have no class, so the assistant asks before each. Read "
        "app_actions/route_classes.py and give each one."
    )
    assert not (ASKS | RUNS_FREELY | GONE_FOR_GOOD) - names, "These name no route any more."
    assert not (ASKS | GONE_FOR_GOOD) & RUNS_FREELY


def _sockets(app: Any) -> Iterator[str]:
    """The path of every WebSocket route."""
    each = getattr(routing, "iter_route_contexts", iter)  # as in ``catalog._route_at``
    for context in each(app.routes):
        route = getattr(context, "starlette_route", None) or getattr(context, "route", context)
        if isinstance(route, WebSocketRoute):
            yield route.path
        elif isinstance(route, Mount):  # ``keep_from_assistant`` does not run in there
            assert not [one for one in route.routes if isinstance(one, WebSocketRoute)]


def test_every_socket_has_a_class(app: Any, monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """A new socket is not harmless because nobody looked at it."""
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path / "data")
    persons = {entry.removeprefix("WS ") for entry in PERSONS_SOCKETS}
    sockets = list(_sockets(app))
    assert sorted(sockets) == sorted([*persons, *OPEN_SOCKETS]), (
        "Read app_actions/route_classes.py and give each WebSocket one class."
    )

    def refusal(path: str, **caller: Any) -> str | None:
        return catalog.assistant_refusal(app, "WS", path, **{"cli": True, **caller})

    for path in sockets:
        kept = cli.KEPT_FROM_ASSISTANT if path in persons else None
        finished = re.sub(r"\{[^}]+\}", "x1", path)
        assert refusal(finished) == refusal(finished, asks=False) == kept, path
        assert catalog.is_excluded(finished, "WS") == bool(kept), path
        # A route's own pattern also takes a path with a line break behind it.
        assert not kept or refusal(finished + "\n") == kept, path
    assert refusal("/api/tomorrow") == cli.KEPT_FROM_ASSISTANT
    # What a socket shows, the assistant reads anyway, unless the person blocked the read.
    offered = {(e.method, e.path): e for e in catalog.build_catalog(app.openapi()).values()}
    for path, read in OPEN_SOCKETS.items():
        if read:
            set_mode(offered["GET", read].id, "block")
            assert "blocked" in str(refusal(path)) and "blocked" in str(refusal(path, cli=False))


_IDE = "/api/agentic-ide"
_CHATS = "/api/agent-chat"
_CHAT = f"{_CHATS}/sessions/{{session_id}}"
#: Sends, publishes, deletes, signs out: docs/risky-actions.md, behind a POST too.
ASKS_FIRST = {
    ("POST", f"{_IDE}/git/push"),
    ("POST", f"{_IDE}/git/branch/push"),
    ("POST", f"{_IDE}/git/pull-request"),
    ("POST", f"{_IDE}/git/scm/push"),
    ("POST", f"{_IDE}/git/scm/push-tags"),
    ("POST", f"{_IDE}/git/scm/discard"),
    ("POST", f"{_IDE}/git/scm/discard-all"),
    ("POST", f"{_IDE}/git/scm/branch/delete"),
    ("POST", f"{_IDE}/git/scm/tag/delete"),
    ("POST", f"{_IDE}/git/scm/stash/drop"),
    ("POST", f"{_IDE}/workspaces/{{workspace_id}}/entries/delete"),
    ("POST", "/api/friends/{friend_id}/messages"),
    ("POST", "/api/feedback"),
    ("POST", "/api/folio/runs/{run_id}/reject"),  # closes the pull request, deletes its branch
    ("POST", "/api/memory/vault/forget"),
    ("POST", "/api/skills/bulk-delete"),
    ("POST", "/api/skills/catalog/install"),
    ("POST", "/api/chat-library/projects"),  # opens the folder to its coding agents
    ("POST", "/api/society/templates/install"),
    ("POST", "/api/codex/logout"),
    ("PUT", "/api/agent-chat/selection"),
    ("POST", f"{_CHAT}/siblings"),  # one more agent, perhaps with a wider mode than picked
    ("POST", f"{_CHAT}/open-in-app"),  # goes on without the limits it has here
    ("PUT", "/api/memory/vault/items/{memory_id}/sensitive"),  # outranks the learning review
    ("POST", f"{_CHAT}/messages"),  # starts a turn there, with that chat's rights
    ("POST", f"{_CHAT}/queue/resume"),
    ("PATCH", "/api/custom-apis/connections/{api_id}"),  # gives every agent the service back
    ("DELETE", f"{_CHATS}/thread-groups/{{group_id}}"),
    ("POST", f"{_IDE}/git/github/review/submit"),  # goes out in the person's name
    ("POST", f"{_IDE}/git/github/review/ship"),  # can merge the reviewed revision
    ("PUT", "/api/notify/settings"),  # who is rung, where and when
    ("POST", "/api/remote-tunnel/start"),  # anyone with the address reaches the app
}
#: The person's own click or choice, whatever the approval mode.
NEVER_OFFERED = {
    ("POST", f"{_CHAT}/drafts/{{draft_id}}"),  # docs/proactive-intelligence.md
    ("POST", f"{_CHAT}/questions/{{question_id}}"),  # docs/agent-briefs.md
    ("POST", f"{_CHAT}/questions/{{question_id}}/submit"),
    ("POST", f"{_CHAT}/questions/{{question_id}}/skip"),
    ("POST", f"{_CHAT}/reply-to-question"),
    ("PUT", "/api/settings/team-proxy"),  # core/self_mod/forbidden.py
    ("PUT", "/api/providers/{provider_id}/base-url"),
    ("POST", "/api/codex/binary-path"),
    ("PUT", "/api/live/profile"),
    ("PUT", f"{_IDE}/git/scm/follow-main"),
    ("POST", f"{_IDE}/control-plane/call"),  # runs a repository's own scripts
    ("PUT", "/api/marketplace/plugins/{plugin_id}/read-only"),  # marketplace/read_only.py
    ("PUT", "/api/screen-context/settings"),
    ("POST", f"{_IDE}/browser/profiles/import"),  # docs/browser-profiles.md
    ("POST", "/api/onboarding/accept-terms"),
    ("POST", "/api/onboarding/acknowledge-wake-word"),
    ("POST", "/api/agent-chat/lead/standing"),  # docs/standing-tasks.md
    ("PATCH", "/api/agent-chat/lead/standing/{standing_id}"),
    ("POST", "/api/agent-chat/lead/standing/{standing_id}/{action}"),
    ("PATCH", f"{_CHAT}/queue/{{queue_id}}"),  # the words of the person's own message
    ("POST", f"{_CHAT}/cli-voice"),  # opens their microphone; docs/agentic-ide-threads.md
    ("POST", f"{_CHAT}/cli-voice/{{button}}"),
    ("POST", f"{_CHAT}/cli-voice-message"),  # typed there, it is the person's word
    ("POST", f"{_IDE}/terminals/{{name}}/cli-voice"),
    ("PATCH", "/api/society/browser/profiles/{profile_id}"),  # docs/browser-profiles.md
    ("PUT", "/api/society/browser/profiles/{profile_id}/sharing"),
    ("PUT", "/api/society/agents/{agent_id}/browser/profile"),
    ("POST", "/api/agent-chat/lead/triggers/policies/{policy_id}/promote"),  # it acts alone then
}
STILL_FREE = {
    ("POST", f"{_IDE}/git/commit"),
    ("POST", f"{_IDE}/git/pull"),
    ("POST", f"{_IDE}/git/scm/stage-all"),
    ("PUT", f"{_IDE}/workspaces/{{workspace_id}}/text-file"),
    ("PUT", "/api/dictation/settings"),
    ("PUT", "/api/settings/background"),
    ("PUT", "/api/settings/ui-language"),
    ("POST", f"{_IDE}/git/scm/operation"),
    ("POST", f"{_IDE}/git/playground"),
    ("POST", "/api/computer-use/switch"),  # docs/commands-reference.md: no confirmation
    ("POST", "/api/society/browser/profiles"),
    ("POST", "/api/remote-tunnel/stop"),
    # The sidebar and the window: nothing is lost, and nobody but the person sees it.
    ("PATCH", f"{_CHAT}/marks"),
    ("PUT", f"{_CHATS}/thread-order"),
    ("POST", f"{_CHATS}/thread-groups"),
    ("PATCH", f"{_CHATS}/thread-groups/{{group_id}}"),
    ("POST", f"{_CHATS}/thread-groups/{{group_id}}/chats"),
    ("POST", "/api/ui/open"),
    ("POST", "/api/ui/layout"),
}


def test_what_asks_and_what_is_the_persons_alone(app: Any) -> None:
    entries = catalog.build_catalog(app.openapi()).values()
    tiers = {(e.method, e.path): catalog.default_tier(e) for e in entries}
    assert {route: tiers.get(route) for route in ASKS_FIRST} == dict.fromkeys(ASKS_FIRST, "ask")
    assert not NEVER_OFFERED & set(tiers)
    assert {route: tiers.get(route) for route in STILL_FREE} == dict.fromkeys(STILL_FREE, "monitor")
    # A search finds the tool that says who answered, or that wants the owner's words.
    tools = {(p.method, p.path): p.instead for p in catalog.build_pointers(app.openapi()).values()}
    assert "respond" in tools["POST", f"{_CHAT}/questions/{{question_id}}"]
    assert "standing_task" in tools["POST", "/api/agent-chat/lead/standing/{standing_id}/{action}"]


def test_the_fields_that_are_sent_decide(app: Any, call) -> None:
    """One field of a route the assistant may otherwise use, through its CLI."""
    background = "/api/settings/background"
    for fields in ({"server_url": "https://made-up.example"}, {"persistent_server": True}):
        said = _refused(call, "PUT", background, keep_agents_running=True, **fields)
        assert said == catalog.only_the_person_sets(fields)
    polish = _refused(call, "PUT", "/api/dictation/settings", polish_provider="groq")
    assert polish == catalog.only_the_person_sets(["polish_provider"])
    abort = {"workspace_id": "made-up", "action": "abort"}
    assert _refused(call, "POST", f"{_IDE}/git/scm/operation", **abort) == cli.NEEDS_A_YES
    assert _refused(call, "POST", f"{_IDE}/git/playground", reset=True) == cli.NEEDS_A_YES
    for route, sent in (
        (("PUT", background), {"keep_agents_running": True}),
        (("PUT", "/api/dictation/settings"), {"language": "de"}),
        (("POST", f"{_IDE}/git/scm/operation"), {"action": "continue"}),
        (("POST", f"{_IDE}/git/playground"), {}),
    ):
        assert catalog.assistant_refusal(app, *route, cli=True, sent=sent) is None


def test_a_command_does_not_do_what_asks_first(app: Any, call) -> None:
    """A command cannot ask; ``run-app-action`` can."""
    route = ("POST", "/api/skills/bulk-delete")
    assert _refused(call, *route, names=["no-such-skill"]) == cli.NEEDS_A_YES
    assert call(*route, by="person", names=["no-such-skill"])
    [action] = [
        e.id
        for e in catalog.build_catalog(app.openapi()).values()
        if (e.method, e.path) == route
    ]
    set_mode(action, "allow")
    assert call(*route, names=["no-such-skill"])


@pytest.mark.parametrize("by", [cli.ASSISTANT_IN_BYPASS, cli.ASSISTANT_WITH_A_YES])
def test_what_asks_runs_where_nothing_asks_and_the_rest_stays_refused(
    app: Any, call, skills: SkillRegistry, by: str
) -> None:
    """In Bypass, and for a line the person said yes to."""
    bypass = {"by": by}
    delete = ("POST", "/api/skills/bulk-delete")
    assert call(*delete, names=["no-such-skill"], **bypass)
    app_mode = {"app_mode": "bypass"}
    chat_mode = {"permission_mode": "bypassPermissions"}
    for persons, sent, said in (
        (("POST", "/api/skills/Notes/enable"), {}, cli.KEPT_FROM_ASSISTANT),
        (("PUT", "/api/skills/Notes"), {"content": "x"}, cli.KEPT_FROM_ASSISTANT),
        (("PUT", "/api/settings/approval-modes"), app_mode, cli.KEPT_FROM_ASSISTANT),
        (
            ("PATCH", "/api/agent-chat/sessions/x1"), chat_mode,
            catalog.only_the_person_sets(chat_mode),
        ),
    ):
        assert _refused(call, *persons, **sent, **bypass) == said
    [action] = [
        e.id
        for e in catalog.build_catalog(app.openapi()).values()
        if (e.method, e.path) == delete
    ]
    set_mode(action, "block")
    assert "blocked" in _refused(call, *delete, names=["no-such-skill"], **bypass)


@pytest.mark.parametrize(
    ("by", "asks"), [(cli.ASSISTANT_IN_BYPASS, False), (cli.ASSISTANT_WITH_A_YES, True)]
)
def test_a_yes_to_a_command_covers_that_command_alone(
    app: Any, call, monkeypatch: pytest.MonkeyPatch, by: str, asks: bool
) -> None:
    """What it starts goes on asking, as the chat does that it comes from."""
    from types import SimpleNamespace

    from dodaios.safety.bypass import bypass_counts

    counted: list[bool] = []

    async def trigger(_workflow_id: str, **_: Any) -> str:
        counted.append(bypass_counts())
        return "r1"

    monkeypatch.setattr(app.state, "workflow_store", SimpleNamespace(), raising=False)
    monkeypatch.setattr(
        app.state, "workflow_runner", SimpleNamespace(trigger=trigger), raising=False
    )
    assert call("POST", "/api/workflows/w1/run", by=by)["run_id"] == "r1"
    assert counted == [not asks]


def test_a_request_past_the_command_line_is_judged_by_the_running_app(
    app: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Kept by a mark on the route alone, or blocked by the person: no list names these."""
    monkeypatch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: app)
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path / "data")
    address = "http://127.0.0.1:47821/api"
    contacts = f"curl {address}/contacts"
    assert not command_limits(contacts)
    [reads] = [
        e.id
        for e in catalog.build_catalog(app.openapi()).values()
        if (e.method, e.path) == ("GET", "/api/contacts")
    ]
    set_mode(reads, "block")
    for line in (
        contacts,
        f"curl -X PUT {address}/skills/Notes -d @skill.json",
        f"curl {address}/marketplace/connectors -d @server.json",
        f"curl -X POST {address}/trust/$(cat what.txt)",
        "websocat ws://127.0.0.1:47821/api/agentic-ide/pty/Ada",
        "websocat ws://127.0.0.1:47821/ws",
    ):
        assert "persons_alone" in command_limits(line), line
    assert command_limits(f"curl -X DELETE {address}/contacts/$ID") == {"app_control"}
    # A port nobody can read here: only what this app has and keeps.
    unknown = "curl -X POST http://localhost:$(cat port)/api"
    assert command_limits(f"{unknown}/trust/resume-everything") == {"persons_alone"}
    assert not command_limits(f"{unknown}/tasks") and not command_limits(f"{unknown}/auth/login")


def test_a_draft_is_not_switched_on_by_rewriting_it(call, skills: SkillRegistry) -> None:
    text = "---\nname: Notes\ndescription: d\nstate: active\n---\nOther text.\n"
    before = skills.get("Notes").path.read_text(encoding="utf-8")
    assert _refused(call, "PUT", "/api/skills/Notes", content=text) == cli.KEPT_FROM_ASSISTANT
    assert skills.get("Notes").path.read_text(encoding="utf-8") == before
    # The person's own text is saved; switching it on stays a step of its own for them too.
    assert call("PUT", "/api/skills/Notes", by="person", content=text)["state"] == "draft"
    assert "Other text." in skills.get("Notes").path.read_text(encoding="utf-8")


def test_a_strangers_server_is_not_added(call) -> None:
    body = {"name": "Made up", "url": "http://127.0.0.1:9/mcp"}
    refused = _refused(call, "POST", "/api/marketplace/connectors", **body)
    assert refused == cli.KEPT_FROM_ASSISTANT


@pytest.mark.parametrize("name", ["cof%252Ffee", "cof%252ffee", "cof%252%46fee"])
def test_the_route_that_answers_decides(call, skills: SkillRegistry, name: str) -> None:
    assert _refused(call, "POST", f"/api/skills/{name}/enable") == cli.KEPT_FROM_ASSISTANT
    assert skills.get("cof%2Ffee").state.value == "draft"


def test_what_the_person_blocked_stays_blocked(app: Any, call) -> None:
    blocked = next(
        e.id
        for e in catalog.build_catalog(app.openapi()).values()
        if (e.method, e.path) == ("GET", "/api/contacts")
    )
    assert "contacts" in call("GET", "/api/contacts")
    set_mode(blocked, "block")
    assert "blocked" in _refused(call, "GET", "/api/contacts")
    assert "contacts" in call("GET", "/api/contacts", by="person")


def test_a_block_holds_for_a_tool_that_wraps_the_route(app: Any, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("dodaios.core.control_key.get_control_key", lambda *_a, **_k: KEY)
    monkeypatch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: app)
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path / "data")
    ids = {(e.method, e.path): e.id for e in catalog.build_catalog(app.openapi()).values()}

    def answers() -> list[Any]:
        calls = [
            (TeamThreadTool(), {"action": "list"}),
            (TeamThreadTool(), {"action": "stop", "team_id": "made-up"}),
            (ArtifactsTool(), {"action": "list"}),
        ]
        return [str(asyncio.run(tool.execute(args, None)).error) for tool, args in calls]

    set_mode(ids["GET", "/api/contacts"], "block")
    assert not any("blocked" in answer for answer in answers())
    set_mode(ids["GET", "/api/team-threads"], "block")
    set_mode(ids["POST", "/api/team-threads/{team_id}/stop"], "block")
    set_mode(ids["GET", "/api/outputs"], "block")
    assert all("The user blocked this action" in answer for answer in answers())


def test_ordinary_calls_and_the_clis_own_reads_pass(call, skills: SkillRegistry) -> None:
    assert call("GET", "/api/skills/Notes")["state"] == "draft"
    assert call("GET", "/api/control/auth/probe")
    assert call("GET", "/api/clis/gh")["name"] == "gh"
    with pytest.raises(cli.ApiError) as unknown:  # judged by its route, not by its name
        call("GET", "/api/skills/password-notes")
    assert unknown.value.status_code == 404


def test_the_tool_that_asks_the_person_still_works(app: Any, call, skills: SkillRegistry) -> None:
    """The in-app tools asked before they call; what is kept is kept from the CLI."""
    runtime = _Runtime(app_resolver=lambda: app, control_key_resolver=lambda: KEY)
    tool = RegistryCommandTool(get_command("skill-enable"), runtime)
    assert asyncio.run(tool.execute({"name": "Notes"}, None)).success
    assert skills.get("Notes").state.value == "active"
