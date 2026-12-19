"""Unit tests for ProactiveStore persistence/learning and decision-theoretic scoring."""

from __future__ import annotations

import math
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dodaios.proactive.models import (
    ActionOption,
    CalendarEvent,
    EvidenceRef,
    InsightCandidate,
    ProactiveInsight,
)
from dodaios.proactive.scoring import (
    GateContext,
    corroboration_multiplier,
    evaluate_candidate,
    novelty_factor,
    salience_multiplier,
    select_cycle_decisions,
    timeliness_factor,
)
from dodaios.proactive.store import BACKOFF_BASE_MS, ProactiveStore

NOW = datetime(2026, 5, 11, 10, 0, tzinfo=UTC)
NOW_MS = int(NOW.timestamp() * 1000)
DAY = "2026-05-11"


def _opt(opt_id: str = "act") -> ActionOption:
    return ActionOption(
        id=opt_id,
        label_key=f"k.{opt_id}",
        label="Act",
        action="send_prompt",
        prompt="Help me with this",
        tier=1,
        primary=True,
    )


def _cand(
    *,
    category: str = "unanswered_high_signal_thread",
    topic: str = "mail",
    urgency: str = "normal",
    fingerprint: str = "fp-1",
    state_hash: str = "hash-1",
    sources: tuple[str, ...] = ("gmail", "contacts"),
    event_time_utc: datetime | None = None,
    origin_time_utc: datetime | None = None,
    actionability: float = 0.9,
    salience_hints: tuple[tuple[str, float], ...] = (),
    prep_eligible: bool = False,
) -> InsightCandidate:
    return InsightCandidate(
        detector_id=category,
        category=category,
        topic=topic,
        urgency=urgency,
        fingerprint=fingerprint,
        material_state_hash=state_hash,
        title_key="k.title",
        body_key="k.body",
        evidence=(EvidenceRef("r1", sources[0], "message", "Subject"),),
        corroborating_sources=sources,
        event_time_utc=event_time_utc,
        origin_time_utc=origin_time_utc,
        actionability=actionability,
        salience_hints=salience_hints,
        options=(_opt(),),
        prep_eligible=prep_eligible,
        default_title="Title",
        default_text="Body",
    )


def _insight(
    insight_id: str,
    *,
    category: str = "unanswered_high_signal_thread",
    topic: str = "mail",
    urgency: str = "normal",
    fingerprint: str = "fp-1",
    state_hash: str = "hash-1",
    sources: tuple[str, ...] = ("gmail", "contacts"),
    expires_ms: int = NOW_MS + 3600_000,
) -> ProactiveInsight:
    return ProactiveInsight(
        insight_id=insight_id,
        detector_id=category,
        category=category,
        topic=topic,
        urgency=urgency,
        title="Title",
        text="Body",
        voice="Body",
        voice_by="template",
        voice_lang="en",
        push=False,
        expires_ms=expires_ms,
        options=(_opt(),),
        evidence=(EvidenceRef("r1", sources[0], "message", "Subject"),),
        sources=sources,
        fingerprint=fingerprint,
        material_state_hash=state_hash,
        score_summary={"advantage": 0.25},
    )


# ------------------------------------------------------------ ProactiveStore


def test_store_default_path_respects_jarvis_data_dir_and_uses_wal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    store = ProactiveStore()
    try:
        store.set_meta("epoch", "abc123")
        assert store.get_meta("epoch") == "abc123"
        assert store.get_meta("missing", "fallback") == "fallback"
    finally:
        store.close()

    db_file = tmp_path / "proactive.db"
    assert db_file.exists()
    conn = sqlite3.connect(str(db_file))
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"
    finally:
        conn.close()


