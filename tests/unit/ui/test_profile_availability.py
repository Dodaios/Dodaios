"""Regression tests for Profile availability after Dodaios.md workspace migration.

Covers the three causes of HTTP 503 "Profile not available" in live sessions:
1. ``BrainRouter`` stores ``_user_profile`` on ``brain._manager``, not on itself.
2. ``Workspace.ensure()`` archives ``data/workspace/USER.md`` under
   ``.legacy_migrated/USER.md`` once ``Dodaios.md`` exists, so loading strictly
   from ``workspace.user_path`` threw ``FileNotFoundError``.
3. ``app.state.brain`` starts as ``None`` while the background brain builds;
   the Profile view must still load and save cleanly from disk immediately.
"""
from __future__ import annotations

import types
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.core import config as cfg
from dodaios.memory import (
    UserProfile,
    Workspace,
    default_profile_path,
    default_profile_seed_paths,
)
from dodaios.ui.web.profile_routes import router

MIGRATED_USER_MD = """\
---
schema_version: 1
subject_type: user
identity:
  name: Ruben
  preferred_address: Ruben
  primary_language: de
  timezone: Europe/Berlin
---

# About the user

## Observations over time

<!-- curator:observations:start -->
<!-- curator:observations:end -->
"""


def _make_app(brain: object | None) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.state.brain = brain
    return TestClient(app)


def test_profile_unwraps_brain_router_manager(tmp_path: Path) -> None:
    """GET/PATCH /api/profile works when app.state.brain wraps BrainManager as _manager."""
    user_md = tmp_path / "USER.md"
    user_md.write_text(MIGRATED_USER_MD, encoding="utf-8")
    profile = UserProfile.load(user_md)

    manager = types.SimpleNamespace(_user_profile=profile, _people=None, _curator=None, _bus=None)
    router_brain = types.SimpleNamespace(_manager=manager)
    client = _make_app(router_brain)

    res = client.get("/api/profile")
    assert res.status_code == 200, res.text
    assert res.json()["user"]["name"] == "Ruben"

    patch = client.patch(
        "/api/profile/field",
        json={
            "cluster": "identity",
            "field": "preferred_address",
            "operation": "set",
            "value": "Boss",
        },
    )
    assert patch.status_code == 200, patch.text
    assert profile.get("identity", "preferred_address") == "Boss"


def test_profile_seeds_from_legacy_migrated_user_md(tmp_path: Path, monkeypatch) -> None:
    """After Workspace.ensure() archives USER.md, /api/profile recovers it without 503."""
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()
    (ws_dir / "USER.md").write_text(MIGRATED_USER_MD, encoding="utf-8")
    Workspace.ensure(ws_dir)

    assert not (ws_dir / "USER.md").exists()
    assert (ws_dir / ".legacy_migrated" / "USER.md").is_file()

    monkeypatch.setattr(cfg, "DATA_DIR", tmp_path)
    # Brain has no _user_profile attached (exact failure state seen in live desktop app).
    brain = types.SimpleNamespace(_user_profile=None, _people=None, _curator=None, _bus=None)
    client = _make_app(brain)

    res = client.get("/api/profile")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["user"]["name"] == "Ruben"
    assert body["user"]["meta"]["identity"]["timezone"] == "Europe/Berlin"

    # Profile persisted under data/profile/USER.md, never recreated inside workspace/.
    assert default_profile_path(tmp_path).is_file()
    assert not (ws_dir / "USER.md").exists()

    raw = client.get("/api/profile/raw")
    assert raw.status_code == 200, raw.text
    assert "Ruben" in raw.json()["content"]


def test_profile_loads_and_edits_when_brain_is_none_and_fresh_workspace(
    tmp_path: Path, monkeypatch
) -> None:
    """Fresh Dodaios.md-only workspace + brain=None still loads and saves Profile cleanly."""
    Workspace.ensure(tmp_path / "workspace")
    monkeypatch.setattr(cfg, "DATA_DIR", tmp_path)

    client = _make_app(brain=None)

    res = client.get("/api/profile")
    assert res.status_code == 200, res.text
    assert res.json()["user"]["name"] is None

    edit = client.patch(
        "/api/profile/field",
        json={"cluster": "identity", "field": "name", "operation": "set", "value": "Alex"},
    )
    assert edit.status_code == 200, edit.text
    assert client.get("/api/profile").json()["user"]["name"] == "Alex"

    # Survives reload from disk.
    reloaded = UserProfile.load_or_create(
        default_profile_path(tmp_path),
        seed_paths=default_profile_seed_paths(tmp_path),
    )
    assert reloaded.name == "Alex"
