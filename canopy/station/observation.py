"""Read-only, selection-scoped evidence from the local coding conversation store.

Only projections of protocol metadata and matched edit fields are read. Neither
chat text nor ordinary tool output is displayed. An explicit, matched name-only
edit may supply a bounded snapshot in a registered local workspace.
Shell labels are fixed vocabulary on the roster. A watched desk also receives its
latest commands, searches and opened file names, with private values masked. A completed shell label reflects a receipt
from the runner, not an independent verification of the process or its effects.
"""

from __future__ import annotations

import codecs
import difflib
import hashlib
import json
import logging
import re
import shlex
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Any

from station import artifacts
from station.live_files import LineWindow, read_local
from station.workbench import Workbench, edited, file_name, reading, script

log = logging.getLogger(__name__)
Row = dict[str, Any]
_AGENTS = 38
_TAIL = 384
_LIFECYCLE_WINDOW = 8192
_LIFECYCLE_LIMIT = 4 * _AGENTS
_RECENT = 4
_TERMINAL_ROWS = 6
_STEPS = 6
_SHEETS = 2
_LOOKBACK = 4000
_COMMAND = 240
_LAST_TIME = 253402214399000
_WRITES = 24
_LINES = 12
_EDITOR_ROWS = 26
_WIDTH = 120
_STALE_MS = 15 * 60 * 1000
_CACHE_MS = 5000
_ACTIVE = {"running", "waiting"}
_OBSERVABLE = _ACTIVE | {"done"}
_TRANSFERABLE = {".html", ".htm", ".obj"}
_FINISHED = {
    "done": "done",
    "completed": "done",
    "success": "done",
    "succeeded": "done",
    "ok": "done",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "stopped": "cancelled",
    "declined": "cancelled",
    "denied": "cancelled",
    "rejected": "cancelled",
    "failed": "error",
    "failure": "error",
    "error": "error",
    "timeout": "error",
    "timed_out": "error",
    "aborted": "cancelled",
    "interrupted": "cancelled",
}
_ID = re.compile(r"[a-f0-9]{20}")
_WRITE = set(
    """
    write writefile filewrite createfile edit editfile fileedit multiedit
    replace replacefilecontent multireplacefilecontent writetofile appendfile
    searchreplace strreplace strreplaceeditor strreplacefile strreplacebasededittool
    fsedit fswrite writetextfile edittextfile updatefile modifyfile acpedit acpwrite
    patch applypatch applydiff filechange deletefile removefile
""".split()
)
_SHELL = set(
    """
    shell bash powershell terminal runcommand runterminalcommand terminalcommand
    runinterminal runshell runshellcommand executecommand executeshell executeshellcommand
    exec execute execcommand command commandexecution shellcommand shelltool runterminalcmd
    executeterminalcommand runbash bashcommand runpowershell acpterminal
""".split()
)
_CHECK = set(
    "runtests runtest test tests pytest unittest check runchecks lint runlint typecheck".split()
)
_READ = set(
    "read readfile fileread readtextfile view viewfile listdir listdirectory ls".split()
)
_SEARCH = set(
    "search grep glob rg find findfiles searchfiles searchcode codesearch".split()
)
_DELEGATE = set("task delegate spawnagent subagent agent".split())
_BUILD = set("build runbuild compile".split())
_PATH_KEYS = (
    "file_path",
    "filePath",
    "path",
    "Path",
    "target_file",
    "TargetFile",
    "AbsolutePath",
    "absolute_path",
)
_FIND_KEYS = ("pattern", "query", "Query", "regex")
_LINE_KEYS = ("offset", "StartLine", "start_line")
_STEP_TOOLS = (("command", _SHELL), ("code", _WRITE), ("open", _READ), ("find", _SEARCH))

_PRIVATE = re.compile(
    r"(?i)(?:api[ ._-]?key|passw|passwd|passphrase|secret|credential|bearer|auth[o_-]|"
    r"token|cookie|private[ ._-]?key|access[ ._-]?key|session[ ._-]?id|client[ ._-]?id|"
    r"key[ ._-]?pair|id_(?:rsa|dsa|ecdsa|ed25519)|\.env\b|BEGIN [\w ]*KEY|"
    r"\b(?:key|pwd|auth|otp|totp|pin|dsn)\b|connection[ ._-]?string|"
    r"(?:sk|pk|ghp|gho|glpat|xoxb|xoxp)[_-][\w-]{6,}|AKIA[A-Z0-9]{12,}|"
    r"[A-Za-z0-9+/=_-]{32,}|[\w.+-]+@[\w.-]+\.\w+|://|[A-Z]:[\\/]|"
    r"/(?:home|Users|root)/|\\{2}[\w.-]+\\)"
)
_PRIVATE_FILE = re.compile(
    r"(?i)(?:^|[/. _-])(?:auth|keys?|wallet|keychain|keyring|keystore|private|dotenv|settings|config|"
    r"service[ _-]?account|login|vault|certificates?|passwd|netrc|ssh|gnupg)(?:$|[/. _-])"
)
_CODE = set(
    """
    .py .pyi .js .jsx .cjs .mjs .ts .tsx .mts .cts .vue .svelte .astro .html .htm
    .css .scss .sass .less .c .cc .cpp .cxx .h .hpp .hxx .inl .m .mm .cs .fs .vb
    .swift .go .java .kt .kts .scala .rs .rb .php .lua .pl .r .sh .bash .zsh .ps1
    .sql .ex .exs .erl .hs .clj .dart .gd .glsl .hlsl .usf .ush .wgsl .zig .jl
""".split()
)
_ANSI = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]|"
    r"(?:\x1b[\]PX^_]|\x9d).*?(?:\x07|\x1b\\|\x9c|$)"
)
_HEADER = re.compile(
    r"^(?:\*\*\* (?:Add File|Update File|Delete File|Move to): |\+\+\+ (?:b/)?)"
    r"([^\r\n]+)",
    re.M,
)


def _number(value: Any) -> int:
    return value if type(value) is int and value >= 0 else 0


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _decoded(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, RecursionError):
            return None  # Invalid protocol data cannot establish a receipt.
    return None


def _key(*parts: str) -> str:
    data = json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return hashlib.blake2b(data, digest_size=10).hexdigest()


def _safe(value: str) -> bool:
    return len(value) <= 4096 and not _PRIVATE.search(
        unicodedata.normalize("NFKC", value)
    )


def _runner(value: Any) -> str:
    name = _text(value)
    return name if re.fullmatch(r"[\w.+-]{1,48}", name) and _safe(name) else ""


def _project(cwd: str) -> str:
    path = cwd.replace("\\", "/").rstrip("/")
    if (
        not path
        or path.startswith("//")
        or re.fullmatch(r"(?i)(?:[A-Z]:)?/(?:users|home)/[^/]+", path)
    ):
        return ""
    name = path.rsplit("/", 1)[-1]
    if (
        not re.fullmatch(r"[\w][\w.+() -]{0,79}", name)
        or not _safe(name)
        or _PRIVATE_FILE.search(name)
    ):
        return ""
    return name


def _relative(value: Any, cwd: str) -> str:
    """Lexical checks only. Absolute names must be rooted at this session's cwd."""
    path = _text(value).replace("\\", "/")
    root = cwd.replace("\\", "/").rstrip("/")
    if (
        not path
        or not path.isprintable()
        or path.startswith(("//", "~"))
        or len(path) > 1024
    ):
        return ""
    win = bool(re.match(r"(?i)^[A-Z]:/", path))
    if win or path.startswith("/"):
        prefix = root + "/"
        actual = path[: len(prefix)]
        if not root or (actual.lower() != prefix.lower() if win else actual != prefix):
            return ""
        path = path[len(prefix) :]
    path = path.removeprefix("./")
    if _PRIVATE_FILE.search(path) or not all(_safe(part) for part in path.split("/")):
        return ""
    for part in path.split("/"):
        if not re.fullmatch(r"[\w][\w.+() -]{0,127}", part) or part.endswith(
            (".", " ")
        ):
            return ""
    return path


def _absolute(value: Any) -> str:
    """Canonical lexical identity for a local absolute name, without any I/O."""
    raw = _text(value)
    if not raw or len(raw) > 1024 or not raw.isprintable() or raw.startswith("\\"):
        return ""
    windows = bool(re.match(r"^[A-Za-z]:[\\/]", raw))
    if not windows and (not raw.startswith("/") or "\\" in raw):
        return ""
    path = raw.replace("\\", "/")
    for part in path[3 if windows else 1 :].split("/"):
        if (
            not re.fullmatch(r"[\w.][\w.+() -]{0,127}", part)
            or part.endswith((".", " "))
            or (
                windows
                and re.fullmatch(
                    r"(?i)(?:con|nul|prn|aux|com[0-9¹²³]|lpt[0-9¹²³])(?:\..*)?", part
                )
            )
        ):
            return ""
    return path.lower() if windows else path


def _workspace_roots(workspaces: list[Path] | None) -> tuple[str, ...]:
    roots = set()
    for value in workspaces or ():
        raw = str(value).removesuffix("/").removesuffix("\\")
        # A Windows Path can silently turn a rooted, drive-less name into
        # something ambiguous. Only an explicit drive or POSIX root qualifies.
        root = _absolute(raw)
        if root and not re.fullmatch(
            r"(?i)(?:[a-z]:)?/(?:users|home|root)(?:/[^/]+)?", root
        ):
            roots.add(root)
    return tuple(sorted(roots))


def _confirmed_root(
    cwd: str,
    workspaces: tuple[str, ...],
    paths: list[str],
    input_paths: str,
    markers: list,
) -> str:
    """Require a single local target corroborated by the call and result.

    An allowlist never broadens support for a proposal-only edit, shell output,
    a relative path, or a path suppressed by the original cwd privacy filters.
    """
    sources = _decoded(input_paths)
    if not paths or not isinstance(sources, list):
        return ""
    inputs = [p for p in sources if p is not None]
    target = _absolute(paths[0])
    if not target or not inputs or len(markers) > 1:
        return ""
    if any(_absolute(p) != target for p in [*inputs, *paths, *(m[1] for m in markers)]):
        return ""
    original = _absolute(cwd.rstrip("/\\"))
    if original and target.startswith(original + "/"):
        return ""
    matches = [root for root in workspaces if target.startswith(root + "/")]
    return matches[0] if len(matches) == 1 else ""


def _bare(tool: Any) -> str:
    name = _text(tool).lower().rsplit("__", 1)[-1]
    name = re.split(r"[./:]", name)[-1]
    return re.sub(r"[-_ ]", "", name)


