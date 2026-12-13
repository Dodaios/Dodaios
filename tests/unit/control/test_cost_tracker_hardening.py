"""Regression tests for CostTracker rollover/rollback, turn_pause FIFO, and CI ratchet safety."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest

from dodaios.control.cost import BudgetConfig, CostMeter
from dodaios.core.protocols import CostRecord
from scripts.ci import ratchet_tests


def test_cost_tracker_resets_daily_total_across_midnight(tmp_path: Path) -> None:
    day = ["2026-12-06"]
    tracker = CostMeter(
        BudgetConfig(enabled=True, per_task_eur=10.0, per_day_eur=2.0, eur_per_usd=1.0),
        db_path=tmp_path / "jarvis.db",
        cooldown_path=tmp_path / "cooldown.json",
        today_date=lambda: day[0],
    )
    tid = uuid4()
    tracker.start(tid, "openai", "gpt-5")
    tracker.add(
        CostRecord(
            trace_id=tid,
            provider="openai",
            model="gpt-5",
            tokens_in=10,
            tokens_out=5,
            tokens_cache_hit=0,
            usd=1.5,
            timestamp_ns=1,
        )
    )
    assert tracker.total_today() == pytest.approx(1.5)

    day[0] = "2026-12-07"
    assert tracker.total_today() == pytest.approx(0.0)
    tracker.add(
        CostRecord(
            trace_id=tid,
            provider="openai",
            model="gpt-5",
            tokens_in=10,
            tokens_out=5,
            tokens_cache_hit=0,
            usd=0.4,
            timestamp_ns=2,
        )
    )
    assert tracker.total_today() == pytest.approx(0.4)


def test_cost_tracker_preserves_buffer_when_sqlite_flush_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tracker = CostMeter(
        BudgetConfig(enabled=True, per_task_eur=10.0, per_day_eur=10.0, eur_per_usd=1.0),
        db_path=tmp_path / "jarvis.db",
        cooldown_path=tmp_path / "cooldown.json",
        today_date=lambda: "2026-12-06",
    )
    tid = uuid4()
    tracker.start(tid, "openai", "gpt-5")
    tracker.add(
        CostRecord(
            trace_id=tid,
            provider="openai",
            model="gpt-5",
            tokens_in=10,
            tokens_out=5,
            tokens_cache_hit=0,
            usd=0.75,
            timestamp_ns=1,
        )
    )

    def _boom() -> sqlite3.Connection:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(tracker, "_connect", _boom)
    with pytest.raises(sqlite3.OperationalError):
        tracker._flush_ledger()
    assert len(tracker._ledger_buffer) == 1
    agg = next(iter(tracker._ledger_buffer.values()))
    assert agg["cost_usd"] == pytest.approx(0.75)


def test_ratchet_check_never_waives_pytest_internal(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"known_failures": ["pytest::internal"]}), encoding="utf-8")
    report = tmp_path / "report.json"
    report.write_text(
        json.dumps(
            {
                "files": 1,
                "counts": {"tests": 1, "passed": 0, "failed": 1, "skipped": 0},
                "failed_ids": ["pytest::internal"],
                "flaky_files": [],
            }
        ),
        encoding="utf-8",
    )
    rc = ratchet_tests.main(["check", "--baseline", str(baseline), str(report)])
    assert rc == 1
