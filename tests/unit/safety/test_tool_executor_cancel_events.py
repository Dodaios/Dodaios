"""Regression tests for cancellation and redaction events in ToolExecutor."""
from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest

from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.events import ActionDenied, ActionExecuted
from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor


class _SlowTool:
    name = "run_shell"
    risk_tier = "safe"
    schema: dict[str, Any] = {}

    def __init__(self, started: asyncio.Event) -> None:
        self._started = started

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        self._started.set()
        await asyncio.sleep(30)
        return ToolResult(success=True, output="never reached")


class _ExplodingTool:
    name = "run_shell"
    risk_tier = "safe"
    schema: dict[str, Any] = {}

    def __init__(self, error_text: str) -> None:
        self._error_text = error_text

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        raise RuntimeError(self._error_text)


def _executor(bus: EventBus) -> ToolExecutor:
    return ToolExecutor(
        bus=bus,
        evaluator=RiskTierEvaluator(SafetyConfig()),
        approval=ApprovalWorkflow(bus),
    )


@pytest.mark.asyncio
async def test_mid_flight_cancellation_publishes_action_denied_and_reraises() -> None:
    bus = EventBus()
    denied: list[ActionDenied] = []

    async def _capture(event: ActionDenied) -> None:
        denied.append(event)

    bus.subscribe(ActionDenied, _capture)  # type: ignore[arg-type]

    started = asyncio.Event()
    executor = _executor(bus)
    task = asyncio.create_task(
        executor.execute(
            _SlowTool(started),
            args={"command": "python scripts/slow.py"},
            trace_id=uuid4(),
        )
    )
    await asyncio.wait_for(started.wait(), timeout=2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    await asyncio.sleep(0)
    assert denied
    assert denied[0].tool_name == "run_shell"
    assert denied[0].call_id
    assert denied[0].reason.startswith("cancelled:")


@pytest.mark.asyncio
async def test_exception_error_is_redacted_on_action_executed() -> None:
    bus = EventBus()
    executed: list[ActionExecuted] = []

    async def _capture(event: ActionExecuted) -> None:
        executed.append(event)

    bus.subscribe(ActionExecuted, _capture)  # type: ignore[arg-type]

    sample_key = "sk-proj-" + "AbCdEf0123456789ghijKLmnopQRstuv"
    await _executor(bus).execute(
        _ExplodingTool(f"upstream rejected Bearer {sample_key}"),
        args={"command": "python scripts/check.py"},
        trace_id=uuid4(),
    )
    await asyncio.sleep(0)

    assert executed
    assert executed[0].success is False
    assert executed[0].error is not None
    assert sample_key not in executed[0].error
    assert "<redacted:" in executed[0].error
