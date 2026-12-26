"""The thread list's status polling: one batched request, its own limiter, a short cache.

ADR-0049, items 6 and 16.
"""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import done_gate_status, github_status, thread_folders
from dodaios.ui.web import agentic_ide_git_routes as routes
from dodaios.ui.web.agent_chat_routes import router as chat_router


@pytest.fixture
def project(tmp_path: Path, monkeypatch) -> Path:
    folder = tmp_path / "project"
    folder.mkdir()
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [folder.resolve()])
    return folder


def _app(tmp_path: Path) -> tuple[FastAPI, AgentChatService]:
    service = AgentChatService(
        AgentChatStore(tmp_path / "db.sqlite"), default_cwd=lambda: str(tmp_path)
    )
    app = FastAPI()
    app.include_router(chat_router)
    app.include_router(routes.router)
    app.state.agent_chat = service
    return app, service


def _thread(service: AgentChatService, folder: Path, vendor: str = "") -> str:
    session = service.store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(folder),
        permission_mode="default",
        surface="agent",
    )
    if vendor:
        service.store.update_session(session.session_id, vendor_session=vendor)
    return session.session_id


def _fake_boards(monkeypatch) -> dict[str, int]:
    """Deterministic answers per thread; counts the reads per board key."""
    reads: dict[str, int] = {}

    def board(key, records, *, wait=0):
        reads[key] = reads.get(key, 0) + 1
        (record,) = records
        return {
            "panes": {"thread": {"number": len(key), "session": record.session_id}},
            "refreshing": False,
            "age": 1.0,
            "waiting": [],
            "failed": False,
        }

    def gates(records):
        return {
            record.pane: {"verdict": "DONE", "session": record.session_id} for record in records
        }

    monkeypatch.setattr(github_status, "board", board)
    monkeypatch.setattr(done_gate_status, "board", gates)
    return reads


def test_the_batch_answers_each_thread_exactly_as_its_own_routes_do(
    tmp_path: Path, project: Path, monkeypatch
) -> None:
    _fake_boards(monkeypatch)
    app, service = _app(tmp_path)
    one = _thread(service, project, vendor="vendor-one")
    two = _thread(service, project, vendor="vendor-two")
    with TestClient(app) as client:
        batch = client.post(
            "/api/agentic-ide/git/thread-status/batch",
            json={"session_ids": [one, two, one, "nope"], "done_gate_ids": [two, "nope"]},
        )
        assert batch.status_code == 200
        body = batch.json()
        for sid in (one, two):
            single = client.get(
                "/api/agentic-ide/git/thread-status", params={"session_id": sid, "instant": "1"}
            )
            assert body["threads"][sid] == single.json()
        gate = client.get("/api/agentic-ide/git/thread-done-gate", params={"session_id": two})
        assert body["done_gate"] == {two: gate.json()}
        assert body["done_gate"][two]["panes"]["thread"]["session"] == "vendor-two"
        # An unknown thread fails the way its own route does, and only for itself.
        missing = client.get(
            "/api/agentic-ide/git/thread-status", params={"session_id": "nope", "instant": "1"}
        )
        assert missing.status_code == 404
        assert body["errors"]["threads"] == {
            "nope": {"status": 404, "detail": missing.json()["detail"]}
        }
        assert body["errors"]["done_gate"]["nope"]["status"] == 404
        assert list(body["threads"]) == [one, two]


def test_status_reads_run_under_their_own_limiter_not_the_shared_pool(
    tmp_path: Path, project: Path, monkeypatch
) -> None:
    app, service = _app(tmp_path)
    ids = [_thread(service, project) for _ in range(12)]
    lock = threading.Lock()
    running = 0
    peak = 0
    limiters: list[Any] = []
    real_run_sync = routes.run_sync

    async def recording_run_sync(function, *args, limiter=None):
        limiters.append(limiter)
        return await real_run_sync(function, *args, limiter=limiter)

    def slow_board(key, records, *, wait=0):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return {"panes": {"thread": None}, "refreshing": False, "age": 0.0}

    monkeypatch.setattr(routes, "run_sync", recording_run_sync)
    monkeypatch.setattr(github_status, "board", slow_board)
    with TestClient(app) as client:
        body = client.post(
            "/api/agentic-ide/git/thread-status/batch", json={"session_ids": ids}
        ).json()
    assert set(body["threads"]) == set(ids)
    assert 1 < peak <= routes._STATUS_WORKERS
    assert limiters and all(limiter is not None for limiter in limiters)
    assert {limiter.total_tokens for limiter in limiters} == {routes._STATUS_WORKERS}


