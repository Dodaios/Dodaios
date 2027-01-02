"""Tests for presentation-only model pricing and usage hints (AP-21)."""

from __future__ import annotations

import pytest

from dodaios.brain import enrich_model_dict, resolve_model_presentation
from dodaios.brain.model_presentation import classify_use_case


@pytest.mark.parametrize(
    ("model_id", "label", "expected"),
    [
        ("claude-fable-5-2", "Claude Fable 5.2", "thinking"),
        ("claude-opus-5-5", "Claude Opus 5.5", "thinking"),
        ("claude-opus-5[1m]", "Claude Opus 5", "thinking"),
        ("opusplan", "Opus plans, Sonnet builds", "thinking"),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5", "coding"),
        ("claude-haiku-5-5", "Claude Haiku 5.5", "fast"),
        ("gpt-6.2-astra", "GPT-6.2 Astra", "thinking"),
        ("gpt-6.2-sol", "GPT-6.2 Sol", "coding"),
        ("gpt-6.1-terra", "GPT-6.1 Terra", "coding"),
        ("gpt-6-luna", "GPT-6 Luna", "fast"),
        ("gpt-4o", "GPT-4o", "everyday"),
        ("gpt-4o-mini", "GPT-4o Mini", "fast"),
        ("gemini-4-neon", "Gemini 4 Neon", "thinking"),
        ("gemini-4-carbon", "Gemini 4 Carbon", "coding"),
        ("gemini-4-hydrogen", "Gemini 4 Hydrogen", "everyday"),
        ("gemini-3.1-flash-lite", "Gemini 3.1 Flash-Lite", "fast"),
        ("grok-4.7-build-fast", "Grok 4.7 Build Fast", "coding"),
        ("grok-4.1-fast", "Grok 4.1 Fast", "fast"),
        ("glm-5.3", "GLM 5.3", "coding"),
        ("glm-5.3-flash", "GLM 5.3 Flash", "fast"),
        ("deepseek-reasoner", "DeepSeek Reasoner", "thinking"),
        ("deepseek-v4-pro", "DeepSeek v4 Pro", "coding"),
        ("deepseek-flash", "DeepSeek Flash", "fast"),
        ("custom-org-model-xyz", "Custom Model", None),
    ],
)
def test_classify_use_case(model_id: str, label: str, expected: str | None) -> None:
    assert classify_use_case(model_id, label) == expected


def test_metered_api_model_includes_exact_rates_and_tier() -> None:
    pres = resolve_model_presentation(
        model_id="claude-opus-5-5",
        label="Claude Opus 5.5",
        provider_id="claude-api",
        runner="api",
    )
    assert pres.pricing is not None
    assert pres.pricing.billing == "api"
    assert pres.pricing.input_per_mtok == 4.0
    assert pres.pricing.output_per_mtok == 20.0
    assert pres.pricing.cost_tier == "high"
    assert pres.use_case == "thinking"


def test_bracketed_context_suffix_resolves_base_rate() -> None:
    pres = resolve_model_presentation(
        model_id="claude-opus-5[1m]",
        label="Claude Opus 5",
        provider_id="claude-api",
        runner="api",
    )
    assert pres.pricing is not None
    assert pres.pricing.billing == "api"
    assert pres.pricing.input_per_mtok == 5.0
    assert pres.pricing.output_per_mtok == 25.0


def test_subscription_runner_is_never_free_and_keeps_reference_rates() -> None:
    pres = resolve_model_presentation(
        model_id="claude-sonnet-5-5",
        label="Claude Sonnet 5.5",
        provider_id="claude-api",
        runner="claude-cli",
    )
    assert pres.pricing is not None
    assert pres.pricing.billing == "subscription"
    assert pres.pricing.input_per_mtok == 2.0
    assert pres.pricing.output_per_mtok == 10.0
    assert pres.pricing.cost_tier == "medium"
    assert pres.use_case == "coding"


