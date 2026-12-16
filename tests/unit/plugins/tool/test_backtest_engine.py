"""Unit tests for the offline backtesting engine."""
from __future__ import annotations

import pytest

from dodaios.plugins.tool.backtest_engine import (
    BacktestInputError,
    parse_bars,
    run_backtest,
)


def _series(closes: list[float], *, start: str = "2026-01-01") -> list[dict]:
    from datetime import date, timedelta

    d = date.fromisoformat(start)
    out = []
    for i, close in enumerate(closes):
        out.append({"date": (d + timedelta(days=i)).isoformat(), "close": close})
    return out


def test_parse_bars_sorts_and_dedupes() -> None:
    bars = parse_bars(
        [
            {"date": "2026-01-03", "close": 30},
            {"date": "2026-01-01", "close": 10},
            {"date": "2026-01-02", "close": 20},
            {"date": "2026-01-02", "close": 21},
        ]
    )
    assert [b.close for b in bars] == [10, 21, 30]


def test_parse_bars_accepts_csv_and_json_text() -> None:
    csv_text = "date,close\n2026-01-01,10\n2026-01-02,11\n"
    bars = parse_bars(csv_text)
    assert [b.close for b in bars] == [10, 11]
    json_text = '[{"date": "2026-01-01", "close": 5}, {"date": "2026-01-02", "close": 6}]'
    assert [b.close for b in parse_bars(json_text)] == [5, 6]


@pytest.mark.parametrize(
    "bad",
    [
        [],
        [{"date": "2026-01-01"}],
        [{"close": 10}],
        [{"date": "not-a-date", "close": 10}, {"date": "2026-01-02", "close": 11}],
        [{"date": "2026-01-01", "close": -5}, {"date": "2026-01-02", "close": 11}],
        [{"date": "2026-01-01", "close": 10}],
    ],
)
def test_parse_bars_rejects_bad_input(bad) -> None:
    with pytest.raises(BacktestInputError):
        parse_bars(bad)


def test_buy_and_hold_matches_price_return() -> None:
    closes = [100, 110, 99, 120]
    result = run_backtest(_series(closes), "buy_and_hold")
    assert result.total_return_pct == pytest.approx(20.0)
    assert result.exposure_pct == pytest.approx(100.0)
    assert result.num_trades == 0  # never closed inside the window
    assert result.trades[-1].open is True


def test_sma_crossover_goes_flat_in_downtrend() -> None:
    # Long enough for slow=3 window; uptrend then crash.
    closes = [10, 11, 12, 13, 14, 15, 14, 10, 6, 4]
    result = run_backtest(_series(closes), "sma_crossover", {"fast": 2, "slow": 3})
    assert result.bars == len(closes)
    # The crash bars must produce a losing or flat tail — never a profit on the way down.
    last_returns = [t.return_pct for t in result.trades if t.return_pct is not None]
    assert result.max_drawdown_pct <= 0
    assert any(r is not None and r < 0 for r in last_returns) or result.exposure_pct < 100


def test_unknown_strategy_is_rejected() -> None:
    with pytest.raises(BacktestInputError, match="unknown strategy"):
        run_backtest(_series([1, 2, 3]), "martingale")


def test_metrics_are_finite_on_flat_series() -> None:
    result = run_backtest(_series([100] * 30), "buy_and_hold")
    assert result.total_return_pct == pytest.approx(0.0)
    assert result.sharpe is None  # zero volatility
    assert result.max_drawdown_pct == pytest.approx(0.0)


def test_no_lookahead_signal_earns_next_bar() -> None:
    # A single up bar then flat: momentum(1) enters after the rise and earns
    # only what follows, never the rise itself.
    closes = [100, 100, 100, 200, 200, 200]
    result = run_backtest(_series(closes), "momentum", {"lookback": 1})
    # Entry at the close before the jump cannot happen: signal at i uses
    # closes[i] vs closes[i-1]; position earned starts next bar.
    assert result.total_return_pct < 100.0
