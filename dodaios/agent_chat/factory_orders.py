"""A coding thread's current order, folded from its event log (Factory).

Factory draws the latest turn of a coding thread as a workpiece that moves
through machines. This module is the reducer behind that picture: it folds the
persisted events of one session (``events.py``) into one small digest. Nothing
is invented. A revision exists because an editing tool call came back without
an error, a check because a verification command came back, a question because
a card opened and no event closed it.

:class:`OrderTracker` does no I/O. It is fed events in any batch size and can
be asked for a :meth:`~OrderTracker.snapshot` at any time.

**Order.** One turn is one order. A ``turn_started`` with a new ``turn_id``
starts the next order: its number is one higher, its text is the last
``user_message`` before that event, and everything that belonged to the order
before it is forgotten. A message the person sends while a turn is open
(steering) starts no order. A ``conversation_cleared`` starts the count over.

**Batches.** Events are applied in ``seq`` order, each once: an event whose
``seq`` is not above :attr:`OrderTracker.seq` is skipped. One batch, many
small ones, overlapping ones and repeated ones give the same snapshot. The
feeder must not leave gaps: an older batch that arrives after a newer one was
applied is skipped as a whole (the routes read ``after_seq`` in order, so
there is no gap). An event that was never stored (``seq`` 0) is skipped.

**Sub-agents.** An event with an ``agent_id`` belongs to a sub-agent. Its
edits, checks and file mentions count for the order. Its text, its question
cards and its end never do.

**Which check is shown.** Every finished verification command is counted, and
the latest one is kept. The latest ``test`` check is kept beside it. The
snapshot shows the test check while it is current, which means it ran after
the latest revision (its ``revision`` equals the revision count); otherwise it
shows the latest check of any kind. So a lint run after a green test run does
not hide the tests, and a test run that is older than the newest edit does not
stand for that edit.

**Bounds.** The tracker keeps the latest revision of at most 24 files, a
lineage of the last 6 revisions, at most 40 mentioned files and at most 256
tool calls that still wait for their result. Every string of a kept tool input
is cut at 12,000 characters and every list at 40 items. ``files`` counts the
different files of the order, including those that left the table, up to 2,000.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable, Iterator
from typing import Any, Final

from dodaios.agent_chat.events import CLEARED_KIND, shown_text
from dodaios.agent_chat.media import is_inspection_tool

MAX_ORDER_TEXT: Final[int] = 600
MAX_INPUT_STRING: Final[int] = 12_000
MAX_INPUT_LIST: Final[int] = 40
MAX_PATHS: Final[int] = 24
MAX_LINEAGE: Final[int] = 6
MAX_CHANGED: Final[int] = 12
MAX_MENTIONS: Final[int] = 40
MAX_COMMAND: Final[int] = 240
MAX_SUMMARY: Final[int] = 300
MAX_WAITING: Final[int] = 12

_MAX_INPUT_KEYS: Final[int] = 60
_MAX_INPUT_DEPTH: Final[int] = 8
_MAX_PENDING_CALLS: Final[int] = 256
_MAX_OPEN_CARDS: Final[int] = 16
#: How many different files of one order are told apart when they are counted.
_MAX_COUNTED_FILES: Final[int] = 2_000
#: How much of a command's output is read for its result line.
_OUTPUT_TAIL: Final[int] = 6_000
#: How much of one string is searched for file names.
_MENTION_SCAN: Final[int] = 20_000
_MAX_MENTION_CHARS: Final[int] = 400

#: The file kinds Factory shows as an order's output, by suffix.
ARTIFACT_KINDS: Final[dict[str, str]] = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    ".svg": "image",
    ".glb": "model",
    ".gltf": "model",
    ".stl": "model",
    ".obj": "model",
    ".ply": "model",
    ".html": "page",
    ".htm": "page",
}

# ---------------------------------------------------------------- revisions

# The twin of ``isDiffTool`` in ``src/components/agentchat/toolDiff.ts``. Every
# runner's own names, measured on real thread logs (2026-12-07): ``edit_file``,
# ``write_to_file`` and ``replace_file_content`` (Antigravity, also seen from
# Codex and Gemini), ``search_replace`` (Grok Build).
_MEMORY_TOOL: Final = re.compile(
    r"^(society_wiki_note|society_memory|society_memory_recall|remember)$", re.I
)
_DIFF_TOOL: Final = re.compile(
    r"^(edit|multi_?edit|write|create_?file|write_?file|apply_?patch|"
    r"str_?replace(_?file|_based_edit_tool)?|notebook_?edit|update_?file|patch_?file|"
    r"edit_?file|write_?to_?file|(multi_?)?replace_?file_?content|search_?replace|"
    r"file_?edit|fs_?(edit|write))$",
    re.I,
)
_PATCH_START: Final = re.compile(r"^\s*(\*\*\* |--- |diff --git|@@)", re.M)
_PATCH_ENVELOPE: Final = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.M)
_PATCH_UNIFIED: Final = re.compile(r"^\+\+\+ (?:b/)?(.+)$", re.M)
_PATCH_KEYS: Final[tuple[str, ...]] = ("patch", "input", "diff", "content_patch")
_PATH_KEYS: Final[tuple[str, ...]] = (
    "file_path", "path", "notebook_path", "filename", "file",
    # OpenCode (``filePath``), Antigravity (``TargetFile``, ``Path``).
    "filePath", "TargetFile", "Path", "target_file",
)
#: Where an editing call carries the change itself; without one it names only the file.
_CHANGE_KEYS: Final[tuple[str, ...]] = (
    *_PATCH_KEYS, "edit", "edits", "Edits", "replacement_chunks", "ReplacementChunks",
    "old_string", "new_string", "old_str", "new_str", "old_source", "new_source",
    "old_text", "new_text", "oldString", "newString", "oldText", "newText",
    "Target", "Replacement", "TargetContent", "ReplacementContent",
    "target_content", "replacement_content",
    "content", "Content", "CodeContent", "code_content", "file_text", "text", "source",
)


def is_diff_tool(name: Any) -> bool:
    """Whether a tool of this name changes a file (``isDiffTool`` in ``toolDiff.ts``)."""
    raw = str(name or "").strip()
    return bool(_MEMORY_TOOL.match(raw) or _DIFF_TOOL.match(raw))


def _patch_paths(patch: str) -> list[str]:
    """The files a patch text names, in order."""
    found = _PATCH_ENVELOPE.findall(patch) or _PATCH_UNIFIED.findall(patch)
    return list(dict.fromkeys(name.strip() for name in found if name.strip()))


def _output_dict(output: Any) -> dict[str, Any] | None:
    """A tool result that is a JSON object, as a dict; anything else is ``None``."""
    if isinstance(output, dict):
        return output
    if isinstance(output, str) and output.strip().startswith("{"):
        try:
            parsed = json.loads(output)
        except ValueError:  # the result is plain text that starts with a brace
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def diff_path(name: Any, tool_input: Any, output: Any = None) -> str:
    """The file an editing tool call names, read the way ``toolDiff`` reads it.

    A memory write names its file in the result. A patch names its files in
    the patch text; the first one stands for the call. Every other editing
    tool names the file in one input field.
    """
    paths = diff_paths(name, tool_input, output)
    return paths[0] if paths else ""


def diff_paths(name: Any, tool_input: Any, output: Any = None) -> list[str]:
    """Every file an editing tool call names, in order.

    A patch can name several files, and Codex reports one call's files as a
    ``changes`` list (``[{"path": ..., "kind": "update"}]``).
    """
    if _MEMORY_TOOL.match(str(name or "").strip()):
        result = _output_dict(output)
        path = result.get("path") if result else None
        return [path.strip()] if isinstance(path, str) and path.strip() else []
    if isinstance(tool_input, str):
        return _patch_paths(tool_input)
    if not isinstance(tool_input, dict):
        return []
    patch = next((tool_input[k] for k in _PATCH_KEYS if isinstance(tool_input.get(k), str)), "")
    found = _patch_paths(patch) if patch and _PATCH_START.search(patch) else []
    found = found or _change_list_paths(tool_input.get("changes"))
    if found:
        return found
    path = next((tool_input[k] for k in _PATH_KEYS if isinstance(tool_input.get(k), str)), "")
    return [str(path).strip()] if str(path).strip() else []


def _change_list_paths(changes: Any) -> list[str]:
    """The files of a Codex change list (``[{"path": ..., "kind": ...}]``), in order."""
    if not isinstance(changes, list):
        return []
    listed = [entry.get("path") for entry in changes if isinstance(entry, dict)]
    return list(dict.fromkeys(p.strip() for p in listed if isinstance(p, str) and p.strip()))


def carries_change(tool_input: Any) -> bool:
    """Whether an editing call holds the change itself, not only the file's name.

    Antigravity's ``edit_file`` and Codex's ``changes`` name the file and
    nothing else: what changed in it is only on the disk.
    """
    if isinstance(tool_input, str):
        return bool(tool_input.strip())
    if not isinstance(tool_input, dict):
        return False
    return any(tool_input.get(key) is not None for key in _CHANGE_KEYS)


def cap_input(value: Any, _depth: int = 0) -> Any:
    """``value`` with every string cut at 12,000 characters and every list at 40 items."""
    if isinstance(value, str):
        return value[:MAX_INPUT_STRING]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if _depth >= _MAX_INPUT_DEPTH:
        return None
    if isinstance(value, dict):
        return {
            str(key)[:200]: cap_input(item, _depth + 1)
            for key, item in list(value.items())[:_MAX_INPUT_KEYS]
        }
    if isinstance(value, (list, tuple)):
        return [cap_input(item, _depth + 1) for item in list(value)[:MAX_INPUT_LIST]]
    return str(value)[:MAX_INPUT_STRING]


def short_id(prefix: str, session_id: str, call_id: str) -> str:
    """``r-3fa9c1``: a stable id of one tool call of one session."""
    digest = hashlib.sha256(f"{session_id}:{call_id}".encode()).hexdigest()
    return f"{prefix}-{digest[:6]}"


# ------------------------------------------------------------------- checks

#: One word or one separator of a command line. A quoted part belongs to its
#: word, so a separator inside quotes separates nothing.
_TOKEN: Final = re.compile(
    r"""[ \t\r]*(?:(&&|\|\||[;|\n])|((?:"[^"]*"|'[^']*'|[^\s;|&"']|&(?!&))+))"""
)
_QUOTED: Final = re.compile(r""""([^"]*)"|'([^']*)'""")
_ENV_ASSIGN: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_PYTHON: Final = re.compile(r"^(python[\d.]*|py|pypy[\d.]*)$")
_SUFFIX: Final = re.compile(r"\.(exe|cmd|bat|ps1|py|sh|js|mjs|cjs)$")
#: Words in front of the program that say nothing about what runs.
_WRAPPERS: Final[frozenset[str]] = frozenset(
    {"sudo", "time", "command", "exec", "nohup", "npx", "bunx", "uvx", "call", "&", "env"}
)
#: ``uv run pytest``: the first two words say how the third one is started.
_RUN_WRAPPERS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("uv", "run"),
        ("poetry", "run"),
        ("pipenv", "run"),
        ("pdm", "run"),
        ("hatch", "run"),
        ("pnpm", "exec"),
        ("yarn", "exec"),
        ("npm", "exec"),
    }
)
#: ``bash -lc "pytest -q"``: the command line is the shell's last argument.
_SHELLS: Final[frozenset[str]] = frozenset({"bash", "sh", "zsh", "pwsh", "powershell", "cmd"})
_PACKAGE_RUNNERS: Final[frozenset[str]] = frozenset({"npm", "pnpm", "yarn", "bun"})
#: How deep a command line inside a command line is followed.
_MAX_NESTED_SHELLS: Final[int] = 3

