"""Whether a shell command provably only looks (ADR-0040).

``command_impact`` estimates what a command does, for the words on a card. An estimate is
too little where a "read" runs without a question while nobody watches: ``sort``, ``uniq``,
``tree`` or ``git diff`` write a file or start a program when the right argument is there.
So this is the opposite kind of check, a list of what is understood completely: plain words
and closed quotes, command names without a path, and for every command that could do more
than look the options that keep it looking. Whatever is not on the list is no look.

Git is not on it: in a shell even ``git status`` starts what the folder's own config names.
A tool that runs a plain git reading without the shell says so (``shell_git``).
"""

from __future__ import annotations

import re
import sys
from typing import Final

from .shell_git import passive_args

#: Commands that write no file and start no program, whatever their arguments are.
_FREE: Final[frozenset[str]] = frozenset(
    "cat cd cut df dir dirname basename du echo free grep head id ls ps pwd stat tail top tr "
    "true type uname uptime wc which whoami".split()
)
#: The same in PowerShell, and only there: elsewhere a program can have such a name. ``sls`` is
#: one that deletes cloud services. No block of code gets here: braces are never plain.
_FREE_IN_POWERSHELL: Final[frozenset[str]] = _FREE | frozenset(
    "findstr ver where.exe compare-object format-list fl format-table ft get-childitem gci "
    "get-command gcm get-content gc get-date get-item gi get-location gl get-process gps "
    "get-service measure-object measure out-string resolve-path select-object select "
    "select-string sort-object test-path where-object write-host write-output".split()
)
#: These log in to the computer their ``-ComputerName`` names (any shorter spelling too).
_ASK_COMPUTERS: Final[frozenset[str]] = frozenset("get-process gps ps get-service".split())
#: ``\\host\share`` or ``//host/share``: Windows logs in to that machine to read it.
_NETWORK_PATH: Final[re.Pattern[str]] = re.compile(r"(?<!\w:)[\\/]{2}[^\\/\s]")

#: The options each of these may have; an option is any word that starts with a dash.
_OPTIONS: Final[dict[str, str]] = {
    "date": r"-u|-R|-I\w*|-[dv].*|--(utc|iso-8601|rfc-3339|date)(=.*)?",
    "env": "",
    "file": r"-[bihLkNnprs]+|--(brief|mime|mime-type|mime-encoding)",
    "find": (
        r"-(\d+\w?|[HLPaodx]|(i|whole|iwhole|l|il)?name|i?path|i?regex|regextype|type|size|empty|not|and"
        r"|or|(min|max)depth|[acm](time|min)|newer\w*|[ug]id|user|group|perm|links|readable"
        r"|writable|executable|prune|xdev|mount|depth|daystart|print0?|printf|ls|quit)"
    ),
    "hostname": r"-[fsiId]+",
    "printf": "",
    "sort": (
        r"-[bdfghiMnRrsuVcCz]*([kt].*)?|--(field-separator|human-numeric-sort|ignore-case|key"
        r"|numeric-sort|reverse|stable|unique|version-sort)(=.*)?"
    ),
    # Its letters are read one by one, also behind -P and -I: "-Po" is -P and -o.
    "tree": r"-[aACdDfFghilLnpQrstu]+|-[PI]|--(dirsfirst|du|gitignore|noreport|prune)",
    "uniq": r"-[cdDiuz]+|-[fsw]\d+|--(count|ignore-case|repeated|unique)",
}
#: What the other words of these must look like; the rest take any.
_OPERANDS: Final[dict[str, str]] = {
    "date": r".*[^\d.\s].*",  # bare digits set the clock
    "env": r"(?!)",  # it would start them
    "hostname": r"(?!)",  # it would become the machine's name
    "printf": r"(?!.*%[^A-Za-z%]*[hjlLtz]*n).*",  # "%n" writes a variable, PATH for one
}

# One word: quoted text no shell opens again, plain characters, and a backslash in front of a
# letter (a Windows path). PowerShell also closes a string at a curly quote.
_WORD: Final[str] = (
    r"(?:'[^'\r\n‘’‚‛]*'"
    r"|\"(?:[^\"$`\\\r\n“”„]|\\[^\"$`\r\n“”„])*\""
    r"|[\w./:=@%+,~^*?-]|\\(?=[\w.]))+"
)
_TOKEN: Final[re.Pattern[str]] = re.compile(
    rf"[ \t]+(?:2>/dev/null|2>&1)(?![^\s|;&])|[ \t]+|(?P<end>\|\|?|&&|;|\r?\n)|(?P<word>{_WORD})"
)
_QUOTED: Final[re.Pattern[str]] = re.compile(r"'[^']*'|\"[^\"]*\"")


def _reaches_a_machine(text: str) -> bool:
    return sys.platform == "win32" and bool(_NETWORK_PATH.search(re.sub(r"['\"]", "", text)))


def _looks(words: list[str], powershell: bool) -> bool:
    """Whether one command of a pipe or chain only looks."""
    name = words[0].lower()
    if any(map(_reaches_a_machine, words)):
        return False
    if name == "xargs":  # its command gets arguments nobody can see here
        rest = words[1:]
        while rest and re.fullmatch(r"-(?:[0rt]+|[nLP]\d+)", rest[0]):
            rest = rest[1:]
        return bool(rest) and rest[0].lower() in _FREE
    if powershell and (
        "--%" in words  # everything behind it is read by other rules
        or (name in _ASK_COMPUTERS and any(word.lower().startswith("-c") for word in words))
    ):
        return False
    if name in (_FREE_IN_POWERSHELL if powershell else _FREE):
        return True
    if name not in _OPTIONS or re.search(r"[*?]", _QUOTED.sub("", " ".join(words))):
        return False  # a pattern can stand for a file that is named like an option
    return _stays_a_look(name, [re.sub(r"['\"\\]", "", word) for word in words[1:]])


def _stays_a_look(name: str, words: list[str]) -> bool:
    """Whether the options and other words behind ``name`` are ones that only look."""
    options = [word for word in words if word.startswith("-")]
    others = [word for word in words if not word.startswith("-")]
    if name == "uniq" and len(others) > 1:
        return False  # the second one is the file it writes
    return all(re.fullmatch(_OPTIONS[name], word) for word in options) and all(
        re.fullmatch(_OPERANDS.get(name, ".*"), word) for word in others
    )


def is_look(command: str, *, powershell: bool = False, passive_git: bool = False) -> bool:
    """Whether every command in ``command`` is known to change nothing and start nothing.

    ``passive_git`` is for a tool that runs a plain git reading through
    ``shell_git.passive_call``: that one counts, alone and not in a chain.
    """
    if passive_git and passive_args(command):
        return not _reaches_a_machine(command)
    commands: list[list[str]] = [[]]
    at = 0
    while at < len(command):
        token = _TOKEN.match(command, at)
        if token is None:
            return False
        at = token.end()
        if token["end"]:
            commands.append([])
        elif token["word"]:
            commands[-1].append(token["word"])
    said = [words for words in commands if words]
    return bool(said) and all(_looks(words, powershell) for words in said)


__all__ = ["is_look"]
