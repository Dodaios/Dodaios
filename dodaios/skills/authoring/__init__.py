"""Writing user skills: the deterministic service, the draft writer and its lint.

A generated skill is ALWAYS written with ``state=draft``, even if the model
states ``active`` in the frontmatter (Plan-§AP-6).
"""
from __future__ import annotations

from .draft_writer import (
    DraftWriteResult,
    SlugError,
    UnsafeSkillError,
    safe_lint_skill_body,
    write_draft,
)
from .schema import SkillDraft
from .service import (
    SkillAuthoringError,
    SkillAuthoringService,
    SkillCreateRequest,
    body_has_instructions,
    render_skill_md,
    slugify,
)

__all__ = [
    "DraftWriteResult",
    "SkillAuthoringError",
    "SkillAuthoringService",
    "SkillCreateRequest",
    "SkillDraft",
    "SlugError",
    "UnsafeSkillError",
    "body_has_instructions",
    "render_skill_md",
    "safe_lint_skill_body",
    "slugify",
    "write_draft",
]
