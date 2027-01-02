"""Keep an assistant's own commands away from where the vault keeps its values.

On macOS every Dodaios secret lives in one Keychain item that any process of
the person can read through ``/usr/bin/security`` without a dialog
(``dodaios/core/keychain_bundle.py`` says why). An assistant runs its shell
commands as that person, so a command that names that item, dumps a keychain,
asks a keyring for a value or opens the file store would hand the owner's
secrets to the model. Such a command is refused:

- in the lead's ``run_shell`` and a society seat's ``society_shell``
  (``refusal``), before anything runs;
- in a Claude Code seat's own tools, through a ``PreToolUse`` hook that runs
  this file as a script (``hook_settings``). Exit code 2 blocks the call and
  the reason goes back to the model. Hooks run in every permission mode,
  "bypass" included: bypass skips asking, never this block.

Lexical, like the command blacklist. What counts is the files a command would show:
the line is followed the way a shell runs it (folders, variables, pipes, the lines in
``bash -c '…'`` and ``$(…)``), the paths and patterns it names are laid over the few
protected files, and it is refused when one of them is opened or lies in a folder it
searches, up to the home folder with the sign-ins of the coding CLIs. Text that is
searched for, written or printed is no path. A line that cannot be followed is refused
when it names a protected file or folder, or starts in one.

It stops the obvious and the accidental read. It is no wall against code written to
get round it: a script, a list of words that a program in another language puts
together, a copy or an archive, a folder that turns out not to exist, ``find`` with
``-o`` or ``-prune``, names that pass through ``grep`` or a PowerShell block, a folder
compared with ``diff``. That is why the values also never enter a prompt, a tool result
or a chat event. A seat on another computer has no hook: the store is not there.

This file imports nothing from ``dodaios``: the hook runs it with the app's
Python as a plain script, from whatever folder the chat works in.
"""

from __future__ import annotations

import json
import os
import re
import sys
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

__all__ = [
    "FROZEN_FLAG",
    "REFUSAL",
    "hook_command",
    "hook_settings",
    "kept_secrets",
    "main",
    "refusal",
    "touches_vault",
]

#: How a frozen build's executable is asked to act as the hook: it holds no
#: loose ``.py`` files and has no ``-m``, so ``dodaios/__main__.py`` answers this flag.
FROZEN_FLAG: Final[str] = "--vault-guard-hook"

REFUSAL: Final[str] = (
    "Refused: this command would read the owner's secret store (the Keychain, a keyring or "
    "Dodaios' credential file). Secrets are never shown to you. Use a stored secret by its "
    "environment variable name inside run_shell or society_shell, or ask for one with "
    "society_request_credential. To search a folder above such a file, name one of its "
    "subfolders, or leave the folder with the secret out, for example with the glob '!data'."
)

_COMMAND_PATTERNS: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        # The one Keychain item every Dodaios secret lives in, and its slots.
        r"__jarvis_vault__",
        r"\bsociety_(?:credential|login)\.",
        # macOS: reading a password item or a whole keychain.
        r"\b(?:find-generic-password|find-internet-password|dump-keychain)\b",
        r"\bsecurity\s+(?:-\S+\s+)*export\b",
        # Python keyring and Dodaios' own secret reader.
        r"\bkeyring\s+get\b",
        r"\bget_password\s*\(",
        r"\bget_credential\s*\(",
        r"\bget_secret(?:_any)?\s*\(",
        # Linux Secret Service, Windows Credential Manager.
        r"\bsecret-tool\s+(?:lookup|search)\b",
        r"\bGet-StoredCredential\b",
        r"\bCredRead\w*",
        r"Windows\.Security\.Credentials",
        # Another running command's environment, where its agent's credentials are set.
        r"/proc/[^\s/]+/(?:task/[^\s/]+/)?environ\b",
        # The 0600 file store and local secret files on disk.
        r"(?:^|[\s'\"/=:])data(?:-dev)?[/\\]credentials\.json\b",
        r"(?:^|[\s'\"/=:])(?:data(?:-dev)?[/\\]|\.[/\\])?\.control_api_key\b",
        r"(?:^|[\s'\"/=:])(?:data(?:-dev)?[/\\])?mobile[/\\]vapid\.json\b",
        r"(?:^|[\s'\"/=:])(?:agentic_ide[/\\]pty|agent_chat[/\\]turn)_host(?:\.dev)?\.json\b",
        r"(?:^|[\s'\"/=:])(?:oauth_creds\.json|antigravity-oauth-token)\b",
        r"(?:^|[\s'\"/=:])(?:\.codex[/\\]auth\.json|\.claude[/\\]\.credentials\.json|\.grok[/\\]auth\.json)\b",
    )
)

#: Fields of a file tool (Read, Grep, Glob …) that name what it opens.
_PATH_KEYS: Final[tuple[str, ...]] = ("file_path", "path", "notebook_path", "pattern")
_FILE_STORE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?:^|[/\\])data(?:-dev)?[/\\]credentials\.json(?:\.unreadable-\d+)?"
    r"|(?:^|[/\\])(?:data(?:-dev)?[/\\])?\.control_api_key(?:\.env-seed)?"
    r"|(?:^|[/\\])mobile[/\\]vapid\.json"
    r"|(?:^|[/\\])(?:agentic_ide[/\\]pty|agent_chat[/\\]turn)_host(?:\.dev)?\.json"
    r"|(?:^|[/\\])(?:oauth_creds\.json|antigravity-oauth-token)"
    r"|(?:^|[/\\])(?:\.codex[/\\]auth\.json|\.claude[/\\]\.credentials\.json|\.grok[/\\]auth\.json))$",
    re.IGNORECASE,
)


# ---------------------------------------------------------------- the protected files

#: Folders of the coding CLIs under the home folder, with the sign-in each keeps there.
_SIGN_INS: Final[tuple[str, ...]] = (
    ".codex/auth.json",
    ".claude/.credentials.json",
    ".grok/auth.json",
    ".gemini/oauth_creds.json",
    ".gemini/antigravity-cli/antigravity-oauth-token",
)
#: Where the processes that hold the terminals and the turns keep the token they are reached
#: with, by its folder (``terminal/pty_host.py``, ``agent_chat/turn_host.py``).
_HOSTS: Final[dict[str, tuple[str, ...]]] = {
    "agentic_ide": ("pty_host.json", "pty_host.dev.json"),
    "agent_chat": ("turn_host.json", "turn_host.dev.json"),
}
_STORE_FILES: Final[tuple[str, ...]] = (
    "credentials.json",
    ".control_api_key",
    ".control_api_key.macos-owner",
    ".control_api_key.env-seed",
    "mobile/vapid.json",
    *(f"{folder}/{name}" for folder, names in _HOSTS.items() for name in names),
)


def _real(path: str) -> str:
    """``path`` with its links followed and ``/`` between its parts."""
    try:
        path = os.path.realpath(path) if os.path.isabs(path) else os.path.normpath(path)
    except (OSError, ValueError):  # no such path can be opened either
        path = os.path.normpath(path.replace("\0", ""))
    return path.replace("\\", "/")


@lru_cache(maxsize=4)
def _stores(home: str, local: str | None, named: str | None) -> dict[str, bool]:
    stores = [str(Path(__file__).resolve().parents[2] / "data"), f"{home}/.dodaios-data",
              f"{home}/.jarvis"]  # fmt: skip
    if local:
        # The earlier folder too; Windows finds it in any spelling.
        stores += [f"{local}/Dodaios", f"{local}/jarvis"]
    known = {_real(store): False for store in stores}
    return known | {_real(named.strip()): True} if named and named.strip() else known


def _put_aside(folder: str) -> list[str]:
    """The damaged credential files the app keeps in ``folder``: the keys are still in them."""
    return [file.name for file in Path(folder).glob("credentials.json.unreadable-*")]


