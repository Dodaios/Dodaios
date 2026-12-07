"""Regression tests for standing_tasks.service.run_may Dodaios MCP read tools (#17.3)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dodaios.mcp import dodaios_tools_server as tools_server
from dodaios.standing_tasks import service


@pytest.mark.parametrize(
    ("tool_name", "args"),
    [
        ("mcp__dodaios__search_web", {"query": "benchmark"}),
        ("mcp__dodaios__gmail", {"action": "list_messages"}),
        ("mcp__dodaios__gmail", {"action": "get_message", "message_id": "m1"}),
        ("mcp__dodaios__google_calendar", {"action": "list_events"}),
        ("mcp__dodaios__pull-requests-list", {}),
        (
            "mcp__dodaios__standing_task",
            {"action": "report", "standing_id": "st_1", "outcome": "quiet"},
        ),
        ("mcp__dodaios__standing_task", {"action": "status", "standing_id": "st_1"}),
        ("mcp__dodaios__home_assistant", {"action": "get_state", "entity_id": "sensor.temp"}),
    ],
)
def test_run_may_watch_allows_dodaios_read_only_mcp_tools(tool_name: str, args: dict) -> None:
    assert service.run_may(tool_name, args, autonomy="watch", folder="") is True


@pytest.mark.parametrize(
    ("tool_name", "args"),
    [
        ("mcp__dodaios__gmail", {"action": "send_message"}),
        ("mcp__dodaios__gmail", {"action": "trash_message"}),
        ("mcp__dodaios__google_calendar", {"action": "create_event"}),
        ("mcp__dodaios__standing_task", {"action": "pause", "standing_id": "st_1"}),
        ("mcp__dodaios__standing_task", {"action": "take_on", "title": "t", "goal": "g"}),
        ("mcp__dodaios__home_assistant", {"action": "call_service"}),
        ("mcp__dodaios__society_browser", {"task": "browse"}),
        ("mcp__external__search_web", {"query": "x"}),
    ],
)
def test_run_may_watch_denies_mutating_and_foreign_mcp_tools(tool_name: str, args: dict) -> None:
    assert service.run_may(tool_name, args, autonomy="watch", folder="") is False


def test_run_may_consults_live_gateway_read_only_descriptor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the live tool gateway exposes a read-only plugin tool, run_may honors _read_only."""
    custom_reader = SimpleNamespace(
        name="custom_status_reader",
        description="Read status",
        risk_tier="safe",
        is_action_tool=False,
        input_schema={"type": "object"},
    )
    custom_actor = SimpleNamespace(
        name="custom_action_runner",
        description="Act",
        risk_tier="safe",
        is_action_tool=True,
        input_schema={"type": "object"},
    )
    monkeypatch.setattr(tools_server, "offered_tools", lambda: [custom_reader, custom_actor])

    assert (
        service.run_may("mcp__dodaios__custom_status_reader", {}, autonomy="watch", folder="")
        is True
    )
    assert (
        service.run_may("mcp__dodaios__custom_action_runner", {}, autonomy="watch", folder="")
        is False
    )