# All strings displayed by the terminal are constants, including when a command
# contains a filename, environment variable, URL, quoted argument or redirection.
_PROGRAMS = {
    name.lower(): name
    for name in """
    python python3 py pytest ruff mypy coverage node npm npx pnpm yarn bun deno
    tsc vitest jest eslint dotnet cargo rustc go make cmake ninja ctest msbuild
    java javac mvn gradle git rg grep find cat ls dir type bash sh zsh cmd pwsh
    powershell Get-Content Get-ChildItem Select-String Get-Item Get-Location
    """.split()
}
_COMMAND_KEYS = ("cmd", "command", "CommandLine", "command_line", "commandLine")
_TEST_PROGRAMS = {"pytest", "mypy", "vitest", "jest", "eslint", "ctest"}
_BUILD_PROGRAMS = {"make", "ninja", "msbuild", "rustc", "javac", "tsc"}
_TEST_SUBCOMMANDS = {"test", "check", "lint", "typecheck"}
_BUILD_SUBCOMMANDS = {"build", "compile"}


def _command(raw: Any) -> str:
    command = _text(raw).strip()
    if command.startswith(("[", "{")):
        args = _decoded(command)
        if isinstance(args, dict):
            args = next((args[key] for key in _COMMAND_KEYS if key in args), None)
        if isinstance(args, list) and all(isinstance(part, str) for part in args):
            return " ".join(args)
        return _text(args)
    return command


def _shell_label(raw: Any) -> str:
    if len(_text(raw)) > 512:
        return "Shell"
    command = _command(raw)
    # A compound script receipt does not establish a result for the first command.
    if any(symbol in command for symbol in (";", "|", "&", "\n", "\r", "$(")):
        return "Shell"
    words = command.split(maxsplit=4)
    if not words or any(
        flag in command.split() for flag in ("--version", "--help", "-h")
    ):
        return "Shell"
    program = _PROGRAMS.get(words[0].lower().removesuffix(".exe"))
    if not program:
        return "Shell"
    rest = words[1:]
    if program in ("python", "python3", "py") and len(rest) >= 2 and rest[0] == "-m":
        if rest[1:3] == ["ruff", "check"]:
            return f"{program} -m ruff check"
        if rest[1] in ("pytest", "unittest", "ruff", "mypy", "build", "compileall"):
            return f"{program} -m {rest[1]}"
    if program in ("npm", "pnpm", "yarn", "bun", "deno"):
        if rest and rest[0] == "run":
            if len(rest) >= 2 and rest[1] in _TEST_SUBCOMMANDS | _BUILD_SUBCOMMANDS:
                return f"{program} run {rest[1]}"
        elif rest and rest[0] in _TEST_SUBCOMMANDS | _BUILD_SUBCOMMANDS:
            return f"{program} {rest[0]}"
    if program in ("dotnet", "cargo", "go", "mvn", "gradle", "ruff"):
        if rest and rest[0] in _TEST_SUBCOMMANDS | _BUILD_SUBCOMMANDS:
            return f"{program} {rest[0]}"
    if program == "cmake" and rest and rest[0] == "--build":
        return "cmake --build"
    return program


# A person types the inner line, not the shell that a runner wraps around it.
_WRAPPER = re.compile(
    r"""(?is)^(?:"[^"\r\n]*[\\/]|[^\s"]*[\\/])?(?:pwsh|powershell|bash|zsh|sh|cmd)(?:\.exe)?"?"""
    r"""(?:\s+-(?:NoProfile|NoLogo|NonInteractive|ExecutionPolicy\s+\w+))*"""
    r"""\s+(?:-Command|-lc|-c|/c)\s+(.+)$"""
)
_MASK = "•••"
_PIECE = re.compile(r"""\s+|"[^"]*"|'[^']*'|[^\s"']+|["']""")
_SENSITIVE = re.compile(
    r"(?i)(?:key|token|secret|passw|passphrase|pwd|auth|cred|bearer|cookie|session)"
)
_ASSIGNED = re.compile(_SENSITIVE.pattern + r"[\w.-]*\s*[=:]\s*(?=\S)")
_ROOTED = re.compile(r"(?i)^(?:[A-Z]:[\\/]|/(?:[a-z]/)?(?:home|users|root)/)[^<>|*?\"']*$")
_PERSON = re.compile(r"(?i)(?:^|[\\/])(?:home|users)[\\/][^\\/]*$")


def _masked(line: str) -> str:
    """Keep the shape of a command. Values that could identify or unlock are masked."""
    # Authorization headers and unquoted values can run to the end of a line.
    assigned = _ASSIGNED.search(line)
    if assigned:
        line = line[: assigned.end()]
    result: list[str] = []
    follow = False
    for piece in _PIECE.findall(line):
        if piece.isspace():
            result.append(" ")
            continue
        quote = piece[0] if len(piece) > 1 and piece[0] in "\"'" else ""
        body = piece[1:-1] if quote else piece
        if follow:
            result.append(_MASK)
            follow = False
            continue
        if _SENSITIVE.search(body) and re.fullmatch(r"--?[\w-]{1,40}", body):
            result.append(body)
            follow = True
            continue
        if _ROOTED.match(body):
            if _PERSON.search(body):
                body, follow = _MASK, not quote
            else:
                leaf = re.split(r"[\\/]", body.rstrip("\\/"))[-1]
                body = "…/" + leaf if _safe(leaf) else _MASK
        elif quote and re.search(r"\s", body):
            body = _masked(body)
        elif not _safe(body):
            body = _MASK
        result.append(quote + body + quote)
    shown = re.sub(r"•••(?:\s*•••)+", _MASK, "".join(result) + (_MASK if assigned else ""))
    # A pattern spread across words cannot pass because its parts looked harmless.
    return shown if _safe(shown.replace(_MASK, " ").replace("…/", " ")) else _MASK


def _typed(raw: Any) -> str:
    """The line that a person would type, without the runner's own shell."""
    text = _command(raw)
    if len(text) > 65536:
        return ""
    if wrapped := _WRAPPER.match(text):
        text = wrapped[1].strip()
        try:
            inner = shlex.split(text)
        except ValueError:
            inner = []  # An unbalanced quote stays exactly as the runner wrote it.
        if len(inner) == 1:
            text = inner[0]
    return text


def _shown_command(raw: Any) -> str:
    return _shown(_typed(raw))


def _shown(text: str) -> str:
    if "-----BEGIN " in text:
        return ""
    rows = [row for line in text.splitlines() if (row := _printable(line))]
    shown = "\n".join(_masked(row[:1024]) for row in rows[:4])
    clipped = len(rows) > 4 or len(shown.encode("utf-16-le")) > 2 * _COMMAND
    if not clipped:
        return shown
    shown = shown.encode("utf-16-le")[: 2 * _COMMAND - 4].decode("utf-16-le", "ignore")
    return shown.rstrip() + " …"


def _activity(name: str, shell: str) -> str:
    if name in _SHELL:
        last = shell.split()[-1] if shell else ""
        if last in _TEST_PROGRAMS | _TEST_SUBCOMMANDS | {"unittest"}:
            return "testing"
        if last in _BUILD_PROGRAMS | _BUILD_SUBCOMMANDS | {"--build", "compileall"}:
            return "building"
        return "shell"
    for tools, phase in (
        (_WRITE, "writing"),
        (_CHECK, "testing"),
        (_BUILD, "building"),
        (_READ, "reading"),
        (_SEARCH, "searching"),
        (_DELEGATE, "delegating"),
    ):
        if name in tools:
            return phase
    return "working"


_SESSIONS = """
SELECT session_id, cwd, updated_ms, cleared_seq,
       (SELECT max(seq) FROM agent_chat_events e WHERE e.session_id=s.session_id) AS high
FROM agent_chat_sessions s WHERE surface='agent' ORDER BY updated_ms DESC, session_id LIMIT ?
"""
_TURN = """
SELECT seq, ts_ms, CASE WHEN kind='turn_started' AND length(CAST(payload AS BLOB)) < 262144
 THEN CASE WHEN json_valid(payload) THEN json_extract(payload,'$.turn_id','$.runner') END
 END AS meta
FROM agent_chat_events WHERE session_id=? AND seq>? AND kind IN ('turn_started','conversation_cleared')
ORDER BY seq DESC LIMIT 1
"""
# Project only status tokens, strict JSON types and integer exit codes. Keep
# duplicate keys visible to the receipt check and ordinary output inside SQLite.
_EVENT_FIELDS = """
SELECT seq, ts_ms, kind, CASE WHEN length(CAST(payload AS BLOB)) < 262144
 THEN CASE WHEN json_valid(payload) THEN
  CASE WHEN kind IN ('tool_call','tool_result','subagent_started','subagent_finished',
                     'runner_switched','turn_finished') AND EXISTS (
    SELECT 1 FROM json_each(payload)
    WHERE key IN ('turn_id','agent_id','call_id','name','input','diffs',
                  'parent_agent_id','runner','to_runner')
    GROUP BY key HAVING count(*)>1
  ) THEN NULL ELSE
  json_array(json_extract(payload,'$.turn_id'),json_extract(payload,'$.agent_id'),
    CASE WHEN kind IN ('tool_call','tool_result') THEN json_extract(payload,'$.call_id') END,
    CASE WHEN kind='tool_call' THEN json_extract(payload,'$.name') END,
    CASE WHEN kind='tool_result' THEN (
      SELECT json_group_array(json_array(scope,key,type,
        CASE WHEN key='status' AND type='text' THEN substr(atom,1,16)
             WHEN key IN ('exit_code','exitCode') AND type='integer' THEN atom
             WHEN key='output' AND type='text' AND NOT json_valid(atom)
               AND substr(ltrim(atom,char(9,10,13,32)),1,1)='{' THEN 'invalid' END))
      FROM (
        SELECT 0 AS scope,key,type,atom FROM json_each(payload)
        UNION ALL
        SELECT 1,key,type,atom FROM json_each(
          CASE WHEN json_valid(json_extract(payload,'$.output'))
               THEN json_extract(payload,'$.output') END)
      )
      WHERE key IN ('is_error','success','ok','status','exit_code','exitCode')
         OR (scope=0 AND key='output'))
      WHEN kind IN ('turn_finished','subagent_finished') THEN json_extract(payload,'$.status') END,
    CASE WHEN kind='runner_switched' THEN json_extract(payload,'$.to_runner') END,
    CASE WHEN kind='background_wait' THEN json_array_length(payload,'$.tasks') END,
    CASE WHEN kind='tool_call' AND shell_tool(json_extract(payload,'$.name')) THEN
      shell_label(substr(coalesce(
        json_extract(payload,'$.input.command'),json_extract(payload,'$.input.cmd'),
        json_extract(payload,'$.input.CommandLine'),json_extract(payload,'$.input.command_line'),
        json_extract(payload,'$.input.commandLine'),json_extract(payload,'$.input'),''),1,513))
    END,
    CASE WHEN kind='subagent_started' THEN json_extract(payload,'$.runner') END,
    CASE WHEN kind='subagent_started' THEN json_extract(payload,'$.parent_agent_id') END)
 END END END AS meta
"""
_EARLIER_LIFECYCLE = (
    _EVENT_FIELDS
    + """
FROM agent_chat_events WHERE session_id=? AND seq>? AND seq<=?
 AND kind IN ('subagent_started','subagent_finished','runner_switched','turn_finished')
ORDER BY seq DESC LIMIT ?
"""
)
_EVENTS = (
    _EVENT_FIELDS
    + """
 , CASE WHEN kind='tool_call' AND length(CAST(payload AS BLOB)) < 262144 AND json_valid(payload)
   THEN CASE WHEN shell_tool(json_extract(payload,'$.name')) AND json_valid(json_extract(payload,'$.input'))
     THEN (SELECT count(*) FROM json_each(json_extract(payload,'$.input'))
           WHERE key IN ('command','cmd','CommandLine','command_line','commandLine')) <= 1
     ELSE 1 END ELSE 0 END AS unambiguous_command
FROM agent_chat_events WHERE session_id=? AND seq>?
 AND kind IN ('tool_call','tool_result','turn_finished','runner_switched','background_wait',
   'assistant_text','reasoning','subagent_started','subagent_finished',
   'approval_required','approval_resolved','approval_deferred',
   'question_required','question_resolved','credential_required',
   'credential_resolved','draft_required','draft_resolved')
ORDER BY seq
"""
)

