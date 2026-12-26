r"""Skill system: Markdown-based user extensions for Jarvis.

Skills are SKILL.md files with a YAML frontmatter + body. They are
loaded from the skill root directory (`user_skills_dir()`, typically
`%LOCALAPPDATA%\Jarvis\skills`), validated, held in the `SkillRegistry`,
and executed by the `SkillRunner`.

Unlike plugins (entry_points), skills are **files** — no
`pip install` needed, hot-reload via watchdog, voice/hotkey/cron triggers.
"""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from .loader import discover_skills, parse_skill
from .registry import SkillRegistry
from .schema import (
    Skill,
    SkillCompleted,
    SkillFailed,
    SkillFrontmatter,
    SkillLifecycleState,
    SkillResult,
    SkillRiskPolicy,
    SkillStarted,
    SkillStepExecuted,
    SkillTrigger,
)

if TYPE_CHECKING:
    from .deduplicator import find_duplicates, jaccard
    from .lifecycle import LifecycleManager
    from .runner import SkillRunner
    from .trigger_matcher import TriggerMatcher
    from .validator import ValidationReport, validate_skill

# Lazy exports keep heavy optional graphs (GitPython via lifecycle, Jinja2/safety
# via runner) off the boot critical path when callers only import SkillRegistry
# or bootstrap.
_LAZY: dict[str, str] = {
    "LifecycleManager": "lifecycle",
    "SkillRunner": "runner",
    "TriggerMatcher": "trigger_matcher",
    "ValidationReport": "validator",
    "validate_skill": "validator",
    "find_duplicates": "deduplicator",
    "jaccard": "deduplicator",
}


def __getattr__(name: str) -> Any:
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod = importlib.import_module(f".{module_name}", __name__)
    value = getattr(mod, name)
    globals()[name] = value
    return value


__all__ = [
    "Skill",
    "SkillFrontmatter",
    "SkillLifecycleState",
    "SkillRiskPolicy",
    "SkillTrigger",
    "SkillStarted",
    "SkillStepExecuted",
    "SkillCompleted",
    "SkillFailed",
    "SkillResult",
    "SkillRegistry",
    "SkillRunner",
    "TriggerMatcher",
    "LifecycleManager",
    "ValidationReport",
    "validate_skill",
    "parse_skill",
    "discover_skills",
    "find_duplicates",
    "jaccard",
]
