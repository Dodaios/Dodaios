"""GitHub pull request inbox, revision-specific changes and explicit reviews."""

from __future__ import annotations

from typing import Any

from loguru import logger

from dodaios.agentic_ide import github_link, github_status, review_work
from dodaios.agentic_ide.github_link import GitHubError
from dodaios.core.branding import HTTP_USER_AGENT
from dodaios.core.http_pool import SyncHttpClientPool

_POOL = SyncHttpClientPool(timeout_s=20.0)
_SCOPES = {
    "mine": "author:@me",
    "direct": "user-review-requested:@me",
    "team": "team-review-requested-user:@me",
}

_INBOX = """
query($filter: String!, $after: String) {
  viewer { login }
  search(query:$filter, type:ISSUE, first:30, after:$after) {
    issueCount pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest {
      number title createdAt updatedAt isDraft reviewDecision mergeable
      repository { nameWithOwner } author { login }
      commits(last:1) { nodes { commit { statusCheckRollup { state } } } }
    }}
  }
}
"""

_DETAIL = """
query($owner:String!, $name:String!, $number:Int!) {
  viewer { login }
  repository(owner:$owner, name:$name) {
    nameWithOwner viewerPermission squashMergeAllowed mergeCommitAllowed rebaseMergeAllowed
    isPrivate labels(first:100) { nodes { name color description } }
    pullRequest(number:$number) {
      id number url title body state isDraft createdAt updatedAt mergedAt closedAt
      author { ...Who } mergedBy { login }
      headRefName baseRefName headRefOid baseRefOid additions deletions changedFiles
      headRef { id } headRepository { nameWithOwner } isMergeQueueEnabled isInMergeQueue
      mergeCommit { oid }
      history: commits(first:100) {
        totalCount pageInfo { endCursor hasNextPage }
        nodes { commit { oid messageHeadline committedDate author { name } url } }
      }
      mergeable mergeStateStatus reviewDecision viewerDidAuthor viewerCanUpdate
      viewerCanEnableAutoMerge viewerCanDisableAutoMerge autoMergeRequest { mergeMethod }
      mergeQueueEntry { position }
      labels(first:50) { nodes { id name color } }
      reviewRequests(first:50) { nodes { requestedReviewer {
        __typename ... on User { login avatarUrl(size:48) } ... on Bot { login avatarUrl(size:48) }
      }}}
      comments(last:50) { totalCount nodes { author { ...Who } body createdAt url } }
      reviews(last:50) {
        totalCount nodes { author { ...Who } state body createdAt url }
      }
      reviewThreads(first:50) { totalCount nodes {
        id path line originalLine diffSide isOutdated isResolved
        viewerCanReply viewerCanResolve viewerCanUnresolve
        comments(last:20) {
          totalCount nodes { author { ...Who } body createdAt url }
        }
      }}
      commits(last:1) { nodes { commit { statusCheckRollup {
        state contexts(first:100) { totalCount nodes {
          ... on CheckRun { name status conclusion detailsUrl }
          ... on StatusContext { context state targetUrl }
        }}
      }}}}
    }
  }
}
fragment Who on Actor { login avatarUrl(size:48) __typename }
"""

_HEAD = """
query($owner:String!, $name:String!, $number:Int!) {
  repository(owner:$owner, name:$name) {
    pullRequest(number:$number) {
      id headRefName headRefOid baseRefOid state viewerDidAuthor isDraft isMergeQueueEnabled
      headRef { id } labels(first:30) { nodes { name } }
    }
  }
}
"""


def _variables(repo: str, number: int) -> dict[str, Any]:
    if not github_link.REPO_RE.fullmatch(repo) or repo.split("/")[1] in (".", "..") or number < 1:
        raise GitHubError("Invalid pull request.", code="invalid")
    owner, name = repo.split("/")
    return {"owner": owner, "name": name, "number": number}


