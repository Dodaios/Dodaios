"""Regression tests for workflow cron timezone, logging, and Telegram parse_mode."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import aiosqlite
import pytest

from dodaios.core.bus import EventBus
from dodaios.workflows.runner import WorkflowRunner
from dodaios.workflows.scheduler import WorkflowScheduler, _compute_next_cron_ns
from dodaios.workflows.schema import CronTrigger, SpeakStep, TelegramSendStep, WorkflowDef
from dodaios.workflows.store import WorkflowStore


@pytest.mark.asyncio
async def test_store_persists_cron_timezone_and_migrates_legacy_db(tmp_path: Path) -> None:
    """#17.8: CronTrigger.timezone persists and legacy DBs without cron_timezone migrate cleanly."""
    db_path = tmp_path / "legacy_wf.sqlite"
    # Build a legacy table without cron_timezone first.
    async with aiosqlite.connect(db_path) as conn:
        await conn.execute(
            """
            CREATE TABLE workflows (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                def_json TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at_ns INTEGER NOT NULL,
                created_by TEXT NOT NULL DEFAULT 'user',
                trigger_type TEXT NOT NULL,
                cron_expression TEXT,
                last_run_at_ns INTEGER,
                last_run_state TEXT,
                next_run_at_ns INTEGER
            )
            """
        )
        await conn.commit()

    async with WorkflowStore(db_path) as store:
        wf = WorkflowDef(
            name="NY Standup",
            trigger=CronTrigger(expression="0 9 * * *", timezone="America/New_York"),
            steps=(SpeakStep(text="Standup"),),
        )
        wid = await store.upsert_workflow(wf)
        row = await store.get_workflow(wid)
        assert row is not None
        assert row["cron_timezone"] == "America/New_York"
        loaded = await store.get_def(wid)
        assert loaded is not None
        assert isinstance(loaded.trigger, CronTrigger)
        assert loaded.trigger.timezone == "America/New_York"


def test_compute_next_cron_ns_respects_iana_timezone_and_logs_invalid(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """#17.8: cron evaluation uses ZoneInfo when timezone != 'local' and logs errors."""
    # Fixed instant: 2026-01-15 00:00:00 UTC (winter: NY is UTC-5, Tokyo is UTC+9).
    base_ns = int(datetime(2026, 1, 15, 0, 0, tzinfo=UTC).timestamp() * 1e9)

    ny_ns = _compute_next_cron_ns("0 9 * * *", base_ns, "America/New_York")
    tokyo_ns = _compute_next_cron_ns("0 9 * * *", base_ns, "Asia/Tokyo")
    assert ny_ns is not None and tokyo_ns is not None

    ny_dt = datetime.fromtimestamp(ny_ns / 1e9, tz=ZoneInfo("America/New_York"))
    tokyo_dt = datetime.fromtimestamp(tokyo_ns / 1e9, tz=ZoneInfo("Asia/Tokyo"))
    assert (ny_dt.hour, ny_dt.minute) == (9, 0)
    assert (tokyo_dt.hour, tokyo_dt.minute) == (9, 0)
    # 09:00 NY = 14:00 UTC; 09:00 Tokyo = 00:00 UTC next day (00:00 UTC is already 09:00 Tokyo).
    assert datetime.fromtimestamp(ny_ns / 1e9, tz=UTC).hour == 14
    assert ny_ns != tokyo_ns

    with caplog.at_level(logging.WARNING, logger="dodaios.workflows.scheduler"):
        assert _compute_next_cron_ns("not a cron", base_ns, "UTC") is None
        assert _compute_next_cron_ns("0 9 * * *", base_ns, "Mars/Olympus_Mons") is None
    assert len(caplog.records) >= 2


@pytest.mark.asyncio
async def test_scheduler_tick_uses_persisted_cron_timezone(tmp_path: Path) -> None:
    """#17.8: WorkflowScheduler._tick passes stored cron_timezone when computing next_run_at_ns."""
    async with WorkflowStore(tmp_path / "wf.sqlite") as store:
        wf = WorkflowDef(
            name="Tokyo 09:00",
            trigger=CronTrigger(expression="0 9 * * *", timezone="Asia/Tokyo"),
            steps=(SpeakStep(text="hi"),),
        )
        wid = await store.upsert_workflow(wf)
        sched = WorkflowScheduler(store=store, runner=SimpleNamespace(), bus=EventBus())  # type: ignore[arg-type]
        await sched._tick()
        row = await store.get_workflow(wid)
        assert row is not None and row["next_run_at_ns"] is not None
        nxt = datetime.fromtimestamp(row["next_run_at_ns"] / 1e9, tz=ZoneInfo("Asia/Tokyo"))
        assert (nxt.hour, nxt.minute) == (9, 0)


@pytest.mark.asyncio
async def test_store_get_def_logs_corrupt_def_json(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """#17.15: WorkflowStore.get_def logs Pydantic/JSON failures instead of silently returning."""
    async with WorkflowStore(tmp_path / "wf.sqlite") as store:
        conn = store._require_conn()
        await conn.execute(
            "INSERT INTO workflows (id, name, def_json, created_at_ns, trigger_type) "
            "VALUES ('bad-1', 'Bad', '{not-json', 1, 'manual')"
        )
        with caplog.at_level(logging.WARNING, logger="dodaios.workflows.store"):
            assert await store.get_def("bad-1") is None
        assert any("bad-1" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_telegram_send_honors_config_parse_mode_when_step_chat_id_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#17.15: _run_telegram_send reads config parse_mode even when step.chat_id is set."""
    sent_payloads: list[dict[str, Any]] = []

    class _FakeResp:
        status_code = 200
        text = '{"ok": true}'

        def json(self) -> dict[str, Any]:
            return {"ok": True, "result": {"message_id": 7}}

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a: object) -> bool:
            return False

        async def post(self, url: str, json: dict[str, Any]) -> _FakeResp:
            sent_payloads.append(dict(json))
            return _FakeResp()

    monkeypatch.setattr("dodaios.core.config.get_secret", lambda *_a, **_kw: "bot-token")
    monkeypatch.setattr(
        "dodaios.core.config.load_config",
        lambda: SimpleNamespace(
            integrations=SimpleNamespace(
                telegram=SimpleNamespace(chat_id="999", parse_mode="HTML")
            )
        ),
    )
    monkeypatch.setattr("httpx.AsyncClient", lambda **_kw: _FakeClient())

    async with WorkflowStore(tmp_path / "wf.sqlite") as store:
        runner = WorkflowRunner(store=store, bus=EventBus())
        step = TelegramSendStep(text="<b>Hello</b>", chat_id="12345")
        await runner._run_telegram_send(step, {}, {})
    assert len(sent_payloads) == 1
    assert sent_payloads[0]["chat_id"] == "12345"
    assert sent_payloads[0]["parse_mode"] == "HTML"
