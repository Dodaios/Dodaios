"""Code Review uses the same GitHub account and local thread evidence as the Git tab."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from loguru import logger
from pydantic import BaseModel, Field

from dodaios.agentic_ide import code_review, github_link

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
def detail(request: Request, token: Token, repo: Repo, number: Number) -> dict:
    result = code_review.detail(token, repo, number)
    _attribute(request, [result], investigate=True)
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
    ]
    method: Literal["MERGE", "SQUASH", "REBASE"] = "MERGE"
    text: str = Field("", max_length=65536)
    comments: list[LineComment] = Field(default_factory=list, max_length=100)


@router.post("/submit")
def submit(token: Token, body: Decision) -> dict:
    code_review.submit(token, **body.model_dump())
    return {"ok": True}
