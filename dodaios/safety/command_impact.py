"""Deterministic impact classification for shell commands.

Answers, without any LLM involvement, the question a non-technical user needs
answered before a command runs: does this only READ, does it MODIFY something,
or does it DELETE/destroy something? Used by ``RunShellTool`` to escalate
destructive commands to the ``ask`` tier via the ``risk_tier_for_args`` hook
(same pattern as the gmail per-action tiers, forensic 2026-06-19), and
intended as the basis for plain-language previews in the UI/voice surface.

Design constraints:
- No LLM, no shell: every command is read twice, as the words its program gets
  (``shell_words``: quotes, escapes and substitutions gone) and as raw text cut
  at every separator, also inside quotes, because somebody may run what stands
  there (``awk``, ``ssh``). The worse reading counts. False positives escalate
  (a read misread as modify is harmless); unknown commands default to MODIFY,
  never to READ.
- Cross-shell: understands POSIX names (``rm``, ``ls``), PowerShell
  Verb-Noun cmdlets (``Remove-Item``) and their aliases (``del``, ``gci``).
- A ``>`` / ``>>`` redirect escalates a read to MODIFY (it writes a file),
  quoted ``>`` characters cause at most an over-escalation, never an
  under-escalation.
- Nested commands are classified, not trusted (security audit 2026-11-09:
  ``sh -c 'rm -rf ~'``, ``echo $(rm -rf ~)``, ``echo hi & rm -rf ~`` and
  ``find ~ -exec rm`` all read as harmless before). :func:`simple_commands`
  takes a shell's ``-c`` payload, ``cmd /c``, ``powershell -Command``,
  ``find -exec`` and what stands behind ``sudo`` apart; code a classifier cannot
  see (``python -c``, ``node -e``, ``eval``, ``iex``, encoded PowerShell, a shell
  or an interpreter reading a pipe or a here-document, a program whose name a
  substitution, a pattern or part of a variable supplies) counts as DESTRUCTIVE,
  because nothing proves it is not. ``$PYTHON run.py`` names its program outside the
  line and is an ordinary unknown, like a script file.
- Git in a shell never counts as READ: ``git status`` starts what the folder's own
  config names. A tool that runs such a reading itself says so (``passive_git``).
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from .shell_git import passive_args
from .shell_words import LEADING, UNKNOWN, UNREAD, in_its_own_shell, read_commands

READ = "read"
MODIFY = "modify"
DESTRUCTIVE = "destructive"

_SEVERITY = {READ: 0, MODIFY: 1, DESTRUCTIVE: 2}

# Segment separators: |, ||, &&, ;, newlines. Splitting inside quotes is
# acceptable — extra segments can only escalate severity, never lower it.
_SEGMENT_SPLIT = re.compile(r"\|\||&&|;|\||\n|\r|&|`|\$\(|[(){}]")
_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_REDIRECT = re.compile(r">{1,2}")
_REDIRECT_WORD = re.compile(r"&?(?:<<<|<>|>>|>\||[<>])&?")

# Prefix words that wrap the real command.
_WRAPPERS = frozenset({
    "sudo", "doas", "time", "timeout", "nice", "ionice", "nohup", "env",
    "command", "builtin", "exec", "xargs", "stdbuf", "setsid", "watch",
    "parallel", "strace", "busybox", "toybox",
})
#: Their short options that take a word of their own (``sudo -u bob rm``).
_WRAPPER_VALUES = {
    "sudo": "ugpCThrtUD", "doas": "uC", "time": "fo", "timeout": "sk", "nice": "n",
    "ionice": "cnp", "env": "uC", "exec": "a", "xargs": "nIPLdEsa", "stdbuf": "ioe",
    "watch": "n", "parallel": "jN", "strace": "eopPsS",
}
#: Programs that run the command behind their options and so many words of their own,
#: and the short options that take a value.
_CARRIERS = {
    "ssh": (1, "bcDEeFIiJLlmOopQRSWwB"), "flock": (1, "wE"), "chroot": (1, ""), "trap": (0, ""),
    "systemd-run": (0, "pEuHMGt"), "npx": (0, "p"), "bunx": (0, "p"),
    "taskset": (1, ""), "chrt": (1, "TPD"), "prlimit": (0, ""), "setpriv": (0, ""),
    "unshare": (0, "SGRw"), "runuser": (0, "ugGsw"), "xvfb-run": (0, "efnpsw"),
    "caffeinate": (0, "tw"),
}
#: Those that take a command line behind ``-c``, as a shell does.
_USER_SHELLS = frozenset({"su", "runuser", "script"})
#: ``uv run [options] program``, and its options that take a word of their own.
_PROJECT_RUNNERS = {
    **dict.fromkeys(("uv", "poetry", "pipenv", "pdm", "conda", "mamba"), "run"),
    **dict.fromkeys(("npm", "pnpm", "yarn", "bundle"), "exec"),
}
_RUNNER_OPTION = re.compile(
    r"-[npw]|--(?:with|python|extra|group|package|project|directory|env-file|name|prefix|cwd)"
    r"(?:-\w+)*"
)
#: These open a list of values, not a command.
_HEADERS = frozenset({"for", "case", "select", "function", "foreach"})
_CLOSING = frozenset({"fi", "done", "esac", "}"})

_DESTRUCTIVE_COMMANDS = frozenset({
    # POSIX
    "rm", "rmdir", "unlink", "shred", "dd", "mkfs", "fdisk", "parted", "wipefs",
    "shutdown", "reboot", "poweroff", "halt", "truncate",
    # Windows / PowerShell (aliases included)
    "del", "erase", "rd", "format", "diskpart",
    "remove-item", "ri", "remove-itemproperty",
    "clear-content", "clc", "clear-item", "cli", "clear-disk",
    "clear-recyclebin", "stop-computer", "restart-computer",
})

_READ_COMMANDS = frozenset({
    # POSIX
    "ls", "cat", "head", "tail", "grep", "find", "pwd", "whoami", "echo",
    "printf", "date", "uname", "hostname", "df", "du", "free", "ps", "top",
    "wc", "sort", "uniq", "which", "file", "stat", "env", "id", "uptime",
    "tr", "cut", "less", "more", "basename", "dirname", "tree",
    # NOT listed on purpose: sed (-i edits in place), awk (can invoke
    # system()), tee (writes files) — they fall through to MODIFY.
    # Windows / PowerShell (aliases included)
    "dir", "type", "where.exe", "findstr", "hostname.exe", "ver", "systeminfo",
    "get-childitem", "gci", "get-content", "gc", "get-item", "gi",
    "get-process", "gps", "get-date", "get-location", "gl", "get-service",
    "get-command", "gcm", "get-help", "select-string", "sls", "select-object",
    "select", "measure-object", "measure", "test-path", "resolve-path",
    "write-output", "write-host", "format-table", "ft", "format-list", "fl",
    "out-string", "compare-object", "sort-object", "where-object",
    "out-null", "out-host",
})

# PowerShell Verb-Noun classification for cmdlets not covered above. The verb
# is the part before the dash; e.g. ``Uninstall-Module`` → "uninstall".
_DESTRUCTIVE_VERBS = frozenset({"remove", "clear", "reset", "uninstall"})
_READ_VERBS = frozenset({
    "get", "select", "measure", "test", "find", "resolve", "compare", "show",
    "read", "convertto", "convertfrom",
})

# Shells whose inline payload (``-c``) is classified recursively. Without a
# payload and without a script argument they read commands from a pipe.
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "ash", "csh", "tcsh"})
_POWERSHELLS = frozenset({"powershell", "pwsh"})
_PS_INLINE = frozenset({
    "-command", "-c", "-co", "-com", "-comm", "-comma", "-comman", "/c", "/command",
})
_PS_ENCODED = frozenset({
    "-encodedcommand", "-enc", "-e", "-ec", "-en", "-enco", "-encod",
    "-encode", "-encoded", "-encodedc", "-encodedco", "-encodedcom",
    "-encodedcomm", "-encodedcomma", "-encodedcomman", "/e", "/enc", "/encodedcommand",
})
_PS_ENCODED_PREFIX = "-encodedcommand"
_PS_INLINE_PREFIX = "-command"
# Interpreters: running a named script file is an ordinary unknown (MODIFY);
# inline code or code from stdin is opaque (DESTRUCTIVE).
_INTERPRETERS = frozenset({
    "python", "python3", "python2", "py", "pypy", "pypy3", "node", "nodejs",
    "deno", "bun", "perl", "ruby", "php", "lua", "osascript", "rscript",
})
_INLINE_CODE_FLAGS = frozenset({
    "-c", "-e", "-r", "-p", "--eval", "--print", "-command", "-", "-x",
})
# Evaluate their argument as code.
_EVALUATORS = frozenset({"eval", "iex", "invoke-expression"})
_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_QUOTES = "'\""
#: Options of a shell or an interpreter that take a word of their own.
_SHELL_VALUES = frozenset({"-o", "+o", "-O", "+O", "--rcfile", "--init-file"})
_INTERPRETER_VALUES = frozenset({"-W", "-X", "--check-hash-based-pycs"})
#: A word that is nothing but a variable.
_VARIABLE_WORD = re.compile(r"\$(?:\w+|[@*]|\{[^}]*\})")
#: A program's name that only a shell can finish (``r${x}m``, ``/bin/r?``); not a
#: variable alone, PowerShell's ``[int]$x`` or a script file (``run-$OS.sh``).
_UNFINISHED = re.compile(
    r"(?!\[[\w.]+\](?:$|::|\$)|.*\.\w+$)(?=.*[A-Za-z])(?=.*(?:\w\$|\$\{\w+\}\w|[*?]|\[.+\]))"
    r"[\w.${}*?\[\]]+"
)
#: An escape only a POSIX shell knows: whoever wrote it does not mean PowerShell.
_POSIX_ESCAPE = re.compile(r"\\[\"'\n\r]")
#: Nesting deeper than this is treated as opaque, and so is a line whose nested lines
#: are much longer than itself: ``find . -exec find . -exec ...`` multiplies them.
_MAX_DEPTH = 4
_MAX_NESTED = 20_000

_GIT_DESTRUCTIVE = frozenset({"reset", "clean"})
_GIT_VALUE_OPTIONS = frozenset({
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env",
})


@dataclass(frozen=True, slots=True)
class CommandImpact:
    """Classification result: the worst level across all command segments."""

    level: str  # READ | MODIFY | DESTRUCTIVE
    commands: tuple[str, ...]  # the classified leading words, for previews


class Call(tuple[str, ...]):
    """The words of one program call, and what else its line says about it."""

    #: Whether it reads what the program before it prints, and that text where the line says it.
    piped: bool
    fed: str
    #: Read as PowerShell does, though the line is written for a POSIX shell.
    misread: bool

    def __new__(
        cls, words: Iterable[str], piped: bool = False, fed: str = "", misread: bool = False
    ) -> Call:
        call = super().__new__(cls, words)
        call.piped, call.fed, call.misread = piped, fed, misread
        return call


def _strip_inline_quotes(token: str) -> str:
    """Remove shell quoting/backslash escapes used to obfuscate command names."""
    out: list[str] = []
    i = 0
    n = len(token)
    while i < n:
        ch = token[i]
        if ch in _QUOTES:
            i += 1
            continue
        if ch == "\\" and i + 1 < n and token[i + 1].isalpha():
            # Preserve Windows paths like ``C:\Windows\rm.exe`` by only unescaping
            # single backslash-escaped letters when no drive prefix is present.
            if not (i >= 2 and token[1] == ":"):
                out.append(token[i + 1])
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _normalize_word(token: str) -> str:
    cleaned = _strip_inline_quotes(token.strip())
    word = cleaned.lower().replace("\\", "/").rsplit("/", 1)[-1]
    return word.removesuffix(".exe")


def _tokens(words: Sequence[str]) -> tuple[list[str], bool]:
    """The words after wrappers, env assignments and shell keywords, and whether a wrapper led.

    Option tokens right after a wrapper (``sudo -u bob``, ``xargs -0``,
    ``timeout 10``) are skipped, so the wrapped command is the one classified.
    """
    tokens = list(words)
    wrapped = False
    while tokens:
        word = _normalize_word(tokens[0])
        if word == "command" and re.fullmatch("-p?[vV]", "".join(tokens[1:2])):
            tokens[:2] = ["which"]  # it only says where the program is
        elif word in _WRAPPERS:
            wrapped = True
            del tokens[0]
            values = _WRAPPER_VALUES.get(word, "")
            while tokens and (
                tokens[0].startswith("-")
                or (
                    word in {"timeout", "nice", "watch"}
                    and re.fullmatch(r"[+-]?\d+(?:\.\d+)?[smhd]?", tokens[0])
                )
            ):
                option = tokens.pop(0)
                if re.fullmatch(r"-[A-Za-z]+", option) and option[-1] in values:
                    del tokens[:1]
        elif word in LEADING or tokens[0] == "|" or _ENV_ASSIGN.match(tokens[0]):
            del tokens[0]
        else:
            break
    return tokens, wrapped


# ------------------------------------------------------------------ reading


@lru_cache(maxsize=64)
def simple_commands(line: str) -> tuple[Call, ...]:
    """Every program call in ``line``, as the words that program gets.

    What a shell, a wrapper or ``find -exec`` is handed to run is a call of its
    own next to the one that runs it. A line nested too deeply to be read is
    ``(UNREAD,)``.
    """
    left = [max(_MAX_NESTED, 8 * len(line))]
    return tuple(
        call if isinstance(call, Call) else Call(call) for call in _calls(line, 0, left)
    )


def program_calls(line: str) -> Iterator[Call]:
    """:func:`simple_commands` and what a project's runner starts (``uv run rm x``).

    For whoever looks for one program or one file. The level of a command leaves the
    runners out: ``uv run ruff format`` and ``uv run python -c`` are everyday work.
    """
    for call in simple_commands(line):
        yield call
        if call[1:2] not in ((_PROJECT_RUNNERS.get(_normalize_word(call[0])),), ("dlx",)):
            continue
        behind = list(call[2:])
        while behind and behind[0].startswith("-"):
            if _RUNNER_OPTION.fullmatch(behind.pop(0)):
                del behind[:1]
        yield from simple_commands(" ".join(_quoted(behind)))


def _calls(line: str, depth: int, left: list[int]) -> Iterator[Sequence[str]]:
    """``left`` is how much nested text may still be read, for the whole line."""
    left[0] -= len(line) if depth else 0
    if depth > _MAX_DEPTH or left[0] < 0:
        yield [UNREAD]
        return
    for powershell, commands in read_commands(line):
        misread = powershell and _POSIX_ESCAPE.search(line) is not None
        fed = ""
        for words in commands:
            piped = words[0] == "|"
            call = _from_its_program_on(list(words[1:] if piped else words))
            if not call or call[0] in _HEADERS:
                continue
            fed = fed if piped else ""
            yield Call(call, piped, fed, misread)
            inner = _started_by(call, fed)
            if inner != call and without_redirects(inner):
                yield Call(inner, piped, fed, misread)
                behind = len(call) - len(_tokens(call)[0])
                if inner[1:] and behind and call[behind - 1].startswith("--"):
                    yield Call(inner[1:], piped, fed, misread)  # ``sudo --user bob rm``
            for payload in _payloads(call, inner, fed):
                yield from _nested(payload, inner, depth + 1, left)
            fed = _printed(inner)


def _from_its_program_on(call: list[str]) -> list[str]:
    """``do rm x`` and ``2>/dev/null rm x`` are ``rm x``; ``done < file`` still reads the file."""
    while call and (call[0] in LEADING or call[0] in _CLOSING):
        call = call[1:]
    at = 0
    while at + 2 < len(call) and _REDIRECT_WORD.fullmatch(call[at]):
        at += 2
    return [*call[at:], *call[:at]]


def without_redirects(call: Sequence[str]) -> list[str]:
    """``touch x > /dev/null`` is ``touch x``."""
    return [
        word
        for before, word in zip(("", *call), call, strict=False)
        if not _REDIRECT_WORD.fullmatch(word) and not _REDIRECT_WORD.fullmatch(before)
    ]


#: How a shell is told to write a file; ``<>`` opens it for both.
_WRITES = (">", "&>", "<>")


def written(words: Sequence[str]) -> list[str]:
    """The files a call writes its output to."""
    pairs = zip(words, words[1:], strict=False)
    return [word for before, word in pairs if before.startswith(_WRITES)]


def without_output(words: Sequence[str]) -> list[str]:
    """The arguments of a call, without ``2> /dev/null``."""
    return [
        word
        for before, word in zip(words, words[1:], strict=False)
        if not (before.startswith(_WRITES) or word.startswith(_WRITES))
    ]


def _nested(line: str, by: list[str], depth: int, left: list[int]) -> Sequence[Sequence[str]]:
    """The calls of a line that ``by`` hands to a shell of its own; ``eval`` stays in this one."""
    calls = list(_calls(line, depth, left))
    return calls if by and _normalize_word(by[0]) in _EVALUATORS else in_its_own_shell(calls)


def _started_by(call: list[str], fed: str) -> list[str]:
    """The program behind wrappers and assignments, with what ``xargs`` adds to it."""
    inner, _ = _tokens(call)
    while inner and _VARIABLE_WORD.fullmatch(inner[0]) and len(inner) > 1:
        # ``$SUDO rm``: an empty one leaves ``rm``; ``$x = rm`` runs it too.
        inner, _ = _tokens(inner[2 if inner[1] == "=" else 1 :])
    if inner and {"xargs", "parallel"}.intersection(map(_normalize_word, call)):
        handed, mark = fed.split() or [UNKNOWN], _place_of(call[: len(call) - len(inner)])
        if mark and any(mark in word for word in inner):
            return [part for word in inner for part in (
                [word.replace(mark, one) for one in handed] if mark in word else [word]
            )]
        return [*inner, *handed]
    return inner


def _place_of(options: list[str]) -> str:
    """What stands for the words ``xargs -I{}`` is fed, ``""`` where they come last."""
    for option, value in zip(options, [*options[1:], ""], strict=True):
        if found := re.fullmatch(r"-[0rtpx]*(?:I(.*)|(i))|--replace(?:=(.*))?", option):
            return found[1] or (value if option[-1] == "I" else found[3] or "{}")
    return "{}" if "parallel" in map(_normalize_word, options) else ""


def _payloads(call: list[str], inner: list[str], fed: str) -> Iterator[str]:
    """The command lines this call hands to a shell of its own."""
    if _normalize_word(call[0]) == "env":  # ``env -S "rm x"``
        lines = (
            " ".join([re.sub(r"^(-S|--split-string=?)", "", a), *call[i + 1 :]])
            for i, a in enumerate(call) if a.startswith(("-S", "--split-string"))
        )
        yield next(lines, "")  # what follows the first is part of it
    if not inner:
        return
    yield _moved(call[: len(call) - len(_tokens(call)[0])], inner)
    word, args = _normalize_word(inner[0]), inner[1:]
    if " " in inner[0]:  # ``watch "rm x"``: the quoted line is the program
        yield inner[0]
    if word in _SHELLS or word in _USER_SHELLS:
        started = _handed_on(word, args) if "-u" in args else ""  # ``runuser -u me rm x``
        yield started or _shell_c_payload(inner) or ""
        if not _names_a_script(args, _SHELL_VALUES):
            yield fed
            yield from (args[i + 1] for i, a in enumerate(args[:-1]) if a == "<<<")
    elif word == "find":
        yield from _exec_lines(args)
    else:
        yield _handed_on(word, args)


def _moved(options: list[str], inner: list[str]) -> str:
    """``env -C folder rm x`` and ``sudo --chdir=folder rm x`` as ``cd folder && rm x``."""
    for option, after in zip(options, [*options[1:], inner[0]], strict=False):
        if found := re.fullmatch(r"-[a-zA-Z0]*[CD](.*)|--chdir(?:=(.*))?", option, re.S):
            to = found[1] or found[2]
            # ``--chdir folder rm x``: the folder was taken for the program.
            run = inner[1:] if not to and after is inner[0] else inner
            return " ".join(["cd", *_quoted([to or after]), "&&", *_quoted(run)])
    return ""


def _handed_on(word: str, args: list[str]) -> str:
    if word == "cmd":
        at = next((i for i, a in enumerate(args) if a.lower() in ("/c", "/k", "/r")), len(args))
        return " ".join(args[at + 1 :]).replace("^", "")
    if word in _POWERSHELLS:
        return _ps_payload(args) or ""
    if word in _CARRIERS:
        return _carried(word, args)
    return " ".join(args) if word in _EVALUATORS else ""


def _carried(word: str, args: list[str]) -> str:
    operands, takes_value = _CARRIERS[word]
    while args[1:] and args[0].startswith("-") and args[0] not in ("--", "-c"):
        args = args[2 if args[0][-1] in takes_value and args[0][:2] != "--" else 1 :]
    args = args[operands:]
    while args[1:] and re.fullmatch(r"[\d,-]+", args[0]) and args[0] != "--":
        args = args[1:]  # ``taskset -c 0,2 rm x``
    if args[1:] and args[0] in ("--", "-c"):  # ``flock f -c "rm x"``
        return " ".join(args[1:] if args[0] == "-c" or word == "ssh" else _quoted(args[1:]))
    return " ".join(args if word == "ssh" else args[:1] if word == "trap" else _quoted(args))


def _exec_lines(args: list[str]) -> Iterator[str]:
    """What ``find -exec ... ;`` runs."""
    behind = 0
    for i, arg in enumerate(args):
        if i >= behind and arg.lower() in _FIND_EXEC:
            behind = next((j for j in range(i, len(args)) if args[j] in (";", "+")), len(args))
            yield " ".join(_quoted(args[i + 1 : behind]))


def _quoted(words: Iterable[str]) -> Iterator[str]:
    return ("'" + word.replace("'", "'\\''") + "'" for word in words)


def _printed(call: list[str]) -> str:
    """What ``echo`` or a here-document puts into the pipe behind it."""
    if "<<<" in call[:-1]:
        return call[call.index("<<<") + 1]
    word = _normalize_word(call[0]) if call else ""
    return " ".join(call[1:]) if word in ("echo", "printf", "write-output") else ""


def commands_in(args: Any, keys: Iterable[str] = ("command", "cmd")) -> list[str]:
    """Every command line among a call's arguments, at any depth: ``run_shell`` takes one,
    a workflow somebody saves carries one per step."""
    if isinstance(args, (list, tuple)):
        return [line for item in args for line in commands_in(item, keys)]
    if not isinstance(args, dict):
        return []
    found: list[str] = []
    for key, value in args.items():
        if key not in keys:
            found += commands_in(value, keys)
        elif isinstance(value, str):
            found.append(value)
        elif isinstance(value, (list, tuple)):  # an argv
            found.append(" ".join(_quoted(str(part) for part in value)))
    return found


# -------------------------------------------------------------- classifying


def _shell_c_payload(words: Sequence[str]) -> str | None:
    """Extract inline ``-c`` payload, including combined flags (``-lc``, ``-c'...'``)."""
    for i, token in enumerate(words[1:], start=1):
        low = token.lower()
        if low == "--":
            return None
        if not low.startswith("-") or low.startswith("--"):
            continue
        # Combined short flags such as ``-lc`` / ``-ec`` or attached payload ``-c'rm -rf'``
        flag_body = low[1:]
        if "c" in flag_body:
            idx = flag_body.index("c")
            if all(ch.isalpha() for ch in flag_body[:idx]):
                return " ".join([token[1 + idx + 1 :], *words[i + 1 :]]).strip()
    return None


def _is_ps_flag(token: str, full_name: str, explicit: frozenset[str]) -> tuple[bool, str]:
    """Match PowerShell unambiguous prefix/slash/colon-attached flag forms."""
    low = token.lower()
    flag, sep, attached = low.partition(":")
    if flag in explicit:
        raw_attached = token.partition(":")[2] if sep else ""
        return True, raw_attached
    if flag.startswith("/") and len(flag) >= 2:
        flag = "-" + flag[1:]
    if flag.startswith("-") and len(flag) >= 2 and full_name.startswith(flag):
        raw_attached = token.partition(":")[2] if sep else ""
        return True, raw_attached
    return False, ""


def _interpreter_has_inline_code(args: list[str]) -> bool:
    for arg in args:
        if arg == "--":
            return False
        if arg in _INLINE_CODE_FLAGS:
            return True
        if arg.startswith("--eval=") or arg.startswith("--print="):
            return True
        # Combined short flags or attached payload: ``-uc``, ``-c'...'``, ``-e'...'``
        if arg.startswith("-") and not arg.startswith("--") and len(arg) >= 2:
            body = arg[1:]
            for flag_ch in ("c", "e", "r", "p"):
                if flag_ch in body and all(ch.isalpha() for ch in body[: body.index(flag_ch)]):
                    return True
    return False


def _ps_payload(args: Sequence[str]) -> str | None:
    """What ``powershell -Command`` runs; ``None`` without that flag."""
    for i, arg in enumerate(args):
        matched, attached = _is_ps_flag(arg, _PS_INLINE_PREFIX, _PS_INLINE)
        if matched:
            return " ".join([attached, *args[i + 1 :]]).strip().strip(_QUOTES)
    return None


def _names_a_script(args: Sequence[str], takes_value: frozenset[str] = frozenset()) -> bool:
    """Whether a shell or interpreter is given a file to run, and not its standard input."""
    skip = False
    for arg in args:
        if skip:
            skip = False
        elif arg in ("-", "-s", UNKNOWN) or arg.startswith(("<", "/dev/stdin", "/dev/fd/")):
            return False
        elif arg.startswith(">") or arg in takes_value:
            skip = True
        elif not arg.startswith(("-", "+")):
            return True
    return False


def _runs_unseen_code(word: str, args: list[str]) -> bool:
    """Whether this program runs code nobody here can read."""
    if word in _EVALUATORS:
        return True
    if word in _SHELLS:
        if "--version" in args or "--help" in args or _shell_c_payload(["", *args]) is not None:
            return False
        return not _names_a_script(args, _SHELL_VALUES)
    if word == "cmd":
        return not args
    if word in _POWERSHELLS:
        if any(_is_ps_flag(a, _PS_ENCODED_PREFIX, _PS_ENCODED)[0] for a in args):
            return True
        return _ps_payload(args) is None and (not args or "-" in args)
    if word in _INTERPRETERS or re.sub(r"\d[\d.]*$", "", word) in _INTERPRETERS:
        asks = {"--version", "--help", "-V", "-h"}
        if not word.startswith("py"):
            asks |= {"-v", "--test"}
        if _interpreter_has_inline_code(args):
            return True
        if word.startswith("py") and any(a.startswith("-m") for a in args):
            return False
        return not _names_a_script(args, _INTERPRETER_VALUES) and not asks.intersection(args)
    return False


def _up_to_script(words: Sequence[str]) -> Sequence[str]:
    """``python -m pytest -x``: what follows the module or the script is not Python's."""
    if not _normalize_word(words[0]).startswith("py"):
        return words
    before = ""
    for at, word in enumerate(words[1:], start=1):
        if before == "-m" or word[:1] not in ("-", "<", "$") and before not in _INTERPRETER_VALUES:
            return words[: at + 1]
        before = word
    return words