#: Kinds, strongest evidence first: a command line that runs several is the first of these.
CHECK_KINDS: Final[tuple[str, ...]] = ("test", "gate", "types", "lint", "build")

_PROGRAM_KIND: Final[dict[str, str]] = {
    "pytest": "test",
    "py.test": "test",
    "vitest": "test",
    "jest": "test",
    "mocha": "test",
    "unittest": "test",
    "nose2": "test",
    "tox": "test",
    "rspec": "test",
    "phpunit": "test",
    "ctest": "test",
    "run_tests_parallel": "test",
    "run_gates": "gate",
    "agent_done_gate": "gate",
    "tsc": "types",
    "vue-tsc": "types",
    "mypy": "types",
    "pyright": "types",
    "basedpyright": "types",
    "eslint": "lint",
    "flake8": "lint",
    "pylint": "lint",
    "biome": "lint",
    "golangci-lint": "lint",
}
#: ``cargo test``: the program and its first word together name the kind.
_SUBCOMMAND_KIND: Final[dict[tuple[str, str], str]] = {
    ("cargo", "test"): "test",
    ("cargo", "nextest"): "test",
    ("cargo", "check"): "types",
    ("cargo", "clippy"): "lint",
    ("cargo", "build"): "build",
    ("go", "test"): "test",
    ("go", "vet"): "lint",
    ("go", "build"): "build",
    ("dotnet", "test"): "test",
    ("dotnet", "build"): "build",
    ("deno", "test"): "test",
    ("swift", "test"): "test",
    ("make", "test"): "test",
    ("make", "build"): "build",
    ("playwright", "test"): "test",
    ("vite", "build"): "build",
    ("next", "build"): "build",
    ("pre-commit", "run"): "gate",
    # ``ruff format`` rewrites files; only ``ruff check`` is a check.
    ("ruff", "check"): "lint",
}
#: ``npm run lint``: what a package script's name says it does.
_SCRIPT_KIND: Final[tuple[tuple[str, str], ...]] = (
    ("test", "test"),
    ("typecheck", "types"),
    ("type-check", "types"),
    ("tsc", "types"),
    ("lint", "lint"),
    ("build", "build"),
)