def _own_stores() -> dict[str, bool]:
    """The folders this installation may keep its file store in (``config``'s
    ``_resolve_writable_data_dir``); True for the one the environment names."""
    env = os.environ
    return _stores(os.path.expanduser("~"), env.get("LOCALAPPDATA"), env.get("JARVIS_DATA_DIR"))


def _protected_files() -> list[str]:
    """The secret files that are there, and the one in the store the environment names."""
    home = _real(os.path.expanduser("~"))
    named = [f"{store}/credentials.json" for store, sure in _own_stores().items() if sure]
    files = [
        f"{store}/{name}" for store in _own_stores() for name in (*_STORE_FILES, *_put_aside(store))
    ]
    files += [f"{home}/{name}" for name in _SIGN_INS]
    there = [file for file in files if os.path.exists(file)]
    return sorted({*named, *there, *map(_real, there)})


def kept_secrets() -> tuple[tuple[str, str], ...]:
    """Each secret file that is there, with the data folder of the app or the folder of the
    coding CLI it lies in: whoever copies that folder has the file (``safety.command_limits``)."""
    home = _real(os.path.expanduser("~"))
    folders = {*_own_stores(), *(f"{home}/{name.partition('/')[0]}" for name in _SIGN_INS)}
    folders |= set(map(_real, folders))
    return tuple(
        (file, folder)
        for file in _protected_files() for folder in sorted(folders)
        if file.startswith(f"{folder}/")
    )


def _secret_names(folder: str) -> list[str]:
    """What a secret file in ``folder`` is called."""
    names = [".control_api_key", "oauth_creds.json", "antigravity-oauth-token"]
    own = os.path.basename(folder).lower()
    if own in {"data", "data-dev"} or folder in _own_stores():
        names += ["credentials.json", *_put_aside(folder)]
    if own == "mobile":
        names.append("vapid.json")
    names += _HOSTS.get(own, ())
    if own in {".codex", ".grok"}:
        names.append("auth.json")
    if own == ".claude":
        names.append(".credentials.json")
    return names


def _is_secret_file(path: str) -> bool:
    folder, name = os.path.split(path)
    name = name.lower()
    # The control key has copies with a suffix (``.control_api_key.macos-owner``).
    return name in _secret_names(folder) or name.startswith(".control_api_key")


# ------------------------------------------------------------------- words and patterns

#: Characters a shell gives a meaning. In quotes they have none and are kept as private ones.
_HIDE: Final[dict[int, str]] = {ord(c): chr(0xE000 + ord(c)) for c in "*?[]{}~"}
_SHOW: Final[dict[int, str]] = {ord(hidden): chr(c) for c, hidden in _HIDE.items()}
#: Stands for text only the shell will know: a variable, the output of a command.
_UNKNOWN: Final[str] = "\0"
_ACTIVE: Final[re.Pattern[str]] = re.compile(r"[*?\[\0]")
_GLOB: Final[re.Pattern[str]] = re.compile(r"[*?\[]")
_BRACES: Final[re.Pattern[str]] = re.compile(r"\{([^{}]*,[^{}]*)\}")
_MANY: Final[int] = 64


def _plain(word: str) -> str:
    return word.translate(_SHOW)


def _spelled_out(word: str) -> list[str]:
    """``word`` with its ``{a,b}`` written out."""
    words = [word]
    while (group := _BRACES.search(words[0])) and len(words) < _MANY:
        words = [
            one[: found.start()] + choice + one[found.end() :]
            for one in words
            for found in [_BRACES.search(one) or group]
            for choice in found[1].split(",")
        ]
    return words


def _fits(pattern: list[str], path: list[str], *, dots: bool = False) -> list[list[str]]:
    """What is left of ``path`` below each place ``pattern`` names in it.

    ``*`` leaves out dot files, as in a shell, unless ``dots``.
    """
    if not pattern:
        return [path]
    if pattern[:2] == ["**", "**"]:
        return _fits(pattern[1:], path, dots=dots)
    if pattern[0] == "**":
        ends = (_fits(pattern[1:], path[at:], dots=dots) for at in range(len(path) + 1))
        return [rest for end in ends for rest in end]
    if not path:
        return []
    name, one = path[0].lower(), pattern[0].lower()
    if _ACTIVE.search(one):
        if not dots and name.startswith(".") and one[0] not in ".\0":
            return []
        one = re.sub(r"[\uE000-\uF8FF]", lambda m: f"[{_plain(m[0])}]", one.replace("\0", "*"))
        if not fnmatchcase(name, one.replace("[^", "[!")):
            return []
    elif _plain(one) != name:
        return []
    return _fits(pattern[1:], path[1:], dots=dots)


# ---------------------------------------------------------------- what a search opens

#: Search tools that walk a folder without being told to, and the ones that need telling.
_WALKERS: Final[frozenset[str]] = frozenset({"rg", "ag", "ack", "ugrep"})
_GREPS: Final[frozenset[str]] = frozenset({"grep", "egrep", "fgrep", "zgrep", "findstr"})
#: Their options that take a value: single letters, then long names.
_GREP_VALUES: Final[tuple[str, str]] = (
    "ABCDdefm",
    "after-context before-context context binary-files devices directories exclude "
    "exclude-from exclude-dir file include label max-count regexp threads",
)
_RG_VALUES: Final[tuple[str, str]] = (
    "ABCEMTdefgjmrt",
    "after-context before-context color colors context encoding engine file glob iglob ignore "
    "ignore-dir ignore-file max-columns max-count max-depth maxdepth max-filesize pre pre-glob "
    "regexp replace sort sortr threads type type-add type-not",
)
#: With these a search prints names or numbers and no line of a file.
_NAMES_ONLY: Final[frozenset[str]] = frozenset(
    "-l -L -c -q --files --files-with-matches --files-without-match --count --count-matches "
    "--quiet --silent --type-list".split()
)
_Options = list[tuple[str, str]]


def _options(words: list[str], short: str, long: str) -> tuple[_Options, list[str]]:
    """The options of a search with their values, and the words that are none."""
    options: _Options = []
    others: list[str] = []
    rest = iter(words)
    for word in rest:
        text = _plain(word)
        if text == "--":
            others += rest
        elif text.startswith("--"):
            name, joined, value = text.partition("=")
            if not joined and name[2:] in long.split():
                value = _plain(next(rest, ""))
            options.append((name, value))
        elif text.startswith("-") and len(text) > 1:
            for at, letter in enumerate(text[1:], 2):
                if letter in short:
                    options.append((f"-{letter}", text[at:] or _plain(next(rest, ""))))
                    break
                options.append((f"-{letter}", ""))
        else:
            others.append(word)
    return options, others


def _grep_takes(options: _Options, named: str, rest: list[str]) -> bool:
    """Whether GNU grep's filters let in the file ``rest`` below the place it was given.

    A place on the command line fits a filter by the end of its path, whatever is found below
    it by its name alone. The last filter that fits decides.
    """
    given = [named[at + 1 :] for at, sign in enumerate(named) if sign == "/"]
    filters = [
        (option, glob.lower().rstrip("/"))
        for option, glob in options
        if option in {"--include", "--exclude", "--exclude-dir"}
    ]
    taken = [option for option, _ in filters if option != "--exclude-dir"][:1] != ["--include"]
    for option, glob in filters:
        if option == "--exclude-dir":
            if any(
                fnmatchcase(one.lower(), glob) for one in [*(given if rest else []), *rest[:-1]]
            ):
                return False
        elif any(fnmatchcase(one.lower(), glob) for one in rest[-1:] or given):
            taken = option == "--include"
    return taken


