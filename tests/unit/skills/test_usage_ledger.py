"""Unit tests for the local SQLite WAL skill usage ledger and GET /api/skills/usage."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.skills.runner import SkillRunner
from dodaios.skills.schema import Skill, SkillFrontmatter, SkillRiskPolicy
from dodaios.skills.usage_ledger import SkillUsageLedger, set_usage_ledger
from dodaios.ui.web.skills_routes import router as skills_router


def test_ledger_wal_mode_summary_and_retention(tmp_path: Path) -> None:
    db_path = tmp_path / "skill_usage.db"
    ledger = SkillUsageLedger(db_path, max_rows=5, retention_days=30)
    now_ms = int(time.time() * 1000)
    day_ms = 86_400_000

    # Record recent + stale rows.
    ledger.record(
        "daily-brief", surface="voice", outcome="ok", duration_ms=120, ts_ms=now_ms - 1000
    )
    ledger.record("daily-brief", surface="chat", outcome="ok", duration_ms=180, ts_ms=now_ms - 500)
    ledger.record(
        "daily-brief", surface="chat", outcome="error", duration_ms=90, ts_ms=now_ms - 200
    )
    ledger.record(
        "deploy-check", surface="manual", outcome="denied", duration_ms=15, ts_ms=now_ms - 100
    )
    ledger.record(
        "old-skill", surface="voice", outcome="ok", duration_ms=50, ts_ms=now_ms - 45 * day_ms
    )

    # Verify WAL journal mode is active on disk.
    with sqlite3.connect(str(db_path)) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"

    summary = ledger.summary(days=30, now_ms=now_ms)
    assert summary["days"] == 30
    assert summary["total_invocations"] == 4
    assert summary["unique_skills"] == 2
    assert summary["outcomes"] == {"ok": 2, "error": 1, "denied": 1}

    by_name = {row["skill_name"]: row for row in summary["skills"]}
    assert by_name["daily-brief"]["invocations"] == 3
    assert by_name["daily-brief"]["ok_count"] == 2
    assert by_name["daily-brief"]["error_count"] == 1
    assert by_name["daily-brief"]["success_rate"] == pytest.approx(0.6667, abs=1e-4)
    assert by_name["daily-brief"]["avg_duration_ms"] == pytest.approx(130.0)
    assert by_name["daily-brief"]["surfaces"] == ["chat", "voice"]
    assert "old-skill" not in by_name

    # Retention pruning removes rows older than retention_days and enforces max_rows.
    removed = ledger.prune(now_ms=now_ms)
    assert removed == 1
    for i in range(6):
        ledger.record("burst-skill", surface="cron", outcome="ok", duration_ms=10, ts_ms=now_ms + i)
    ledger.prune(now_ms=now_ms + 10)
    assert len(ledger.recent(limit=50)) == 5
    ledger.close()


@pytest.mark.asyncio
async def test_skill_runner_records_usage_on_run_and_render(tmp_path: Path) -> None:
    ledger = SkillUsageLedger(tmp_path / "runner_usage.db")
    set_usage_ledger(ledger)
    try:
        runner = SkillRunner(registry=None)
        skill = Skill(
            path=tmp_path / "hello-skill" / "SKILL.md",
            frontmatter=SkillFrontmatter(
                name="hello-skill",
                description="Greets the user.",
                risk_policy=SkillRiskPolicy(default_tier="safe"),
            ),
            body="Hello {{ user_name or 'world' }}!",
        )
        res = await runner.run(skill, args={"_trigger": "voice"})
        assert res.success is True

        rendered = runner.render_instructions(skill, args={"_trigger": "brain"})
        assert "Hello" in rendered

        summary = ledger.summary(days=7)
        assert summary["total_invocations"] == 2
        assert summary["outcomes"]["ok"] == 1
        assert summary["outcomes"]["rendered"] == 1
        assert summary["skills"][0]["skill_name"] == "hello-skill"
        assert summary["skills"][0]["surfaces"] == ["brain", "voice"]
    finally:
        ledger.close()
        set_usage_ledger(None)


def test_get_skills_usage_route(tmp_path: Path) -> None:
    ledger = SkillUsageLedger(tmp_path / "route_usage.db")
    set_usage_ledger(ledger)
    try:
        ledger.record("calendar-brief", surface="voice", outcome="ok", duration_ms=42)
        app = FastAPI()
        app.include_router(skills_router)
        client = TestClient(app)

        resp = client.get("/api/skills/usage", params={"days": 14, "limit": 10})
        assert resp.status_code == 200
        body = resp.json()
        assert body["days"] == 14
        assert body["total_invocations"] == 1
        assert body["skills"][0]["skill_name"] == "calendar-brief"

        bad = client.get("/api/skills/usage", params={"days": 0})
        assert bad.status_code == 400
    finally:
        ledger.close()
        set_usage_ledger(None)
