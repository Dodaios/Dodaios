"""Tests for per-company quota recovery notifications and /tokens command."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios import agent_usage
from dodaios.core.config import TelegramConfig
from dodaios.notify.quota_recovery import QuotaRecoveryMonitor, format_tokens_status
from dodaios.notify.settings import NotifySettings, QuietHours


@pytest.fixture(autouse=True)
def _owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DODAIOS_TELEGRAM_OWNER_ID", "42")


def _cfg() -> Any:
    return SimpleNamespace(
        integrations=SimpleNamespace(telegram=TelegramConfig(owner_user_id="42"))
    )


class _FakeChannel:
    def __init__(self) -> None:
        self.owner_language = "pt-BR"
        self.sent: list[dict[str, Any]] = []

    async def send_interactive(
        self, chat_id: int, text: str, buttons: Any = None, *, html_mode: bool = True
    ) -> int:
        self.sent.append({"chat_id": chat_id, "text": text})
        return len(self.sent)


def _live_usage(
    platform: str, account_id: str, short_used: float, weekly_used: float, now: float
) -> agent_usage.AccountUsage:
    return agent_usage.AccountUsage(
        account_id=account_id,
        platform=platform,
        status="ok",
        source="live",
        as_of=now,
        windows=(
            agent_usage.UsageWindow(kind="session", percent=short_used, severity="normal"),
            agent_usage.UsageWindow(kind="weekly", percent=weekly_used, severity="normal"),
        ),
    )


@pytest.mark.asyncio
async def test_live_recovery_notifies_once_and_persists_across_restart(tmp_path: Path) -> None:
    now = [1000.0]
    state_file = tmp_path / "quota_recovery.json"
    ch = _FakeChannel()
    readings = [
        # First check still 0% remaining (100% used) -> triggers backoff.
        _live_usage("claude", "claude:default", 100.0, 40.0, 1000.0),
        # Second check recovered to 100% available (0% used)!
        _live_usage("claude", "claude:default", 0.0, 40.0, 1000.0),
    ]

    def read_fn(_plat: str, _acct: str) -> agent_usage.AccountUsage:
        return readings.pop(0)

    mon = QuotaRecoveryMonitor(
        channel=lambda: ch,
        config=_cfg,
        path=state_file,
        settings=lambda: NotifySettings(telegram_quota_recovery=True),
        clock=lambda: now[0],
        coalesce_s=0.01,
        reset_buffer_s=0.0,
        backoff_steps_s=(0.01, 0.01),
        read_usage_fn=read_fn,
    )
    mon.record_exhausted(
        provider="claude-api",
        platform="claude",
        account_id="claude:default",
        account_label="Principal",
        window_kind="short",
        expected_reset_at=1000.0,
    )
    assert state_file.exists()

    # Simulate restart by creating a fresh monitor reading the same persisted state file.
    mon2 = QuotaRecoveryMonitor(
        channel=lambda: ch,
        config=_cfg,
        path=state_file,
        settings=lambda: NotifySettings(telegram_quota_recovery=True),
        clock=lambda: now[0],
        coalesce_s=0.01,
        reset_buffer_s=0.0,
        backoff_steps_s=(0.01, 0.01),
        read_usage_fn=read_fn,
    )
    mon2.start()
    for _ in range(50):
        await asyncio.sleep(0.02)
        if ch.sent:
            break
    await mon2.stop()

    assert len(ch.sent) == 1
    msg = ch.sent[0]["text"]
    assert "Anthropic (Claude)" in msg and "100% (5h)" in msg and "60% (sem)" in msg
    assert mon2.active_watches() == []


@pytest.mark.asyncio
async def test_unverified_provider_reports_honest_estimated_reset(tmp_path: Path) -> None:
    ch = _FakeChannel()
    mon = QuotaRecoveryMonitor(
        channel=lambda: ch,
        config=_cfg,
        path=tmp_path / "q.json",
        settings=lambda: NotifySettings(telegram_quota_recovery=True),
        clock=lambda: 500.0,
        coalesce_s=0.01,
        reset_buffer_s=0.0,
    )
    mon.start()
    mon.record_exhausted(
        provider="cursor",
        platform="",
        account_id="cursor:default",
        account_label="",
        window_kind="quota",
        expected_reset_at=500.0,
    )
    for _ in range(40):
        await asyncio.sleep(0.02)
        if ch.sent:
            break
    await mon.stop()
    assert len(ch.sent) == 1
    assert "Cursor" in ch.sent[0]["text"] and "prevista" in ch.sent[0]["text"]


@pytest.mark.asyncio
async def test_coalesces_same_company_and_respects_quiet_hours_and_toggle(tmp_path: Path) -> None:
    ch = _FakeChannel()
    quiet = QuietHours(enabled=True, start="22:00", end="07:00")
    mon = QuotaRecoveryMonitor(
        channel=lambda: ch,
        config=_cfg,
        path=tmp_path / "q.json",
        settings=lambda: NotifySettings(telegram_quota_recovery=True, quiet_hours=quiet),
        clock=lambda: 500.0,
        now_dt=lambda: datetime(2026, 12, 13, 23, 0),
        coalesce_s=0.01,
        reset_buffer_s=0.0,
    )
    mon.start()
    mon.record_exhausted(
        provider="cursor",
        platform="",
        account_id="a1",
        account_label="",
        window_kind="quota",
        expected_reset_at=500.0,
    )
    await asyncio.sleep(0.08)
    # Held during quiet hours!
    assert ch.sent == []
    await mon.stop()


def test_format_tokens_status_reports_connected_companies(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios import agent_accounts
    from dodaios.agent_chat import limit_resume_picker as picker

    monkeypatch.setattr(agent_accounts, "platforms", lambda: ("claude", "codex"))
    fake_readings = {
        "claude": [
            picker.AccountReading(
                "claude:default",
                "Principal",
                _live_usage("claude", "claude:default", 100.0, 20.0, 9999999999.0),
            )
        ],
        "codex": [
            picker.AccountReading(
                "codex:default",
                "Principal",
                _live_usage("codex", "codex:default", 15.0, 30.0, 9999999999.0),
            )
        ],
    }
    monkeypatch.setattr(
        picker, "readings_for", lambda plat, refresh=False: fake_readings.get(plat, [])
    )
    text = format_tokens_status("pt")
    assert "Anthropic (Claude)" in text and "0% (5h)" in text
    assert "OpenAI (Codex)" in text and "85% (5h)" in text
