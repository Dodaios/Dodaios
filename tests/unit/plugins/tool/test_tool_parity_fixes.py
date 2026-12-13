"""Regression tests for dodaios/plugins/tool fixes (#17.10, #17.11, #17.14, #17.15)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from dodaios.artifacts.living import LivingPageStore
from dodaios.core.bus import EventBus
from dodaios.core.protocols import ExecutionContext
from dodaios.plugins.tool.home_assistant_rest import HomeAssistantRestTool
from dodaios.plugins.tool.living_page import LivingPageTool
from dodaios.plugins.tool.spawn_worker import SpawnWorkerTool
from dodaios.plugins.tool.watchdog_tools import WatchdogActTool, WatchdogStatusTool


@pytest.mark.asyncio
async def test_living_page_update_with_empty_rows_clears_stale_rows(tmp_path: Path) -> None:
    """#17.10: rows=[] must replace with an empty list, while omitting rows keeps old rows."""
    store = LivingPageStore(root=tmp_path)
    page = store.create(
        title="Orders",
        track="track active orders",
        columns=["Order"],
        rows=[{"Order": "#101"}],
    )
    tool = LivingPageTool(store=store)
    ctx = SimpleNamespace(trace_id=uuid4(), user_utterance="", config={}, memory_read=None)

    # Omitting rows keeps existing rows.
    keep_res = await tool.execute(
        {"operation": "update", "page_id": page.id, "note": "still checking"},
        ctx,  # type: ignore[arg-type]
    )
    assert keep_res.success is True
    assert store.get(page.id).rows == ({"Order": "#101"},)

    # Passing rows=[] explicitly clears all rows.
    clear_res = await tool.execute(
        {"operation": "update", "page_id": page.id, "rows": []},
        ctx,  # type: ignore[arg-type]
    )
    assert clear_res.success is True
    assert "0 rows" in str(clear_res.output)
    assert store.get(page.id).rows == ()


def test_watchdog_status_description_describes_read_only_status() -> None:
    """#17.11: WatchdogStatusTool.description must describe status reads, not WatchdogActTool."""
    desc = WatchdogStatusTool.description.lower()
    assert desc != WatchdogActTool.description.lower()
    assert "read-only" in desc or "status" in desc
    assert "run one action" not in desc
    assert "stop_turn" not in desc
    assert "set_judge" not in desc


def test_home_assistant_per_action_risk_tier_and_effect() -> None:
    """#17.14: HomeAssistantRestTool reads are safe/read; call_service stays ask/modify."""
    tool = HomeAssistantRestTool(connection_provider=lambda: (None, None))
    assert tool.risk_tier == "ask"
    assert tool.risk_tier_for_args({"action": "list_entities"}) == "safe"
    assert tool.risk_tier_for_args({"action": "get_state", "entity_id": "light.desk"}) == "safe"
    assert tool.risk_tier_for_args({}) == "safe"
    assert tool.risk_tier_for_args({"action": "call_service", "domain": "lock"}) == "ask"
    assert tool.risk_tier_for_args({"action": "unknown_action"}) == "ask"

    assert tool.effect_for_args({"action": "list_entities"}) == "read"
    assert tool.effect_for_args({"action": "get_state"}) == "read"
    assert tool.effect_for_args({"action": "call_service"}) == "modify"


@pytest.mark.asyncio
async def test_spawn_worker_drops_context_hints_on_context_bleed() -> None:
    """#17.15: when context_bleed=True drops action/target, bled context_hints are dropped."""
    dispatched: list[str] = []

    class _Manager:
        async def dispatch(self, *, prompt: str, language: str, source_actor: str) -> str:
            dispatched.append(prompt)
            return "m-1"

    tool = SpawnWorkerTool(bus=EventBus(), manager=_Manager())
    ctx = ExecutionContext(
        trace_id=uuid4(),
        user_utterance="Check my calendar for tomorrow morning",
        config={"output_language": "en"},
        memory_read=None,
    )
    # Brain emits args belonging to an unrelated earlier coding turn -> triggers context bleed.
    res = await tool.execute(
        {
            "utterance": "Deploy the Rust microservice to Kubernetes production cluster",
            "action": "deploying the Rust microservice to Kubernetes",
            "target": "production Kubernetes cluster",
            "context_hints": ["USE_BLED_SECRET_HINT_42", "old kubernetes namespace"],
        },
        ctx,
    )
    assert res.success is True
    # Wait for background dispatch task if needed.
    import asyncio

    for _ in range(50):
        if dispatched:
            break
        await asyncio.sleep(0.01)
    assert len(dispatched) == 1
    assert "Check my calendar for tomorrow morning" in dispatched[0]
    assert "USE_BLED_SECRET_HINT_42" not in dispatched[0]
    assert "old kubernetes namespace" not in dispatched[0]
