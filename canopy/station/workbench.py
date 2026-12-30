"""The text on a watched desk: code that an agent writes, and files it opens.

Sources are the agent's own recorded calls. A call that names a file without
its text is completed from that file, only inside a Git working copy on a local
disk. Every line passes the same mask. Nothing here follows links, lists
folders or keeps text after the person hides the source.
"""

from __future__ import annotations

import difflib
import os
import re
import shutil
import subprocess
from collections import OrderedDict
from pathlib import Path, PurePosixPath
from typing import Any

from station.live_files import read_local

try:
    from subprocess import CREATE_NO_WINDOW as _NO_WINDOW
except ImportError:  # Only Windows has console windows to suppress.
    _NO_WINDOW = 0

MASK = "•••"
ROWS = 48
_VIEW = 26
_ABOVE = 5
UNITS = 2400
_WIDTH = 140
_FILE = 1_048_576
# One block is [line, before, after]. Line 0 is unknown, -1 continues.
Block = list[Any]
Sheet = dict[str, Any]

_CODE = set(
    """
    .py .pyi .js .jsx .cjs .mjs .ts .tsx .mts .cts .vue .svelte .astro .html .htm .css .scss
    .sass .less .c .cc .cpp .cxx .h .hpp .hxx .inl .m .mm .cs .fs .vb .swift .go .java .kt .kts
    .scala .rs .rb .php .lua .pl .r .sh .bash .zsh .ps1 .cmd .bat .sql .ex .exs .erl .hs .clj
    .dart .gd .glsl .hlsl .usf .ush .wgsl .zig .jl
""".split()
)
_TEXT = {".md", ".mdx", ".json", ".toml", ".yml", ".yaml", ".xml", ".txt", ".cmake", ".svg"}
_PRIVATE_NAME = re.compile(
    r"(?i)(?:^|[._ -])(?:env|auth|(?:api)?keys?|wallet|keychain|keyring|credentials?|secrets?|"
    r"tokens?|private|login|vault|passwords?|passwd|pwd|netrc|service[ _-]?account|cookies?|"
    r"id[ _-](?:rsa|dsa|ecdsa|ed25519)|settings\.local)(?:$|[._ -])"
)
# A source file that is called nothing else holds the values themselves.
_PRIVATE_SOURCE = re.compile(
    r"(?i)^(?:credentials?|secrets?|passwords?|passwd|(?:api|private)[ _-]?keys?)\.\w+$"
)
_WORDS = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z])(?=\d)")

_SENSITIVE = (
    r"[\w.-]*(?:api[ _-]?key|secret|passw(?:or)?d|passphrase|pwd|token|credential|bearer|cookie|"
    r"private[ _-]?key|access[ _-]?key|client[ _-]?id|authorization|session[ _-]?id|dsn)[\w.-]*"
)
_VALUE = re.compile(
    rf"(?i)({_SENSITIVE}[\"']?\s*(?:[:=]|=>|,)\s*[a-z]{{0,2}})([\"'`])((?:(?!\2).){{4,}})(\2|$)"
)
_BARE = re.compile(
    rf"(?i)^(\s*(?:export\s+|\$env:)?{_SENSITIVE}\s*[:=]\s*)"
    r"((?=\S*\d)[^\s\"'`()\[\]{}<$.,;]{6,})$"
)
_OPENED = re.compile(rf"(?i){_SENSITIVE}[\"']?\s*[:=]\s*[(\[{{\\]?\s*$")
_QUOTED = re.compile(r"([\"'`])((?:(?!\1).){4,})\1")
_FORMATS = (
    # Issued tokens, web tokens and long random runs.
    re.compile(r"\b(?:sk|pk|rk|ghp|gho|ghs|ghu|glpat|xox[abps]|hf|npm)[_-][\w-]{6,}"),
    re.compile(r"\bgithub_pat_\w+|\bAKIA[A-Z0-9]{12,}|\bAIza[\w-]{20,}|\beyJ[\w-]{8,}\.[\w.-]+"),
    re.compile(r"\b(?=[A-Za-z0-9+/_-]*\d)(?=[A-Za-z0-9+/_-]*[A-Za-z])[A-Za-z0-9+/_-]{32,}={0,2}"),
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]*\w"),
)
_URL = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s\"'`<>)\]]+")
_HOME = re.compile(r"(?i)(?:[A-Z]:)?[\\/]+(?:[a-z][\\/])?(?:users|home)[\\/]+[^\\/\s\"'`<>|:*?]+")
_CONTROL = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def shown(line: str, exposed: bool = False) -> str:
    """One source line with its private values masked and its shape kept."""
    line = _CONTROL.sub("", line[:4096]).expandtabs(4)
    line = "".join(c for c in line if c.isprintable()).rstrip()
    line = _VALUE.sub(lambda m: m[1] + m[2] + MASK + m[4], line)
    line = _BARE.sub(lambda m: m[1] + MASK, line)
    if exposed:
        line = _QUOTED.sub(lambda m: m[1] + MASK + m[1], line)
    line = _URL.sub(lambda m: m[1] + MASK, line)
    line = _HOME.sub(MASK, line)
    for pattern in _FORMATS:
        line = pattern.sub(MASK, line)
    return line.encode("utf-16-le")[: 2 * _WIDTH].decode("utf-16-le", "ignore")