def test_store_atomic_dedup_across_restart_and_snooze_resurface(tmp_path: Path) -> None:
    db_file = tmp_path / "proactive.db"
    store1 = ProactiveStore(db_file)
    ins1 = _insight("ins-1", fingerprint="fp-dup", state_hash="h1")
    ins2 = _insight("ins-2", fingerprint="fp-dup", state_hash="h1")
    assert store1.record_emission(ins1, NOW_MS, DAY) is True
    assert store1.record_emission(ins2, NOW_MS, DAY) is False
    store1.close()

    # Reopen after simulated restart
    store2 = ProactiveStore(db_file)
    try:
        ins3 = _insight("ins-3", fingerprint="fp-dup", state_hash="h1")
        assert store2.record_emission(ins3, NOW_MS + 1000, DAY) is False
        ok, reason = store2.can_reenter("fp-dup", "h1", NOW_MS + 1000)
        assert (ok, reason) == (False, "already_active")

        # Snooze for 60 minutes
        res = store2.record_feedback(
            "ins-1", "snoozed", now_ms=NOW_MS + 5000, snooze_minutes=60, local_hour=14
        )
        assert res is not None
        assert store2.can_reenter("fp-dup", "h1", NOW_MS + 30 * 60_000) == (False, "snoozed_active")
        assert store2.can_reenter("fp-dup", "h1", NOW_MS + 70 * 60_000) == (True, "snooze_expired")
        # Resurface after snooze expiry succeeds atomically
        assert store2.record_emission(
            _insight("ins-resurf", fingerprint="fp-dup", state_hash="h1"),
            NOW_MS + 70 * 60_000,
            DAY,
        ) is True
    finally:
        store2.close()


def test_store_beta_bernoulli_shrinkage_backoff_snooze_and_undo() -> None:
    store = ProactiveStore(":memory:")
    try:
        # Cold-start prior (2.0, 2.0) and conservative LCB
        alpha, beta, p_lcb, streak, backoff, muted = store.get_category_posterior(
            "mail_cat", "gmail"
        )
        expected_lcb = 0.5 - 0.15 * math.sqrt(4.0 / (16.0 * 5.0))
        assert alpha == pytest.approx(2.0)
        assert beta == pytest.approx(2.0)
        assert p_lcb == pytest.approx(expected_lcb, abs=1e-5)
        assert (streak, backoff, muted) == (0, 0, False)

        # Acted raises posterior for gmail and pulls up cold-start slack via hierarchical shrinkage
        for idx in range(3):
            ins = _insight(
                f"a-{idx}", category="mail_cat", fingerprint=f"f-a-{idx}", sources=("gmail",)
            )
            assert store.record_emission(ins, NOW_MS + idx * 1000, DAY)
            store.record_feedback(f"a-{idx}", "acted", now_ms=NOW_MS + idx * 1000 + 500)
        _, _, p_gmail, _, _, _ = store.get_category_posterior("mail_cat", "gmail")
        _, _, p_slack, _, _, _ = store.get_category_posterior("mail_cat", "slack")
        assert p_gmail > expected_lcb
        assert p_slack > expected_lcb

        # Exponential reject backoff (24h * 2^(r-1), capped at 2^5)
        for idx in range(6):
            ins = _insight(
                f"r-{idx}", category="rej_cat", fingerprint=f"f-r-{idx}", sources=("gmail",)
            )
            store.record_emission(ins, NOW_MS + idx * 1000, DAY)
            t_fb = NOW_MS + idx * 1000 + 500
            store.record_feedback(f"r-{idx}", "not_useful", now_ms=t_fb)
            _, _, _, r_streak, b_until, _ = store.get_category_posterior("rej_cat", "gmail")
            assert r_streak == idx + 1
            expected_delay = BACKOFF_BASE_MS * (2 ** min(idx, 5))
            assert b_until == t_fb + expected_delay

        # Snooze EWMA updates hourly cost without penalizing content alpha/beta
        ins_sn = _insight("sn-1", category="sn_cat", fingerprint="f-sn-1", sources=("gmail",))
        store.record_emission(ins_sn, NOW_MS, DAY)
        store.record_feedback("sn-1", "snoozed", now_ms=NOW_MS + 100, local_hour=15)
        assert store.hourly_snooze_cost(15) == pytest.approx(0.15 * 0.25)
        store.record_feedback("sn-1", "snoozed", now_ms=NOW_MS + 200, local_hour=15)
        assert store.hourly_snooze_cost(15) == pytest.approx(0.85 * (0.15 * 0.25) + 0.15 * 0.25)
        a_sn, b_sn, _, r_sn, _, _ = store.get_category_posterior("sn_cat", "gmail")
        assert (a_sn, b_sn, r_sn) == (2.0, 2.0, 0)

        # less_like_this mutes category and undo_feedback restores exact prior state
        ins_mute = _insight("m-1", category="mute_cat", fingerprint="f-m-1", sources=("gmail",))
        store.record_emission(ins_mute, NOW_MS, DAY)
        before = store.get_category_posterior("mute_cat", "gmail")
        store.record_feedback("m-1", "less_like_this", now_ms=NOW_MS + 500)
        assert "mute_cat" in store.muted_categories()
        assert store.get_category_posterior("mute_cat", "gmail")[5] is True

        undone = store.undo_feedback("m-1", now_ms=NOW_MS + 1000)
        assert undone is not None
        assert undone["undone_outcome"] == "less_like_this"
        assert "mute_cat" not in store.muted_categories()
        assert store.get_category_posterior("mute_cat", "gmail") == before

        # unmute_category clears mute directly
        store.record_feedback("m-1", "less_like_this", now_ms=NOW_MS + 1500)
        assert store.unmute_category("mute_cat") is True
        assert store.unmute_category("mute_cat") is False
    finally:
        store.close()