def _names_no_program(words: Sequence[str]) -> bool:
    """Something else stands where the program's name should: a substitution, a pattern,
    or a workflow's ``{{input.x}}``."""
    if _ENV_ASSIGN.match(words[0]):
        return False
    name = words[0].replace("\\", "/").rsplit("/", 1)[-1]
    if UNKNOWN in name or words[0] == UNREAD or name.startswith("{{"):
        return True
    return len(words) > 1 and len(name) < 200 and _UNFINISHED.fullmatch(name) is not None


def _classify_git(args: list[str]) -> tuple[str, str]:
    while args and args[0].startswith("-"):  # git's own options stand before the subcommand
        args = args[2 if args[0] in _GIT_VALUE_OPTIONS else 1 :]
    sub, rest = (args[0].strip(_QUOTES).lower(), args[1:]) if args else ("", [])
    if sub in _GIT_DESTRUCTIVE:
        return DESTRUCTIVE, f"git {sub}"
    if sub == "branch" and any(t in {"-D", "--delete"} for t in rest):
        return DESTRUCTIVE, "git branch -D"
    if sub == "tag" and any(t in {"-d", "--delete"} for t in rest):
        return DESTRUCTIVE, "git tag -d"
    return MODIFY, f"git {sub}".strip()


def _classify_find_or_sort(word: str, args: list[str]) -> tuple[str, str] | None:
    if word == "find":
        low = [a.lower() for a in args]
        if any(a.startswith("-delete") for a in low):
            return DESTRUCTIVE, "find -delete"
        if any(a in _FIND_EXEC or a.startswith(("-fprint", "-fls")) for a in low):
            return MODIFY, "find"  # what it runs is a call of its own
    if word == "sort" and any(a == "-o" or a.startswith("--output") for a in args):
        return MODIFY, "sort"
    return None


