"""Tests for resolve_assistant_name — fixed 'Dodaios' assistant identity."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from dodaios.brain.assistant_name import (
    FIXED_ASSISTANT_NAME,
    agent_brand,
    agent_brand_from_name,
    resolve_assistant_name,
)


def _cfg(*, persona_name: str = "", wake_phrase: str | None = None) -> SimpleNamespace:
    trigger = SimpleNamespace(
        wake_word=SimpleNamespace(phrase=wake_phrase) if wake_phrase is not None else None
    )
    return SimpleNamespace(
        persona=SimpleNamespace(name=persona_name),
        trigger=trigger,
    )


@pytest.mark.parametrize(
    "phrase",
    [
        "Hey Jarvis",
        "Jarvis",
        "Micron",
        "micron",
        "Hey Athena",
        "Alexa",
        "Hey Computer",
        "ok friday",
        "",
        "   ",
        None,
    ],
)
def test_name_is_always_dodaios_regardless_of_wake_phrase(phrase: str | None) -> None:
    assert resolve_assistant_name(_cfg(wake_phrase=phrase)) == FIXED_ASSISTANT_NAME
    assert resolve_assistant_name(_cfg(wake_phrase=phrase)) == "Dodaios"


def test_legacy_persona_name_is_ignored() -> None:
    cfg = _cfg(persona_name="Friday", wake_phrase="Hey Computer")
    assert resolve_assistant_name(cfg) == "Dodaios"
    assert resolve_assistant_name(_cfg(persona_name="Friday", wake_phrase="")) == "Dodaios"


def test_handles_empty_or_none_config() -> None:
    assert resolve_assistant_name(SimpleNamespace()) == "Dodaios"
    assert resolve_assistant_name(None) == "Dodaios"


def test_agent_brand_is_always_dodaios_agent() -> None:
    assert agent_brand(_cfg(wake_phrase="Hey Ruben")) == "Dodaios-Agent"
    assert agent_brand(None) == "Dodaios-Agent"
    assert agent_brand_from_name("") == "Dodaios-Agent"
    assert agent_brand_from_name("Athena") == "Dodaios-Agent"