# Only a matched writing tool with an explicit positive receipt reaches this query.
# Structured result diffs take precedence over proposed input. Roster queries
# receive patch headers only. Plain tool result text never leaves SQLite.
_ITEMS = """
WITH pair AS (
 SELECT json_extract(c.payload,'$.input') AS raw_args,
        json_extract(r.payload,'$.output') AS raw_result,
        json_extract(r.payload,'$.diffs') AS direct_diffs
 FROM agent_chat_events c JOIN agent_chat_events r ON r.session_id=c.session_id
 WHERE c.session_id=:sid AND c.seq=:call AND r.seq=:receipt
), checked AS (
 SELECT CASE WHEN json_valid(raw_args) THEN raw_args
             WHEN :patch AND instr(raw_args,'*** Begin Patch')=1 THEN json_object('patch',raw_args)
             ELSE '{}' END AS args,
        CASE WHEN json_valid(raw_result) THEN raw_result ELSE '{}' END AS result,
        replace(replace(replace(replace(substr(raw_result,1,128),' ',''),char(9),''),
                    char(10),''),char(13),'') LIKE '{"diffs"%' AS mentions_diffs,
        direct_diffs FROM pair
), items AS (
 SELECT CASE
   WHEN lower(json_extract(args,'$.command')) IN ('view','read','list','show') THEN '[]'
   WHEN json_type(result,'$.success')='false' OR json_type(result,'$.ok')='false'
     OR json_type(result,'$.is_error')='true' OR lower(json_extract(result,'$.status'))
       IN ('failed','error','cancelled','canceled','stopped','denied','rejected') THEN '[]'
   WHEN direct_diffs IS NOT NULL THEN CASE WHEN json_valid(direct_diffs)
     THEN CASE WHEN json_type(direct_diffs)='array' THEN direct_diffs END END
   WHEN json_type(result,'$.diffs')='array' THEN json_extract(result,'$.diffs')
   WHEN json_type(result,'$.diffs') IS NOT NULL OR mentions_diffs THEN '[]'
   WHEN json_type(args,'$.changes')='array' THEN json_extract(args,'$.changes')
   WHEN json_type(args,'$.diffs')='array' THEN json_extract(args,'$.diffs')
   WHEN json_type(args,'$.edits')='array' THEN json_extract(args,'$.edits')
   WHEN json_type(args,'$.Edits')='array' THEN json_extract(args,'$.Edits')
   WHEN json_type(args,'$.ReplacementChunks')='array' THEN json_extract(args,'$.ReplacementChunks')
   WHEN json_type(args)='object' THEN json_array(json(args)) ELSE '[]'
 END AS entries, coalesce(json_extract(args,'$.file_path'),json_extract(args,'$.filePath'),
   json_extract(args,'$.path'),json_extract(args,'$.Path'),json_extract(args,'$.TargetFile')) AS outer_path,
   CASE WHEN (:preview OR :registered) AND (direct_diffs IS NOT NULL OR json_type(result,'$.diffs')='array')
     THEN json_extract(args,'$.file_path','$.filePath','$.path','$.Path','$.target_file',
       '$.TargetFile','$.absolute_path','$.AbsolutePath','$.file','$.filename') END AS input_paths
   FROM checked
), fields AS (
 SELECT value AS item, outer_path, input_paths, coalesce(json_extract(value,'$.patch'),
    json_extract(value,'$.diff'),json_extract(value,'$.patchText'),
    json_extract(value,'$.patch_text'),CASE WHEN :patch THEN json_extract(value,'$.input') END
 ) AS patch FROM items, json_each(entries) WHERE type='object' LIMIT 33
)
SELECT json_extract(item,'$.file_path','$.filePath','$.path','$.Path','$.target_file',
       '$.TargetFile','$.absolute_path','$.AbsolutePath','$.file','$.filename') AS paths,
 outer_path, input_paths,
 CASE WHEN :preview THEN patch ELSE patch_headers(patch) END AS patch,
 CASE WHEN :preview THEN json_extract(item,'$.oldText','$.newText','$.old_string',
   '$.new_string','$.oldString','$.newString','$.Target','$.Replacement',
   '$.TargetContent','$.ReplacementContent','$.old_str','$.new_str','$.old_text','$.new_text',
   '$.target_content','$.replacement_content','$.content','$.Content','$.FileContent',
   '$.CodeContent','$.code_content','$.file_text','$.text') END AS changes,
 json_extract(item,'$.truncated') AS clipped,
 coalesce(json_extract(item,'$.kind.type'),json_extract(item,'$.kind'),
          json_extract(item,'$.type'),'') AS action
FROM fields
"""


@dataclass(slots=True)
class _Agent:
    sid: str
    cwd: str
    uid: str
    runner: str
    updated: int
    parent: str = ""
    receipt: str = ""
    state: str = "running"
    phase: str = "thinking"
    shell: str = ""
    shell_state: str = ""
    shell_seq: int = 0
    # Keyed by starting sequence, not completion order. This transient
    # projection spans only the bounded tail and contains no terminal text.
    commands: dict[int, tuple[str, str, int, int | None]] = field(default_factory=dict)
    # Commands, reads and searches by call sequence. The text of a step is only
    # loaded for a watched desk, after the whole turn has been checked.
    steps: dict[int, tuple[str, str, int, int | None]] = field(default_factory=dict)
    limited: bool = False
    # Keyed by call sequence, inserted in receipt order. A conflicting second
    # receipt can retract the first before we publish counts or recent events.
    results: dict[int, tuple[str, str, int]] = field(default_factory=dict)
    waiting: set[str] = field(default_factory=set)
    writes: list[tuple[int, int, int, str]] = field(default_factory=list)
    # A failed or still-pending edit leaves the previous excerpt visible, but
    # invalidates any offer to transfer an entire document.
    last_write: int = 0
    last_call: str = ""
    # Sequential calls can reuse a runner ID. A local snapshot additionally
    # requires a unique active pair and the exact echoed list of destinations.
    snapshot_call: int = 0
    child: str = ""

    def row(self, files: int) -> Row:
        recent = [item for item in self.results.values() if item[2]]
        eligible = (
            command
            for command in reversed(self.commands.values())
            if command[1] != "running" or self.state in _ACTIVE
        )
        terminal = [list(command) for command in islice(eligible, _TERMINAL_ROWS)]
        terminal.reverse()
        checks = [
            outcome for phase, outcome, _ in self.results.values() if phase == "testing"
        ]
        return {
            "id": self.uid,
            "thread": hashlib.sha256(
                ("canopy/thread/" + self.sid).encode("utf-8")
            ).hexdigest(),
            "parent_id": self.parent,
            "receipt": self.receipt,
            "badge": self.uid[:6].upper(),
            "label": self.runner.removesuffix("-cli") or "Agent",
            "runner": self.runner,
            "state": self.state,
            "active": self.state in _ACTIVE,
            "updated_ms": self.updated,
            "project": _project(self.cwd),
            "activity": self.phase if self.state == "running" else self.state,
            "recent": [list(item) for item in reversed(recent[-_RECENT:])],
            "checks_passed": checks.count("done"),
            "checks_failed": checks.count("error"),
            "files": files,
            "limited": self.limited or len(self.writes) > _WRITES,
            "shell": self.shell,
            "shell_state": self.shell_state,
            "terminal": terminal,
        }


# A terminal may print arbitrary JSON and then its adapter's separate exit
# line. Keep the output in SQLite. Project only an exact final signed decimal,
# never a substring in a log message or an earlier process's return code.
_TERMINAL_EXIT = """
WITH text AS (
 SELECT CASE WHEN instr(json_extract(payload,'$.output'),char(0)) THEN char(10)||'[exit ?]'
             ELSE substr(char(10) || json_extract(payload,'$.output'),-40) END AS tail
 FROM agent_chat_events WHERE session_id=? AND seq=? AND kind='tool_result'
 AND json_type(payload,'$.output')='text'
), body AS (
 SELECT substr(tail,1,length(tail)-1) AS line, tail FROM text
 WHERE instr(tail,char(10)||'[exit ')
), digits AS (
 SELECT line,rtrim(line,'0123456789') AS prefix, tail FROM body
)
SELECT CASE WHEN substr(tail,-1)<>']' OR length(line)-length(prefix) NOT BETWEEN 1 AND 19
            THEN 'invalid'
            WHEN substr(prefix,-7)=char(10)||'[exit '
            THEN cast(substr(line,length(prefix)+1) AS INTEGER)
            WHEN substr(prefix,-8) IN (char(10)||'[exit -',char(10)||'[exit +')
            THEN cast(substr(line,length(prefix)) AS INTEGER)
            ELSE 'invalid'
       END
FROM digits
"""


