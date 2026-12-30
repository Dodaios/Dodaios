"""A shell line as the words its programs get.

``rm -rf "$HOME"``, ``r\\m -rf '/'`` and ``x=~; (rm -rf $x)`` start the same kind
of program as their plain spelling. Whoever judges a command compares these
words, never the text the model typed.

What the line says itself is put in: a variable it sets, the values of a loop,
``{a,b}``, ``$(echo x)``. This reads text and runs nothing. What only a shell could
know (the result of any other substitution) stands in a word as :data:`UNKNOWN`.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from typing import Final

#: Stands in a word for what a substitution puts there.
UNKNOWN: Final[str] = "$()"
#: Stands for a command nested so deeply that it is not read any more.
UNREAD: Final[str] = "$(...)"
_MAX_DEPTH: Final[int] = 12

#: A longer value is not put in for its variable: ``a=$b$b`` can double it on every step.
_MAX_VALUE: Final[int] = 200
#: More words than this are not made of one: ``{a,b}{a,b}`` doubles them on every step.
_MAX_WORDS: Final[int] = 64
#: Words that stand in front of a command without being one.
LEADING: Final[frozenset[str]] = frozenset(
    {"then", "do", "else", "elif", "if", "while", "until", "!", "{", "coproc"}
)
#: What follows these is no argument of a program.
_HEADS: Final[frozenset[str]] = frozenset(
    {"for", "case", "select", "function", "foreach", "switch", "time"}
)
_DECLARERS: Final[frozenset[str]] = frozenset(
    {"export", "local", "declare", "typeset", "readonly", "set"}
)
#: What ``$(mktemp -d)`` prints, as far as this knows.
_NEW_FOLDER: Final[str] = "/tmp/new"  # noqa: S108 - no file
#: A line may not get to set these (``false && HOME=/x``), and what is deleted then is a home
#: folder: only a new folder of its own is taken for their value.
_HOMES: Final[frozenset[str]] = frozenset({"HOME", "USERPROFILE"})
#: What a variable holds when the line does not set it.
_AT_FIRST: Final[dict[str, str]] = {
    "IFS": " ", "PWD": ".", "SHELL": "sh", "BASH": "bash", "0": "sh"
}

#: Unquoted braces and commas, while a word is read, and a list between them.
_MARKS: Final[dict[str, str]] = {"{": "\x02", "}": "\x03", ",": "\x04"}
_UNMARKED: Final[dict[int, str]] = {ord(mark): char for char, mark in _MARKS.items()}
_CHOICE: Final[re.Pattern[str]] = re.compile("\x02([^\x02\x03]*\x04[^\x02\x03]*)\x03")

_PLAIN: Final[re.Pattern[str]] = re.compile(r"[^\s\\`'\"$;&|()<>#{},]+")
_PLAIN_QUOTED: Final[re.Pattern[str]] = re.compile(r"[^\\`\"$]+")
_SEPARATOR: Final[re.Pattern[str]] = re.compile(r"\|\||\|&?|&&?|;;?|\)")
_NOTHING: Final[re.Pattern[str]] = re.compile(r"\(\s*\)")
_REDIRECT: Final[re.Pattern[str]] = re.compile(r"&?(?:<<<|<<-?|<>|>>|>\||[<>])&?")
_TO_A_FILE: Final[frozenset[str]] = frozenset("> >> >| >& &> &>> < <&".split())
_VARIABLE: Final[re.Pattern[str]] = re.compile(r"\$(?:(\w+)|\{([^}]*)\}?)")
#: ``NAME``, ``NAME[@]``, ``NAME:-default`` or ``NAME:?error`` between the braces of a variable.
_PARAMETER: Final[re.Pattern[str]] = re.compile(
    r"(\w+)(?:\[[@*\d]+\])?(?::?(?:[-=](.*)|\?.*))?", re.S
)
#: A piece of ``$((1 + $x))``: a value, a bracket, or signs.
_SUM: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:(\$?\w+(?:\[\$?\w+\])?|\$\{\w+\}|\$\([^()]*\))|([()])|([-+*/%<>=!&|^~?:,]+))\s*"
)
#: PowerShell sets this variable: ``$x = ...``, ``foreach ($x in ...)``.
_IS_SET: Final[re.Pattern[str]] = re.compile(r"\s*=(?!=)|\s+in\s")
_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"\$?([A-Za-z_]\w*)=(.*)", re.S)
#: Typographic quotes, which PowerShell reads as plain ones.
_PLAIN_QUOTES: Final[dict[int, str]] = {
    **dict.fromkeys(range(0x2018, 0x201C), "'"),
    **dict.fromkeys(range(0x201C, 0x201F), '"'),
}


class _Mark(str):
    """A word no line can hold: it is told apart by ``is``, not by its text."""

    __slots__ = ()


#: Stand for the start and the end of a shell of its own, as commands of their own.
ENTER: Final[str] = _Mark("(")
LEAVE: Final[str] = _Mark(")")
#: Commands that change the folder a line stands in.
MOVERS: Final[frozenset[str]] = frozenset(
    "cd pushd popd chdir set-location sl push-location pop-location".split()
)


class Verbatim(str):
    """A here-document whose tag was quoted: the shell puts nothing into it."""

    __slots__ = ()


def in_its_own_shell(commands: Sequence[Sequence[str]]) -> Sequence[Sequence[str]]:
    """What a shell of its own runs: where it goes, the line it stands in does not follow."""
    if any(word.lower() in MOVERS for words in commands for word in words):
        return [[ENTER], *commands, [LEAVE]]
    return commands


class _TooDeep(ValueError):
    pass


class _Reader:
    """Reads one level of a line; what a substitution runs has a reader of its own."""

    def __init__(self, text: str, *, powershell: bool, outer: _Reader | None = None) -> None:
        self.text = text
        self.powershell = powershell
        self.escape = "`" if powershell else "\\"
        self.depth: int = outer.depth + 1 if outer else 0
        self.commands: list[list[str]] = outer.commands if outer else []
        self.known: dict[str, str] = outer.known if outer else dict(_AT_FIRST)
        self.words: list[str] = []
        self.word: str | None = None
        #: Here-documents of this line: the command, where in it, and if its tag was quoted.
        self.waiting: list[tuple[list[str], int, bool]] = []
        if self.depth > _MAX_DEPTH:
            raise _TooDeep

    def read(self, pos: int = 0, closer: str = "") -> int:
        """Read commands from ``pos`` up to an unquoted ``closer``; where to go on."""
        while pos < len(self.text) and self.text[pos] != closer:
            char = self.text[pos]
            if plain := _PLAIN.match(self.text, pos):
                self._add(plain.group())
                pos = plain.end()
            elif char.isspace():
                pos = self._blank(pos)
            elif char in (self.escape, "'", '"') or self.text.startswith(("$'", '$"'), pos):
                pos = self._quoted(pos)
            elif char in "$`":
                pos = self._unquoted_value(pos)
            else:
                pos = self._operator(pos)
        self._end_command()
        return pos + 1

    def _add(self, text: str) -> None:
        self.word = (self.word or "") + text

    def _end_word(self) -> None:
        if self.word is not None:
            self.words += _spread(self.word)
        self.word = None

    def _end_command(self) -> None:
        self._end_word()
        words, self.words = self.words, []
        if not words:
            return
        self.commands.append(words)
        self._learn(words)

    def _learn(self, words: list[str]) -> None:
        """``F=.env; cat $F``: what the line itself sets is known further on."""
        while words and (words[0] in LEADING or words[0] == "|"):
            words = words[1:]
        words = [  # ``2>/dev/null D=~``; what ``read x <<< y`` reads stays
            word for before, word in zip(("", *words), words, strict=False)
            if not {before, word} & _TO_A_FILE
        ]
        for name, value in self._values_set(words).items() if words else ():
            if name.upper() in _HOMES and not value.startswith(_NEW_FOLDER):
                continue
            self.known[name] = value if len(value) <= _MAX_VALUE else UNKNOWN

    def _values_set(self, words: list[str]) -> dict[str, str]:
        """The variables one command sets, with what they hold from then on."""
        found = [m for m in map(_ASSIGNMENT.fullmatch, words) if m is not None]
        if words[len(found) : len(found) + 1] == ["read"]:
            words, found = words[len(found) :], []  # ``while IFS= read -r line``
        if len(found) == len(words) or words[0] in _DECLARERS:
            return {m[1]: m[2] for m in found}
        if words[1:2] == ["="] and words[0].startswith("$"):  # PowerShell
            return {words[0][1:]: " ".join(words[2:])}
        if words[0] == "read":
            given = words[words.index("<<<") + 1 :] if "<<<" in words else [UNKNOWN]
            return dict.fromkeys(words[1:], " ".join(given))
        return self._in_a_loop(words[1:] if words[0] == "for" else words)

    def _in_a_loop(self, loop: list[str]) -> dict[str, str]:
        """``for f in a b``, PowerShell's ``foreach ($f in $x)``."""
        if loop[1:2] != ["in"]:
            return {}
        name, over = loop[0].lstrip("$"), loop[2:]
        if over[1:] and loop[0][:1] == "$":  # ``foreach ($f in gci ~)``
            self.commands.append(over)
            return {name: UNKNOWN}
        return {name: "\x02" + "\x04".join(over) + "\x03" if over[1:] else "".join(over)}

    def _blank(self, pos: int) -> int:
        if self.text[pos] != "\n":
            self._end_word()
            return pos + 1
        self._end_command()
        return self._skip_here_documents(pos + 1)

    def _quoted(self, pos: int) -> int:
        text = self.text
        if text[pos] == self.escape:
            continued = re.compile(r"\r?\n").match(text, pos + 1)
            if continued is not None:
                return continued.end()
            self._add(text[pos + 1 : pos + 2])
            return pos + 2
        start = pos + 2 if text[pos] == "$" else pos + 1
        if text[start - 1] == '"':
            inside, end = self._double_quoted(start, '"')
        else:
            end = text.find("'", start)
            end = len(text) if end < 0 else end
            inside = _spelled(text[start:end], coded=text[pos] == "$")
        self._add(inside)
        return end + 1

    def _unquoted_value(self, pos: int) -> int:
        """Unquoted, a value is split into words of its own, and nothing is none."""
        value, pos = self._expansion(pos)
        parts = [value] if "\x02" in value else re.split(r"\s+", value) if value else []
        for index, part in enumerate(parts):
            if index:
                self._end_word()
            self._add(part)
        return pos

    def _operator(self, pos: int) -> int:
        text = self.text
        if text[pos] == "#" and self.word is None:
            end = text.find("\n", pos)
            return len(text) if end < 0 else end
        if text.startswith(("<(", ">("), pos):
            self._add(UNKNOWN)
            return self._subshell(text, pos + 2, ")")
        if redirect := _REDIRECT.match(text, pos):
            return self._redirect(redirect)
        if text[pos] == "(":
            before = len(self.commands)
            if self.word is None and self._is_an_argument(pos):
                pos = self._subshell(text, pos + 1, ")")
                self._add(_printed(self.commands[before:]))
                return pos
            array = re.fullmatch(r"([A-Za-z_]\w*)\+?=", self.word or "")
            self._end_command()
            if array is None:
                return self._subshell(text, pos + 1, ")")
            pos = self._inner(text).read(pos + 1, ")")  # ``A=(a b)``
            self._learn(["for", array[1], "in", *sum(self.commands[before + 1 :], [])])
            return pos
        if separator := _SEPARATOR.match(text, pos):
            self._end_command()
            self.words = ["|"] if separator.group() in ("|", "|&") else []
            return separator.end()
        if text[pos] in "{}" and self.powershell:
            self._end_command()
        else:  # a brace, a comma, or a ``#`` inside a word
            self._add(_MARKS.get(text[pos], text[pos]))
        return pos + 1

    def _is_an_argument(self, pos: int) -> bool:
        """``Remove-Item (gci ~) -Recurse``: only PowerShell has a bracket there."""
        words = [word for word in self.words if word not in LEADING and word != "|"]
        return bool(words) and words[0] not in _HEADS and not _NOTHING.match(self.text, pos)

    def _redirect(self, found: re.Match[str]) -> int:
        if (self.word or "").isdigit():
            self.word = None  # ``2>file``
        self._end_word()
        if found.group() in ("<<", "<<-"):
            quoted = re.match(r"[ \t]*['\"\\]", self.text[found.end() :]) is not None
            self.waiting.append((self.words, len(self.words), quoted))
        self.words.append(found.group())
        return found.end()

    def _inner(self, text: str) -> _Reader:
        return _Reader(text, powershell=self.powershell, outer=self)

    def _subshell(self, text: str, pos: int = 0, closer: str = "") -> int:
        before = len(self.commands)
        end = self._inner(text).read(pos, closer)
        self.commands[before:] = map(list, in_its_own_shell(self.commands[before:]))
        return end

    def _expansion(self, pos: int) -> tuple[str, int]:
        """The value of the ``$...`` or backtick at ``pos``, and where to go on."""
        text, before = self.text, len(self.commands)
        if text[pos] == "`":
            end = text.find("`", pos + 1)
            end = len(text) if end < 0 else end
            self._subshell(text[pos + 1 : end])
            return _printed(self.commands[before:]), end + 1
        if text.startswith("$((", pos) and (end := _end_of_sum(text, pos + 3)):
            self._inner(text[pos + 3 : end])._double_quoted(0, "")  # it may run something
            return "0", end
        if text.startswith("$(", pos):
            end = self._subshell(text, pos + 2, ")")
            return _printed(self.commands[before:]), end
        variable = _VARIABLE.match(text, pos)
        if variable is None:
            return "$", pos + 1
        if not self.words and self.word is None and _IS_SET.match(text, variable.end()):
            return variable.group(), variable.end()
        inside = variable[1] or variable[2] or ""
        if inside[:1] == "!" and inside[1:] in self.known:  # what the variable of that name holds
            return f"${{{self.known[inside[1:]]}}}", variable.end()
        found = _PARAMETER.fullmatch(inside)
        value = None
        if found is not None:  # ``HOME`` is always set, whatever its default says
            value = self.known.get(found[1], None if found[1] == "HOME" else found[2])
        return variable.group() if value is None else value, variable.end()

    def _double_quoted(self, pos: int, closer: str) -> tuple[str, int]:
        """The text up to ``closer``, and where that stands."""
        text, inside = self.text, ""
        while pos < len(text) and text[pos] != closer:
            char, ahead = text[pos], text[pos + 1 : pos + 2]
            if plain := _PLAIN_QUOTED.match(text, pos):
                inside += plain.group()
                pos = plain.end()
            elif char == self.escape and (self.powershell or ahead in '"\\$`\n'):
                inside += ahead.strip("\n")
                pos += 2
            elif char in "$`":
                value, pos = self._expansion(pos)
                inside += value
            else:
                inside += char
                pos += 1
        return inside, pos

    def _skip_here_documents(self, pos: int) -> int:
        """Their text is no command, but it stands behind the program that reads it."""
        waiting, self.waiting = self.waiting, []
        for words, at, quoted in waiting:
            tag = (words[at + 1 : at + 2] or [""])[0]
            end = re.compile(rf"^[ \t]*{re.escape(tag)}[ \t]*\r?$", re.M).search(self.text, pos)
            if not tag or end is None:
                continue
            body = self.text[pos : end.start()]
            # Into one without quotes the shell still puts variables and substitutions.
            filled = body if quoted else self._inner(body)._double_quoted(0, "")[0]
            words[at : at + 2] = ["<<<", Verbatim(body) if quoted or "\x02" in filled else filled]
            pos = end.end()
        return pos


