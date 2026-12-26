"""Tests for /api/settings/keybindings and [ui.keybindings] persistence."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.core import config_writer
from dodaios.ui.web.keybindings_routes import router


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    cfg_path = tmp_path / "jarvis.toml"
    cfg_path.write_text("[ui]\ntheme = \"dark\"\n", encoding="utf-8")
    monkeypatch.setenv("JARVIS_CONFIG", str(cfg_path))
    app = FastAPI()
    app.include_router(router)
    return TestClient(app), cfg_path


def test_get_keybindings_empty_default(client: tuple[TestClient, Path]) -> None:
    tc, _ = client
    res = tc.get("/api/settings/keybindings")
    assert res.status_code == 200
    assert res.json() == {"overrides": {}}


def test_put_and_get_keybindings_roundtrip(client: tuple[TestClient, Path]) -> None:
    tc, cfg_path = client
    res = tc.put(
        "/api/settings/keybindings",
        json={"overrides": {"command_palette": "ctrl+shift+p", "open_settings": "ctrl+,"}},
    )
    assert res.status_code == 200
    assert res.json() == {
        "ok": True,
        "overrides": {"command_palette": "ctrl+shift+p", "open_settings": "ctrl+,"},
    }

    raw = cfg_path.read_text(encoding="utf-8")
    assert "[ui.keybindings]" in raw
    assert 'command_palette = "ctrl+shift+p"' in raw

    res_get = tc.get("/api/settings/keybindings")
    assert res_get.status_code == 200
    assert res_get.json() == {
        "overrides": {"command_palette": "ctrl+shift+p", "open_settings": "ctrl+,"},
    }


def test_put_empty_overrides_clears_existing(client: tuple[TestClient, Path]) -> None:
    tc, _ = client
    tc.put("/api/settings/keybindings", json={"overrides": {"command_palette": "alt+k"}})
    res = tc.put("/api/settings/keybindings", json={"overrides": {}})
    assert res.status_code == 200
    assert res.json() == {"ok": True, "overrides": {}}
    assert tc.get("/api/settings/keybindings").json() == {"overrides": {}}


def test_put_rejects_invalid_action_key(client: tuple[TestClient, Path]) -> None:
    tc, _ = client
    res = tc.put("/api/settings/keybindings", json={"overrides": {"BAD KEY!": "ctrl+k"}})
    assert res.status_code == 422


def test_put_rejects_non_string_value(client: tuple[TestClient, Path]) -> None:
    tc, _ = client
    res = tc.put("/api/settings/keybindings", json={"overrides": {"command_palette": 123}})
    assert res.status_code == 422


def test_set_keybindings_preserves_utf8_bom(tmp_path: Path) -> None:
    cfg_path = tmp_path / "jarvis.toml"
    cfg_path.write_text("\ufeff[ui]\ntheme = \"dark\"\n", encoding="utf-8")
    saved = config_writer.set_keybindings({"command_palette": "ctrl+p"}, path=cfg_path)
    assert saved == {"command_palette": "ctrl+p"}
    raw = cfg_path.read_text(encoding="utf-8")
    assert raw.startswith("\ufeff")
    assert config_writer.get_keybindings(path=cfg_path) == {"command_palette": "ctrl+p"}