def _outcome(fields: Any, *, shell=False, terminal=None) -> str:
    """A successful wrapper cannot override a failed or unfinished operation."""
    if not isinstance(fields, list):
        return "unknown"
    seen = set()
    positive = cancelled = False
    invalid = shell and terminal == "invalid"
    failed = shell and type(terminal) is int and terminal != 0
    for scope, key, kind, value in fields:
        identity = (scope, key)
        if identity in seen:
            return "unknown"
        seen.add(identity)
        if key == "output":
            if value == "invalid":
                if not shell:
                    return "unknown"
                invalid |= terminal is None
        elif key == "status":
            reported = _FINISHED.get(_text(value).lower())
            if not reported:
                return "unknown"
            cancelled |= reported == "cancelled"
            failed |= reported == "error"
        elif key in ("exit_code", "exitCode"):
            if type(value) is not int:
                return "unknown"
            failed |= value != 0
        elif kind not in ("true", "false"):
            return "unknown"
        elif key == "is_error":
            positive |= scope == 0 and kind == "false"
            failed |= kind == "true"
        else:
            failed |= kind == "false"
    if cancelled:
        return "cancelled"
    if failed:
        return "error"
    return "done" if positive and not invalid else "unknown"


def _process_exit(fields: list, trailer: int | str | None, state: str) -> int | None:
    """Only explicit, unambiguous exit codes may accompany a receipt."""
    codes = {value for _, key, _, value in fields if key in ("exitCode", "exit_code")}
    if trailer is not None:
        codes.add(trailer)
    if len(codes) != 1:
        return None
    code = codes.pop()
    if type(code) is not int or not -(2**31) <= code < 2**32:
        return None
    if state == "error" and code == 0:
        return None
    return code


def _turn_events(
    db: sqlite3.Connection, sid: str, start: int, floor: int
) -> Iterator[sqlite3.Row]:
    # A nested delegate may still be working long after its assignment left
    # the evidence tail. Bound both the sequence scan and the returned rows.
    # Only lifecycle events can cross this boundary, never old tool evidence.
    if start < floor:
        before = max(start, floor - _LIFECYCLE_WINDOW)
        lifecycle = db.execute(
            _EARLIER_LIFECYCLE, (sid, before, floor, _LIFECYCLE_LIMIT)
        ).fetchall()
        yield from reversed(lifecycle)
    yield from db.execute(_EVENTS, (sid, floor))


def _thread(db: sqlite3.Connection, session: sqlite3.Row, now: int) -> list[_Agent]:
    sid, cwd = session["session_id"], _text(session["cwd"])
    high, clear = _number(session["high"]), _number(session["cleared_seq"])
    lead = _Agent(
        sid, cwd, _key(sid), "unknown", _number(session["updated_ms"]), state="idle"
    )
    # A long agent turn may outlive thousands of events. Resolve its boundary
    # independently of the bounded observation tail or it becomes a false idle
    # seat even while fresh build and edit receipts are arriving.
    start = db.execute(_TURN, (sid, clear)).fetchone()
    meta = _decoded(start["meta"]) if start else None
    if not isinstance(meta, list) or not _text(meta[0]):
        lead.limited = bool(start) or high - clear > 2048
        return [lead]
    turn, runner = meta
    # A lead keeps its seat across turns. History needs a separate opaque
    # identity for each observed turn, including runners that reuse turn IDs.
    turn_key = _key("work", sid, turn, str(start["seq"]))
    lead.receipt = _key(turn_key, "")
    lead.runner = _runner(runner) or lead.runner
    lead.updated = _number(start["ts_ms"])
    lead.state = "running"
    actors = {"": lead}
    pending: dict[tuple[str, str], tuple[int, str, str]] = {}
    matched: dict[tuple[str, str], int] = {}
    seen: set[tuple[str, str]] = set()
    disputed: set[tuple[str, str]] = set()
    write_times: set[tuple[str, int]] = set()
    floor = max(start["seq"], high - _TAIL)
    for event in _turn_events(db, sid, start["seq"], floor):
        seq, kind, at = event["seq"], event["kind"], _number(event["ts_ms"])
        fields = _decoded(event["meta"])
        if not isinstance(fields, list):
            if kind in ("tool_call", "tool_result"):
                # An oversized or malformed event can hide an intervening edit.
                pending.clear()
                for actor in actors.values():
                    # The missing row could be a conflicting second receipt.
                    actor.commands.clear()
                    actor.steps.clear()
                    actor.writes.clear()
                    actor.snapshot_call = 0
                    actor.limited = True
                    if actor.shell_state == "running":
                        actor.shell_state = "unknown"
            continue
        (
            current,
            child,
            call,
            tool,
            status,
            target,
            tasks,
            shell,
            runner,
            parent,
        ) = fields
        if kind == "runner_switched" and current in (turn, None):
            switched = (
                actors.get(child or "")
                if child is None or isinstance(child, str)
                else None
            )
            if switched and switched.state in _ACTIVE:
                next_runner = _runner(target) or "unknown"
                if switched.runner != next_runner:
                    switched.commands.clear()
                    switched.steps.clear()
                switched.runner = next_runner
            continue
        if current == turn and kind in ("tool_call", "tool_result"):
            owner = actors.get(_text(child))
            if owner and (lead.state not in _ACTIVE or owner.state not in _ACTIVE):
                owner.last_write = 0  # Late evidence after completion.
                owner.snapshot_call = 0
        if (
            lead.state not in _ACTIVE
            or current != turn
            or (child is not None and not isinstance(child, str))
        ):
            continue
        child = child or ""
        if kind.startswith("subagent_") and not child:
            continue
        if child and child not in actors:
            # A bare tool or text event identifies its actor, not who assigned
            # the work. Only a start with an omitted parent implies the lead.
            owner = None
            if kind == "subagent_started" and (
                parent is None or isinstance(parent, str)
            ):
                owner = actors.get(parent or "")
            inherited = owner.runner if owner and runner is None else "unknown"
            actors[child] = _Agent(
                sid,
                cwd,
                _key(sid, turn, child),
                _runner(runner) or inherited,
                at,
                owner.uid if owner else "",
                receipt=_key(turn_key, child),
                child=child,
            )
        actor = actors[child]
        if actor.state not in _ACTIVE:
            continue
        actor.updated = max(actor.updated, at)
        if kind in ("tool_call", "tool_result"):
            if not _text(call):
                actor.limited = True
                actor.snapshot_call = 0
                continue
            identity = (child, call)
            if kind == "tool_call":
                matched.pop(identity, None)  # Some runners reuse IDs sequentially.
                name = _bare(tool)
                if not name or identity in pending:
                    # Concurrent reuse of one ID makes either receipt ambiguous.
                    disputed.add(identity)
                    previous = pending.get(identity)
                    if previous:
                        actor.commands.pop(previous[0], None)
                        actor.steps.pop(previous[0], None)
                    if previous and previous[0] == actor.shell_seq and actor.shell:
                        actor.shell_state = "unknown"
                    pending[identity] = (0, "", "")
                    actor.limited = True
                    actor.snapshot_call = 0
                    continue
                if name in _WRITE:
                    overlapping = any(
                        key[0] == child and value[1] in _WRITE
                        for key, value in pending.items()
                    )
                    actor.last_write = 0 if overlapping or identity in seen else seq
                    actor.snapshot_call = 0 if overlapping else seq
                    actor.last_call = call
                elif call == actor.last_call:
                    actor.last_write = 0
                    actor.snapshot_call = 0
                seen.add(identity)
                step = next((k for k, tools in _STEP_TOOLS if name in tools), "")
                if (
                    step
                    and identity not in disputed
                    and (name not in _SHELL or event["unambiguous_command"])
                    and 0 < at <= _LAST_TIME
                ):
                    actor.steps[seq] = (step, "running", at, None)
                if name in _SHELL:
                    actor.shell = _text(shell) or "Shell"
                    actor.shell_seq, actor.shell_state = seq, "running"
                    # Generic "Shell" identifies a tool, never a command.
                    if (
                        actor.shell != "Shell"
                        and identity not in disputed
                        and event["unambiguous_command"]
                        and 0 < _number(start["ts_ms"]) <= at <= _LAST_TIME
                    ):
                        actor.commands[seq] = (actor.shell, "running", at, None)
                pending[identity] = (seq, name, _activity(name, _text(shell)))
            elif identity in pending:
                started, name, phase = pending.pop(identity)
                if not started:
                    continue
                if name in _SHELL:
                    exit_row = db.execute(_TERMINAL_EXIT, (sid, seq)).fetchone()
                    trailer = exit_row[0] if exit_row else None
                    outcome = _outcome(status, shell=True, terminal=trailer)
                    command = actor.commands.get(started)
                    if command:
                        label, _, began, _ = command
                        if began <= at <= _LAST_TIME and outcome in (
                            "done",
                            "error",
                            "cancelled",
                        ):
                            actor.commands[started] = (
                                label,
                                outcome,
                                began,
                                _process_exit(status, trailer, outcome),
                            )
                        else:
                            actor.commands.pop(started)
                else:
                    trailer = None
                    outcome = _outcome(status)
                if step := actor.steps.get(started):
                    code = _process_exit(status, trailer, outcome) if name in _SHELL else None
                    actor.steps[started] = (step[0], outcome, step[2], code)
                if outcome in ("done", "error", "cancelled"):
                    actor.results[started] = (phase, outcome, at)
                    matched[identity] = started
                if actor.shell_seq == started:
                    actor.shell_state = outcome
                if name in _WRITE:
                    if (child, at) in write_times:
                        actor.last_write = 0
                        actor.snapshot_call = 0
                    write_times.add((child, at))
                    if outcome == "done":
                        actor.writes.append((started, seq, at, name))
            else:
                # An orphaned or duplicate receipt cannot identify a document.
                seen.add(identity)
                disputed.add(identity)
                if prior := matched.pop(identity, None):
                    actor.results.pop(prior)
                    actor.commands.pop(prior, None)
                    actor.steps.pop(prior, None)
                    actor.writes = [w for w in actor.writes if w[0] != prior]
                    if actor.shell_seq == prior:
                        actor.shell_state = "unknown"
                if call == actor.last_call:
                    actor.last_write = 0
                    actor.snapshot_call = 0
        elif kind in ("turn_finished", "subagent_finished"):
            actor.state = _FINISHED.get(_text(status).lower(), "idle")
        elif (
            kind.endswith(("_required", "_resolved", "_deferred"))
            or kind == "background_wait"
        ):
            reason = kind.split("_")[0]
            if kind.endswith("_required") or (kind == "background_wait" and tasks):
                actor.waiting.add(reason)
            else:
                actor.waiting.discard(reason)
            actor.state = "waiting" if actor.waiting else "running"
    lead.updated = max(a.updated for a in actors.values())
    # In a nested team a direct parent's own last event can be much older
    # than a delegate's live work. Propagate freshness up known relationships.
    by_id = {a.uid: a for a in actors.values()}
    for actor in reversed(actors.values()):
        owner = by_id.get(actor.parent)
        if owner and owner.state in _ACTIVE:
            owner.updated = max(owner.updated, actor.updated)
    for actor in actors.values():
        actor.limited |= floor > start["seq"]
        if lead.state not in _OBSERVABLE:
            actor.last_write = 0
            actor.snapshot_call = 0
        if actor.state in _ACTIVE and (
            lead.state not in _ACTIVE or now - actor.updated > _STALE_MS
        ):
            actor.state = "stale"
        if actor.state not in _ACTIVE and actor.shell_state == "running":
            actor.shell_state = "unknown"
    # Text events cannot stop a tool. A live direct delegate is the fallback
    # when its parent has no outstanding tool of its own. Calls remain in
    # insertion order, so the newest unambiguous one wins for each actor.
    parents = {a.parent for a in actors.values() if a.state in _ACTIVE and a.parent}
    for actor in actors.values():
        if actor.uid in parents:
            actor.phase = "delegating"
    for (child, _), (started, _, phase) in pending.items():
        if started:
            actors[child].phase = phase
    lead.updated = max(lead.updated, _number(session["updated_ms"]))
    return list(actors.values())


