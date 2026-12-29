"""What Folio asks GitHub about a pull request, on top of the code loop's client.

The code loop's ``GitHubApi`` opens, reads, merges and closes pull requests.
Folio also has to *hold* one: in the modes that end at a review, nothing may
merge unseen, also not through a repository's own auto-merge. The pull request
is a normal open one, ready for review, so the repository's own pull request
CI runs on it; the hold is that Folio keeps auto-merge off (:meth:`Pulls.hold`)
and merges only after the person's approval.

What its checks say is read with :func:`dodaios.agentic_ide.github_checks.checks`
over every check of the pull request's head commit, and worded as
:data:`OUTCOMES`: only ``passing`` is a pass. A check that is still running or
waiting, a pull request with no check at all, and checks that ran on an older
commit than the head are never reported as passing.

A coding agent may open the pull request itself when the repository's own
instructions tell it to. :meth:`Pulls.find` finds that pull request by its
branch, so Folio adopts it instead of opening a second one.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Final, Protocol

from dodaios.agentic_ide.github_checks import checks as aggregate
from dodaios.agentic_ide.github_link import GitHubError
from dodaios.self_build.code.github import HELD_BACK

_PULL_FIELDS: Final[str] = """
      id number url state isDraft headRefOid baseRefName mergeStateStatus mergeCommit { oid }
      author { login } isCrossRepository createdAt isInMergeQueue
      autoMergeRequest { enabledAt }
      baseRef { target { ... on Commit { statusCheckRollup { state } } } }
      commits(last: 1) { nodes { commit { oid statusCheckRollup {
        state contexts(first: 100) {
          totalCount
          checkRunCountsByState { state count }
          statusContextCountsByState { state count }
          nodes {
            __typename
            ... on CheckRun { name status conclusion detailsUrl checkSuite { workflowRun { url } } }
            ... on StatusContext { context state targetUrl }
          }
        }
      } } } }
"""
_BY_NUMBER: Final[str] = (
    """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    viewerPermission
    pullRequest(number: $number) {"""
    + _PULL_FIELDS
    + """    }
  }
}
"""
)
_BY_BRANCH: Final[str] = (
    """
query($owner: String!, $name: String!, $branch: String!) {
  repository(owner: $owner, name: $name) {
    viewerPermission
    pullRequests(headRefName: $branch, first: 5, orderBy: {field: CREATED_AT, direction: DESC}) {
      nodes {"""
    + _PULL_FIELDS
    + """      }
    }
  }
}
"""
)
#: The newest open pull requests, without what their checks say.
_NEWEST: Final[str] = """
query($owner: String!, $name: String!) {
  viewer { login }
  repository(owner: $owner, name: $name) {
    pullRequests(states: OPEN, first: 50, orderBy: {field: CREATED_AT, direction: DESC}) {
      nodes {
        id number url state isDraft headRefOid baseRefName createdAt isCrossRepository
        author { login } autoMergeRequest { enabledAt }
      }
    }
  }
}
"""
_PERMISSION: Final[str] = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) { viewerPermission isArchived defaultBranchRef { name } }
}
"""
_READY: Final[str] = """
mutation($id: ID!) {
  markPullRequestReadyForReview(input: {pullRequestId: $id}) { pullRequest { isDraft } }
}
"""
_NO_AUTO: Final[str] = """
mutation($id: ID!) {
  disablePullRequestAutoMerge(input: {pullRequestId: $id}) { pullRequest { id } }
}
"""
_DEQUEUE: Final[str] = """
mutation($id: ID!) {
  dequeuePullRequest(input: {id: $id}) { mergeQueueEntry { id } }
}
"""
#: What the checks of a pull request's head commit say, as Folio and its page word it.
#: Only ``passing`` lets a pull request merge on its checks.
OUTCOMES: Final[tuple[str, ...]] = ("passing", "failing", "running", "pending", "none")
#: The aggregated check state (``github_checks.PRIORITY``) as one of :data:`OUTCOMES`.
#: A state not named here (cancelled, stale, unknown) waits as ``pending``: never a pass.
_OUTCOME: Final[dict[str, str]] = {
    "success": "passing",
    "neutral": "passing",
    "skipped": "passing",
    "failure": "failing",
    "error": "failing",
    "startup_failure": "failing",
    "timed_out": "failing",
    "action_required": "failing",
    "running": "running",
    "none": "none",
}
#: Permissions that let the person's account push a branch.
CAN_PUSH: Final[frozenset[str]] = frozenset({"ADMIN", "MAINTAIN", "WRITE"})