def inbox(token: str, scope: str, after: str = "", search: str = "") -> dict[str, Any]:
    """Page each queue independently, including direct vs. team review requests."""
    clause = _SCOPES[scope] if scope != "search" else search.strip()
    variables = {
        "filter": f"is:pr is:open archived:false {clause} sort:updated-desc",
        "after": after or None,
    }
    result = github_link.graphql(token, _INBOX, variables)
    data = result.get("data") or {}
    page = data.get("search")
    if not page or result.get("errors"):
        raise GitHubError("Could not read the inbox.")
    info = page["pageInfo"]
    rows = []
    for node in page["nodes"]:
        if node and node.get("number"):
            node["repo"] = node.pop("repository")["nameWithOwner"]
            rows.append(node)
    return {
        "login": data["viewer"]["login"],
        "rows": rows,
        "total": page["issueCount"],
        "next": info["endCursor"] if info["hasNextPage"] else None,
    }


def detail(token: str, repo: str, number: int, *, local: bool = True) -> dict[str, Any]:
    """The pull request as GitHub has it. ``local`` adds whether its head is on the
    local and GitHub main: git in the connected folder and one more GitHub call."""
    result = github_link.graphql(token, _DETAIL, _variables(repo, number))
    data = result.get("data") or {}
    repository = data.get("repository") or {}
    pr = repository.pop("pullRequest", None)
    if not pr:
        raise GitHubError("Pull request unavailable.", code="repo_missing")
    merge = (pr.get("mergeCommit") or {}).get("oid", "") if pr["state"] == "MERGED" else ""
    head = pr["headRefOid"]
    target = repository["nameWithOwner"]
    facts = (
        {
            "localMain": review_work.pr_local_main(target, head, merge),
            "githubMain": github_main(token, target, merge or head),
        }
        if local
        else {}
    )
    return {
        **facts,
        **pr,
        "repo": repository["nameWithOwner"],
        "repository": repository,
        "login": data["viewer"]["login"],
        "partial": bool(result.get("errors")),
    }


def github_main(token: str, repo: str, sha: str) -> bool | None:
    """Compare with the live GitHub main branch, never the cached origin/main."""
    if not sha or not github_link.REPO_RE.fullmatch(repo):
        return None
    try:
        answer = _rest(token, f"{repo}/compare/main...{sha}?per_page=1")
    except GitHubError as exc:
        logger.debug("Review main comparison unavailable: {}", exc.code)
        return None
    return {"identical": True, "behind": True, "ahead": False, "diverged": False}.get(
        answer.get("status")
    )


def _revision(token: str, repo: str, number: int, head: str, base: str) -> dict[str, Any]:
    result = github_link.graphql(token, _HEAD, _variables(repo, number))
    pr = ((result.get("data") or {}).get("repository") or {}).get("pullRequest")
    if not pr or pr["headRefOid"] != head or pr["baseRefOid"] != base:
        raise GitHubError("The revision changed.", code="stale")
    return pr


def _rest(token: str, endpoint: str, payload: dict[str, Any] | None = None) -> Any:
    import httpx

    try:
        response = _POOL.client().request(
            "GET" if payload is None else "POST",
            f"https://api.github.com/repos/{endpoint}",
            headers={
                "Authorization": f"Bearer {token}",
                "User-Agent": HTTP_USER_AGENT,
                "Accept": "application/vnd.github+json",
            },
            json=payload,
        )
        if response.status_code >= 400:
            code = {
                401: "not_connected",
                403: "refused",
                404: "repo_missing",
                422: "refused",
                429: "rate_limited",
            }.get(response.status_code, "error")
            raise GitHubError("GitHub refused this request.", code=code)
        return response.json()
    except GitHubError:
        raise
    except (httpx.HTTPError, ValueError, OSError) as exc:
        logger.debug("Review request failed: {}", type(exc).__name__)
        raise GitHubError("GitHub could not be reached.", code="unreachable") from exc


