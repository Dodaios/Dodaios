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

#: Routes the app-action catalog keeps from the assistant, one per reason.
KEPT = [
    "/api/brain/switch",  # only the person switches the main brain (the provider lock)
    "/api/self-build/pause",  # the self-building loop's kill switch
    "/api/self-build/settings",  # its limits
    "/api/control/restart",  # the raw control plane
    "/api/secrets/openai",  # credentials
    "/api/self-improvement/locks",  # the person's locks on what the assistant learned
    "/api/self-improvement/locks/remove",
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
def test_the_assistant_still_reaches_every_other_route() -> None:
    seen: list[str] = []
    assert _client(seen).request("GET", "/api/tasks") == {"ok": True}
    assert _client(seen).request("POST", "/api/self-build/undo/b1") == {"ok": True}
    assert seen == ["/api/tasks", "/api/self-build/undo/b1"]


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
