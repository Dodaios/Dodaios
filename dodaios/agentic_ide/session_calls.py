"""What a coding session's tool calls ran, whichever coding CLI recorded them.

Every CLI names its shell tool differently and files the command under another
key, so a call is recognised by what it carries: a command line. A list of tool
names would miss the next CLI, or the next release of one of these.

Nothing here runs or evaluates a recorded command. Code-mode scripts are only
searched for string literals.
"""

from __future__ import annotations

import ast
import os
import re
import shlex
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loguru import logger

# ------------------------------------------------------- calls and their results


@dataclass(frozen=True)
class ToolRun:
    """One tool call together with what it returned."""

    tool: str
    arguments: dict[str, Any]
    output: str
    is_error: bool
    # Seconds; 0 when the record has no clock.
    called_at: float
    ended_at: float


def _started(call_ms: float, result_ms: float, duration_ms: Any) -> float:
    """When a call started, in seconds.

    A CLI that reports a call only once it has finished stamps the call and its
    result with the same moment; how long the call took still says when it began.
    """
    if call_ms and isinstance(duration_ms, int | float) and not isinstance(duration_ms, bool):
        call_ms = min(call_ms, result_ms - duration_ms)
    return max(call_ms, 0) / 1000


def tool_runs(events: Iterable[dict[str, Any]], *, not_before: float = 0) -> Iterator[ToolRun]:
    """Every finished call of a session, in the order the results came back."""
    calls: dict[str, tuple[float, str, dict[str, Any]]] = {}
    for event in events:
        at = event.get("ts_ms") or 0
        # A native conversation fork copies earlier tool records. Those belong
        # to the parent session, not to the newly spawned pane.
        if not_before and at < not_before * 1000:
            continue
        payload = event.get("payload") or {}
        identity = str(payload.get("call_id") or "")
        if event.get("kind") == "tool_call":
            arguments = payload.get("input") or {}
            if isinstance(arguments, dict):
                tool = str(payload.get("name") or "").rsplit(".", 1)[-1].lower()
                calls[identity] = (at, tool, arguments)
        elif event.get("kind") == "tool_result" and identity in calls:
            called, tool, arguments = calls.pop(identity)
            yield ToolRun(
                tool=tool,
                arguments=arguments,
                output=str(payload.get("output") or ""),
                is_error=bool(payload.get("is_error")),
                called_at=_started(called, at, payload.get("duration_ms")),
                ended_at=at / 1000,
            )


# ------------------------------------------------- one record, one parse

_Answers = dict[tuple[str, str], Any]
#: While a record is read: the answers of its previous read, and of this one.
_known: ContextVar[tuple[Mapping[tuple[str, str], Any], _Answers] | None] = ContextVar(
    "session_calls_known", default=None
)


@contextmanager
def remembering(previous: Mapping[tuple[str, str], Any] | None = None) -> Iterator[_Answers]:
    """Take each command line apart only once across the reads of one record.

    A record is read again from its start whenever it grows. Taking a command
    line apart is pure Python, and finding the folder it entered asks the file
    system. A busy session's record holds thousands of them: doing all of that
    again on every read kept the interpreter from the app's own requests. A
    past command entered the same folder on every read, so its answer is kept
    as long as the record's evidence is. ``previous`` is what the record's last read
    yielded. The answers of this read are yielded, and they keep only the
    command lines this read met, so nothing outlives the record it came from.
    """
    answers: _Answers = {}
    token = _known.set((previous or {}, answers))
    try:
        yield answers
    finally:
        _known.reset(token)


def _once(kind: str, text: str, work: Callable[[str], Any]) -> Any:
    """``work(text)``, or what it answered for the same line before.

    ``work`` depends on the text alone, and no caller changes its answer.
    """
    known = _known.get()
    if known is None:
        return work(text)
    previous, answers = known
    key = (kind, text)
    if key in answers:
        return answers[key]
    value = previous[key] if key in previous else work(text)
    answers[key] = value
    return value


# ------------------------------------------------------------- command lines


@dataclass(frozen=True)
class Command:
    text: str
    # Where it ran; None when the record does not say.
    folder: str | None


_COMMAND_KEYS = ("cmd", "command", "CommandLine")
_FOLDER_KEYS = ("workdir", "cwd", "Cwd", "workingDirectory", "working_directory", "dir_path")
#: Tools whose ``input`` is a script that starts shell commands (code mode).
_SCRIPT_TOOLS = frozenset({"exec", "exec_command"})

