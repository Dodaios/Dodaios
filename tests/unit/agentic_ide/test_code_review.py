"""The review inbox never guesses a runner or silently submits a newer revision."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.store_reviews import review_threads
from dodaios.agentic_ide import code_review, github_link, github_status
from dodaios.ui.web import agentic_ide_git_routes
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
    assert client.post(ROOT + "/submit", json={**REF, "action": "SHIP"}).status_code == 422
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


def _mutations(monkeypatch: pytest.MonkeyPatch, current: dict) -> list[tuple[str, dict]]:
    sent: list[tuple[str, dict]] = []

    def answer(token: str, query: str, variables: dict | None = None) -> dict:
        if query.lstrip().startswith("mutation"):
            sent.append((query, variables["input"]))
            name = query.split("{")[1].split("(")[0].strip()
            return {"data": {name: {"revertPullRequest": {"number": 9}, "clientMutationId": None}}}
        return {"data": {"repository": {"pullRequest": current}}}

    monkeypatch.setattr(github_link, "graphql", answer)
    return sent


@pytest.mark.parametrize(
    ("action", "extra", "mutation", "params"),
    [
        (
            "MERGE",
            {"method": "SQUASH"},
            "mergePullRequest",
            {"pullRequestId": "test", "expectedHeadOid": HEAD, "mergeMethod": "SQUASH"},
        ),
        ("READY", {}, "markPullRequestReadyForReview", {"pullRequestId": "test"}),
        ("DRAFT", {}, "convertPullRequestToDraft", {"pullRequestId": "test"}),
        ("CLOSE", {}, "closePullRequest", {"pullRequestId": "test"}),
        ("DEQUEUE", {}, "dequeuePullRequest", {"id": "test"}),
        (
            "UPDATE_BRANCH",
            {"method": "REBASE"},
            "updatePullRequestBranch",
            {"pullRequestId": "test", "expectedHeadOid": HEAD, "updateMethod": "REBASE"},
        ),
        (
            "NOTE",
            {"text": " Looks good "},
            "addComment",
            {"subjectId": "test", "body": "Looks good"},
        ),
        ("BODY", {"text": ""}, "updatePullRequest", {"pullRequestId": "test", "body": ""}),
    ],
)
def test_lifecycle_decisions_are_bound_to_the_visible_head(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    extra: dict,
    mutation: str,
    params: dict,
) -> None:
    sent = _mutations(monkeypatch, dict(PR))
    response = client.post(ROOT + "/submit", json={**REF, "action": action, **extra})
    assert response.status_code == 200
    assert [(query.split("{")[1].split("(")[0].strip(), body) for query, body in sent] == [
        (mutation, params)
    ]
    stale = {**REF, "head": BASE, "action": action}
    assert client.post(ROOT + "/submit", json=stale).status_code == 409


def test_a_decision_is_shown_in_the_thread_list_at_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    marked: list[tuple] = []
    monkeypatch.setattr(github_status, "changed_here", lambda *args: marked.append(args))
    _mutations(monkeypatch, {**PR, "headRefName": "topic"})
    answers = agentic_ide_git_routes._StatusCache()
    answers._store(("thread-status", "t1"), {"panes": {}})
    client.app.state.agentic_git_status_cache = answers  # type: ignore[attr-defined]

    assert client.post(ROOT + "/submit", json={**REF, "action": "CLOSE"}).status_code == 200

    assert marked == [("org/project", 7, "topic")]
    assert not answers._answers


def _queue_repo(monkeypatch: pytest.MonkeyPatch, refuse: set[str]) -> list[tuple[str, dict]]:
    """A repository with a merge queue whose pull request waits for approval."""
    current = {
        **PR,
        "isMergeQueueEnabled": True,
        "labels": {"nodes": [{"name": "awaiting-approval"}]},
    }
    sent: list[tuple[str, dict]] = []

    def answer(token: str, query: str, variables: dict | None = None) -> dict:
        if query.lstrip().startswith("mutation"):
            name = query.split("{")[1].split("(")[0].strip()
            sent.append((name, variables["input"]))
            if name in refuse:
                return {"data": {name: None}, "errors": [{"type": "UNPROCESSABLE"}]}
            return {"data": {name: {"clientMutationId": None}}}
        if "label(name:" in query:
            return {"data": {"repository": {"label": {"id": "LABEL"}}}}
        return {"data": {"repository": {"pullRequest": current}}}

    monkeypatch.setattr(github_link, "graphql", answer)
    return sent


def test_merge_with_a_queue_follows_the_repository_landing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _queue_repo(monkeypatch, refuse=set())
    body = {**REF, "action": "MERGE", "method": "SQUASH"}
    assert client.post(ROOT + "/submit", json=body).status_code == 200
    assert sent == [
        (
            "enablePullRequestAutoMerge",
            {"pullRequestId": "test", "expectedHeadOid": HEAD, "mergeMethod": "SQUASH"},
        ),
        ("removeLabelsFromLabelable", {"labelableId": "test", "labelIds": ["LABEL"]}),
    ]


def test_merge_joins_the_queue_directly_where_auto_merge_is_off(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _queue_repo(monkeypatch, refuse={"enablePullRequestAutoMerge"})
    assert client.post(ROOT + "/submit", json={**REF, "action": "MERGE"}).status_code == 200
    assert [name for name, _ in sent] == [
        "enablePullRequestAutoMerge",
        "enqueuePullRequest",
        "removeLabelsFromLabelable",
    ]
    assert sent[1][1] == {"pullRequestId": "test", "expectedHeadOid": HEAD}


def test_finished_pull_requests_only_take_their_own_decisions(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    merged = {**PR, "state": "MERGED", "headRef": {"id": "ref"}}
    sent = _mutations(monkeypatch, merged)
    url = ROOT + "/submit"
    assert client.post(url, json={**REF, "action": "MERGE"}).status_code == 409
    assert client.post(url, json={**REF, "action": "REOPEN"}).status_code == 409
    assert client.post(url, json={**REF, "action": "REVERT"}).json() == {"ok": True, "opened": 9}
    assert client.post(url, json={**REF, "action": "DELETE_BRANCH"}).status_code == 200
    assert [body for _, body in sent] == [{"pullRequestId": "test"}, {"refId": "ref"}]
    merged["headRef"] = None
    assert client.post(url, json={**REF, "action": "DELETE_BRANCH"}).status_code == 409


def test_invalid_or_refused_decisions_change_nothing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _mutations(monkeypatch, dict(PR))
    url = ROOT + "/submit"
    assert client.post(url, json={**REF, "action": "NOTE", "text": " "}).status_code == 422
    body = {**REF, "action": "UPDATE_BRANCH", "method": "SQUASH"}
    assert client.post(url, json=body).status_code == 422
    assert not sent
    monkeypatch.setattr(
        github_link,
        "graphql",
        lambda _t, query, _v=None: (
            {"data": {"closePullRequest": None}, "errors": [{}]}
            if query.lstrip().startswith("mutation")
            else {"data": {"repository": {"pullRequest": PR}}}
        ),
    )
    assert client.post(url, json={**REF, "action": "CLOSE"}).status_code == 403


def test_review_threads_are_answered_and_resolved_by_id(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _mutations(monkeypatch, {**PR, "state": "MERGED"})
    url = ROOT + "/submit"
    reply = {**REF, "action": "REPLY", "thread": "PRRT_1", "text": " Fixed "}
    assert client.post(url, json=reply).status_code == 200
    assert (
        client.post(url, json={**REF, "action": "RESOLVE", "thread": "PRRT_1"}).status_code == 200
    )
    assert client.post(url, json={**REF, "action": "RESOLVE"}).status_code == 422
    assert client.post(url, json={**REF, "action": "RESOLVE", "thread": "a b"}).status_code == 422
    assert [(query.split("{")[1].split("(")[0].strip(), body) for query, body in sent] == [
        (
            "addPullRequestReviewThreadReply",
            {"pullRequestReviewThreadId": "PRRT_1", "body": "Fixed"},
        ),
        ("resolveReviewThread", {"threadId": "PRRT_1"}),
    ]


def test_artifacts_keep_only_what_the_panel_can_show(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = []

    def answer(_token: str, endpoint: str) -> list:
        asked.append(endpoint)
        return [
            {
                "number": 1,
                "name": "Notes",
                "type": "generic",
                "body": "# Hi",
                "updated_by_actor": {"login": "bot"},
                "updated_at": "2026-12-01T00:00:00Z",
            },
            {"number": 2, "name": "Report", "type": "embedded_html", "body": "x" * 600_000},
        ]

    monkeypatch.setattr(code_review, "_rest", answer)
    rows = client.get(ROOT + "/artifacts", params=REF).json()["rows"]
    assert asked == [f"org/project/pulls/7/artifacts?per_page=10&page=1&commit_oid={HEAD}"]
    assert rows[0] == {
        "number": 1,
        "name": "Notes",
        "type": "generic",
        "author": "bot",
        "updatedAt": "2026-12-01T00:00:00Z",
        "markdown": "# Hi",
        "html": None,
    }
    assert rows[1]["html"] is None and rows[1]["markdown"] is None

    def missing(_token: str, _endpoint: str) -> list:
        raise github_link.GitHubError("gone", code="repo_missing")

    monkeypatch.setattr(code_review, "_rest", missing)
    assert client.get(ROOT + "/artifacts", params=REF).json() == {"rows": [], "more": False}


def test_lean_detail_skips_local_git_and_the_main_comparison(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    pr = {**PR, "number": 7, "createdAt": "2026-03-02T08:00:00Z", "mergeCommit": None}
    monkeypatch.setattr(
        github_link,
        "graphql",
        lambda *_: {
            "data": {
                "viewer": {"login": "me"},
                "repository": {"nameWithOwner": "org/project", "pullRequest": dict(pr)},
            }
        },
    )
    slow = []
    monkeypatch.setattr(
        code_review.review_work, "pr_local_main", lambda *args: slow.append("git") or True
    )
    monkeypatch.setattr(code_review, "github_main", lambda *args: slow.append("compare") or True)
    lean = client.get(ROOT + "/detail", params={"repo": "org/project", "number": 7, "lean": 1})
    assert lean.status_code == 200
    assert "localMain" not in lean.json() and not slow
    full = client.get(ROOT + "/detail", params={"repo": "org/project", "number": 7})
    assert full.json()["localMain"] is True and slow == ["git", "compare"]


def test_the_cli_token_is_reused_until_github_refuses_it(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []
    monkeypatch.setattr(github_link, "_read_gh_token", lambda: asked.append(1) or "token")
    github_link.forget_gh_token()
    assert github_link._gh_token() == github_link._gh_token() == "token"
    assert len(asked) == 1
    github_link.forget_gh_token()
    assert github_link._gh_token() == "token" and len(asked) == 2
    github_link.forget_gh_token()


def test_the_detail_says_when_a_pull_request_is_never_merged(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """A feature bet's prototype (Folio) is looked at, never merged: the tab offers no merge."""
    from dodaios.folio import bets
    from dodaios.folio.store import FolioStore

    store = FolioStore(tmp_path / "folio.db")
    client.app.state.folio = SimpleNamespace(store=store)  # type: ignore[attr-defined]
    raw = {
        "title": "Week export",
        "problem": "p",
        "audience": "a",
        "why_now": "w",
        "proof": "p",
        "ends": "e",
        "cost": "c",
        "surface": "s",
        "replaces": "r",
        "new_place": False,
        "switch": "week_export",
        "measure": {"kind": "uses", "at_least": 2, "days": 7},
    }
    bet = bets.open_case(store, "p1", raw["title"], raw)
    bets.go_prototype(store, bet.id, say=lambda key, **_: key, in_force=None)
    proposal = next(p for p in store.proposals(project="p1") if p.kind == "prototype")
    run = store.open_run(proposal, 1)
    store.save_run(run, state="review", repo="org/project", pr={"number": 7})
    store.update_proposal(proposal.id, state="review", run=run.id)
    pr = {**PR, "number": 7, "createdAt": "2026-03-02T08:00:00Z", "mergeCommit": None}
    monkeypatch.setattr(
        github_link,
        "graphql",
        lambda *_: {
            "data": {
                "viewer": {"login": "me"},
                "repository": {"nameWithOwner": "org/project", "pullRequest": dict(pr)},
            }
        },
    )
    shown = client.get(ROOT + "/detail", params={"repo": "org/project", "number": 7, "lean": 1})
    assert shown.json()["neverMerged"] is True
    other = client.get(ROOT + "/detail", params={"repo": "org/project", "number": 8, "lean": 1})
    assert other.json()["neverMerged"] is False