def screen(rows: list[str]) -> list[str]:
    result, exposed = [], False
    for row in rows:
        result.append(shown(row, exposed))
        # A secret can start on the line after its name.
        exposed = bool(_OPENED.search(row)) or (exposed and not re.search(r"[)\]}]\s*,?\s*$", row))
    return result


def file_name(path: str) -> str:
    """Only the last part of a path is shown, and only for readable text files."""
    name = PurePosixPath(path.strip().strip("\"'").replace("\\", "/")).name
    suffix = PurePosixPath(name).suffix.lower()
    if (
        not re.fullmatch(r"[\w][\w.+() -]{0,99}", name)
        or name.endswith((".", " "))
        or suffix not in _CODE | _TEXT
        # Source code named after a login page is fine. Data files are not.
        or (suffix not in _CODE and _PRIVATE_NAME.search(_WORDS.sub("_", name)))
        or _PRIVATE_SOURCE.match(name)
    ):
        return ""
    return name


def _sheet(name: str, op: str, blocks: list[Block], *, whole=False) -> Sheet | None:
    """Fit the blocks to one screen. Context goes first, written code last."""
    kept: list[Block] = []
    rows = units = 0
    clipped = False
    for line, before, after in blocks:
        old, new = screen(before), screen(after)
        room = max(0, ROWS - rows)
        if len(old) > room or len(new) > room:
            same = before == after
            old, new, clipped = old[:room], new[:room], True
            if same:
                new = old
        size = sum(len(s) + 1 for s in (*old, *(new if new != old else ())))
        while (old or new) and units + size > UNITS:
            clipped = True
            same = new == old
            (old if len(old) > len(new) else new).pop()
            if same:
                old = new
            size = sum(len(s) + 1 for s in (*old, *(new if new != old else ())))
        if not old and not new:
            continue
        rows += max(len(old), len(new))
        units += size
        kept.append([line, "\n".join(old), "\n".join(new), bool(before), bool(after)])
    if not any(b[1].strip() or b[2].strip() for b in kept):
        return None
    return {"name": name, "op": op, "blocks": kept, "partial": clipped or not whole}


def compare(name: str, op: str, before: list[str], after: list[str]) -> Sheet | None:
    """A change in its file, with the lines around it and real line numbers."""
    if len(before) * len(after) > 40_000_000:
        return None
    # Most of a large file is untouched. Match only what lies between its ends.
    head, limit = 0, min(len(before), len(after))
    while head < limit and before[head] == after[head]:
        head += 1
    tail = 0
    while tail < limit - head and before[-1 - tail] == after[-1 - tail]:
        tail += 1
    inner = difflib.SequenceMatcher(
        None, before[head : len(before) - tail], after[head : len(after) - tail]
    )
    changes = [
        (kind, i1 + head, i2 + head, j1 + head, j2 + head)
        for kind, i1, i2, j1, j2 in inner.get_opcodes()
        if kind != "equal"
    ]
    if not changes:
        return None
    blocks: list[Block] = []
    # The latest work is usually the last change. Earlier ones fill the space.
    first = len(changes) - 1
    while first and changes[-1][4] - changes[first - 1][3] < _VIEW - _ABOVE:
        first -= 1
    top = max(0, changes[first][3] - _ABOVE)
    at = top
    for _, i1, i2, j1, j2 in changes[first:]:
        if at < j1:
            blocks.append([at + 1 if not blocks else -1, after[at:j1], after[at:j1]])
        blocks.append([j1 + 1 if not blocks else -1, before[i1:i2], after[j1:j2]])
        at = j2
    below = max(3, _VIEW - (at - top))
    if at < len(after):
        blocks.append([-1, after[at : at + below], after[at : at + below]])
    return _sheet(name, op, blocks, whole=top == 0 and at + below >= len(after))