def command_of(tool_input: Any) -> str:
    """The command line a tool call runs, or "" when it runs none.

    The coding CLIs name their shell tool differently and agree on the field:
    ``command`` or ``cmd``, a string or a list of words.
    """
    if not isinstance(tool_input, dict):
        return ""
    for key in ("command", "cmd"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, list) and value and all(isinstance(word, str) for word in value):
            # A word with a blank in it was one argument: keep it one.
            return " ".join(f'"{word}"' if " " in word else word for word in value).strip()
    return ""


def _segments(command: str) -> list[list[str]]:
    """A command line as its segments, each a list of words without their quotes."""
    segments: list[list[str]] = [[]]
    for found in _TOKEN.finditer(command):
        if found.group(1):
            segments.append([])
        else:
            word = _QUOTED.sub(lambda m: m.group(1) or m.group(2) or "", found.group(2))
            segments[-1].append(word)
    return [segment for segment in segments if segment]


def _base(word: str) -> str:
    """``C:/tools/Pytest.EXE`` -> ``pytest``."""
    return _SUFFIX.sub("", re.split(r"[\\/]", word)[-1].lower())


def _after_python(rest: list[str]) -> list[str]:
    """The words after the interpreter's own flags: the module or script, then its words."""
    while rest and rest[0].startswith("-") and rest[0] != "-m":
        rest = rest[2:] if rest[0] in ("-X", "-W") else rest[1:]
    return rest[1:] if rest and rest[0] == "-m" else rest