def _end_of_sum(text: str, pos: int) -> int:
    """Behind the ``))`` of ``$((3 * 4))``, or 0: two words in a row are a command in a
    bracket of its own, ``$((ls ~) | wc)``."""
    depth, value = 2, False
    while piece := _SUM.match(text, pos):
        pos = piece.end()
        if piece[2] == ")":
            depth -= 1
            if depth == 1:
                return pos + 1 if text[piece.end(2) : piece.end(2) + 1] == ")" else 0
        elif value and (piece[1] or piece[2] or piece[3][0] == "~"):
            return 0
        else:
            value = bool(piece[1])
            depth += piece[2] == "("
    return 0


def _spread(word: str) -> list[str]:
    """``a{b,c}`` is ``ab`` and ``ac``, and so is ``a$x`` in a loop over ``b c``."""
    words = [word]
    while any(map(_CHOICE.search, words)):
        words = [w for each in words for w in _first_choice(each)]
        if len(words) > _MAX_WORDS:
            return [UNKNOWN]
    return [each.translate(_UNMARKED) for each in words]


def _first_choice(word: str) -> list[str]:
    found = _CHOICE.search(word)
    if found is None:
        return [word]
    return [word[: found.start()] + part + word[found.end() :] for part in found[1].split("\x04")]