def test_subscription_runner_without_known_rate_omits_numbers() -> None:
    pres = resolve_model_presentation(
        model_id="brand-new-unpriced-sub-model",
        label="Brand New Model",
        provider_id="codex",
        runner="codex-cli",
    )
    assert pres.pricing is not None
    assert pres.pricing.billing == "subscription"
    assert pres.pricing.input_per_mtok is None
    assert pres.pricing.output_per_mtok is None
    assert pres.pricing.cost_tier is None


def test_local_provider_is_labelled_local_without_token_rates() -> None:
    pres = resolve_model_presentation(
        model_id="qwen2.5-coder:32b",
        label="Qwen 2.5 Coder 32B",
        provider_id="ollama",
        runner="api",
        keyless=True,
    )
    assert pres.pricing is not None
    assert pres.pricing.billing == "local"
    assert pres.pricing.input_per_mtok is None
    assert pres.pricing.output_per_mtok is None
    assert pres.pricing.cost_tier == "free"
    assert pres.use_case == "coding"


@pytest.mark.parametrize(
    ("model_id", "label"),
    [
        ("meta-llama/llama-4:free", "Llama 4 (free)"),
        ("nemotron-3-ultra-free", "Nemotron 3 Ultra Free"),
        ("opencode/big-pickle", "Big Pickle"),
        ("glm-4.7-flash", "GLM 4.7 Flash"),
    ],
)
def test_explicit_free_models_are_labelled_free(model_id: str, label: str) -> None:
    pres = resolve_model_presentation(
        model_id=model_id,
        label=label,
        provider_id="openrouter",
        runner="api",
    )
    assert pres.pricing is not None
    assert pres.pricing.billing == "free"
    assert pres.pricing.input_per_mtok == 0.0
    assert pres.pricing.output_per_mtok == 0.0
    assert pres.pricing.cost_tier == "free"


def test_unknown_api_model_omits_pricing_instead_of_fabricating_zero() -> None:
    pres = resolve_model_presentation(
        model_id="totally-unknown-vendor-model-999",
        label="Unknown 999",
        provider_id="openai",
        runner="api",
    )
    assert pres.pricing is None
    assert pres.use_case is None


def test_enrich_model_dict_does_not_mutate_input_and_prefers_live_rates() -> None:
    original = {"id": "acme/live-sonnet", "label": "Acme Live Sonnet"}
    enriched = enrich_model_dict(
        original,
        provider_id="openrouter",
        runner="api",
        rates=(1.25, 6.5),
    )
    assert "pricing" not in original
    assert enriched["use_case"] == "coding"
    assert enriched["pricing"] == {
        "billing": "api",
        "input_per_mtok": 1.25,
        "output_per_mtok": 6.5,
        "cost_tier": "medium",
    }


def test_provider_route_brain_model_info_attaches_presentation() -> None:
    from dodaios.brain.curated_models import ModelInfo
    from dodaios.ui.web.provider_routes import _brain_model_info

    info = _brain_model_info(
        ModelInfo(id="claude-haiku-5-5", label="Claude Haiku 5.5"),
        provider_id="claude-api",
    )
    assert info.use_case == "fast"
    assert info.pricing is not None
    assert info.pricing.billing == "api"
    assert info.pricing.input_per_mtok == 0.10
    assert info.pricing.output_per_mtok == 0.50
    assert info.pricing.cost_tier == "low"


def test_enrich_model_dict_consumes_devin_embedded_rates_as_subscription() -> None:
    original = {
        "id": "swe-2.1",
        "label": "SWE-2.1",
        "efforts": ["low", "high", "max"],
        "input_per_mtok": 2.0,
        "output_per_mtok": 10.0,
    }
    enriched = enrich_model_dict(
        original,
        provider_id="devin",
        runner="devin-cli",
    )
    assert "input_per_mtok" in original
    assert "input_per_mtok" not in enriched
    assert "output_per_mtok" not in enriched
    assert enriched["use_case"] == "coding"
    assert enriched["pricing"] == {
        "billing": "subscription",
        "input_per_mtok": 2.0,
        "output_per_mtok": 10.0,
        "cost_tier": "medium",
    }
