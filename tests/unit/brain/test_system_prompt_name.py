"""Legacy wake settings must not change the fixed spoken identity."""

from __future__ import annotations

import pytest

from dodaios.brain.manager import BrainManager
from dodaios.core.config import WakeWordConfig, load_config


def _manager_with_name(*, wake_phrase: str = "Hey Jarvis") -> BrainManager:
    """A BrainManager with __init__ bypassed — only the attrs the prompt needs."""
    m = BrainManager.__new__(BrainManager)
    m._soul = None
    m._user_profile = None
    m._people = None
    m._core_memory = None
    m._system_prompt_extra = "ROUTER DISCIPLINE BLOCK"
    m._memory_context_suffix = ""
    m._reply_language = "auto"
    cfg = load_config()
    cfg.performance.cache_optimized_prompt = False
    cfg.trigger.wake_word = WakeWordConfig(phrase=wake_phrase)
    m._config = cfg
    return m


@pytest.mark.parametrize("old_phrase", ["Hey Jarvis", "Micron", "Hey Computer", ""])
def test_wake_migration_uses_one_identity_without_contradiction(old_phrase: str) -> None:
    prompt = _manager_with_name(wake_phrase=old_phrase)._build_system_prompt()
    assert "YOUR NAME IS DODAIOS" in prompt
    assert "YOUR NAME IS JARVIS" not in prompt
    assert "YOUR NAME IS MICRON" not in prompt
    assert "YOUR NAME IS COMPUTER" not in prompt
