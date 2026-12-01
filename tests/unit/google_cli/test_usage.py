"""``agy -p /usage`` parsing and the read-only Gemini row."""

from __future__ import annotations

import pytest

from dodaios.google_cli import usage as gusage

#: Captured from a real ``agy -p /usage`` run (agy 1.x, Windows, 2026-11-30).
REAL_TABLE = (
    "Gemini Models\tWeekly Limit Remaining\t100%\t2026-12-07T21:17:09Z\n"
    "Gemini Models\tFive Hour Limit Remaining\t100%\t2026-12-01T02:17:09Z\n"
    "Claude and GPT models\tWeekly Limit Remaining\t78%\t2026-12-07T23:55:53Z\n"
    "Claude and GPT models\tFive Hour Limit Remaining\t56%\t2026-12-01T04:55:53Z\n"
)


@pytest.fixture(autouse=True)
def _fresh_cache() -> None:
    gusage.clear_cache()


def test_table_rows_are_read_with_remaining_percent_and_reset() -> None:
    rows = gusage.parse_usage_table(REAL_TABLE)
    assert len(rows) == 4
    assert rows[0] == {
        "group": "Gemini Models",
        "label": "Weekly Limit Remaining",
        "remaining": 100.0,
        "resets_at": "2026-12-07T21:17:09Z",
    }


def test_text_that_is_not_the_table_yields_no_rows() -> None:
    assert gusage.parse_usage_table("Please sign in\nusage: agy [flags]\n") == []
    assert gusage.parse_usage_table("a\tb\tnot-a-percent\tc\n") == []


def test_windows_report_used_not_remaining_and_split_the_groups() -> None:
    windows = gusage.windows_from_table(REAL_TABLE)
    by_key = {(w.kind, w.scope_label or w.raw_label): w for w in windows}
    gemini_week = by_key[("weekly", None)]
    assert gemini_week.percent == 0.0
    assert gemini_week.window_minutes == 7 * 24 * 60
    assert by_key[("session", None)].window_minutes == 300
    other_week = by_key[("weekly_scoped", "Claude and GPT models")]
    assert other_week.percent == pytest.approx(22.0)
    other_session = by_key[("other", "Claude and GPT models · 5 h")]
    assert other_session.percent == pytest.approx(44.0)
    # The Gemini plan's own weekly limit is the headline: it comes first.
    assert windows[0].kind == "weekly" and windows[0].scope_label is None


def test_a_row_with_an_unknown_window_is_dropped_not_guessed() -> None:
    table = "Gemini Models\tMonthly Mystery Remaining\t50%\t2026-12-07T21:17:09Z\n"
    assert gusage.windows_from_table(table) == ()


def test_the_cli_is_spawned_once_per_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_run(argv: list[str]) -> str:
        calls.append(argv)
        return REAL_TABLE

    monkeypatch.setattr(gusage, "_run_usage", fake_run)
    monkeypatch.setattr(
        "dodaios.google_cli.resolver.resolve_google_cli",
        lambda: type("C", (), {"kind": "agy", "argv_prefix": ["agy"]})(),
    )
    assert gusage.read_table() == REAL_TABLE
    assert gusage.read_table() == REAL_TABLE
    assert len(calls) == 1


def test_no_agy_means_no_table(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "dodaios.google_cli.resolver.resolve_google_cli",
        lambda: type("C", (), {"kind": "gemini", "argv_prefix": ["gemini"]})(),
    )
    assert gusage.read_table() is None


def test_a_failed_run_is_not_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    results = iter([None, REAL_TABLE])
    monkeypatch.setattr(gusage, "_run_usage", lambda argv: next(results))
    monkeypatch.setattr(
        "dodaios.google_cli.resolver.resolve_google_cli",
        lambda: type("C", (), {"kind": "agy", "argv_prefix": ["agy"]})(),
    )
    assert gusage.read_table() is None
    assert gusage.read_table() == REAL_TABLE