def files(token: str, repo: str, number: int, head: str, base: str, page: int) -> dict[str, Any]:
    """Use GitHub's file API for textual patches. Never check out a contributor's code."""
    _variables(repo, number)
    data = _rest(token, f"{repo}/pulls/{number}/files?per_page=30&page={page}")
    _revision(token, repo, number, head, base)
    if not isinstance(data, list):
        raise GitHubError("Unexpected patch response.")
    fields = ("filename", "previous_filename", "status", "additions", "deletions", "patch")
    rows = [{key: entry.get(key) for key in fields} for entry in data]
    return {"rows": rows}


#: Pull request artifacts larger than this are left on GitHub.
_ARTIFACT_HTML_BYTES = 512 * 1024
_ARTIFACT_MARKDOWN_CHARS = 65536


def artifacts(token: str, repo: str, number: int, head: str, page: int) -> dict[str, Any]:
    """What tools attached to this head of the pull request: notes and HTML reports."""
    _variables(repo, number)
    try:
        data = _rest(
            token, f"{repo}/pulls/{number}/artifacts?per_page=10&page={page}&commit_oid={head}"
        )
    except GitHubError as exc:
        if exc.code != "repo_missing":
            raise
        # Repositories without artifacts answer 404 rather than an empty list.
        return {"rows": [], "more": False}
    if not isinstance(data, list):
        raise GitHubError("Unexpected artifacts response.")
    rows = []
    for entry in data:
        body = str(entry.get("body") or "")
        kind = entry.get("type")
        rows.append(
            {
                "number": entry.get("number"),
                "name": entry.get("name") or "",
                "type": kind,
                "author": (entry.get("updated_by_actor") or {}).get("login"),
                "updatedAt": entry.get("updated_at"),
                "markdown": body
                if kind == "generic" and len(body) <= _ARTIFACT_MARKDOWN_CHARS
                else None,
                "html": body
                if kind == "embedded_html" and len(body.encode()) <= _ARTIFACT_HTML_BYTES
                else None,
            }
        )
    return {"rows": rows, "more": len(data) == 10}


def _change_label(token: str, repo: str, pr_id: str, name: str, *, add: bool) -> None:
    owner, project = repo.split("/")
    lookup = """query($owner:String!, $project:String!, $name:String!) {
      repository(owner:$owner, name:$project) { label(name:$name) { id } }
    }"""
    data = github_link.graphql(token, lookup, {"owner": owner, "project": project, "name": name})
    label = ((data.get("data") or {}).get("repository") or {}).get("label")
    if not label:
        raise GitHubError("Label unavailable.", code="refused")
    query = (
        """mutation($input:AddLabelsToLabelableInput!) {
          addLabelsToLabelable(input:$input) { clientMutationId }
        }"""
        if add
        else """mutation($input:RemoveLabelsFromLabelableInput!) {
          removeLabelsFromLabelable(input:$input) { clientMutationId }
        }"""
    )
    params = {"labelableId": pr_id, "labelIds": [label["id"]]}
    result = github_link.graphql(token, query, {"input": params})
    if result.get("errors") or not result.get("data"):
        raise GitHubError("Label update refused.", code="refused")


def _review_body(
    pr: dict[str, Any], action: str, head: str, text: str, comments: list[dict[str, Any]]
) -> dict[str, Any]:
    if action != "COMMENT" and (pr["viewerDidAuthor"] or pr["isDraft"]):
        raise GitHubError("Cannot review this pull request.", code="refused")
    if not text.strip() and (action == "REQUEST_CHANGES" or (action == "COMMENT" and not comments)):
        raise GitHubError("A comment is required.", code="invalid")
    body: dict[str, Any] = {"event": action, "commit_id": head}
    if text.strip():
        body["body"] = text.strip()
    if comments:
        body["comments"] = comments
    return body