def _classify_call(words: Sequence[str]) -> tuple[str, str]:
    """Return (level, command_word) for the words of one simple command."""
    tokens, wrapped = _tokens(words)
    if not tokens:
        return READ, ""
    word, args = _normalize_word(tokens[0]), tokens[1:]
    if not word:
        return READ, ""

    if _runs_unseen_code(word, args):
        return DESTRUCTIVE, word

    if word == "git":
        return _classify_git(args)
    if word == "reg":
        sub = args[0].strip(_QUOTES).lower() if args else ""
        return (DESTRUCTIVE if sub == "delete" else MODIFY), f"reg {sub}".strip()

    special = _classify_find_or_sort(word, args)
    if special is not None:
        return special

    # A wrapper can hide the real command behind its own arguments
    # (``sudo -u bob rm``): any destructive word in a wrapped segment counts.
    if wrapped and any(_normalize_word(t) in _DESTRUCTIVE_COMMANDS for t in tokens):
        return DESTRUCTIVE, word

    if word in _DESTRUCTIVE_COMMANDS:
        return DESTRUCTIVE, word
    if word in _READ_COMMANDS:
        return READ, word

    # PowerShell Verb-Noun fallback ("format" alone is format.com, handled
    # above; "format-table" reaches this branch and reads). A path or a file
    # name (``./get-everything-wiped.sh``) is no cmdlet.
    if "-" in word and not re.search(r"[./\\]", tokens[0]):
        verb = word.split("-", 1)[0]
        if verb in _DESTRUCTIVE_VERBS:
            return DESTRUCTIVE, word
        if verb in _READ_VERBS:
            return READ, word

    # Unknown commands default to MODIFY — never assume a stranger only reads.
    return MODIFY, word


