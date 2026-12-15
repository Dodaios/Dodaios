"""A lazily mounted route group must not cost the serving loop its first request.

FastAPI builds a router's route table, with a compiled schema per response
model, at the first request that walks the router. For a group mounted at the
first click on its view that was 20 to 100 ms on the one loop that answers
every request, and the import before it was paid again after every start.
"""

from __future__ import annotations

import asyncio
import sys
import threading
import types
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import APIRouter, FastAPI
from pydantic import BaseModel

from dodaios.ui.web.server_parts import lazy_routes, route_usage
from dodaios.ui.web.server_parts.lazy_routes import (
    LazyRouteManager,
    LazyRouterGroup,
    _GroupSpec,
)


class _Answer(BaseModel):
    name: str
    count: int


def _feature_module(monkeypatch: pytest.MonkeyPatch, name: str, prefix: str) -> str:
    router = APIRouter(prefix=prefix)

    @router.get("/items", response_model=_Answer)
    def items() -> _Answer:
        return _Answer(name=name, count=3)

    module = types.ModuleType(f"lazy_route_test_{name}")
    module.router = router  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return module.__name__


def _app_with_groups(
    monkeypatch: pytest.MonkeyPatch,
    names: list[tuple[str, int]],
    *,
    usage_dir: Path | None = None,
) -> tuple[FastAPI, LazyRouteManager]:
    app = FastAPI()
    manager = LazyRouteManager(server=None, app=app, usage_dir=usage_dir)
    for name, priority in names:
        module = _feature_module(monkeypatch, name, f"/api/{name}")
        spec = _GroupSpec(name, (f"/api/{name}",), ((module, "router"),), priority=priority)
        group = LazyRouterGroup(spec, server=None, app=app, manager=manager)
        manager.groups.append(group)
        app.router.routes.append(group)
    return app, manager


async def _get(app: FastAPI, path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://app") as client:
        return await client.get(path)


async def test_route_tables_are_built_on_a_worker_before_the_routes_are_published(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, manager = _app_with_groups(monkeypatch, [("files", 10)])
    group = manager.groups[0]
    loop_thread = threading.get_ident()
    seen: dict[str, Any] = {}
    real_build = lazy_routes._build_route_tables

    def recording_build(entries: Any) -> None:
        seen["thread"] = threading.get_ident()
        seen["published"] = group.materialized
        seen["still_shim"] = group in app.router.routes
        real_build(entries)

    monkeypatch.setattr(lazy_routes, "_build_route_tables", recording_build)

    response = await _get(app, "/api/files/items")

    assert response.status_code == 200
    assert response.json() == {"name": "files", "count": 3}
    assert seen["thread"] != loop_thread, "the route table was built on the serving loop"
    assert seen["published"] is False
    assert seen["still_shim"] is True
    assert group.materialized
    assert group not in app.router.routes


async def test_building_the_table_leaves_nothing_for_the_first_request() -> None:
    router = APIRouter(prefix="/api/things")

    @router.get("/one", response_model=_Answer)
    def one() -> _Answer:
        return _Answer(name="one", count=1)

    app = FastAPI()
    app.include_router(router)
    entry = app.router.routes[-1]
    built: list[str] = []
    if not hasattr(entry, "effective_candidates") or not hasattr(
        entry, "_effective_candidates_version"
    ):
        pytest.fail(
            "FastAPI no longer builds an included router's table this way. Measure again "
            "where the first request to a router spends its time, and adapt "
            "lazy_routes._build_route_tables."
        )
    real_candidates = type(entry).effective_candidates

    def counting(self: Any) -> Any:
        version = self.original_router._get_routes_version()
        if version != self._effective_candidates_version:
            built.append("table")
        return real_candidates(self)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(type(entry), "effective_candidates", counting)
        lazy_routes._build_route_tables([entry])
        assert built == ["table"]
        response = await _get(app, "/api/things/one")

    assert response.status_code == 200
    assert built == ["table"], "the first request built the route table again"


async def test_concurrent_first_requests_include_the_group_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, manager = _app_with_groups(monkeypatch, [("threads", 10)])
    group = manager.groups[0]
    includes: list[str] = []
    real_include = app.include_router

    def counting_include(router: Any, *args: Any, **kwargs: Any) -> None:
        includes.append(router.prefix)
        real_include(router, *args, **kwargs)

    monkeypatch.setattr(app, "include_router", counting_include)

    responses = await asyncio.gather(
        *(_get(app, "/api/threads/items") for _ in range(5)), group.ensure_materialized()
    )

    assert [r.status_code for r in responses[:5]] == [200] * 5
    assert includes == ["/api/threads"]
    published = responses[5]
    assert group.materialize_sync() is published
    assert includes == ["/api/threads"]


async def test_an_unknown_path_in_a_group_is_still_a_json_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _manager = _app_with_groups(monkeypatch, [("files", 10)])

    response = await _get(app, "/api/files/missing")

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


async def test_a_requested_group_is_noted_and_warmed_at_the_next_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def no_wait(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    names = [("first-screen", 1), ("files", 10), ("never-opened", 10)]

    app, manager = _app_with_groups(monkeypatch, names, usage_dir=tmp_path)
    assert (await _get(app, "/api/files/items")).status_code == 200
    assert manager._usage_save is not None, "the request did not schedule the usage write"
    manager._usage_save.cancel()
    manager._save_usage()
    for _ in range(200):
        if (tmp_path / route_usage.FILE_NAME).exists():
            break
        await asyncio.to_thread(threading.Event().wait, 0.01)
    assert route_usage.load(tmp_path) == ["files"]

    # The next start: nothing was requested yet.
    app, manager = _app_with_groups(monkeypatch, names, usage_dir=tmp_path)
    await manager.prewarm_background()

    warmed = {group.spec.name for group in manager.groups if group.materialized}
    assert warmed == {"first-screen", "files"}

    # A warmed group is not asked for through its shim, and must stay noted.
    manager.note_used("never-opened")
    assert manager._usage_save is not None
    manager._usage_save.cancel()
    manager._save_usage()
    for _ in range(200):
        if "never-opened" in route_usage.load(tmp_path):
            break
        await asyncio.to_thread(threading.Event().wait, 0.01)
    assert route_usage.load(tmp_path) == ["files", "never-opened"]


async def test_without_a_state_folder_nothing_is_noted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, manager = _app_with_groups(monkeypatch, [("files", 10)])

    assert (await _get(app, "/api/files/items")).status_code == 200

    assert manager._usage_save is None
    assert await manager._used_in_earlier_runs() == []


def test_the_usage_list_survives_a_damaged_file_and_drops_repeats(tmp_path: Path) -> None:
    assert route_usage.load(tmp_path) == []

    (tmp_path / route_usage.FILE_NAME).write_text("{not json", encoding="utf-8")
    assert route_usage.load(tmp_path) == []

    (tmp_path / route_usage.FILE_NAME).write_text('{"files": 1}', encoding="utf-8")
    assert route_usage.load(tmp_path) == []

    route_usage.save(tmp_path / "state", ["files", "threads", "files", "chats"])
    assert route_usage.load(tmp_path / "state") == ["files", "threads", "chats"]
    assert [p.name for p in (tmp_path / "state").iterdir()] == [route_usage.FILE_NAME]


def test_a_folder_that_cannot_be_written_costs_nothing_but_the_speed_up(tmp_path: Path) -> None:
    blocker = tmp_path / "state"
    blocker.write_text("a file where the folder should be", encoding="utf-8")

    route_usage.save(blocker, ["files"])

    assert route_usage.load(blocker) == []