#: GraphQL mutation and input type behind each lifecycle decision.
_MUTATIONS = {
    "ENABLE": ("enablePullRequestAutoMerge", "EnablePullRequestAutoMergeInput"),
    "DISABLE": ("disablePullRequestAutoMerge", "DisablePullRequestAutoMergeInput"),
    "TITLE": ("updatePullRequest", "UpdatePullRequestInput"),
    "BODY": ("updatePullRequest", "UpdatePullRequestInput"),
    "MERGE": ("mergePullRequest", "MergePullRequestInput"),
    "ENQUEUE": ("enqueuePullRequest", "EnqueuePullRequestInput"),
    "DEQUEUE": ("dequeuePullRequest", "DequeuePullRequestInput"),
    "READY": ("markPullRequestReadyForReview", "MarkPullRequestReadyForReviewInput"),
    "DRAFT": ("convertPullRequestToDraft", "ConvertPullRequestToDraftInput"),
    "UPDATE_BRANCH": ("updatePullRequestBranch", "UpdatePullRequestBranchInput"),
    "CLOSE": ("closePullRequest", "ClosePullRequestInput"),
    "REOPEN": ("reopenPullRequest", "ReopenPullRequestInput"),
    "NOTE": ("addComment", "AddCommentInput"),
    "DELETE_BRANCH": ("deleteRef", "DeleteRefInput"),
    "REVERT": ("revertPullRequest", "RevertPullRequestInput"),
    "REPLY": ("addPullRequestReviewThreadReply", "AddPullRequestReviewThreadReplyInput"),
    "RESOLVE": ("resolveReviewThread", "ResolveReviewThreadInput"),
    "UNRESOLVE": ("unresolveReviewThread", "UnresolveReviewThreadInput"),
}
_ANY_STATE = ("OPEN", "CLOSED", "MERGED")
#: The label that marks a pull request as waiting for a person's merge approval.
APPROVAL_LABEL = "awaiting-approval"
#: The states a decision applies to; everything else needs an open pull request.
_STATES = {
    "REOPEN": ("CLOSED",),
    "DELETE_BRANCH": ("MERGED", "CLOSED"),
    "REVERT": ("MERGED",),
    "NOTE": _ANY_STATE,
    "REPLY": _ANY_STATE,
    "RESOLVE": _ANY_STATE,
    "UNRESOLVE": _ANY_STATE,
}


def _thread_input(action: str, text: str, thread: str) -> dict[str, str]:
    """A review thread is answered or settled by its own id, not the pull request's."""
    if not thread or (action == "REPLY" and not text.strip()):
        raise GitHubError("A thread and an answer are required.", code="invalid")
    if action == "REPLY":
        return {"pullRequestReviewThreadId": thread, "body": text.strip()}
    return {"threadId": thread}


def _mutation_input(
    pr: dict[str, Any], action: str, head: str, text: str, method: str, thread: str = ""
) -> Any:
    pid = pr["id"]
    if action in ("REPLY", "RESOLVE", "UNRESOLVE"):
        return _thread_input(action, text, thread)
    if action == "ENABLE":
        return {"pullRequestId": pid, "expectedHeadOid": head, "mergeMethod": method}
    if action == "MERGE":
        return {"pullRequestId": pid, "expectedHeadOid": head, "mergeMethod": method}
    if action == "ENQUEUE":
        return {"pullRequestId": pid, "expectedHeadOid": head}
    if action == "DEQUEUE":
        return {"id": pid}
    if action == "TITLE" and text.strip():
        return {"pullRequestId": pid, "title": text.strip()}
    if action == "BODY":
        return {"pullRequestId": pid, "body": text}
    if action == "UPDATE_BRANCH" and method in ("MERGE", "REBASE"):
        return {"pullRequestId": pid, "expectedHeadOid": head, "updateMethod": method}
    if action == "NOTE" and text.strip():
        return {"subjectId": pid, "body": text.strip()}
    if action == "DELETE_BRANCH":
        ref = pr.get("headRef") or {}
        if not ref.get("id"):
            raise GitHubError("The branch is already gone.", code="stale")
        return {"refId": ref["id"]}
    if action in ("DISABLE", "READY", "DRAFT", "CLOSE", "REOPEN", "REVERT"):
        return {"pullRequestId": pid}
    raise GitHubError("Unknown decision.", code="invalid")


