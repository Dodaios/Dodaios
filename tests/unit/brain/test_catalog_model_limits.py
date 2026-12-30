"""The model catalog keeps the limits a provider declares."""

import pytest

from dodaios.brain.model_catalog import (
    ModelCatalog,
    ModelInfo,
    parse_models_response,
)


def test_catalog_metadata_survives_restart(tmp_path):
    path = tmp_path / "catalog.json"
    catalog = ModelCatalog(cache_path=path)
    catalog._cache["ollama"] = (
        1.0,
        [ModelInfo("small:latest", "Small", context_length=8192, max_output_tokens=1024)],
    )
    catalog._save_cache()
    restored = ModelCatalog(cache_path=path).cached_model("ollama", "small")
    assert restored.context_length == 8192 and restored.max_output_tokens == 1024


@pytest.mark.parametrize(
    "provider,payload,expected",
    [
        (
            "gemini",
            {
                "models": [
                    {"name": "models/small", "inputTokenLimit": 16384, "outputTokenLimit": 2048}
                ]
            },
            (16384, 2048),
        ),
        (
            "openrouter",
            {
                "data": [
                    {
                        "id": "large",
                        "context_length": 1000000,
                        "top_provider": {"max_completion_tokens": 65536},
                    }
                ]
            },
            (1000000, 65536),
        ),
        (
            "local-openai",
            {"data": [{"id": "small", "context_window": 8192, "max_output_tokens": 1024}]},
            (8192, 1024),
        ),
        (
            "openai",
            {"data": [{"id": "unknown", "context_length": True, "max_output_tokens": -1}]},
            (None, None),
        ),
    ],
)
def test_declared_limits_are_preserved_without_model_name_guesses(provider, payload, expected):
    row = parse_models_response(provider, payload)[0]
    assert (row.context_length, row.max_output_tokens) == expected