def written(name: str, op: str, text: str) -> Sheet | None:
    rows = text.splitlines()
    return _sheet(name, op, [[1, [], rows]], whole=True)


def personal(name: str) -> bool:
    """Notes and data are shown from a project only, never from elsewhere."""
    return PurePosixPath(name).suffix.lower() in _TEXT


def view(name: str, rows: list[str], first: int) -> Sheet | None:
    """A file that the agent is reading, at the lines it asked for."""
    first = max(0, min(first, max(0, len(rows) - 1)))
    part = rows[first : first + ROWS]
    return _sheet(
        name, "open", [[first + 1, part, part]], whole=first == 0 and len(part) == len(rows)
    )


_HEREDOC = re.compile(
    r"^(?P<head>[^\n]*?)<<-?[ \t]*(?P<q>['\"\\]?)(?P<tag>\w+)['\"]?(?P<rest>[^\n]*)\n"
    r"(?P<body>.*?)\n[ \t]*(?P=tag)[ \t]*(?=\n|$)",
    re.S | re.M,
)
_HERE_STRING = re.compile(r"@(['\"])[ \t]*\r?\n(?P<body>.*?)\r?\n\1@(?P<rest>[^\n]*)", re.S)
_INLINE = re.compile(
    r"(?P<head>\b(?:python[\d.]*|node)\S*\s+-(?:c|e)\s+)(['\"])(?P<body>.*\n.*)\2", re.S
)
_REDIRECT = re.compile(
    r">{1,2}[ \t]*(\"[^\"]+\"|'[^']+'|[^\s;|&<>]+)|\btee[ \t]+(?:-a[ \t]+)?([^\s;|&<>]+)"
)
_SAVED = re.compile(
    r"(?i)(?:Set-Content|Out-File|Add-Content)\b[^\n;|]*?(\"[^\"]+\.\w+\"|'[^']+\.\w+'|[^\s'\";|]+\.\w+)"
)
_WRITE_ALL = re.compile(r"(?i)WriteAllText\(\s*([^,\n]+?)\s*,\s*$")
_RUNNERS = (
    (re.compile(r"(?i)python|\bpy\b|\$\w*py\w*"), "script.py"),
    (re.compile(r"(?i)\bnode\b|\bbun\b|\bdeno\b"), "script.mjs"),
    (re.compile(r"(?i)\b(?:pwsh|powershell)\b"), "script.ps1"),
    (re.compile(r"\b(?:ba|z)?sh\b"), "script.sh"),
    (re.compile(r"(?i)\b(?:sqlite3|psql|mysql)\b"), "query.sql"),
)


def _guess(body: str) -> str:
    if re.search(r"(?m)^(?:from \w[\w.]* import |import \w[\w., ]*$|def \w+\(|with open\()", body):
        return "script.py"
    if re.search(r"(?m)^(?:import .+ from ['\"]|(?:const|let) \w+ ?=|export )", body):
        return "script.mjs"
    return ""