def submit(
    token: str,
    repo: str,
    number: int,
    head: str,
    base: str,
    action: str,
    text: str,
    method: str,
    comments: list[dict[str, Any]],
    thread: str = "",
) -> dict[str, Any]:
    """One user-confirmed decision, bound to the revision visible in the review."""
    pr = _revision(token, repo, number, head, base)
    if pr["state"] not in _STATES.get(action, ("OPEN",)):
        raise GitHubError("This pull request changed state.", code="stale")
    result = _decide(token, repo, number, head, pr, action, text, method, comments, thread)
    # The thread list and the pane headers show this pull request too.
    github_status.changed_here(repo, number, str(pr.get("headRefName") or ""))
    return result


def _decide(
    token: str,
    repo: str,
    number: int,
    head: str,
    pr: dict[str, Any],
    action: str,
    text: str,
    method: str,
    comments: list[dict[str, Any]],
    thread: str,
) -> dict[str, Any]:
    if action in ("APPROVE", "REQUEST_CHANGES", "COMMENT"):
        body = _review_body(pr, action, head, text, comments)
        _rest(token, f"{repo}/pulls/{number}/reviews", body)
        return {}
    if action == "REVIEWER" and text.strip():
        _rest(token, f"{repo}/pulls/{number}/requested_reviewers", {"reviewers": [text.strip()]})
        return {}
    if action in ("ADD_LABEL", "REMOVE_LABEL") and text.strip():
        _change_label(token, repo, pr["id"], text.strip(), add=action == "ADD_LABEL")
        return {}
    if action == "MERGE" and pr.get("isMergeQueueEnabled"):
        _request_queue(token, pr, head, method)
    else:
        answer = _mutate(token, action, _mutation_input(pr, action, head, text, method, thread))
        opened = (answer.get("revertPullRequest") or {}).get("number")
        if opened:
            return {"opened": opened}
    if action in ("MERGE", "ENABLE"):
        _release_approval_label(token, repo, pr)
    return {}


def _mutate(token: str, action: str, params: dict[str, Any]) -> dict[str, Any]:
    name, kind = _MUTATIONS[action]
    picked = "revertPullRequest { number }" if action == "REVERT" else "clientMutationId"
    query = f"mutation($input:{kind}!) {{ {name}(input:$input) {{ {picked} }} }}"
    result = github_link.graphql(token, query, {"input": params})
    answer = (result.get("data") or {}).get(name)
    if result.get("errors") or not isinstance(answer, dict):
        logger.debug("Pull request decision refused: {}", str(result.get("errors"))[:300])
        raise GitHubError("Could not apply the decision.", code="refused")
    return answer


def _request_queue(token: str, pr: dict[str, Any], head: str, method: str) -> None:
    """Merge through the base branch's merge queue the way the repository's own
    tooling does: auto-merge, so GitHub queues it once its required checks pass.
    A repository that turned auto-merge off still takes a direct entry."""
    try:
        _mutate(token, "ENABLE", _mutation_input(pr, "ENABLE", head, "", method))
    except GitHubError as exc:
        logger.info("Auto-merge refused ({}); joining the merge queue directly", exc.code)
        _mutate(token, "ENQUEUE", _mutation_input(pr, "ENQUEUE", head, "", method))


def _release_approval_label(token: str, repo: str, pr: dict[str, Any]) -> None:
    """The person approved the merge: a pull request marked as waiting for that
    approval no longer is, as when the repository's landing script approves it."""
    labels = {node.get("name") for node in ((pr.get("labels") or {}).get("nodes") or [])}
    if APPROVAL_LABEL not in labels:
        return
    try:
        _change_label(token, repo, pr["id"], APPROVAL_LABEL, add=False)
    except GitHubError as exc:
        # The merge itself went through; a label left behind is only cosmetic.
        logger.warning("Could not remove {} after the merge request: {}", APPROVAL_LABEL, exc.code)