def _program(words: list[str]) -> tuple[str, list[str]]:
    """The program one command segment runs and the words after it."""
    rest = list(words)
    while rest:
        base = _base(rest[0])
        if _ENV_ASSIGN.match(rest[0]) or base in _WRAPPERS:
            rest = rest[1:]
        elif len(rest) > 1 and (base, rest[1].lower()) in _RUN_WRAPPERS:
            rest = rest[2:]
        elif _PYTHON.match(base):
            # ``py -3.11 -X utf8 -m pytest`` and ``python scripts/ci/run_gates.py``.
            rest = _after_python(rest[1:])
        else:
            return base, rest[1:]
    return "", []


def _script_kind(rest: list[str]) -> str:
    """``npm run lint`` and ``pnpm vitest``: what a package runner's words run."""
    script = rest[0].lower() if rest else ""
    if script == "run" and len(rest) > 1:
        script = rest[1].lower()
    for start, kind in _SCRIPT_KIND:
        if script == start or script.startswith((f"{start}:", f"{start}-")):
            return kind
    return _PROGRAM_KIND.get(script, "")


def _segment_kind(words: list[str], depth: int) -> str:
    program, rest = _program(words)
    if not program:
        return ""
    if program in _SHELLS:
        while rest and (rest[0].startswith("-") or rest[0].lower() in ("/c", "/k")):
            rest = rest[1:]
        return check_kind(" ".join(rest), depth + 1) if rest else ""
    if program in _PACKAGE_RUNNERS:
        return _script_kind(rest)
    first = rest[0].lower() if rest else ""
    return _SUBCOMMAND_KIND.get((program, first)) or _PROGRAM_KIND.get(program, "")


def check_kind(command: str, _depth: int = 0) -> str:
    """``test``, ``gate``, ``types``, ``lint`` or ``build`` for a verification command, else "".

    The program a segment of the line starts decides, never a word that only
    occurs in it: ``pytest -q`` and ``cd app && npm test`` are tests,
    ``grep pytest setup.cfg`` and ``pip install ruff`` are not checks.
    """
    if _depth > _MAX_NESTED_SHELLS:
        return ""
    kinds = {_segment_kind(words, _depth) for words in _segments(command)}
    return next((kind for kind in CHECK_KINDS if kind in kinds), "")


_COUNT_WORDS: Final[str] = (
    r"passed|failed|errors?|skipped|xfailed|xpassed|deselected|warnings?|rerun|todo"
)
_RESULT_LINES: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    # pytest: "==== 3 failed, 9 passed in 1.20s ====" and the quiet "12 passed in 0.31s".
    (re.compile(rf"((?:\d+ (?:{_COUNT_WORDS})(?:, )?)+) in [\d.]+ ?s"), "{0}"),
    # vitest: " Tests  1 failed | 3 passed (4)".
    (re.compile(rf"^\s*Tests\s+((?:\d+ (?:{_COUNT_WORDS})(?: \| )?)+)", re.M), "Tests {0}"),
    # jest: "Tests:       1 failed, 2 passed, 3 total".
    (re.compile(rf"^Tests:\s+((?:\d+ (?:{_COUNT_WORDS}|total)(?:, )?)+)", re.M), "Tests {0}"),
    # cargo: "test result: ok. 5 passed; 0 failed; 0 ignored".
    (re.compile(r"test result: \w+\. (\d+ passed; \d+ failed)"), "{0}"),
    # unittest: "Ran 12 tests in 0.3s" then "OK" or "FAILED (failures=1)".
    (
        re.compile(r"Ran (\d+ tests?) in [\d.]+s\s+(OK|FAILED(?: \([^)\n]*\))?)"),
        "Ran {0}, {1}",
    ),
    # mypy, ruff, tsc.
    (re.compile(r"(Success: no issues found in \d+ source files?)"), "{0}"),
    (re.compile(r"(Found \d+ errors?(?: in \d+ files?)?)"), "{0}"),
    (re.compile(r"(All checks passed)!?"), "{0}"),
    # eslint: "3 problems (2 errors, 1 warning)".
    (re.compile(r"(\d+ problems? \(\d+ errors?, \d+ warnings?\))"), "{0}"),
)
_FAILURE_COUNT: Final = re.compile(r"(\d+) (?:failed|errors?)|(?:failures|errors)=(\d+)", re.I)
_ANSI: Final = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _text_of(output: Any) -> str:
    """A tool result as text: the string itself, or the text blocks of a list."""
    if isinstance(output, str):
        return output
    if isinstance(output, list):
        return "\n".join(_text_of(item) for item in output[-MAX_INPUT_LIST:])
    if isinstance(output, dict):
        for key in ("text", "output", "stdout", "content"):
            if key in output:
                return _text_of(output[key])
    return ""


def check_summary(output: Any) -> str:
    """The result line of a command's output ("3 failed, 9 passed"), or "".

    Only the usual result lines of the test runners, type checkers and linters
    are read, and the last one in the output wins. An output with none of
    them has no summary; nothing is guessed.
    """
    tail = _ANSI.sub("", _text_of(output)[-_OUTPUT_TAIL:])
    best: tuple[int, str] | None = None
    for pattern, shape in _RESULT_LINES:
        for found in pattern.finditer(tail):
            if best is None or found.start() >= best[0]:
                best = (found.start(), shape.format(*found.groups()))
    return " ".join(best[1].split())[:MAX_SUMMARY] if best else ""


