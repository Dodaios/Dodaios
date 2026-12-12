"""Tests for coding-thread title_pending tracking across all coding agents."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from dodaios.agent_chat.runner_cli import titles
from dodaios.ui.web.agent_chat_routes.sessions import _decorate_session_title, _title_pending


def _make_svc(*, auto: bool = True) -> SimpleNamespace:
    store = SimpleNamespace(title_is_automatic=lambda _s: auto)
    return SimpleNamespace(store=store)


def _make_session(**overrides: object) -> SimpleNamespace:
    base = {
        "session_id": "sess-1",
        "surface": "agent",
        "title": "Fix the sidebar animation",
        "cli_title": "",
        "message_count": 1,
        "provider": "claude-api",
        "vendor_session": "v-1",
        "account_id": "",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_title_pending_true_while_running_and_unnamed() -> None:
    svc = _make_svc(auto=True)
    session = _make_session()
    assert _title_pending(svc, session, cli_title="", running=True) is True


def test_title_pending_false_when_named_or_manual_or_empty_or_non_agent() -> None:
    svc_auto = _make_svc(auto=True)
    svc_manual = _make_svc(auto=False)
    session = _make_session()

    assert _title_pending(svc_auto, session, cli_title="Sidebar Fix", running=True) is False
    assert _title_pending(svc_manual, session, cli_title="", running=True) is False
    assert (
        _title_pending(svc_auto, _make_session(message_count=0), cli_title="", running=True)
        is False
    )
    assert (
        _title_pending(svc_auto, _make_session(surface="jarvis"), cli_title="", running=True)
        is False
    )
    assert _title_pending(svc_auto, session, cli_title="", running=False) is False


def test_title_pending_stays_true_while_background_task_in_flight() -> None:
    svc = _make_svc(auto=True)
    session = _make_session(session_id="sess-late")
    titles._mark_title_pending("sess-late")
    try:
        assert titles.is_title_pending("sess-late") is True
        assert _title_pending(svc, session, cli_title="", running=False) is True
    finally:
        titles._clear_title_pending("sess-late")
    assert titles.is_title_pending("sess-late") is False
    assert _title_pending(svc, session, cli_title="", running=False) is False


def test_decorate_session_title_includes_title_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.ui.web import agent_chat_routes as _r

    monkeypatch.setattr(_r, "_cli_title", lambda _svc, _s: "")
    svc = _make_svc(auto=True)
    session = _make_session(session_id="sess-dec")
    row: dict[str, object] = {"running": True}
    _decorate_session_title(svc, session, row)
    assert row["cli_title"] == ""
    assert row["title_pending"] is True

    monkeypatch.setattr(_r, "_cli_title", lambda _svc, _s: "Native Title")
    row2: dict[str, object] = {"running": True}
    _decorate_session_title(svc, session, row2)
    assert row2["cli_title"] == "Native Title"
    assert row2["title_pending"] is False


@pytest.mark.asyncio
async def test_late_cli_title_recheck_tracks_pending_and_clears_on_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.agent_chat import runner_cli as _rc
    from dodaios.agentic_ide import cli_title as _cli_title

    monkeypatch.setattr(_rc, "_LATE_TITLE_RECHECK_S", 0.01)
    monkeypatch.setattr(_cli_title, "read_session_title_now", lambda *_a, **_k: "")

    emitted: list[tuple[str, dict[str, object]]] = []

    async def _emit(sid: str, ev: dict[str, object]) -> None:
        emitted.append((sid, ev))

    control_service = SimpleNamespace(
        store=SimpleNamespace(set_cli_title=MagicMock(return_value=False)),
        _emit=_emit,
    )
    titles._schedule_late_cli_title(control_service, "sess-recheck", "opencode", "v-1", "")
    assert titles.is_title_pending("sess-recheck") is True

    await asyncio.sleep(0.05)
    assert titles.is_title_pending("sess-recheck") is False
    assert any(
        sid == "sess-recheck"
        and ev.get("kind") == "session_updated"
        and ev.get("payload") == {"title_pending": False}
        for sid, ev in emitted
    )