@dataclass(frozen=True, slots=True)
class Pull:
    id: str
    number: int
    url: str
    #: ``OPEN`` | ``CLOSED`` | ``MERGED``.
    state: str
    draft: bool = False
    auto_merge: bool = False
    head_oid: str = ""
    #: One of :data:`OUTCOMES`, for the checks of :attr:`checked`.
    checks: str = "none"
    failing: tuple[str, ...] = ()
    #: The commit the checks ran on: the pull request's head when they are current.
    checked: str = ""
    #: Where a click on the checks goes (the failing or running run first).
    checks_url: str = ""
    passed: int = 0
    total: int = 0

    merge_oid: str = ""
    #: The branch it merges into, and whether GitHub shows any check on its newest commit.
    base: str = ""
    base_checked: bool = False
    #: GitHub's ``mergeStateStatus``; no merge is asked for in one of ``HELD_BACK``.
    merge_state: str = ""
    author: str = ""
    #: Its branch lives in somebody's fork.
    fork: bool = False
    created_ms: int = 0
    #: It waits in the repository's merge queue: GitHub merges it at its turn.
    queued: bool = False

    @property
    def passing(self) -> bool:
        return self.checks == "passing"

    def to_json(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "url": self.url,
            "draft": self.draft,
            "checks": self.checks,
            "checked": self.checked[:12],
            "checks_url": self.checks_url,
            "passed": self.passed,
            "total": self.total,
        }


class PullHost(Protocol):
    """GitHub as Folio uses it; tests pass a fake."""

    def permission(self, repo: str) -> str: ...
    def find(self, repo: str, branch: str) -> Pull | None: ...
    def get(self, repo: str, number: int) -> Pull: ...
    def mine(self, repo: str) -> list[Pull]: ...
    def create(
        self, repo: str, *, head: str, base: str, title: str, body: str, draft: bool
    ) -> Pull: ...
    def hold(self, pull: Pull) -> Pull: ...
    def dequeue(self, pull: Pull) -> Pull: ...
    def ready(self, pull: Pull) -> Pull: ...
    def release(self, pull: Pull) -> None: ...
    def merge(self, pull: Pull) -> None: ...
    def close(self, pull: Pull) -> None: ...
    def snapshot(self, repo: str) -> Any: ...
    def login(self) -> str: ...


def _split(repo: str) -> tuple[str, str]:
    owner, _, name = repo.partition("/")
    return owner, name


def _text(node: dict[str, Any], key: str) -> str:
    return str(node.get(key) or "")


def _ms(stamp: str) -> int:
    try:
        return int(datetime.fromisoformat(stamp).timestamp() * 1000)
    except ValueError:  # no readable date: 0, older than every run
        return 0


def outcome(rollup: dict[str, Any] | None, commit: str, head: str) -> dict[str, Any]:
    """What the checks of ``commit`` say about the pull request whose head is ``head``.

    Aggregated over every check (``github_checks.checks``), never over one page.
    Checks that ran on another commit than the head are not the head's: ``pending``.
    """
    ci = aggregate(rollup if isinstance(rollup, dict) else None, commit)
    word = _OUTCOME.get(ci.state, "pending")
    if head and commit and commit != head:
        word = "pending"
    return {
        "checks": word,
        "failing": tuple(name or "check" for name in ci.names) if word == "failing" else (),
        "checked": commit,
        "checks_url": ci.url,
        "passed": ci.passed,
        "total": ci.total,
    }


def _head_checks(node: dict[str, Any]) -> dict[str, Any]:
    commits = (node.get("commits") or {}).get("nodes") or []
    last = (commits[-1] if commits else None) or {}
    commit = last.get("commit") or {}
    head = _text(node, "headRefOid")
    return outcome(commit.get("statusCheckRollup"), str(commit.get("oid") or head), head)


def _pull(node: dict[str, Any]) -> Pull:
    return Pull(
        id=_text(node, "id"),
        number=int(node.get("number") or 0),
        url=_text(node, "url"),
        state=_text(node, "state"),
        draft=bool(node.get("isDraft")),
        auto_merge=bool(node.get("autoMergeRequest")),
        head_oid=_text(node, "headRefOid"),
        merge_oid=_text(node.get("mergeCommit") or {}, "oid"),
        base=_text(node, "baseRefName"),
        base_checked=bool(
            ((node.get("baseRef") or {}).get("target") or {}).get("statusCheckRollup")
        ),
        merge_state=_text(node, "mergeStateStatus"),
        author=_text(node.get("author") or {}, "login"),
        fork=bool(node.get("isCrossRepository")),
        created_ms=_ms(_text(node, "createdAt")),
        queued=bool(node.get("isInMergeQueue")),
        **_head_checks(node),
    )


