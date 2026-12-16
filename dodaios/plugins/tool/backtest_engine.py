"""Deterministic offline backtesting over OHLCV/close price series.

No network, no model calls, no dependencies beyond the standard library — a
backtest must be reproducible and cheap enough to run inside a tool call. The
conventions are deliberately plain so the numbers can be explained:

* Long-only, fully invested: the strategy emits a target position of 0 or 1
  per bar; cash earns nothing.
* No lookahead: the signal computed on bar *i* earns the return of bar *i+1*.
* One position at a time: overlapping signals do not pyramid.
* Metrics use 252 trading days per year.
"""

from __future__ import annotations

import csv
import io
import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

TRADING_DAYS_PER_YEAR = 252
MIN_BARS = 2


class BacktestInputError(ValueError):
    """The supplied series cannot be backtested; the message is user-safe."""


@dataclass(frozen=True)
class Bar:
    """One price bar. Only ``close`` drives the strategies; OHLCV is kept for
    reporting and future engines."""

    day: date
    close: float
    open: float | None = None
    high: float | None = None
    low: float | None = None
    volume: float | None = None


@dataclass(frozen=True)
class Trade:
    entry_day: str
    exit_day: str | None
    entry_price: float
    exit_price: float | None
    return_pct: float | None
    open: bool = False


@dataclass(frozen=True)
class BacktestResult:
    strategy: str
    bars: int
    start: str
    end: str
    total_return_pct: float
    cagr_pct: float | None
    sharpe: float | None
    sortino: float | None
    max_drawdown_pct: float
    exposure_pct: float
    num_trades: int
    win_rate_pct: float | None
    params: dict[str, Any] = field(default_factory=dict)
    equity_curve: list[dict[str, Any]] = field(default_factory=list)
    trades: list[Trade] = field(default_factory=list)


def _parse_day(value: Any) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt).date()
        except ValueError:
            continue  # not this format — try the next one
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise BacktestInputError(f"unparseable date {value!r}") from exc


def _parse_float(value: Any, *, field_name: str) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise BacktestInputError(f"{field_name} must be numeric, got {value!r}") from exc


def _bar_from_mapping(row: dict[str, Any]) -> Bar:
    close = _parse_float(row.get("close"), field_name="close")
    if close is None or close <= 0:
        raise BacktestInputError("every bar needs a positive 'close' price")
    day = row.get("date") or row.get("day") or row.get("time")
    if day is None:
        raise BacktestInputError("every bar needs a 'date' (YYYY-MM-DD)")
    return Bar(
        day=_parse_day(day),
        open=_parse_float(row.get("open"), field_name="open"),
        high=_parse_float(row.get("high"), field_name="high"),
        low=_parse_float(row.get("low"), field_name="low"),
        close=close,
        volume=_parse_float(row.get("volume"), field_name="volume"),
    )


