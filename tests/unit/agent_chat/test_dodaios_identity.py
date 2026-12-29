"""A subscription CLI seat on the Jarvis surface runs AS Jarvis.

The identity (Jarvis' prompt layers + the chat's transcript + the addendum),
where each CLI takes it, the session header the MCP config carries, and the
tool server's approval surface for a request that names a chat.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import dodaios_harness, runner_cli
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli import turn as turn_module
from dodaios.core import runtime_refs
from dodaios.core.response_style import KEEP_GOING_ON_TOOL_FAILURE
from dodaios.mcp import dodaios_tools_server as server
from dodaios.ui.web import mcp_server_routes


class _Brain:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.asked_with: list[str] = []

    async def render_surface_prompt(self, *, user_text: str, lead: bool = False) -> tuple[str, str]:
        self.asked_with.append(user_text)
        if self.fail:
            raise RuntimeError("layers unavailable")
        return "YOU ARE GEORGE. Soul, persona, profile.", "Date: today. Awareness: quiet."


@pytest.fixture(autouse=True)
def _clean_refs():
    yield
    runtime_refs._reset_for_tests()


def _history() -> list[dict[str, Any]]:
    return [
        make_event("user_message", {"text": "what did we decide?"}),
        make_event("turn_started", {"turn_id": "t0"}),
        make_event("assistant_text", {"turn_id": "t0", "text": "To ship on Friday."}),
        make_event("turn_finished", {"turn_id": "t0", "status": "done"}),
    ]


# ------------------------------------------------------------ identity text


async def test_identity_has_the_jarvis_layers_the_transcript_and_the_addendum(monkeypatch):
    brain = _Brain()
    monkeypatch.setattr(dodaios_harness, "_brain", lambda: brain)
    text = await dodaios_harness.identity_prompt(
        user_text="and now?", history=_history(), resume=None
    )
    assert text.index("YOU ARE GEORGE") < text.index("Date: today")
    assert "Person: what did we decide?" in text and "You: To ship on Friday." in text
    assert text.endswith(dodaios_harness.SYSTEM_PREAMBLE)
    assert brain.asked_with == ["and now?"], "the wiki context is pulled for THIS turn's text"


async def test_a_resumed_conversation_carries_no_transcript(monkeypatch):
    monkeypatch.setattr(dodaios_harness, "_brain", lambda: _Brain())
    text = await dodaios_harness.identity_prompt(
        user_text="and now?", history=_history(), resume="vendor-session-1"
    )
    assert "This conversation so far" not in text
    assert "YOU ARE GEORGE" in text


async def test_without_a_brain_the_addendum_stands_alone(monkeypatch):
    monkeypatch.setattr(dodaios_harness, "_brain", lambda: None)
    text = await dodaios_harness.identity_prompt(user_text="hi", history=[], resume=None)
    assert text == dodaios_harness.SYSTEM_PREAMBLE


async def test_failing_layers_never_cost_the_turn(monkeypatch):
    monkeypatch.setattr(dodaios_harness, "_brain", lambda: _Brain(fail=True))
    text = await dodaios_harness.identity_prompt(user_text="hi", history=_history(), resume=None)
    assert text.endswith(dodaios_harness.SYSTEM_PREAMBLE) and "Person:" in text


def test_the_compact_cut_keeps_the_addendum_whole():
    long_text = ("a line of soul\n" * 3000) + "\n\n" + dodaios_harness.SYSTEM_PREAMBLE
    # A budget above the addendum's own length (about 8,300 characters), far
    # below the body's: the body is what gets trimmed.
    assert len(dodaios_harness.SYSTEM_PREAMBLE) < 8500
    compact = dodaios_harness.compact_identity(long_text, max_chars=8800)
    assert len(compact) <= 8900
    assert compact.endswith(dodaios_harness.SYSTEM_PREAMBLE)
    assert "…" in compact


async def test_a_society_seat_closes_with_the_society_preamble_kept_whole():
    text = await dodaios_harness.identity_prompt(
        user_text="hi", history=[], resume=None, prompt_override="## You are Scout\n" * 2000
    )
    assert text.endswith(dodaios_harness.SOCIETY_PREAMBLE)
    assert "same assistant" not in text and "by voice" not in text
    compact = dodaios_harness.compact_identity(text, max_chars=4000)
    assert len(compact) <= 4100
    assert compact.endswith(dodaios_harness.SOCIETY_PREAMBLE)


def test_the_identity_file_lives_in_the_app_data_dir_and_is_removed(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(dodaios_harness, "identity_dir", lambda: tmp_path / "identity")
    path = dodaios_harness.write_identity_file("who I am", turn_id="turn-1")
    assert path.parent == tmp_path / "identity" and path.read_text(encoding="utf-8") == "who I am"
    dodaios_harness.remove_identity_file(path)
    assert not path.exists()
    dodaios_harness.remove_identity_file(path)  # twice is fine


# --------------------------------------------------------- what each CLI gets


def _identity(tmp_path: Path) -> dodaios_harness.Identity:
    path = tmp_path / "id.md"
    path.write_text("FULL IDENTITY", encoding="utf-8")
    return dodaios_harness.Identity(
        session_id="sess-1", text="FULL IDENTITY", compact="SHORT IDENTITY", path=path
    )


def test_claude_takes_the_identity_as_a_file_and_names_the_session(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(runner_cli.dodaios_harness, "control_key", lambda: "k")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    plan = runner_cli.plan_claude(
        prompt="hi",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="ask",
        resume=None,
        identity=_identity(tmp_path),
    )
    argv = plan.argv
    assert "--append-system-prompt-file" in argv
    assert argv[argv.index("--append-system-prompt-file") + 1] == str(tmp_path / "id.md")
    assert "--append-system-prompt" not in argv
    config = argv[argv.index("--mcp-config") + 1]
    assert dodaios_harness.HEADER_NAME in config and "sess-1" in config
    assert plan.stdin_text and "FULL IDENTITY" not in plan.stdin_text


def test_claude_without_identity_spawns_exactly_as_before(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(runner_cli.dodaios_harness, "control_key", lambda: "k")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    plan = runner_cli.plan_claude(
        prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="ask", resume=None
    )
    assert "--append-system-prompt" in plan.argv
    assert "--append-system-prompt-file" not in plan.argv
    assert dodaios_harness.HEADER_NAME not in plan.argv[plan.argv.index("--mcp-config") + 1]


def test_a_coding_thread_may_spawn_sub_agents(monkeypatch, tmp_path: Path):
    """A coding thread (no assistant identity) keeps the CLI's own sub-agents.

    The assistant chat's "spawn no sub-agents" rule, appended here too, made
    Claude Code refuse the sub-agents the person had asked for (2026-11-02).
    """
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(runner_cli.dodaios_harness, "control_key", lambda: "k")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    plan = runner_cli.plan_claude(
        prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="ask", resume=None
    )
    appended = plan.argv[plan.argv.index("--append-system-prompt") + 1]
    # What it is told of the app's actions is for a thread that has them (test_app_tools.py).
    assert appended and dodaios_harness.CODING_PREAMBLE.startswith(appended)
    assert "sub-agent" not in dodaios_harness.CODING_PREAMBLE
    # The assistant's own chat is the lead: it delegates through the Dodaios tools.
    assert dodaios_harness.SYSTEM_PREAMBLE.endswith(
        "do not use your vendor's own sub-agent tool."
    )
    # No persona or reply-style rules in a coding thread: the CLI acts as in a terminal.
    for phrase in ("not technical", "No emojis", "prefer them over"):
        assert phrase not in appended


def test_an_identity_without_a_file_keeps_the_assistant_rule(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(runner_cli.dodaios_harness, "control_key", lambda: "k")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    ident = dodaios_harness.Identity(session_id="sess-1", text="x", compact="x", path=None)
    plan = runner_cli.plan_claude(
        prompt="hi",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="ask",
        resume=None,
        identity=ident,
    )
    appended = plan.argv[plan.argv.index("--append-system-prompt") + 1]
    assert appended == dodaios_harness.SYSTEM_PREAMBLE


def test_codex_gets_the_identity_on_stdin_and_the_session_header(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "codex_argv_prefix", lambda: ["codex"])
    monkeypatch.setattr(runner_cli, "read_codex_models", lambda: None)
    monkeypatch.setattr(runner_cli.dodaios_harness, "control_key", lambda: "k")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    plan = runner_cli.plan_codex(
        prompt="hi",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="ask",
        resume=None,
        identity=_identity(tmp_path),
    )
    assert plan.stdin_text and plan.stdin_text.startswith("<jarvis_identity>\nFULL IDENTITY")
    assert plan.stdin_text.endswith("hi")
    joined = " ".join(plan.argv)
    assert "http_headers" in joined and "sess-1" in joined
    # A resumed conversation already knows who it is.
    resumed = runner_cli.plan_codex(
        prompt="hi",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="ask",
        resume="thread-1",
        identity=_identity(tmp_path),
    )
    assert resumed.stdin_text == "hi"


def test_grok_takes_the_compact_identity_on_argv(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "grok_argv_prefix", lambda: ["grok"])
    plan = runner_cli.plan_grok(
        prompt="hi",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="ask",
        resume=None,
        identity=_identity(tmp_path),
    )
    prompt = plan.argv[plan.argv.index("-p") + 1]
    assert prompt.startswith("<jarvis_identity>\nSHORT IDENTITY") and prompt.endswith("hi")
    assert "--always-approve" in plan.argv
    assert "--permission-mode" not in plan.argv
    assert "--rules" in plan.argv
    assert plan.argv[plan.argv.index("--rules") + 1] == KEEP_GOING_ON_TOOL_FAILURE


def test_grok_plan_mode_does_not_auto_approve(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "grok_argv_prefix", lambda: ["grok"])
    plan = runner_cli.plan_grok(
        prompt="hi",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="plan",
        resume=None,
        identity=_identity(tmp_path),
    )
    assert plan.argv[plan.argv.index("--permission-mode") + 1] == "plan"
    assert "--always-approve" not in plan.argv
    assert plan.argv[plan.argv.index("--rules") + 1] == KEEP_GOING_ON_TOOL_FAILURE


def test_grok_with_identity_writes_a_project_mcp_config(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "grok_argv_prefix", lambda: ["grok"])
    monkeypatch.setattr(runner_cli.dodaios_harness, "control_key", lambda: "k")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    (tmp_path / ".grok").mkdir()
    (tmp_path / ".grok" / "config.toml").write_text(
        '[mcp_servers.linear]\nurl = "https://mcp.linear.app/mcp"\n',
        encoding="utf-8",
    )
    plan = runner_cli.plan_grok(
        prompt="hi",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="accept-edits",
        resume=None,
        identity=_identity(tmp_path),
    )
    config = (tmp_path / ".grok" / "config.toml").read_text(encoding="utf-8")
    assert "[mcp_servers.linear]" in config
    assert "https://mcp.linear.app/mcp" in config
    assert "[mcp_servers.dodaios]" in config
    assert config.count("[mcp_servers.dodaios]") == 1
    assert "/api/control/mcp/" in config
    assert 'bearer_token_env_var = "JARVIS_CONTROL_API_KEY"' in config
    assert "sess-1" in config
    assert plan.env["JARVIS_CONTROL_API_KEY"] == "k"
    # A second turn rewrites the Jarvis block instead of duplicating it.
    runner_cli.plan_grok(
        prompt="again",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="accept-edits",
        resume=None,
        identity=_identity(tmp_path),
    )
    again = (tmp_path / ".grok" / "config.toml").read_text(encoding="utf-8")
    assert again.count("[mcp_servers.dodaios]") == 1
    assert "[mcp_servers.linear]" in again


def test_agy_takes_the_identity_on_stdin(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "agy_argv_prefix", lambda: ["agy"])
    monkeypatch.setattr(runner_cli, "_agy_catalog_cached", lambda: None)
    plan = runner_cli.plan_agy(
        prompt="hi",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="ask",
        resume=None,
        identity=_identity(tmp_path),
    )
    assert plan.stdin_text and plan.stdin_text.startswith("<jarvis_identity>\nFULL IDENTITY")


def test_agy_with_identity_drops_a_workspace_plugin(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "agy_argv_prefix", lambda: ["agy"])
    monkeypatch.setattr(runner_cli, "_agy_catalog_cached", lambda: None)
    monkeypatch.setattr(runner_cli.dodaios_harness, "control_key", lambda: "k")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    plan = runner_cli.plan_agy(
        prompt="hi",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="accept-edits",
        resume=None,
        identity=_identity(tmp_path),
    )
    plugin = tmp_path / ".agents" / "plugins" / "jarvis-hands" / "mcp_config.json"
    payload = json.loads(plugin.read_text(encoding="utf-8"))
    # The file is written whole, so one mount is all it can hold.
    assert list(payload["mcpServers"]) == ["dodaios"]
    server = payload["mcpServers"]["dodaios"]
    assert server["serverUrl"].endswith("/api/control/mcp/")
    assert server["headers"]["Authorization"].startswith("Bearer jturn_")
    assert server["headers"][dodaios_harness.HEADER_NAME] == "sess-1"
    # It holds the control key: this account only, and only while the turn runs.
    if os.name != "nt":
        assert plugin.stat().st_mode & 0o077 == 0
    runner_cli._release_plan(plan)
    assert not plugin.exists()


def test_the_control_key_is_in_no_project_file_and_the_turns_key_goes_after_a_restart_too(
    monkeypatch, tmp_path: Path
):
    """An agent commits what lies in its folder; a turn that outlived the app lost its cleanup."""
    from dodaios.core import control_key
    from dodaios.core.protocols import ChatTurn, current_chat_turn

    monkeypatch.setattr(control_key, "get_control_key", lambda: "k-canary")
    monkeypatch.setattr(runner_cli, "agy_argv_prefix", lambda: ["agy"])
    monkeypatch.setattr(runner_cli, "cursor_argv_prefix", lambda: ["cursor-agent"])
    monkeypatch.setattr(runner_cli, "_agy_catalog_cached", lambda: None)
    monkeypatch.setattr(runner_cli.dodaios_harness, "control_key", lambda: "k-canary")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    cursor = tmp_path / ".cursor" / "mcp.json"
    cursor.parent.mkdir()
    cursor.write_text('{"mcpServers": {"mine": {"url": "https://example.test"}}}')
    identity = _identity(tmp_path)
    turn = current_chat_turn.set(ChatTurn(identity.session_id, "t1", "hi", True, "", span_id="t1"))
    for planner in (runner_cli.plan_agy, runner_cli.plan_cursor):
        plan = planner(
            prompt="hi",
            cwd=tmp_path,
            model="",
            effort="",
            permission_mode="plan",
            resume=None,
            identity=identity,
        )
        path = turn_module._temp_cleanup_path(plan)
        written = Path(path).read_text(encoding="utf-8")
        assert "k-canary" not in written
        (key,) = re.findall(r"Bearer (jturn_[^\"]+)", written)
        assert control_key.turn_of_key(key) == (identity.session_id, "t1")
        dodaios_harness.remove_turn_config(Path(path))
    current_chat_turn.reset(turn)
    left = [p for p in tmp_path.rglob("*") if p.is_file() and "jturn_" in p.read_text("utf-8")]
    assert left == []
    assert list(json.loads(cursor.read_text(encoding="utf-8"))["mcpServers"]) == ["mine"]


# ------------------------------------------------------- the session header


def test_the_mcp_route_reads_the_session_header_and_ignores_junk():
    scope = {"headers": [(b"x-jarvis-chat-session", b"0123abcd"), (b"authorization", b"Bearer k")]}
    assert mcp_server_routes.session_ref(scope) == "0123abcd"
    assert mcp_server_routes.session_ref({"headers": []}) is None
    assert mcp_server_routes.session_ref({"headers": [(b"x-jarvis-chat-session", b"../x")]}) is None


@pytest.mark.parametrize(
    "value",
    [
        "society:nala",
        "society:gmail-agent",
        "society:reddit-community-agent:routine:task123:exec456",
        "sess-1",
        "0123abcd",
    ],
)
def test_session_header_preserves_canonical_chat_scopes(value):
    assert (
        mcp_server_routes.session_ref({"headers": [(b"x-jarvis-chat-session", value.encode())]})
        == value
    )


@pytest.mark.parametrize(
    "value",
    [
        "society:",
        "society:../nala",
        "society:nala:other",
        "other:nala",
        "society:nala\r\nx-evil: yes",
        "society:-nala",
        "society:" + "a" * 121,
        "é",
        "a" * 65,
    ],
)
def test_session_header_rejects_malformed_scopes(value):
    assert (
        mcp_server_routes.session_ref(
            {"headers": [(b"x-jarvis-chat-session", value.encode("latin-1"))]}
        )
        is None
    )


def test_the_tool_server_names_the_chats_card_for_a_session_request():
    assert server.approval_snapshot() == {}
    token = server.CHAT_SESSION_REF.set("sess-9")
    try:
        snapshot = server.approval_snapshot()
    finally:
        server.CHAT_SESSION_REF.reset(token)
    assert snapshot["approval_surface"] == "interactive"
    assert snapshot["approval_ref"] == "agent-chat:sess-9"
    assert snapshot["approval_timeout_s"] == server.CHAT_APPROVAL_TIMEOUT_S


def test_the_config_names_the_header_only_with_a_session(monkeypatch):
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: "k")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    plain = dodaios_harness.mcp_config_json() or ""
    named = dodaios_harness.mcp_config_json("sess-2") or ""
    assert dodaios_harness.HEADER_NAME not in plain
    assert dodaios_harness.HEADER_NAME in named and "sess-2" in named
    assert "${JARVIS_CONTROL_API_KEY}" in named, "the key still travels by env, never in the config"
    assert not any("http_headers" in a for a in dodaios_harness.codex_config_args())
    assert any("http_headers" in a for a in dodaios_harness.codex_config_args("sess-2"))