def script(command: str) -> tuple[str, str, str] | None:
    """Code inside a shell command: its file, its text and the bare command.

    Agents often write a file or a small program with a here-document. The
    person wants to see that code in the editor and not as a wall of shell.
    """
    best = None
    for found in _HEREDOC.finditer(command):
        around = found["head"] + " " + found["rest"]
        target = _REDIRECT.search(around)
        name = (target[1] or target[2]).strip("\"'") if target else ""
        name = name if file_name(name) else ""
        if not target:
            name = next((n for p, n in _RUNNERS if p.search(found["head"])), "")
        if "apply_patch" in around or "*** Begin Patch" in found["body"][:40]:
            name = "patch"
        opened = command[: found.start("body")].rstrip("\n")
        rest = command[found.end() :].strip()
        alone = (
            bool(target)
            and not rest
            and found.start() == 0
            and re.match(r"\s*(?:cat|tee)\b", around)
        )
        shell = "" if alone else opened + " …" + ("\n" + rest if rest else "")
        if name and (not best or len(found["body"]) > len(best[1])):
            best = (name, found["body"], shell)
    if best:
        return best
    for found in _HERE_STRING.finditer(command):
        after, before = (
            command[found.end("body") : found.end("body") + 400],
            command[: found.start()],
        )
        target = _SAVED.search(after) or _WRITE_ALL.search(before)
        name = target[1].strip("\"'") if target and file_name(target[1]) else ""
        if not target:
            name = next((n for p, n in _RUNNERS if p.search(found["rest"])), "") or _guess(
                found["body"]
            )
        shell = (
            before[-160:].lstrip()
            + "@"
            + found[1]
            + " … "
            + command[found.end("body") :].lstrip("\r\n")
        )
        if name and (not best or len(found["body"]) > len(best[1])):
            best = (name, found["body"], shell)
    if best:
        return best
    if found := _INLINE.search(command):
        name = "script.mjs" if "node" in found["head"] else "script.py"
        return (
            name,
            found["body"].strip("\n"),
            command[: found.start("body")] + "…" + command[found.end("body") :],
        )
    return None


_PATH = r"(\"[^\"\n]+\"|'[^'\n]+'|[^\s'\";|&<>()]+)"
_READS = (
    re.compile(rf"\bsed\s+-n\s+['\"]?(?P<first>\d+),(?P<last>\d+)p['\"]?\s+{_PATH}"),
    re.compile(
        r"(?i)\bGet-Content\b(?:\s+-(?:Raw|Encoding\s+\w+|LiteralPath|Path))*\s+"
        + _PATH
        + r"(?P<rest>[^;\n]*)"
    ),
    re.compile(
        rf"(?:^|[;&]\s*)(?:cat|head|tail|bat|less|more|type)\s+(?:-\w+\s+(?:\d+\s+)?)*{_PATH}"
    ),
)


def reading(command: str) -> tuple[str, int] | None:
    """The first readable file that a shell command prints, and its first line."""
    found = []
    for pattern in _READS:
        for match in pattern.finditer(command[:8192]):
            groups = match.groupdict()
            path = next(
                g
                for g in match.groups()
                if g and g[:1] not in "0123456789" and g != groups.get("rest")
            )
            first = int(groups.get("first") or 1) - 1
            if skip := re.search(r"(?i)-Skip\s+(\d+)", groups.get("rest") or ""):
                first = int(skip[1])
            path = path.strip("\"'")
            if file_name(path) and "$" not in path and "*" not in path:
                found.append((match.start(), path, first))
    if not found:
        return None
    _, path, first = min(found)
    return path, first


