"""Memory layer: recall (FTS5) + core memory (JSON) + workspace + auto-recording.

Workspace (new, Jarvis-Agent-inspired):
- `UserProfile` for USER.md (structured personality profile)
- `Soul` for SOUL.md (Jarvis' own persona)
- `PersonStore` for people/<name>.md (people around the user — kept separate from the user)
- `Curator` for LLM-driven extraction + validation + merge
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dodaios import lazy_attr, lazy_names

from .bootstrap_runner import BootstrapRunner
from .core_memory import CORE_MEMORY_FILENAME, CoreMemory, default_core_memory
from .message_recorder import MessageRecorder
from .people import Person, PersonStore
from .recall import RecallStore
from .soul import Soul
from .user_profile import (
    UserProfile,
    default_profile_path,
    default_profile_seed_paths,
    load_workspace_profile,
)
from .workspace import Workspace, person_slug

__all__ = [
    "BootstrapRunner",
    "CORE_MEMORY_FILENAME",
    "CoreMemory",
    "MessageRecorder",
    "Person",
    "PersonStore",
    "RecallStore",
    "Soul",
    "UserProfile",
    "Workspace",
    "default_core_memory",
    "default_profile_path",
    "default_profile_seed_paths",
    "load_workspace_profile",
    "person_slug",
    "active",
    "changed",
    "contains_secret",
    "hidden_characters",
    "turn_block",
]

if TYPE_CHECKING:
    from dodaios.memory.learning.guard import contains_secret, hidden_characters
    from dodaios.memory.vault.runtime import active, changed, turn_block

_LAZY: dict[str, str] = {
    "active": "vault.runtime",
    "changed": "vault.runtime",
    "contains_secret": "learning.guard",
    "hidden_characters": "learning.guard",
    "turn_block": "vault.runtime",
}


def __getattr__(name: str) -> Any:
    return lazy_attr(__name__, _LAZY, name)


def __dir__() -> list[str]:
    return lazy_names(__name__, _LAZY)
