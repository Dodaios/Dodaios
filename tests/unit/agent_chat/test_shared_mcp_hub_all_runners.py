"""Shared Dodaios MCP hub wiring across every local coding-agent runner.

Verifies that coding threads and identity turns mount Dodaios' single
``/api/control/assistant-tools/`` hub across OpenCode, Kimi, Cursor, Antigravity,
and Grok without leaking the control key into argv or leaving temporary files
behind in a user's workspace. (Devin ACP no longer injects MCP servers in
``runner_cli/devin.py`` as of v7.4.0.)
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dodaios import devin_auth
from dodaios.agent_chat import dodaios_harness, remote_cli
from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.runner_cli.base import _REMOTE_PLANNING
from dodaios.core import runtime_refs

_SECRET = "super-secret-control-key-42"  # noqa: S105 — test dummy key
_URL = "http://127.0.0.1:47821"


@pytest.fixture(autouse=True)
def _hub_ready(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(rc, "opencode_argv_prefix", lambda: ["opencode"])
    monkeypatch.setattr(rc, "kimi_argv_prefix", lambda: ["kimi"])
    monkeypatch.setattr(rc, "cursor_argv_prefix", lambda: ["agent"])
    monkeypatch.setattr(rc, "agy_argv_prefix", lambda: ["agy"])
    monkeypatch.setattr(rc, "grok_argv_prefix", lambda: ["grok"])
    monkeypatch.setattr(rc, "devin_argv_prefix", lambda: ["devin"])
    monkeypatch.setattr(rc, "_agy_catalog_cached", lambda: None)
    monkeypatch.setattr(rc, "_account_env", lambda _platform: {})
    monkeypatch.setattr(rc, "_registry_env", lambda _agent, base: dict(base))
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: _SECRET)
    monkeypatch.setattr(devin_auth, "login_present", lambda: True)
    runtime_refs.set_api_base_url(_URL)
    yield
    runtime_refs._reset_for_tests()


def _identity(tmp_path: Path, session_id: str = "lead-1") -> dodaios_harness.Identity:
    path = tmp_path / "id.md"
    path.write_text("IDENTITY", encoding="utf-8")
    return dodaios_harness.Identity(session_id=session_id, text="x", compact="x", path=path)


def test_opencode_mounts_dodaios_hub_in_env_and_merges_existing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    existing_cfg = json.dumps({"theme": "dark", "mcp": {"own": {"type": "local"}}})
    monkeypatch.setattr(
        rc,
        "_registry_env",
        lambda _agent, base: {
            **base,
            "OPENCODE_CONFIG_CONTENT": existing_cfg,
        },
    )
    plan = rc.plan_opencode(
        prompt="hello", cwd=tmp_path, model="", effort="", permission_mode="auto", resume=None
    )
    assert _SECRET not in " ".join(plan.argv)
    cfg = json.loads(plan.env["OPENCODE_CONFIG_CONTENT"])
    assert cfg["theme"] == "dark"
    assert "own" in cfg["mcp"]
    dodaios_entry = cfg["mcp"]["dodaios"]
    assert dodaios_entry["type"] == "remote"
    assert dodaios_entry["url"] == f"{_URL}/api/control/assistant-tools/"
    assert dodaios_entry["headers"]["Authorization"] == f"Bearer {_SECRET}"
    assert cfg["permission"]["dodaios_*"] == "allow"

    with_id = rc.plan_opencode(
        prompt="hello",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="auto",
        resume=None,
        identity=_identity(tmp_path, "society:builder"),
    )
    id_cfg = json.loads(with_id.env["OPENCODE_CONFIG_CONTENT"])
    assert id_cfg["mcp"]["dodaios"]["headers"][dodaios_harness.HEADER_NAME] == "society:builder"


def test_kimi_writes_private_mcp_file_and_cleans_it_up(tmp_path: Path) -> None:
    plan = rc.plan_kimi(
        prompt="hello", cwd=tmp_path, model="", effort="", permission_mode="auto", resume=None
    )
    assert _SECRET not in " ".join(plan.argv)
    assert "--mcp-config-file" in plan.argv
    cfg_path = Path(plan.argv[plan.argv.index("--mcp-config-file") + 1])
    assert cfg_path.is_file()
    doc = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert doc["mcpServers"]["dodaios"]["url"] == f"{_URL}/api/control/assistant-tools/"
    assert doc["mcpServers"]["dodaios"]["headers"]["Authorization"] == f"Bearer {_SECRET}"
    assert plan.after_turn is not None
    plan.after_turn()
    assert not cfg_path.exists()

    # Remote rewrite strips the local temp path.
    rewritten = remote_cli.remote_argv(
        plan.argv, binary="kimi", local_cwd=str(tmp_path), remote_cwd="/remote"
    )
    assert "--mcp-config-file" not in rewritten


def test_cursor_mounts_and_restores_project_mcp_json(tmp_path: Path) -> None:
    # 1. Workspace with no .cursor/ directory: created for the turn, removed afterwards.
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    plan = rc.plan_cursor(
        prompt="hello", cwd=fresh, model="", effort="", permission_mode="auto", resume=None
    )
    assert _SECRET not in " ".join(plan.argv)
    assert "--approve-mcps" in plan.argv
    cfg = fresh / ".cursor" / "mcp.json"
    assert cfg.is_file()
    assert json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["dodaios"]["url"] == (
        f"{_URL}/api/control/assistant-tools/"
    )
    assert plan.after_turn is not None
    plan.after_turn()
    assert not cfg.exists()
    assert not (fresh / ".cursor").exists()

    # 2. Workspace with an existing .cursor/mcp.json: user's servers survive & original is restored.
    existing = tmp_path / "existing"
    (existing / ".cursor").mkdir(parents=True)
    original = json.dumps({"mcpServers": {"custom": {"command": "uvx", "args": ["tool"]}}})
    (existing / ".cursor" / "mcp.json").write_text(original, encoding="utf-8")
    plan2 = rc.plan_cursor(
        prompt="hello", cwd=existing, model="", effort="", permission_mode="auto", resume=None
    )
    assert "--approve-mcps" not in plan2.argv
    during = json.loads((existing / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
    assert "custom" in during["mcpServers"] and "dodaios" in during["mcpServers"]
    assert plan2.after_turn is not None
    plan2.after_turn()
    assert (existing / ".cursor" / "mcp.json").read_text(encoding="utf-8") == original

    # 3. User edits during the turn are never overwritten on cleanup.
    edited = tmp_path / "edited"
    edited.mkdir()
    plan3 = rc.plan_cursor(
        prompt="hello", cwd=edited, model="", effort="", permission_mode="auto", resume=None
    )
    user_edit = '{"mcpServers": {"added_mid_turn": {"command": "echo"}}}'
    (edited / ".cursor" / "mcp.json").write_text(user_edit, encoding="utf-8")
    assert plan3.after_turn is not None
    plan3.after_turn()
    assert (edited / ".cursor" / "mcp.json").read_text(encoding="utf-8") == user_edit


def test_agy_and_grok_coding_threads_mount_hub_and_clean_workspace(tmp_path: Path) -> None:
    agy_dir = tmp_path / "agy_ws"
    agy_dir.mkdir()
    agy_plan = rc.plan_agy(
        prompt="hello", cwd=agy_dir, model="", effort="", permission_mode="auto", resume=None
    )
    plugins = list((agy_dir / ".agents" / "plugins").glob("jarvis-hands-*"))
    assert len(plugins) == 1
    mcp_doc = json.loads((plugins[0] / "mcp_config.json").read_text(encoding="utf-8"))
    assert mcp_doc["mcpServers"]["dodaios"]["serverUrl"] == f"{_URL}/api/control/assistant-tools/"
    assert agy_plan.after_turn is not None
    agy_plan.after_turn()
    assert not (agy_dir / ".agents").exists()

    grok_dir = tmp_path / "grok_ws"
    grok_dir.mkdir()
    grok_plan = rc.plan_grok(
        prompt="hello", cwd=grok_dir, model="", effort="", permission_mode="auto", resume=None
    )
    toml_path = grok_dir / ".grok" / "config.toml"
    assert toml_path.is_file()
    toml_text = toml_path.read_text(encoding="utf-8")
    assert "[mcp_servers.dodaios]" in toml_text
    assert _SECRET not in toml_text
    assert grok_plan.env[dodaios_harness.KEY_ENV_VAR] == _SECRET
    assert grok_plan.after_turn is not None
    grok_plan.after_turn()
    assert not (grok_dir / ".grok").exists()


def test_remote_planning_writes_no_local_mcp_files(tmp_path: Path) -> None:
    token = _REMOTE_PLANNING.set(True)
    try:
        op = rc.plan_opencode(
            prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="auto", resume=None
        )
        assert "OPENCODE_CONFIG_CONTENT" not in op.env

        km = rc.plan_kimi(
            prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="auto", resume=None
        )
        assert "--mcp-config-file" not in km.argv

        cu = rc.plan_cursor(
            prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="auto", resume=None
        )
        assert "--approve-mcps" not in cu.argv
        assert not (tmp_path / ".cursor").exists()

        ag = rc.plan_agy(
            prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="auto", resume=None
        )
        assert ag.after_turn is None and not (tmp_path / ".agents").exists()

        gr = rc.plan_grok(
            prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="auto", resume=None
        )
        assert gr.after_turn is None and not (tmp_path / ".grok").exists()
    finally:
        _REMOTE_PLANNING.reset(token)


def test_without_control_key_no_runner_mounts_mcp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: None)
    assert "OPENCODE_CONFIG_CONTENT" not in rc.plan_opencode(
        prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="auto", resume=None
    ).env
    assert "--mcp-config-file" not in rc.plan_kimi(
        prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="auto", resume=None
    ).argv
    assert "--approve-mcps" not in rc.plan_cursor(
        prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="auto", resume=None
    ).argv
    assert not (tmp_path / ".cursor").exists()
    assert not (tmp_path / ".agents").exists()
    assert not (tmp_path / ".grok").exists()