class Workbench:
    """Bounded access to the working copies that an agent names itself."""

    def __init__(self) -> None:
        self._git = shutil.which("git")
        self._roots: OrderedDict[str, tuple[Path, str] | None] = OrderedDict()
        self._texts: OrderedDict[str, list[str]] = OrderedDict()
        self._sheets: OrderedDict[tuple, Any] = OrderedDict()
        # The last code of each agent and how far its session was searched.
        self.history: dict[str, tuple[int, Any]] = {}

    def cached(self, key: tuple, build) -> Any:
        """Each step is prepared once. Its text belongs to that moment."""
        if key not in self._sheets:
            self._sheets[key] = build()
            while len(self._sheets) > 256:
                self._sheets.popitem(last=False)
        return self._sheets[key]

    def locate(self, path: str, cwd: str) -> tuple[Path, str] | None:
        """The working copy and relative name of an ordinary local file."""
        path = path.replace("\\", "/")
        base = cwd.replace("\\", "/").rstrip("/")
        if match := re.match(r"^/([a-zA-Z])/(.*)", path):
            path = f"{match[1]}:/{match[2]}" if os.name == "nt" else path
        absolute = bool(re.match(r"^[A-Za-z]:/", path)) if os.name == "nt" else path.startswith("/")
        full = path if absolute else f"{base}/{path.removeprefix('./')}"
        if not base and not absolute or full.startswith("//") or ".." in full.split("/"):
            return None
        if full not in self._roots:
            self._roots[full] = self._root(Path(full))
            while len(self._roots) > 512:
                self._roots.popitem(last=False)
        return self._roots[full]

    def _root(self, file: Path) -> tuple[Path, str] | None:
        for parent in list(file.parents)[:14]:
            # A home folder under version control is not a project.
            if parent == Path.home() or parent.parent == parent:
                return None
            if os.path.lexists(parent / ".git"):
                name = file.relative_to(parent).as_posix()
                # What a project keeps out of version control stays private.
                done = self._run(parent, "check-ignore", "-q", "--", name)
                return (parent, name) if done and done.returncode == 1 else None
        return None

    def _run(self, root: Path, *command: str) -> subprocess.CompletedProcess | None:
        if not self._git:
            return None
        try:
            return subprocess.run(
                [self._git, "-C", str(root), *command],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=3,
                creationflags=_NO_WINDOW,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None  # The desk then shows only what the call itself carries.

    def written(self, path: str, cwd: str, op: str, text: str) -> Sheet | None:
        """A file whose whole text is part of the call."""
        name = file_name(path)
        if not name or "-----BEGIN " in text:
            return None
        if personal(name) and not self.locate(path.strip("\"'"), cwd):
            return None
        return written(name, op, text)

    def read(self, place: tuple[Path, str]) -> list[str] | None:
        raw = read_local(*place, _FILE)
        if not raw or b"\0" in raw or b"-----BEGIN " in raw:
            return None
        try:
            return raw.decode("utf-8-sig").splitlines()
        except UnicodeDecodeError:
            return None  # Not text in the one encoding that the editor supports.

    def _committed(self, place: tuple[Path, str]) -> list[str]:
        """The last commit's version, for the first change seen in a file."""
        done = self._run(place[0], "cat-file", "blob", f"HEAD:{place[1]}")
        if not done or done.returncode or len(done.stdout) > _FILE:
            return []  # Without a base version the whole file counts as new.
        return done.stdout.decode("utf-8-sig", "replace").splitlines()

    def saved(self, path: str, cwd: str, op: str) -> Sheet | None:
        """An edit that names only its file: compare the file with its last version."""
        name, place = file_name(path), self.locate(path, cwd)
        after = self.read(place) if name and place else None
        if after is None or place is None:
            return None
        key = str(place[0] / place[1]).lower()
        before = self._texts.get(key)
        if before is None:
            before = self._committed(place)
        self._remember(key, after)
        if not before:
            return written(name, "create", "\n".join(after))
        return compare(name, op, before, after) or view(name, after, 0)

    def replaced(self, path: str, cwd: str, pairs: list[tuple[str, str]]) -> Sheet | None:
        """An edit that carries both texts. The file adds context and line numbers."""
        name = file_name(path)
        if personal(name) and not self.locate(path, cwd):
            return None
        if not name or any("-----BEGIN " in text for pair in pairs for text in pair):
            return None
        place = self.locate(path, cwd)
        after = self.read(place) if place else None
        if after is not None and place is not None:
            text = "\n".join(after)
            before = text
            for old, new in reversed(pairs):
                old, new = ("\n".join(t.splitlines()) for t in (old, new))
                if new and new in before:
                    before = before.replace(new, old, 1)
            self._remember(str(place[0] / place[1]).lower(), after)
            if before != text and (sheet := compare(name, "edit", before.splitlines(), after)):
                return sheet
        blocks = []
        for old, new in pairs:
            rows = difflib.SequenceMatcher(None, old.splitlines(), new.splitlines(), autojunk=False)
            for kind, i1, i2, j1, j2 in rows.get_opcodes():
                left, right = old.splitlines()[i1:i2], new.splitlines()[j1:j2]
                blocks.append([0, right, right] if kind == "equal" else [0, left, right])
        return _sheet(name, "edit", blocks)

    def patched(self, patch: str, cwd: str) -> Sheet | None:
        """The first readable file of a patch, in either common format."""
        if "-----BEGIN " in patch:
            return None
        parts = re.split(
            r"(?m)^(?:\*\*\* (Add|Update) File: |\+\+\+ (?:b/)?)"
            r"([^\r\n]+)\r?\n|^\*\*\* (?:Delete File|End Patch)[^\n]*",
            patch,
        )
        for i in range(1, len(parts) - 2, 3):
            kind, path, body = parts[i], parts[i + 1], parts[i + 2]
            if not path or not file_name(path):
                continue
            blocks: list[Block] = []
            line = 0
            for row in body.splitlines():
                if row.startswith("@@"):
                    header = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", row)
                    line = int(header[1]) if header else 0
                    blocks.append([line, [], []])
                elif row[:1] in ("+", "-", " ") and not row.startswith(("--- ", "+++ ")):
                    changed = row[0] != " "
                    if (
                        not blocks
                        or bool(blocks[-1][1:3] and blocks[-1][1] != blocks[-1][2]) != changed
                    ):
                        if not blocks or blocks[-1][1] or blocks[-1][2]:
                            blocks.append([-1 if blocks else line, [], []])
                    if row[0] in "- ":
                        blocks[-1][1].append(row[1:])
                    if row[0] in "+ ":
                        blocks[-1][2].append(row[1:])
            return _sheet(file_name(path), "create" if kind == "Add" else "edit", blocks)
        return None

    def opened(self, path: str, cwd: str, first: int) -> Sheet | None:
        name, place = file_name(path), self.locate(path, cwd)
        rows = self.read(place) if name and place else None
        return view(name, rows, first) if rows else None

    def _remember(self, key: str, rows: list[str]) -> None:
        self._texts[key] = rows
        self._texts.move_to_end(key)
        while len(self._texts) > 24:
            self._texts.popitem(last=False)


def _first(args: dict[str, Any], *keys: str) -> str:
    return next((args[k] for k in keys if isinstance(args.get(k), str) and args[k]), "")


_PATHS = (
    "file_path",
    "filePath",
    "path",
    "Path",
    "TargetFile",
    "target_file",
    "AbsolutePath",
    "filename",
)
_OLD = ("old_string", "oldString", "Target", "TargetContent", "old_str", "old_text", "oldText")
_NEW = (
    "new_string",
    "newString",
    "Replacement",
    "ReplacementContent",
    "new_str",
    "new_text",
    "newText",
)
_WHOLE = ("content", "Content", "FileContent", "CodeContent", "file_text", "text")


def edited(bench: Workbench, args: Any, raw: str, cwd: str, done: bool) -> Sheet | None:
    """The sheet for one call of a writing tool, across the runners' formats."""
    if not isinstance(args, dict):
        return bench.patched(raw, cwd) if "*** Begin Patch" in raw[:200] else None
    path = _first(args, *_PATHS)
    if patch := _first(args, "patch", "diff", "patchText", "patch_text", "input"):
        if "***" not in patch[:200] and "+++" not in patch[:2000] and path:
            patch = f"+++ {path}\n{patch}"
        return bench.patched(patch, cwd)
    changes = args.get("changes")
    if isinstance(changes, list):
        for item in changes[:32]:
            if isinstance(item, dict) and str(item.get("kind")) != "delete" and done:
                kind = "create" if str(item.get("kind")) == "add" else "edit"
                if sheet := bench.saved(_first(item, *_PATHS), cwd, kind):
                    return sheet
        return None
    items = next(
        (
            args[k]
            for k in ("Edits", "edits", "ReplacementChunks", "diffs")
            if isinstance(args.get(k), list)
        ),
        [args],
    )
    pairs = [
        (_first(item, *_OLD), _first(item, *_NEW))
        for item in items[:32]
        if isinstance(item, dict) and (_first(item, *_OLD) or _first(item, *_NEW))
    ]
    if pairs:
        return bench.replaced(path, cwd, pairs)
    if text := _first(args, *_WHOLE):
        return bench.written(path, cwd, "create", text)
    return None
