"""backtest tool — run a deterministic offline backtest over a price series.

Wraps :mod:`dodaios.plugins.tool.backtest_engine`: the model supplies bars inline (a JSON
list, a JSON/CSV string, or an already-parsed list) plus a strategy name and
optional parameters; the engine returns metrics, the equity curve and the
round-trip trades. Pure computation — no network, no writes, risk_tier
``safe``.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.plugins.tool.backtest_engine import (
    BacktestInputError,
    list_strategies,
    run_backtest,
)

log = logging.getLogger(__name__)

_MAX_CURVE_POINTS = 260
_MAX_TRADES = 50
_DATA_CHARS = 2_000_000


def _strategy_docs() -> dict[str, Any]:
    return {
        "buy_and_hold": "always fully invested; the benchmark",
        "sma_crossover": {"params": {"fast": 20, "slow": 50}, "note": "long when SMA(fast) > SMA(slow)"},
        "rsi_mean_reversion": {
            "params": {"window": 14, "oversold": 30, "overbought": 70},
            "note": "long after RSI <= oversold until RSI >= overbought",
        },
        "momentum": {"params": {"lookback": 20}, "note": "long while close > close[lookback] days ago"},
    }


def _downsample(curve: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    if len(curve) <= limit:
        return curve
    step = len(curve) / limit
    return [curve[int(i * step)] for i in range(limit)] + [curve[-1]]


class BacktestTool:
    name: str = "backtest"
    risk_tier: str = "safe"
    description: str = (
        "Backtest a trading strategy offline over a price series the user "
        "supplies ('backtest SMA crossover on this CSV', 'how would momentum "
        "have done'). Actions: run_backtest (data + strategy + optional "
        "params), list_strategies. Data is a JSON list of bars "
        "[{date, open, high, low, close, volume}] — 'close' is required — "
        "or CSV/JSON text with the same columns. Long-only, signal at close "
        "earns the next bar's return; no lookahead."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["run_backtest", "list_strategies"],
                "default": "run_backtest",
            },
            "data": {
                "description": (
                    "price bars: a JSON list of {date, close, ...} objects, "
                    "or CSV/JSON text with date,close[,open,high,low,volume]"
                ),
            },
            "strategy": {
                "type": "string",
                "enum": list_strategies(),
                "default": "buy_and_hold",
            },
            "params": {
                "type": "object",
                "description": "strategy parameters (see list_strategies)",
            },
        },
        "required": ["action"],
    }

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        action = (args.get("action") or "run_backtest").strip()
        if action == "list_strategies":
            return ToolResult(
                success=True,
                output={"strategies": _strategy_docs()},
            )
        if action != "run_backtest":
            return ToolResult(success=False, output=None, error=f"unknown action {action!r}")

        data = args.get("data")
        if data is None or data == "" or data == []:
            return ToolResult(
                success=False,
                output=None,
                error="data missing — pass the price bars (JSON list or CSV/JSON text)",
            )
        if isinstance(data, str) and len(data) > _DATA_CHARS:
            return ToolResult(
                success=False, output=None, error="data too large (max ~2M characters)"
            )
        params = args.get("params")
        if isinstance(params, str):
            try:
                params = json.loads(params)
            except json.JSONDecodeError:
                # params is user/model input — a bad JSON string is a caller
                # error, reported back as the tool result, not a crash.
                return ToolResult(success=False, output=None, error="params must be a JSON object")
        if params is not None and not isinstance(params, dict):
            return ToolResult(success=False, output=None, error="params must be an object")

        try:
            result = run_backtest(data, strategy=str(args.get("strategy") or "buy_and_hold"), params=params)
        except BacktestInputError as exc:
            # Bad user input (dates, prices, strategy params) — the message is
            # user-safe by contract, so it goes straight back to the model.
            return ToolResult(success=False, output=None, error=str(exc))
        except Exception as exc:  # broad-except: tool boundary; reported to the model
            log.warning("backtest run failed", exc_info=True)
            return ToolResult(success=False, output=None, error=str(exc))

        output = {
            "strategy": result.strategy,
            "bars": result.bars,
            "period": {"start": result.start, "end": result.end},
            "total_return_pct": result.total_return_pct,
            "cagr_pct": result.cagr_pct,
            "sharpe": result.sharpe,
            "sortino": result.sortino,
            "max_drawdown_pct": result.max_drawdown_pct,
            "exposure_pct": result.exposure_pct,
            "num_trades": result.num_trades,
            "win_rate_pct": result.win_rate_pct,
            "params": result.params,
            "equity_curve": _downsample(result.equity_curve, _MAX_CURVE_POINTS),
            "trades": [
                {
                    "entry_day": t.entry_day,
                    "exit_day": t.exit_day,
                    "entry_price": t.entry_price,
                    "exit_price": t.exit_price,
                    "return_pct": t.return_pct,
                    "open": t.open,
                }
                for t in result.trades[:_MAX_TRADES]
            ],
            "trades_truncated": len(result.trades) > _MAX_TRADES,
        }
        return ToolResult(success=True, output=output)


__all__ = ["BacktestTool"]
