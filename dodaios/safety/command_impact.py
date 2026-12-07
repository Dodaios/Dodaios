"""Deterministic impact classification for shell commands.

Answers, without any LLM involvement, the question a non-technical user needs
answered before a command runs: does this only READ, does it MODIFY something,
or does it DELETE/destroy something? Used by ``RunShellTool`` to escalate
destructive commands to the ``ask`` tier via the ``risk_tier_for_args`` hook
(same pattern as the gmail per-action tiers, forensic 2026-06-19), and
intended as the basis for plain-language previews in the UI/voice surface.

Design constraints:
- Pure token heuristics, no shell parser: commands are split at pipe/chain
  separators and the leading word of every segment is classified. False
  positives escalate (a read misread as modify is harmless); unknown commands
  default to MODIFY, never to READ.
- Cross-shell: understands POSIX names (``rm``, ``ls``), PowerShell
  Verb-Noun cmdlets (``Remove-Item``) and their aliases (``del``, ``gci``).
- A ``>`` / ``>>`` redirect escalates a read to MODIFY (it writes a file),
  quoted ``>`` characters cause at most an over-escalation, never an
  under-escalation.
- Nested commands are classified, not trusted (security audit 2026-11-09:
  ``sh -c 'rm -rf ~'``, ``echo $(rm -rf ~)``, ``echo hi & rm -rf ~`` and
  ``find ~ -exec rm`` all read as harmless before). Splitting also happens at
  ``&``, backticks, ``$(``, parentheses and braces; a shell's ``-c`` payload,
  ``cmd /c`` and ``powershell -Command`` are classified recursively; code a
  classifier cannot see (``python -c``, ``node -e``, ``eval``, ``iex``,
  encoded PowerShell, a shell reading a pipe as in ``curl ... | sh``) counts
  as DESTRUCTIVE, because nothing proves it is not.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

READ = "read"
MODIFY = "modify"
DESTRUCTIVE = "destructive"

_SEVERITY = {READ: 0, MODIFY: 1, DESTRUCTIVE: 2}

# Segment separators: |, ||, &&, ;, newlines. Splitting inside quotes is
# acceptable — extra segments can only escalate severity, never lower it.
_SEGMENT_SPLIT = re.compile(r"\|\||&&|;|\||\n|\r|&|`|\$\(|[(){}]")
_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_REDIRECT = re.compile(r">{1,2}")

# Prefix words that wrap the real command.
_WRAPPERS = frozenset({
    "sudo", "doas", "time", "timeout", "nice", "ionice", "nohup", "env",
    "command", "builtin", "exec", "xargs", "stdbuf", "setsid", "watch",
    "parallel", "strace",
})

_DESTRUCTIVE_COMMANDS = frozenset({
    # POSIX
    "rm", "rmdir", "shred", "dd", "mkfs", "fdisk", "parted", "wipefs",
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
})

# PowerShell Verb-Noun classification for cmdlets not covered above. The verb
# is the part before the dash; e.g. ``Uninstall-Module`` → "uninstall".
_DESTRUCTIVE_VERBS = frozenset({"remove", "clear", "reset", "uninstall"})
_READ_VERBS = frozenset({
    "get", "select", "measure", "test", "find", "resolve", "compare", "show",
    "read", "convertto", "convertfrom", "out",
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
#: Nesting deeper than this is treated as opaque.
_MAX_DEPTH = 4

# Subcommand-sensitive commands: "git status" reads, "git reset" destroys.
# ``config``, ``branch``, ``tag``, and ``remote`` can mutate/delete or configure
# arbitrary command execution (e.g. ``core.fsmonitor`` / ``core.sshCommand``).
_GIT_READ = frozenset({
    "status", "log", "diff", "show", "describe", "blame",
    "shortlog", "ls-files", "rev-parse",
})
_GIT_DESTRUCTIVE = frozenset({"reset", "clean"})


@dataclass(frozen=True, slots=True)
class CommandImpact:
    """Classification result: the worst level across all command segments."""

    level: str  # READ | MODIFY | DESTRUCTIVE
    commands: tuple[str, ...]  # the classified leading words, for previews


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


def _tokens(segment: str) -> tuple[list[str], bool]:
    """Tokens after wrapper words and env assignments, and whether a wrapper led.

    Option tokens right after a wrapper (``sudo -u``, ``xargs -0``,
    ``timeout 10``) are skipped, so the wrapped command is the one classified.
    """
    tokens = segment.strip().split()
    wrapped = False
    while tokens:
        word = _normalize_word(tokens[0])
        if word in _WRAPPERS:
            wrapped = True
            tokens = tokens[1:]
            while tokens and (
                tokens[0].startswith("-")
                or (
                    word in {"timeout", "nice", "watch"}
                    and re.fullmatch(r"[+-]?\d+(?:\.\d+)?[smhd]?", tokens[0])
                )
            ):
                tokens = tokens[1:]
        elif _ENV_ASSIGN.match(tokens[0]):
            tokens = tokens[1:]
        else:
            break
    return tokens, wrapped


def _leading_word(segment: str) -> tuple[str, str]:
    """Return (command, subcommand) of a segment, normalized.

    Strips wrapper words, env assignments, path prefixes, quotes and ``.exe``
    suffixes; lowercases. Empty strings when the segment has no word.
    """
    tokens, _ = _tokens(segment)
    if not tokens:
        return "", ""
    sub = tokens[1].strip(_QUOTES).lower() if len(tokens) > 1 else ""
    return _normalize_word(tokens[0]), sub


def _payload_after(segment: str, flags: frozenset[str]) -> str | None:
    """The raw text after the first token in ``flags`` (case-insensitive)."""
    parts = segment.split()
    for i, token in enumerate(parts):
        if token.lower() in flags:
            return " ".join(parts[i + 1:]).strip().strip(_QUOTES)
    return None


def _shell_c_payload(segment: str) -> str | None:
    """Extract inline ``-c`` payload, including combined flags (``-lc``, ``-c'...'``)."""
    parts = segment.split()
    for i, token in enumerate(parts[1:], start=1):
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
                attached = token[1 + idx + 1 :]
                tail = " ".join(parts[i + 1 :])
                combined = f"{attached} {tail}".strip() if attached else tail.strip()
                return combined.strip(_QUOTES)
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


def _ps_nested_level(tokens: list[str], args: list[str], depth: int) -> str | None:
    for a in tokens[1:]:
        matched, _ = _is_ps_flag(a, _PS_ENCODED_PREFIX, _PS_ENCODED)
        if matched:
            return DESTRUCTIVE
    for i, a in enumerate(tokens[1:], start=1):
        matched, attached = _is_ps_flag(a, _PS_INLINE_PREFIX, _PS_INLINE)
        if matched:
            tail = " ".join(tokens[i + 1 :])
            payload = (f"{attached} {tail}".strip() if attached else tail.strip()).strip(_QUOTES)
            return _classify(payload, depth + 1).level if payload else MODIFY
    return DESTRUCTIVE if (not args or "-" in args) else None


def _nested_level(word: str, segment: str, depth: int) -> str | None:
    """Level of commands hidden inside this segment, or None if there are none."""
    tokens, _ = _tokens(segment)
    args = [t.lower() for t in tokens[1:]]
    if word in _EVALUATORS:
        return DESTRUCTIVE
    if word in _SHELLS:
        payload = _shell_c_payload(segment)
        if payload is not None:
            return _classify(payload, depth + 1).level if payload else MODIFY
        return DESTRUCTIVE if (not args or args[0] in ("-", "-s", "-i")) else None
    if word == "cmd":
        payload = _payload_after(segment, frozenset({"/c", "/k", "/r"}))
        if payload is not None:
            return _classify(payload, depth + 1).level if payload else MODIFY
        return DESTRUCTIVE if not args else None
    if word in _POWERSHELLS:
        return _ps_nested_level(tokens, args, depth)
    if word in _INTERPRETERS:
        return DESTRUCTIVE if (not args or _interpreter_has_inline_code(args)) else None
    if word == "find":
        payload = _payload_after(segment, _FIND_EXEC)
        if payload is not None:
            inner = payload.rstrip(";+\\ ").replace("{}", "")
            return _classify(inner, depth + 1).level if inner.strip() else MODIFY
    return None


def _classify_git(sub: str, segment: str) -> tuple[str, str]:
    if sub in _GIT_DESTRUCTIVE:
        return DESTRUCTIVE, f"git {sub}"
    rest = segment.split()[2:]
    if sub == "branch" and any(t in {"-D", "--delete"} for t in rest):
        return DESTRUCTIVE, "git branch -D"
    if sub == "tag" and any(t in {"-d", "--delete"} for t in rest):
        return DESTRUCTIVE, "git tag -d"
    if sub in _GIT_READ:
        return READ, f"git {sub}"
    return MODIFY, f"git {sub}".strip()


def _classify_find_or_sort(word: str, segment: str) -> tuple[str, str] | None:
    if word == "find":
        low_seg = segment.lower()
        if "-delete" in low_seg:
            return DESTRUCTIVE, "find -delete"
        if any(flag in low_seg for flag in ("-fprint", "-fls", "-fprintf")):
            return MODIFY, "find"
    if word == "sort" and re.search(r"(?:^|\s)(?:-o|--output(?:=|\s))", segment):
        return MODIFY, "sort"
    return None


def _classify_segment(segment: str, depth: int = 0) -> tuple[str, str]:
    """Return (level, command_word) for one pipe/chain segment."""
    word, sub = _leading_word(segment)
    if not word:
        return READ, ""

    nested = _nested_level(word, segment, depth)
    if nested == DESTRUCTIVE:
        return DESTRUCTIVE, word

    if word == "git":
        return _classify_git(sub, segment)
    if word == "reg":
        return (DESTRUCTIVE if sub == "delete" else MODIFY), f"reg {sub}".strip()

    special = _classify_find_or_sort(word, segment)
    if special is not None:
        return special

    # A wrapper can hide the real command behind its own arguments
    # (``sudo -u bob rm``): any destructive word in a wrapped segment counts.
    tokens, wrapped = _tokens(segment)
    if wrapped and any(_normalize_word(t) in _DESTRUCTIVE_COMMANDS for t in tokens):
        return DESTRUCTIVE, word

    if word in _DESTRUCTIVE_COMMANDS:
        return DESTRUCTIVE, word
    if nested is not None:
        # Nested commands that only read or modify: never report below MODIFY,
        # an interpreter or shell is not a plain read.
        return (MODIFY if _SEVERITY[nested] <= _SEVERITY[MODIFY] else nested), word
    if word in _READ_COMMANDS:
        return READ, word

    # PowerShell Verb-Noun fallback ("format" alone is format.com, handled
    # above; "format-table" reaches this branch and reads).
    if "-" in word:
        verb = word.split("-", 1)[0]
        if verb in _DESTRUCTIVE_VERBS:
            return DESTRUCTIVE, word
        if verb in _READ_VERBS:
            return READ, word

    # Unknown commands default to MODIFY — never assume a stranger only reads.
    return MODIFY, word


def _classify(command: str, depth: int) -> CommandImpact:
    if depth > _MAX_DEPTH:
        return CommandImpact(level=DESTRUCTIVE, commands=())
    level = READ
    words: list[str] = []
    for segment in _SEGMENT_SPLIT.split(command):
        seg_level, word = _classify_segment(segment, depth)
        if _REDIRECT.search(segment) and _SEVERITY[seg_level] < _SEVERITY[MODIFY]:
            seg_level = MODIFY
        if word:
            words.append(word)
        if _SEVERITY[seg_level] > _SEVERITY[level]:
            level = seg_level
    return CommandImpact(level=level, commands=tuple(words))


def classify_command(command: str) -> CommandImpact:
    """Classify a full shell command string (worst segment wins)."""
    return _classify(command, 0)
