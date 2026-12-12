"""The wake phrase starts a call without changing the assistant identity."""
from __future__ import annotations

from dodaios.brain.manager import BrainManager
from dodaios.core.config import load_config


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
    cfg.trigger.wake_word.phrase = wake_phrase
    m._config = cfg
    return m


def test_wake_phrases_do_not_override_the_assistant_name() -> None:
    for phrase in ("Hey Jarvis", "Micron", "Hey Computer", ""):
        prompt = _manager_with_name(wake_phrase=phrase)._build_system_prompt()
        assert "YOUR NAME IS DODAIOS" in prompt
        for other in ("JARVIS", "MICRON", "COMPUTER"):
            assert f"YOUR NAME IS {other}" not in prompt
