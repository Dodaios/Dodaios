"""Read-only mode for Google plugins: OAuth scopes, local write blocking, API route."""
from __future__ import annotations

import tomllib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.core.protocols import ExecutionContext
from dodaios.marketplace.catalog_data import load_seed_catalog
from dodaios.marketplace.connect_helpers import build_pkce_config
from dodaios.marketplace.read_only import (
    READ_ONLY_SCOPES,
    effective_oauth_scopes,
    grant_is_read_only,
    is_plugin_read_only,
    set_plugin_read_only,
    supports_read_only,
)
from dodaios.plugins.tool.drive_rest import DriveRestTool
from dodaios.plugins.tool.gmail_rest import GmailRestTool
from dodaios.plugins.tool.google_calendar_rest import GoogleCalendarRestTool


def test_supported_plugins_and_scope_classification() -> None:
    assert supports_read_only("gmail")
    assert supports_read_only("google_calendar")
    assert supports_read_only("google_drive")
    assert not supports_read_only("slack")

    assert grant_is_read_only("gmail", "https://www.googleapis.com/auth/gmail.readonly") is True
    assert grant_is_read_only("gmail", "https://mail.google.com/") is False
    assert (
        grant_is_read_only(
            "google_calendar", "https://www.googleapis.com/auth/calendar.readonly"
        )
        is True
    )
    assert (
        grant_is_read_only("google_calendar", "https://www.googleapis.com/auth/calendar") is False
    )
    assert (
        grant_is_read_only("google_drive", "https://www.googleapis.com/auth/drive.readonly")
        is True
    )
    assert grant_is_read_only("google_drive", "https://www.googleapis.com/auth/drive") is False
    assert grant_is_read_only("gmail", None) is None


def test_build_pkce_config_switches_scopes_when_read_only_enabled(
    tmp_path: Path, monkeypatch
) -> None:
    toml = tmp_path / "jarvis.toml"
    monkeypatch.setenv("JARVIS_CONFIG", str(toml))
    seed = load_seed_catalog()

    for plugin_id, expected_ro in READ_ONLY_SCOPES.items():
        spec = seed.by_id(plugin_id)
        assert spec is not None
        default_cfg = build_pkce_config(plugin_id, spec.auth)
        assert default_cfg.scopes == list(spec.auth.scopes)

        set_plugin_read_only(plugin_id, True, path=toml)
        assert is_plugin_read_only(plugin_id)
        ro_cfg = build_pkce_config(plugin_id, spec.auth)
        assert ro_cfg.scopes == list(expected_ro)
        assert effective_oauth_scopes(plugin_id, list(spec.auth.scopes)) == list(expected_ro)

        set_plugin_read_only(plugin_id, False, path=toml)
        assert not is_plugin_read_only(plugin_id)
        restored_cfg = build_pkce_config(plugin_id, spec.auth)
        assert restored_cfg.scopes == list(spec.auth.scopes)


@pytest.mark.asyncio
async def test_google_tools_block_writes_and_allow_reads_in_read_only_mode(
    tmp_path: Path, monkeypatch
) -> None:
    toml = tmp_path / "jarvis.toml"
    monkeypatch.setenv("JARVIS_CONFIG", str(toml))
    for pid in ("gmail", "google_calendar", "google_drive"):
        set_plugin_read_only(pid, True, path=toml)

    ctx = ExecutionContext(trace_id=uuid4(), user_utterance="test", config={}, memory_read=None)

    gmail = GmailRestTool()
    gmail.list_messages = AsyncMock(return_value={"messages": []})
    gmail.send_message = AsyncMock()
    gmail.modify_message = AsyncMock()
    gmail.trash_message = AsyncMock()
    gmail.delete_message = AsyncMock()

    read_res = await gmail.execute({"action": "list_messages"}, ctx)
    assert read_res.success
    for action, extra in (
        ("send_message", {"to": "a@example.com", "subject": "Hi", "body": "x"}),
        ("modify_message", {"message_id": "1", "remove_labels": ["INBOX"]}),
        ("trash_message", {"message_id": "1"}),
        ("delete_message", {"message_id": "1"}),
    ):
        res = await gmail.execute({"action": action, **extra}, ctx)
        assert not res.success
        assert "read-only" in (res.error or "").lower()
    gmail.send_message.assert_not_awaited()
    gmail.modify_message.assert_not_awaited()

    cal = GoogleCalendarRestTool()
    cal.list_events = AsyncMock(return_value={"ok": True, "data": []})
    cal.create_event = AsyncMock()
    cal.update_event = AsyncMock()
    cal.delete_event = AsyncMock()

    cal_read = await cal.execute({"action": "list_events"}, ctx)
    assert cal_read.success
    for action, extra in (
        ("create_event", {"summary": "Sync", "start": "2026-12-10", "end": "2026-12-11"}),
        ("update_event", {"event_id": "e1", "summary": "New"}),
        ("delete_event", {"event_id": "e1"}),
    ):
        res = await cal.execute({"action": action, **extra}, ctx)
        assert not res.success
        assert "read-only" in (res.error or "").lower()
    cal.create_event.assert_not_awaited()

    drive = DriveRestTool()
    drive.list_files = AsyncMock(return_value={"files": []})
    drive.create_file = AsyncMock()
    drive.delete_file = AsyncMock()

    drive_read = await drive.execute({"action": "list_files"}, ctx)
    assert drive_read.success
    for action, extra in (
        ("create_file", {"name": "a.txt", "content": "hi"}),
        ("create_folder", {"name": "dir"}),
        ("share_file", {"file_id": "f1"}),
        ("delete_file", {"file_id": "f1"}),
    ):
        res = await drive.execute({"action": action, **extra}, ctx)
        assert not res.success
        assert "read-only" in (res.error or "").lower()
    drive.create_file.assert_not_awaited()


def test_marketplace_read_only_route_persists_and_surfaces_in_list(
    tmp_path: Path, monkeypatch
) -> None:
    from dodaios.ui.web.marketplace_routes import router

    toml = tmp_path / "jarvis.toml"
    monkeypatch.setenv("JARVIS_CONFIG", str(toml))
    marketplace_cfg = SimpleNamespace(read_only_plugins=[])
    app = FastAPI()
    app.include_router(router)
    app.state.config = SimpleNamespace(marketplace=marketplace_cfg)

    with TestClient(app) as client:
        bad = client.put("/api/marketplace/plugins/slack/read-only", json={"read_only": True})
        assert bad.status_code == 400

        ok = client.put("/api/marketplace/plugins/gmail/read-only", json={"read_only": True})
        assert ok.status_code == 200, ok.text
        assert ok.json() == {"ok": True, "plugin_id": "gmail", "read_only": True}
        assert marketplace_cfg.read_only_plugins == ["gmail"]

        listing = client.get("/api/marketplace/plugins")
        assert listing.status_code == 200
        by_id = {p["id"]: p for p in listing.json()["plugins"]}
        assert by_id["gmail"]["read_only_supported"] is True
        assert by_id["gmail"]["read_only"] is True
        assert by_id["google_calendar"]["read_only_supported"] is True
        assert by_id["google_calendar"]["read_only"] is False
        assert by_id["slack"]["read_only_supported"] is False

    saved = tomllib.loads(toml.read_text(encoding="utf-8"))
    assert saved["marketplace"]["read_only_plugins"] == ["gmail"]
