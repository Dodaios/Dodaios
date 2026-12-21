"""Reading a spoken or typed reference against the names it may mean.

People wrap a name in other words ("the Personal-Jarvis workspace"), write it
with or without a hyphen, and speech recognition drops an apostrophe. A
reference is therefore compared by its words, and the strongest tier any
candidate reaches decides: an exact name beats the same words, the same words
beat a name that only contains them.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any

__all__ = ["best", "matches", "score", "words"]

# Words people wrap around a name when they speak it ("the Personal-Jarvis
# workspace", "mein Ordner Jarvis"). They never identify anything.
_FILLER = frozenset(
    {
        "the", "my", "a", "workspace", "workspaces", "project", "projects", "folder",
        "der", "die", "das", "mein", "meinem", "meinen", "projekt", "ordner",  # i18n-allow
        "arbeitsbereich",
    }
)  # fmt: skip
# An apostrophe inside a name joins, it does not split: the workspace "VM`s"
# is spoken "VMs" (live 2026-10-01), and "vm s" never matched "vms".
_JOINERS = re.compile("['`\u00b4\u2018\u2019]")


def matches(reference: str, *values: str) -> bool:
    return reference.strip().casefold() in {v.strip().casefold() for v in values if v}


def words(text: str) -> list[str]:
    joined = _JOINERS.sub("", text.casefold())
    return [w for w in re.sub(r"[\W_]+", " ", joined).split() if w not in _FILLER]


def score(reference: str, ids: Iterable[str], names: Iterable[str]) -> int:
    """3 = exact id/name, 2 = same words, 1 = one name's words contain the other's."""
    names = [n for n in names if n]
    if matches(reference, *ids, *names):
        return 3
    wanted = words(reference)
    if not wanted:
        return 0
    best_tier = 0
    for name in names:
        name_words = words(name)
        if not name_words:
            continue
        if name_words == wanted:
            return 2
        if set(wanted) <= set(name_words) or set(name_words) <= set(wanted):
            best_tier = 1
    return best_tier


def best(reference: str, items: list, key: Callable[[Any], tuple]) -> list:
    """The items matching ``reference`` at the strongest tier any item reaches."""
    scored = [(score(reference, *key(item)), item) for item in items]
    top = max((tier for tier, _ in scored), default=0)
    return [item for tier, item in scored if top and tier == top]