def test_store_ignored_expired_three_streak_and_queues() -> None:
    store = ProactiveStore(":memory:")
    try:
        for idx in range(3):
            ins = _insight(
                f"exp-{idx}",
                category="exp_cat",
                fingerprint=f"f-exp-{idx}",
                sources=("gmail",),
                expires_ms=NOW_MS + 1000 + idx * 1000,
            )
            store.record_emission(ins, NOW_MS + idx * 1000, DAY)
            expired = store.expire_stale_insights(NOW_MS + 1000 + idx * 1000)
            assert expired == 1
            _, _, _, r_streak, b_until, _ = store.get_category_posterior("exp_cat", "gmail")
            if idx < 2:
                assert r_streak == 0
                assert b_until == 0
            else:
                assert r_streak == 1
                assert b_until == NOW_MS + 3000 + BACKOFF_BASE_MS

        # Digest & deferred queues
        c1 = _cand(fingerprint="dig-1")
        store.record_digest(c1, "Summary one", NOW_MS)
        assert len(store.peek_digest_notes()) == 1
        taken = store.take_digest_notes()
        assert len(taken) == 1 and taken[0]["summary_text"] == "Summary one"
        assert store.peek_digest_notes() == []

        store.save_deferred(c1, NOW_MS + 5000, NOW_MS)
        assert store.has_ready_deferred(NOW_MS + 4000) is False
        assert store.has_ready_deferred(NOW_MS + 5000) is True
        assert store.pop_ready_deferred(NOW_MS + 5000) == ["dig-1"]
        assert store.has_ready_deferred(NOW_MS + 9000) is False

        summary = store.stats_summary(DAY)
        assert summary["emitted_today"] == 3
        assert len(store.list_recent()) == 3
    finally:
        store.close()


# ----------------------------------------------------------- Scoring & Gate