def _headers(patch: Any) -> str:
    """Reduce a patch to file markers before returning a roster query."""
    return "\n".join(match[0] for match in islice(_HEADER.finditer(_text(patch)), 33))


def _printable(raw: str) -> str:
    if raw.isprintable():
        return raw.rstrip()
    return "".join(
        c for c in _ANSI.sub("", raw).expandtabs(4) if c.isprintable()
    ).rstrip()


def _private_block(text: str) -> bool:
    # A changed line can sit inside a sensitive multiline value whose opening
    # line is unchanged. Check before discarding context or clipping a snippet.
    for line in text.splitlines():
        if len(line) > 4096:
            return True
        clean = _printable(line)
        prefix = clean
        if "#" in clean or "//" in clean:
            prefix = re.split(r"\s+(?:#|//)", clean, maxsplit=1)[0].rstrip()
        if "-----BEGIN " in clean or (
            prefix.endswith(("=", ":", "(", "[", "{", "\\", "`", '"""', "'''"))
            and not _safe(clean)
        ):
            return True
    return False


def _screen_line(line: str) -> str:
    # The native renderer's limit counts UTF-16 code units. A split pair or
    # oversized row would suppress the entire excerpt at the monitor boundary.
    if line.isascii():
        return line[:_WIDTH]
    return line.encode("utf-16-le")[: 2 * _WIDTH].decode("utf-16-le", errors="ignore")


def _clean(
    lines: list[tuple[str, int]], clipped: bool
) -> tuple[list[str], bool, list[int]]:
    result: list[str] = []
    positions: list[int] = []
    for raw, position in lines:
        if len(result) == _LINES:
            clipped = True
            break
        line = _printable(raw)
        if not line:
            continue
        if not _safe(line):
            clipped = True
            continue
        visible = _screen_line(line)
        clipped |= visible != line
        result.append(visible)
        positions.append(position)
    return result, clipped, positions


_HUNK = re.compile(
    r"^@@ -([0-9]{1,7})(?:,([0-9]{1,7}))? \+([0-9]{1,7})(?:,([0-9]{1,7}))? @@"
    r"(?:[ \t][^\r\n]*)?\r?$",
    re.M,
)


def _hunk_positions(
    rows: list[str], start: int, header: re.Match[str]
) -> dict[int, int]:
    """Map patch rows to the old or new file, only for a complete unified hunk."""
    old, removed, new, added = (int(value) for value in header.groups("1"))
    end_old, end_new = old + removed, new + added
    if (
        (removed and not old)
        or (added and not new)
        or max(end_old, end_new) > 10_000_000
    ):
        return {}
    positions = {}
    for index in range(start + 1, len(rows)):
        row = rows[index]
        if row == r"\ No newline at end of file":
            continue
        # A following file's old header precedes the next +++ file marker.
        if old == end_old and new == end_new and row.startswith("--- "):
            break
        if row.startswith("-"):
            positions[index] = old
            old += 1
        elif row.startswith("+"):
            positions[index] = new
            new += 1
        elif row.startswith(" "):
            old += 1
            new += 1
        else:
            break
        if old > end_old or new > end_new:
            return {}
    return positions if old == end_old and new == end_new else {}


def _diff(patch: str) -> list[tuple[str, int]]:
    # Compute coordinates before filtering context, clipped or private lines.
    # An unanchored edit still has content, but no absolute line numbers.
    rows = patch.splitlines()
    result = []
    positions = {}
    last = {"+": 0, "-": 0}
    ordered = True
    for i, line in enumerate(rows):
        if line.startswith("@@"):
            header = _HUNK.fullmatch(line)
            positions = _hunk_positions(rows, i, header) if header else {}
        elif line.startswith(("+", "-")) and not line.startswith(("+++ ", "--- ")):
            number = positions.get(i, 0)
            if number:
                # Contradictory hunks cannot describe one revision. Apply the
                # same independent left/right ordering rule as the renderer.
                ordered &= number > last[line[0]]
                last[line[0]] = number
            result.append((line, number))
    return result if ordered else [(line, 0) for line, _ in result]


def _changed(fields: Any) -> tuple[str, list[str]]:
    values = _decoded(fields)
    if not isinstance(values, list):
        return "code", []
    for i in range(0, 16, 2):
        old, new = values[i : i + 2]
        if isinstance(old, str) and isinstance(new, str):
            if _private_block(old) or _private_block(new):
                return "diff", []
            before, after = old.splitlines(), new.splitlines()
            if len(before) * len(after) > 500_000:
                return "diff", []
            diff = difflib.unified_diff(before, after, n=0, lineterm="")
            return "diff", [
                s
                for s in diff
                if s.startswith(("+", "-")) and not s.startswith(("+++ ", "--- "))
            ]
    for value in values[16:]:
        if isinstance(value, str) and not _private_block(value):
            return "code", value.splitlines()
    return "code", []


@dataclass(frozen=True, slots=True)
class _Offer:
    receipt: str
    at_ms: int
    fingerprint: bytes
    storage: bytes = field(default=b"", compare=False)


@dataclass(slots=True)
class _Selection:
    """One read transaction. Only opaque offers survive a frame projection."""

    now: int
    prior: dict[str, _Offer]
    wanted: _Offer | None = None
    offers: dict[str, _Offer] = field(default_factory=dict)
    result: tuple[str, bytes] | None = None
    latest: dict[str, int] = field(default_factory=dict)
    claims: dict[str, tuple[str, int]] = field(default_factory=dict)
    capture: _Capture | None = None

    def observe(self, actor: _Agent, relative: str, receipt: int) -> str:
        # A sibling in this turn can overwrite a selected actor's document.
        # Reuse the roster's path-only projection, including deletions.
        key = _key(actor.sid, relative.lower() if actor.cwd[1:2] == ":" else relative)
        self.latest[key] = max(receipt, self.latest.get(key, 0))
        return key

    def finish(self, excerpts: dict[str, Row]) -> None:
        for uid, (key, seq) in self.claims.items():
            if self.latest[key] != seq:
                if self.offers.pop(uid) == self.wanted:
                    self.result = None
                if excerpts[uid].pop("artifact") == "obj":
                    del excerpts[uid]

    def offer(
        self,
        db: sqlite3.Connection,
        actor: _Agent,
        params: dict,
        relative: str,
        suffix: str,
        at: int,
    ) -> str:
        if (
            actor.last_write != params["call"]
            or actor.state not in _OBSERVABLE
            or actor.limited
            or len(actor.writes) > _WRITES
            or at <= 0
            or not 0 <= self.now - at <= _STALE_MS
        ):
            return ""
        root = _absolute(actor.cwd.removesuffix("/").removesuffix("\\"))
        parts = root.split("/")[1:]
        if (
            not _project(root)
            or len(parts) < 2
            or any(part.startswith(".") for part in parts)
            or parts[-1].lower()
            in {"desktop", "downloads", "documents", "pictures", "appdata"}
            or (parts[0].lower() in {"users", "home", "root"} and len(parts) <= 2)
        ):
            return ""
        target = _absolute(root + "/" + relative)

        def matches(name: str) -> bool:
            if not target or _relative(name, actor.cwd) != relative:
                return False
            if root.startswith("/") and "\\" in name:
                return False
            return name.replace("\\", "/") == relative or _absolute(name) == target

        kind = "obj" if suffix == ".obj" else "html"
        identity = _key(
            target,
            actor.last_call,
            params["tool"],
            str(params["call"]),
            str(params["receipt"]),
        )
        prior = self.prior.get(actor.uid)
        check = artifacts.BodyCheck()
        if not self.wanted and prior and (prior.receipt, prior.at_ms) == (actor.receipt, at):
            check.previous = prior.storage
        text = artifacts.source(db, params, matches, check)
        if check.unchanged and prior:
            self.offers[actor.uid] = prior
            return kind
        if not text:
            return ""
        body = text.encode("utf-8")
        fingerprint = hashlib.sha256(identity.encode("ascii") + body).digest()
        offer = _Offer(actor.receipt, at, fingerprint, check.stamp)
        if (
            prior
            and (prior.receipt, prior.at_ms) == (actor.receipt, at)
            and prior != offer
        ):
            # A rewritten event cannot silently replace a displayed document
            # under the same public button identity, even on a later poll.
            self.offers[actor.uid] = _Offer(actor.receipt, at, b"")
            return ""
        # A click always rereads and filters the exact document, even on a cache hit.
        if (self.wanted or prior != offer) and not artifacts.suitable(
            kind, text, _safe
        ):
            return ""
        self.offers[actor.uid] = offer
        if self.wanted == offer:
            self.result = (kind, body)
        return kind


def _edit_kind(tool: str, action: str, marker, patch: str) -> str:
    directive = marker[0] if marker else ""
    if (
        action.lower() in {"create", "add", "new", "created"}
        or tool == "createfile"
        or directive.startswith("*** Add File:")
        or patch.startswith("--- /dev/null\n")
    ):
        return "create"
    if (
        action.lower() in {"edit", "update", "modified", "modify", "replace"}
        or directive.startswith("*** Update File:")
        or patch
        or tool in {"edit", "editfile", "replace", "multiedit", "strreplace", "acpedit"}
    ):
        return "edit"
    return "write"