_SHELL_NAME = r"(?:powershell|pwsh|bash|zsh|dash|fish|sh|cmd)(?:\.exe)?"
_SHELL = re.compile(rf"(?:^|[\\/]){_SHELL_NAME}$", re.I)
# The line's first word, bare or quoted. Only such a line is worth taking apart.
_SHELL_START = re.compile(
    rf"""\s*(?:"(?:[^"\n]*[\\/])?{_SHELL_NAME}"|(?:[^\s"']*[\\/])?{_SHELL_NAME})\s""", re.I
)
_SHELL_FLAG = re.compile(r"-command|-[a-z]*c|/c", re.I)


def _script_of(argv: list[str]) -> str | None:
    """The script in ``bash -lc <script>`` and its like; None for any other call."""
    if len(argv) >= 3 and _SHELL.search(argv[0]) and _SHELL_FLAG.fullmatch(argv[-2]):
        return argv[-1]
    return None


def _unwrapped(command: str) -> str | None:
    """The script a recorded ``powershell.exe -Command '<script>'`` line starts."""
    if not _SHELL_START.match(command):
        return None
    script: str | None = _once("script", command, _unwrap)
    return script


def _unwrap(command: str) -> str | None:
    try:
        return _script_of(shlex.split(command))
    except ValueError:
        logger.debug("Session calls: a command line that is not one quoted shell call")
        return None


_STRING = r"""(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')"""
_EXEC = re.compile(r"\b(?:tools\.)?exec_command\s*\(\s*\{(?:" + _STRING + r"""|[^}"'])*\}""")
_FIELD = re.compile(r"""(?<!\w)["']?(cmd|workdir)["']?\s*:\s*(""" + _STRING + r")")
_WORKDIR = re.compile(r"""\bworkdir["']?\s*[:,}]""")
# Any literal of a script. Only a template literal spans lines.
_LITERAL = re.compile(r"""`(?:[^`\\]|\\[\s\S])*`|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'""")
#: A longer script is a file being written, not a list of commands.
_MAX_SCRIPT = 200_000


def _literal(token: str) -> str | None:
    if token.startswith("`"):
        return re.sub(r"\\([\s\S])", lambda found: "\n" if found[1] == "n" else found[1], token)[
            1:-1
        ]
    try:
        value = ast.literal_eval(token)
    except (SyntaxError, ValueError):
        logger.debug("Session calls: unsupported command argument literal")
        return None
    return value if isinstance(value, str) else None


def _scripted(source: str, folder: str) -> Iterator[Command]:
    """The commands a code-mode script names as literal text.

    A command handed straight to ``exec_command`` runs in its literal
    ``workdir``, or in the session's folder when it has none. Every other
    literal that mentions git may be a command too (kept in a list, joined to
    a prefix), but the script alone does not say where, or whether, it ran.
    """
    seen: set[str] = set()
    for match in _EXEC.finditer(source):
        fields = {
            key: value
            for key, token in _FIELD.findall(match[0])
            if (value := _literal(token)) is not None
        }
        command = fields.get("cmd")
        if not command:
            continue
        seen.add(command)
        if "workdir" in fields:
            yield Command(command, str((Path(folder) / fields["workdir"]).resolve()))
        else:
            # A dynamic workdir can name a different repository. Its absence
            # from the literal fields is not permission to assume this folder.
            yield Command(command, None if _WORKDIR.search(match[0]) else folder)
    if len(source) > _MAX_SCRIPT:
        return
    needles = ("git", "gh ", "agent_land.py")
    if not any(needle in source for needle in needles):
        return
    for token in _LITERAL.findall(source):
        text = _literal(token) if any(needle in token for needle in needles) else None
        if text and text not in seen:
            seen.add(text)
            yield Command(text, None)


_SHELL_QUOTING = str.maketrans("", "", "'\"\\")


def _relevant(command: Any, looking_for: str) -> bool:
    # A history read can include thousands of long shell invocations. Avoid
    # filesystem resolution and shell tokenization for unrelated commands.
    # An outer shell can join quoted/escaped fragments. Scripts and argv
    # arrays keep their full parser, including escaped script literals.
    if looking_for and isinstance(command, str) and command.isascii():
        simple = command.lower().translate(_SHELL_QUOTING)
        return looking_for in simple or "agent_land.py" in simple
    return True


def commands(run: ToolRun, folder: str, *, looking_for: str = "") -> Iterator[Command]:
    """The command lines one tool call ran; none for a call that ran none."""
    arguments = run.arguments
    command = next((arguments[key] for key in _COMMAND_KEYS if arguments.get(key)), None)
    if not _relevant(command, looking_for):
        return
    named = next((found for key in _FOLDER_KEYS if (found := arguments.get(key))), None)
    named = named if isinstance(named, str) else ""
    ran_in = _once("folder", f"{folder}\0{named}", _resolved) if named else folder
    if isinstance(command, str):
        script = _unwrapped(command)
        if script is None:
            yield Command(command, ran_in)
        else:
            # A record that spells out the shell itself logs the process that
            # was started, and not the folder it was started in.
            yield Command(script, ran_in if named else None)
    elif isinstance(command, list) and all(isinstance(word, str) for word in command):
        yield Command(_script_of(command) or shlex.join(command), ran_in)
    elif run.tool in _SCRIPT_TOOLS and isinstance(arguments.get("input"), str):
        yield from _scripted(arguments["input"], folder)