def _glob_parts(glob: str) -> list[str]:
    """The path a glob stands for in ripgrep: without a ``/`` in it, one in any folder."""
    parts = glob.lstrip("!").strip("/").split("/")
    if "/" not in glob.rstrip("/"):
        return ["**", *parts]
    if parts[-1] == "**":  # what is in a folder, not the folder
        parts.insert(-1, "*")
    return parts


def _rg_takes(
    globs: list[str], kinds: list[str], path: list[str], below: int, *, hidden: bool, ignored: int
) -> bool:
    """Whether ripgrep gets to a file: ``path`` from where it runs, ``below`` parts deep.

    ``ignored`` counts the parts below what git leaves out there (``_git_leaves_out``).
    The last glob that fits decides, then git, the file type and the dot in front.
    """
    for at in range(len(path) - below + 1, len(path) + 1):
        file = at == len(path)
        verdict = None
        for glob in globs:
            parts = _glob_parts(glob)
            if (not file or glob[-1] != "/") and [] in _fits(parts, path[:at], dots=True):
                verdict = glob[0] != "!"
        if verdict is None and file and any(glob[0] != "!" for glob in globs):
            verdict = False
        elif verdict is None and ignored == len(path) - at:
            verdict = False
        elif verdict is None and file and kinds:
            verdict = any(fnmatchcase(path[-1].lower(), kind) for kind in kinds)
        if not (hidden or path[at - 1][0] != "." if verdict is None else verdict):
            return False
    return True


def _type_filter(kind: str) -> str:
    """The files a ripgrep type stands for: only two of them take in a secret file."""
    return "*.json" if kind in {"json", "all"} else f"*.{kind}"


def _git_leaves_out(file: str, below: int) -> int:
    """How far from its end the checkout around a secret file ignores its path: 0 for the file
    itself, 1 for its folder, -1 for neither.

    Only for a search that comes through the checkout's top, ``below`` parts or more above the
    file: started further down, ripgrep does not always look up there.
    """
    parts = file.split("/")
    folders = range(len(parts) - 1, len(parts) - below - 1, -1)
    top = next((n for n in folders if os.path.exists("/".join([*parts[:n], ".git"]))), None)
    if top is None:
        return -1
    try:
        text = Path("/".join([*parts[:top], ".gitignore"])).read_text(encoding="utf-8")
    except (OSError, ValueError):  # no readable list: nothing is ignored
        return -1
    ignored = {line.strip().strip("/") for line in text.splitlines()}
    for end in range(top + 1, len(parts) + 1):
        folder = "/".join(parts[top : end - 1])
        if ignored & {"/".join(parts[top:end]), f"{folder}/*", f"{folder}/**"}:
            return len(parts) - end
    return -1


# ---------------------------------------------------------------- what a command line opens


class _Opens(Exception):
    """The line would show what is in a secret file."""


class _Unreadable(Exception):
    """The line is not written the way this file reads a shell."""


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


_MOVES: Final = _set("cd chdir pushd set-location push-location")
_MOVES_BACK: Final = _set("popd pop-location")
_SHELLS: Final = _set("sh bash zsh dash ksh fish cmd powershell pwsh")
_INTERPRETER: Final = re.compile(r"(?:python|pypy)[\d.]*w?|node|perl|ruby|php|bun")
#: They run the command that follows them; some of their options take a value.
_WRAPPERS: Final = _set(
    "sudo doas env timeout nice ionice nohup command exec builtin coproc stdbuf setsid flock "
    "xargs busybox watch caffeinate"
)
_WRAPPER_VALUES: Final = _set("-u -I -s -C -d -a -E -g --chdir")
#: Words a shell reads itself in front of a command.
_KEYWORDS: Final = _set("if then elif else fi while until do done time ! { } esac")
#: PowerShell's commands that hand on the files they are told to look for.
_ITEMS: Final = _set("get-childitem gci get-item gi get-itemproperty get-filehash get-acl")
#: Commands that show no line of the files they are given, only names, numbers or nothing.
_SHOWS_NOTHING: Final = _ITEMS | _set(
    "ls dir tree du df stat file wc test [ [[ realpath readlink dirname basename pwd echo printf "
    "chmod chown chgrp touch mkdir rmdir rm unlink cksum md5sum sha1sum sha256sum sha512sum shasum "
    "which test-path remove-item join-path unblock-file icacls attrib"
)
#: Copying is not looking: only a secret file named outright is refused.
_COPIES: Final = _set(
    "cp mv ln rsync scp tar zip copy move xcopy robocopy copy-item move-item compress-archive"
)
#: Their words are a message, or run on another computer or in a container.
_ELSEWHERE: Final = _set("git gh glab ssh docker podman kubectl")
#: Commands that hand on the names a pipe gives them.
_HANDS_ON: Final = _set("cat head tail sort uniq tac tee shuf")
#: PowerShell's readers: they expand a pattern in quotes too, and open the files a pipe names.
_CMDLETS: Final = _set("get-content gc select-string sls")
#: What a command inside quotes starts with; anything else in quotes is text.
_STARTS_COMMAND: Final = (
    _MOVES | _SHELLS | _WRAPPERS | _WALKERS | _GREPS | _HANDS_ON | _set("find less more jq sed awk")
)

_ENDS_WORD: Final = " \t\r\n;|&()<>"
_BLANKS: Final = re.compile(r"(?:[ \t\r]|\\\r?\n|#[^\n]*)*")
_SPACE: Final = re.compile(r"\s*")
_OPERATOR: Final = re.compile(r";;&?|;&|&&|\|\||\|&|[;&|\n)]")
_REDIRECT: Final = re.compile(r"(?:\d*|&)(<<<|<<-?|<>|<&|<|>>|>&|>\||>)")
_END_WORD: Final = re.compile(r"[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|(\\?[^\s;|&<>()'\"]+))")
_BARE: Final = re.compile(rf"[^{_ENDS_WORD}'\"\\$`]+")
_IN_QUOTES: Final = re.compile(r"[^\"\\$`]+")
_IN_BACKTICKS: Final = re.compile(r"`((?:[^`\\]|\\.)*)`", re.DOTALL)
_VARIABLE: Final = re.compile(
    r"\$(?:\{(?:env:)?(\w+)(?:\[[@*\d]+\])?\}|(?:env:)?([A-Za-z_]\w*|[\d@*#?$!-]))", re.IGNORECASE
)
_ASSIGNED: Final = re.compile(r"([A-Za-z_]\w*)\+?=(.*)", re.DOTALL)
#: Where PowerShell's text of several lines starts and ends: ``@'`` and ``'@``.
_TEXT_ENDS: Final = re.compile(r"@(['\"])[ \t]*\r?$|^(['\"])@", re.MULTILINE)
#: A text in the code of another language.
_STRING: Final = re.compile(
    r"'''(.*?)'''|\"\"\"(.*?)\"\"\"|'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"", re.DOTALL
)
#: Dodaios' own readers of a secret, called by a program.
_READS_SECRET: Final = re.compile(r"(?<!def )\bget_(?:\w+_)?secret\s*\(")
_WINDOWS_PATH: Final = re.compile(r"(?<=[\w.:~])\\(?=[\w.*~])|^\\\\(?=\w)")


class _Command:
    """The pieces of one command."""

    def __init__(self, words: list[str] | None = None) -> None:
        self.words = words or []
        self.opened: list[str] = []  # behind ``<``
        self.given: str | None = None  # the text of a heredoc
        self.group: list[str] | None = None  # what a ``(…)`` printed


