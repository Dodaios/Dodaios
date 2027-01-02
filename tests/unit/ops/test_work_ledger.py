"""Unit tests for ``dodaios.ops.work_ledger`` (Lote 14.1)."""

from __future__ import annotations

from dodaios.ops.work_ledger import ATTENTION_STATES, WorkLedger


def test_ledger_orders_attention_before_running_then_newest() -> None:
    ledger = WorkLedger.from_sources(
        missions=lambda: [
            {"id": "m-done", "title": "Finished task", "state": "completed", "updated_ms": 500},
            {"id": "m-run", "title": "Running old", "state": "running", "updated_ms": 100},
            {"id": "m-run-new", "title": "Running new", "state": "running", "updated_ms": 400},
            {"id": "m-wait", "title": "Needs decision", "state": "needs_input", "updated_ms": 50},
            {
                "id": "m-cap",
                "title": "Quota parked",
                "state": "waiting_capacity",
                "updated_ms": 999,
            },
        ],
        workflows=lambda: [
            {"id": "wf-1", "title": "Daily digest", "state": "scheduled", "updated_ms": 200},
        ],
    )

    entries = ledger.entries()
    ids = [entry.ref_id for entry in entries]
    assert ids[:2] == ["m-wait", "m-cap"]
    assert ids[2:4] == ["m-run-new", "m-run"]
    assert ids[-1] == "m-done"
    assert [e.ref_id for e in ledger.needs_attention()] == ["m-wait", "m-cap"]
    assert set(ATTENTION_STATES) >= {"needs_input", "waiting_capacity", "blocked", "failed"}


def test_ledger_survives_broken_source_and_renders_deterministic_briefing() -> None:
    def _boom() -> list[dict]:
        raise RuntimeError("store temporarily offline")

    ledger = WorkLedger.from_sources(
        missions=_boom,
        workflows=lambda: [
            {"id": "wf-1", "title": "Backup", "state": "queued", "detail": "02:00 UTC"},
            {"id": "", "title": "missing id should be skipped"},
        ],
    )
    assert ledger.counts() == {"queued": 1}
    brief1 = ledger.daily_briefing()
    brief2 = ledger.daily_briefing()
    assert brief1 == brief2
    assert "Daily briefing" in brief1
    assert "1 open item(s): queued" in brief1 or "1 open item(s): 1 queued" in brief1
    assert "Needs you (0)" in brief1
    assert "Queued (1)" in brief1
    assert "Backup (queued) — 02:00 UTC" in brief1


def test_empty_ledger_briefing_is_explicit() -> None:
    ledger = WorkLedger.from_sources(missions=lambda: [])
    brief = ledger.daily_briefing()
    assert "Nothing on the ledger." in brief
    assert "Needs you (0)" in brief
