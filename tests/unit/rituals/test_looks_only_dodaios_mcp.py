"""Regression tests for rituals.prepare.looks_only Dodaios MCP read tools (#17.3)."""

from __future__ import annotations

import pytest

from dodaios.rituals import prepare


@pytest.mark.parametrize(
    ("tool_name", "args"),
    [
        ("mcp__dodaios__search_web", {"query": "AI news"}),
        ("dodaios__search_web", {"query": "AI news"}),
        ("mcp__jarvis__search_web", {"query": "AI news"}),
        ("search_web", {"query": "AI news"}),
        ("mcp__dodaios__gmail", {"action": "list_messages", "query": "is:unread"}),
        ("mcp__dodaios__gmail", {"action": "get_message", "message_id": "m1"}),
        ("mcp__dodaios__google_calendar", {"action": "list_events"}),
        ("mcp__dodaios__google_drive", {"action": "list_files"}),
        ("mcp__dodaios__slack", {"action": "read_history", "channel": "C1"}),
        ("mcp__dodaios__home_assistant", {"action": "list_entities"}),
        ("mcp__dodaios__home_assistant", {"action": "get_state", "entity_id": "light.desk"}),
        ("mcp__dodaios__pull-requests-list", {}),
        ("mcp__dodaios__watchdog_status", {}),
    ],
)
def test_looks_only_allows_core_dodaios_read_tools(tool_name: str, args: dict) -> None:
    assert prepare.looks_only(tool_name, args) is True


@pytest.mark.parametrize(
    ("tool_name", "args"),
    [
        ("mcp__dodaios__gmail", {"action": "send_message", "to": "a@example.com"}),
        ("mcp__dodaios__gmail", {"action": "trash_message", "message_id": "m1"}),
        ("mcp__dodaios__gmail", {"action": "create_draft", "to": "a@example.com"}),
        ("mcp__dodaios__google_calendar", {"action": "create_event", "summary": "Lunch"}),
        ("mcp__dodaios__google_drive", {"action": "delete_file", "file_id": "f1"}),
        ("mcp__dodaios__slack", {"action": "post_message", "channel": "C1", "text": "hi"}),
        ("mcp__dodaios__home_assistant", {"action": "call_service", "domain": "lock"}),
        ("mcp__dodaios__society_browser", {"task": "read"}),
        ("mcp__dodaios__type_text", {"text": "hello"}),
        ("mcp__dodaios__remember", {"fact": "x"}),
        ("mcp__mail__list_messages", {}),  # foreign MCP server must remain denied
        ("Bash", {"command": "ls"}),
    ],
)
def test_looks_only_denies_mutating_and_foreign_tools(tool_name: str, args: dict) -> None:
    assert prepare.looks_only(tool_name, args) is False