def check_verdict(failed: bool, summary: str) -> bool | None:
    """Whether a recorded check passed: ``True``, ``False``, or ``None`` when unread.

    A check passed only when its output carries a result line and that line
    counts no failure. A command that ended in an error failed, and so did
    one whose result line counts a failure. A command that ended without an
    error and printed no result line (the interpreter was missing, the runner
    printed nothing known) ran, and nothing more is known: ``None``.
    """
    if failed or summary_reports_failure(summary):
        return False
    return True if summary else None


def summary_reports_failure(summary: str) -> bool:
    """Whether a result line counts at least one failure or error."""
    for found in _FAILURE_COUNT.finditer(summary):
        if int(found.group(1) or found.group(2) or 0) > 0:
            return True
    return "FAILED" in summary


# ---------------------------------------------------------- named in commands

#: A word of a command that reads like a file name: a path with a short extension.
_NAMED_FILE: Final = re.compile(
    r"(?<![\w./\\~:-])((?:[A-Za-z]:)?[\w.~/\\-]{1,200}\.[A-Za-z0-9]{1,8})(?![\w/\\-])"
)
MAX_NAMED: Final[int] = 200
_NAMED_PER_COMMAND: Final[int] = 80


def named_files(command: str) -> list[str]:
    """The file names a shell command writes out, in the order they occur.

    A coding agent often changes a file with a command (a here-document, a
    redirect, ``sed -i``) and no editing tool. Such a command at least names
    the file. These are names only: whether a named file changed is decided
    where the folder can be read.
    """
    out: list[str] = []
    for found in _NAMED_FILE.finditer(command):
        name = found.group(1).replace("\\", "/")
        while name.startswith("./"):
            name = name[2:]
        if name and name not in out and not _WEB_ADDRESS.match(name):
            out.append(name)
            if len(out) >= _NAMED_PER_COMMAND:
                break
    return out


# ----------------------------------------------------------------- mentions

_ARTIFACT_EXT: Final[str] = "|".join(suffix[1:] for suffix in ARTIFACT_KINDS)
_QUOTED_FILE: Final = re.compile(
    rf"[\"'`]([^\"'`\r\n]{{1,{_MAX_MENTION_CHARS}}}\.(?:{_ARTIFACT_EXT}))[\"'`]", re.I
)
_BARE_FILE: Final = re.compile(
    rf"(?<![^\s\"'`(\[<=,;])([^\s\"'`<>()\[\]{{}}|,;=*?]{{1,{_MAX_MENTION_CHARS}}}"
    rf"\.(?:{_ARTIFACT_EXT}))(?=$|[\s\"'`<>)\]}},;:!?]|\.(?:\s|$))",
    re.I,
)
_WEB_ADDRESS: Final = re.compile(r"^(?!file:)[a-z][a-z0-9+.-]*://", re.I)
#: How a full path begins: a drive, a root, the home folder or a network share.
_ROOTED: Final = re.compile(r"^(?:[A-Za-z]:[\\/]|/|~[\\/]|\\\\)")


def _clean_mention(raw: str) -> str:
    """One found file name as a path, or "" for a web address."""
    path = raw.strip().strip("<>")
    if not path or "\n" in path or _WEB_ADDRESS.match(path) or path.startswith("data:"):
        return ""
    if path.lower().startswith("file:"):
        path = re.sub(r"^file:/{0,2}(?=/)", "", path, flags=re.I)
        # ``file:///C:/x.png`` names a Windows drive, not a root folder ``/C:``.
        path = re.sub(r"^/(?=[A-Za-z]:[\\/])", "", path)
    return path if 1 < len(path) <= _MAX_MENTION_CHARS else ""


def mentioned_files(text: str) -> list[str]:
    """The image, 3D-model and page files a text names, in the order they occur.

    Web addresses are left out. A name in quotes may hold blanks, and so may
    a text that is one path as a whole; a bare name ends at the first blank.
    These are names, not files: who serves them checks that they exist.
    """
    scan = text[:_MENTION_SCAN]
    whole = scan.strip()
    found: list[tuple[int, str]] = []
    if (
        "\n" not in whole
        and len(whole) <= _MAX_MENTION_CHARS
        and whole.lower().endswith(tuple(ARTIFACT_KINDS))
        and _ROOTED.match(whole)
    ):
        # A field that is one full path ("C:/My Files/shot.png"), blanks and all.
        found.append((-1, whole))
    for pattern in (_QUOTED_FILE, _BARE_FILE):
        found.extend((match.start(1), match.group(1)) for match in pattern.finditer(scan))
    out: list[str] = []
    for _, raw in sorted(found, key=lambda item: item[0]):
        path = _clean_mention(raw)
        if path and path not in out:
            out.append(path)
    return out


def _strings_of(value: Any, _depth: int = 0) -> Iterator[str]:
    """Every string of a tool input, bounded like :func:`cap_input`."""
    if isinstance(value, str):
        yield value
    elif _depth < _MAX_INPUT_DEPTH and isinstance(value, dict):
        for item in list(value.values())[:_MAX_INPUT_KEYS]:
            yield from _strings_of(item, _depth + 1)
    elif _depth < _MAX_INPUT_DEPTH and isinstance(value, (list, tuple)):
        for item in list(value)[:MAX_INPUT_LIST]:
            yield from _strings_of(item, _depth + 1)


# ---------------------------------------------------------------- questions