async def test_identical_requests_share_one_read_and_its_answer_for_a_few_seconds(
    tmp_path: Path, project: Path, monkeypatch
) -> None:
    reads: list[str] = []

    def slow_board(key, records, *, wait=0):
        reads.append(key)
        time.sleep(0.2)
        return {"panes": {"thread": {"read": len(reads)}}, "refreshing": False, "age": 0.0}

    monkeypatch.setattr(github_status, "board", slow_board)
    app, service = _app(tmp_path)
    sid = _thread(service, project)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        params = {"session_id": sid, "instant": "1"}
        answers = await asyncio.gather(
            *(client.get("/api/agentic-ide/git/thread-status", params=params) for _ in range(5)),
            client.post("/api/agentic-ide/git/thread-status/batch", json={"session_ids": [sid]}),
        )
        assert len(reads) == 1
        assert {answer.json()["panes"]["thread"]["read"] for answer in answers[:5]} == {1}
        assert answers[5].json()["threads"][sid]["panes"]["thread"]["read"] == 1
        # Within the TTL the answer is served again without a read.
        again = await client.get("/api/agentic-ide/git/thread-status", params=params)
        assert again.json()["panes"]["thread"]["read"] == 1 and len(reads) == 1
        # Once it is older than that, the next request reads again.
        app.state.agentic_git_status_cache.ttl = 0
        fresh = await client.get("/api/agentic-ide/git/thread-status", params=params)
        assert fresh.json()["panes"]["thread"]["read"] == 2 and len(reads) == 2


async def test_a_failed_read_is_shared_with_the_requests_waiting_but_never_kept() -> None:
    cache = routes._StatusCache(ttl=60)
    calls = 0

    async def failing() -> int:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        raise RuntimeError("git went away")

    results = await asyncio.gather(
        cache.get("k", failing), cache.get("k", failing), return_exceptions=True
    )
    assert calls == 1 and all(isinstance(result, RuntimeError) for result in results)

    async def working() -> int:
        return 7

    assert await cache.get("k", working) == 7
    assert await cache.get("k", failing) == 7  # kept now
    assert calls == 1


def test_a_batch_with_wait_waits_once_for_the_reads_still_running(
    tmp_path: Path, project: Path, monkeypatch
) -> None:
    waits: list[float] = []

    def board(key, records, *, wait=0):
        if wait:
            waits.append(wait)
            return {"panes": {"thread": {"landed": True}}, "refreshing": False, "age": 0.0}
        return {"panes": {}, "refreshing": True, "age": None, "waiting": ["thread"]}

    monkeypatch.setattr(github_status, "board", board)
    app, service = _app(tmp_path)
    ids = [_thread(service, project) for _ in range(3)]
    with TestClient(app) as client:
        body = client.post(
            "/api/agentic-ide/git/thread-status/batch", json={"session_ids": ids, "wait": 2}
        ).json()
    assert all(body["threads"][sid]["panes"]["thread"] == {"landed": True} for sid in ids)
    # One deadline for all of them, not one wait per thread.
    assert len(waits) == 3 and all(0 < wait <= 2 for wait in waits)


def test_the_batch_rejects_more_threads_than_it_reads_at_once(tmp_path: Path) -> None:
    app, _service = _app(tmp_path)
    with TestClient(app) as client:
        too_many = [f"t{index}" for index in range(routes._MAX_BATCH_IDS + 1)]
        answer = client.post(
            "/api/agentic-ide/git/thread-status/batch", json={"session_ids": too_many}
        )
    assert answer.status_code == 422
