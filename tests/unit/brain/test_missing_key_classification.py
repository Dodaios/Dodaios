"""A brain plugin without its key reads as a missing key, not as a network failure."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import dodaios.plugins.brain as brain_plugins
from dodaios.agent_chat.turn_errors import provider_down_reason
from dodaios.brain.manager import _classify_provider_error, _primary_provider_down_cause

#: The sentence each key-based plugin raises, read from the plugins themselves.
_RAISED = {
    path.stem: match.group(0)
    for path in Path(brain_plugins.__file__).parent.glob("*.py")
    if (match := re.search(r"No \w+ API key found", path.read_text(encoding="utf-8")))
}


def test_the_key_based_plugins_are_covered() -> None:
    assert {"claude_api", "openai", "gemini", "openrouter"} <= set(_RAISED)


@pytest.mark.parametrize("plugin", sorted(_RAISED))
def test_a_plugin_without_its_key_is_a_missing_key(plugin: str) -> None:
    assert _classify_provider_error(_RAISED[plugin], default="call_fail") == "missing_key"


def test_the_failed_turn_names_the_missing_key() -> None:
    error = "No Anthropic API key found. Please set one via the wizard."
    kind = _classify_provider_error(error, default="init_fail")
    cause = _primary_provider_down_cause([("claude-api", "", kind, error)])
    assert provider_down_reason(cause).startswith("No API key is set for this model.")