def _raw_level(words: list[str], depth: int) -> tuple[str, str]:
    """The level of raw text, with what a shell in it is handed (``-c``)."""
    level, word = _classify_call(words)
    if word in _SHELLS or word in _POWERSHELLS or word == "cmd":
        inner, _ = _tokens(words)
        for payload in filter(None, _payloads(words, inner, "")):
            if depth > _MAX_DEPTH:
                return DESTRUCTIVE, word
            nested = _classify(payload.strip(_QUOTES), depth + 1).level
            level = max(level, nested, key=_SEVERITY.__getitem__)
    return level, word


def classify_command(command: str, *, passive_git: bool = False) -> CommandImpact:
    """Classify a full shell command string (worst segment wins).

    ``passive_git`` is for a tool that runs plain git readings through
    ``shell_git.passive_call``: those count as READ.
    """
    git_args = passive_args(command) if passive_git else None
    if git_args:
        return CommandImpact(level=READ, commands=(f"git {git_args[0]}",))
    return _classify(command, 0)


def _classify(command: str, depth: int) -> CommandImpact:
    levels = [
        DESTRUCTIVE if _names_no_program(words) else _classify_call(_up_to_script(words))[0]
        for words in simple_commands(command)
    ]
    names: list[str] = []
    for segment in _SEGMENT_SPLIT.split(command):
        level, word = _raw_level(segment.split(), depth)
        levels += [level, MODIFY] if _REDIRECT.search(segment) else [level]
        if word:
            names.append(word)
    return CommandImpact(
        level=max(levels, key=_SEVERITY.__getitem__, default=READ), commands=tuple(names)
    )