def _prompt(raw: Any) -> dict[str, Any] | None:
    """One question of a card (``QuestionSpec.to_payload``) as Factory shows it."""
    if not isinstance(raw, dict):
        return None
    entries = raw.get("options")
    options = [
        {
            "label": str(option.get("label") or ""),
            "description": str(option.get("description") or ""),
        }
        for option in (entries if isinstance(entries, list) else [])
        if isinstance(option, dict)
    ]
    # A card written before ``recommended`` existed recommends its first option.
    recommended = raw.get("recommended", 0)
    if isinstance(recommended, bool) or not isinstance(recommended, int):
        recommended = None
    elif not 0 <= recommended < len(options):
        recommended = None
    return {
        "text": str(raw.get("question") or ""),
        "options": options,
        "multi": raw.get("kind") == "multi",
        "recommended": recommended,
    }


def _first_text(payload: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:MAX_SUMMARY]
    return ""


def _card(card_id: str, kind: str, asked_ms: int, **fields: Any) -> dict[str, Any]:
    """One open card. Every kind has every key, so a reader needs no case per kind."""
    return {
        "id": card_id,
        "kind": kind,
        "deferred": False,
        "asked_ms": asked_ms,
        "prompts": [],
        "tool": "",
        "summary": "",
        **fields,
    }


# ------------------------------------------------------------------ tracker


