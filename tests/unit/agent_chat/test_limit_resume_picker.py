"""The picker's pure rules: best account, honest readings, billing, spent rows."""

from __future__ import annotations

from dodaios.agent_chat import limit_resume_picker as picker
from dodaios.agent_usage import AccountUsage, UsageWindow

NOW = 1_800_000_000.0


def _win(kind: str, used: float, *, minutes: int | None = None, resets: str = "2027-01-15T15:00:00Z"):
    return UsageWindow(
        kind=kind, percent=used, severity="normal", resets_at=resets, window_minutes=minutes
    )


def _usage(account: str, *windows: UsageWindow, status: str = "ok", source: str = "live",
           as_of: float | None = NOW) -> AccountUsage:
    return AccountUsage(
        account_id=account, platform="codex", status=status, windows=tuple(windows),
        source=source, as_of=as_of,
    )


def _reading(account: str, usage: AccountUsage | None, label: str = "") -> picker.AccountReading:
    return picker.AccountReading(account_id=account, label=label or account, usage=usage)


def test_short_and_weekly_left_are_read_from_the_windows() -> None:
    usage = _usage("a", _win("session", 40, minutes=300), _win("weekly", 70, minutes=10080))
    short = picker.window_left(usage, "short")
    weekly = picker.window_left(usage, "weekly")
    assert short is not None and short.left_pct == 60 and short.resets_at == "2027-01-15T15:00:00Z"
    assert weekly is not None and weekly.left_pct == 30


def test_a_daily_other_window_counts_as_the_short_window() -> None:
    usage = _usage("a", _win("other", 10, minutes=24 * 60), _win("weekly", 20, minutes=10080))
    short = picker.window_left(usage, "short")
    assert short is not None and short.left_pct == 90


def test_best_account_prefers_most_short_allowance_then_weekly_then_order() -> None:
    a = _reading("a", _usage("a", _win("session", 80), _win("weekly", 10)))
    b = _reading("b", _usage("b", _win("session", 20), _win("weekly", 90)))
    c = _reading("c", _usage("c", _win("session", 20), _win("weekly", 50)))
    best, extra = picker.best_account([a, b, c])
    assert best is not None and best.account_id == "c"  # 80 left each for b and c; c has more weekly left
    assert extra == 2


def test_a_known_short_reading_outranks_an_unknown_one() -> None:
    known = _reading("known", _usage("known", _win("session", 95)))
    unknown = _reading("unknown", None)
    best, _ = picker.best_account([unknown, known])
    assert best is not None and best.account_id == "known"


def test_equal_accounts_keep_a_stable_order() -> None:
    first = _reading("a", _usage("a", _win("session", 50), _win("weekly", 50)))
    second = _reading("b", _usage("b", _win("session", 50), _win("weekly", 50)))
    best, _ = picker.best_account([first, second])
    assert best is not None and best.account_id == "a"


def test_a_spent_account_is_never_best_when_another_can_run() -> None:
    spent = _reading("spent", _usage("spent", _win("session", 100), _win("weekly", 10)))
    ok = _reading("ok", _usage("ok", _win("session", 90), _win("weekly", 90)))
    best, _ = picker.best_account([spent, ok])
    assert best is not None and best.account_id == "ok"


def test_signed_out_accounts_are_not_candidates() -> None:
    out = _reading("out", _usage("out", status="signed_out"))
    best, extra = picker.best_account([out])
    assert best is None and extra == 0


def test_reading_state_never_calls_a_stale_reading_live() -> None:
    fresh = _usage("a", _win("session", 10), as_of=NOW - 5)
    old = _usage("a", _win("session", 10), as_of=NOW - 600)
    cached = _usage("a", _win("session", 10), source="cached", as_of=NOW - 5)
    assert picker.reading_state(fresh, now=NOW) == "live"
    assert picker.reading_state(old, now=NOW) == "cached"
    assert picker.reading_state(cached, now=NOW) == "cached"
    assert picker.reading_state(_usage("a", status="unsupported"), now=NOW) == "not_reported"
    assert picker.reading_state(_usage("a", status="unavailable"), now=NOW) == "unavailable"
    assert picker.reading_state(None, now=NOW) == "unavailable"


def test_spent_means_an_unscoped_window_is_fully_used() -> None:
    assert picker.is_spent(_usage("a", _win("session", 100)))
    assert picker.is_spent(_usage("a", _win("weekly", 100)))
    assert not picker.is_spent(_usage("a", _win("session", 99)))
    assert not picker.is_spent(_usage("a", _win("weekly_scoped", 100)))
    assert not picker.is_spent(None)


def test_a_row_shows_the_best_account_numbers_and_the_extra_count() -> None:
    row = picker.build_row(
        provider="codex", label="Codex", runner="codex-cli", agent="codex",
        keyless=False, readings=[
            _reading("a", _usage("a", _win("session", 40, minutes=300), _win("weekly", 70))),
            _reading("b", _usage("b", _win("session", 90, minutes=300))),
        ], now=NOW,
    )
    assert row["provider"] == "codex" and row["billing"] == "plan"
    assert row["account_id"] == "a" and row["extra_accounts"] == 1
    assert row["short"]["left_pct"] == 60 and row["weekly"]["left_pct"] == 30
    assert row["reading"] == "live" and row["spent"] is False and row["pickable"] is True


def test_a_row_with_every_account_spent_is_not_pickable() -> None:
    row = picker.build_row(
        provider="codex", label="Codex", runner="codex-cli", agent="codex",
        keyless=False, readings=[_reading("a", _usage("a", _win("weekly", 100)))], now=NOW,
    )
    assert row["spent"] is True and row["pickable"] is False


def test_an_unreadable_provider_is_pickable_and_invents_no_percentage() -> None:
    row = picker.build_row(
        provider="grok", label="Grok", runner="grok-cli", agent="grok-build",
        keyless=False, readings=[_reading("a", _usage("a", status="unsupported"))], now=NOW,
    )
    assert row["reading"] == "not_reported" and row["pickable"] is True
    assert row["short"] is None and row["weekly"] is None


def test_a_metered_row_shows_a_rate_and_no_allowance(monkeypatch) -> None:
    monkeypatch.setattr(picker, "_rates", lambda model: (3.0, 15.0))
    row = picker.build_row(
        provider="claude-api", label="Claude API", runner="claude-api", agent="",
        keyless=False, readings=[], now=NOW, default_model="claude-sonnet-5-5",
    )
    assert row["billing"] == "metered" and row["rate"] == {"input": 3.0, "output": 15.0}
    assert row["short"] is None and row["weekly"] is None and row["pickable"] is True


def test_rows_are_ordered_live_then_cached_then_unread_and_spent_last() -> None:
    def row(pid: str, reading: str, spent: bool = False) -> dict:
        return {"provider": pid, "reading": reading, "spent": spent, "billing": "plan"}

    ordered = picker.order_rows(
        [row("none", "unavailable"), row("cached", "cached"), row("spent", "live", True),
         row("live", "live")]
    )
    assert [r["provider"] for r in ordered] == ["live", "cached", "none", "spent"]


def test_other_account_of_the_spent_provider_needs_usable_allowance() -> None:
    current = _reading("cur", _usage("cur", _win("session", 100)))
    spare = _reading("spare", _usage("spare", _win("session", 30), _win("weekly", 40)))
    other = picker.other_account(current_id="cur", readings=[current, spare])
    assert other is not None and other.account_id == "spare"
    none = picker.other_account(
        current_id="cur", readings=[current, _reading("full", _usage("full", _win("weekly", 100)))]
    )
    assert none is None
