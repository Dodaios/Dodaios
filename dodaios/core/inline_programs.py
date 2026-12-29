"""Program text on a command line: ``sh -c "..."``, ``python -c "..."``, ``ssh host "..."``.

Read by the command tool of a mission worker, which refuses it, and by a workflow's shell
step, which keeps substituted values out of it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

SHELLS = frozenset(
    "ash bash busybox cmd csh dash fish ksh mksh powershell pwsh rbash sh tcsh wsl zsh".split()
)
#: Programs whose only work is to start the one named after them.
STARTERS = frozenset(
    (
        "chrt command doas env flock ionice nice nohup parallel script setsid sshpass start "
        "stdbuf sudo taskset time timeout unbuffer uvx watch xargs"
    ).split()
)

#: The options that carry the text of a program. A letter that takes a value ends a
#: cluster: the ``c`` in ``-Wonce`` is no ``-c``.
INLINE_PROGRAM_FLAGS: dict[str, re.Pattern[str]] = {
    name: re.compile(pattern)
    for names, pattern in (
        ("python pythonw pypy py ipython", r"-[^-WXm]*c"),
        ("node nodejs bun ts-node tsx", r"-[^-rC]*[ep]|--(?:eval|print)"),
        ("perl", r"-[^-CDFIMimx]*[eE]"),
        ("ruby", r"-[^-CEFIKTWilrx]*e"),
        ("php", r"-[rBRE]|--run"),
        ("elixir erl groovy iex lua osascript r rscript scala", r"-e|--eval"),
        ("expect", r"-c"),
        ("julia", r"-[eE]|--(?:eval|print)"),
        ("deno", r"eval$"),
    )
    for name in names.split()
}
_SHELL_FLAG = re.compile(r"-\w*c|--command")
_READS_COMMANDS = SHELLS - {"cmd", "powershell", "pwsh", "wsl"} | frozenset(
    "elvish nu shell xonsh yash".split()
)
#: ``su - user -c`` and ``flock <file> -c``: one word can come before the option.
_AFTER_ONE_WORD = frozenset({"flock", "runuser", "script", "su"})
_POWERSHELL_FILE = re.compile(r"[-/]f(?:i(?:le?)?)?", re.IGNORECASE)
#: Programs that join their arguments into one line for a shell, with their own options
#: that name a script file or a program instead.
_JOINING: dict[str, re.Pattern[str] | None] = {
    "autossh": None,
    "cmd": None,
    "parallel": None,
    "powershell": _POWERSHELL_FILE,
    "pwsh": _POWERSHELL_FILE,
    "sg": None,
    "ssh": None,
    "watch": None,
    "wsl": re.compile(r"-e|--exec"),
}
#: These do so only after a host or a group.
_JOINS_AFTER_ONE_WORD = frozenset({"autossh", "sg", "ssh"})
#: Options whose own value can look like the script to run.
_NAMES_A_FILE = re.compile(r"-r|--(?:rcfile|init-file|require|import|[\w-]*loader)")
_SCRIPT_FILE = re.compile(
    r"\.(?:\w*sh|[cm]?[jt]sx?|pyw?|rb|pl|php|lua|r|jl|exp|exs?|groovy|ps1)$", re.IGNORECASE
)
#: The option letters that take the next word as their value.
_VALUED_LETTERS = {
    "autossh": "BbcDEeFIiJLlMmOopQRSWw",
    "doas": "Cu",
    "env": "Cu",
    "flock": "Ew",
    "ionice": "cnPpu",
    "nice": "n",
    "ssh": "BbcDEeFIiJLlmOopQRSWw",
    "sshpass": "dfPp",
    "stdbuf": "eio",
    "sudo": "CDghpRrTtUu",
    "time": "fo",
    "timeout": "ks",
    "uvx": "p",
    "watch": "n",
    "wsl": "du",
    "xargs": "adEILnPs",
}
_VALUED_LONG = re.compile(
    "--(?:adjustment|cd|chdir|conflict-exit-code|distribution|from|group|interval|kill-after"
    "|max-args|max-procs|python|shell-type|signal|timeout|unset|user|wait|with)"
)
#: PowerShell reads any beginning of an option. These take no value; the others do.
_POWERSHELL_SWITCH = re.compile(r"-(?:no\w+|i|interactive|l|login|mta|sta)", re.IGNORECASE)
_POWERSHELL_CODE = re.compile(r"[-/](?:c\w*|e|ec|en\w*)", re.IGNORECASE)
#: Starters whose first plain word is a file, a duration or a mask, not the program.
_OWN_WORD = frozenset({"chrt", "flock", "script", "taskset", "timeout"})
#: The words before a program, or a line for a shell, that a subcommand or option takes.
_RUNS_THE_NEXT = re.compile(
    r"(?:^| )(?:"
    r"(?:bundle|conda|hatch|mamba|micromamba|pdm|pipenv|pipx|poetry|uv)"
    r" (?:-\S+ (?:[^\s-]\S* )?)*(?:tool )?(?:exec|run)"
    r"|runuser (?:-\S+ )*(?:-u|--user) \S+"
    r"|(?:bun|npm|pnpm|yarn) (?:dlx|exec|x)|bunx|npx"
    r"|find .*-(?:exec|execdir|ok|okdir)"
    r"|git (?:.* )?(?:rebase .*(?:-x|--exec)|submodule (?:.* )?foreach)"
    r"|gcloud .*--command|nix(?:-shell)? .*(?:--command|--run|-c)"
    r")(?: (?:--|-c|-q|-y|--call|--quiet|--recursive|--yes|--no-[\w-]+|-[np] \S+"
    r"|--(?:cwd|extra|from|group|name|package|prefix|project|python|spec|with(?:-\w+)?) \S+))*$",
    re.DOTALL,
)
#: What a shell needs in a value to start something of its own.
_SHELL_SYNTAX = re.compile(r"[;&|<>`$\r\n]")
#: Programs that hand every later word to a shell on another machine ...
_FOR_A_REMOTE_SHELL = re.compile(
    r"(?:^| )(?:(?:adb (?:.* )?shell|gcloud .*ssh .*--|heroku (?:.* )?run)(?: |$)"
    r"|plink (?:.* )?[^\s-]\S*$)"
)
#: ... and programs that run a quoted line through a shell.
_FOR_A_SHELL = re.compile(
    r"(?:^| )(?:chokidar|concurrently|cross-env-shell|entr|hyperfine|nodemon|onchange|pm2? start"
    r"|pueue (?:.* )?add|screen|vagrant ssh|watchexec|xterm"
    r"|tmux (?:.* )?(?:display-popup|if|if-shell|new|neww|new-session|new-window|pipe-pane|popup"
    r"|respawn-pane|respawn-window|run|run-shell|splitw|split-window))(?: |$)"
)
#: What a line for a shell can hold and a sentence for a person or a model does not.
_COMMAND_LINE = re.compile(
    r"(?:\.|:|\[|cd|echo|eval|exec|printf) |.*(?:&&|\|\||\$\()"
    r"|\S+ --?[a-z]|.* --?[a-z][\w-]*[ =]?[\"']?\0",  # an option at the start, or of the value
    re.DOTALL,
)
_CODE_OPTION = re.compile(r"--?(?:shell-)?(?:cmd|command|eval|exec|execute|run)")
_TEXT_OPTION = re.compile(
    r"-[as]?m|-[bpt]|-?-(?:body|description|message|msgbox|notes|print|prompt|subject|text|title)"
)
_SAYS_TEXT = frozenset({"echo", "espeak", "logger", "notify-send", "printf", "say"})
#: Their ``-e`` and ``-c`` take a pattern or a count, and they start nothing.
_TEXT_TOOLS = frozenset({"ack", "ag", "egrep", "fgrep", "grep", "rg"})


def program_name(program: str) -> str:
    """``/usr/bin/python3.12`` and ``Python.exe`` are ``python``."""
    name = re.split(r"[\\/]", program)[-1].casefold()
    return re.sub(r"[-\d.]*(?:\.exe)?$", "", name) or name


def _next_is_code(name: str, words: Sequence[str], *, leading: bool) -> bool | None:
    """Whether the word after ``words`` is program text for ``name``.

    ``None`` while it still reads its own options, where a value can be one too.
    ``leading``: the first plain word is no script, as in ``su user -c``.
    """
    python = name.startswith("py")
    flag = INLINE_PROGRAM_FLAGS.get(name, _SHELL_FLAG)
    code = takes_value = names_file = False
    for word in words:
        if flag.match(word):
            code, takes_value = True, False
        elif python and word.startswith("-m"):
            return False
        elif word.startswith(("-", "+")) and word != "--":
            takes_value, names_file = True, bool(_NAMES_A_FILE.fullmatch(word))
        elif takes_value and (names_file or not _SCRIPT_FILE.search(word)):
            takes_value = False
        elif code and name in INLINE_PROGRAM_FLAGS and not python:
            code = word == "--"  # ``perl -e a -e b``
        elif leading:
            leading = False
        elif not (code and word == "--"):
            return False  # the script, or the program text: its arguments follow
    return code or None


def _takes_the_next(name: str, word: str) -> bool:
    """Whether ``word`` is an option of ``name`` whose value is the next word."""
    letters = _VALUED_LETTERS.get(name)
    if letters and re.fullmatch(rf"-[^-{letters}]*[{letters}]", word):
        return True
    return bool(_VALUED_LONG.fullmatch(word))


def _names_its_file(name: str, words: Sequence[str]) -> bool:
    """Whether an option of ``name`` itself names what to run, so that no shell reads it.

    ``wsl -e grep``, but not the ``-e`` in ``wsl grep -e``.
    """
    names_a_file, powershell = _JOINING[name], name in {"powershell", "pwsh"}
    if names_a_file is None:
        return False
    takes_value = False
    for word in words:
        if takes_value:
            takes_value = False
        elif names_a_file.fullmatch(word):
            return True
        elif powershell and _POWERSHELL_CODE.fullmatch(word):
            return False
        elif not word.startswith("-"):
            return name == "pwsh"  # it takes the first plain word for a script file
        elif powershell:
            takes_value = not _POWERSHELL_SWITCH.fullmatch(word)
        else:
            takes_value = _takes_the_next(name, word)
    return False


def _joined_by_a_shell(name: str, words: Sequence[str], template: str, value: str) -> bool:
    """Whether ``name`` puts the word after ``words`` into one line for a shell."""
    if name not in _JOINS_AFTER_ONE_WORD:
        own_value = words and _takes_the_next(name, words[-1])  # ``watch -n {{seconds}}``
        return not own_value and not _names_its_file(name, words)
    option = ""
    for word in words:
        if option:
            option = ""
        elif not word.startswith("-"):
            return True
        elif _takes_the_next(name, word):
            option = word
    if option.endswith("o"):  # ``-o ProxyCommand=...`` is a line for a shell
        return not re.match(r"(?!\w*command)\w+[ =]", template, re.IGNORECASE)
    return not option and value.startswith("-")  # ``ssh {{host}} uptime`` names the host


def _names_the_program(argv: Sequence[str], index: int) -> bool:
    """Whether the word at ``index`` is the program itself: ``timeout 60 {{cmd}}``."""
    starter, takes_value, own_words = "", False, 0
    for word in argv[:index]:
        name = program_name(word)
        if takes_value:
            takes_value = False
        elif word.startswith("-"):
            takes_value = _takes_the_next(starter, word)
        elif own_words:
            own_words -= 1
        elif name in STARTERS:
            starter, own_words = name, int(name in _OWN_WORD)
        elif not re.match(r"\w+=", word):
            return False
    # An option or a variable of the starter is none; ``env -S`` splits its value into one.
    plain_option = re.match(r"(?!-\w*S|--split-string)(?:-|\w+=)", argv[index])
    return not (takes_value or own_words or plain_option)


def _begins_with(programs: re.Pattern[str], words: Sequence[str]) -> bool:
    """Whether the words start one of ``programs``, also behind ``sudo`` or ``timeout 60``."""
    first = program_name(words[0])
    line = " ".join([first, *words[1:]])
    return bool(programs.search(line) if first in STARTERS else programs.match(line))


def _is_a_command_line(words: Sequence[str], template: str, value: str) -> bool:
    """Whether a word is a line for a shell, and the value can end it: ``tmux new "echo {{x}}"``.

    A script of the person takes what it is given. For a program no list here knows, only
    what cannot be a sentence counts: ``assistant "find the errors in {{x}}"`` is one.
    """
    if len(_SHELL_SYNTAX.findall(value)) == len(_SHELL_SYNTAX.findall(template)):
        return False  # the value brings nothing
    if _begins_with(_FOR_A_REMOTE_SHELL, words):
        return True
    if len(template.split()) < 2 or any(_SCRIPT_FILE.search(word) for word in words):
        return False
    if _begins_with(_FOR_A_SHELL, words) or _CODE_OPTION.fullmatch(words[-1]):
        return True
    if program_name(words[0]) in _SAYS_TEXT or _TEXT_OPTION.fullmatch(words[-1]):
        return False
    line = re.sub(r"^[ ({!]*(?:\w+=\S* )*", "", template)
    first, *rest = line.split()
    # ``/srv/deploy {{x}}``, but not the one path ``/srv/My Files/{{x}}``, and not ``/review``
    is_script = re.match(r"~?/[^/]+/|\.\.?/", first) and "/" not in "".join(rest)
    known = program_name(first) in SHELLS or program_name(first) in INLINE_PROGRAM_FLAGS
    return bool(
        is_script
        or (known and rest and _SCRIPT_FILE.search(rest[0]))  # ``python job.py {{x}}``
        or (not first[:1].isupper() and _COMMAND_LINE.match(line))
    )


def _read_as_code(names: Sequence[str], words: Sequence[str], template: str, value: str) -> bool:
    """Whether one of the known shells and interpreters among ``words`` reads the next one."""
    started = names[0] in STARTERS
    for at, name in enumerate(names):
        after, before = words[at + 1 :], ["", *words][at]
        first = at == 0 or started
        if first and name in _JOINING:
            if _joined_by_a_shell(name, after, template, value):
                return True
            continue
        after_one_word = first and name in _AFTER_ONE_WORD
        known = name in INLINE_PROGRAM_FLAGS or name in _READS_COMMANDS or after_one_word
        if not known or before in {"--name", "--hostname"}:
            continue
        # ``docker run --entrypoint sh <image> -c``
        code = _next_is_code(name, after, leading=after_one_word or before == "--entrypoint")
        if code or (code is None and value.startswith("-")):
            return True
    return False


def reads_as_code(argv: Sequence[str], index: int, value: str) -> bool:
    """Whether the word at ``index``, now ``value``, names a program or is program text.

    ``argv[0]`` is the program and is not asked about.
    Any word before it can be the program that reads it, whatever starts that one:
    ``env``, ``timeout 60``, ``docker exec box``.
    """
    words: list[str] = []
    option = None
    for word in argv[: index + 1]:  # ``--eval=...`` is ``--eval ...``
        option = re.match(r"(--[\w-]+)=", word)
        words += [option[1], word[option.end() :]] if option else [word]
    template = words.pop()
    if option:
        value = value[option.end() :]
    names = [program_name(word) for word in words]
    if names[0] in _TEXT_TOOLS:
        return False
    if names[0] in STARTERS and _names_the_program(argv, index):
        return True
    if _RUNS_THE_NEXT.search(" ".join([names[0], *words[1:]])) and not template.startswith("-"):
        return True
    return _read_as_code(names, words, template, value) or _is_a_command_line(
        words, template, value
    )