def confirmed_paths(db, sid, call, receipt):
    """Some adapters commit a list of name-only changes and an exact result."""
    row = db.execute(
        """
        SELECT c.ts_ms, json_extract(c.payload,'$.input'),
               (SELECT cwd FROM agent_chat_sessions WHERE session_id=c.session_id)
        FROM agent_chat_events c JOIN agent_chat_events r ON r.session_id=c.session_id
        WHERE c.session_id=? AND c.seq=? AND r.seq=? AND c.kind='tool_call' AND r.kind='tool_result'
          AND json_type(r.payload,'$.is_error')='false'
          AND c.ts_ms>0 AND c.ts_ms<=r.ts_ms
          AND json_type(c.payload,'$.input')='object'
          AND json_type(c.payload,'$.input.changes')='array'
          AND json_array_length(c.payload,'$.input.changes') BETWEEN 1 AND 32
          AND json_type(r.payload,'$.output')='text'
          AND json_type(r.payload,'$.diffs') IS NULL
          AND length(c.payload)<65536 AND length(r.payload)<65536
          AND NOT EXISTS (SELECT 1 FROM json_each(c.payload,'$.input') WHERE key<>'changes')
          AND json_extract(r.payload,'$.output')=(
              SELECT group_concat(part, char(10)) FROM (
                  SELECT CASE WHEN type='object' THEN
                    json_extract(value,'$.kind') || ': ' || json_extract(value,'$.path')
                  END AS part FROM json_each(c.payload,'$.input.changes') ORDER BY key
              )
          )
          AND NOT EXISTS (
              SELECT 1 FROM (SELECT 0 AS side,key FROM json_each(c.payload)
                             UNION ALL SELECT 1,key FROM json_each(r.payload))
              GROUP BY side,key HAVING count(*)>1
          )
          AND NOT EXISTS (
              SELECT 1 FROM (SELECT key,type FROM json_each(c.payload)
                             UNION ALL SELECT key,type FROM json_each(r.payload))
              WHERE lower(replace(key,'_','')) IN
                 ('truncated','istruncated','clipped','isclipped','partial','incomplete','error',
                  'cancelled','canceled','aborted','dryrun','preview','proposed',
                  'inputtruncated','outputtruncated')
                AND type NOT IN ('false','null')
          )""",
        (sid, call, receipt),
    ).fetchone()
    if not row:
        return None
    try:
        invocation = json.loads(row[1], object_pairs_hook=artifacts._unique)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(invocation, dict) or set(invocation) != {"changes"}:
        return None
    changes = invocation["changes"]
    if not isinstance(changes, list) or not 1 <= len(changes) <= 32:
        return None
    ops = {}
    targets = set()
    for entry in changes:
        if not isinstance(entry, dict) or set(entry) != {"kind", "path"}:
            return None
        p, k = entry["path"], entry["kind"]
        if (
            k not in ("add", "update", "delete")
            or not isinstance(p, str)
            or not p.isprintable()
            or p in ops
        ):
            return None
        # A delete and an add using two spellings of the same destination
        # cannot establish which bytes the receipt actually confirmed.
        target = _reported_path(p, _text(row[2]))
        if target and target in targets:
            return None
        targets.add(target)
        ops[p] = k
    return _number(row[0]), ops


def _reported_path(name: str, cwd: str) -> str:
    if cwd[1:2] == ":":
        name = name.replace("\\", "/")
    return _absolute(name) or _absolute(
        cwd.rstrip("/\\") + "/" + name.removeprefix("./")
    )


def confirmed_location(path: str, cwd: str, permitted: tuple[str, ...]):
    """Resolve a corroborated project output only against registered roots."""
    target = _absolute(path)
    if not target:
        relative = _relative(path, cwd)
        if not relative or (cwd.startswith("/") and "\\" in path):
            return None
        target = _absolute(cwd.rstrip("/\\") + "/" + relative)
    if not target:
        return None
    match = [root for root in permitted if target.startswith(root + "/")]
    if len(match) != 1:
        return None
    root = match[0]
    relative = _relative(path, root) if _absolute(path) else _relative(target, root)
    if not relative or not _project(root) or not Path(root).is_absolute():
        return None
    return Path(root), relative


_NEIGHBORS = """
SELECT seq,ts_ms,kind,
 CASE WHEN length(CAST(payload AS BLOB))<262144 AND json_valid(payload)
      THEN json_extract(payload,'$.turn_id','$.agent_id','$.call_id','$.name')
 END AS meta
FROM agent_chat_events
WHERE session_id=? AND seq>? AND seq<=? AND kind IN ('tool_call','tool_result')
ORDER BY seq
"""


def _tail_gap(db, session, started):
    """A peer may have overwritten the output just before its visible tail."""
    floor = _number(session["high"]) - _TAIL
    clear = _number(session["cleared_seq"])
    if floor <= clear:
        return False
    boundary = db.execute(
        "SELECT ts_ms FROM agent_chat_events WHERE session_id=? AND seq>? AND seq<=? "
        "ORDER BY seq DESC LIMIT 1",
        (session["session_id"], clear, floor),
    ).fetchone()
    return bool(boundary and _number(boundary[0]) >= started)


def _write_pairs(db, session):
    """Include pending, interrupted and completed work, even off-screen."""
    high = _number(session["high"])
    floor = max(_number(session["cleared_seq"]), high - _TAIL)
    sid = session["session_id"]
    pending = {}
    for row in db.execute(_NEIGHBORS, (sid, floor, high)):
        fields = _decoded(row["meta"])
        if not isinstance(fields, list):
            yield None, row, "", ""
            continue
        turn, child, identifier, name = fields
        if (
            not _text(turn)
            or not _text(identifier)
            or (child is not None and not isinstance(child, str))
        ):
            yield None, row, "", ""
            continue
        key = (turn, child or "", identifier)
        if row["kind"] == "tool_call":
            tool = _bare(name)
            pending.setdefault(key, []).append((row, tool))
        else:
            calls = pending.pop(key, ())
            if not calls:
                # The matching write could precede this session's bounded
                # tail. Do not assign a fresh file to an older visible actor.
                yield None, row, "", ""
            for call, tool in calls:
                if tool in _WRITE:
                    yield (
                        call,
                        row,
                        tool,
                        _key(sid, turn, child) if child else _key(sid),
                    )
    for (turn, child, _), calls in pending.items():
        for call, tool in calls:
            if tool in _WRITE:
                yield call, None, tool, _key(sid, turn, child) if child else _key(sid)


def _mentions(db, session, call, receipt, tool, target):
    """Compare names only. Check both the requested and returned destinations."""
    cwd = _text(session["cwd"]).rstrip("/\\")
    for other in (call, receipt):
        if other is None:
            continue
        params = dict(
            sid=session["session_id"],
            call=call["seq"],
            receipt=other["seq"],
            preview=False,
            registered=False,
            tool=tool,
            patch=tool in {"patch", "applypatch", "applydiff"},
        )
        for index, item in enumerate(db.execute(_ITEMS, params)):
            if index >= 32:
                return True  # An incomplete projection cannot rule out a collision.
            paths = [*(_decoded(item["paths"]) or []), item["outer_path"]]
            markers = list(_HEADER.finditer(_text(item["patch"])))
            if len(markers) > 32:
                return True
            paths.extend(m[1] for m in markers)
            for name in paths:
                if not _text(name):
                    continue
                if _reported_path(name, cwd) == target:
                    return True
    return False


@dataclass(slots=True)
class _Capture:
    """Short-lived cross-session write checks, independent of artifact offers."""

    now: int
    windows: dict[tuple[str, str, str], LineWindow]
    sessions: list[sqlite3.Row] = field(default_factory=list)
    selected: set[tuple[str, str]] = field(default_factory=set)
    overflow: int = 0

    def ownership(self, db, actor, target, call, receipt, started, previous):
        # Sibling sequence numbers are strictly ordered inside a thread.
        # Across local sessions, overlapping clocks are ambiguous. A stale
        # roster cache cannot authorize a snapshot from somebody else's edit.
        reset = matched = False
        if self.overflow and self.overflow >= started - 2500:
            return False, True
        for session in self.sessions:
            sid = session["session_id"]
            same = sid == actor.sid
            cutoff = previous.at_ms if previous else started
            if not same and _number(session["updated_ms"]) < cutoff - 2500:
                continue
            if not same and _tail_gap(db, session, started):
                return False, True
            for begin, end, tool, owner in _write_pairs(db, session):
                if same and begin and begin["seq"] == call:
                    if not end or end["seq"] != receipt:
                        return False, True
                    matched = True
                    continue
                if end:
                    newer = (
                        end["seq"] > call if same else _number(end["ts_ms"]) >= started
                    )
                    if not newer:
                        if not previous or reset:
                            continue
                        if same:
                            if end["seq"] <= previous.sequence:
                                continue
                            if owner == actor.uid:
                                continue
                        elif _number(end["ts_ms"]) < cutoff:
                            continue
                else:
                    newer = True
                if not begin or _mentions(db, session, begin, end, tool, target):
                    if newer:
                        return False, True
                    reset = True
        return matched, reset

    def project(self, db, actor, local, call, receipt, started, at):
        if (
            actor.snapshot_call != call
            or actor.state not in _OBSERVABLE
            or not 0 < started <= at <= self.now
            or self.now - at > _STALE_MS
        ):
            return None
        target = _absolute(str(local[0] / local[1]))
        if not target:
            return None
        key = (actor.uid, actor.receipt, _key(target))
        previous = self.windows.get(key)
        allowed, reset = self.ownership(
            db, actor, target, call, receipt, started, previous
        )
        if reset:
            previous = None
            self.windows.pop(key, None)
        if not allowed:
            return None
        raw = read_local(*local, 524288, since=max(1, started - 2500), until=at + 250)
        if not raw or b"\0" in raw:
            return None
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return None  # Non-text exports never reach a desk.
        if _private_block(text):
            return None
        rows = text.splitlines()
        if len(rows) > 16384:
            return None
        clipped = False
        for i, raw_line in enumerate(rows):
            line = _printable(raw_line)
            # A matching full, short visible row has already passed _safe in
            # this exact actor, turn and document. Check every new or clipped
            # row in full. The multiline private-block pass still runs above.
            if (
                line
                and not (
                    previous
                    and line.isascii()
                    and len(line) < _WIDTH
                    and previous.matches(i, line)
                )
                and not _safe(line)
            ):
                line = ""
                clipped = True
            rows[i] = _screen_line(line)
            clipped |= rows[i] != line
        window = LineWindow.observe(previous, rows, receipt, at, _LINES)
        self.windows.pop(key, None)
        self.windows[key] = window
        if len(self.windows) > 8:
            self.windows.pop(next(iter(self.windows)))
        first = window.first
        visible = rows[first : first + _LINES]
        if window.marks is None or not any(visible):
            return None
        # Spend the same source budget on context when rows are short.
        # The 26-row viewport always contains the entire compact selection.
        # A filtered or clipped file stays on the narrow, verified window.
        if not clipped and len(rows) > _LINES:
            ahead = 7 if window.end > window.start else 0
            start = max(0, min(first - ahead, len(rows) - _EDITOR_ROWS))
            context = rows[start : start + _EDITOR_ROWS]
            if len("\n".join(context).encode("utf-16-le")) <= 2 * _LINES * _WIDTH:
                first, visible = start, context
        data = {
            "snapshot": True,
            "offset": first + 1,
            "encoding": "utf8-bom" if raw.startswith(codecs.BOM_UTF8) else "utf8",
        }
        # Identify line endings on the verified file, before clipping. A single
        # line without a terminator or mixed separators has no certain label.
        if "\n" in text and not re.search(r"[\v\f\x1c-\x1e\x85\u2028\u2029]", text):
            if "\r" not in text:
                data["eol"] = "lf"
            elif text.count("\r\n") == text.count("\r") == text.count("\n"):
                data["eol"] = "crlf"
        if window.end > window.start:
            data.update(
                observed_change=True,
                change_start=window.start + window.first - first,
                change_end=window.end + window.first - first,
            )
        return visible, clipped or len(rows) > len(visible), data