class _Shell:
    """Follows a command line the way a shell runs it, as far as that decides which files it
    opens: folders, variables, pipes, and the lines inside quotes and ``$(…)``.

    Raises ``_Opens`` for a command that shows a secret file. Everything else answers with the
    words a command prints, where they are known: the next one may open the files they name.
    """

    def __init__(
        self, folder: str | None, files: list[str], names: dict[str, list[str]] | None = None
    ) -> None:
        self.folder = folder
        self.files = files
        self.names = {} if names is None else names
        self._left: list[str | None] = []  # the folders ``cd`` came from
        self._text = ""
        self._at = 0
        self._bodies: dict[int, int] = {}  # where a line goes on behind its heredocs

    # ------------------------------------------------------------ reading the line

    def run(self, text: str) -> list[str]:
        self._text, self._at, self._bodies = text, 0, {}
        return self._commands("")

    def inside(self, text: str) -> list[str]:
        """``text`` as the line of a shell of its own, started here."""
        return _Shell(self.folder, self.files, dict(self.names)).run(text)

    def _group(self) -> list[str]:
        """The rest of a ``(…)``: the folder and variables it changes are its own."""
        kept = self.folder, list(self._left), dict(self.names)
        printed = self._commands(")")
        self.folder, self._left, self.names = kept
        return printed

    def _skip(self, blank: re.Pattern[str]) -> None:
        found = blank.match(self._text, self._at)
        self._at = found.end() if found else self._at

    def _behind(self, sign: str, start: int) -> int:
        at = self._text.find(sign, start)
        if at < 0:
            raise _Unreadable
        return at + len(sign)

    def _over(self, brackets: str) -> None:
        """Skip from an opening bracket to the one that closes it."""
        deep = 0
        for found in re.compile(f"[{brackets}]").finditer(self._text, self._at):
            deep += 1 if found[0] == brackets[0] else -1
            if not deep:
                self._at = found.end()
                return
        raise _Unreadable

    def _commands(self, closing: str) -> list[str]:
        """Every command up to the closing bracket, or to the end; what they print."""
        printed: list[str] = []
        piped: list[str] | None = None
        now = _Command()
        while True:
            self._skip(_BLANKS)
            redirect = _REDIRECT.match(self._text, self._at)
            operator = _OPERATOR.match(self._text, self._at)
            if redirect:
                self._at = redirect.end()
                self._redirect(redirect[1], now)
                continue
            if operator is None and self._at < len(self._text):
                self._next_word(now)
                continue
            sign = operator[0] if operator else ""
            if now.words or now.opened or now.given is not None:
                said = self._command(now, piped)
            elif sign == "\n" and piped is not None:
                self._at += 1  # the pipe goes on in the next line
                continue
            else:
                said = now.group or []
            now = _Command()
            piped = said if sign in {"|", "|&"} else None
            printed += said if piped is None else []
            if sign in {"", ")"}:
                if sign != closing:
                    raise _Unreadable
                self._at += len(sign)
                return printed
            self._at = self._bodies.pop(self._at, self._at + len(sign))
            if sign[:2] in {";;", ";&"}:
                self._case_pattern()

    def _next_word(self, now: _Command) -> None:
        text, start = self._text, self._at
        if text.startswith("(", start):
            if re.compile(r"\(\s*\)").match(text, start):
                now.words = []  # ``name() …``: its commands are judged where they stand
                self._over("()")
            elif text.startswith("((", start):
                self._over("()")
                now.words.append(_UNKNOWN)
            elif now.words[0:1] in (["for"], ["foreach"]):
                raise _Unreadable
            else:
                self._at += 1
                now.group = self._group()
                if now.words:  # an argument in PowerShell; ``$n = (…).Count`` opens nothing
                    opens = not re.match(rf"{_UNKNOWN}|write-", now.words[0], re.IGNORECASE)
                    now.words += [*(now.group if opens else []), _UNKNOWN]
            return
        word = self._word()
        if not now.words and text[start : self._at] in _KEYWORDS:
            return
        if not now.words and word == ["[["]:
            self._at = self._behind("]]", self._at)
        now.words += word
        if now.words[0:1] == ["case"] and word == ["in"]:
            now.words = []
            self._case_pattern()

    def _case_pattern(self) -> None:
        """Skip what stands in front of the commands of a ``case``."""
        self._skip(_SPACE)
        if not self._text.startswith("esac", self._at):
            self._at = self._behind(")", self._at)

    def _redirect(self, sign: str, now: _Command) -> None:
        if sign in "<>" and self._text.startswith("(", self._at):
            self._at += 1
            self._group()
            now.words.append(_UNKNOWN)
        elif sign in {"<<", "<<-"}:
            now.given = self._heredoc()
        else:
            self._skip(_BLANKS)
            target = self._word()
            if sign == "<<<":
                now.given = "\n".join(map(_plain, target))
            elif sign in {"<", "<>"}:
                now.opened += target

    def _heredoc(self) -> str:
        """The text after ``<<END``; the line goes on behind it."""
        text = self._text
        end = _END_WORD.match(text, self._at)
        if end is None:
            raise _Unreadable
        self._at = end.end()
        word = end[1] or end[2] or end[3].lstrip("\\")
        line = text.find("\n", self._at)
        if line < 0:
            return ""
        start = self._bodies.get(line, line + 1)
        last = re.compile(rf"^\t*{re.escape(word)}[ \t\r]*$", re.MULTILINE).search(text, start)
        self._bodies[line] = min(last.end() + 1, len(text)) if last else len(text)
        body = text[start : last.start() if last else len(text)]
        if end[3] and end[3][0] != "\\":  # its ``$(…)`` run
            inner = _Shell(self.folder, self.files, dict(self.names))
            inner._text = body
            inner._quoted("")
        return body

    def _word(self) -> list[str]:
        """The next word; a list of names or ``{a,b}`` in it makes several."""
        text = self._text
        ways = [""]
        quoted = False
        while (char := text[self._at : self._at + 1]) and char not in _ENDS_WORD:
            if char == "'":
                end = self._behind("'", self._at + 1)
                more, quoted = [text[self._at + 1 : end - 1].translate(_HIDE)], True
                self._at = end
            elif char == '"':
                self._at += 1
                more, quoted = self._quoted('"'), True
            elif char == "\\":
                following = text[self._at + 1 : self._at + 2]
                # In PowerShell ``.\data\`` ends in one; elsewhere that is an escaped blank.
                part = r"[\w.*]|\s|$" if os.name == "nt" else r"[\w.*]"
                path = re.match(part, following) and re.search(r"[\w.:~\0]$", ways[-1])
                more = ["/"] if path else [following.strip("\r\n").translate(_HIDE)]
                self._at += 1 if path else 2  # ``C:\data`` or an escaped character
            elif char in "$`":
                more = self._expansion(quoted=False)
            else:
                start = self._at
                self._skip(_BARE)
                more = [text[start : self._at]]
            ways = _each_with(ways, more)
        if char == "(" and (ways[0].endswith("=") or ways[0] == "@"):
            self._at += 1  # ``names=(a b)``, and ``@('a', 'b')`` in PowerShell
            return [ways[0].removeprefix("@") + value for value in self._array()]
        words = [one for way in ways for one in _spelled_out(way)][:_MANY]
        return [word for word in words if word or quoted]

    def _array(self) -> list[str]:
        values: list[str] = []
        self._skip(_SPACE)
        while not self._text.startswith(")", self._at):
            start = self._at
            values += self._word()
            self._skip(_SPACE)
            if self._at == start:
                raise _Unreadable
        self._at += 1
        return values

    def _quoted(self, closing: str) -> list[str]:
        """The rest of a text in double quotes, or of a heredoc."""
        text = self._text
        ways = [""]
        while (char := text[self._at : self._at + 1]) != closing:
            if not char:
                raise _Unreadable
            if char in "$`":
                more = self._expansion(quoted=True)
            else:
                start = self._at
                self._skip(_IN_QUOTES)
                self._at = max(self._at, start + (2 if char == "\\" else 1))
                plain = text[start : self._at]
                plain = plain[1:] if char == "\\" and plain[1:] in '$`"\\' else plain
                more = [plain.translate(_HIDE)]
            ways = _each_with(ways, more)
        self._at += len(closing)
        return ways

    def _expansion(self, *, quoted: bool) -> list[str]:
        """What a ``$…`` or a text in backticks stands for."""
        text = self._text
        if text[self._at] == "`":
            inner = _IN_BACKTICKS.match(text, self._at)
            if inner is None:
                raise _Unreadable
            self._at = inner.end()
            return [*self.inside(re.sub(r"\\([`\\$])", r"\1", inner[1])), _UNKNOWN]
        name = _VARIABLE.match(text, self._at)
        if name:
            self._at = name.end()
            return self._value(name[1] or name[2], quoted=quoted)
        following = text[self._at + 1 : self._at + 2]
        self._at += 1
        if text.startswith("((", self._at) or following == "{":
            self._over("()" if following == "(" else "{}")
            return [_UNKNOWN]
        if following == "(":
            self._at += 1
            return [*self._group(), _UNKNOWN]
        # ``$'a\nb'`` and ``$"text"`` go on as quoted text.
        return [""] if following in {"'", '"'} and not quoted else ["$"]

    def _value(self, name: str, *, quoted: bool) -> list[str]:
        # PowerShell sets ``$HOME`` and ``$PWD`` itself, in any case, and Windows no ``HOME``.
        own = name in self.names
        name = name if own or name.upper() not in {"HOME", "PWD"} else name.upper()
        place = {"PWD": self.folder, "OLDPWD": self._left[-1] if self._left else None}
        if name in place:
            return [(place[name] or _UNKNOWN).translate(_HIDE)]
        known = os.path.expanduser("~") if name == "HOME" else _UNKNOWN
        values = self.names.get(name) or [os.environ.get(name, known).translate(_HIDE)]
        if quoted or name == "HOME":
            return values
        return [word for value in values for word in _plain(value).split()] or [""]

    # ------------------------------------------------------------ the places it names

    def place(self, word: str) -> str | None:
        """``word`` as one absolute path, its patterns kept; ``None`` where it cannot be known."""
        text = _WINDOWS_PATH.sub("/", word)
        if text.startswith("~"):
            user, sign, rest = text.partition("/")
            if _UNKNOWN in user:
                return None
            home = os.path.expanduser(_plain(user)).replace("\\", "/")  # ``C:\\Users\\me``
            text = f"{home.translate(_HIDE)}{sign}{rest}"
        text = os.path.expandvars(text) if os.name == "nt" else text
        if not re.match(r"/|[A-Za-z]:/", text):
            if self.folder is None:
                return None
            text = f"{self.folder.translate(_HIDE)}/{text}"
        elif self.folder and re.match("/(?!/)", text):  # Windows: on the drive of the command
            text = os.path.splitdrive(self.folder)[0] + text
        parts = text.split("/")
        at = next((i for i, part in enumerate(parts) if _ACTIVE.search(part)), len(parts))
        head = _real(_plain("/".join(parts[:at])) or "/").translate(_HIDE)
        return os.path.normpath("/".join([head.rstrip("/"), *parts[at:]]) or "/").replace("\\", "/")

    def below(self, word: str) -> list[tuple[str, list[str]]]:
        """The secret files a word names or a folder it names holds, with their parts below it."""
        place = self.place(word) if len(word) < 4096 else None
        if place is None:
            return []
        parts = place.rstrip("/").split("/")
        at = next((i for i, part in enumerate(parts) if _ACTIVE.search(part)), len(parts))
        head = _plain("/".join(parts[:at]))
        if at == len(parts) and _is_secret_file(head) and os.path.exists(head):
            return [(head, [])]
        near = [f"{head}/{name}" for name in _secret_names(head)]
        files = {*self.files, *(file for file in near if os.path.exists(file))}
        found = [
            (file, rest)
            for file in sorted(files)
            for rest in _fits(parts, file.split("/"))
            if len(rest) < 2 or os.path.exists(file)  # from further up only what is there counts
        ]
        if parts[-1][:1] == "." and _GLOB.search(parts[-1]) and fnmatchcase("..", parts[-1]):
            found += self.below("/".join([*parts[:-1], ".."]))  # older shells count it to ``.*``
        return _named_by_half(word, found) if _UNKNOWN in word else found

    def _names_file(self, word: str) -> bool:
        """Whether a word names a secret file, also behind ``--option=``, ``name=`` or ``@``."""
        text = word.partition("=")[2] if word.startswith("-") else word
        pieces = [piece.translate(_HIDE) for piece in re.split(r"[=@,]+", text) if piece != text]
        return any(not rest for one in [text, *pieces] if one for _, rest in self.below(one))

    def from_here(self, file: str, word: str) -> list[str]:
        """The parts of a path as a search shows it that was given ``word``."""
        folder = (self.folder or "").split("/")
        up = 0
        while word.split("/")[up : up + 1] == [".."]:
            up += 1
        start = "/".join(folder[: len(folder) - up])
        return [".."] * up + file.removeprefix(f"{start}/").strip("/").split("/")

    # ------------------------------------------------------------ what a command does

    def _command(self, now: _Command, piped: list[str] | None) -> list[str]:
        """Judge one command; what it prints."""
        kept = self.folder
        words, piped = self._unwrap(self._assign(now.words), None if now.opened else piped)
        first = words[0] if words else ""
        tool, args = _program(first), words[1:]
        if tool in _MOVES | _MOVES_BACK:
            self._move(tool, args)
            return []
        try:
            if any(map(self._names_file, _shown_behind(tool, now.opened))):
                raise _Opens
            if not _ACTIVE.search(first) and self._names_file(first):
                raise _Opens  # ``ReadAllText('…')``
            if _is_text(first, now.words):
                return words
            if re.search(r"\s", first):  # ``watch 'grep …'``
                return self.inside(_plain(first))
            if tool == "git":
                return self._git(args)
            if tool == "find":
                return self._find(args)
            if tool in _WALKERS | _GREPS:
                return self._search(tool, args, piped)
            if tool in _SHOWS_NOTHING:
                return self._lists(tool, args)
            if tool in _SHELLS:
                return self._runs_shell(tool, args, now.given, piped)
            if self._sets(tool, args, piped) or self._reads_keyring(tool, args):
                return []
            if _INTERPRETER.fullmatch(tool) or tool == _UNKNOWN:
                args = self._runs_code(args, now.given)
            self._reads(tool, args, piped)
            return (piped or []) if tool in _HANDS_ON else []
        finally:
            self.folder = kept

    def _assign(self, words: list[str]) -> list[str]:
        """Remember the variables a command sets, and take them off its front."""
        if words and words[0] in {"export", "local", "readonly", "declare"}:
            words = words[1:]
        fresh: dict[str, list[str]] = {}
        while words and (found := _ASSIGNED.fullmatch(words[0])):
            value = re.sub("^~", lambda _: os.path.expanduser("~"), found[2])
            fresh.setdefault(found[1], []).append(value[:4096].translate(_HIDE))
            words = words[1:]
        self.names.update(fresh)
        return words

    def _sets(self, tool: str, args: list[str], piped: list[str] | None) -> bool:
        """``for``, ``read`` and ``eval``: what they set lasts in this shell."""
        if tool in {"for", "select"} and args:
            self.names[_plain(args[0])] = args[2:] or [_UNKNOWN]
        elif tool == "read":
            self.names.update({name: [*(piped or []), _UNKNOWN] for name in args})
        elif tool == "eval":
            _Shell(self.folder, self.files, self.names).run(" ".join(map(_plain, args)))
        else:
            return False
        return True

    def _reads_keyring(self, tool: str, args: list[str]) -> bool:
        keyring = tool == "keyring" or args[:2] == ["-m", "keyring"]
        if (keyring and "get" in args) or (
            tool == "kwallet-query" and {"-r", "--read-password"} & set(args)
        ):
            raise _Opens
        return keyring

    def _unwrap(
        self, words: list[str], piped: list[str] | None
    ) -> tuple[list[str], list[str] | None]:
        """The command behind ``sudo``, ``env A=1`` or ``timeout 9``; ``xargs`` adds the pipe."""
        while words and (tool := _program(words[0])) in _WRAPPERS:
            words = words[2:] if tool == "flock" else words[1:]
            slot = ""
            while words and re.match(r"-|\d[\d.]*[smhd]?$|[A-Za-z_]\w*=", words[0]):
                option, joined, value = _plain(words[0]).partition("=")
                words = words[1:]
                if tool == "command" and option in {"-v", "-V"}:
                    return ["which"], piped
                if option in _WRAPPER_VALUES and not joined and words:
                    value, words = words[0], words[1:]
                if tool == "env" and option in {"-C", "--chdir"}:
                    self.folder = self.place(value)
                if tool == "xargs" and option.startswith("-I"):
                    slot = _plain(value) or option[2:]
            if tool == "xargs":
                words = _with_piped(words, slot, [*(piped or []), _UNKNOWN])
                piped = None
        return words, piped

    def _move(self, tool: str, args: list[str]) -> None:
        came = self.folder
        if tool in _MOVES_BACK:
            self.folder = self._left.pop() if self._left else came
            return
        target = next((w for w in args if w.lower() not in {"--", "/d", "-path", "-p"}), "~")
        if target == "-":
            self.folder = self._left[-1] if self._left else came
        elif _ACTIVE.search(target):
            inside = [file for file, rest in self.below(target) if len(rest) == 1]
            if inside:
                self.folder = os.path.dirname(inside[0])
            elif not any(len(rest) == 1 for _, rest in self.below(".")):
                self.folder = None  # somewhere else; a line that starts in the store's stays
        else:
            self.folder = self.place(target)
        self._left.append(came)

    def _runs_shell(
        self, tool: str, args: list[str], given: str | None, piped: list[str] | None
    ) -> list[str]:
        for at, word in enumerate(args, 1):
            if re.fullmatch(r"-\w*c|/c|-command", _plain(word), re.IGNORECASE):
                if tool in {"cmd", "powershell", "pwsh"}:
                    return self.inside(" ".join(map(_plain, args[at:])))
                given_on = args[at + 1 :] or [_UNKNOWN]  # ``$0`` and what comes after it
                names = {**self.names, **dict.fromkeys("01@*", given_on)}
                line = _plain("".join(args[at : at + 1]))
                return _Shell(self.folder, self.files, names).run(line)
            if word[:1] not in {"-", "+"}:
                self._reads(tool, args, None)  # a script
                return []
        return self.inside(given if given is not None else " ".join(map(_plain, piped or [])))

    def _runs_code(self, args: list[str], given: str | None) -> list[str]:
        """Judge a program in another language by the texts in it; the other arguments."""
        others = []
        rest = iter(args)
        for word in rest:
            if re.fullmatch(r"-\w*[ceE]|--eval|--print", word):
                given = _plain(next(rest, ""))
            else:
                others.append(word)
        self._code(given or "")
        return others

    def _code(self, text: str) -> None:
        if _READS_SECRET.search(_STRING.sub("''", text)):
            raise _Opens
        text = re.sub(r"['\"]\)?\s*/\s*['\"]", "/", text)  # ``Path('..') / 'data'``
        text = re.sub(r"([\w)\]])\s*/\s*(['\"])", rf"\1, \2{_UNKNOWN}/", text)  # ``root / 'data'``
        words = {one for found in _STRING.finditer(text) for one in found.groups() if one}
        stores: list[str] = []
        for word in words:
            if re.search(r"\s", word):
                self._quoted_command(word)
                continue
            word = re.sub(r"\{\w+\}", _UNKNOWN, word)
            # ``'/\d{4}/*'`` and ``'**/*.py'`` are as often an expression as a path.
            if _GLOB.search(word) and not _GLOB.split(word)[0].rpartition("/")[0]:
                continue
            if self._names_file(word):
                raise _Opens
            if not _ACTIVE.search(word):
                stores += [file for file, rest in self.below(word) if len(rest) == 1]
        # ``join('data', 'credentials.json')``, ``Path('data').glob('*.json')``
        beside = [word for word in words if "glob(" in text or not _GLOB.search(word)]
        for name in map(os.path.basename, stores):
            if any(len(word) > 1 and _fits([word], [name]) == [[]] for word in beside):
                raise _Opens

    def _quoted_command(self, text: str) -> None:
        """Judge a text in quotes as a command, if it starts like one."""
        if text.strip() and _program(text.split()[0]) in _STARTS_COMMAND:
            try:
                self.inside(text)
            except _Unreadable:  # a sentence: no shell would run it either
                pass

    def _reads(self, tool: str, args: list[str], piped: list[str] | None) -> None:
        """Any other command: it may show every file its words name."""
        if tool in _CMDLETS:
            args = _cmdlet_files(tool, args, piped)
        rest = iter(args)
        for word in rest:
            if re.match(r"--(?:exclude|ignore)", word):
                if "=" not in word:
                    next(rest, None)
            elif tool == "zip" and word == "-x":
                break
            elif not (tool in _COPIES and _ACTIVE.search(word)) and self._names_file(word):
                raise _Opens
        if tool in _ELSEWHERE:
            return
        for at, word in enumerate(args):
            runs, options = _program(word), args[at + 1 :]
            code = runs in _SHELLS or _INTERPRETER.fullmatch(runs)
            if (code and {"-c", "-e", "-lc"} & set(options)) or (
                runs in _GREPS and _walks(_options(options, *_GREP_VALUES)[0])
            ):
                self._command(_Command(args[at:]), None)  # whatever started it
                return
            if re.search(r"\s", word):
                self._quoted_command(_plain(word))

    def _lists(self, tool: str, args: list[str]) -> list[str]:
        """The names a harmless command prints."""
        if tool in {"echo", "printf"}:
            return [part for word in args for part in re.split(r"[ \t]+", word)]
        if tool == "join-path":
            return ["/".join(word for word in args if word[:1] != "-")]
        if tool == "pwd":
            return [(self.folder or _UNKNOWN).translate(_HIDE)]
        named = [word for word in args if word[:1] != "-"]
        if tool in {"realpath", "readlink", "dirname"}:
            places = [place for word in named if (place := self.place(word))]
            return [os.path.dirname(one) if tool == "dirname" else one for one in places]
        if tool not in _ITEMS | {"ls", "dir"}:
            return []
        return [file.translate(_HIDE) for file in self._items(tool, args)]

    def _items(self, tool: str, args: list[str]) -> list[str]:
        """The secret files an ``ls`` or a command like ``Get-ChildItem`` lists."""
        flags = {word.lower() for word in args}
        named, given = _item_options(args)
        power = tool in _ITEMS or bool({"-recurse", "/s"} & flags)
        if power and len(named) == 2:
            given.setdefault("-filter", named.pop())
        most = _item_depth(flags, given.get("-depth", ""))
        wanted = [given[option].split(",") for option in ("-filter", "-include") if option in given]
        unwanted = given.get("-exclude", "").split(",")
        found = []
        for place in [one for words in named or ["."] for one in words.split(",") if one]:
            folder, name = _item_place(place, anywhere=power and most > 1)
            for file, rest in self.below(folder):
                own = os.path.basename(file)
                fits = all(_named_by(own, names) for names in [[name], *wanted])
                if len(rest) <= most and fits and not _named_by(own, unwanted):
                    found.append(file)
        return found

    def _find(self, args: list[str]) -> list[str]:
        while args[:1] in (["-H"], ["-L"], ["-P"]):
            args = args[1:]
        at = next((i for i, w in enumerate(args) if re.match(r"[-(!]", _plain(w))), len(args))
        tests = [_plain(word) for word in args[at:]]
        files = [
            file.translate(_HIDE)
            for root in args[:at] or ["."]
            for file, rest in self.below(root)
            if _find_takes(tests, "/".join([_plain(root).rstrip("/"), *rest]), len(rest))
        ]
        for start, word in enumerate(args, 1):
            if word in {"-exec", "-execdir", "-ok"}:
                end = next((i for i in range(start, len(args)) if args[i] in {";", "+"}), None)
                run = [[*files, "/dev/null"] if _plain(w) == "{}" else [w] for w in args[start:end]]
                self._command(_Command([one for ones in run for one in ones]), None)
        return files

    def _git(self, args: list[str]) -> list[str]:
        while args and args[0].startswith("-"):
            if args[0] == "-C" and len(args) > 1:
                self.folder = self.place(args[1])
            args = args[2 if args[0] in {"-C", "-c"} else 1 :]
        verb, rest = args[:1], args[1:]
        if verb == ["grep"] and {"--no-index", "--untracked"} & set(rest):
            return self._search("git", rest, None)  # it leaves the tracked files
        if verb == ["diff"] and "--no-index" in rest:
            self._reads("git", rest, None)
        if verb == ["rev-parse"] and "--show-toplevel" in rest and self.folder:
            folders = [Path(self.folder), *Path(self.folder).parents]
            return [str(f).translate(_HIDE) for f in folders if (f / ".git").exists()][:1]
        return []

    def _search(self, tool: str, args: list[str], piped: list[str] | None) -> list[str]:
        if tool == "findstr":
            return self._findstr(args)
        rg = tool in _WALKERS
        options, named = _options(args, *(_RG_VALUES if rg else _GREP_VALUES))
        flags = {name for name, _ in options}
        if not flags & {"-e", "-f", "--regexp", "--file", "--files", "--type-list"}:
            named = named[1:]  # the text searched for is no path
        walks = rg or tool == "git" or _walks(options)
        if not named:
            # Without a folder it reads the pipe, unless that holds its patterns.
            if not walks or (rg and piped is not None and not flags & {"-f", "--file"}):
                return []
            named = ["."]
        found = [
            file
            for word in named
            for file, rest in self.below(word)
            if (walks or not rest) and self._gets_to(tool, options, word, file, rest)
        ]
        if found and not flags & _NAMES_ONLY:
            raise _Opens
        return [file.translate(_HIDE) for file in found]

    def _gets_to(self, tool: str, options: _Options, word: str, file: str, rest: list[str]) -> bool:
        """Whether the filters of a search let it get to a secret file below ``word``."""
        flags = [name for name, _ in options]
        if tool not in _WALKERS and tool != "git":
            return _grep_takes(options, _as_written(word, file, rest), rest)
        deep = [value for name, value in options if name in {"-d", "--max-depth", "--maxdepth"}]
        if not rest or any(value.isdigit() and int(value) < len(rest) for value in deep):
            return not rest
        lifted = flags.count("-u") + flags.count("--unrestricted")
        everything = {"--no-ignore", "--no-ignore-vcs", "--no-index", "--no-exclude-standard"}
        keeps_out = tool in {"rg", "ag", "git"} and not lifted and not everything & set(flags)
        return _rg_takes(
            _walker_globs(options),
            [_type_filter(v) for n, v in options if n in {"-t", "--type"}],
            self.from_here(file, word),
            len(rest),
            hidden=tool not in {"rg", "ag"} or lifted > 1 or bool({"--hidden", "-."} & set(flags)),
            ignored=_git_leaves_out(file, len(rest)) if keeps_out else -1,
        )

    def _findstr(self, args: list[str]) -> list[str]:
        flags = [word.lower() for word in args if re.fullmatch(r"/[A-Za-z]+(?::.*)?", word)]
        named = [word for word in args if word.lower() not in flags]
        deep = any(re.fullmatch(r"/[a-z]*s[a-z]*", flag) for flag in flags)
        for word in named if any(flag[:3] in {"/c:", "/g:"} for flag in flags) else named[1:]:
            folder, sign, name = _plain(word).replace("\\", "/").rpartition("/")
            for _, rest in self.below(folder or sign or "."):
                if rest and (deep or len(rest) == 1) and _fits([name], rest[-1:], dots=True):
                    raise _Opens
        return []


