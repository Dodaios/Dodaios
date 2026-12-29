"""API v1 keeps the rules of the routes it stands in front of."""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.api_v1.registry import get_registry
from dodaios.api_v1.routes import router
from dodaios.core import config as core_config
from dodaios.core.self_mod import SelfModAudit
from dodaios.ui.web import agentic_ide_resources_routes as resources
from dodaios.ui.web import surface_security
from dodaios.ui.web.control_routes import router as control_router

_KEY = {"Authorization": "Bearer made-up"}


@pytest.fixture
def config_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    file = tmp_path / "jarvis.toml"
    file.write_text(
        '[security]\nadmin_password_hash = "CANARY-HASH"\n'
        '[tts]\nprovider = "gemini-flash-tts"\nspeed = 1.0\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("JARVIS_CONFIG", str(file))
    return file


@pytest.fixture
def v1(config_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    app = FastAPI()
    app.state.config = core_config.load_config()
    app.state.self_mod_audit = SelfModAudit(tmp_path / "self_mod.log")
    app.include_router(router)
    app.include_router(control_router)
    monkeypatch.setattr("dodaios.core.control_key.verify_control_key", lambda key: key == "made-up")
    client = TestClient(app)

    def invoke(action: str, **params: Any) -> dict[str, Any]:
        return client.post("/api/v1/invoke", json={"action": action, "params": params}).json()

    return invoke


def _tts(config_file: Path) -> dict[str, Any]:
    return tomllib.loads(config_file.read_text(encoding="utf-8"))["tts"]


def test_an_ask_tier_setting_waits_for_its_confirmation(v1, config_file, tmp_path) -> None:
    asked = v1("system.config_patch", table="tts", key="provider", value="elevenlabs")
    assert asked["data"]["needs_confirmation"] is True and asked["data"]["patched"] is False
    assert _tts(config_file)["provider"] == "gemini-flash-tts"
    v1(
        "http.call", method="POST", path="/api/control/config/confirm",
        body={"pending_id": asked["data"]["pending_id"]}, headers=_KEY,
    )
    assert _tts(config_file)["provider"] == "elevenlabs"
    assert "tts.provider" in (tmp_path / "self_mod.log").read_text(encoding="utf-8")


def test_a_value_the_schema_rejects_is_never_written(v1, config_file) -> None:
    assert v1("system.config_patch", table="tts", key="speed", value="fast")["ok"] is False
    assert _tts(config_file)["speed"] == 1.0


@pytest.mark.parametrize("params", [{}, {"section": "security"}, {"section": " security. "}])
def test_the_security_section_is_never_returned(v1, params) -> None:
    assert "CANARY-HASH" not in str(v1("system.config_get", **params))


def test_the_old_name_of_a_protected_section_is_protected(v1, config_file) -> None:
    refused = v1("system.config_patch", table="sub_agents", key="github_auto_push", value=True)
    assert refused["error"]["code"] == "forbidden_config_path"
    assert "sub_agents" not in config_file.read_text(encoding="utf-8")


@pytest.mark.parametrize("target", ["invoke", "batch"])
@pytest.mark.parametrize("spelling", ["/api/v1/%{code:02x}{rest}", "/api%2fv1%2f{name}",
                                      "//x/api/v1/{name}"])
async def test_no_spelling_calls_the_recursive_routes(target: str, spelling: str) -> None:
    app = FastAPI()
    app.include_router(router)
    inner = {"action": "system.routes", "params": {}}
    result = await get_registry().invoke(
        "http.call",
        {
            "method": "POST",
            "path": spelling.format(name=target, code=ord(target[0]), rest=target[1:]),
            "body": inner if target == "invoke" else {"calls": [inner]},
        },
        app=app,
    )
    assert result["ok"] is False
    assert result["error"]["code"] in {"forbidden_target", "invalid_path"}


@pytest.fixture
def ended(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    calls: list[str] = []

    class _Sampler:
        def end_tools(self, ids: list[str]) -> int:
            calls.extend(ids)
            return len(ids)

    monkeypatch.setattr(resources, "get_sampler", _Sampler)
    surface_security.set_browser_login_required(True)
    yield calls
    surface_security.reset_browser_login_required()


@pytest.mark.parametrize(
    ("peer", "base", "status"),
    [("198.51.100.7", "https://203.0.113.5", 403), ("127.0.0.1", "http://127.0.0.1", 200)],
    ids=["remote", "this-computer"],
)
async def test_a_dispatched_call_is_judged_by_its_real_caller(ended, peer, base, status) -> None:
    app = FastAPI()
    app.include_router(router)
    app.include_router(resources.router)
    app.add_middleware(
        surface_security.SurfaceSecurity, control_key_validator=lambda key: key == "made-up"
    )
    path = "/api/agentic-ide/resources/end"
    transport = httpx.ASGITransport(app=app, client=(peer, 40000))
    async with httpx.AsyncClient(transport=transport, base_url=base, headers=_KEY) as client:
        direct = await client.post(path, json={"ids": ["a"]})
        call = {"method": "POST", "path": path, "body": {"ids": ["b"]}, "headers": _KEY}
        through = await client.post(
            "/api/v1/invoke", json={"action": "http.call", "params": call}
        )
        # Another route stays reachable for a remote key holder.
        health = {"method": "GET", "path": "/api/v1/health", "headers": _KEY}
        other = await client.post("/api/v1/invoke", json={"action": "http.call", "params": health})
    assert direct.status_code == status
    assert ended == (["a", "b"] if status == 200 else [])
    assert through.json()["ok"] is (status == 200)
    assert other.json()["ok"] is True