class OrderTracker:
    """The current order of one coding thread, folded event by event.

    ``turns_before`` is how many turns the log holds before the first event
    this tracker is fed, and ``after_seq`` the ``seq`` that event comes after,
    so a tracker that starts at the latest turn numbers it like one that read
    the whole log.
    """

    def __init__(self, session_id: str, *, turns_before: int = 0, after_seq: int = 0) -> None:
        self.session_id = session_id
        #: The highest ``seq`` applied so far. It starts at ``after_seq``, the
        #: event the first fed one comes after (``AgentChatStore.latest_turn_window``).
        self.seq = max(0, int(after_seq))
        self._number = max(0, int(turns_before))
        self._last_message = ""
        self._handlers: dict[str, Callable[[dict[str, Any], int], None]] = {
            "user_message": self._on_user_message,
            "turn_started": self._on_turn_started,
            "tool_call": self._on_tool_call,
            "tool_result": self._on_tool_result,
            "assistant_text": self._on_assistant_text,
            "question_required": self._on_question_required,
            "question_resolved": self._on_question_resolved,
            "approval_required": self._on_approval_required,
            "approval_resolved": self._on_approval_resolved,
            "plan_ready": self._on_plan_ready,
            "plan_resolved": self._on_plan_resolved,
            "background_wait": self._on_background_wait,
            "turn_finished": self._on_turn_finished,
            CLEARED_KIND: self._on_cleared,
        }
        self._reset_order("", 0)

    # ------------------------------------------------------------- feeding

    def feed(self, events: Iterable[dict[str, Any]]) -> None:
        """Apply the events that are new, in ``seq`` order."""
        batch = [event for event in events if isinstance(event, dict)]
        for event in sorted(batch, key=_seq_of):
            seq = _seq_of(event)
            if seq <= self.seq:
                continue
            self.seq = seq
            handler = self._handlers.get(str(event.get("kind") or ""))
            payload = event.get("payload")
            if handler is not None and isinstance(payload, dict):
                handler(payload, int(event.get("ts_ms") or 0))

    def _reset_order(self, turn_id: str, started_ms: int) -> None:
        self._turn_id = turn_id
        self._started_ms = started_ms
        self._text = self._last_message if turn_id else ""
        self._calls: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._by_path: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._lineage: deque[dict[str, Any]] = deque(maxlen=MAX_LINEAGE)
        self._revisions = 0
        # Hashes, not paths: the count has to outlive the 24-file table cheaply.
        self._counted_files: set[int] = set()
        self._latest: dict[str, Any] | None = None
        self._check: dict[str, Any] | None = None
        self._test_check: dict[str, Any] | None = None
        self._checks = 0
        self._cards: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._waiting_on: list[str] = []
        self._finished: dict[str, Any] | None = None
        self._mentions: OrderedDict[str, int] = OrderedDict()
        self._named: OrderedDict[str, dict[str, Any]] = OrderedDict()

    def _in_order(self, payload: dict[str, Any]) -> bool:
        """Whether an event is the current order's (a late one of an older turn is not)."""
        if not self._turn_id:
            return False
        turn_id = payload.get("turn_id")
        return not turn_id or str(turn_id) == self._turn_id

    # ------------------------------------------------------------ handlers

    def _on_user_message(self, payload: dict[str, Any], ts_ms: int) -> None:
        self._last_message = shown_text(payload).strip()[:MAX_ORDER_TEXT]

    def _on_turn_started(self, payload: dict[str, Any], ts_ms: int) -> None:
        turn_id = str(payload.get("turn_id") or "")
        if not turn_id or turn_id == self._turn_id:
            return
        self._number += 1
        self._reset_order(turn_id, ts_ms)

    def _on_cleared(self, payload: dict[str, Any], ts_ms: int) -> None:
        self._number = 0
        self._last_message = ""
        self._reset_order("", 0)

    def _on_tool_call(self, payload: dict[str, Any], ts_ms: int) -> None:
        if not self._in_order(payload):
            return
        name = str(payload.get("name") or "")
        tool_input = payload.get("input")
        if not is_inspection_tool(name):
            for text in _strings_of(tool_input):
                self._mention(text, ts_ms)
        call_id = str(payload.get("call_id") or "")
        edits = is_diff_tool(name)
        # The text editor tool has a ``command`` of its own (``str_replace``): an edit.
        command = "" if edits else command_of(tool_input)
        kind = check_kind(command) if command else ""
        if not call_id or not (kind or edits or command):
            return
        self._calls[call_id] = {
            "name": name,
            "input": cap_input(tool_input) if edits else None,
            "command": command[:MAX_COMMAND],
            "kind": kind,
            "by_subagent": bool(payload.get("agent_id")),
            # A command may have written files: the names it spells out are kept.
            "named": named_files(command) if command else [],
        }
        self._calls.move_to_end(call_id)
        while len(self._calls) > _MAX_PENDING_CALLS:
            self._calls.popitem(last=False)

    def _on_tool_result(self, payload: dict[str, Any], ts_ms: int) -> None:
        if not self._in_order(payload):
            return
        call_id = str(payload.get("call_id") or "")
        call = self._calls.pop(call_id, None)
        if call is None:
            return
        failed = bool(payload.get("is_error"))
        for name in call["named"]:
            self._named[name] = {"call_id": call_id, "tool": call["name"], "at_ms": ts_ms}
            self._named.move_to_end(name)
        while len(self._named) > MAX_NAMED:
            self._named.popitem(last=False)
        if call["kind"]:
            self._add_check(call_id, call, payload.get("output"), failed, ts_ms)
        elif not failed and call["input"] is not None:
            self._add_revision(call_id, call, payload.get("output"), ts_ms)

    def _add_revision(self, call_id: str, call: dict[str, Any], output: Any, ts_ms: int) -> None:
        # One revision per file: a patch or a Codex change list can touch several.
        paths = diff_paths(call["name"], call["input"], output) or [""]
        for index, path in enumerate(paths[:MAX_PATHS]):
            self._add_file_revision(call_id, call, path, index, ts_ms)

    def _add_file_revision(
        self, call_id: str, call: dict[str, Any], path: str, index: int, ts_ms: int
    ) -> None:
        self._revisions += 1
        revision = {
            # The first file keeps the call's own id, so an id read before stays valid.
            "id": short_id("r", self.session_id, call_id if index == 0 else f"{call_id}:{index}"),
            "number": self._revisions,
            "call_id": call_id,
            "tool": call["name"],
            "input": call["input"],
            "path": path,
            # Without the change in the call, its lines are read from Git by the route.
            "named_only": not carries_change(call["input"]),
            "at_ms": ts_ms,
            "by_subagent": call["by_subagent"],
        }
        key = path.replace("\\", "/")
        if len(self._counted_files) < _MAX_COUNTED_FILES:
            self._counted_files.add(hash(key))
        self._by_path[key] = revision
        self._by_path.move_to_end(key)
        while len(self._by_path) > MAX_PATHS:
            self._by_path.popitem(last=False)
        self._latest = revision
        self._lineage.append(
            {"number": revision["number"], "id": revision["id"], "path": path, "at_ms": ts_ms}
        )

    def _add_check(
        self, call_id: str, call: dict[str, Any], output: Any, failed: bool, ts_ms: int
    ) -> None:
        summary = check_summary(output)
        check = {
            "id": short_id("c", self.session_id, call_id),
            "command": call["command"],
            "kind": call["kind"],
            "passed": check_verdict(failed, summary),
            "summary": summary,
            "at_ms": ts_ms,
            "revision": self._revisions,
        }
        self._checks += 1
        self._check = check
        if check["kind"] == "test":
            self._test_check = check

    def _on_assistant_text(self, payload: dict[str, Any], ts_ms: int) -> None:
        if payload.get("agent_id") or not self._in_order(payload):
            return
        self._mention(str(payload.get("text") or ""), ts_ms)

    def _mention(self, text: str, ts_ms: int) -> None:
        for path in mentioned_files(text):
            self._mentions[path] = ts_ms
            self._mentions.move_to_end(path)
        while len(self._mentions) > MAX_MENTIONS:
            self._mentions.popitem(last=False)

    def _open_card(self, card: dict[str, Any]) -> None:
        if not card["id"]:
            return
        self._cards[card["id"]] = card
        self._cards.move_to_end(card["id"])
        while len(self._cards) > _MAX_OPEN_CARDS:
            self._cards.popitem(last=False)

    def _own_card_event(self, payload: dict[str, Any]) -> bool:
        return not payload.get("agent_id") and self._in_order(payload)

    def _on_question_required(self, payload: dict[str, Any], ts_ms: int) -> None:
        if not self._own_card_event(payload):
            return
        raw = payload.get("questions")
        prompts = [_prompt(entry) for entry in (raw if isinstance(raw, list) else [])]
        self._open_card(
            _card(
                str(payload.get("question_id") or ""),
                "question",
                ts_ms,
                deferred=bool(payload.get("deferred")),
                prompts=[prompt for prompt in prompts if prompt is not None],
            )
        )

    def _on_question_resolved(self, payload: dict[str, Any], ts_ms: int) -> None:
        self._close_card(str(payload.get("question_id") or ""), "question")

    def _on_approval_required(self, payload: dict[str, Any], ts_ms: int) -> None:
        if not self._own_card_event(payload):
            return
        self._open_card(
            _card(
                str(payload.get("approval_id") or ""),
                "approval",
                ts_ms,
                tool=str(payload.get("name") or ""),
                summary=_first_text(payload, "brief", "summary", "why"),
            )
        )

    def _on_approval_resolved(self, payload: dict[str, Any], ts_ms: int) -> None:
        self._close_card(str(payload.get("approval_id") or ""), "approval")

    def _on_plan_ready(self, payload: dict[str, Any], ts_ms: int) -> None:
        if self._own_card_event(payload):
            # Like an end-of-turn question, nothing waits on a plan card: the
            # answer is the next message. ``deferred`` says that.
            self._open_card(_card(self._turn_id, "plan", ts_ms, deferred=True))

    def _on_plan_resolved(self, payload: dict[str, Any], ts_ms: int) -> None:
        if self._in_order(payload):
            self._close_card(self._turn_id, "plan")

    def _close_card(self, card_id: str, kind: str) -> None:
        card = self._cards.get(card_id)
        if card is not None and card["kind"] == kind:
            del self._cards[card_id]

    def _on_background_wait(self, payload: dict[str, Any], ts_ms: int) -> None:
        tasks = payload.get("tasks")
        if payload.get("agent_id") or not self._in_order(payload) or not isinstance(tasks, list):
            return
        names = [" ".join(str(task).split())[:200] for task in tasks]
        self._waiting_on = [name for name in names if name][:MAX_WAITING]

    def _on_turn_finished(self, payload: dict[str, Any], ts_ms: int) -> None:
        # The first end of a turn stands (``AgentChatStore.turn_terminal``).
        if payload.get("agent_id") or not self._in_order(payload) or self._finished is not None:
            return
        status = str(payload.get("status") or "")
        if status not in ("done", "cancelled", "error"):
            return
        self._finished = {
            "status": status,
            "at_ms": ts_ms,
            "error": str(payload.get("error") or "")[:MAX_SUMMARY],
        }
        # A turn that ended waits for nothing.
        self._waiting_on = []

    # ------------------------------------------------------------- reading

    def open_cards(self) -> list[dict[str, Any]]:
        """Every question, approval and plan card the log leaves open, oldest first."""
        return [dict(card) for card in self._cards.values()]

    def changed_paths(self) -> list[str]:
        """The paths of the files this order changed, newest change first."""
        return [revision["path"] for revision in reversed(self._by_path.values())]

    def named(self) -> list[dict[str, Any]]:
        """The file names the order's commands spelled out, newest last.

        ``[{"name", "call_id", "tool", "at_ms"}]``: the command that named the
        file last, and when its result came back.
        """
        return [{"name": name, **entry} for name, entry in self._named.items()]

    def last_change_ms(self) -> int:
        """When the order's newest recorded file change came back, 0 without one."""
        return int(self._latest["at_ms"]) if self._latest is not None else 0

    def mentions(self) -> list[dict[str, Any]]:
        """The files the order named, newest last: ``[{"path", "at_ms"}]``."""
        return [{"path": path, "at_ms": at_ms} for path, at_ms in self._mentions.items()]

    def started_ms(self) -> int:
        """When the current order began, 0 without one."""
        return self._started_ms

    def shown_check(self) -> dict[str, Any] | None:
        """The check the snapshot shows (see "Which check is shown" in the module text)."""
        test = self._test_check
        if test is not None and test["revision"] == self._revisions:
            return dict(test)
        return dict(self._check) if self._check is not None else None

    def snapshot(self) -> dict[str, Any]:
        """The order as plain data: the order part of a Factory digest, plus ``mentions``.

        ``question`` is the newest card the log leaves open. ``mentions`` are
        names only. Whether a named file exists and may be shown, and whether
        a card still waits for the person, is decided where the digest is
        served, not here.
        """
        order = None
        if self._turn_id:
            order = {
                "turn_id": self._turn_id,
                "number": self._number,
                "text": self._text,
                "started_ms": self._started_ms,
            }
        cards = self.open_cards()
        changed = [dict(revision) for revision in reversed(self._by_path.values())]
        return {
            "order": order,
            "waiting_on": list(self._waiting_on),
            "question": cards[-1] if cards else None,
            "revisions": self._revisions,
            "files": len(self._counted_files),
            "revision": dict(self._latest) if self._latest is not None else None,
            "lineage": [dict(entry) for entry in self._lineage],
            "changed": changed[:MAX_CHANGED],
            "check": self.shown_check(),
            "checks": self._checks,
            "finished": dict(self._finished) if self._finished is not None else None,
            "mentions": self.mentions(),
            "seq": self.seq,
        }


def _seq_of(event: dict[str, Any]) -> int:
    seq = event.get("seq")
    return seq if isinstance(seq, int) and not isinstance(seq, bool) else 0


__all__ = [
    "ARTIFACT_KINDS",
    "CHECK_KINDS",
    "OrderTracker",
    "cap_input",
    "check_kind",
    "check_summary",
    "command_of",
    "diff_path",
    "is_diff_tool",
    "mentioned_files",
    "short_id",
    "summary_reports_failure",
]
