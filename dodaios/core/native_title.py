"""Pure normalisation for native coding-CLI and ACP session titles.

Lives in ``dodaios.core`` (Layer 1) so lower-layer packages (``agent_runtimes``,
``agent_chat``) and ``agentic_ide`` share one rule without creating cross-package
import cycles.
"""

from __future__ import annotations

import re
from typing import Any, Final

#: Longest native title kept. A CLI's own title is a few words; this stops a
#: pathological window or metadata title from becoming the transport's problem.
MAX_CHARS: Final[int] = 120

#: OpenCode stamps a brand-new session with a timestamp until its own titler
#: writes a topic name; treat that placeholder as unnamed.
OPENCODE_PLACEHOLDER_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:new|child)\s+session\s*-\s*\d{4}-\d{2}-\d{2}", re.IGNORECASE
)

#: Default placeholder titles written before a CLI names the conversation.
PLACEHOLDER_TITLES: Final[frozenset[str]] = frozenset({"new session", "new agent", "new chat"})

#: Harness XML tags prepended to prompts must never surface as a session title.
HARNESS_TAG_RE: Final[re.Pattern[str]] = re.compile(r"^<jarvis_[a-z0-9_]+>", re.IGNORECASE)


def clip_title(text: str) -> str:
    """Collapse internal whitespace and cap length at :data:`MAX_CHARS`."""
    collapsed = " ".join(str(text or "").split())
    return collapsed if len(collapsed) <= MAX_CHARS else collapsed[: MAX_CHARS - 1].rstrip() + "…"


def clean_native_title(raw: Any) -> str:
    """Normalise a native CLI/ACP title, dropping placeholders and harness tags."""
    text = " ".join(str(raw or "").split()).strip()
    if not text:
        return ""
    if text.casefold() in PLACEHOLDER_TITLES or OPENCODE_PLACEHOLDER_RE.match(text):
        return ""
    if HARNESS_TAG_RE.match(text):
        return ""
    return clip_title(text)
