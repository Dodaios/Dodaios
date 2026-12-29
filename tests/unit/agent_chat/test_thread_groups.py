"""Thread groups: naming, membership, order, and what a deleted or forked thread does to them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import thread_groups
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.thread_sessions import fork_session, handover_session
from dodaios.agentic_ide import thread_folders, workspace_catalog
from dodaios.ui.web.agent_chat_routes import router

BASE = "/api/agent-chat/thread-groups"


class Rig:
    def __init__(self, tmp_path: Path) -> None:
        self.shop = tmp_path / "shop"
        self.nested = self.shop / "packages" / "api"
        self.nested.mkdir(parents=True)
        self.store = AgentChatStore(tmp_path / "chat.sqlite")
        app = FastAPI()
        app.include_router(router)
        app.state.agent_chat = AgentChatService(self.store, default_cwd=lambda: str(tmp_path))
        self.http = TestClient(app)

    def thread(self, cwd: Path | None = None, surface: str = "agent") -> str:
        return self.store.create_session(
            provider="claude", model="", effort="", cwd=str(cwd or self.shop), surface=surface
        ).session_id

    def create(self, name: str = "Release", *threads: str, project: str = "shop") -> dict[str, Any]:
        answer = self.http.post(
            BASE, json={"name": name, "project_id": project, "session_ids": list(threads)}
        )
        assert answer.status_code == 201, answer.text
        return answer.json()

    def groups(self, project: str = "") -> list[dict[str, Any]]:
        return self.http.get(BASE, params={"project_id": project}).json()["groups"]


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    made = Rig(tmp_path)
    projects = [
        {"id": "shop", "path": str(made.shop)},
        {"id": "api", "path": str(made.nested)},
    ]
    monkeypatch.setattr(workspace_catalog, "project_graph", lambda _: {"projects": projects})
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [made.shop])
    return made


@pytest.fixture
def notices(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    sent: list[str] = []
    monkeypatch.setattr(thread_groups.view_invalidation, "invalidate", sent.append)
    return sent


def test_a_group_keeps_its_threads_across_a_restart(rig: Rig, tmp_path: Path):
    first, second = rig.thread(), rig.thread()
    made = rig.create("  Release\n 8 ", first, second)

    assert made["name"] == "Release 8"
    assert made["session_ids"] == [first, second]
    reopened = AgentChatStore(tmp_path / "chat.sqlite").groups.list_groups("shop")
    assert [group.to_dict() for group in reopened] == [made]


def test_a_thread_stands_in_one_group_only(rig: Rig):
    thread = rig.thread()
    old, new = rig.create("Old", thread), rig.create("New")

    moved = rig.http.post(f"{BASE}/{new['group_id']}/chats", json={"session_ids": [thread]})

    assert moved.json()["session_ids"] == [thread]
    assert [group["session_ids"] for group in rig.groups()] == [[], [thread]]
    # Taking it out of the group it has already left changes nothing.
    rig.http.post(f"{BASE}/{old['group_id']}/chats/remove", json={"session_ids": [thread]})
    assert rig.groups()[1]["session_ids"] == [thread]


def test_adding_a_member_again_keeps_its_place(rig: Rig):
    first, second = rig.thread(), rig.thread()
    group = rig.create("Release", first, second)

    rig.http.post(f"{BASE}/{group['group_id']}/chats", json={"session_ids": [first]})

    assert rig.groups()[0]["session_ids"] == [first, second]


def test_dissolving_a_group_keeps_the_threads(rig: Rig):
    thread = rig.thread()
    group = rig.create("Release", thread)

    assert rig.http.delete(f"{BASE}/{group['group_id']}").json() == {"removed": True}

    assert rig.groups() == []
    assert rig.store.get_session(thread) is not None


def test_a_deleted_thread_leaves_its_group_standing(rig: Rig):
    thread = rig.thread()
    rig.create("Release", thread)

    rig.store.delete_session(thread)

    assert rig.groups()[0]["session_ids"] == []


def test_a_fork_joins_its_sources_group(rig: Rig):
    grouped, loose = rig.thread(), rig.thread()
    rig.create("Release", grouped)
    svc = rig.http.app.state.agent_chat

    copies = [fork_session(svc, rig.store.get_session(sid)) for sid in (grouped, loose)]

    assert rig.groups()[0]["session_ids"] == [grouped, copies[0].session_id]


def test_a_handover_into_a_new_thread_stays_in_the_group(rig: Rig):
    source = rig.thread()
    rig.create("Release", source)
    svc = rig.http.app.state.agent_chat

    copy = handover_session(svc, rig.store.get_session(source), provider="openai-codex")

    assert rig.groups()[0]["session_ids"] == [source, copy.session_id]


def test_a_new_chat_can_start_in_a_group(rig: Rig):
    group = rig.create("Release")
    body = {"provider": "openai-codex", "cwd": str(rig.shop), "group_id": group["group_id"]}

    made = rig.http.post("/api/agent-chat/sessions", json=body)

    assert made.status_code == 201, made.text
    assert rig.groups()[0]["session_ids"] == [made.json()["session_id"]]
    before = len(rig.store.list_sessions())
    assert (
        rig.http.post("/api/agent-chat/sessions", json={**body, "group_id": "grp_gone"}).status_code
        == 404
    )
    assert len(rig.store.list_sessions()) == before


def test_names_are_unique_in_a_project_whatever_their_case(rig: Rig):
    made = rig.create("Release")

    taken = rig.http.post(BASE, json={"name": "RELEASE", "project_id": "shop"})

    assert taken.status_code == 409
    # An agent that hits this can go on with the group that exists.
    assert made["group_id"] in taken.json()["detail"]
    rig.create("Release", project="api")
    other = rig.create("Docs")
    path = f"{BASE}/{other['group_id']}"
    assert rig.http.patch(path, json={"name": "release"}).status_code == 409
    assert rig.http.patch(path, json={"name": "docs", "color": "blue"}).json()["color"] == "blue"


def test_groups_take_the_order_given_and_the_rest_follows(rig: Rig):
    a, b, c = (rig.create(name)["group_id"] for name in ("A", "B", "C"))

    rig.http.put(f"{BASE}/order", json={"project_id": "shop", "group_ids": [c]})

    assert [group["group_id"] for group in rig.groups("shop")] == [c, a, b]
    foreign = rig.create("Elsewhere", project="api")["group_id"]
    refused = rig.http.put(f"{BASE}/order", json={"project_id": "shop", "group_ids": [foreign]})
    assert refused.status_code == 404


def test_the_project_follows_from_the_first_thread(rig: Rig):
    deepest = rig.thread(rig.nested / "src")
    made = rig.http.post(BASE, json={"name": "Release", "session_ids": [deepest]})
    assert made.json()["project_id"] == "api"

    unknown = rig.http.post(BASE, json={"name": "Release"})
    assert unknown.status_code == 422
    assert "project_id" in unknown.json()["detail"]


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"name": "   ", "project_id": "shop"}, 422),
        ({"name": "x" * 81, "project_id": "shop"}, 422),
        ({"name": "Release", "project_id": "nowhere"}, 404),
        ({"name": "Release", "project_id": "shop", "session_ids": ["gone"]}, 404),
        ({"name": "Release", "project_id": "shop", "color": "mauve"}, 422),
    ],
)
def test_a_refused_group_leaves_nothing_behind(rig: Rig, body: dict[str, Any], status: int):
    assert rig.http.post(BASE, json=body).status_code == status
    assert rig.groups() == []


def test_only_coding_threads_can_be_grouped(rig: Rig):
    answer = rig.http.post(
        BASE,
        json={"name": "R", "project_id": "shop", "session_ids": [rig.thread(surface="jarvis")]},
    )
    assert answer.status_code == 404


def test_every_change_tells_the_open_windows(rig: Rig, notices: list[str]):
    thread = rig.thread()
    path = f"{BASE}/{rig.create('Release', thread)['group_id']}"
    rig.http.patch(path, json={"name": "Next"})
    rig.http.post(f"{path}/chats/remove", json={"session_ids": [thread]})
    rig.http.post(f"{path}/chats", json={"session_ids": [thread]})
    rig.http.put(f"{BASE}/order", json={"project_id": "shop", "group_ids": []})
    rig.http.delete(path)

    assert notices == ["thread_groups"] * 6


def test_a_missing_group_is_a_404_everywhere(rig: Rig):
    path = f"{BASE}/grp_gone"
    assert rig.http.patch(path, json={"name": "x"}).status_code == 404
    assert rig.http.delete(path).status_code == 404
    assert rig.http.post(f"{path}/chats", json={"session_ids": ["a"]}).status_code == 404
    assert rig.http.post(f"{path}/chats/remove", json={"session_ids": ["a"]}).status_code == 404
