"""Verify glm-cli exposes signed_in in /api/agent-chat/catalog based on glm_spawn_env()."""

from __future__ import annotations

from typing import Any

from dodaios.ui.web.agent_chat_routes import catalog as catalog_routes


def _glm_row(monkeypatch: Any, env_val: dict[str, str] | None) -> dict[str, Any]:
    monkeypatch.setattr("dodaios.workspace.agents.glm_spawn_env", lambda: env_val)
    monkeypatch.setattr(catalog_routes._r, "_cli_installed", lambda runner: runner == "glm-cli")
    rows = catalog_routes._catalog_rows("agent", live_models={})
    for row in rows:
        if row.get("id") == "glm":
            return row
    raise AssertionError("glm row missing from agent catalog")


def test_glm_signed_in_is_false_without_zai_key(monkeypatch: Any) -> None:
    row = _glm_row(monkeypatch, None)
    assert row["cli_installed"] is True
    assert row["signed_in"] is False


def test_glm_signed_in_is_true_with_zai_key(monkeypatch: Any) -> None:
    row = _glm_row(monkeypatch, {"ANTHROPIC_AUTH_TOKEN": "test-key"})
    assert row["cli_installed"] is True
    assert row["signed_in"] is True