def _program(word: str) -> str:
    return re.split(r"[/\\]", _plain(word))[-1].lower().removesuffix(".exe")


def _each_with(ways: list[str], more: list[str]) -> list[str]:
    """Every way a word starts, with every way it goes on."""
    return [way + one for way in ways for one in more][:_MANY]


def _named_by_half(word: str, found: list[tuple[str, list[str]]]) -> list[tuple[str, list[str]]]:
    """The files among ``found`` that half a path names, by its folder or by its name."""
    folder, _, name = word.rpartition("/")
    half = folder if _UNKNOWN in name else name
    return [hit for hit in found if not hit[1] and not _ACTIVE.search(half)]


def _shown_behind(tool: str, opened: list[str]) -> list[str]:
    """The files behind a ``<`` that a command may show."""
    return [] if tool in _SHOWS_NOTHING else opened


def _is_text(first: str, written: list[str]) -> bool:
    """``@'…'@`` in PowerShell, as the command was written: a text of several lines."""
    return first in written[:1] and bool(re.match(r"@[ \t\r]*\n", first))


def _with_piped(words: list[str], slot: str, names: list[str]) -> list[str]:
    """The command of an ``xargs`` with ``names`` in it: in place of ``slot``, or at its end."""
    words = words if slot else [*words, *names]
    return [
        word.replace(slot.translate(_HIDE), one).replace(slot, one)
        for word in words
        for one in (names if slot and slot in _plain(word) else [slot])
    ]


