"""Contract tests for the built-in Sentinel Ring look pack."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.core import config as config_module
from dodaios.core.config import UIConfig
from dodaios.looks.loader import builtin_root, list_looks, read_manifest
from dodaios.ui.web.looks_routes import frame_router, router

_PACK = builtin_root() / "sentinel-ring"


def test_sentinel_ring_manifest_and_listing() -> None:
    manifest = read_manifest(_PACK, builtin=True)
    assert manifest.id == "sentinel-ring"
    assert manifest.name == "Sentinel Ring"
    assert manifest.entry == "index.html"
    assert manifest.preview == "preview.svg"
    assert any(look.id == "sentinel-ring" for look in list_looks())


def test_sentinel_ring_params_js_is_strict_json() -> None:
    raw = (_PACK / "params.js").read_text(encoding="utf-8")
    match = re.search(r"window\.SENTINEL_RING\s*=\s*(\{.*\});", raw, flags=re.S)
    assert match is not None
    params = json.loads(match.group(1))
    assert params["size"]["idle"] < params["size"]["speakQuiet"] < params["size"]["speakLoud"]
    assert params["attackSeconds"] < params["releaseSeconds"]
    assert set(params["states"]) >= {
        "idle",
        "connecting",
        "listening",
        "thinking",
        "speaking",
        "paused",
        "error",
    }


def test_sentinel_ring_loads_nothing_from_the_network() -> None:
    for name in ("index.html", "params.js", "pose.js"):
        text = (_PACK / name).read_text(encoding="utf-8")
        assert "http://" not in text
        assert "https://" not in text
        assert "//cdn." not in text
    assert "look:ready" in (_PACK / "index.html").read_text(encoding="utf-8")


def test_sentinel_ring_routes_serve_under_sandbox_csp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config_module, "DATA_DIR", data)
    toml = tmp_path / "jarvis.toml"
    toml.write_text("[ui]\n", encoding="utf-8")
    monkeypatch.setenv("JARVIS_CONFIG", str(toml))
    app = FastAPI()
    app.include_router(router)
    app.include_router(frame_router)
    app.state.config = SimpleNamespace(ui=UIConfig())
    client = TestClient(app)

    listing = client.get("/api/looks").json()
    assert listing["active"] == "orb"  # default unchanged
    entry = next(look for look in listing["looks"] if look["id"] == "sentinel-ring")
    assert entry["frame_url"] == "/looks-frame/sentinel-ring/index.html"
    assert entry["preview_url"] == "/api/looks/sentinel-ring/preview"

    preview = client.get("/api/looks/sentinel-ring/preview")
    assert preview.status_code == 200
    assert preview.headers["content-type"].startswith("image/svg+xml")

    page = client.get("/looks-frame/sentinel-ring/index.html")
    assert page.status_code == 200
    assert "sandbox allow-scripts" in page.headers["content-security-policy"]
    assert "default-src 'none'" in page.headers["content-security-policy"]

    params = client.get("/looks-frame/sentinel-ring/params.js")
    assert params.status_code == 200
    assert "SENTINEL_RING" in params.text