def test_scoring_bounded_feature_functions() -> None:
    imminent = _cand(event_time_utc=NOW + timedelta(minutes=30))
    passed = _cand(event_time_utc=NOW - timedelta(hours=1))
    assert timeliness_factor(imminent, NOW) == pytest.approx(1.35)
    assert timeliness_factor(passed, NOW) == pytest.approx(0.40)

    aging = _cand(origin_time_utc=NOW - timedelta(hours=36))
    assert 1.0 < timeliness_factor(aging, NOW) <= 1.20

    assert corroboration_multiplier(_cand(sources=("gmail",))) == 1.00
    assert corroboration_multiplier(_cand(sources=("gmail", "google_calendar"))) == 1.22
    assert corroboration_multiplier(_cand(sources=("a", "b", "c", "d"))) == 1.45

    assert salience_multiplier(_cand(salience_hints=(("vip", 0.5), ("x", 0.5)))) == 1.35
    assert salience_multiplier(_cand(salience_hints=(("low", -0.8),))) == 0.50

    store = ProactiveStore(":memory:")
    try:
        assert novelty_factor("cat_a", NOW_MS, store) == 1.0
        store.record_emission(_insight("n1", category="cat_a"), NOW_MS, DAY)
        assert novelty_factor("cat_a", NOW_MS, store) == pytest.approx(0.45, abs=0.01)
        assert novelty_factor("cat_a", NOW_MS + 12 * 3600_000, store) > 0.90
    finally:
        store.close()


def test_scoring_admissibility_quiet_hours_and_daily_caps() -> None:
    store = ProactiveStore(":memory:")
    try:
        cand = _cand(urgency="normal", origin_time_utc=NOW - timedelta(hours=24))
        assert evaluate_candidate(
            cand, store, GateContext(now_utc=NOW, level="off")
        ).mode == "silent"
        assert evaluate_candidate(
            cand, store, GateContext(now_utc=NOW, stop_held=True)
        ).mode == "silent"
        assert evaluate_candidate(
            cand, store, GateContext(now_utc=NOW, enabled_topics={"calendar"})
        ).mode == "silent"
        assert evaluate_candidate(
            _cand(actionability=0.0), store, GateContext(now_utc=NOW)
        ).mode == "silent"

        # Quiet hours defers normal, allows critical clash
        late_night = datetime(2026, 5, 11, 23, 0, tzinfo=UTC)
        q_dec = evaluate_candidate(cand, store, GateContext(now_utc=late_night))
        assert q_dec.mode == "defer_to_breakpoint"
        assert q_dec.defer_until_utc == datetime(2026, 5, 12, 8, 0, tzinfo=UTC)

        crit = _cand(
            category="schedule_overload_fragmentation",
            topic="calendar",
            urgency="critical",
            fingerprint="fp-crit",
            event_time_utc=late_night + timedelta(minutes=25),
        )
        assert evaluate_candidate(
            crit, store, GateContext(now_utc=late_night)
        ).mode == "emit_insight"

        # Daily cap: B_max=3 for important + 1 reserved critical slot
        for idx in range(3):
            store.record_emission(
                _insight(f"cap-{idx}", category=f"cat-{idx}", fingerprint=f"fp-cap-{idx}"),
                NOW_MS - (idx + 3) * 3600_000,
                DAY,
            )
        assert evaluate_candidate(
            _cand(category="fresh_cat", fingerprint="fp-4th"),
            store,
            GateContext(now_utc=NOW, level="important"),
        ).mode == "digest_note"
        # Critical still uses reserved slot!
        assert evaluate_candidate(
            _cand(
                category="schedule_overload_fragmentation",
                topic="calendar",
                urgency="critical",
                fingerprint="fp-crit-slot",
                event_time_utc=NOW + timedelta(minutes=20),
            ),
            store,
            GateContext(now_utc=NOW, level="important"),
        ).mode == "emit_insight"
        # Under "everything" (B_max=6), 4th normal insight still emits!
        fourth_cand = _cand(
            category="fresh_cat",
            fingerprint="fp-4th",
            origin_time_utc=NOW - timedelta(hours=24),
        )
        assert evaluate_candidate(
            fourth_cand, store, GateContext(now_utc=NOW, level="everything")
        ).mode == "emit_insight"
    finally:
        store.close()


