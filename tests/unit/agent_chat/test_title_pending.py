"""Tests for coding-thread title_pending tracking across all coding agents."""

from __future__ import annotations

import asyncio
import time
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


@pytest.mark.parametrize(
    ("provider", "expected"),
    [
        ("claude-api", True),
        ("glm", True),
        ("openai-codex", True),
        ("grok-build", True),
        ("opencode", True),
        ("antigravity", True),
        ("cursor", True),
        ("devin", True),
        ("deepseek-harness", False),
        ("kimi", False),
        ("custom-mycli", False),
        ("openai", False),
    ],
)
def test_title_pending_matches_all_coding_agent_capabilities(
    provider: str, expected: bool
) -> None:
    svc = _make_svc(auto=True)
    session = _make_session(session_id=f"sess-{provider}", provider=provider)
    assert _title_pending(svc, session, cli_title="", running=True) is expected


def test_title_pending_stays_false_once_settled_empty() -> None:
    svc = _make_svc(auto=True)
    session = _make_session(session_id="sess-settled", provider="openai-codex")
    titles.clear_title_settled("sess-settled")
    assert _title_pending(svc, session, cli_title="", running=True) is True
    titles.mark_title_settled("sess-settled")
    try:
        assert _title_pending(svc, session, cli_title="", running=True) is False
    finally:
        titles.clear_title_settled("sess-settled")


@pytest.mark.asyncio
@pytest.mark.parametrize("already_persisted", [False, True])
async def test_mid_turn_disk_watcher_emits_title_while_turn_is_still_running(
    already_persisted: bool,
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pathlib import Path

    from dodaios.agent_chat import runner_cli as rc
    from dodaios.agent_chat.events import make_event
    from dodaios.agent_chat.runner_api import TurnHandle
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.agentic_ide import cli_title as _cli_title

    store = AgentChatStore(Path(str(tmp_path)) / "chat.sqlite")
    session = store.create_session(
        provider="opencode",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="auto",
        surface="agent",
    )
    store.append_event(session.session_id, make_event("user_message", {"text": "Audit auth"}))
    fresh = store.get_session(session.session_id)
    assert fresh is not None

    monkeypatch.setattr(titles, "_MID_TURN_DISK_POLL_DELAYS_S", (0.01, 0.01))
    monkeypatch.setattr(titles, "_MID_TURN_DISK_POLL_STEADY_S", 0.01)
    calls = 0

    def fake_read(agent: str, sid: str, account_id: str = "") -> str:
        nonlocal calls
        calls += 1
        assert agent == "opencode"
        assert sid == "oc-sess-42"
        return "" if calls == 1 else "Auth Audit Summary"

    monkeypatch.setattr(_cli_title, "read_session_title_now", fake_read)

    emitted: list[dict[str, object]] = []

    async def emit(ev: dict[str, object]) -> None:
        emitted.append(ev)

    async def ask(*_a: object, **_k: object) -> str:
        return "allow"

    handle = TurnHandle(
        session=fresh,
        turn_id="t-oc-1",
        emit=emit,
        request_approval=ask,
        cancel=asyncio.Event(),
        history=[],
        control_service=SimpleNamespace(store=store),
    )
    plan = rc.CliPlan(
        argv=["opencode"], env={}, stdin_text=None, shape="opencode", vendor_session=None
    )
    tracker = titles._CliTitleTracker(
        handle,
        fresh,
        plan,
        "opencode-cli",
        title_prompt="Audit auth",
        is_identity=False,
        local=True,
    )
    if already_persisted:
        assert store.set_cli_title(fresh.session_id, "Auth Audit Summary")
    tracker.start()
    tracker.note_vendor_session("oc-sess-42")
    try:
        for _ in range(30):
            if tracker.kept[0]:
                break
            await asyncio.sleep(0.01)
    finally:
        tracker.cancel()

    assert tracker.kept[0] == "Auth Audit Summary"
    updated = store.get_session(fresh.session_id)
    assert updated is not None and updated.cli_title == "Auth Audit Summary"
    assert any(
        ev.get("kind") == "session_updated"
        and ev.get("payload") == {"cli_title": "Auth Audit Summary", "title_pending": False}
        for ev in emitted
    )


@pytest.mark.parametrize("in_flight", [False, True])
def test_long_turn_stops_hiding_title_even_with_fresh_tool_events(in_flight: bool) -> None:
    now = int(time.time() * 1000)
    session = _make_session(session_id="long-turn", last_message_ms=now, updated_ms=now)
    svc = _make_svc()
    if in_flight:
        titles._mark_title_pending(session.session_id)
    try:
        assert _title_pending(svc, session, cli_title="", running=True)
        session.last_message_ms -= 7_200_000
        assert not _title_pending(svc, session, cli_title="", running=True)
    finally:
        if in_flight:
            titles._clear_title_pending(session.session_id)


def test_restored_first_turn_can_use_visible_message_without_prompt() -> None:
    payload = {"typed": "Fix session titles", "text": "Composed prompt"}
    handle = MagicMock(history=[{"kind": "user_message", "payload": payload}])
    assert titles._opening_title_prompt(handle, _make_session(), "") == "Fix session titles"
