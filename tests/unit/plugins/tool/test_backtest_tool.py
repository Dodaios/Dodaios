"""Unit tests for the backtest router tool."""
from __future__ import annotations

from dodaios.plugins.tool.backtest import BacktestTool


def _ctx():
    return None  # type: ignore[return-value]


async def test_list_strategies() -> None:
    tool = BacktestTool()
    res = await tool.execute({"action": "list_strategies"}, _ctx())
    assert res.success
    assert "sma_crossover" in res.output["strategies"]


async def test_run_backtest_inline_json() -> None:
    tool = BacktestTool()
    data = [
        {"date": f"2026-01-{d:02d}", "close": 100 + d}
        for d in range(1, 21)
    ]
    res = await tool.execute(
        {"action": "run_backtest", "data": data, "strategy": "buy_and_hold"}, _ctx()
    )
    assert res.success
    assert res.output["total_return_pct"] > 0
    assert res.output["equity_curve"]
    assert res.output["period"]["start"] == "2026-01-01"


async def test_run_backtest_csv_text() -> None:
    tool = BacktestTool()
    csv_text = "date,close\n" + "\n".join(
        f"2026-02-{d:02d},{100 + d}" for d in range(1, 11)
    )
    res = await tool.execute(
        {"action": "run_backtest", "data": csv_text, "strategy": "momentum"}, _ctx()
    )
    assert res.success


async def test_missing_and_bad_data_fail_cleanly() -> None:
    tool = BacktestTool()
    res = await tool.execute({"action": "run_backtest"}, _ctx())
    assert not res.success and "data" in (res.error or "")
    res = await tool.execute({"action": "run_backtest", "data": [{"close": 1}]}, _ctx())
    assert not res.success
    res = await tool.execute({"action": "run_backtest", "data": [], "strategy": "x"}, _ctx())
    assert not res.success


async def test_params_as_json_string() -> None:
    tool = BacktestTool()
    data = [{"date": f"2026-03-{d:02d}", "close": float(d)} for d in range(1, 31)]
    res = await tool.execute(
        {
            "action": "run_backtest",
            "data": data,
            "strategy": "sma_crossover",
            "params": '{"fast": 3, "slow": 5}',
        },
        _ctx(),
    )
    assert res.success
    assert res.output["params"] == {"fast": 3, "slow": 5}