def _cmdlet_files(tool: str, args: list[str], piped: list[str] | None) -> list[str]:
    """What a reader of PowerShell opens: its words but the text it looks for, and the pipe's."""
    args = [_plain(word) for word in args]
    if tool in {"select-string", "sls"} and "-pattern" not in map(str.lower, args):
        first = next((i for i, w in enumerate(args) if w[:1] != "-"), len(args))
        del args[first : first + 1]
    return args + (piped or [])


def _as_written(word: str, file: str, rest: list[str]) -> str:
    """The place a grep was given, as its filters see it: ``--exclude-dir=data`` does not fit a
    folder written ``data/`` or ``.``."""
    if re.search(r"(?:^|/)\.{0,2}$", word):
        return ""
    written = len([part for part in word.split("/") if part not in {"", "."}])
    return "/".join(["", *file.split("/")[: -len(rest) or None][-written:]])


def _walker_globs(options: _Options) -> list[str]:
    """What a search is told to take in or to leave out; the last glob that fits decides."""
    wanted = [v for n, v in options if n in {"-g", "--glob"}]  # ripgrep reads these first
    wanted += [v for n, v in options if n == "--iglob"]
    wanted += [f"!{v}" for n, v in options if n in {"--ignore", "--ignore-dir"}]
    return [one for glob in wanted for one in _spelled_out(glob) if one]