def test_scoring_wait_value_busy_meeting_prep_silent_and_critical_override() -> None:
    store = ProactiveStore(":memory:")
    try:
        meeting_end = NOW + timedelta(minutes=30)
        busy_ev = CalendarEvent(
            event_id="busy-1",
            source="google_calendar",
            title="Current Meeting",
            start_utc=NOW - timedelta(minutes=15),
            end_utc=meeting_end,
        )
        ctx_busy = GateContext(now_utc=NOW, calendar_events=(busy_ev,))

        # Normal thread during 30m meeting defers to meeting end
        thread = _cand(origin_time_utc=NOW - timedelta(hours=24), fingerprint="fp-thread")
        dec_thread = evaluate_candidate(thread, store, ctx_busy)
        assert dec_thread.mode == "defer_to_breakpoint"
        assert dec_thread.defer_until_utc == meeting_end
        assert dec_thread.wait_value > 0.0

        # Prep-eligible upcoming meeting during current busy meeting routes to prepare_silent
        prep = _cand(
            category="imminent_meeting_prep_gap",
            topic="calendar",
            fingerprint="fp-prep",
            event_time_utc=NOW + timedelta(minutes=70),
            prep_eligible=True,
        )
        dec_prep = evaluate_candidate(prep, store, ctx_busy)
        assert dec_prep.mode == "prepare_silent"
        assert dec_prep.defer_until_utc == meeting_end

        # Critical clash starting in 20m (before 60m meeting ends) emits immediately!
        long_meeting = CalendarEvent(
            event_id="busy-2",
            source="google_calendar",
            title="Long Meeting",
            start_utc=NOW - timedelta(minutes=10),
            end_utc=NOW + timedelta(minutes=60),
        )
        crit = _cand(
            category="schedule_overload_fragmentation",
            topic="calendar",
            urgency="critical",
            fingerprint="fp-clash-now",
            event_time_utc=NOW + timedelta(minutes=20),
            salience_hints=(("hard_clash", 0.2),),
        )
        dec_crit = evaluate_candidate(
            crit, store, GateContext(now_utc=NOW, calendar_events=(long_meeting,))
        )
        assert dec_crit.mode == "emit_insight"
        assert dec_crit.wait_value == 0.0
    finally:
        store.close()


def test_select_cycle_decisions_enforces_category_and_cycle_caps() -> None:
    store = ProactiveStore(":memory:")
    try:
        c1 = _cand(
            category="schedule_overload_fragmentation",
            topic="calendar",
            urgency="critical",
            fingerprint="fp-1",
            event_time_utc=NOW + timedelta(minutes=20),
        )
        c2 = _cand(
            category="schedule_overload_fragmentation",
            topic="calendar",
            urgency="high",
            fingerprint="fp-2",
            event_time_utc=NOW + timedelta(hours=2),
        )
        c3 = _cand(
            category="unanswered_high_signal_thread",
            topic="mail",
            urgency="high",
            fingerprint="fp-3",
            origin_time_utc=NOW - timedelta(hours=30),
            salience_hints=(("vip", 0.25),),
        )
        c4 = _cand(
            category="dev_workstream_blocker",
            topic="agents",
            urgency="high",
            fingerprint="fp-4",
            origin_time_utc=NOW - timedelta(hours=12),
            sources=("github", "gmail"),
        )
        decisions = select_cycle_decisions(
            [c4, c2, c3, c1], store, GateContext(now_utc=NOW), max_emit_per_cycle=2
        )
        emitted = [c for c, d in decisions if d.mode == "emit_insight"]
        assert len(emitted) == 2
        assert len({c.category for c in emitted}) == 2
        assert emitted[0].fingerprint == "fp-1"
        by_fp = {c.fingerprint: d for c, d in decisions}
        assert by_fp["fp-2"].reason == "category_cycle_cap"
        assert by_fp["fp-4"].mode != "emit_insight"
    finally:
        store.close()
