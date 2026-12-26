"""Tests for live voice action latency optimizations."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.catalog import ProviderRow
from dodaios.agent_chat.launch_models import cli_names_model_family
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import thread_finder
from dodaios.agentic_ide.orchestration import WorkspaceOrchestrator
from dodaios.agentic_ide.session import Registry
from dodaios.live.state import LiveLedger
from dodaios.speech.google_voice_tools import (
    _MCP_NAME_MAX_CHARS,
    _RULES,
    GoogleVoiceTools,
    _mcp_wire_name,
    tool_catalog,
)


def test_tool_catalog_preserves_priority_descriptions_when_plugins_overflow() -> None:
    core = [
        {
            "name": "workspace_orchestrate_6d0ee49f68",
            "description": (
                "Create or inspect coding agents in the Agentic IDE. Use create directly "
                "for new agents and find plus observe or context for existing threads."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["create", "find", "observe", "context"]},
                    "cli": {"type": "string"},
                    "model": {"type": "string"},
                    "prompt": {"type": "string"},
                },
                "required": ["action"],
            },
        },
        {
            "name": "show_on_screen",
            "description": "Send written answers, graphics, or draft cards directly to chat.",
            "parameters": {"type": "object", "properties": {"markdown": {"type": "string"}}},
        },
    ]
    plugins = [
        {
            "name": f"linear_operation_{i:03d}_abcdef1234",
            "description": "Long external plugin description that should not crowd out core tools.",
            "parameters": {
                "type": "object",
                "properties": {
                    "issue_id": {"type": "string"},
                    "team_id": {"type": "string"},
                    "payload": {"type": "string"},
                },
            },
        }
        for i in range(250)
    ]
    catalog_names = {
        "workspace_orchestrate_6d0ee49f68": "workspace-orchestrate",
        "show_on_screen": "show_on_screen",
        **{p["name"]: f"linear/operation_{i:03d}" for i, p in enumerate(plugins)},
    }
    rendered = tool_catalog(core + plugins, room=8_000, catalog_names=catalog_names)
    assert len(rendered.encode("utf-8")) <= 8_000
    assert "Create or inspect coding agents" in rendered
    assert "Send written answers, graphics" in rendered
    assert "more tools are not listed here (linear)" in rendered


def test_google_voice_rules_guide_direct_workspace_dispatch() -> None:
    assert 'action "create" directly' in _RULES
    assert "write prompt in English" in _RULES
    assert 'action "find"' in _RULES


async def test_google_voice_tools_shortens_overlong_mcp_names_and_routes_invoke(
    tmp_path: Path,
) -> None:
    long_wire = "atlassian_getJiraProjectIssueTypesMetadata_976b196d98"
    assert len(long_wire) > _MCP_NAME_MAX_CHARS
    short_wire = _mcp_wire_name(long_wire)
    assert len(short_wire) <= _MCP_NAME_MAX_CHARS
    assert len("mcp_dodaios_" + short_wire) <= 64

    called: list[tuple[str, dict[str, Any]]] = []

    class _FakeBridge:
        declarations = (
            {
                "name": long_wire,
                "description": "Read Jira project metadata.",
                "parameters": {"type": "object", "properties": {}},
            },
        )

        def catalog_name(self, wire: str) -> str:
            return "atlassian/getJiraProjectIssueTypesMetadata" if wire == long_wire else wire

        def allows_unprompted_read(self, wire: str) -> bool:
            return wire == long_wire

        def is_consequential_call(self, _wire: str, _args: dict[str, Any]) -> bool:
            return False

        async def execute_client_tool(
            self, wire: str, arguments: dict[str, Any], *, client_prompt: str,
        ) -> tuple[str, dict[str, Any]]:
            called.append((wire, arguments))
            return wire, {"success": True, "output": {"ok": True}}

    tools = GoogleVoiceTools(SimpleNamespace(), "call-1", "de", _FakeBridge())
    tools.url = "http://127.0.0.1:9999/mcp"
    options: dict[str, Any] = {}
    tools.configure(tmp_path, options)
    assert f"mcp(dodaios/{short_wire})" in options["permissions"]["allow"]
    assert all(len(d["name"]) <= _MCP_NAME_MAX_CHARS for d in tools.declarations)

    tools.admitted = True
    result = await tools.invoke(short_wire, {"project": "DEMO"})
    assert result["success"] is True
    assert called == [(long_wire, {"project": "DEMO"})]


@pytest.mark.parametrize(
    ("spoken", "model", "expected"),
    [
        ("gemini", "gemini-4-neon", True),
        ("Gemini Agent", "Gemini 4 Neon", True),
        ("gpt", "gpt-5.4", True),
        ("nonexistent", "gemini-4-neon", False),
        ("gemini", "", False),
        ("a", "a-model", False),
    ],
)
def test_cli_names_model_family(spoken: str, model: str, expected: bool) -> None:
    assert cli_names_model_family(spoken, model) is expected


async def test_thread_provider_resolves_model_family_cli_and_short_circuits_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    orch = WorkspaceOrchestrator(
        Registry(),
        SimpleNamespace(),  # type: ignore[arg-type]
        LiveLedger(tmp_path / "ledger.sqlite3"),
    )
    agy_row = ProviderRow(
        id="agy-cli",
        label="Antigravity",
        family="google",
        runner="agy-cli",
        models_source="agy-cli",
        agent="antigravity",
        default_model="gemini-4-neon",
    )
    monkeypatch.setattr(
        "dodaios.agent_chat.launch_models.rows_for",
        lambda _surface="agent": (agy_row,),
    )
    live = {"agy-cli": [{"id": "gemini-4-neon", "label": "Gemini 4 Neon"}]}
    picks = {"model": "gemini-4-neon", "effort": "", "speed": ""}
    resolved = orch._thread_provider(
        "gemini",
        picks,
        SimpleNamespace(),
        {"antigravity": True},
        live,
        str(tmp_path),
    )
    assert resolved == agy_row
    assert picks["model"] == "gemini-4-neon"

    # A genuinely unknown CLI without a matching model must skip live_catalog entirely.
    catalog_called = False

    async def fail_live_catalog(*_a: Any, **_kw: Any) -> dict[str, Any]:
        nonlocal catalog_called
        catalog_called = True
        raise AssertionError("live_catalog should not run for an unresolvable unknown CLI")

    async def fake_installed() -> dict[str, bool]:
        return {"antigravity": True}

    monkeypatch.setattr("dodaios.agent_chat.launch_models.live_catalog", fail_live_catalog)
    monkeypatch.setattr("dodaios.society.coding_threads._installed_clis", fake_installed)
    refusal = await orch._launch_thread_groups(
        {"action": "create", "cli": "totally-unknown-cli", "model": "gemini-4-neon"},
        SimpleNamespace(),
        {"folder": str(tmp_path), "project_id": "p1", "workspace_id": "w1"},
    )
    assert isinstance(refusal, dict)
    assert refusal["status"] == "needs_clarification"
    assert catalog_called is False


async def test_thread_inspect_action_observes_thread_without_bounce(tmp_path: Path) -> None:
    observed_calls: list[tuple[str, int]] = []

    class _FakeThreads:
        publish = None

        def service(self) -> object:
            return object()

        async def observe(
            self, session_id: str, *, limit: int = 30, skip: int | None = None,
        ) -> dict[str, Any]:
            observed_calls.append((session_id, limit))
            return {
                "status": "observed",
                "terminal_id": f"thread:{session_id}",
                "name": "Antigravity · Demo",
                "events": [{"seq": 1, "from": "coding agent", "text": "Done."}],
            }

    orch = WorkspaceOrchestrator(
        Registry(),
        SimpleNamespace(),  # type: ignore[arg-type]
        LiveLedger(tmp_path / "ledger.sqlite3"),
        threads=_FakeThreads(),  # type: ignore[arg-type]
    )
    reply = await orch.run(
        {"action": "inspect", "terminal_id": "thread:d675ee61b33a4dfeb7a6b7b01ad9e7da"}
    )
    assert reply["status"] == "observed"
    assert observed_calls == [("d675ee61b33a4dfeb7a6b7b01ad9e7da", 30)]


def test_agent_chat_store_partial_index_and_multi_word_search(tmp_path: Path) -> None:
    store = AgentChatStore(tmp_path / "chat.db")
    try:
        s1 = store.create_session(
            title="T3 Code Vs Dodaios",
            provider="agy-cli",
            model="gemini-4-neon",
            effort="high",
            cwd=str(tmp_path),
            surface="agent",
        )
        s2 = store.create_session(
            title="Other Thread",
            provider="agy-cli",
            model="gemini-4-neon",
            effort="high",
            cwd=str(tmp_path),
            surface="agent",
        )
        store.append_event(
            s1.session_id, {"kind": "user_message", "text": "Compare T3 Code with Dodaios"}
        )
        store.append_event(
            s1.session_id, {"kind": "tool_result", "text": "large blob " * 500}
        )
        store.append_event(
            s2.session_id, {"kind": "assistant_text", "text": "Only mentions code here"}
        )

        # Verify the partial index exists and matches search_sessions behavior.
        indexes = {
            row[0]
            for row in store._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
        }
        assert "idx_agent_chat_events_text_search" in indexes

        multi = store.search_sessions_multi(["t3", "code"], surface="agent", limit=50)
        assert [r["session_id"] for r in multi["t3"]] == [
            r["session_id"] for r in store.search_sessions("t3", surface="agent", limit=50)
        ]
        assert [r["session_id"] for r in multi["code"]] == [
            r["session_id"] for r in store.search_sessions("code", surface="agent", limit=50)
        ]

        found = thread_finder.find(store, query="T3 Code")
        assert found["by"] == "words"
        assert found["sessions"][0][0].session_id == s1.session_id
        assert found["sessions"][0][1]["words"] == 2
    finally:
        store._conn.close()