def _printed(commands: list[list[str]]) -> str:
    """What a substitution puts in, where its command says so itself."""
    if commands[:1] == [[ENTER]]:
        commands = commands[1:-1]
    if commands[1:] == [["pwd"]] and commands[0][0] == "cd":
        return commands[0][-1]
    words = commands[0] if len(commands) == 1 else [""]
    if words[0] == "echo" and not any(word.startswith(("-", "<", ">")) for word in words[1:]):
        return " ".join(words[1:])
    plain = [word for word in words[1:] if word[:1] != "-"]
    if words[0].lower() == "join-path":
        return "/".join(plain)
    if words[0] in ("realpath", "readlink"):
        return " ".join(plain)
    if words[0] == "which" or words[:2] in (["command", "-v"], ["type", "-P"]):
        return words[-1]
    return {"pwd": ".", "mktemp": _NEW_FOLDER}.get(words[0], UNKNOWN)


def _spelled(text: str, *, coded: bool) -> str:
    """``$'\\x72m'`` is ``rm``."""
    if not coded or "\\" not in text:
        return text
    try:
        return text.encode("latin-1", "backslashreplace").decode("unicode_escape")
    except UnicodeDecodeError:  # not readable here: UNKNOWN says so to every caller
        return UNKNOWN


def read_commands(line: str) -> Iterator[tuple[bool, Sequence[Sequence[str]]]]:
    """Every simple command of ``line`` as its words, substitutions included, and whether
    they were read as PowerShell does.

    Redirections are words of their own; what a pipe feeds starts with ``|``. A
    line PowerShell or ``cmd`` would read differently is read both ways.
    """
    both = re.search(r"[\\`{}\u2018-\u201f]|\^\r?\n", line) is not None
    for powershell in (False, True) if both else (False,):
        text = line
        if powershell:  # ``cmd`` continues a line with a caret
            text = re.sub(r"\^\r?\n", " ", line.translate(_PLAIN_QUOTES))
        reader = _Reader(text, powershell=powershell)
        try:
            reader.read()
        except (_TooDeep, RecursionError):  # too deep to read: a command nobody knows
            reader.commands.append([UNREAD])
        # Each reading starts where the line does.
        yield powershell, in_its_own_shell(reader.commands) if both else reader.commands


__all__ = [
    "ENTER",
    "LEAVE",
    "LEADING",
    "MOVERS",
    "UNKNOWN",
    "UNREAD",
    "Verbatim",
    "in_its_own_shell",
    "read_commands",
]
