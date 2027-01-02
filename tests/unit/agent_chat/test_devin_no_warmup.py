"""Catalog reads must not create a Devin conversation before a person's turn."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from dodaios.agent_chat.runner_cli import _PLANNERS
from dodaios.ui.web.agent_chat_routes import catalog
from dodaios.workspace import devin_cli


@pytest.mark.asyncio
async def test_catalog_checks_devin_without_planning_a_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def service(_request: object) -> SimpleNamespace:
        return SimpleNamespace(default_cwd=lambda _surface: "")

    async def models() -> dict[str, list[object]]:
        calls.append("models")
        return {}

    def status() -> devin_cli.DevinAccount:
        calls.append("status")
        return devin_cli.DevinAccount(False)

    def forbidden(**_kwargs: object) -> None:
        pytest.fail("catalog planned a Devin turn")

    monkeypatch.setattr(catalog._r, "_async_service", service)
    monkeypatch.setattr(catalog._r, "_folder_for", lambda _surface, _cwd: "")
    monkeypatch.setattr(catalog._r, "_live_cli_models", models)
    monkeypatch.setattr(catalog._r, "_cli_installed", lambda _runner: True)
    monkeypatch.setattr(devin_cli, "auth_status", status)
    monkeypatch.setitem(_PLANNERS, "devin-cli", forbidden)
    monkeypatch.setitem(_PLANNERS, "devin-cloud-cli", forbidden)

    started = time.monotonic()
    rows = await catalog.get_catalog(SimpleNamespace())  # type: ignore[arg-type]
    elapsed = time.monotonic() - started

    assert elapsed < 5
    assert calls == ["models", "status", "status"]
    assert {row["id"] for row in rows["providers"]} >= {"devin", "devin-cloud"}


def test_missing_cli_still_lists_both_inactive_devin_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(catalog._r, "_cli_installed", lambda _runner: False)
    monkeypatch.setattr(devin_cli, "auth_status", lambda: pytest.fail("missing CLI was queried"))

    rows = catalog._catalog_rows("agent", {})
    devin = [row for row in rows if row["id"] in {"devin", "devin-cloud"}]

    assert len(devin) == 2
    assert all(row["cli_installed"] is False for row in devin)