def _walks(options: _Options) -> bool:
    """Whether a grep goes through folders."""
    return any(
        name in {"-r", "-R", "--dereference-recursive"}
        or name.startswith("--rec")
        or (name in {"-d", "--directories"} and value == "recurse")
        for name, value in options
    )


#: The options of PowerShell's ``Get-ChildItem`` with a value that names no folder.
_ITEM_VALUES: Final = _set("-filter -include -exclude -depth -attributes -erroraction -ea")


def _item_options(args: list[str]) -> tuple[list[str], dict[str, str]]:
    """What a ``Get-ChildItem`` is told to list, and the values of its options.

    ``a, b`` is one list in PowerShell, and an option may be shortened.
    """
    words: list[str] = []
    for word in map(_plain, args):
        if words and (words[-1][-1:] == "," or word[:1] == ","):
            words[-1] += word
        else:
            words.append(word)
    named: list[str] = []
    given: dict[str, str] = {}
    rest = iter(words)
    for word in rest:
        option, joined, value = word.lower().partition(":")
        full = [one for one in _ITEM_VALUES if one == option or one.startswith(option)]
        if full and (full == [option] or len(option) > 3):
            given[full[0]] = value if joined else next(rest, "")
        elif word[:1] != "-":
            named.append(word)
    return named, given


