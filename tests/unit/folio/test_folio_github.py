"""Folio's pull requests on GitHub: opened ready for review, checks read honestly."""

from __future__ import annotations

import re
from typing import Any

import pytest

from dodaios.agentic_ide.github_link import GitHubError
from dodaios.folio.github import OUTCOMES, Pull, Pulls, outcome

HEAD = "a" * 40
OLD = "b" * 40


def run(name: str, status: str, conclusion: str | None = None) -> dict[str, Any]:
    return {
        "__typename": "CheckRun",
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "detailsUrl": f"https://ci/{name}",
    }


def rollup(*nodes: dict[str, Any], total: int | None = None) -> dict[str, Any]:
    return {
        "state": "PENDING",
        "contexts": {"totalCount": len(nodes) if total is None else total, "nodes": list(nodes)},
    }


def node(rolled: dict[str, Any] | None, *, commit: str = HEAD, **more: Any) -> dict[str, Any]:
    return {
        "id": "PR_1",
        "number": 7,
        "url": "https://github.com/me/proj/pull/7",
        "state": "OPEN",
        "isDraft": False,
        "headRefOid": HEAD,
        "autoMergeRequest": None,
        "commits": {"nodes": [{"commit": {"oid": commit, "statusCheckRollup": rolled}}]},
        **more,
    }


