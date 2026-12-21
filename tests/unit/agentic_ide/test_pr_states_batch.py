from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agentic_ide import code_review, github_link
from dodaios.ui.web.code_review_routes import router


@pytest.fixture(autouse=True)
def _reset_cache() -> None:
    code_review.clear_pr_state_cache()


def test_pr_states_batches_and_normalizes_all_states(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_graphql(_token: str, query: str, variables: dict) -> dict:
        calls.append((query, variables))
        return {
            "data": {
                "r0": {
                    "nameWithOwner": "Dodaios/Dodaios",
                    "p0": {
                        "number": 10,
                        "url": "https://github.com/Dodaios/Dodaios/pull/10",
                        "title": "Open PR",
                        "state": "OPEN",
                        "isDraft": False,
                        "isInMergeQueue": False,
                        "additions": 5,
                        "deletions": 2,
                    },
                    "p1": {
                        "number": 11,
                        "url": "https://github.com/Dodaios/Dodaios/pull/11",
                        "title": "Draft PR",
                        "state": "OPEN",
                        "isDraft": True,
                        "isInMergeQueue": False,
                        "additions": 1,
                        "deletions": 0,
                    },
                    "p2": {
                        "number": 12,
                        "url": "https://github.com/Dodaios/Dodaios/pull/12",
                        "title": "Queued PR",
                        "state": "OPEN",
                        "isDraft": False,
                        "isInMergeQueue": True,
                        "additions": 8,
                        "deletions": 3,
                    },
                    "p3": {
                        "number": 13,
                        "url": "https://github.com/Dodaios/Dodaios/pull/13",
                        "title": "Merged PR",
                        "state": "MERGED",
                        "isDraft": False,
                        "isInMergeQueue": False,
                        "additions": 20,
                        "deletions": 4,
                    },
                    "p4": {
                        "number": 14,
                        "url": "https://github.com/Dodaios/Dodaios/pull/14",
                        "title": "Closed PR",
                        "state": "CLOSED",
                        "isDraft": False,
                        "isInMergeQueue": False,
                        "additions": 3,
                        "deletions": 3,
                    },
                }
            }
        }

    monkeypatch.setattr(github_link, "graphql", fake_graphql)

    refs = [("Dodaios/Dodaios", n) for n in (10, 11, 12, 13, 14)]
    result = code_review.pr_states("tok", refs)

    assert len(calls) == 1
    assert result["dodaios/dodaios#10"]["state"] == "open"
    assert result["dodaios/dodaios#11"]["state"] == "draft"
    assert result["dodaios/dodaios#12"]["state"] == "queued"
    assert result["dodaios/dodaios#13"]["state"] == "merged"
    assert result["dodaios/dodaios#14"]["state"] == "closed"

    # Second read hits the TTL cache without another GraphQL call.
    cached = code_review.pr_states("tok", refs)
    assert len(calls) == 1
    assert cached["dodaios/dodaios#13"]["state"] == "merged"

    # Invalidation forces a fresh lookup for that PR only.
    code_review.invalidate_pr_state("Dodaios/Dodaios", 12)
    code_review.pr_states("tok", [("Dodaios/Dodaios", 12)])
    assert len(calls) == 2


def test_pr_states_route_handles_disconnected_and_connected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)

    monkeypatch.setattr(github_link, "credential", lambda: None)
    resp = client.post(
        "/api/agentic-ide/git/github/review/states",
        json={"prs": [{"repo": "Dodaios/Dodaios", "number": 2622}]},
    )
    assert resp.status_code == 200
    assert resp.json() == {"states": {}, "connected": False}

    fake_cred = SimpleNamespace(token="test-gh-cred")  # noqa: S106
    monkeypatch.setattr(github_link, "credential", lambda: fake_cred)
    monkeypatch.setattr(
        code_review,
        "pr_states",
        lambda _tok, _refs: {
            "dodaios/dodaios#2622": {
                "repo": "Dodaios/Dodaios",
                "number": 2622,
                "state": "merged",
                "title": "Done",
                "url": "https://github.com/Dodaios/Dodaios/pull/2622",
                "additions": 10,
                "deletions": 2,
            }
        },
    )
    resp2 = client.post(
        "/api/agentic-ide/git/github/review/states",
        json={"prs": [{"repo": "Dodaios/Dodaios", "number": 2622}]},
    )
    assert resp2.status_code == 200
    payload = resp2.json()
    assert payload["connected"] is True
    assert payload["states"]["dodaios/dodaios#2622"]["state"] == "merged"
