"""New interactive chats and coding threads start safely while explicit choices persist."""

from pathlib import Path

import pytest

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore


@pytest.mark.parametrize("provider", ["openai", "gemini", "claude-api"])
@pytest.mark.parametrize("mode", ["", "ask", "accept-edits", "plan", "bypass"])
def test_jarvis_default_and_explicit_modes_survive_reopening(tmp_path: Path, provider, mode):
    path = tmp_path / "chat.db"
    store = AgentChatStore(path)
    try:
        service = AgentChatService(store)
        session = service.create_session(
            provider=provider, surface="jarvis", cwd=str(tmp_path), permission_mode=mode
        )
        assert session.permission_mode == (mode or "ask")
    finally:
        store.close()
    reopened = AgentChatStore(path)
    try:
        assert reopened.get_session(session.session_id).permission_mode == (mode or "ask")
    finally:
        reopened.close()


@pytest.mark.parametrize(
    ("provider", "expected_default", "explicit_bypass"),
    [
        ("claude-api", "default", "bypassPermissions"),
        ("glm", "default", "bypassPermissions"),
        ("openai-codex", "auto", "full-access"),
        ("cursor", "ask", "auto"),
        ("opencode", "default", "auto"),
        ("devin", "accept-edits", "bypass"),
        ("antigravity", "accept-edits", "skip-permissions"),
        ("grok-build", "default", "bypassPermissions"),
        ("openai", "ask", "auto"),
    ],
)
def test_coding_thread_defaults_and_explicit_bypass_persist(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    expected_default: str,
    explicit_bypass: str,
):
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    path = tmp_path / "threads.db"
    store = AgentChatStore(path)
    try:
        service = AgentChatService(store)
        safe = service.create_session(
            provider=provider, surface="agent", cwd=str(tmp_path), permission_mode=""
        )
        opted_in = service.create_session(
            provider=provider,
            surface="agent",
            cwd=str(tmp_path),
            permission_mode=explicit_bypass,
        )
        assert safe.permission_mode == expected_default
        assert opted_in.permission_mode == explicit_bypass
    finally:
        store.close()
    reopened = AgentChatStore(path)
    try:
        assert reopened.get_session(safe.session_id).permission_mode == expected_default
        assert reopened.get_session(opted_in.session_id).permission_mode == explicit_bypass
    finally:
        reopened.close()


def test_existing_persisted_bypass_sessions_are_not_overwritten(tmp_path: Path):
    path = tmp_path / "legacy.db"
    store = AgentChatStore(path)
    try:
        lead = store.create_session(
            provider="openai",
            model="",
            effort="",
            cwd=str(tmp_path),
            permission_mode="bypass",
            surface="jarvis",
        )
        thread = store.create_session(
            provider="claude-api",
            model="",
            effort="",
            cwd=str(tmp_path),
            permission_mode="bypassPermissions",
            surface="agent",
        )
    finally:
        store.close()
    reopened = AgentChatStore(path)
    try:
        assert reopened.get_session(lead.session_id).permission_mode == "bypass"
        assert reopened.get_session(thread.session_id).permission_mode == "bypassPermissions"
    finally:
        reopened.close()


def test_catalog_advertises_safe_default_permission_modes(monkeypatch: pytest.MonkeyPatch):
    from dodaios.ui.web.agent_chat_routes.catalog import _catalog_rows

    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    jarvis_rows = _catalog_rows("jarvis", {})
    assert jarvis_rows
    assert all(row["default_permission_mode"] == "ask" for row in jarvis_rows)

    agent_rows = {row["id"]: row for row in _catalog_rows("agent", {})}
    expected = {
        "claude-api": "default",
        "glm": "default",
        "openai-codex": "auto",
        "cursor": "ask",
        "opencode": "default",
        "devin": "accept-edits",
        "antigravity": "accept-edits",
        "grok-build": "default",
        "openai": "ask",
        "kimi": "auto",
        "deepseek-harness": "auto",
    }
    for provider_id, mode in expected.items():
        assert agent_rows[provider_id]["default_permission_mode"] == mode, provider_id
    # Ollama coding seats continue to use their safest mode (including Codex auto-review).
    assert agent_rows["ollama-codex"]["default_permission_mode"] == "approve-for-me"
    assert agent_rows["ollama-claude"]["default_permission_mode"] == "default"
    assert agent_rows["ollama-opencode"]["default_permission_mode"] == "default"
    assert agent_rows["ollama"]["default_permission_mode"] == "ask"
