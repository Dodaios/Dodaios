"""What every stage of Folio works with, in one place (and one test seam)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Final

from .autopsy import Examine
from .github import PullHost
from .store import FolioStore
from .supervisor import Assess

#: Every branch Folio creates starts with this (the code loop's prefix, so its
#: helpers that refuse to push or delete anything else apply unchanged).
BRANCH_PREFIX: Final[str] = "dodaios/"
META_PAUSED: Final[str] = "paused"
META_CONFIRMED: Final[str] = "confirmed"
META_HOLD_UNTIL: Final[str] = "hold_until_ms"


class BuildError(RuntimeError):
    """A step failed; the message is the lesson the project keeps."""


class Declined(BuildError):
    """The coding agent finished, changed nothing and said why; the message is its explanation.

    Not a failure of the run: the proposal was not worth doing as written.
    """


class Held(RuntimeError):
    """The run stopped for a reason that is not its own (no seat, a usage limit, a pause)."""


@dataclass
class Deps:
    store: FolioStore
    config: Callable[[], Any]
    #: The coding threads (``supervisor.ChatThread`` live, a fake in tests).
    thread: Any
    host: Callable[[], PullHost | None]
    #: The subscription seat for a coding run, or ``(None, why not)``.
    seat: Callable[[], Awaitable[tuple[Any | None, str]]]
    #: ``(folder, repo) -> Brief`` of the code loop (blocking).
    brief: Callable[[str, str], Any]
    assess: Assess
    #: ``critic.review``.
    review: Callable[..., Awaitable[dict[str, Any]]]
    #: Tell the window that something changed.
    changed: Callable[[], None] = lambda: None
    #: Runs the person asked to stop.
    stopping: set[str] = field(default_factory=set)
    #: Asks a reviewer why a goal was missed (``autopsy.ask`` live, a script in tests).
    #: ``None``: nobody is asked, and a miss the counts cannot explain is not examined.
    examine: Examine | None = None

    def paused(self) -> bool:
        return self.store.meta(META_PAUSED) == "1"

    def say(self, key: str, **fields: Any) -> str:
        from .words import say

        return say(self.config(), key, **fields)