def test_the_detail_knows_a_building_prototype_by_its_branch(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """Before Folio adopted the pull request its coding agent opened, the run's branch says
    it is a prototype; a fork's branch of the same name is somebody else's."""
    from dodaios.folio import bets
    from dodaios.folio.store import FolioStore

    store = FolioStore(tmp_path / "folio.db")
    client.app.state.folio = SimpleNamespace(store=store)  # type: ignore[attr-defined]
    raw = {
        "title": "Week export",
        "problem": "p",
        "audience": "a",
        "why_now": "w",
        "proof": "p",
        "ends": "e",
        "cost": "c",
        "surface": "s",
        "replaces": "r",
        "new_place": False,
        "switch": "week_export",
        "measure": {"kind": "uses", "at_least": 2, "days": 7},
    }
    bet = bets.open_case(store, "p1", raw["title"], raw)
    bets.go_prototype(store, bet.id, say=lambda key, **_: key, in_force=None)
    proposal = next(p for p in store.proposals(project="p1") if p.kind == "prototype")
    run = store.open_run(proposal, 1)
    store.save_run(run, stage="coding", repo="org/project", branch="dodaios/proto-week")
    pr = {
        **PR,
        "number": 9,
        "createdAt": "2026-03-02T08:00:00Z",
        "mergeCommit": None,
        "headRefName": "dodaios/proto-week",
    }
    shown_pr: dict[str, Any] = dict(pr)
    monkeypatch.setattr(
        github_link,
        "graphql",
        lambda *_: {
            "data": {
                "viewer": {"login": "me"},
                "repository": {"nameWithOwner": "org/project", "pullRequest": dict(shown_pr)},
            }
        },
    )
    shown = client.get(ROOT + "/detail", params={"repo": "org/project", "number": 9, "lean": 1})
    assert shown.json()["neverMerged"] is True
    shown_pr["headRepository"] = {"nameWithOwner": "someone/fork"}
    fork = client.get(ROOT + "/detail", params={"repo": "org/project", "number": 9, "lean": 1})
    assert fork.json()["neverMerged"] is False