class FakeApi:
    """The code loop's GitHub client: records every query and pull request it opens."""

    def __init__(self, answer: dict[str, Any] | None = None) -> None:
        self.answer = answer or {}
        self.queries: list[str] = []
        self.opened: list[dict[str, Any]] = []

    def _q(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self.queries.append(query)
        return self.answer

    def create_pull(self, repo: str, **fields: Any) -> Any:
        self.opened.append(fields)
        return type("Made", (), {"id": "PR_1", "number": 7, "url": "https://x/7"})()


def read(rolled: dict[str, Any] | None, **more: Any) -> Pull:
    answer = {"data": {"repository": {"pullRequest": node(rolled, **more)}}}
    return Pulls(FakeApi(answer)).get("me/proj", 7)


def test_only_checks_that_all_passed_on_the_head_are_passing() -> None:
    pull = read(rollup(run("tests", "COMPLETED", "SUCCESS"), run("lint", "COMPLETED", "SKIPPED")))
    assert pull.checks == "passing" and pull.passing
    assert (pull.passed, pull.total, pull.checked) == (2, 2, HEAD)
    assert pull.to_json()["checks"] == "passing" and pull.to_json()["checked"] == HEAD[:12]


def test_a_failed_check_is_failing_and_named() -> None:
    pull = read(rollup(run("tests", "COMPLETED", "SUCCESS"), run("lint", "COMPLETED", "FAILURE")))
    assert pull.checks == "failing" and not pull.passing
    assert pull.failing == ("lint",)
    assert pull.checks_url == "https://ci/lint"


@pytest.mark.parametrize(
    ("status", "word"),
    [("IN_PROGRESS", "running"), ("QUEUED", "pending"), ("WAITING", "pending")],
)
def test_a_check_still_running_or_waiting_is_not_passing(status: str, word: str) -> None:
    pull = read(rollup(run("tests", "COMPLETED", "SUCCESS"), run("build", status)))
    assert pull.checks == word and not pull.passing


def test_a_pull_request_without_checks_is_none_not_passing() -> None:
    for rolled in (None, rollup()):
        pull = read(rolled)
        assert pull.checks == "none" and not pull.passing
        assert pull.failing == ()


def test_checks_of_an_older_commit_do_not_count_for_the_head() -> None:
    pull = read(rollup(run("tests", "COMPLETED", "SUCCESS")), commit=OLD)
    assert pull.checks == "pending" and not pull.passing
    assert pull.checked == OLD


def test_a_partial_page_of_green_checks_is_never_passing() -> None:
    pull = read(rollup(run("tests", "COMPLETED", "SUCCESS"), total=140))
    assert not pull.passing


@pytest.mark.parametrize("conclusion", ["CANCELLED", "STALE"])
def test_a_cancelled_or_stale_check_waits_and_is_not_passing(conclusion: str) -> None:
    pull = read(rollup(run("tests", "COMPLETED", "SUCCESS"), run("e2e", "COMPLETED", conclusion)))
    assert pull.checks == "pending" and not pull.passing


def test_every_outcome_word_is_one_the_page_knows() -> None:
    assert set(OUTCOMES) == {"passing", "failing", "running", "pending", "none"}
    for rolled, commit in ((None, HEAD), (rollup(run("t", "IN_PROGRESS")), HEAD)):
        assert outcome(rolled, commit, HEAD)["checks"] in OUTCOMES


def test_a_pull_request_is_opened_ready_for_review_and_held_without_a_draft() -> None:
    api = FakeApi()
    pulls = Pulls(api)
    made = pulls.create("me/proj", head="dodaios/x", base="main", title="t", body="b", draft=False)
    assert api.opened[0]["draft"] is False and made.draft is False

    held = pulls.hold(Pull(id="PR_1", number=7, url="u", state="OPEN", auto_merge=True))
    assert held.auto_merge is False and held.draft is False
    assert len(api.queries) == 1 and "disablePullRequestAutoMerge" in api.queries[0]
    assert not any("convertPullRequestToDraft" in query for query in api.queries)

    assert pulls.hold(held) is held, "nothing to switch off: no call"
    assert len(api.queries) == 1


def test_a_draft_is_marked_ready_for_review() -> None:
    api = FakeApi()
    ready = Pulls(api).ready(Pull(id="PR_1", number=7, url="u", state="OPEN", draft=True))
    assert ready.draft is False
    assert "markPullRequestReadyForReview" in api.queries[0]


@pytest.mark.parametrize(("state", "asked"), [("CLEAN", 1), ("BLOCKED", 0), ("UNKNOWN", 0)])
def test_a_merge_a_rule_holds_back_is_never_asked_for(state: str, asked: int) -> None:
    """GitHub lets an administrator's plain merge call past a branch rule."""
    pull = read(rollup(run("tests", "COMPLETED", "SUCCESS")), mergeStateStatus=state)
    merges: list[str] = []
    api = FakeApi()
    api.merge_pull = lambda pull_id, *, head_oid: merges.append(head_oid)  # type: ignore[attr-defined]
    if asked:
        Pulls(api).merge(pull)
    else:
        with pytest.raises(GitHubError):
            Pulls(api).merge(pull)
    assert merges == [HEAD] * asked


def test_a_branch_of_the_same_name_in_a_fork_is_not_the_runs() -> None:
    fork = node(None, isCrossRepository=True)
    answer = {"data": {"repository": {"pullRequests": {"nodes": [fork]}}}}
    assert Pulls(FakeApi(answer)).find("me/proj", "dodaios/x") is None


def test_mine_are_the_open_pull_requests_of_this_account_and_of_no_fork() -> None:
    def by(login: str, number: int, **more: Any) -> dict[str, Any]:
        return node(None, author={"login": login}, **more) | {"number": number}

    nodes = [by("me", 1), by("stranger", 2), by("me", 3, isCrossRepository=True)]
    answer = {"data": {"viewer": {"login": "me"}, "repository": {"pullRequests": {"nodes": nodes}}}}
    assert [pull.number for pull in Pulls(FakeApi(answer)).mine("me/proj")] == [1]


@pytest.mark.parametrize("rolled", [None, {"state": "SUCCESS"}])
def test_whether_the_base_branch_has_checks_is_read(rolled: dict[str, Any] | None) -> None:
    pull = read(None, baseRef={"target": {"statusCheckRollup": rolled}})
    assert pull.base_checked is bool(rolled) and pull.checks == "none"
    assert read(None, baseRef=None).base_checked is False


#: GitHub's own name of the mutation that takes a pull request out of the merge queue, and
#: the one field of its input (``DequeuePullRequestInput.id``).
DEQUEUE = re.compile(r"\bdequeuePullRequest\(input:\s*\{id:\s*\$id\}\)")


class QueueApi(FakeApi):
    """GitHub with a merge queue: a pull request in it says so when asked
    (``isInMergeQueue``, only to a query that asks for it), and leaves it on the mutation
    GitHub's schema names ``dequeuePullRequest``, never on another."""

    def __init__(self) -> None:
        super().__init__()
        self.queue: set[str] = set()
        self.state = "OPEN"

    def _q(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self.queries.append(query)
        if query.lstrip().startswith("mutation"):
            if DEQUEUE.search(query):
                self.queue.discard(str(variables["id"]))
            return {"data": {}}
        pull = node(None, state=self.state)
        if "isInMergeQueue" in query:
            pull["isInMergeQueue"] = pull["id"] in self.queue
        return {"data": {"repository": {"pullRequest": pull}}}


def test_a_pull_request_in_the_merge_queue_is_taken_out_of_it_on_github() -> None:
    api = QueueApi()
    pulls = Pulls(api)
    assert pulls.get("me/proj", 7).queued is False
    api.queue.add("PR_1")  # the person put it into the merge queue on github.com
    queued = pulls.get("me/proj", 7)
    assert queued.queued is True
    out = pulls.dequeue(queued)
    assert out.queued is False and api.queue == set(), "GitHub took it out of its queue"
    assert pulls.get("me/proj", 7).queued is False
    sent = [query for query in api.queries if query.lstrip().startswith("mutation")]
    assert len(sent) == 1 and DEQUEUE.search(sent[0])
    assert pulls.dequeue(out) is out, "not in the queue: nothing is sent"
    api.queue.add("PR_1")
    api.state = "MERGED"
    assert pulls.dequeue(pulls.get("me/proj", 7)).queued is True, "a merged one is not open"
    assert len([q for q in api.queries if q.lstrip().startswith("mutation")]) == 1
