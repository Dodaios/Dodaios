"""What a command line does: the app commands in a shell line, and the words that name them.

``approvals.must_ask`` reads ask-first rules against this. It goes by the text alone: a
command in a script file, a variable or an alias, or put together from pieces, is not seen.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Final

from dodaios.safety.command_impact import READ, classify_command

__all__ = ["action_words", "command_words", "runs"]

_WORD: Final[re.Pattern[str]] = re.compile(r"[A-Z]?[a-z0-9]+|[A-Z0-9]+")
_API_METHOD: Final[re.Pattern[str]] = re.compile(r"\s(?:-X|--method)[\s=]*(\w+)")
_API_FIELD: Final[re.Pattern[str]] = re.compile(r"-[fF]=?|--(?:raw-)?field=?|--input")
#: ``vercel`` deploys unless its first word is one of its other commands.
_VERCEL_OTHER: Final[frozenset[str]] = frozenset(
    "alias bisect blob build cache cert certs crons curl dev dns domains env flags git guidance"
    " help httpstat init inspect install integration integration-resource link list login logout"
    " logs ls mcp mf microfrontends oauth-apps open project projects pull remove rm rollback"
    " rolling-release rr sandbox switch target targets teams telemetry upgrade usage webhooks"
    " whoami".split()
)
_VERCEL_VALUE: Final[frozenset[str]] = frozenset(
    "-A -Q -S -T -b -e -m -n -t --archive --build-env --cwd --env --global-config --local-config"
    " --meta --name --regions --scope --target --team --token".split()
)

_HELP: Final[frozenset[str]] = frozenset({"--help", "--version", "-h", "-v"})
#: What a ``gh`` command does, whatever its options name (``--label close``). The verb has to
#: stand right there: ``gh`` also takes options before it, and then every word counts.
_GH_VERB: Final[re.Pattern[str]] = re.compile(
    r"gh(?: (?:-R|--repo)[ =]\S+)* (?!api )([a-z][a-z-]*)"
    r"(?: (?:-R|--repo)[ =]\S+)* ([a-z][a-z-]*)(?= |$)"
)
#: Second names of a program: the package installs both.
_SAME_PROGRAM: Final[dict[str, str]] = {"vc": "vercel"}

#: One word of a shell line, quotes included, or the operators between two commands.
_SHELL_PART: Final[re.Pattern[str]] = re.compile(
    r"""(?:[^\s;&|()`"'\\]+|(?<=[<>])&|\\.|"(?:[^"\\]|\\.)*"|'[^']*')+|[;&|()`\n]""", re.S
)
_OPERATORS: Final[str] = ";&|()`\n"
#: ``f'gh ...'`` and ``("gh", ["pr", "merge"])``: how program code writes a command line.
_CODE: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"(?<![^(\[,=\s])[bfru]{1,2}(?=\\?[\"'])", re.I), ""),
    (re.compile(r",(?:\s*(?=\\?[\"'\[])|[ \t]*)\[?"), " "),
    (re.compile(r"\{\s*args\s*:\s*\["), " "), (re.compile(r"\[\s*"), "\n"),
    (re.compile(r"\]"), " "),
)
_HEREDOC: Final[re.Pattern[str]] = re.compile(
    r"(<<-?[ \t]*[\"']?(\w+)[^\n]*)(?:\n|\Z)(.*?)(?:\n[ \t]*\2(?=\s|$)|\Z)", re.S
)
#: Words that only lead to the next command: after them stands a program, not an argument.
_LEADS: Final[frozenset[str]] = frozenset(
    "! { sudo doas env time timeout nice nohup exec command xargs eval if then elif else while"
    " until do npx bunx npm pnpm yarn bun dlx x corepack system start-process --".split()
)
#: What only writes or sends the text of a here-document.
_WRITES: Final[frozenset[str]] = frozenset({"cat", "tee", "git", "gh"})
_REMOTE: Final[frozenset[str]] = frozenset("ssh docker podman kubectl compose".split())
_SHELLS: Final[frozenset[str]] = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
#: Besides the commands that only read, those that take every word as text or a name and
#: run none of it.
_NAMES_ONLY: Final[frozenset[str]] = frozenset(
    "egrep fgrep rg ag jq sed awk tee cd mkdir rm mv cp ln touch chmod git man test [ [[ code"
    " pip pip3 brew apt apt-get add i install remove uninstall pytest".split()
)
_PYTEST: Final[re.Pattern[str]] = re.compile(r"(?:python[\d.]*|uv|poetry) (?:-m|run) pytest\b")
#: A file of this kind is data, unless one of the programs below gets it.
_DATA_FILES: Final[tuple[str, ...]] = (".md", ".json", ".yml", ".yaml")
_RUN_ANY_FILE: Final[frozenset[str]] = _SHELLS | _REMOTE | {".", "source", "xargs"}


def action_words(action: str) -> list[str]:
    """``send_message``, ``sendMessage`` and ``messages.send`` all contain ``send``."""
    return [word.lower() for word in _WORD.findall(action)]


def _plain(word: str) -> str:
    """A shell word without its quotes and escapes."""
    return re.sub(r"""\\(.)|["']""", lambda m: m[1] or "", word, flags=re.S)


def _program(word: str) -> str:
    """The program a word names: ``/usr/bin/gh``, ``gh.exe`` and ``vercel@latest`` alike."""
    word = re.sub(r"[\"']", "", word).lower()
    name = "" if "://" in word else re.split(r"[/\\#]", word.removeprefix("npm:"))[-1]
    name = re.sub(r"(?<=.)(?:@.*|\.(?:exe|cmd|bat|ps1))$", "", name)
    return name if word == f"./{name}" else _SAME_PROGRAM.get(name, name)


def _leads(word: str) -> bool:
    """Whether a program can still follow: a wrapper, an option, a number, an assignment."""
    return not word or word in _LEADS or word[0] in "-0123456789" or "=" in word


def _from_code(text: str) -> str:
    """Program code with its lists of words written as command lines."""
    for written, as_shell in _CODE:
        text = written.sub(as_shell, text)
    return text


def _split(line: str) -> tuple[list[list[str]], list[str]]:
    """The commands of a shell line as raw words, and what its here-documents may run."""
    line = line.replace("\\\n", "")
    documents = _HEREDOC.findall(line)
    line = _HEREDOC.sub(r"\1", line)
    commands: list[list[str]] = [[]]
    for part in _SHELL_PART.findall(line):
        if part in _OPERATORS:
            commands.append([])
        else:
            commands[-1].append(part)
    if documents and _only_writes(commands, line):
        # Between quoted marks not even a substitution runs.
        plain = [text for start, _, text in documents if not re.match(r"<<-?[ \t]*[\"']", start)]
        return commands, list(_texts(plain, inert=True))
    return commands, [text for _, _, text in documents]


def _only_writes(commands: list[list[str]], line: str) -> bool:
    """Whether the here-documents of ``line`` end in a file or a message, and nothing in it
    runs them: no other program takes up the pipe, the variable or the file."""
    if "`" in line:
        return False
    taken_up = re.search(r"(?<!\|)\|(?!\|)", line) is not None
    files: set[str] = set()
    others: list[list[str]] = []
    for command in filter(None, commands):
        words = [_program(word) for word in command]
        head = _head(words)
        document = any("<<" in word for word in words)
        if head in _WRITES:
            files.update(w.lstrip(">&") for w in words[1:] if document and w[:1] not in "-<")
        elif re.fullmatch(r"\w+=\$", command[-1]):  # ``text=$(cat <<EOF``
            taken_up = True
        elif document or command[-1].endswith(("$", "<")):  # ``$(cat <<EOF``, ``sh <(cat <<EOF``
            return False
        elif not _only_names(head, words):
            others.append(words)
    return not others or not (taken_up or any(_runs_one_of(files, words) for words in others))


def _runs_one_of(files: set[str], words: list[str]) -> bool:
    """Whether a command may run a file it names; ``prettier --write x.md`` does not."""
    named = files.intersection(words)
    data = all(name.endswith(_DATA_FILES) for name in named) and _head(words) not in named
    return bool(named) and not (data and _RUN_ANY_FILE.isdisjoint(words))


def _reads_a_script(command: list[str]) -> bool:
    """A shell that is given no script reads one, from a pipe or a here-document."""
    rest = [w for w in map(_program, command) if not _leads(w) and w[0] != "<"]
    return len(rest) == 1 and rest[0] in _SHELLS


def _head(words: list[str]) -> str:
    """The program a command runs, past what only leads to it (``sudo -u git gh``)."""
    pairs = zip(["", *words], words, strict=False)
    return next((w for before, w in pairs if not _leads(w) and before != "-u"), "")


def _only_names(head: str, words: list[str]) -> bool:
    """Whether the command takes its words as text or names and runs none of them."""
    if head in _NAMES_ONLY or words[:2] == ["command", "-v"] or _PYTEST.match(" ".join(words)):
        return True
    impact = classify_command(head)  # names no command for a wrapper such as ``watch``
    return impact.level == READ and impact.commands == (head,) and head != "find"


def _texts(command: list[str], *, inert: bool) -> Iterator[str]:
    """What stands in a command's words and may be a command line itself.

    ``inert``: the words are text, so only a substitution in them runs, or awk's call.
    """
    for word in command:
        text = _plain(word)
        if inert or not re.search(r"[\s(]", text):
            marks = ("system(",) if word.startswith("'") else ("$(", "`", "system(")
            starts = [text.find(mark) for mark in marks if mark in text]
            text = text[min(starts):] if starts else ""
        else:
            text = _plain(_from_code(word))
        if text:
            yield re.sub(r"^[\w-]+=", "", text)


def _starts(command: list[str], words: list[str], name: str, *, quoted: bool) -> bool:
    """Whether ``command`` runs the program ``name`` that is one of its words."""
    at = words.index(name)
    before = words[:at]
    # ``doppler run -- npx vercel``: the command starts after it. ``npm run build -- vercel``
    # only hands its script a word.
    script = re.search(r"(?:^| )(?:npm|pnpm|yarn|bun) run ", " ".join(before))
    if "--" in before and not script:
        before = before[len(before) - before[::-1].index("--") :]
    if quoted:  # an item of a list in some notes is prose as well
        return all(map(_leads, before)) and command[0][0] not in "-0123456789"
    # As an argument of something else the bare name says nothing (``build vercel``), unless it
    # stands where ``ssh`` or ``docker exec`` has the program: after one host or container.
    others = [w for w in before if not _leads(w) and w not in _REMOTE]
    return (
        name != "vercel" or all(map(_leads, before))
        or (len(others) == 1 and not {"ssh", "exec"}.isdisjoint(before))
        or words[at + 1 : at + 2] == ["deploy"]
        or any(word.startswith("--prod") for word in command)
    )


def runs(line: str, name: str, *, quoted: bool = False) -> Iterator[str]:
    """The command lines of program ``name`` in a shell line.

    What stands before the name is no list of allowed forms: a wrapper nobody has thought of
    (``doppler run``, ``ssh host``) still runs it. Only commands that treat every word as text
    or a name are left out. In ``quoted`` text a mention is prose, so there the name has to
    stand where a command starts.
    """
    from dodaios.clis.capability_provider import PLUGIN_CLI_OVERLAP

    names = {name, *(short for short, full in _SAME_PROGRAM.items() if full == name)}
    plain = re.sub(r"[\"'\\\n]", "", line).lower()
    if not any(word in plain for word in names):
        return
    commands, texts = _split(line)
    piped = any(map(_reads_a_script, commands))
    here, code = len(texts), False
    for command in commands:
        words = [_program(word) for word in command]
        head = _head(words)
        inert = not piped and _only_names(head, words)
        code = code or not inert
        texts += _texts(command, inert=inert or head in PLUGIN_CLI_OVERLAP.values())
        if not inert and name in words and _starts(command, words, name, quoted=quoted):
            yield " ".join([name, *command[words.index(name) + 1 :]])
    for i, text in enumerate(texts):
        yield from runs(_from_code(text) if code and i < here else text, name, quoted=True)


def _vercel_deploys(tokens: list[str]) -> bool:
    named = [
        t for before, t in zip(tokens, tokens[1:], strict=False)
        if not t.startswith("-") and before not in _VERCEL_VALUE
    ]
    return not _VERCEL_OTHER.intersection(named[:1]) and not _HELP.intersection(tokens)


def _request_words(tokens: list[str], words: set[str]) -> set[str]:
    """What a raw request (``gh api``) does: its query, path, method or fields say it."""
    line = " ".join(tokens)
    if "graphql" in words:
        if "--input" in line or "query=@" in line:
            return {"*"}
        return set(action_words(line)) if "mutation" in line else set()
    method = _API_METHOD.search(line)
    fields = {_API_FIELD.sub("", t, count=1) for t in tokens if _API_FIELD.match(t)}
    verb = method[1].lower() if method else "post" if fields else "get"
    found = {verb, *(part for word in words for part in re.split("[/?]", word))}
    if "merges" in found:  # ``repos/o/r/merges`` merges two branches
        found.add("merge")
    if "--input" in line and verb != "get":
        found.add("*")
    return found | {"close"} if "state=closed" in words | fields else found


def _shows_help(said: list[str]) -> bool:
    """``gh help pr merge`` and ``gh pr merge --help``, but not ``--body --help``."""
    last = len(said) > 1 and said[-1] in ("--help", "-h") and not said[-2].startswith("-")
    return last or said[1:2] == ["help"]


def command_words(command: str) -> set[str]:
    """The words that say what a command line does, without its options and prose.

    ``*`` stands for a request whose content the line does not show.
    """
    command = re.sub(r"(?<=[\"']),(?=[\"'])", " ", command)  # PowerShell: "pr","merge"
    tokens = [_plain(part) for part in _SHELL_PART.findall(command) if part not in _OPERATORS]
    said = [token for token in tokens if not re.match(r"\d*[<>]", token)]
    if _shows_help(said):
        return {"help"}
    if named := _GH_VERB.match(" ".join(said)):
        return {part for word in named.groups() for part in (word, *word.split("-"))}
    path = [t.lower() for t in tokens if not t.startswith(("-", ".", "/"))]
    path[:1] = map(_program, tokens[:1])
    words = {t.lstrip("+") for t in path}
    # The first two words name the command: ``gmail +reply-all``, ``lambda delete-function``.
    words.update(part for t in path[1:3] for part in t.lstrip("+").split("-"))
    if path[:1] == ["vercel"] and _vercel_deploys(tokens):
        words.add("deploy")
    if "api" in words:  # its path may start with a slash
        words.update(t.lower().strip("/") for t in tokens if t.startswith("/"))
        return words | _request_words(tokens, words)
    return words
