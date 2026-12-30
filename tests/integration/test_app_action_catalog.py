"""The app actions an agent is offered, on the app's real route list.

An agent has only ``find-app-action`` to find what the person asked for. A vague
summary or an old route with the same words is enough to lose an action, so everyday
requests are kept here with the action each one means. The other way to lose one is a
name: a field called ``token`` takes a route out of the catalog, whatever it holds.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from dodaios.app_actions import catalog as catalog_mod
from dodaios.app_actions.catalog import (
    ActionEntry,
    _carries_secret,
    build_catalog,
    is_excluded,
)
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig
from dodaios.plugins.tool.app_action import FindAppActionTool
from dodaios.ui.web.server import WebServer

_ROOT = Path(__file__).resolve().parents[2]
_CHAT = "/api/agent-chat/sessions/{session_id}"
_MARKS = f"PATCH {_CHAT}/marks"
_GROUPS = "/api/agent-chat/thread-groups"
_OPEN = "POST /api/ui/open"
_LAYOUT = "POST /api/ui/layout"
_IDE = "/api/agentic-ide"

REQUESTS: dict[str, str] = {
    # The sidebar's chats.
    "pin chat": _MARKS,
    "archive chat": _MARKS,
    "flag chat": _MARKS,
    "rename chat": _MARKS,
    "reorder chats": "PUT /api/agent-chat/thread-order",
    "group chats": f"POST {_GROUPS}",
    "create chat group sidebar": f"POST {_GROUPS}",
    "move chat to group": f"POST {_GROUPS}/{{group_id}}/chats",
    "list chats": "GET /api/agent-chat/sessions",
    "search chats": "GET /api/agent-chat/sessions/search",
    "delete chat": f"DELETE {_CHAT}",
    "create chat session": "POST /api/agent-chat/sessions",
    "fork chat": f"POST {_CHAT}/fork",
    "send message to chat": f"POST {_CHAT}/messages",
    "switch chat model": f"PATCH {_CHAT}",
    "change reasoning effort": f"PATCH {_CHAT}",
    # The window.
    "open settings page": _OPEN,
    "open chat": _OPEN,
    "new chat": _OPEN,
    "open file in side panel": _OPEN,
    "collapse sidebar": _LAYOUT,
    "hide sidebar": _LAYOUT,
    "fold project in sidebar": _LAYOUT,
    "open diff changes panel": _LAYOUT,
    "open git panel": _LAYOUT,
    "split view side by side": _LAYOUT,
    "zoom app": _LAYOUT,
    "full screen": "POST /api/window/fullscreen",
    "minimize window": "POST /api/window/command",
    # Looks, language, sound.
    "change theme": "PUT /api/settings/appearance",
    "switch to dark mode": "PUT /api/settings/appearance",
    "switch design look": "PUT /api/designs/active",
    "change interface language": "PUT /api/settings/ui-language",
    "switch app language to German": "PUT /api/settings/ui-language",
    "set volume": "PUT /api/settings/tts-volume",
    "mute assistant": "POST /api/settings/speaker-mute",
    "microphone device": "PUT /api/settings/audio-devices",
    "wake word": "POST /api/settings/wake-word/activation",
    "start call": "POST /api/voice/call",
    "hang up call": "POST /api/voice/hangup",
    # Settings and data.
    "quiet hours notifications": "PUT /api/notify/settings",
    "turn off notifications": "PUT /api/notify/settings",
    "change keyboard shortcut": "PUT /api/settings/keybindings",
    "keep computer awake": "PUT /api/settings/keep-awake",
    "check for app update": "GET /api/update/status",
    "create reminder": "POST /api/notify/reminders",
    "remember fact memory": "POST /api/memory/vault/items",
    "undo memory forget": "POST /api/memory/vault/undo/{undo_id}",
    "add word to dictionary": "POST /api/dictionary",
    "change pet": "POST /api/pets/active",
    "disable mcp server": "POST /api/mcps/{name}/disable",
    # Projects, terminals and git.
    "add project folder": "POST /api/chat-library/projects",
    "pin project": "PATCH /api/chat-library/projects/{project_id}",
    "switch workspace": f"PUT {_IDE}/workspaces/active",
    "rename workspace": f"PATCH {_IDE}/workspaces/{{workspace_id}}",
    "terminal text size": f"PUT {_IDE}/ui-preferences",
    "rename terminal": f"PATCH {_IDE}/terminals/{{terminal}}",
    "commit changes": f"POST {_IDE}/git/commit",
    "push branch": f"POST {_IDE}/git/push",
    "open pull request": f"POST {_IDE}/git/pull-request",
    "merge pull request": f"POST {_IDE}/git/github/review/submit",
}

#: Not an app action: the search answers with who or what does it instead.
POINTERS: dict[str, str] = {
    # What a skill may do starts with the person's yes, which this tool asks for.
    "enable skill": "skill-enable",
    "restart app": "only the person can restart",
    "switch to grid view": "arrange_app_window",
    "send prompt to terminal": "cannot write into a terminal",
}


_UPLOAD = "a file upload, no JSON body a model could fill"
_KEY = "takes a password, key or token of the person"
_HEADER = "names the header a key goes into"

#: Every route a field name or an upload keeps from agents, and why that is right.
#: A new one here is either a credential, or a field that needs another name.
LEFT_OUT: dict[str, str] = {
    "POST /api/agent-chat/attachments": _UPLOAD,
    "POST /api/agentic-ide/terminals/{name}/attach": _UPLOAD,
    "POST /api/chat/drop": _UPLOAD,
    "POST /api/marketplace/plugins/upload": _UPLOAD,
    "POST /api/marketplace/plugins/upload/inspect": _UPLOAD,
    "POST /api/profile/avatar": _UPLOAD,
    "POST /api/skills/upload": _UPLOAD,
    "POST /api/skills/upload/inspect": _UPLOAD,
    "POST /api/wallpaper": _UPLOAD,
    "PUT /api/workspace-clis/{cli_id}/logo": _UPLOAD,
    "PUT /api/skills/{name}": "a built-in skill takes the admin password",
    "POST /api/channels/slack/connect": _KEY,
    "POST /api/clis/{name}/connect": _KEY,
    "POST /api/computers": _KEY,
    "POST /api/computers/cloud/{provider_id}/import": _KEY,
    "POST /api/computers/test": _KEY,
    "POST /api/custom-apis/connect": _KEY,
    "PUT /api/custom-apis/{api_id}": _KEY,
    "POST /api/marketplace/plugins/{plugin_id}/connect/pat": _KEY,
    "PUT /api/tasks/{task_id}/source-connection": _KEY,
    "GET /api/custom-apis": _HEADER,
    "GET /api/custom-apis/templates/elevenlabs": _HEADER,
    "POST /api/custom-apis/validate": _HEADER,
    "POST /api/marketplace/connectors": _HEADER,
    "GET /api/clis/{name}": "lists which keys a CLI needs, beside its secrets",
    "POST /api/clis/custom": "lists which keys a CLI needs, beside its secrets",
}


@pytest.fixture(scope="module")
def spec() -> Iterator[dict[str, Any]]:
    cfg = JarvisConfig()
    cfg.ui.dev_mode = True
    app = WebServer(cfg, bus=EventBus()).app
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(catalog_mod, "_cache", {})
        patch.setattr(catalog_mod, "_pointer_cache", {})
        patch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: app, raising=False)
        yield app.openapi()


@pytest.fixture(scope="module")
def catalog(spec: dict[str, Any]) -> dict[str, ActionEntry]:
    return build_catalog(spec)


async def _find(query: str) -> dict[str, list[dict[str, str]]]:
    found = await FindAppActionTool().execute({"query": query}, None)
    assert found.success, found.error
    return found.output


async def test_an_everyday_request_finds_its_action(catalog: dict[str, ActionEntry]) -> None:
    offered = {f"{e.method} {e.path}": e.id for e in catalog.values()}
    assert set(REQUESTS.values()) <= set(offered), "a listed action is gone or was renamed"
    missed = {}
    for request, route in REQUESTS.items():
        titles = {a["action_id"]: a["title"] for a in (await _find(request))["actions"]}
        if offered[route] not in titles:
            missed[f"{request!r} -> {route}"] = list(titles.values())
    assert missed == {}


async def test_what_is_not_an_action_is_answered_with_who_does_it(
    catalog: dict[str, ActionEntry],
) -> None:
    for request, words in POINTERS.items():
        uses = [row["use"] for row in (await _find(request)).get("use_instead", [])]
        assert any(re.search(words, use) for use in uses), (request, uses)


async def test_an_exact_id_finds_that_action_alone(catalog: dict[str, ActionEntry]) -> None:
    found = await _find("arrange_app_window")
    assert [action["action_id"] for action in found["actions"]] == ["arrange_app_window"]


def _operations(spec: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    for path, item in spec["paths"].items():
        for method, operation in item.items():
            yield method.upper(), path, operation


def test_a_field_name_keeps_only_listed_routes_from_agents(spec: dict[str, Any]) -> None:
    components = spec["components"]["schemas"]
    dropped = {
        f"{method} {path}"
        for method, path, operation in _operations(spec)
        if not is_excluded(path)
        and not operation.get("x-jarvis-exclude")
        and (
            _carries_secret(operation, components)
            or "multipart/form-data" in (operation.get("requestBody") or {}).get("content", {})
        )
    }
    assert dropped == set(LEFT_OUT)


def test_no_route_is_left_out_for_the_name_of_a_path_parameter(spec: dict[str, Any]) -> None:
    named = {
        path
        for path in spec["paths"]
        if is_excluded(path) and not is_excluded(re.sub(r"\{[^}]*\}", "{id}", path))
    }
    # The token in a shared file's address opens the file for anyone who has it.
    assert named == {"/api/outputs/shared/{token}/{name}"}


def test_what_only_the_person_may_say_yes_to_is_kept_from_agents(
    catalog: dict[str, ActionEntry],
) -> None:
    offered = {f"{e.method} {e.path}": e for e in catalog.values()}
    for route in (
        "POST /api/trust/resume-everything",
        "POST /api/onboarding/accept-terms",
        "POST /api/agent-chat/lead/triggers/policies/{policy_id}/promote",
    ):
        assert route not in offered, route
    for route in (
        "PUT /api/agent-chat/lead/triggers",
        "POST /api/remote-tunnel/start",
        "PATCH /api/custom-apis/connections/{api_id}",
        "POST /api/agentic-ide/git/github/review/submit",
        "PUT /api/notify/settings",
    ):
        assert offered[route].dangerous, route


def test_every_route_named_for_window_state_is_offered(catalog: dict[str, ActionEntry]) -> None:
    """``check_ui_state.py`` takes these as the way an agent reaches a setting."""
    listed = json.loads((_ROOT / "scripts/ci/ui-state.json").read_text(encoding="utf-8"))
    ways = {
        how.removeprefix("route: ")
        for kind, entries in listed.items()
        if kind != "_comment"
        for how in entries.values()
        if how.startswith("route: ")
    }
    assert ways
    assert ways - {f"{e.method} {e.path}" for e in catalog.values()} == set()
