"""The review inbox never guesses a runner or silently submits a newer revision."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.store_reviews import review_threads
from dodaios.agentic_ide import code_review, github_link
from dodaios.ui.web.code_review_routes import router

ROOT = "/api/agentic-ide/git/github/review"
HEAD = "a" * 40
BASE = "b" * 40
REF = {"repo": "org/project", "number": 7, "head": HEAD, "base": BASE}
PR = {
    "id": "test",
    "state": "OPEN",
    "headRefOid": HEAD,
    "baseRefOid": BASE,
    "viewerDidAuthor": False,
    "isDraft": False,
}


def thread(store: AgentChatStore) -> Any:
    return store.create_session(provider="new", model="later", effort="", cwd="", surface="agent")


def test_attribution_uses_opening_turn_and_repository() -> None:
    store = AgentChatStore()
    session = thread(store)
    sid = session.session_id
    at = session.created_ms + 1000
    store.append_event(
        sid,
        {
            "kind": "turn_started",
            "ts_ms": at - 1000,
            "payload": {"model": "original", "provider": "first"},
        },
    )
    store.append_event(
        sid,
        {
            "kind": "turn_started",
            "ts_ms": at + 10000,
            "payload": {"model": "later", "provider": "new"},
        },
    )
    row = {
        **REF,
        "repo": "Org/Project",
        "state": "open",
        "owned": True,
        "published": True,
        "url": "https://github.com/org/project/pull/7",
    }
    store.save_thread_prs(sid, [row])
    assert not review_threads(store, {("other/project", 7): at})
    assert not review_threads(store, {("org/project", 8): at})
    result = review_threads(store, {("org/project", 7): at})
    assert len(result) == 1
    assert (result[0]["provider"], result[0]["model"]) == ("first", "original")


def test_creation_receipt_requires_matching_time() -> None:
    store = AgentChatStore()
    session = thread(store)
    at = session.created_ms
    store.append_event(
        session.session_id,
        {
            "kind": "tool_call",
            "ts_ms": at,
            "payload": {"call_id": "c", "name": "create_pull_request"},
        },
    )
    store.append_event(
        session.session_id,
        {
            "kind": "tool_result",
            "ts_ms": at + 2000,
            "payload": {"call_id": "c", "output": "https://github.com/org/project/pull/7"},
        },
    )
    assert not review_threads(store, {("org/project", 7): at - 90000}, investigate=True)
    found = review_threads(store, {("org/project", 7): at + 1000}, investigate=True)
    assert [r["session_id"] for r in found] == [session.session_id]
    assert "provider" not in found[0]


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = SimpleNamespace(store=AgentChatStore())
    monkeypatch.setattr(github_link, "credential", lambda: github_link.Credential("test", "app"))
    return TestClient(app)


@pytest.mark.parametrize(
    ("scope", "qualifier"),
    [
        ("mine", "author:@me"),
        ("direct", "user-review-requested:@me"),
        ("team", "team-review-requested-user:@me"),
        ("search", "repo:org/project"),
    ],
)
def test_inbox(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, scope: str, qualifier: str
) -> None:
    def answer(token: str, query: str, variables: dict) -> dict:
        assert qualifier in variables["filter"]
        assert variables["after"] == "next"
        return {
            "data": {
                "viewer": {"login": "user"},
                "search": {
                    "issueCount": 1,
                    "pageInfo": {"hasNextPage": False},
                    "nodes": [
                        {
                            "repository": {"nameWithOwner": "org/project"},
                            "number": 7,
                            "createdAt": "2026-03-02T08:00:00Z",
                        }
                    ],
                },
            }
        }

    monkeypatch.setattr(github_link, "graphql", answer)
    response = client.get(
        ROOT + "/inbox", params={"scope": scope, "search": "repo:org/project", "after": "next"}
    )
    assert response.status_code == 200
    assert response.json()["rows"][0]["repo"] == "org/project"
    assert response.json()["next"] is None


def test_disconnected_and_invalid_inputs(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.get(ROOT + "/detail?repo=org/..&number=7").status_code == 422
    assert client.post(ROOT + "/submit", json={**REF, "action": "MERGE"}).status_code == 422
    monkeypatch.setattr(github_link, "credential", lambda: None)
    response = client.get(ROOT + "/inbox?scope=mine")
    assert response.status_code == 403
    assert response.json() == {"detail": "not_connected"}


def test_review_only_posts_after_revision_and_author_checks(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    current = dict(PR)
    monkeypatch.setattr(
        github_link, "graphql", lambda *_: {"data": {"repository": {"pullRequest": current}}}
    )
    sent = []
    monkeypatch.setattr(code_review, "_rest", lambda *args: sent.append(args[1:]))
    url = ROOT + "/submit"
    body = {**REF, "action": "APPROVE"}
    assert client.post(url, json={**body, "head": BASE}).status_code == 409
    assert client.post(url, json={**body, "base": HEAD}).status_code == 409
    current["viewerDidAuthor"] = True
    assert client.post(url, json=body).status_code == 403
    assert client.post(url, json={**REF, "action": "COMMENT"}).status_code == 422
    assert not sent
    comment = {"path": "main.py", "side": "RIGHT", "line": 2, "body": "Check the empty case"}
    result = client.post(url, json={**REF, "action": "COMMENT", "comments": [comment]})
    assert result.status_code == 200
    assert sent == [
        (
            "org/project/pulls/7/reviews",
            {"commit_id": HEAD, "event": "COMMENT", "comments": [comment]},
        )
    ]


def test_files_omit_external_urls_and_handle_missing_patches(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        github_link, "graphql", lambda *_: {"data": {"repository": {"pullRequest": PR}}}
    )
    monkeypatch.setattr(code_review, "_rest", lambda *_: [{"filename": "photo", "raw_url": "x"}])
    file = client.get(ROOT + "/files", params=REF).json()["rows"][0]
    assert file["patch"] is None and "raw_url" not in file
    assert client.get(ROOT + "/files", params={**REF, "head": BASE}).status_code == 409


def test_open_thread_shows_the_thread_that_opened_the_pull_request(client: TestClient) -> None:
    from dodaios.core.events import NavigateSidebar

    published: list[Any] = []

    class Bus:
        async def publish(self, event: Any) -> None:
            published.append(event)

    client.app.state.bus = Bus()
    store = client.app.state.agent_chat.store
    session = thread(store)
    row = {**REF, "state": "open", "owned": True, "published": True, "url": "x"}
    store.save_thread_prs(session.session_id, [row])
    body = {"repo": "Org/Project", "number": 7, "created": "2026-12-15T10:00:00Z"}
    assert client.post(f"{ROOT}/open-thread", json=body).json() == {"thread": session.session_id}
    assert all(isinstance(event, NavigateSidebar) for event in published)
    assert [(e.section, e.target, e.target_id) for e in published] == [
        ("agentic-ide", "thread", session.session_id)
    ]
    published.clear()
    assert client.post(f"{ROOT}/open-thread", json={**body, "number": 8}).json() == {"thread": ""}
    assert (
        client.post(f"{ROOT}/open-thread", json={**body, "created": "not a time"}).status_code
        == 422
    )
    assert client.post(f"{ROOT}/open-thread", json={**body, "number": 0}).status_code == 422
    assert not published
