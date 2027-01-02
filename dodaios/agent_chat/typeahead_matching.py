"""Suggestion rows and ranking shared by composer commands and skills."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Suggestion:
    """One row of the list.

    ``value`` is what lands in the text box after the trigger character —
    ``commit``, ``github:issue``, ``src/app.py`` — never the character itself.
    """

    value: str
    label: str
    hint: str = ""
    #: skill | command | agent | file | folder
    kind: str = ""
    group: str = ""
    #: What a command takes after its name, in the CLI's own words (``[on|off]``).
    argument_hint: str = ""
    #: Other names the CLI accepts for the same command.
    aliases: tuple[str, ...] = ()
    #: Only app-defined hints have translations. Never infer this from a reported name.
    localize_hint: bool = False

    def to_dict(self) -> dict[str, Any]:
        row = asdict(self)
        if not self.localize_hint:
            row.pop("localize_hint")
        row["aliases"] = list(self.aliases)
        return row


def filter_definitions(rows: list[Suggestion], query: str) -> list[Suggestion]:
    """Prefix matches first, then substring — on the value, the label, an alias, or the hint.

    A single letter sits inside almost every description ("x" in "X-Marketing",
    "xAI", "codex", "dropbox"), so single-character queries stay strictly
    alphabetical: only a value or label starting with that letter may match.
    """
    if not query:
        return rows
    q = query.lower()
    single = len(q) <= 1
    ranked: list[tuple[int, str, str, int, Suggestion]] = []
    for idx, row in enumerate(rows):
        value = row.value.lower()
        label = row.label.lower()
        aliases = [alias.lower() for alias in row.aliases]
        if value.startswith(q) or label.startswith(q):
            score = 0
        elif any(alias.startswith(q) for alias in aliases):
            # ``/cost`` finds ``/usage``, as it does in the CLI.
            score = 1
        elif single:
            continue
        elif q in value or q in label:
            score = 2
        elif q in row.hint.lower():
            score = 3
        else:
            continue
        ranked.append((score, value, label, idx, row))
    ranked.sort(key=lambda t: (t[0], t[1], t[2], t[3]))
    return [row for _, _, _, _, row in ranked]