def _evidence(
    db: sqlite3.Connection,
    actor: _Agent,
    selected: bool,
    workspaces: tuple[str, ...] = (),
    registered: tuple[str, ...] = (),
    selection: _Selection | None = None,
    permitted: tuple[str, ...] = (),
    capture: _Capture | None = None,
) -> tuple[int, Row | None]:
    files: set[str] = set()
    excerpt: Row | None = None
    tabs: list[str] = []
    for call, receipt, at, tool in actor.writes[-_WRITES:]:
        # Only the latest successful write may supply an excerpt. Never fall
        # back to older code if this write is a deletion, private or unavailable.
        preview = selected and receipt == actor.writes[-1][1]
        confirmed = (
            confirmed_paths(db, actor.sid, call, receipt)
            if permitted and tool in {"edit", "filechange"}
            else None
        )
        params = dict(
            sid=actor.sid,
            call=call,
            receipt=receipt,
            preview=preview,
            tool=tool,
            registered=bool(registered),
            patch=tool in {"patch", "applypatch", "applydiff"},
        )
        for index, item in enumerate(db.execute(_ITEMS, params)):
            if index >= 32:
                actor.limited = True
                break
            paths = _decoded(item["paths"])
            names = [name for name in paths if _text(name)]
            path = names[0] if names else item["outer_path"] or ""
            if (
                len(names) > 1
                and len({_relative(name, actor.cwd) for name in names}) != 1
            ):
                continue  # Conflicting paths cannot identify one source file.
            patch = _text(item["patch"])
            markers = list(islice(_HEADER.finditer(patch), 33))
            actor.limited |= len(markers) > 32
            trusted = ""
            if (
                (preview or registered)
                and (workspaces or registered)
                and item["input_paths"]
                and not _relative(path, actor.cwd)
            ):
                trusted = _confirmed_root(
                    actor.cwd,
                    tuple(set(workspaces).union(registered)),
                    names,
                    item["input_paths"],
                    markers,
                )
            if trusted and patch and not markers:
                continue  # An external patch must name its destination in its header.
            scope = trusted or actor.cwd
            for i, marker in enumerate(markers[:32] or [None]):
                local = None
                if (
                    confirmed
                    and not marker
                    and path in confirmed[1]
                    and confirmed[1][path] != "delete"
                ):
                    local = confirmed_location(path, actor.cwd, permitted)
                relative = _relative(marker[1] if marker else path, scope)
                if not relative and local:
                    relative = local[1]
                if not relative or (
                    marker and path and _relative(path, scope) != relative
                ):
                    continue
                if not trusted or trusted in registered:
                    # Only registered sibling worktrees for this exact local
                    # project count, alongside the session directory.
                    files.add(relative)
                file = PurePosixPath(relative)
                suffix = file.suffix.lower()
                if selected and suffix in _CODE and not _PRIVATE_FILE.search(file.name):
                    if file.name in tabs:
                        tabs.remove(file.name)
                    if (
                        _text(item["action"]).lower() not in ("delete", "remove")
                        and not tool.startswith(("delete", "remove"))
                        and not (marker and marker[0].startswith("*** Delete File:"))
                    ):
                        tabs.append(file.name)
                target = ""
                if selection and not trusted and suffix in _TRANSFERABLE:
                    target = selection.observe(actor, relative, receipt)
                if not preview or excerpt is not None:
                    continue
                if suffix not in _CODE and suffix != ".obj":
                    continue
                if (
                    tool.startswith(("delete", "remove"))
                    or _text(item["action"]).lower() in ("delete", "remove")
                    or (marker and marker[0].startswith("*** Delete File:"))
                ):
                    continue
                snapshot = None
                if patch:
                    if marker and marker[0].startswith("+++ "):
                        # A rename may move sensitive content under an innocuous name.
                        prefix = patch[: marker.start()].rstrip("\r\n")
                        old = prefix.rsplit("\n", 1)[-1]
                        if old.startswith("--- ") and old != "--- /dev/null":
                            prior = old[4:].removeprefix("a/")
                            if trusted and _absolute(prior) != _absolute(path):
                                continue
                            if _relative(prior, scope) != relative:
                                continue
                    end = markers[i + 1].start() if i + 1 < len(markers) else len(patch)
                    block = patch[marker.end() if marker else 0 : end]
                    if _private_block(block):
                        continue
                    kind, lines = "diff", _diff(block)
                else:
                    kind, snippets = _changed(item["changes"])
                    lines = [(line, 0) for line in snippets]
                    if (
                        not lines
                        and confirmed
                        and local
                        and suffix in _CODE
                        and capture
                    ):
                        snapshot = capture.project(
                            db, actor, local, call, receipt, confirmed[0], at
                        )
                    if trusted and kind != "diff":
                        continue  # A loose result text field is not an edit receipt.
                clipped = bool(item["clipped"])
                if suffix == ".obj":
                    # The new geometry excerpt never shows free-form comments,
                    # object labels or removed lines from an earlier version.
                    geometry = [
                        (line.partition("#")[0], position)
                        for line, position in lines
                        if re.match(r"^\+?[ \t]*(?:v[nt]?|f)\s", line)
                    ]
                    clipped |= geometry != lines
                    lines = geometry
                if snapshot:
                    safe, truncated, window = snapshot
                    kind = "code"
                else:
                    safe, truncated, positions = _clean(lines, clipped)
                if safe:
                    artifact = ""
                    if (
                        selection
                        and target
                        and not snapshot
                        and len(markers) <= 1
                        and not item["clipped"]
                    ):
                        artifact = selection.offer(
                            db, actor, params, relative, suffix, at
                        )
                    if suffix == ".obj" and not artifact:
                        continue
                    excerpt = {
                        "agent_id": actor.uid,
                        "name": file.name,
                        "at_ms": at,
                        "kind": kind,
                        "lines": safe,
                        "truncated": truncated,
                        "op": _edit_kind(tool, _text(item["action"]), marker, patch),
                        "revision": _key(actor.receipt, str(receipt), file.name),
                    }
                    if snapshot:
                        excerpt.update(window)
                    elif any(positions):
                        excerpt["positions"] = positions
                    if patch and (header := _HUNK.search(block)):
                        excerpt["offset"] = max(1, int(header[3]))
                    if artifact and selection:
                        excerpt["artifact"] = artifact
                        selection.claims[actor.uid] = (target, receipt)
    if excerpt:
        excerpt["paths"] = [
            excerpt["name"],
            *[p for p in reversed(tabs) if p != excerpt["name"]][:7],
        ]
    return len(files), excerpt


def _step_rows(
    bench: Workbench, cwd: str, step: tuple[int, str, str, int, int | None], raw: str
) -> list[list[Any]]:
    """One recorded call as a person would do it: write code, then run it."""
    seq, kind, state, at, code = step
    args = _decoded(raw)
    if kind == "code":
        sheet = edited(bench, args, raw, cwd, state == "done")
        return [[seq, kind, state, at, None, sheet["name"], sheet]] if sheet else []
    args = args if isinstance(args, dict) else {}
    if kind == "find":
        value = next((args[k] for k in _FIND_KEYS if _text(args.get(k))), "")
        text, sheet = _masked(_printable(value)[:4096])[:80], None
    elif kind == "open":
        value = next((args[k] for k in _PATH_KEYS if _text(args.get(k))), "")
        first = next((_number(args[k]) for k in _LINE_KEYS if k in args), 1)
        text, sheet = file_name(value), bench.opened(value, cwd, max(0, first - 1))
    else:
        text, sheet = _typed(raw), None
        if found := script(text):
            name, body, text = found
            if name == "patch":
                sheet = bench.patched(body, cwd)
            else:
                sheet = bench.written(name, cwd, "write", body)
            rows = [[seq, "code", state, at, None, sheet["name"], sheet]] if sheet else []
            text = _shown(text)
            return rows + ([[seq, kind, state, at, code, text, None]] if text.strip(" •…") else [])
        if look := reading(text):
            sheet = bench.opened(look[0], cwd, look[1])
        text = _shown(text)
    return [[seq, kind, state, at, code, text, sheet]] if text.strip(" •…") else []


_INPUT = """
SELECT json_extract(payload,'$.input') FROM agent_chat_events
WHERE session_id=? AND seq=? AND length(CAST(payload AS BLOB)) < 262144
"""
_EARLIER_CALLS = """
SELECT seq, ts_ms, json_extract(payload,'$.name'), json_extract(payload,'$.input'),
 json_extract(payload,'$.call_id')
FROM agent_chat_events WHERE session_id=? AND seq>? AND seq<? AND kind='tool_call'
 AND length(CAST(payload AS BLOB)) < 262144 AND json_valid(payload)
 AND coalesce(json_extract(payload,'$.agent_id'),'')=?
ORDER BY seq DESC
"""
_EARLIER_RECEIPT = """
SELECT json_type(payload,'$.is_error') FROM agent_chat_events
WHERE session_id=? AND seq>? AND kind='tool_result' AND json_valid(payload)
 AND json_extract(payload,'$.call_id')=? ORDER BY seq LIMIT 1
"""