def _resolved(joined: str) -> str:
    folder, _, named = joined.partition("\0")
    return str((Path(folder) / named).resolve())


# ----------------------------------------------------------------- git calls


def _unquote(value: str) -> str:
    return value[1:-1] if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'" else value


_DRIVE_PATH = re.compile(r"/([A-Za-z])(/.*)?")


def enter(cwd: Path | None, target: str) -> Path | None:
    """The directory a shell lands in after ``cd target`` from ``cwd``.

    From an unknown directory only an absolute target leads somewhere known.
    """
    if target == "~" or target[:2] in {"~/", "~\\"}:
        return (Path.home() / target[2:]).resolve()
    drive = _DRIVE_PATH.fullmatch(target) if os.name == "nt" else None
    if drive:
        # Git Bash on Windows spells a drive root as /c/.
        return Path(f"{drive[1].upper()}:{drive[2] or '/'}").resolve()
    if cwd is None:
        return Path(target).resolve() if Path(target).is_absolute() else None
    return (cwd / target).resolve()


def _entered(cwd: Path | None, target: str) -> Path | None:
    """:func:`enter`, asked of the file system once per record read."""
    found: Path | None = _once(
        "enter", f"{'' if cwd is None else cwd}\0{target}", lambda _: enter(cwd, target)
    )
    return found


def _lex(text: str) -> list[str] | None:
    lexer = shlex.shlex(text, posix=False, punctuation_chars=";&|\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        return [_unquote(word) for word in lexer]
    except ValueError:
        logger.debug("Session calls: unbalanced quotes, this text is not read as one command")
        return None


_NON_PUBLISHING = frozenset(
    {"--resume", "--approve", "--discard", "--sync-main", "--no-push", "--local"}
)


def _is_landing(args: list[str]) -> bool:
    """Is this a publishing invocation, however the interpreter is spelled?"""
    if re.fullmatch(r"(?:.*[\\/])?(?:python[\d.]*|py)(?:\.exe)?", args[0], re.I) is None:
        return False
    if not _NON_PUBLISHING.isdisjoint(args):
        return False
    script = next((word for word in args[1:] if not word.startswith("-")), "")
    return re.search(r"(?:^|[\\/])agent_land\.py$", script) is not None


def _simple_commands(command: str) -> list[list[str]]:
    """The simple commands of a command line, each as its words."""
    chain: tuple[tuple[str, ...], ...] = _once("chain", command, _split_chain)
    return [list(words) for words in chain]


def _split_chain(command: str) -> tuple[tuple[str, ...], ...]:
    words = _lex(command)
    if words is None:
        # A heredoc body or a quote that spans lines breaks the whole command.
        # The lines that stand on their own are still commands.
        words = []
        for line in command.splitlines():
            part = _lex(line)
            if part:
                words.extend([*part, "\n"])
    found: list[list[str]] = [[]]
    for word in words:
        if word and all(character in ";&|\n" for character in word):
            found.append([])
        else:
            found[-1].append(word)
    return tuple(tuple(words) for words in found)


def runs_landing(command: str) -> bool:
    """Only a publishing invocation can vouch for a landing receipt."""
    if "agent_land.py" not in command:
        return False
    return any(_is_landing(args) for args in _simple_commands(command) if args)


def git_calls(command: str, folder: str | None) -> list[tuple[Path | None, list[str], int]]:
    """Every literal ``git`` call: its folder, its arguments, the chain's length.

    The folder is None where neither the record nor the command line names it.
    """
    # The non-POSIX lexer below only strips surrounding quotes.
    if "git" not in command and "agent_land.py" not in command:
        return []
    chain = _simple_commands(command)
    cwd = Path(folder) if folder else None
    calls = []
    for args in chain:
        if not args:
            continue
        if args[0].lower() in {"cd", "set-location", "pushd"} and len(args) == 2:
            cwd = _entered(cwd, args[1])
            continue
        if _is_landing(args):
            # The landing script rebases and pushes the checkout it runs in.
            calls.append((cwd, ["push"], len(chain)))
            continue
        if args[0] not in {"git", "git.exe"}:
            continue
        args = args[1:]
        root = cwd
        while len(args) >= 2 and args[0] in {"-C", "-c"}:
            if args[0] == "-C":
                root = _entered(root, args[1])
            args = args[2:]
        calls.append((root, args, len(chain)))
    return calls
