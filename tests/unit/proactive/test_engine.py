"""Unit tests for ProactiveEngine orchestration, fast-path skip, feedback, and brief digest."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.proactive_settings import ProactiveSettings
from dodaios.proactive.engine import ProactiveEngine, get_engine, reset_engine, run_scan_now
from dodaios.proactive.models import (
    PROACTIVE_INSIGHT_KIND,
    PROACTIVE_INSIGHT_RESOLVED_KIND,
    CalendarEvent,
    ConnectorSnapshot,
    ContactRecord,
    InboundMessage,
    TrackedWorkItem,
)
from dodaios.proactive.store import ProactiveStore


def _enabled_settings(level: str = "important", tz: str = "UTC") -> ProactiveSettings:
    return ProactiveSettings(
        level=level,
        topics=("mail", "calendar", "agents", "deadlines"),
        interval_hours=3,
        from_hour=8,
        to_hour=22,
        timezone=tz,
    )


def _high_signal_snapshot(now: datetime) -> ConnectorSnapshot:
    return ConnectorSnapshot(
        captured_utc=now,
        local_tz="UTC",
        connected_sources=("google_calendar", "gmail", "github"),
        calendar_events=(
            CalendarEvent(
                event_id="ev-meeting",
                source="google_calendar",
                title="Roadmap Sync",
                start_utc=now + timedelta(minutes=35),
                end_utc=now + timedelta(minutes=80),
                attendees=("alex@example.com",),
            ),
        ),
        messages=(
            InboundMessage(
                message_id="msg-1",
                source="gmail",
                thread_key="thr-1",
                sender="alex@example.com",
                sender_name="Alex Rivera",
                subject="Roadmap Sync targets",
                snippet="Can you confirm the Q4 numbers before our meeting?",
                received_utc=now - timedelta(hours=12),
                has_question=True,
                unread=True,
            ),
        ),
        work_items=(
            TrackedWorkItem(
                item_id="pr-42",
                source="github",
                kind="pull_request_mine",
                title="org/repo#42: Fix cache race",
                updated_utc=now - timedelta(hours=4),
                status="open",
                checks="failure",
                url="https://github.com/org/repo/pull/42",
            ),
        ),
        contacts=(ContactRecord(name="Alex Rivera", emails=("alex@example.com",), favorite=True),),
    )


def test_lazy_engine_does_not_open_sqlite_on_init() -> None:
    engine = ProactiveEngine(use_default_writer=False)
    assert engine._store is None


@pytest.mark.asyncio
async def test_run_cycle_skips_when_proactive_checks_are_off() -> None:
    store = ProactiveStore(":memory:")
    engine = ProactiveEngine(store=store, use_default_writer=False)
    now = datetime(2026, 12, 8, 13, 0, tzinfo=UTC)

    report = await engine.run_cycle(
        now_utc=now,
        snapshot=_high_signal_snapshot(now),
        settings=ProactiveSettings(level="off"),
        force=False,
    )
    assert report.scanned is False
    assert report.skip_reason == "proactive checks are off"
    assert report.emitted == ()
    store.close()


@pytest.mark.asyncio
async def test_run_cycle_force_runs_even_when_level_is_off() -> None:
    store = ProactiveStore(":memory:")
    engine = ProactiveEngine(store=store, use_default_writer=False)
    now = datetime(2026, 12, 8, 13, 0, tzinfo=UTC)
    posted: list[dict[str, Any]] = []

    async def _emit(payload: dict[str, Any]) -> None:
        posted.append(payload)

    report = await engine.run_cycle(
        now_utc=now,
        snapshot=_high_signal_snapshot(now),
        settings=ProactiveSettings(level="off"),
        emit_fn=_emit,
        force=True,
        stop_held=False,
        quiet_hours_active=False,
        lang="en",
    )
    assert report.scanned is True
    assert len(report.emitted) >= 1
    assert len(posted) == len(report.emitted)
    assert posted[0]["kind"] == PROACTIVE_INSIGHT_KIND
    store.close()


@pytest.mark.asyncio
async def test_fast_path_short_circuit_skips_detectors_on_unchanged_epoch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = ProactiveStore(":memory:")
    engine = ProactiveEngine(store=store, use_default_writer=False)
    now = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)  # Outside morning open-day window.
    snap = _high_signal_snapshot(now)
    settings = _enabled_settings()

    first = await engine.run_cycle(
        now_utc=now,
        snapshot=snap,
        settings=settings,
        stop_held=False,
        quiet_hours_active=False,
        lang="en",
    )
    assert first.scanned is True
    assert len(first.emitted) >= 1

    detector_calls = 0
    import dodaios.proactive.engine as engine_mod

    original_run_detectors = engine_mod.run_detectors

    def _spy_detectors(*args: Any, **kwargs: Any) -> list[Any]:
        nonlocal detector_calls
        detector_calls += 1
        return original_run_detectors(*args, **kwargs)

    monkeypatch.setattr(engine_mod, "run_detectors", _spy_detectors)

    second = await engine.run_cycle(
        now_utc=now + timedelta(minutes=15),
        snapshot=snap,
        settings=settings,
        stop_held=False,
        quiet_hours_active=False,
        lang="en",
    )
    assert second.scanned is True
    assert second.skip_reason == "no connector changes since last scan"
    assert second.emitted == ()
    assert detector_calls == 0

    # Forced cycle bypasses fast-path, but idempotent ledger prevents duplicate emission.
    forced = await engine.run_cycle(
        now_utc=now + timedelta(minutes=20),
        snapshot=snap,
        settings=settings,
        force=True,
        stop_held=False,
        quiet_hours_active=False,
        lang="en",
    )
    assert detector_calls == 1
    assert forced.emitted == ()
    store.close()


@pytest.mark.asyncio
async def test_stop_hold_and_quiet_hours_gating() -> None:
    store = ProactiveStore(":memory:")
    engine = ProactiveEngine(store=store, use_default_writer=False)
    now = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
    snap = _high_signal_snapshot(now)
    settings = _enabled_settings()

    held_report = await engine.run_cycle(
        now_utc=now,
        snapshot=snap,
        settings=settings,
        stop_held=True,
        quiet_hours_active=False,
        lang="en",
    )
    assert held_report.emitted == ()
    assert held_report.suppressed >= 1

    # With quiet_hours_active=True on a fresh store, non-critical insights defer or digest.
    store2 = ProactiveStore(":memory:")
    engine2 = ProactiveEngine(store=store2, use_default_writer=False)
    quiet_report = await engine2.run_cycle(
        now_utc=now,
        snapshot=snap,
        settings=settings,
        stop_held=False,
        quiet_hours_active=True,
        lang="en",
    )
    assert quiet_report.emitted == ()
    assert (quiet_report.deferred + quiet_report.digest_queued) >= 1

    store.close()
    store2.close()


@pytest.mark.asyncio
async def test_feedback_undo_unmute_and_overview_lifecycle() -> None:
    store = ProactiveStore(":memory:")
    engine = ProactiveEngine(store=store, use_default_writer=False)
    now = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
    snap = _high_signal_snapshot(now)
    notices: list[dict[str, Any]] = []

    async def _emit(payload: dict[str, Any]) -> None:
        notices.append(payload)

    report = await engine.run_cycle(
        now_utc=now,
        snapshot=snap,
        settings=_enabled_settings(),
        emit_fn=_emit,
        stop_held=False,
        quiet_hours_active=False,
        lang="en",
    )
    assert len(report.emitted) >= 1
    first_insight = report.emitted[0]

    # Mute via less_like_this -> emits silent resolved notice.
    fb = await engine.record_feedback(
        first_insight.insight_id,
        "less_like_this",
        emit_fn=_emit,
        now_utc=now + timedelta(minutes=2),
    )
    assert fb is not None
    assert fb["muted"] is True
    assert notices[-1]["kind"] == PROACTIVE_INSIGHT_RESOLVED_KIND
    assert notices[-1]["status"] == "less_like_this"
    assert notices[-1]["push"] is False

    ov = engine.overview(limit=10, local_tz="UTC")
    assert ov["available"] is True
    assert first_insight.category in ov["muted_categories"]
    assert len(ov["recent"]) >= 1

    # Undo feedback -> restores unmuted state and emits reopened notice.
    undone = await engine.undo_feedback(
        first_insight.insight_id,
        emit_fn=_emit,
        now_utc=now + timedelta(minutes=3),
    )
    assert undone is not None
    assert undone["undone_outcome"] == "less_like_this"
    assert notices[-1]["kind"] == PROACTIVE_INSIGHT_RESOLVED_KIND
    assert notices[-1]["status"] == "reopened"
    assert first_insight.category not in engine.overview(local_tz="UTC")["muted_categories"]

    # Mute again, then unmute via explicit category API.
    await engine.record_feedback(
        first_insight.insight_id,
        "less_like_this",
        now_utc=now + timedelta(minutes=4),
    )
    unmuted = engine.unmute_category(first_insight.category)
    assert unmuted["unmuted"] is True
    assert first_insight.category not in unmuted["muted_categories"]
    store.close()


@pytest.mark.asyncio
async def test_digest_context_consumes_queued_notes_once() -> None:
    store = ProactiveStore(":memory:")
    engine = ProactiveEngine(store=store, use_default_writer=False)
    now = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
    snap = ConnectorSnapshot(
        captured_utc=now,
        local_tz="UTC",
        connected_sources=("github",),
        work_items=(
            TrackedWorkItem(
                item_id="pr-42",
                source="github",
                kind="pull_request_mine",
                title="org/repo#42: Fix cache race",
                updated_utc=now - timedelta(hours=4),
                status="open",
                checks="failure",
            ),
            TrackedWorkItem(
                item_id="pr-43",
                source="github",
                kind="pull_request_mine",
                title="org/repo#43: Fix retry jitter",
                updated_utc=now - timedelta(hours=5),
                status="open",
                checks="failure",
            ),
        ),
    )

    # Second candidate in the same category routes to digest_note via category_cycle_cap.
    report = await engine.run_cycle(
        now_utc=now,
        snapshot=snap,
        settings=_enabled_settings(),
        stop_held=False,
        quiet_hours_active=False,
        lang="en",
    )
    assert len(report.emitted) == 1
    assert report.digest_queued == 1

    block = engine.digest_context()
    assert "Background cross-connector notes" in block
    assert "- [dev_workstream_blocker]" in block
    # Second call sees empty queue (consumed once by Morning Brief).
    assert engine.digest_context() == ""
    store.close()


@pytest.mark.asyncio
async def test_run_scan_now_wires_service_post_notice_and_desktop_notifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_engine()
    store = ProactiveStore(":memory:")
    now = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
    snap = _high_signal_snapshot(now)

    class _FakeCollector:
        async def collect(self, **_kwargs: Any) -> ConnectorSnapshot:
            return snap

    import dodaios.proactive.engine as engine_mod

    test_engine = ProactiveEngine(
        store=store,
        collector=_FakeCollector(),  # type: ignore[arg-type]
        use_default_writer=False,
    )
    monkeypatch.setattr(engine_mod, "_engine", test_engine)

    posted_notices: list[tuple[str, dict[str, Any]]] = []
    desktop_calls: list[tuple[str, str, str]] = []

    class _FakeService:
        def __init__(self) -> None:
            self.store = SimpleNamespace(
                lead_session_id=lambda: "lead-1",
                list_events=lambda _sid, tail=120: [],
            )

        async def post_notice(self, session_id: str, payload: dict[str, Any]) -> None:
            posted_notices.append((session_id, payload))

    class _FakeNotifier:
        async def notify(
            self, kind: str, title: str, body: str, *, session_id: str = ""
        ) -> None:
            desktop_calls.append((kind, title, session_id))

    import dodaios.notify.notifier as notifier_mod

    monkeypatch.setattr(notifier_mod, "current_notifier", lambda: _FakeNotifier())
    monkeypatch.setattr(engine_mod, "_check_stop_held", lambda: False)
    monkeypatch.setattr(engine_mod, "_resolve_quiet_hours", lambda _q, _n: (0, 0))
    monkeypatch.setattr(engine_mod, "_to_utc", lambda m=None: now if m is None else m)

    report = await run_scan_now(service=_FakeService(), force=True, settings=_enabled_settings())
    assert len(report.emitted) >= 1
    assert len(posted_notices) == len(report.emitted)
    assert posted_notices[0][0] == "lead-1"
    assert posted_notices[0][1]["kind"] == PROACTIVE_INSIGHT_KIND
    assert len(desktop_calls) >= 1
    assert desktop_calls[0][0] == "needs_you"
    assert desktop_calls[0][2] == "lead-1"

    assert get_engine() is test_engine
    reset_engine()
