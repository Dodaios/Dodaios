"""Rules that name a program (``gh repo delete *``), held against what a program is told to do.

The CLI catalog writes its deny rules this way. Such a rule speaks of subcommands and
options, so it is compared with those and nothing else: ``aws iam get-role --role-name
delete-me`` and ``gcloud logging read "delete"`` delete nothing, while an option may
stand anywhere and a program has more than one name.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from .command_impact import _normalize_word

#: The app's own command line under its earlier names (``pyproject.toml``), and others
#: that are installed under two.
_ALIASES: Final[dict[str, str]] = {
    **dict.fromkeys("dodaios jarvis jarvisctl jctl personal-jarvis".split(), "dodaiosctl"),
    "fly": "flyctl",
}
#: The long spelling of a subcommand.
_LONG_FORMS: Final[dict[str, str]] = {
    "container rm": "rm", "container remove": "rm", "image rm": "rmi", "image remove": "rmi",
    "volume remove": "volume rm", "network remove": "network rm",
}
#: What a program is told to do. What stands behind it is what it works on.
_OPERATION: Final[re.Pattern[str]] = re.compile(
    r"(?:get|list|describe|show|view|read|search|recall|find|filter|query|lookup|tail|ls|cat|cp"
    r"|mv|sync|status|invoke|create|insert|add|edit|update|patch|put|upload|download|send|speak"
    r"|enable|disable|install|import|export|check|connect|disconnect|resume|test)(?:[-:].*)?"
)
#: Options of the app's own command line that take no word of their own.
_OWN_FLAGS: Final[frozenset[str]] = frozenset({"--yes", "-y", "--json"})
#: Every AWS call is ``aws <service> <operation>``.
_DEPTH: Final[dict[str, int]] = {"aws": 2}

_RULE: Final[re.Pattern[str]] = re.compile(r"cli_(\S+) ([\w.-]+) (.*)")

#: What the deny list of the app's own command line keeps for the person: it carries
#: their control key. ``tests/unit/test_risk_tier.py`` holds it against the catalog.
_OWN_ACTS: Final[re.Pattern[str]] = re.compile(
    r"(?:delete|dispatch|restart|kill|rerun|cancel|outbound|secrets|keys|log(?:in|out)).*"
    r"|.*api-key.*"
)


@dataclass(frozen=True, slots=True)
class ProgramCall:
    """One program, the ways to read its subcommands, and its options."""

    name: str
    subcommands: tuple[str, ...]
    options: tuple[str, ...]


def _named(words: Sequence[str]) -> tuple[str, list[str]]:
    """A program under its first name, and its arguments."""
    # ``npx vercel@latest``, ``gcloud.cmd``
    name = re.sub(r"(?<=\w)(?:@[\w.^~-]+|\.(?:cmd|bat))$", "", _normalize_word(words[0]))
    rest = list(words[1:])
    if re.match(r"py(?:thon[\d.]*)?$", name) and rest[:1] == ["-m"] and rest[1:]:
        name, rest = rest[1].removesuffix(".cli_ctl"), rest[2:]
    return _ALIASES.get(name, name), ["..." if re.search(r"\s", w) else w for w in rest]


def program_call(words: Sequence[str]) -> ProgramCall:
    name, rest = _named(words)
    # Whether an option takes the word behind it is not known here: both readings count.
    readings = [
        [word for word in rest if not word.startswith("-")],
        [
            word for before, word in zip(("", *rest), rest, strict=False)
            if not (word.startswith("-") or before.startswith("-") and "=" not in before)
        ],
    ]
    if name == "docker":
        readings += [
            [_LONG_FORMS[long], *reading[2:]]
            for reading in readings if (long := " ".join(reading[:2])) in _LONG_FORMS
        ]
    return ProgramCall(
        name,
        tuple(dict.fromkeys(" ".join(_told(name, reading)) + " " for reading in readings)),
        tuple(word for word in rest if word.startswith("-")),
    )


def _told(name: str, reading: list[str]) -> list[str]:
    reading = reading[: _DEPTH.get(name)]
    for at, word in enumerate(reading):
        if at and _OPERATION.fullmatch(word):  # the first word is a group: ``az search``
            return reading[: at + 1]
    return reading


@lru_cache(maxsize=2048)
def _parsed(rule: str) -> tuple[str, str, str, tuple[str, ...]] | None:
    found = _RULE.fullmatch(rule)
    if found is None:
        return None
    words = found[3].split()
    options = tuple(word for word in words if word.startswith("-"))
    subcommands = " ".join(word for word in words if not word.startswith("-"))
    if options and not subcommands.endswith("*"):
        subcommands += " *"
    return f"cli_{found[1]}", found[2], subcommands, options


def tool_of(rule: str) -> str | None:
    """The CLI tool a rule of the catalog was written for; ``None`` for any other rule."""
    parsed = _parsed(rule)
    return parsed[0] if parsed else None


def names_a_call(rule: str, calls: Iterable[ProgramCall]) -> bool:
    """Whether a rule of the catalog speaks of one of these calls."""
    parsed = _parsed(rule)
    if parsed is None:
        return False
    _, program, subcommands, options = parsed
    return any(
        call.name == program
        and any(_matches(reading, subcommands) for reading in call.subcommands)
        and all(any(_matches(given, option) for given in call.options) for option in options)
        for call in calls
    )


def _matches(text: str, pattern: str) -> bool:
    return fnmatch.fnmatchcase(text.lower(), pattern.lower())


def app_command(words: Sequence[str]) -> list[str] | None:
    """What the app's own command line is told, ``None`` for another program or a call that
    only prints."""
    name, rest = _named(words) if words else ("", [])
    if name != "dodaiosctl":
        return None
    pairs = list(zip(("", *rest), rest, strict=False))
    options = pairs[: rest.index("--")] if "--" in rest else pairs
    if any(
        word in ("--help", "--dry-run") and (before[:1] != "-" or before in _OWN_FLAGS)
        for before, word in options
    ):
        return None
    return [w.lower() for before, w in pairs if w[:1] != "-" and before not in ("--url", "--key")]


def asks_first(told: Sequence[str]) -> bool:
    """Whether the person is asked before this command: it deletes, starts or ends
    something, or the app asks before its route (``command_index.KEPT_COMMANDS``)."""
    from dodaios.cli_ctl.command_index import KEPT_COMMANDS

    # ``contacts delete``, ``api contacts delete-contact``: what follows is a name.
    acts = told[1:3] if told[:1] in (["api"], ["local-models"]) else told[1:2]
    asks = KEPT_COMMANDS.get("".join(told[:1]), frozenset()) - _persons(told)
    return any(map(_OWN_ACTS.fullmatch, acts)) or "".join(told[1:2]) in asks


def is_the_persons(told: Sequence[str]) -> bool:
    """Whether this command is the person's alone. What ``api`` calls, a line does not say."""
    return told[:1] == ["api"] or "".join(told[1:2]) in _persons(told)


def _persons(told: Sequence[str]) -> frozenset[str]:
    from dodaios.cli_ctl.command_index import PERSONS_COMMANDS

    return PERSONS_COMMANDS.get("".join(told[:1]), frozenset())


def drives_the_app(words: Sequence[str]) -> bool:
    """The app's own command line, told to do what asks first."""
    told = app_command(words)
    return told is not None and asks_first(told)


__all__ = [
    "ProgramCall",
    "app_command",
    "asks_first",
    "drives_the_app",
    "is_the_persons",
    "names_a_call",
    "program_call",
    "tool_of",
]
