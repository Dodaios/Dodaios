"""Ollama coding seats must keep the original model and never borrow a login."""

from __future__ import annotations

import json

import pytest

from dodaios.agent_chat import ollama_coding as coding
from dodaios.agent_chat.catalog import OLLAMA_IDS, offers
from dodaios.agent_chat.runner_cli.base import CliPlan, CliUnavailable
from dodaios.agent_chat.service import resolve_runner
from dodaios.brain.ollama_inventory import OllamaServerError
from dodaios.ui.web.agent_chat_routes.catalog import _catalog_rows

ROOT = "http://127.0.0.1:11434"
MODEL = "org/code:4b"


def test_coding_seats_share_one_inventory_and_keep_runner_permissions() -> None:
    rows = [r for r in _catalog_rows("agent", {}) if r.get("harness")]
    assert {r["id"] for r in rows} == OLLAMA_IDS
    assert {r["runner"] for r in rows} == {"api", "codex-cli", "opencode-cli", "claude-cli"}
    assert [r["harness_agent"] for r in rows if r["default_harness"]] == ["claude"]
    assert [r["harness_agent"] for r in rows if r["harness_agent"]] == [
        "claude",
        "codex",
        "opencode",
    ]
    for row in rows:
        assert row["model_source_id"] == "ollama" and row["keyless"]
        assert row["permission_modes"] and not row["speed_picker"]
        assert row["default_permission_mode"] in {"ask", "default", "approve-for-me"}
        assert offers("agent", row["id"])
        assert resolve_runner(row["id"]) == row["runner"]
        if row["runner"] != "api":
            assert not offers("jarvis", row["id"])


@pytest.mark.parametrize("runner", ["codex-cli", "claude-cli", "opencode-cli"])
def test_scoped_plan(runner: str) -> None:
    plan = CliPlan(
        ["cli", "exec", "--model", MODEL, "--resume", "conversation"],
        {"OPENCODE_CONFIG_CONTENT": '{"mcp":{"existing":{}}}'},
        None,
        "test",
        None,
    )
    coding.bind_plan(plan, runner, ROOT, MODEL)
    assert "conversation" in plan.argv
    if runner == "codex-cli":
        assert f'model_providers.dodaios_ollama.base_url="{ROOT}/v1"' in plan.argv
        assert 'model_provider="dodaios_ollama"' in plan.argv
    elif runner == "claude-cli":
        assert plan.env["ANTHROPIC_BASE_URL"] == ROOT
        assert plan.env["CLAUDE_CODE_SUBAGENT_MODEL"] == MODEL
        assert not plan.env["ANTHROPIC_API_KEY"]
    else:
        config = json.loads(plan.env["OPENCODE_CONFIG_CONTENT"])
        assert config["model"] == config["small_model"] == f"dodaios-ollama/{MODEL}"
        assert config["enabled_providers"] == ["dodaios-ollama"]
        assert "existing" in config["mcp"]


def test_rejects_missing_model_binding() -> None:
    with pytest.raises(CliUnavailable):
        coding.bind_plan(CliPlan(["cli"], {}, None, "test", None), "codex-cli", ROOT, MODEL)


@pytest.mark.asyncio
async def test_checked_model(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.brain.ollama_inventory import _from_tags_row, _merge_show

    async def inventory(root: str, selected: str):
        assert root == ROOT
        if selected == "missing":
            return []
        caps = ["completion"] if selected == "chat" else ["completion", "tools"]
        return [
            _merge_show(
                _from_tags_row({"name": selected}),
                {"capabilities": caps, "remote_host": "remote" if selected != MODEL else ""},
            )
        ]

    monkeypatch.setattr(coding, "server_root", lambda: ROOT)
    monkeypatch.setattr(coding, "coding_models", inventory)
    assert await coding.checked_root(MODEL, False) == ROOT
    assert await coding.checked_root("code:cloud", False) == ROOT
    for model in ("", "missing", "chat", "remote-alias"):
        with pytest.raises(OllamaServerError):
            await coding.checked_root(model, False)
    with pytest.raises(OllamaServerError):
        await coding.checked_root(MODEL, True)
    monkeypatch.setattr(coding, "server_root", lambda: "https://remote.invalid")
    with pytest.raises(OllamaServerError):
        await coding.checked_root(MODEL, False)