def _work(db: sqlite3.Connection, actor: _Agent, bench: Workbench) -> list[list[Any]]:
    """The latest steps of one watched desk, oldest first, ready to be typed."""
    result: list[list[Any]] = []
    sheets = {"code": 0, "view": 0}
    for seq, (kind, state, at, code) in reversed(actor.steps.items()):
        if state == "running" and actor.state not in _ACTIVE:
            state = "unknown"
        if kind == "code" and state not in ("running", "done"):
            continue

        def build(step=(seq, kind, state, at, code)):
            row = db.execute(_INPUT, (actor.sid, step[0])).fetchone()
            return _step_rows(bench, actor.cwd, step, _text(row[0]) if row else "")

        for row in reversed(bench.cached((actor.sid, seq, state), build)):
            share = "code" if row[1] == "code" else "view"
            if row[6]:
                sheets[share] += 1
                if sheets[share] > _SHEETS:
                    if share == "code":
                        continue
                    row = [*row[:6], None]
            result.append(row)
        if len(result) >= _STEPS:
            break
    result = result[: _STEPS + 1][::-1]
    if not any(row[1] == "code" for row in result):
        first = min(actor.steps, default=1 << 60)
        if earlier := _earlier_code(db, actor, bench, first):
            result.insert(0, earlier)
    return result


def _earlier_code(
    db: sqlite3.Connection, actor: _Agent, bench: Workbench, before: int
) -> list[Any] | None:
    """The code that was last open at this desk, from before the visible steps."""
    checked, found = bench.history.get(actor.uid, (0, None))
    high = db.execute(
        "SELECT max(seq) FROM agent_chat_events WHERE session_id=?", (actor.sid,)
    ).fetchone()[0]
    before = min(before, _number(high) + 1)
    floor = max(checked, before - _LOOKBACK)
    if before - 1 > floor:
        for seq, at, tool, raw, call in db.execute(
            _EARLIER_CALLS, (actor.sid, floor, before, actor.child)
        ):
            name = _bare(tool)
            kind = "code" if name in _WRITE else "command" if name in _SHELL else ""
            if not kind or (kind == "command" and not ("<<" in _text(raw) or "@'" in _text(raw))):
                continue
            rows = _step_rows(bench, actor.cwd, (seq, kind, "done", _number(at), None), _text(raw))
            code = next((row for row in rows if row[1] == "code"), None)
            if code and kind == "code":
                receipt = db.execute(_EARLIER_RECEIPT, (actor.sid, seq, call)).fetchone()
                if not receipt or receipt[0] != "false":
                    continue
            if code:
                found = code
                break
        bench.history[actor.uid] = (before - 1, found)
    return found


@dataclass(slots=True)
class _RosterCache:
    until: int
    rows: list[Row]


def _copy_row(row: Row) -> Row:
    # Callers may trim or replace individual events to fit a transport budget.
    return {
        **row,
        "recent": [item.copy() for item in row["recent"]],
        "terminal": [item.copy() for item in row["terminal"]],
    }


class StudioFeed:
    """Project the most recently updated coding conversations."""

    def __init__(
        self,
        data: Path,
        workspaces: list[Path] | None = None,
        *,
        linked: dict[Path, list[Path]] | None = None,
    ):
        self._chat = Path(data).absolute() / "agent_chat.db"
        self._workspaces = _workspace_roots(workspaces)
        self._linked = {
            _absolute(str(root)): _workspace_roots(paths)
            for root, paths in (linked or {}).items()
            if _absolute(str(root))
        }
        self._metadata: dict[str, _RosterCache] = {}
        self._offers: dict[str, _Offer] = {}
        self._windows: dict[tuple[str, str, str], LineWindow] = {}
        self._window_lock = threading.Lock()
        self._bench = Workbench()

    def same_scope(self, other: StudioFeed | None) -> bool:
        """A routine registration refresh may reuse only identical read scopes."""
        return (
            isinstance(other, StudioFeed)
            and self._chat == other._chat
            and self._workspaces == other._workspaces
            and self._linked == other._linked
        )

    def forget_windows(self) -> None:
        """Immediately revoke history, including a read still in flight."""
        with self._window_lock:
            self._windows = {}
            self._bench = Workbench()

    def _project(
        self, db: sqlite3.Connection, selected: set[str], selection: _Selection
    ) -> Row:
        # A cache entry contains only public roster fields, never session IDs,
        # full paths, event bodies or code. A selected session is always read
        # again inside this transaction, even if its sequence is unchanged.
        now = selection.now
        bench = self._bench
        prior = self._metadata
        fresh: dict[str, _RosterCache] = {}
        candidates: list[tuple[Row, str, _Agent | None]] = []
        counts: dict[str, int] = {}
        query = _SESSIONS
        if selected or self._workspaces or self._linked:
            columns = {
                row["name"]
                for row in db.execute("PRAGMA table_info(agent_chat_sessions)")
            }
            # Older stores predate remote workspaces and have neither column.
            remote = [
                f"coalesce({field}, '') <> ''"
                for field in ("computer_id", "cloud_repo")
                if field in columns
            ]
            if remote:
                query = query.replace(
                    "SELECT session_id,",
                    "SELECT (" + " OR ".join(remote) + ") AS remote, session_id,",
                )
        local = set()
        limit = _AGENTS + int(bool(selected and selection.capture))
        for index, session in enumerate(db.execute(query, (limit,))):
            if index >= _AGENTS:
                selection.capture.overflow = _number(session["updated_ms"])
                break
            key = _key(*(str(value) for value in session))
            if "remote" not in session.keys() or not session["remote"]:
                local.add(key)
                if selection.capture is not None:
                    selection.capture.sessions.append(session)
            cached = prior.get(key)
            if (
                cached
                and now < cached.until
                and not any(row["id"] in selected for row in cached.rows)
            ):
                fresh[key] = cached
                candidates.extend((_copy_row(row), key, None) for row in cached.rows)
                continue
            actors = _thread(db, session, now)
            counts[key] = len(actors)
            candidates.extend((actor.row(0), key, actor) for actor in actors)

        candidates.sort(
            key=lambda c: (c[0]["active"], c[0]["updated_ms"]), reverse=True
        )
        # Whole-document offers require a complete local turn. A selected
        # name-only snapshot has its own recent, path-specific proof below.
        observed = {key for row, key, _ in candidates if row["id"] in selected} & local
        if observed:
            for i, (row, key, _) in enumerate(candidates):
                if i >= _AGENTS or row["limited"]:
                    observed.discard(key)
        agents, excerpts, work = [], {}, {}
        for row, key, actor in candidates[:_AGENTS]:
            if actor is not None:
                root = _absolute(actor.cwd.rstrip("/\\"))
                approved = tuple(
                    set(self._workspaces).union(
                        self._linked.get(root, ()),
                        (root,) if root in self._linked else (),
                    )
                )
                capture = (
                    selection.capture
                    if (
                        actor.uid in selected
                        and actor.state in _OBSERVABLE
                        and key in local
                        and approved
                    )
                    else None
                )
                if capture:
                    capture.selected.add((actor.uid, actor.receipt))
                files, snippet = _evidence(
                    db,
                    actor,
                    actor.uid in selected,
                    self._workspaces if key in local else (),
                    self._linked.get(_absolute(actor.cwd.rstrip("/\\\\")), ())
                    if key in local
                    else (),
                    selection if key in observed else None,
                    approved if key in local else (),
                    capture,
                )
                if snippet:
                    excerpts[actor.uid] = snippet
                if actor.uid in selected:
                    work[actor.uid] = _work(db, actor, bench)
                row = actor.row(files)
                # Spread full refreshes over separate polls without delaying
                # invalidation on a new event, projection change or clear.
                ttl = _CACHE_MS - int(key[:4], 16) % (_CACHE_MS // 2)
                cached = fresh.setdefault(key, _RosterCache(now + ttl, []))
                if row["active"]:
                    cached.until = min(cached.until, actor.updated + _STALE_MS + 1)
                cached.rows.append(_copy_row(row))
            agents.append(row)
        selection.finish(excerpts)
        # Never cache a partial session. Hidden actors can move back into view.
        self._metadata = {
            key: item
            for key, item in fresh.items()
            if key not in counts or len(item.rows) == counts[key]
        }
        return {"online": True, "agents": agents, "excerpts": excerpts, "work": work}

    def roster(self) -> Row:
        frame = self._read([], _Selection(int(time.time() * 1000), {}))
        return {"online": frame["online"], "agents": frame["agents"]}

    def excerpt(self, agent_id: str) -> Row | None:
        if not _ID.fullmatch(_text(agent_id)):
            return None
        return self.frame([agent_id])["excerpts"].get(agent_id)

    def frame(self, selected_ids: list[str]) -> Row:
        """Return at most 38 actors and selected excerpts from one read snapshot."""
        now = int(time.time() * 1000)
        with self._window_lock:
            prior = self._windows
        capture = _Capture(now, prior.copy())
        selection = _Selection(now, self._offers, capture=capture)
        snapshot = self._read(selected_ids, selection)
        self._offers = selection.offers if snapshot["online"] else {}
        with self._window_lock:
            if self._windows is prior:
                self._windows = {
                    key: value
                    for key, value in capture.windows.items()
                    if snapshot["online"] and key[:2] in capture.selected
                }
        return snapshot

    def artifact(
        self, agent_id: str, receipt: str, at_ms: int
    ) -> tuple[str, bytes] | None:
        """Revalidate the selected edit in a fresh read-only snapshot at click time."""
        if (
            not _ID.fullmatch(_text(agent_id))
            or not _ID.fullmatch(_text(receipt))
            or not _number(at_ms)
        ):
            return None
        offer = self._offers.get(agent_id)
        if (
            not offer
            or not offer.fingerprint
            or (receipt, at_ms) != (offer.receipt, offer.at_ms)
        ):
            return None
        selection = _Selection(int(time.time() * 1000), self._offers, offer)
        snapshot = self._read([agent_id], selection)
        if snapshot["online"] and self._offers.get(agent_id) == offer:
            return selection.result
        return None

    def _read(self, selected_ids: list[str], selection: _Selection) -> Row:
        offline = {"online": False, "agents": [], "excerpts": {}, "work": {}}
        selected = (
            {
                value
                for value in islice(selected_ids, _AGENTS)
                if _ID.fullmatch(_text(value))
            }
            if isinstance(selected_ids, list)
            else set()
        )
        try:
            if (
                self._chat.drive.startswith("\\\\")
                or self._chat.is_symlink()
                or not self._chat.is_file()
            ):
                return offline
            # Keep WAL visibility. An immutable connection can miss live edits.
            uri = self._chat.as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.075)) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA query_only=ON")
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA temp_store=MEMORY")
                db.create_function("patch_headers", 1, _headers, deterministic=True)
                db.create_function(
                    "shell_tool", 1, lambda x: _bare(x) in _SHELL, deterministic=True
                )
                db.create_function("shell_label", 1, _shell_label, deterministic=True)
                db.execute("BEGIN")
                return self._project(db, selected, selection)
        except (
            OSError,
            sqlite3.Error,
            ValueError,
            TypeError,
            RecursionError,
            OverflowError,
        ) as exc:
            log.debug("Studio feed unavailable (%s)", type(exc).__name__)
            return offline