class Pulls:
    """:class:`PullHost` on the code loop's ``GitHubApi`` (its token, its transport)."""

    def __init__(self, api: Any) -> None:
        self._api = api

    def _q(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        payload = self._api._q(query, variables)
        return payload if isinstance(payload, dict) else {}

    def _repository(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        found = (self._q(query, variables).get("data") or {}).get("repository")
        return found if isinstance(found, dict) else {}

    def login(self) -> str:
        return str(self._api.viewer().login)

    def snapshot(self, repo: str) -> Any:
        return self._api.snapshot(repo)

    def permission(self, repo: str) -> str:
        owner, name = _split(repo)
        found = self._repository(_PERMISSION, {"owner": owner, "name": name})
        if found.get("isArchived"):
            return ""
        return str(found.get("viewerPermission") or "").upper()

    def find(self, repo: str, branch: str) -> Pull | None:
        owner, name = _split(repo)
        found = self._repository(_BY_BRANCH, {"owner": owner, "name": name, "branch": branch})
        nodes = (found.get("pullRequests") or {}).get("nodes") or []
        pulls = [_pull(node) for node in nodes if isinstance(node, dict)]
        # A branch of the same name in somebody's fork is not the run's branch.
        pulls = [pull for pull in pulls if not pull.fork]
        opened = [pull for pull in pulls if pull.state == "OPEN"]
        found_pulls = opened or pulls
        return found_pulls[0] if found_pulls else None

    def get(self, repo: str, number: int) -> Pull:
        owner, name = _split(repo)
        found = self._repository(_BY_NUMBER, {"owner": owner, "name": name, "number": int(number)})
        node = found.get("pullRequest")
        if not isinstance(node, dict):
            raise GitHubError("GitHub does not know this pull request.", code="not_found")
        return _pull(node)

    def mine(self, repo: str) -> list[Pull]:
        """The newest open pull requests this account opened in ``repo``, none from a fork."""
        owner, name = _split(repo)
        data = self._q(_NEWEST, {"owner": owner, "name": name}).get("data") or {}
        login = _text(data.get("viewer") or {}, "login")
        nodes = ((data.get("repository") or {}).get("pullRequests") or {}).get("nodes") or []
        pulls = [_pull(node) for node in nodes if isinstance(node, dict)]
        return [pull for pull in pulls if login and pull.author == login and not pull.fork]

    def create(
        self, repo: str, *, head: str, base: str, title: str, body: str, draft: bool
    ) -> Pull:
        made = self._api.create_pull(
            repo, head=head, base=base, title=title, body=body, draft=draft
        )
        return Pull(id=made.id, number=made.number, url=made.url, state="OPEN", draft=draft)

    def hold(self, pull: Pull) -> Pull:
        """Keep an open pull request from merging unseen: auto-merge off.

        It stays open as it is (a draft stays a draft), so the person can
        review it and the repository's pull request CI keeps running on it.
        """
        if pull.state != "OPEN" or not pull.auto_merge:
            return pull
        self._q(_NO_AUTO, {"id": pull.id})
        return replace(pull, auto_merge=False)

    def dequeue(self, pull: Pull) -> Pull:
        """Take an open pull request out of the merge queue, where GitHub would merge it
        at its turn (a feature bet's prototype is never merged)."""
        if pull.state != "OPEN" or not pull.queued:
            return pull
        self._q(_DEQUEUE, {"id": pull.id})
        return replace(pull, queued=False)

    def ready(self, pull: Pull) -> Pull:
        """Mark a draft ready for review: a normal open pull request."""
        if pull.state != "OPEN" or not pull.draft:
            return pull
        self._q(_READY, {"id": pull.id})
        return replace(pull, draft=False)

    def release(self, pull: Pull) -> None:
        if pull.draft:
            self._q(_READY, {"id": pull.id})

    def merge(self, pull: Pull) -> None:
        """Merge it at the head that was read, never past a rule of the repository."""
        if pull.merge_state == "BLOCKED":
            raise GitHubError("A rule of the repository (a required review, perhaps) blocks it.")
        if pull.merge_state in HELD_BACK:
            raise GitHubError("GitHub has not said yet whether it may be merged.")
        self._api.merge_pull(pull.id, head_oid=pull.head_oid)

    def close(self, pull: Pull) -> None:
        self._api.close_pull(pull.id)