def _item_depth(flags: set[str], depth: str) -> int:
    """How many folders down a ``Get-ChildItem`` goes."""
    if depth.isdecimal():
        return int(depth) + 1
    return 99 if {"-r", "-recurse", "/s"} & flags else 1


def _item_place(place: str, *, anywhere: bool) -> tuple[str, str]:
    """The folder a ``Get-ChildItem`` lists, and the name it looks for there."""
    folder, sign, name = place.replace("\\", "/").rpartition("/")
    if anywhere and _GLOB.search(name):  # ``*.json -Recurse`` looks for it in every folder
        return folder or sign or ".", name
    return place, "*"


def _named_by(name: str, patterns: list[str]) -> bool:
    return any(fnmatchcase(name.lower(), one.lower()) for one in patterns)


def _find_takes(tests: list[str], path: str, below: int) -> bool:
    """Whether ``find`` certainly gets to a file, by the tests that are plain to read."""
    if {"-o", "-or", "(", "-prune"} & set(tests):
        return False
    fits = True
    for sign, test, value in zip(["", *tests], tests, [*tests[1:], ""], strict=False):
        if test in {"-name", "-iname", "-path", "-ipath", "-wholename"}:
            one = path.rpartition("/")[2] if test.endswith("-name") or test == "-iname" else path
            fits &= fnmatchcase(one.lower(), value.lower()) != (sign in {"!", "-not"})
        elif test == "-maxdepth":
            fits &= not value.isdigit() or below <= int(value)
        elif test == "-type":
            fits &= value != "d"
    return fits


def _without_texts(command: str) -> str:
    """``command`` without PowerShell's ``@'…'@``, which may hold any quotes.

    They stay when something in the line could run them; so does one that runs a ``$(…)``.
    """
    kept, at, start = "", 0, None
    for sign in _TEXT_ENDS.finditer(command):
        if start is None:
            start = sign if sign[1] else None
        elif sign[2] == start[1]:
            if sign[2] == "'" or "$(" not in command[start.end() : sign.start()]:
                kept, at = f"{kept}{command[at : start.start()]}''", sign.end()
            start = None
    kept += command[at:]
    tools = {_program(word) for word in re.split(r"[\s'\"`()\[\]<>=,;|&{}]+", kept)}
    if tools & (_SHELLS | {"iex", "invoke-expression", "scriptblock"}):
        return command
    return command if any(map(_INTERPRETER.fullmatch, tools)) else kept


def _command_opens_secret(command: str, cwd: str | None) -> bool:
    """``command`` shows a secret file: by some path, or in a search of a folder above it."""
    command = command.replace(_UNKNOWN, "")
    line = _Shell(_real(cwd) if cwd else None, _protected_files())
    try:
        line.run(command)
    except _Opens:  # the answer looked for, no failure
        return True
    except (_Unreadable, RecursionError, LookupError, ValueError):
        # PowerShell's texts may hold any quotes: the line is read again without them.
        if (rest := _without_texts(command)) != command:
            return _command_opens_secret(rest, cwd)
        # Not a line this file can follow: refused for a protected file or folder it names, or
        # the one it starts in.
        words = re.split(r"[\s'\"`()<>=,;|&{}]+", command)
        # A lone ``*`` multiplies in the shells this file does not read.
        places = [".", *(word for word in words if re.search(r"\w|^[./~]+$", word))]
        return any(len(rest) < 2 for word in places for _, rest in line.below(word))
    return False


def touches_vault(command: str, cwd: str | None = None) -> bool:
    """``command``, run in ``cwd``, would read where the vault keeps its values."""
    text = str(command or "")
    return any(pattern.search(text) for pattern in _COMMAND_PATTERNS) or _command_opens_secret(
        text, cwd
    )


def refusal(command: str, cwd: str | None = None) -> str | None:
    """The reason to refuse ``command``, or ``None`` when it may run."""
    return REFUSAL if touches_vault(command, cwd) else None


def _blocked_call(call: dict[str, Any]) -> bool:
    tool = str(call.get("tool_name") or "")
    args = call.get("tool_input")
    if not isinstance(args, dict):
        return False
    cwd = str(call.get("cwd") or "") or None
    if tool in {"Bash", "BashOutput", "PowerShell"} or "command" in args:
        if touches_vault(str(args.get("command") or ""), cwd):
            return True
    here = _Shell(_real(cwd) if cwd else None, _protected_files())
    for key in _PATH_KEYS:
        value = args.get(key)
        if isinstance(value, str) and (
            _FILE_STORE.search(value.strip())
            or (key != "pattern" and _is_secret_file(_plain(here.place(_literal(value)) or "")))
        ):
            return True
    return tool == "Grep" and _grep_reads_secret(args, here)


def _literal(path: str) -> str:
    """A path a tool was given as it is; only ``~`` in front keeps its meaning."""
    return path[:1] + path[1:].translate(_HIDE) if path[:1] == "~" else path.translate(_HIDE)


def _grep_reads_secret(args: dict[str, Any], here: _Shell) -> bool:
    """Whether a call of Claude Code's Grep, a ripgrep, takes in a secret file."""
    globs = [
        one
        for part in str(args.get("glob") or "").split()
        for word in _spelled_out(part)
        for one in word.split(",")
        if one
    ]
    kinds = [_type_filter(str(args["type"]))] if args.get("type") else []
    place = str(args.get("path") or ".")
    named = [here.place(f"{_literal(place)}/{one}") or "" for one in globs if one[0] != "!"]
    if any(map(_is_secret_file, named)):
        return True
    return any(
        _rg_takes(globs, kinds, here.from_here(file, shown), len(rest), hidden=True,
                  ignored=_git_leaves_out(file, len(rest)))
        for file, rest in here.below(_literal(place))
        for shown in (place, "")  # the tool may hand on the whole path
    )  # fmt: skip


def hook_command(python: str | None = None) -> str:
    """The shell command that runs this guard as a hook."""
    interpreter = python or sys.executable or "python3"
    # Double quotes read the same in sh, bash and cmd (Claude Code on Windows);
    # neither path can hold a double quote.
    if getattr(sys, "frozen", False) and python is None:
        # The executable is the app, not a Python: no script path to hand it.
        return f'"{interpreter}" {FROZEN_FLAG}'
    return f'"{interpreter}" "{Path(__file__).resolve()}"'


def hook_settings(python: str | None = None) -> dict[str, Any]:
    """Claude Code ``--settings`` that run this guard before every shell or file call."""
    return {
        # Outranks a ``disableAllHooks`` in the person's or the workspace's own
        # settings file, which the seat could write itself.
        "disableAllHooks": False,
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Bash|PowerShell|Monitor|Read|Grep|Glob|NotebookRead",
                    "hooks": [{"type": "command", "command": hook_command(python), "timeout": 10}],
                }
            ]
        },
    }


def main() -> int:
    """Judge the hook payload on stdin: exit 2 blocks the call, 0 lets it run."""
    try:
        stdin = sys.stdin if sys.stdin is not None else open(0, encoding="utf-8", closefd=False)
        call = json.loads(stdin.read() or "{}")
    except (ValueError, OSError):
        return 0  # Not a hook payload: nothing to judge.
    if isinstance(call, dict) and _blocked_call(call):
        sys.stderr.write(REFUSAL + "\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
