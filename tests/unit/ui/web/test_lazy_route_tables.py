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


async def _written(manager: LazyRouteManager) -> None:
    """Run the pending usage write now instead of after its two seconds."""
    assert manager._usage_save is not None, "the request did not schedule the usage write"
    manager._usage_save.cancel()
    manager._save_usage()
    await asyncio.gather(*manager._usage_writes)


async def test_what_the_first_screen_asked_for_is_imported_at_once_at_the_next_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    names = [("chat", 0), ("threads", 10), ("files", 10), ("never-opened", 10)]

    # Run 1: the window asks for two groups while it loads, and for one much later.
    app, manager = _app_with_groups(monkeypatch, names, usage_dir=tmp_path)
    assert (await _get(app, "/api/threads/items")).status_code == 200
    assert (await _get(app, "/api/chat/items")).status_code == 200
    manager._created -= lazy_routes._FIRST_SCREEN_WINDOW_S + 1
    assert (await _get(app, "/api/files/items")).status_code == 200
    await _written(manager)
    assert route_usage.load(tmp_path) == route_usage.Usage(
        first_screen=("threads", "chat"), later=("files",)
    )

    # Run 2: nothing was requested yet.
    app, manager = _app_with_groups(monkeypatch, names, usage_dir=tmp_path)
    order: list[str] = []
    real = LazyRouterGroup.ensure_materialized

    async def recording(self: LazyRouterGroup) -> Any:
        order.append(self.spec.name)
        return await real(self)

    monkeypatch.setattr(LazyRouterGroup, "ensure_materialized", recording)

    await manager.prewarm_first_screen()

    # One after the other, the first-screen chat first; nothing else yet.
    assert order == ["chat", "threads"]
    assert {g.spec.name for g in manager.groups if g.materialized} == {"chat", "threads"}

    async def no_wait(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    await manager.prewarm_background()

    assert {g.spec.name for g in manager.groups if g.materialized} == {"chat", "threads", "files"}


async def test_a_warmed_group_stays_noted_although_nothing_asks_its_shim_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    names = [("threads", 10), ("files", 10), ("board", 10)]
    route_usage.save(tmp_path, route_usage.Usage(first_screen=("threads",), later=("files",)))

    app, manager = _app_with_groups(monkeypatch, names, usage_dir=tmp_path)
    await manager.prewarm_first_screen()
    # A click on a view nobody opened before, long after the start.
    manager._created -= lazy_routes._FIRST_SCREEN_WINDOW_S + 1
    assert (await _get(app, "/api/board/items")).status_code == 200
    await _written(manager)

    assert route_usage.load(tmp_path) == route_usage.Usage(
        first_screen=("threads",), later=("files", "board")
    )


async def test_a_group_that_no_longer_exists_is_dropped_from_the_list(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    route_usage.save(
        tmp_path, route_usage.Usage(first_screen=("retired", "threads"), later=("gone",))
    )
    app, manager = _app_with_groups(
        monkeypatch, [("threads", 10), ("files", 10)], usage_dir=tmp_path
    )

    await manager.prewarm_first_screen()
    assert (await _get(app, "/api/files/items")).status_code == 200
    await _written(manager)

    assert route_usage.load(tmp_path) == route_usage.Usage(
        first_screen=("threads", "files"), later=()
    )


async def test_a_failing_import_does_not_stop_the_other_groups(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    route_usage.save(tmp_path, route_usage.Usage(first_screen=("broken", "threads")))
    app, manager = _app_with_groups(
        monkeypatch, [("broken", 1), ("threads", 10)], usage_dir=tmp_path
    )
    broken = manager.groups[0]

    def explode() -> list[Any]:
        raise ImportError("feature module is missing a dependency")

    monkeypatch.setattr(broken, "_import_once", explode)

    await manager.prewarm_first_screen()

    assert not broken.materialized
    assert manager.groups[1].materialized


async def test_without_a_state_folder_nothing_is_noted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, manager = _app_with_groups(monkeypatch, [("files", 10)])

    assert (await _get(app, "/api/files/items")).status_code == 200

    assert manager._usage_save is None
    await manager.prewarm_first_screen()
    assert await manager._noted() == route_usage.Usage()


def test_the_usage_list_survives_a_damaged_file_and_drops_repeats(tmp_path: Path) -> None:
    assert route_usage.load(tmp_path) == route_usage.Usage()

    (tmp_path / route_usage.FILE_NAME).write_text("{not json", encoding="utf-8")
    assert route_usage.load(tmp_path) == route_usage.Usage()

    (tmp_path / route_usage.FILE_NAME).write_text('["files"]', encoding="utf-8")
    assert route_usage.load(tmp_path) == route_usage.Usage()

    (tmp_path / route_usage.FILE_NAME).write_text(
        '{"first_screen": ["chat", 7, "chat", "threads"], "later": ["threads", "files", null]}',
        encoding="utf-8",
    )
    assert route_usage.load(tmp_path) == route_usage.Usage(
        first_screen=("chat", "threads"), later=("files",)
    )

    state = tmp_path / "state"
    route_usage.save(state, route_usage.Usage(first_screen=("chat",), later=("files",)))
    assert route_usage.load(state) == route_usage.Usage(first_screen=("chat",), later=("files",))
    assert [p.name for p in state.iterdir()] == [route_usage.FILE_NAME]


def test_a_folder_that_cannot_be_written_costs_nothing_but_the_speed_up(tmp_path: Path) -> None:
    blocker = tmp_path / "state"
    blocker.write_text("a file where the folder should be", encoding="utf-8")

    route_usage.save(blocker, route_usage.Usage(first_screen=("files",)))

    assert route_usage.load(blocker) == route_usage.Usage()


def test_the_eagerly_mounted_routers_have_their_tables_before_the_app_is_published(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    eager = APIRouter(prefix="/api/eager")

    @eager.get("/one", response_model=_Answer)
    def one() -> _Answer:
        return _Answer(name="eager", count=1)

    module = types.ModuleType("lazy_route_test_eager")
    module.router = eager  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(lazy_routes, "_FIRST_PAINT_MODULES", ((module.__name__, "router"),))
    monkeypatch.setattr(lazy_routes, "_LAZY_GROUP_SPECS", ())
    monkeypatch.setattr(lazy_routes, "_usage_dir", lambda: tmp_path)
    built: list[int] = []
    real_build = lazy_routes._build_route_tables

    def recording_build(entries: Any) -> None:
        built.append(len(list(entries)))
        real_build(entries)

    monkeypatch.setattr(lazy_routes, "_build_route_tables", recording_build)
    app = FastAPI()
    server = SimpleNamespace(
        cfg=SimpleNamespace(memory=SimpleNamespace(data_dir=str(tmp_path))),
        _build_society_runtime=lambda *_a, **_k: None,
        _build_agent_chat_service=lambda *_a, **_k: None,
        _mission_tool_approvals=None,
        _register_static_or_spa=lambda _app: None,
    )

    lazy_routes.install_lazy_feature_routes(server, app)

    assert built and built[0] >= 1
    included = [r for r in app.router.routes if getattr(r, "original_router", None) is eager]
    assert len(included) == 1
    entry = included[0]
    assert entry._effective_candidates_version == eager._get_routes_version(), (
        "the eager router's table is left for the first request to build"
    )


async def test_each_group_imported_ahead_waits_for_the_requests_in_flight(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    route_usage.save(tmp_path, route_usage.Usage(first_screen=("chat", "threads", "files")))
    app, manager = _app_with_groups(
        monkeypatch, [("chat", 0), ("threads", 10), ("files", 10)], usage_dir=tmp_path
    )
    order: list[str] = []

    async def requests_first() -> None:
        order.append("waited")
        if len(order) == 1:
            # A request asked for this group while the pre-warm waited its turn.
            assert (await _get(app, "/api/chat/items")).status_code == 200

    real = LazyRouterGroup._import_once

    def importing(self: LazyRouterGroup) -> Any:
        order.append(self.spec.name)
        return real(self)

    monkeypatch.setattr(LazyRouterGroup, "_import_once", importing)
    manager.requests_first = requests_first

    await manager.prewarm_first_screen()

    # The request imported "chat" itself; the pre-warm did not import it a second time.
    assert order == ["waited", "chat", "waited", "threads", "waited", "files"]
    assert all(group.materialized for group in manager.groups)


class _DeadlockError(RuntimeError):
    """Stands in for importlib's private error of the same name."""


def test_route_groups_are_imported_one_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    import time as _time

    _app, manager = _app_with_groups(monkeypatch, [("nodes", 10), ("outputs", 10), ("society", 10)])
    importing = 0
    most_at_once = 0
    counter = threading.Lock()
    real = LazyRouterGroup._import_modules

    def slow_import(self: LazyRouterGroup) -> Any:
        nonlocal importing, most_at_once
        with counter:
            importing += 1
            most_at_once = max(most_at_once, importing)
        _time.sleep(0.05)
        try:
            return real(self)
        finally:
            with counter:
                importing -= 1

    monkeypatch.setattr(LazyRouterGroup, "_import_modules", slow_import)
    threads = [threading.Thread(target=group._import_once) for group in manager.groups]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert most_at_once == 1, "two route groups were imported at the same time"
    assert all(group._imported is not None for group in manager.groups)


def test_an_import_ended_by_a_lock_cycle_is_run_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lazy_routes.time, "sleep", lambda _seconds: None)
    _app, manager = _app_with_groups(monkeypatch, [("nodes", 10)])
    group = manager.groups[0]
    real = LazyRouterGroup._import_modules
    attempts: list[str] = []

    def cycle_once(self: LazyRouterGroup) -> Any:
        attempts.append("import")
        if len(attempts) == 1:
            raise _DeadlockError("deadlock detected by _ModuleLock('dodaios.nodes.model')")
        return real(self)

    monkeypatch.setattr(LazyRouterGroup, "_import_modules", cycle_once)

    loaded = group._import_once()

    assert attempts == ["import", "import"]
    assert len(loaded) == 1
    assert not manager.import_lock.locked()


def test_a_lock_cycle_that_does_not_end_and_any_other_failure_are_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lazy_routes.time, "sleep", lambda _seconds: None)
    _app, manager = _app_with_groups(monkeypatch, [("nodes", 10), ("files", 10)])
    attempts: list[str] = []

    def always_cycle(self: LazyRouterGroup) -> Any:
        attempts.append(self.spec.name)
        if self.spec.name == "nodes":
            raise _DeadlockError("deadlock detected")
        raise RuntimeError("the module itself is broken")

    monkeypatch.setattr(LazyRouterGroup, "_import_modules", always_cycle)

    with pytest.raises(_DeadlockError):
        manager.groups[0]._import_once()
    with pytest.raises(RuntimeError, match="itself is broken"):
        manager.groups[1]._import_once()

    assert attempts == ["nodes", "nodes", "nodes", "files"]
    assert not manager.import_lock.locked()


def test_a_hook_that_failed_runs_again_with_the_next_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _app, manager = _app_with_groups(monkeypatch, [("nodes", 10)])
    calls: list[str] = []

    def hook(name: str, server: Any, app: Any) -> None:
        calls.append(name)
        if len(calls) == 1:
            raise _DeadlockError("deadlock detected")

    monkeypatch.setattr(lazy_routes, "_run_group_hook", hook)

    with pytest.raises(_DeadlockError):
        manager.run_hook("nodes", None, None)
    manager.run_hook("nodes", None, None)
    manager.run_hook("nodes", None, None)

    assert calls == ["nodes", "nodes"]
