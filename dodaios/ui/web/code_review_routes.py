"""Code Review uses the same GitHub account and local thread evidence as the Git tab."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import aclosing
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from loguru import logger
from pydantic import BaseModel, Field

from dodaios.agentic_ide import code_review, github_link, review_work, ship

router = APIRouter(prefix="/api/agentic-ide/git/github/review", tags=["code-review"])


def _connection() -> Iterator[str]:
    credential = github_link.credential()
    if not credential:
        raise HTTPException(403, "not_connected")
    try:
        yield credential.token
    except github_link.GitHubError as exc:
        status = {
            "invalid": 422,
            "stale": 409,
            "refused": 403,
            "repo_missing": 404,
            "not_connected": 403,
            "rate_limited": 429,
        }.get(exc.code, 502)
        raise HTTPException(status, exc.code) from None


Token = Annotated[str, Depends(_connection)]
Repo = Annotated[str, Query(max_length=140)]
Number = Annotated[int, Query(ge=1, le=2147483647)]
Sha = Annotated[str, Query(pattern=r"^[a-f0-9]{40}$")]


def _attribute(request: Request, rows: list[dict[str, Any]], *, investigate: bool = False) -> None:
    from dodaios.agent_chat.catalog import provider_row
    from dodaios.agent_chat.store_reviews import review_threads
    from dodaios.ui.web.agent_chat_routes import _service

    indexed = {(row["repo"].casefold(), row["number"]): row for row in rows}
    if not indexed:
        return
    try:
        opened = {
            key: int(
                datetime.fromisoformat(pr["createdAt"].replace("Z", "+00:00")).timestamp() * 1000
            )
            for key, pr in indexed.items()
        }
        for link in review_threads(_service(request).store, opened, investigate=investigate):
            pr = indexed[(link["repo"].casefold(), link["number"])]
            provider = provider_row(link.get("provider", ""))
            pr.setdefault("agents", []).append(
                {
                    "thread": link["session_id"],
                    "title": link["title"],
                    "name": provider.label if provider else link.get("provider", ""),
                    "model": link.get("model", ""),
                }
            )
    except (HTTPException, sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        # A detached chat service must not prevent reviewing on a headless server.
        logger.warning("Review thread lookup unavailable: {}", type(exc).__name__)


@router.get("/preview-center")
def preview_center() -> dict[str, bool]:
    """Advertise the optional reviewer only for this checkout or one of its preview slots."""
    import hashlib
    import json
    import os
    from http.client import HTTPConnection
    from http.client import HTTPException as ProtocolError
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    if not (root / ".git").is_dir():
        return {"available": False}
    conn = HTTPConnection("127.0.0.1", 48970, timeout=1)
    try:
        conn.request("GET", "/project")
        expected = hashlib.sha256(os.fsencode(root.resolve())).hexdigest()[:20]
        if os.environ.get("JARVIS_PREVIEW_SLOT"):
            expected = os.environ.get("JARVIS_PREVIEW_PROJECT", "")
            if not expected:
                return {"available": False}
        data = json.loads(conn.getresponse().read(512))
        return {"available": isinstance(data, dict) and data.get("project") == expected}
    except (OSError, ValueError, ProtocolError) as exc:
        logger.debug("Local review center not running: {}", type(exc).__name__)
        return {"available": False}
    finally:
        conn.close()


@router.get("/threads")
def threads(
    request: Request,
    offset: int = Query(0, ge=0),
    search: str = Query("", max_length=256),
) -> dict:
    from dodaios.agent_chat.store_reviews import review_index
    from dodaios.ui.web.agent_chat_routes import _service

    return review_index(_service(request).store, offset, 60, search.strip())


@router.get("/work")
def work(
    request: Request,
    thread: str = Query("", max_length=256),
    workspace: str = Query("", max_length=256),
    pane: str = Query("", max_length=256),
    file: str = Query("", max_length=4096),
    revision: str = Query("", max_length=64),
    pending: bool = False,
) -> dict:
    """One review per coding session, even before GitHub is connected."""
    from dataclasses import replace
    from functools import lru_cache

    from dodaios.ui.web.agentic_ide_git_routes import (
        _pane_records,
        _thread_and_agent,
        get_registry,
        thread_branch_record,
    )

    if thread and not workspace:
        session, _, _ = _thread_and_agent(request, thread)
        if session.computer_id:
            return {}
        record = thread_branch_record(request, thread)
    elif workspace and pane and not thread:
        active = get_registry().get(workspace)
        match = (
            next((r for r in _pane_records(active) if r.history_id == pane), None)
            if active
            else None
        )
        if not match:
            raise HTTPException(404, "unavailable")
        record = match
    else:
        raise HTTPException(422, "invalid")
    if record.events:
        # Branch attribution, shared edits and checks use the same event snapshot.
        record = replace(record, events=lru_cache(maxsize=1)(record.events))
    if file and not revision:
        raise HTTPException(422, "invalid")
    try:
        result = review_work.snapshot(record, file=file, revision=revision, pending=pending)
    except github_link.GitHubError as exc:
        raise HTTPException(409, exc.code) from None
    if not file:
        result["checks"] = review_work.recorded_checks(record)
    if not file and result.get("commits") and result.get("repo"):
        cred = github_link.credential()
        if cred:
            result["githubMain"] = code_review.github_main(
                cred.token, result["repo"], result["head"]
            )
    return result


@router.get("/inbox")
def inbox(
    request: Request,
    token: Token,
    scope: Literal["mine", "direct", "team", "search"],
    after: str = Query("", max_length=500),
    search: str = Query("", max_length=256),
) -> dict:
    if scope == "search" and not search.strip():
        raise HTTPException(422, "invalid")
    result = code_review.inbox(token, scope, after, search)
    _attribute(request, result["rows"])
    return result


@router.get("/detail")
def detail(request: Request, token: Token, repo: Repo, number: Number, lean: bool = False) -> dict:
    """``lean`` (the IDE's Pull request tab, read every 30 s) skips the local git
    checks, the main comparison and the search of thread history."""
    result = code_review.detail(token, repo, number, local=not lean)
    _attribute(request, [result], investigate=not lean)
    return result


@router.get("/files")
def files(
    token: Token,
    repo: Repo,
    number: Number,
    head: Sha,
    base: Sha,
    page: int = Query(1, ge=1, le=100),
) -> dict:
    return code_review.files(token, repo, number, head, base, page)


@router.get("/artifacts")
def artifacts(
    token: Token, repo: Repo, number: Number, head: Sha, page: int = Query(1, ge=1, le=50)
) -> dict:
    return code_review.artifacts(token, repo, number, head, page)


class LineComment(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    side: Literal["LEFT", "RIGHT"]
    line: int = Field(ge=1)
    body: str = Field(min_length=1, max_length=65536)


class Decision(BaseModel):
    repo: str = Field(max_length=140)
    number: int = Field(ge=1, le=2147483647)
    head: str = Field(pattern=r"^[a-f0-9]{40}$")
    base: str = Field(pattern=r"^[a-f0-9]{40}$")
    action: Literal[
        "COMMENT",
        "APPROVE",
        "REQUEST_CHANGES",
        "ENABLE",
        "DISABLE",
        "TITLE",
        "REVIEWER",
        "ADD_LABEL",
        "REMOVE_LABEL",
        "BODY",
        "MERGE",
        "DEQUEUE",
        "READY",
        "DRAFT",
        "UPDATE_BRANCH",
        "CLOSE",
        "REOPEN",
        "NOTE",
        "DELETE_BRANCH",
        "REVERT",
        "REPLY",
        "RESOLVE",
        "UNRESOLVE",
    ]
    method: Literal["MERGE", "SQUASH", "REBASE"] = "MERGE"
    text: str = Field("", max_length=65536)
    comments: list[LineComment] = Field(default_factory=list, max_length=100)
    thread: str = Field("", max_length=200, pattern=r"^[A-Za-z0-9_=-]*$")


@router.post(
    "/submit",
    summary="Merge, close, approve or comment on a pull request",
    # It speaks and merges in the person's name.
    openapi_extra={"x-jarvis-dangerous": True},
)
def submit(request: Request, token: Token, body: Decision) -> dict:
    from dodaios.ui.web.agentic_ide_git_routes import forget_status_answers

    result = code_review.submit(token, **body.model_dump())
    # The thread list asks again at once; it must not get the answer from before.
    forget_status_answers(request)
    return {"ok": True, **result}


_active_ship: set[tuple[str, int]] = set()


@router.post(
    "/ship",
    summary="Review a pull request and optionally merge the selected revision",
    openapi_extra={"x-jarvis-dangerous": True},
)
def run_ship(request: Request, token: Token, body: ship.Run) -> StreamingResponse:
    """Stream one bounded run. Only the server can supply verdicts or choose a mutation."""
    from dodaios.ui.web.agentic_ide_git_routes import forget_status_answers

    async def events() -> AsyncIterator[str]:
        key = (body.repo.casefold(), body.number)
        if key in _active_ship:
            yield '{"stage":"error","code":"busy"}\n'
            return
        _active_ship.add(key)
        try:
            async with aclosing(ship.conduct(token, body)) as run:
                async for event in run:
                    if event["stage"] in ("merged", "queued"):
                        forget_status_answers(request)
                    yield json.dumps(event) + "\n"
                    if await request.is_disconnected():
                        return
        except github_link.GitHubError as exc:
            logger.info("Ship stopped before completion ({})", exc.code)
            yield json.dumps({"stage": "error", "code": exc.code}) + "\n"
        except Exception as exc:  # broad-except: isolate provider errors after streaming starts
            logger.warning("Ship review stopped ({})", type(exc).__name__)
            yield '{"stage":"error","code":"failed"}\n'
        finally:
            _active_ship.discard(key)

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


class PullRequestRefBody(BaseModel):
    repo: str = Field(min_length=3, max_length=140)
    number: int = Field(ge=1, le=2147483647)


class PullRequestStatesRequest(BaseModel):
    prs: list[PullRequestRefBody] = Field(default_factory=list, max_length=50)


@router.post("/states")
def pr_states(body: PullRequestStatesRequest) -> dict[str, Any]:
    """Batch-read live pull request states for inline chat badges."""
    credential = github_link.credential()
    if not credential:
        return {"states": {}, "connected": False}
    try:
        states = code_review.pr_states(
            credential.token,
            [(item.repo, item.number) for item in body.prs],
        )
        return {"states": states, "connected": True}
    except github_link.GitHubError as exc:
        logger.debug("Inline PR state batch unavailable: {}", exc.code)
        return {"states": {}, "connected": True, "error": exc.code}
