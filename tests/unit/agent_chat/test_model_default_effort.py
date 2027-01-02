"""Per-model default effort resolution across live CLI metadata, model families, and fallbacks."""

from __future__ import annotations

from dodaios.agent_chat.cli_catalog import parse_codex_models
from dodaios.agent_chat.effort import default_effort_for_model
from dodaios.agent_chat.runner_cli.grok import _cached_model_row
from dodaios.ui.web.team_thread_routes import _model_options


def test_default_effort_prefers_live_explicit_metadata() -> None:
    assert (
        default_effort_for_model(
            "openai-codex",
            "gpt-6.2-sol",
            ["low", "medium", "high", "xhigh", "max", "ultra"],
            explicit="low",
        )
        == "low"
    )
    assert (
        default_effort_for_model(
            "grok-build",
            "grok-4.7",
            ["", "low", "medium", "high", "xhigh"],
            explicit="high",
        )
        == "high"
    )


def test_default_effort_handles_claude_families_and_future_versions() -> None:
    full = ("low", "medium", "high", "xhigh", "max", "ultracode")
    assert default_effort_for_model("claude-api", "claude-opus-5-5", full) == "xhigh"
    assert default_effort_for_model("claude-api", "claude-opus-6", full) == "xhigh"
    assert default_effort_for_model("claude-api", "claude-fable-5-2", full) == "medium"
    assert default_effort_for_model("claude-api", "claude-fable-5-3", full) == "medium"
    assert default_effort_for_model("claude-api", "claude-sonnet-5-5", full) == "high"
    assert (
        default_effort_for_model("claude-api", "claude-opus-4-6", ("low", "medium", "high", "max"))
        == "high"
    )
    # A model with no effort knob stays empty.
    assert default_effort_for_model("claude-api", "claude-haiku-4-5-20251001", ()) == ""


def test_default_effort_falls_back_cleanly_for_unknown_models_and_aggregators() -> None:
    # Future unknown model series falls back to the provider default, snapped onto the ladder.
    assert (
        default_effort_for_model("gemini", "gemini-5-next", ["low", "medium", "high"])
        == "medium"
    )
    assert default_effort_for_model("antigravity", "gemini-4-pro", ["low", "high"]) == "low"
    assert (
        default_effort_for_model("claude-api", "claude-nova-9", ["low", "medium", "high"])
        == "high"
    )
    # Aggregators have no single honest default unless the model declares one.
    assert default_effort_for_model("openrouter", "vendor/unknown-model") == ""
    assert default_effort_for_model("ollama", "local-model:latest") == ""


def test_parse_codex_models_forwards_default_reasoning_effort() -> None:
    rows = parse_codex_models(
        [
            {
                "id": "gpt-6.2-sol",
                "displayName": "GPT-6.2-Sol",
                "defaultReasoningEffort": "low",
                "supportedReasoningEfforts": [
                    {"reasoningEffort": "low"},
                    {"reasoningEffort": "medium"},
                    {"reasoningEffort": "high"},
                ],
            },
            {
                "id": "gpt-7-future",
                "displayName": "GPT-7 Future",
                "defaultReasoningEffort": "xhigh",
                "supportedReasoningEfforts": [
                    {"reasoningEffort": "medium"},
                    {"reasoningEffort": "xhigh"},
                ],
            },
        ]
    )
    assert [row["default_effort"] for row in rows] == ["low", "xhigh"]


def test_grok_cached_model_row_extracts_default_effort() -> None:
    row = _cached_model_row(
        {
            "info": {
                "id": "grok-4.7",
                "name": "Grok 4.7",
                "reasoning_effort": "high",
                "reasoning_efforts": [
                    {"id": "xhigh", "value": "xhigh", "default": False},
                    {"id": "high", "value": "high", "default": True},
                    {"id": "medium", "value": "medium", "default": False},
                ],
            }
        }
    )
    assert row is not None
    assert row["default_effort"] == "high"


def test_team_model_options_include_resolved_default_effort() -> None:
    options = _model_options(
        {
            "id": "claude-api",
            "effort_levels": ["low", "medium", "high", "xhigh", "max"],
            "curated_models": [
                {"id": "claude-opus-5-5", "label": "Claude Opus 5.5"},
                {"id": "claude-fable-5-2", "label": "Claude Fable 5.2"},
                {"id": "claude-haiku-4-5-20251001", "label": "Claude Haiku 4.5", "efforts": []},
            ],
        }
    )
    by_id = {opt["id"]: opt for opt in options}
    assert by_id["claude-opus-5-5"]["default_effort"] == "xhigh"
    assert by_id["claude-fable-5-2"]["default_effort"] == "medium"
    assert by_id["claude-haiku-4-5-20251001"]["default_effort"] == ""
