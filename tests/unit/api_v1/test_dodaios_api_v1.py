"""Unit and ASGI integration tests for Dodaios Control API v1."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from dodaios.api_v1.brain_tools import (
    DODAIOS_API_TOOL_NAMES,
    dispatch_dodaios_api_tool,
    get_dodaios_api_tool_specs,
)
from dodaios.api_v1.registry import (
    ActionSpec,
    DodaiosActionRegistry,
    bind_app,
    get_registry,
)
from dodaios.api_v1.routes import router as api_v1_router
from dodaios.core.bus import EventBus
from dodaios.core.events import AnnouncementRequested, NavigateSidebar


class _EchoBody(BaseModel):
    message: str
    count: int = 1


def _build_test_app() -> tuple[FastAPI, EventBus]:
    app = FastAPI(title="Dodaios Test App")
    bus = EventBus()
    app.state.bus = bus

    @app.get("/api/health", summary="Server health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "version": "test"}

    @app.get("/api/config", summary="Config snapshot")
    async def config_get() -> dict[str, Any]:
        return {"ui": {"theme": "dark"}, "brain": {"primary": "openai"}}

    @app.get("/api/diagnostics/modules", summary="Module diagnostics")
    async def diag_modules() -> dict[str, Any]:
        return {"ok": True, "modules": {"web": "ready"}}

    @app.get("/api/diagnostics/event-loop-lag", summary="Event loop lag")
    async def diag_lag() -> dict[str, Any]:
        return {"lag_ms": 0.1}

    @app.get("/api/items/{item_id}", summary="Read one item")
    async def get_item(item_id: str, verbose: bool = False) -> dict[str, Any]:
        return {"item_id": item_id, "verbose": verbose}

    @app.post("/api/echo", summary="Echo payload")
    async def echo(body: _EchoBody) -> dict[str, Any]:
        return {"echoed": body.message, "count": body.count}

    @app.get("/api/fail", summary="Simulated error")
    async def fail_route() -> dict[str, Any]:
        from fastapi import HTTPException

        raise HTTPException(status_code=418, detail="teapot")

    app.include_router(api_v1_router)
    bind_app(app)
    return app, bus


@pytest.fixture()
def test_app() -> tuple[FastAPI, EventBus]:
    app, bus = _build_test_app()
    yield app, bus
    bind_app(None)


async def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 0)),
        base_url="http://127.0.0.1",
    )


@pytest.mark.asyncio
async def test_health_and_catalog_endpoints(test_app: tuple[FastAPI, EventBus]) -> None:
    app, _ = test_app
    async with await _client(app) as client:
        resp = await client.get("/api/v1/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["api_version"] == "v1"
        assert data["action_count"] >= 35
        assert data["route_count"] >= 10
        assert data["app_bound"] is True

        cat = await client.get("/api/v1/catalog")
        assert cat.status_code == 200
        cat_data = cat.json()
        assert cat_data["ok"] is True
        assert "system" in cat_data["domains"]
        assert "agentic_ide" in cat_data["domains"]
        assert "http" in cat_data["domains"]
        assert "routes" not in cat_data

        filtered = await client.get(
            "/api/v1/catalog", params={"domain": "system", "include_routes": "true"}
        )
        assert filtered.status_code == 200
        f_data = filtered.json()
        assert all(a["domain"] == "system" for a in f_data["actions"])
        assert f_data["action_count"] == 5
        assert "routes" in f_data

        searched = await client.get("/api/v1/catalog", params={"q": "git_status"})
        assert searched.status_code == 200
        s_data = searched.json()
        assert [a["name"] for a in s_data["actions"]] == ["workspaces.git_status"]


@pytest.mark.asyncio
async def test_docs_markdown_and_action_detail(test_app: tuple[FastAPI, EventBus]) -> None:
    app, _ = test_app
    async with await _client(app) as client:
        docs_resp = await client.get("/api/v1/docs.md")
        assert docs_resp.status_code == 200
        assert "text/markdown" in docs_resp.headers["content-type"]
        body = docs_resp.text
        assert "# Dodaios Control API v1" in body
        assert "POST /api/v1/invoke" in body
        assert "POST /api/v1/batch" in body
        assert "`http.call`" in body
        assert "`system.health`" in body

        detail = await client.get("/api/v1/actions/system.config_patch")
        assert detail.status_code == 200
        detail_data = detail.json()
        assert detail_data["ok"] is True
        assert detail_data["action"]["name"] == "system.config_patch"
        assert detail_data["action"]["readonly"] is False
        assert "table" in detail_data["action"]["params_schema"]["required"]

        missing = await client.get("/api/v1/actions/does.not.exist")
        assert missing.status_code == 404


@pytest.mark.asyncio
async def test_invoke_curated_and_http_call(
    test_app: tuple[FastAPI, EventBus], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, bus = test_app
    captured_nav: list[NavigateSidebar] = []
    captured_toast: list[AnnouncementRequested] = []
    bus.subscribe(NavigateSidebar, lambda evt: captured_nav.append(evt))
    bus.subscribe(AnnouncementRequested, lambda evt: captured_toast.append(evt))

    async with await _client(app) as client:
        # system.health
        r = await client.post("/api/v1/invoke", json={"action": "system.health", "params": {}})
        assert r.status_code == 200
        env = r.json()
        assert env["ok"] is True
        assert env["data"]["server_health"]["status"] == "ok"
        assert isinstance(env["duration_ms"], float)

        # system.config_get with section filter
        r = await client.post(
            "/api/v1/invoke", json={"action": "system.config_get", "params": {"section": "ui"}}
        )
        assert r.json()["ok"] is True
        assert r.json()["data"] == {"ui": {"theme": "dark"}}

        # system.config_patch via config_writer against the active config path
        # (arbitrary caller-supplied `path` overrides must be refused).
        cfg_file = tmp_path / "jarvis.toml"
        cfg_file.write_text('[ui]\ntheme = "light"\n', encoding="utf-8")
        monkeypatch.setenv("JARVIS_CONFIG", str(cfg_file))
        rejected = await client.post(
            "/api/v1/invoke",
            json={
                "action": "system.config_patch",
                "params": {
                    "table": "ui",
                    "key": "theme",
                    "value": "midnight",
                    "path": str(cfg_file),
                },
            },
        )
        assert rejected.json()["ok"] is False
        assert rejected.json()["error"]["code"] == "forbidden_param"

        async def patch_theme(value: str) -> dict:
            answer = await client.post(
                "/api/v1/invoke",
                json={
                    "action": "system.config_patch",
                    "params": {"table": "ui", "key": "theme", "value": value},
                },
            )
            return answer.json()

        # A value the schema refuses used to be written and broke the next start.
        assert (await patch_theme("midnight"))["ok"] is False
        assert 'theme = "light"' in cfg_file.read_text(encoding="utf-8")
        patched = await patch_theme("dark")
        assert patched["ok"] is True and patched["data"]["patched"] is True
        assert 'theme = "dark"' in cfg_file.read_text(encoding="utf-8")

        # ui.navigate & ui.toast publish onto EventBus
        r = await client.post(
            "/api/v1/invoke",
            json={
                "action": "ui.navigate",
                "params": {"section": "agentic-ide", "target": "pane-1"},
            },
        )
        assert r.json()["ok"] is True
        assert len(captured_nav) == 1
        assert captured_nav[0].section == "agentic-ide"

        r = await client.post(
            "/api/v1/invoke",
            json={"action": "ui.toast", "params": {"text": "Ready!", "kind": "info"}},
        )
        assert r.json()["ok"] is True
        assert len(captured_toast) == 1
        assert captured_toast[0].text == "Ready!"

        # http.call GET with path_params & query
        r = await client.post(
            "/api/v1/invoke",
            json={
                "action": "http.call",
                "params": {
                    "method": "GET",
                    "path": "/api/items/{item_id}",
                    "path_params": {"item_id": "abc-42"},
                    "query": {"verbose": "true"},
                },
            },
        )
        env = r.json()
        assert env["ok"] is True
        assert env["data"]["status_code"] == 200
        assert env["data"]["body"] == {"item_id": "abc-42", "verbose": True}

        # http.call POST with JSON body
        r = await client.post(
            "/api/v1/invoke",
            json={
                "action": "http.call",
                "params": {
                    "method": "POST",
                    "path": "/api/echo",
                    "body": {"message": "hello", "count": 3},
                },
            },
        )
        env = r.json()
        assert env["ok"] is True
        assert env["data"]["body"] == {"echoed": "hello", "count": 3}


@pytest.mark.asyncio
async def test_batch_parallel_and_sequential() -> None:
    reg = DodaiosActionRegistry()
    order: list[str] = []

    async def _slow_action(params: dict[str, Any], app: FastAPI | None) -> dict[str, Any]:
        label = str(params["label"])
        delay = float(params.get("delay", 0.04))
        order.append(f"start:{label}")
        await asyncio.sleep(delay)
        order.append(f"end:{label}")
        return {"label": label}

    reg.register(
        ActionSpec(
            name="test.slow",
            domain="test",
            summary="Slow test action",
            description="Sleeps briefly to prove parallel execution.",
            params_schema={"type": "object", "properties": {}, "required": []},
            example={},
            handler=_slow_action,
            readonly=True,
        )
    )

    # Parallel batch: 3 calls of 50ms each should complete well under 130ms
    t0 = time.perf_counter()
    res_par = await reg.invoke_batch(
        [
            {"action": "test.slow", "params": {"label": "a", "delay": 0.05}},
            {"action": "test.slow", "params": {"label": "b", "delay": 0.05}},
            {"action": "test.slow", "params": {"label": "c", "delay": 0.05}},
        ],
        parallel=True,
    )
    elapsed_par = time.perf_counter() - t0
    assert res_par["ok"] is True
    assert res_par["count"] == 3
    assert res_par["succeeded"] == 3
    assert res_par["failed"] == 0
    assert elapsed_par < 0.14

    # Sequential batch with stop_on_error=True
    order.clear()
    res_seq = await reg.invoke_batch(
        [
            {"action": "test.slow", "params": {"label": "first", "delay": 0.01}},
            {"action": "does.not.exist", "params": {}},
            {"action": "test.slow", "params": {"label": "never", "delay": 0.01}},
        ],
        parallel=False,
        stop_on_error=True,
    )
    assert res_seq["ok"] is False
    assert res_seq["count"] == 2
    assert res_seq["succeeded"] == 1
    assert res_seq["failed"] == 1
    assert "start:never" not in order


@pytest.mark.asyncio
async def test_batch_route_and_error_handling(test_app: tuple[FastAPI, EventBus]) -> None:
    app, _ = test_app
    async with await _client(app) as client:
        # Unknown action
        r = await client.post("/api/v1/invoke", json={"action": "nope.action", "params": {}})
        assert r.status_code == 200
        env = r.json()
        assert env["ok"] is False
        assert env["error"]["code"] == "unknown_action"

        # Missing required param
        r = await client.post("/api/v1/invoke", json={"action": "ui.navigate", "params": {}})
        env = r.json()
        assert env["ok"] is False
        assert env["error"]["code"] == "missing_param"

        # Invalid HTTP method in http.call
        r = await client.post(
            "/api/v1/invoke",
            json={"action": "http.call", "params": {"method": "BREW", "path": "/api/health"}},
        )
        env = r.json()
        assert env["ok"] is False
        assert env["error"]["code"] == "invalid_method"

        # Target route returns HTTP 418
        r = await client.post(
            "/api/v1/invoke",
            json={"action": "http.call", "params": {"method": "GET", "path": "/api/fail"}},
        )
        env = r.json()
        assert env["ok"] is False
        assert env["error"]["code"] == "http_error"
        assert env["error"]["status_code"] == 418

        # HTTP /api/v1/batch with mixed success & failure
        r = await client.post(
            "/api/v1/batch",
            json={
                "parallel": True,
                "calls": [
                    {"action": "system.health", "params": {}},
                    {"action": "system.routes", "params": {"domain": "dodaios-api-v1"}},
                    {"action": "nope.missing", "params": {}},
                ],
            },
        )
        assert r.status_code == 200
        batch = r.json()
        assert batch["ok"] is False
        assert batch["count"] == 3
        assert batch["succeeded"] == 2
        assert batch["failed"] == 1


@pytest.mark.asyncio
async def test_brain_tools_direct_in_process_dispatch(test_app: tuple[FastAPI, EventBus]) -> None:
    app, _ = test_app
    specs = get_dodaios_api_tool_specs()
    assert tuple(s["name"] for s in specs) == DODAIOS_API_TOOL_NAMES

    # Single call
    single = await dispatch_dodaios_api_tool(
        "dodaios_api",
        {"action": "system.health", "params": {}},
        app=app,
    )
    assert single["ok"] is True
    assert single["data"]["server_health"]["status"] == "ok"

    # Batch call
    batch = await dispatch_dodaios_api_tool(
        "dodaios_api_batch",
        {
            "parallel": True,
            "calls": [
                {"action": "system.health", "params": {}},
                {"action": "http.call", "params": {"method": "GET", "path": "/api/config"}},
            ],
        },
        app=app,
    )
    assert batch["ok"] is True
    assert batch["succeeded"] == 2
    assert batch["results"][1]["data"]["body"]["brain"]["primary"] == "openai"

    # Catalog call (list + single action detail + routes)
    cat = await dispatch_dodaios_api_tool(
        "dodaios_api_catalog",
        {"domain": "ui", "include_routes": True},
        app=app,
    )
    assert cat["ok"] is True
    assert cat["action_count"] == 3
    assert "routes" in cat

    detail = await dispatch_dodaios_api_tool(
        "dodaios_api_catalog",
        {"action_name": "http.call"},
        app=app,
    )
    assert detail["ok"] is True
    assert detail["action"]["name"] == "http.call"

    # Unknown tool name
    unknown = await dispatch_dodaios_api_tool("not_a_tool", {}, app=app)
    assert unknown["ok"] is False
    assert unknown["error"]["code"] == "unknown_tool"


def test_route_index_caching(test_app: tuple[FastAPI, EventBus]) -> None:
    app, _ = test_app
    reg = get_registry()
    first = reg.index_fastapi_routes(app, force_refresh=True)
    assert len(first) >= 10
    t0 = time.perf_counter()
    second = reg.index_fastapi_routes(app)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert second is first
    assert elapsed_ms < 5.0
