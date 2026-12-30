"""The app's CLI refuses what the app keeps from the assistant, when the assistant runs it.

The assistant's CLI tool starts the same program the person uses in a terminal,
and that program holds the control key. So the routes the app keeps from the
assistant (credentials, the control plane, the kill switches, the brain switch)
must be refused by the program itself when the tool started it: in the client,
before anything is sent, whatever the spelling of the path; and in the
generated ``api`` commands, which must not even offer them. The person's own
terminal is unchanged.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

import httpx
import pytest

from dodaios.cli_ctl import dynamic
from dodaios.cli_ctl.client import (
    ASSISTANT,
    ASSISTANT_CALLER_ENV,
    KEPT_FROM_ASSISTANT,
    ApiError,
    JarvisClient,
    route_path,
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

#: Routes the app-action catalog keeps from the assistant, one per reason.
KEPT = [
    "/api/brain/switch",  # only the person switches the main brain (the provider lock)
    "/api/self-build/pause",  # the self-building loop's kill switch
    "/api/self-build/settings",  # its limits
    "/api/control/restart",  # the raw control plane
    "/api/secrets/openai",  # credentials
    "/api/self-improvement/locks",  # the person's locks on what the assistant learned
    "/api/self-improvement/locks/remove",
    "/api/trust/resume-everything",  # only the owner lifts the owner's stop
    # A person approves these each time, through a tool that asks.
    "/api/mcps/files/enable",
    "/api/marketplace/community/install/three-bullet-brief",
    "/api/skills/notes/enable",
]


def _client(seen: list[str]) -> JarvisClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"ok": True})

    return JarvisClient(
        base_url="http://test", control_key="jctl_k", transport=httpx.MockTransport(handler)
    )


@pytest.fixture
def as_assistant(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ASSISTANT_CALLER_ENV, ASSISTANT)


@pytest.mark.usefixtures("as_assistant")
@pytest.mark.parametrize("path", KEPT)
def test_the_assistant_is_refused_before_anything_is_sent(path: str) -> None:
    seen: list[str] = []
    with pytest.raises(ApiError) as caught:
        _client(seen).request("POST", path, json={"x": 1})
    assert caught.value.status_code == 403
    assert caught.value.message == KEPT_FROM_ASSISTANT
    assert seen == []


@pytest.mark.usefixtures("as_assistant")
@pytest.mark.parametrize(
    "spelling",
    [
        "/api/brain/switch/",
        "/API/Brain/Switch",
        "/api/brain/%73witch",
        "/api//brain/switch",
        "api/brain/switch",
        "/api/brain/switch?force=1",
        "/api/brain/switch#x",
        "http://test/api/brain/switch",
    ],
)
def test_no_spelling_of_a_kept_route_gets_through(spelling: str) -> None:
    seen: list[str] = []
    with pytest.raises(ApiError):
        _client(seen).request("POST", spelling)
    assert seen == []


@pytest.mark.usefixtures("as_assistant")
@pytest.mark.parametrize(
    ("base", "path"),
    [
        ("http://test", "//x/api/brain/switch"),
        ("http://test", "x:/api/brain/switch"),
        ("http://test/api/brain/switch?x=", "/api/tasks"),
        ("http://test/api/control/", "/api/tasks"),
        ("http://test", "/api/skills/../control/api-key"),
    ],
)
def test_the_url_that_is_sent_decides(base: str, path: str) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={})

    client = JarvisClient(base, "jctl_k", transport=httpx.MockTransport(handler))
    with pytest.raises(ApiError):
        client.request("POST", path, json={})
    assert seen == []


@pytest.mark.parametrize(
    "path", ["/api/brain/switch", "/api/settings/approval-modes", "/api/trust/vault/secrets/X"]
)
def test_the_mark_reaches_the_program_the_cli_tool_starts(path: str) -> None:
    """A real child process: importing ``dodaios`` renames ``DODAIOS_`` variables first."""
    code = (
        "import sys; from dodaios.cli_ctl.client import kept_from_assistant as kept; "
        "print(kept(sys.argv[1]), kept('/api/tasks'))"
    )
    done = subprocess.run(
        [sys.executable, "-c", code, path],
        env={**os.environ, ASSISTANT_CALLER_ENV: ASSISTANT},
        capture_output=True, encoding="utf-8", timeout=60, check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert done.stdout.split() == ["True", "False"]


@pytest.mark.usefixtures("as_assistant")
def test_every_operation_marked_not_an_app_action_is_refused() -> None:
    from dodaios.api_v1 import routes as api_v1_routes
    from dodaios.ui.web import (
        agentic_ide_routes,
        marketplace_routes,
        mcp_routes,
        self_improvement_routes,
        skills_routes,
    )

    marked = [
        (method, re.sub(r"\{[^}]+\}", "x1", route.path))
        for module in (
            agentic_ide_routes, api_v1_routes, marketplace_routes, mcp_routes,
            self_improvement_routes, skills_routes,
        )
        for route in module.router.routes
        if (getattr(route, "openapi_extra", None) or {}).get("x-jarvis-exclude")
        for method in route.methods
    ]
    assert len(marked) > 10
    seen: list[str] = []
    for method, path in marked:
        with pytest.raises(ApiError):
            _client(seen).request(method, path)
    assert seen == []


@pytest.mark.usefixtures("as_assistant")
def test_the_clis_own_two_reads_stay_open() -> None:
    seen: list[str] = []
    for path in ("/api/openapi.json", "/api/control/auth/probe"):
        assert _client(seen).request("GET", path) == {"ok": True}
        with pytest.raises(ApiError):
            _client(seen).request("POST", path)
    assert len(seen) == 2


@pytest.mark.usefixtures("as_assistant")
def test_the_assistant_still_reaches_every_other_route() -> None:
    seen: list[str] = []
    assert _client(seen).request("GET", "/api/tasks") == {"ok": True}
    assert _client(seen).request("POST", "/api/self-build/undo/b1") == {"ok": True}
    # Taking access away, or reading beside a kept change, is no such step.
    others = [
        ("POST", "/api/mcps/files/disable"), ("POST", "/api/skills/notes/disable"),
        ("DELETE", "/api/marketplace/community/install/x"), ("GET", "/api/trust/stop-holds"),
        ("GET", "/api/agentic-ide/terminals"),
        # A word of the catalog in a name is not a credential.
        ("GET", "/api/docs/providers-and-api-keys"), ("GET", "/api/skills/password-notes"),
    ]
    for method, path in others:
        assert _client(seen).request(method, path) == {"ok": True}
    assert seen == ["/api/tasks", "/api/self-build/undo/b1", *(path for _, path in others)]


@pytest.mark.parametrize("value", ["", "person", "assistantx"])
def test_the_persons_terminal_is_unchanged(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(ASSISTANT_CALLER_ENV, value)
    seen: list[str] = []
    for path in KEPT:
        assert _client(seen).request("POST", path) == {"ok": True}
    assert seen == KEPT


def test_route_path_is_the_path_the_server_routes() -> None:
    assert route_path("/api//brain/%73witch/?a=1#b") == "/api/brain/switch"
    assert route_path("api/tasks") == "/api/tasks"
    assert route_path("/") == "/"


_SPEC = {
    "openapi": "3.1.0",
    "info": {"version": "1"},
    "paths": {
        "/api/tasks": {"get": {"tags": ["tasks"], "operationId": "list_tasks"}},
        "/api/self-build/pause": {"post": {"tags": ["self-build"], "operationId": "pause"}},
        "/api/self-build/undo/{build_id}": {
            "post": {
                "tags": ["self-build"],
                "operationId": "undo",
                "parameters": [
                    {
                        "name": "build_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
            }
        },
        "/api/agentic-ide/fanout": {
            "post": {"tags": ["agentic-ide"], "operationId": "fanout", "x-jarvis-exclude": True}
        },
    },
}


def _offered(group: object) -> dict[str, set[str]]:
    return {
        name: set(sub.commands)  # type: ignore[attr-defined]
        for name, sub in group.commands.items()  # type: ignore[attr-defined]
    }


@pytest.mark.usefixtures("as_assistant")
def test_the_assistants_api_commands_never_offer_a_kept_route() -> None:
    offered = _offered(dynamic.build_api_group(_SPEC, lambda *a, **k: None))
    assert offered == {"tasks": {"list-tasks"}, "self-build": {"undo"}}


def test_the_persons_api_commands_are_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ASSISTANT_CALLER_ENV, raising=False)
    offered = _offered(dynamic.build_api_group(_SPEC, lambda *a, **k: None))
    assert offered == {
        "tasks": {"list-tasks"},
        "self-build": {"pause", "undo"},
        "agentic-ide": {"fanout"},
    }