def parse_bars(data: Any) -> list[Bar]:
    """Accept a list of bar dicts, a JSON string, or CSV text (``date,close``
    plus optional ``open,high,low,volume`` columns). Returns bars sorted by day
    with duplicate days removed (last wins)."""
    if isinstance(data, str):
        text = data.strip()
        if not text:
            raise BacktestInputError("empty price series")
        if text.startswith("[") or text.startswith("{"):
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise BacktestInputError(f"invalid JSON: {exc}") from exc
        else:
            return _parse_csv(text)
    if isinstance(data, dict):
        for key in ("bars", "data", "prices", "candles"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            raise BacktestInputError("object input needs a 'bars'/'data'/'prices' list")
    if not isinstance(data, list) or not data:
        raise BacktestInputError("price series must be a non-empty list of bars")
    bars = [_bar_from_mapping(row) for row in data if isinstance(row, dict)]
    if len(bars) != len(data):
        raise BacktestInputError("every bar must be an object")
    by_day = {b.day: b for b in bars}
    ordered = [by_day[d] for d in sorted(by_day)]
    if len(ordered) < MIN_BARS:
        raise BacktestInputError(f"need at least {MIN_BARS} bars to backtest")
    return ordered


def _parse_csv(text: str) -> list[Bar]:
    reader = csv.DictReader(io.StringIO(text))
    rows = [row for row in reader]
    if not rows:
        raise BacktestInputError("CSV has no rows")
    return parse_bars(rows)


def _closes(bars: list[Bar]) -> list[float]:
    return [b.close for b in bars]


def _sma(values: list[float], window: int, end: int) -> float | None:
    if end + 1 < window:
        return None
    return sum(values[end + 1 - window : end + 1]) / window


def _rsi(values: list[float], window: int, end: int) -> float | None:
    if end < window:
        return None
    gains = losses = 0.0
    for i in range(end - window + 1, end + 1):
        change = values[i] - values[i - 1]
        if change >= 0:
            gains += change
        else:
            losses -= change
    if losses == 0:
        return 100.0
    rs = (gains / window) / (losses / window)
    return 100.0 - 100.0 / (1.0 + rs)


def _sma_signals(closes: list[float], params: dict[str, Any]) -> list[int]:
    fast = int(params.get("fast", 20))
    slow = int(params.get("slow", 50))
    if fast <= 0 or slow <= fast:
        raise BacktestInputError("sma_crossover needs 0 < fast < slow")
    out = []
    for i in range(len(closes)):
        f, s = _sma(closes, fast, i), _sma(closes, slow, i)
        out.append(1 if f is not None and s is not None and f > s else 0)
    return out


def _rsi_signals(closes: list[float], params: dict[str, Any]) -> list[int]:
    window = int(params.get("window", 14))
    oversold = float(params.get("oversold", 30.0))
    overbought = float(params.get("overbought", 70.0))
    if window <= 1 or not 0 < oversold < overbought < 100:
        raise BacktestInputError("rsi_mean_reversion needs window>1 and 0<oversold<overbought<100")
    out = []
    in_position = False
    for i in range(len(closes)):
        rsi = _rsi(closes, window, i)
        if rsi is None:
            out.append(0)
            continue
        if not in_position and rsi <= oversold:
            in_position = True
        elif in_position and rsi >= overbought:
            in_position = False
        out.append(1 if in_position else 0)
    return out


def _momentum_signals(closes: list[float], params: dict[str, Any]) -> list[int]:
    lookback = int(params.get("lookback", 20))
    if lookback <= 0:
        raise BacktestInputError("momentum needs lookback > 0")
    return [
        1 if i >= lookback and closes[i] > closes[i - lookback] else 0
        for i in range(len(closes))
    ]


def _signals(strategy: str, closes: list[float], params: dict[str, Any]) -> list[int]:
    """Target position (0 or 1) decided at the close of each bar."""
    if strategy == "buy_and_hold":
        return [1] * len(closes)
    if strategy == "sma_crossover":
        return _sma_signals(closes, params)
    if strategy == "rsi_mean_reversion":
        return _rsi_signals(closes, params)
    if strategy == "momentum":
        return _momentum_signals(closes, params)
    raise BacktestInputError(
        f"unknown strategy {strategy!r}; choose one of {', '.join(list_strategies())}"
    )


def _metrics(
    daily_rets: list[float], equity: list[float]
) -> dict[str, Any]:
    n = len(daily_rets)
    total_return = equity[-1] / equity[0] - 1.0 if equity[0] else 0.0
    years = max(n / TRADING_DAYS_PER_YEAR, 1e-9)
    cagr = (equity[-1] / equity[0]) ** (1.0 / years) - 1.0 if equity[0] and equity[-1] > 0 else None

    mean = sum(daily_rets) / n if n else 0.0
    variance = sum((r - mean) ** 2 for r in daily_rets) / max(n - 1, 1) if n else 0.0
    std = math.sqrt(variance)
    sharpe = (mean / std) * math.sqrt(TRADING_DAYS_PER_YEAR) if std > 0 else None
    downside = [r for r in daily_rets if r < 0]
    dstd = math.sqrt(sum(r * r for r in downside) / n) if n else 0.0
    sortino = (mean / dstd) * math.sqrt(TRADING_DAYS_PER_YEAR) if dstd > 0 else None

    peak = equity[0]
    max_dd = 0.0
    for value in equity:
        peak = max(peak, value)
        if peak > 0:
            max_dd = min(max_dd, value / peak - 1.0)

    return {
        "total_return_pct": round(total_return * 100, 4),
        "cagr_pct": round(cagr * 100, 4) if cagr is not None else None,
        "sharpe": round(sharpe, 4) if sharpe is not None else None,
        "sortino": round(sortino, 4) if sortino is not None else None,
        "max_drawdown_pct": round(max_dd * 100, 4),
    }


def _close_trade(
    trades: list[Trade],
    *,
    entry_day: str,
    entry_price: float,
    exit_day: str,
    exit_price: float,
    open_: bool = False,
) -> None:
    trades.append(
        Trade(
            entry_day=entry_day,
            exit_day=None if open_ else exit_day,
            entry_price=entry_price,
            exit_price=exit_price,
            return_pct=round((exit_price / entry_price - 1.0) * 100, 4),
            open=open_,
        )
    )


def _simulate(
    parsed: list[Bar], closes: list[float], signals: list[int]
) -> tuple[list[float], list[float], list[dict[str, Any]], list[Trade], int]:
    """Walk the bars once: equity curve, daily strategy returns, trades."""
    equity = [1.0]
    daily_rets: list[float] = []
    curve: list[dict[str, Any]] = [{"date": parsed[0].day.isoformat(), "equity": 1.0}]
    trades: list[Trade] = []
    position = 0
    entry_price: float | None = None
    entry_day: str | None = None
    invested_days = 0

    # Signal on bar i earns the close-to-close return into bar i+1.
    for i in range(1, len(parsed)):
        ret = closes[i] / closes[i - 1] - 1.0
        pos = signals[i - 1]
        daily_rets.append(pos * ret)
        equity.append(equity[-1] * (1.0 + pos * ret))
        curve.append({"date": parsed[i].day.isoformat(), "equity": round(equity[-1], 6)})
        if pos == 1:
            invested_days += 1
            if position == 0:
                position, entry_price = 1, closes[i - 1]
                entry_day = parsed[i - 1].day.isoformat()
        elif position == 1:
            _close_trade(
                trades,
                entry_day=entry_day or "",
                entry_price=entry_price or 0.0,
                exit_day=parsed[i - 1].day.isoformat(),
                exit_price=closes[i - 1],
            )
            position, entry_price, entry_day = 0, None, None
    if position == 1:
        _close_trade(
            trades,
            entry_day=entry_day or "",
            entry_price=entry_price or 0.0,
            exit_day="",
            exit_price=closes[-1],
            open_=True,
        )
    return equity, daily_rets, curve, trades, invested_days


def run_backtest(
    bars: list[Bar] | Any,
    strategy: str = "buy_and_hold",
    params: dict[str, Any] | None = None,
) -> BacktestResult:
    """Run *strategy* over *bars* (or raw bar data — see :func:`parse_bars`)."""
    parsed = parse_bars(bars) if not all(isinstance(b, Bar) for b in bars or []) else list(bars)
    if len(parsed) < MIN_BARS:
        raise BacktestInputError(f"need at least {MIN_BARS} bars to backtest")
    params = dict(params or {})
    closes = _closes(parsed)
    signals = _signals(strategy, closes, params)
    equity, daily_rets, curve, trades, invested_days = _simulate(parsed, closes, signals)

    closed = [t for t in trades if not t.open and t.return_pct is not None]
    wins = [t for t in closed if (t.return_pct or 0) > 0]
    metrics = _metrics(daily_rets, equity)
    return BacktestResult(
        strategy=strategy,
        bars=len(parsed),
        start=parsed[0].day.isoformat(),
        end=parsed[-1].day.isoformat(),
        exposure_pct=round(invested_days / max(len(parsed) - 1, 1) * 100, 2),
        num_trades=len(closed),
        win_rate_pct=round(len(wins) / len(closed) * 100, 2) if closed else None,
        params=params,
        equity_curve=curve,
        trades=trades,
        **metrics,
    )


def list_strategies() -> list[str]:
    return ["buy_and_hold", "sma_crossover", "rsi_mean_reversion", "momentum"]


__all__ = [
    "BacktestInputError",
    "BacktestResult",
    "Bar",
    "Trade",
    "list_strategies",
    "parse_bars",
    "run_backtest",
]
