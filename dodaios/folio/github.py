"""What Folio asks GitHub about a pull request, on top of the code loop's client.

The code loop's ``GitHubApi`` opens, reads, merges and closes pull requests.
Folio also has to *hold* one: in the modes that end at a review, nothing may
merge unseen, also not through a repository's own auto-merge or merge queue.
A draft pull request cannot be merged by any of them, so the hold is: keep it
a draft and switch auto-merge off (:meth:`Pulls.hold`). The person's approval
releases it.

A coding agent may open the pull request itself when the repository's own
instructions tell it to. :meth:`Pulls.find` finds that pull request by its
branch, so Folio adopts it instead of opening a second one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Protocol

from dodaios.agentic_ide.github_link import GitHubError

_PULL_FIELDS: Final[str] = """
      id number url state isDraft headRefOid mergeCommit { oid }
      autoMergeRequest { enabledAt }
      commits(last: 1) {
        nodes { commit { statusCheckRollup {
          state
          contexts(first: 30) { nodes {
            ... on CheckRun { name conclusion }
            ... on StatusContext { context state }
          } }
        } } }
      }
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
_PERMISSION: Final[str] = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) { viewerPermission isArchived defaultBranchRef { name } }
}
"""
_TO_DRAFT: Final[str] = """
mutation($id: ID!) {
  convertPullRequestToDraft(input: {pullRequestId: $id}) { pullRequest { isDraft } }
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
_BAD: Final[frozenset[str]] = frozenset(
    {"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"}
)
#: A check rollup as the page words it.
_CHECK_WORDS: Final[dict[str, str]] = {
    "SUCCESS": "success",
    "FAILURE": "failure",
    "ERROR": "failure",
    "PENDING": "pending",
    "EXPECTED": "pending",
    "": "",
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
    #: ``SUCCESS`` | ``FAILURE`` | ``ERROR`` | ``PENDING`` | ``EXPECTED`` | ``""`` (no checks).
    checks: str = ""
    failing: tuple[str, ...] = ()

    merge_oid: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "url": self.url,
            "draft": self.draft,
            "checks": _CHECK_WORDS.get(self.checks.upper(), self.checks.lower()),
        }


class PullHost(Protocol):
    """GitHub as Folio uses it; tests pass a fake."""

    def permission(self, repo: str) -> str: ...
    def find(self, repo: str, branch: str) -> Pull | None: ...
    def get(self, repo: str, number: int) -> Pull: ...
    def create(
        self, repo: str, *, head: str, base: str, title: str, body: str, draft: bool
    ) -> Pull: ...
    def hold(self, pull: Pull) -> Pull: ...
    def release(self, pull: Pull) -> None: ...
    def merge(self, pull: Pull) -> None: ...
    def close(self, pull: Pull) -> None: ...
    def snapshot(self, repo: str) -> Any: ...
    def login(self) -> str: ...


def _split(repo: str) -> tuple[str, str]:
    owner, _, name = repo.partition("/")
    return owner, name


def _failed(ctx: Any) -> bool:
    if not isinstance(ctx, dict):
        return False
    return str(ctx.get("conclusion") or ctx.get("state") or "").upper() in _BAD


def _rollup(node: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
    """``(state, failing check names)`` of the head commit's check rollup."""
    commits = (node.get("commits") or {}).get("nodes") or []
    last = commits[-1] if commits else None
    rollup = ((last or {}).get("commit") or {}).get("statusCheckRollup") or {}
    contexts = (rollup.get("contexts") or {}).get("nodes") or []
    failing = [
        str(ctx.get("name") or ctx.get("context") or "check") for ctx in contexts if _failed(ctx)
    ]
    return str(rollup.get("state") or ""), tuple(failing[:10])


def _text(node: dict[str, Any], key: str) -> str:
    return str(node.get(key) or "")


def _pull(node: dict[str, Any]) -> Pull:
    checks, failing = _rollup(node)
    return Pull(
        id=_text(node, "id"),
        number=int(node.get("number") or 0),
        url=_text(node, "url"),
        state=_text(node, "state"),
        draft=bool(node.get("isDraft")),
        auto_merge=bool(node.get("autoMergeRequest")),
        head_oid=_text(node, "headRefOid"),
        merge_oid=_text(node.get("mergeCommit") or {}, "oid"),
        checks=checks,
        failing=failing,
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

    def create(
        self, repo: str, *, head: str, base: str, title: str, body: str, draft: bool
    ) -> Pull:
        made = self._api.create_pull(
            repo, head=head, base=base, title=title, body=body, draft=draft
        )
        return Pull(id=made.id, number=made.number, url=made.url, state="OPEN", draft=draft)

    def hold(self, pull: Pull) -> Pull:
        """Keep an open pull request from merging: a draft, with auto-merge off."""
        if pull.state != "OPEN":
            return pull
        if pull.auto_merge:
            self._q(_NO_AUTO, {"id": pull.id})
        if not pull.draft:
            self._q(_TO_DRAFT, {"id": pull.id})
        return Pull(
            id=pull.id,
            number=pull.number,
            url=pull.url,
            state=pull.state,
            draft=True,
            auto_merge=False,
            head_oid=pull.head_oid,
            checks=pull.checks,
            failing=pull.failing,
        )

    def release(self, pull: Pull) -> None:
        if pull.draft:
            self._q(_READY, {"id": pull.id})

    def merge(self, pull: Pull) -> None:
        self._api.merge_pull(pull.id, head_oid=pull.head_oid)

    def close(self, pull: Pull) -> None:
        self._api.close_pull(pull.id)
