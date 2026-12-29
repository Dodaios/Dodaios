"""What a user can reach in a project, collected in plain Python at one git revision.

The capability map (:mod:`dodaios.folio.capabilities`) is built from these
*surfaces*: a documented command, a route, a setting, a page, a doc heading.
Each is a line or a file that exists in the committed tree, so every entry of
the map can point at evidence Python can check again later.

Nothing here knows a framework well. Each collector is a small function over a
:class:`Tree` and leans on what is generic: Markdown headings, the command
blocks of a README, declarations found by one simple pattern per language,
settings files by their names, page files by their folders. A repository in a
language no pattern knows yields a shorter list, never an error.

Only the committed tree is read, through ``git ls-tree``, ``git grep`` and
``git cat-file`` at a fixed revision: never the person's working tree, and no
file is read whole unless it is a README or a manifest. Only a file a collector
may read is asked for its size, never every file of the tree. When git cannot
read what a collector needs (a timeout, a missing object, no git at all)
:class:`Unreadable` is raised: an empty answer always means "nothing there",
never "could not look".

What one survey holds in memory is bounded whatever the repository commits: a
file larger than :data:`FILE_BYTES` is not read, nor one in which more than
:data:`FILE_LINES` lines match a pattern, and a read of the whole tree keeps at
most :data:`TREE_LINES` lines and :data:`TREE_BYTES` bytes, the shallowest files
first. Such a file declares nothing; it is still a file of the tree. Every
pattern Python runs on a line takes time that grows with the length of the line,
no faster.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import Any, Final

from dodaios.self_build.code import gitcmd

KINDS: Final[tuple[str, ...]] = ("command", "route", "setting", "page", "doc")
#: Surfaces of one kind that are put to a model per project. A map is a list of
#: jobs, not an index: past this many surfaces of a kind the rest repeat them.
KIND_LIMIT: Final[int] = 120
#: Files of one name pattern a collector reads (READMEs, manifests, settings files).
FILES_READ: Final[int] = 40
#: The largest file that is read. What a person writes and reads (a guide, a
#: routes file, a manifest) is well under it; a larger file is data or generated.
FILE_BYTES: Final[int] = 512 * 1024
#: Lines of one file that may match one pattern. A long guide has a few hundred
#: headings and code fences; a file with more is data, and declares nothing.
FILE_LINES: Final[int] = 4_000
#: Matching lines one read of the whole tree keeps, the shallowest files first: far
#: more than the :data:`KIND_LIMIT` surfaces of a kind that are put to a model. A view
#: (:meth:`Tree.within`) holds at most :data:`FILES_READ` files and is never cut.
TREE_LINES: Final[int] = 20_000
#: Bytes one read of the whole tree keeps, the shallowest files first: the files it
#: reads, whole, and what git prints before each of their lines. A line can be as long
#: as :data:`FILE_BYTES`, so a cap on lines alone let a thousand one-line files hold
#: gigabytes. A product's guides are a few megabytes (this repository's 457 Markdown
#: files hold 4.5 MB); what is past the cap repeats what a model is already shown.
TREE_BYTES: Final[int] = 16 * 1024 * 1024
#: What git prints before a line besides the revision and the path: separators, the
#: line number and the line break.
_ROW_BYTES: Final[int] = 16
#: Characters of paths one git call is given: Windows refuses a command line past 32,767.
_ARGS_CHARS: Final[int] = 24_000
#: Bytes git looks at to call a file binary (``git grep -I`` skips it): a NUL in them.
_BINARY_PROBE: Final[int] = 8_000
_TEXT_LIMIT: Final[int] = 140
_SHA = re.compile(r"[0-9a-f]{40,64}")
#: A line git prints on standard error when it could not do part of what it was asked.
_GIT_ERROR = re.compile(r"^(error|fatal):", re.MULTILINE)

#: Folders whose files are not the product: dependencies, build output, tests.
_SKIPPED_DIRS: Final[frozenset[str]] = frozenset(
    {
        "node_modules",
        "dist",
        "build",
        "out",
        "target",
        "vendor",
        "third_party",
        "tests",
        "test",
        "__tests__",
        "spec",
        "fixtures",
        "testdata",
        "e2e",
        ".github",
        ".git",
    }
)
_TEST_FILE = re.compile(r"(^test_|_test\.|\.test\.|\.spec\.|^conftest\.)")


@dataclass(frozen=True, slots=True)
class Surface:
    """One thing a user can reach: ``text`` as it is declared in ``path``."""

    kind: str
    path: str
    text: str

    @property
    def key(self) -> str:
        return f"{self.kind}|{self.path}|{self.text}"

    def to_json(self) -> dict[str, str]:
        return {"kind": self.kind, "path": self.path, "text": self.text}


def product_path(path: str) -> bool:
    """Whether ``path`` belongs to the product, not to its tests or dependencies."""
    parts = path.split("/")
    return not (set(parts[:-1]) & _SKIPPED_DIRS) and not _TEST_FILE.search(parts[-1])


class Unreadable(RuntimeError):
    """git could not read the tree at the revision: nothing may be concluded from it,
    least of all that a file or a declaration is gone."""


class Tree:
    """The committed tree of ``folder`` at ``rev``: its paths and its lines."""

    def __init__(self, folder: str | Path, rev: str) -> None:
        self.folder = str(folder)
        self.rev = rev if _SHA.fullmatch(rev) else ""
        #: Every entry of the tree, tests and all: path -> (object type, object id).
        self._listing: dict[str, tuple[str, str]] | None = None
        #: Object id -> size in bytes, of the files a collector may read only
        #: (:meth:`_sized`); a view shares it with the tree it was made from.
        self._sizes: dict[str, int] = {}
        self._paths: list[str] | None = None
        #: A view on some files only (:meth:`within`); ``None`` is the whole tree.
        self._scope: frozenset[str] | None = None

    def load(self) -> Tree:
        """List the tree now (one ``git ls-tree``), so later questions cost no git call."""
        self._list()
        return self

    def _list(self) -> dict[str, tuple[str, str]]:
        if self._listing is None:
            listing: dict[str, tuple[str, str]] = {}
            if self.rev:
                # No sizes here (``-l``): git would read every blob of the tree for them,
                # fetch each one a partial clone lacks, and print a size for none it lacks.
                result = gitcmd.git(["ls-tree", "-r", "-z", self.rev], self.folder)
                if not result.ok:
                    raise Unreadable(f"git ls-tree {self.rev[:12]}: {result.tail(300)}")
                for row in result.out.split("\0"):
                    meta, tab, path = row.partition("\t")
                    parts = meta.split()
                    if tab and path and len(parts) == 3:
                        listing[path] = (parts[1], parts[2])
            self._listing = listing
        return self._listing

    def _sized(self, paths: Iterable[str]) -> dict[str, int]:
        """Path -> size in bytes of each file of ``paths``, read in one ``git cat-file
        --batch-check`` for those not yet known. Only files a collector may read are
        sized: a blob git does not hold (a partial clone, a damaged store) is
        :class:`Unreadable` when a collector needs it, and costs nothing otherwise."""
        listing = self._list()
        blobs = {path: listing[path][1] for path in paths if self._blob(path)}
        unknown = sorted({oid for oid in blobs.values() if oid not in self._sizes})
        if unknown:
            result = gitcmd.git(
                ["cat-file", "--batch-check"], self.folder, stdin="".join(f"{o}\n" for o in unknown)
            )
            if not result.ok:
                raise Unreadable(f"git cat-file at {self.rev[:12]}: {result.tail(300)}")
            for line in result.out.splitlines():
                oid, kind, size = (line.split(" ") + ["", ""])[:3]
                if kind == "blob" and size.isdigit():
                    self._sizes[oid] = int(size)
            lost = sorted(path for path, oid in blobs.items() if oid not in self._sizes)
            if lost:
                raise Unreadable(
                    f"git cannot read {', '.join(lost[:3])} at {self.rev[:12]}: {result.tail(300)}"
                )
        return {path: self._sizes[oid] for path, oid in blobs.items()}

    def _blob(self, path: str) -> bool:
        """Whether ``path`` is a file (not a submodule) of the view."""
        in_view = self._scope is None or path in self._scope
        return in_view and self._list().get(path, ("", ""))[0] == "blob"

    @property
    def paths(self) -> list[str]:
        """Every product file of the tree (of the view), sorted."""
        if self._paths is None:
            scope = self._scope
            self._paths = sorted(
                path
                for path, (kind, _) in self._list().items()
                if kind == "blob" and product_path(path) and (scope is None or path in scope)
            )
        return self._paths

    def has(self, path: str) -> bool:
        """Whether ``path`` is a file of this revision (tests and all)."""
        return bool(self.oid(path))

    def oid(self, path: str) -> str:
        """The object id of the file ``path`` at this revision, ``""`` when it is not a
        file of it: not there, or a submodule (git lists the commit it points at, whose
        files are not this tree's). Equal ids mean equal bytes: what a file declared, it
        still declares."""
        kind, oid = self._list().get(path, ("", ""))
        return oid if kind == "blob" else ""

    def readable(self, path: str) -> bool:
        """Whether ``path`` is a file of the view small enough to be read
        (:data:`FILE_BYTES`). A larger one is still a file of the tree."""
        return self._blob(path) and self._sized([path])[path] <= FILE_BYTES

    def within(self, paths: Iterable[str]) -> Tree:
        """The same revision, seen through ``paths`` only: every collector run on the view
        reads those files and no others, and no cap of the whole tree applies. At most
        :data:`FILES_READ` paths, so what a view reads is bounded all the same."""
        scope = frozenset(paths)
        if len(scope) > FILES_READ:
            raise ValueError(f"a view holds at most {FILES_READ} files, not {len(scope)}")
        view = Tree(self.folder, self.rev)
        view._listing = self._list()
        view._sizes = self._sizes
        view._scope = scope
        return view

    def grep(
        self, pattern: str, specs: Sequence[str], *, literal: bool = False
    ) -> list[tuple[str, int, str]]:
        """``(path, line number, line)`` for the lines that match the POSIX extended
        ``pattern`` in the files ``specs`` names (git path patterns, or exact paths when
        ``literal``), in path order. :class:`Unreadable` when git failed.

        git first counts the matching lines of each file; only the files that may be
        read (:meth:`readable`, at most :data:`FILE_LINES` such lines) are then read,
        and of the whole tree at most :data:`TREE_LINES` lines and :data:`TREE_BYTES`
        bytes, the shallowest files first. So no committed file makes this hold more
        than that in memory."""
        if self._scope is not None:
            # git's path patterns match ``/`` with ``*``, as fnmatch does.
            specs = [
                path
                for path in sorted(self._scope)
                if (path in specs if literal else any(fnmatchcase(path, s) for s in specs))
            ]
            literal = True
        if not self.rev or not specs:
            return []
        counts = {
            path: count
            for path, count, _ in self._rows(self._git_grep("-c", pattern, specs, literal))
            if product_path(path)
        }
        found: list[tuple[str, int, str]] = []
        for paths in _batches(self._chosen(counts)):
            found += self._rows(self._git_grep("-n", pattern, paths, True))
        return sorted(found, key=lambda row: (row[0], row[1]))

    def _git_grep(self, mode: str, pattern: str, specs: Sequence[str], literal: bool) -> str:
        """The output of ``git grep`` in ``mode`` (``-c`` counts, ``-n`` lines); ``""``
        when no line matched, :class:`Unreadable` when git failed, also on a file it could
        not read while it went on with the others (an error, not a warning, said so)."""
        prefix = ["--literal-pathspecs"] if literal else []
        result = gitcmd.git(
            [*prefix, "grep", mode, "-I", "-z", "-E", "-e", pattern, self.rev, "--", *specs],
            self.folder,
        )
        failed = _GIT_ERROR.search(result.err)
        if result.code == 1 and not result.out and not failed:  # git grep's "no line matched"
            return ""
        if not result.ok or failed:
            raise Unreadable(f"git grep at {self.rev[:12]}: {result.tail(300)}")
        return result.out

    def _rows(self, out: str) -> list[tuple[str, int, str]]:
        """``(path, number, line)`` of each row ``git grep -z`` printed: ``number`` is the
        line number, or with ``-c`` the count of matching lines (and ``line`` empty). A
        piece that does not start with the revision is not a row of its own."""
        head = self.rev + ":"
        rows: list[tuple[str, int, str]] = []
        for row in out.split("\n"):
            name, _, rest = row.partition("\0")
            number, _, line = rest.partition("\0")
            if name.startswith(head) and number.isdigit():
                rows.append((name[len(head) :], int(number), line.removesuffix("\r")))
        return rows

    def _chosen(self, counts: dict[str, int]) -> list[str]:
        """The files of ``counts`` (path -> matching lines) that are read."""
        sizes = self._sized(path for path, n in counts.items() if n <= FILE_LINES)
        fit = sorted(
            (path for path, size in sizes.items() if size <= FILE_BYTES),
            key=lambda path: (path.count("/"), path),
        )
        if self._scope is not None:  # at most FILES_READ files of FILE_BYTES: never cut
            return fit
        kept: list[str] = []
        lines = held = 0
        for path in fit:
            lines += counts[path]
            # at most the whole file, and before each line the revision, path and number
            held += sizes[path] + counts[path] * (len(self.rev) + len(path) + _ROW_BYTES)
            if lines > TREE_LINES or held > TREE_BYTES:
                break
            kept.append(path)
        return kept

    def texts(self, paths: Sequence[str]) -> dict[str, str]:
        """The whole text of a few small files (a README, a manifest), by path: those of
        ``paths`` that may be read (:meth:`readable`) and are not binary."""
        found: dict[str, str] = {}
        sizes = self._sized(path for path in paths if product_path(path))
        for path, size in sizes.items():
            if size > FILE_BYTES:
                continue
            result = gitcmd.git(["cat-file", "blob", self.oid(path)], self.folder)
            if not result.ok:
                raise Unreadable(f"git cat-file {path} at {self.rev[:12]}: {result.tail(300)}")
            if "\0" not in result.out[:_BINARY_PROBE]:  # as git grep -I tells a binary file
                found[path] = result.out
        return found

    def named(self, name: re.Pattern[str]) -> list[str]:
        """Product files whose file name matches, the shallowest first."""
        hits = [p for p in self.paths if name.search(p.rsplit("/", 1)[-1])]
        return sorted(hits, key=lambda p: (p.count("/"), p))[:FILES_READ]


def _batches(paths: Sequence[str]) -> Iterator[list[str]]:
    """``paths`` in runs short enough for one command line."""
    batch: list[str] = []
    size = 0
    for path in paths:
        if batch and size + len(path) > _ARGS_CHARS:
            yield batch
            batch, size = [], 0
        batch.append(path)
        size += len(path) + 1
    if batch:
        yield batch


def _clip(text: str) -> str:
    return " ".join(text.split())[:_TEXT_LIMIT]


# ------------------------------------------------------------------ doc headings

_DOC_SPECS: Final[tuple[str, ...]] = ("*.md", "*.mdx", "*.markdown")
_NOT_ABOUT_USE = re.compile(
    r"^(changelog|changes|history|licen[cs]e|contributing|code_of_conduct|security|"
    r"agents|authors|maintainers|notice)\b",
    re.IGNORECASE,
)
#: Folders of records about how the product is built, not about what it does.
_DECISION_DIRS: Final[frozenset[str]] = frozenset({"adr", "adrs", "decisions", "rfcs"})
_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"(#{1,3}) +(?=[^ #])")
#: What git looks for in Markdown: a heading, or a line that may open or close a code
#: block (Python tells which). Every coarse pattern starts with a literal or is one
#: character class after ``^``: git's matcher took time growing with the square of a
#: line on ``^[[:space:]]*```` and the like.
DOC_COARSE: Final[str] = "^#{1,3} +[^ #]|```|~~~"


def doc_headings(tree: Tree) -> list[Surface]:
    """Markdown headings down to the third level, the highest levels first.

    A ``# comment`` inside a fenced code block is not a heading."""
    rows = tree.grep(DOC_COARSE, _DOC_SPECS)
    fenced: dict[str, bool] = {}
    found: list[tuple[int, int, str, int, Surface]] = []
    for path, number, line in rows:
        *folders, name = path.split("/")
        if _NOT_ABOUT_USE.match(name) or _DECISION_DIRS & {f.lower() for f in folders}:
            continue
        if _FENCE.match(line):
            fenced[path] = not fenced.get(path, False)
            continue
        heading = _HEADING.match(line)
        if fenced.get(path, False) or not heading:
            continue
        title = _clip(line[heading.end() :].strip().rstrip("#"))
        if title:
            level = len(heading.group(1))
            found.append((level, path.count("/"), path, number, Surface("doc", path, title)))
    return [surface for *_, surface in sorted(found, key=lambda row: row[:4])]


# ------------------------------------------------------------------ commands

_README = re.compile(r"^readme(\.[a-z-]+)?\.(md|mdx|markdown|rst|txt)$|^readme$", re.IGNORECASE)
_SHELLS: Final[frozenset[str]] = frozenset(
    {"sh", "bash", "shell", "zsh", "console", "shell-session", "powershell", "ps1", "bat", "cmd"}
)
_PROMPT = re.compile(r"^(\$|>|PS>|%)\s+")


def _readme_order(path: str) -> tuple[int, bool, str]:
    """The shallowest README first, and of one folder the README a translation is made
    from (``README.md`` before ``README.de.md``)."""
    named = _README.match(path.rsplit("/", 1)[-1])
    return path.count("/"), bool(named and named.group(1)), path


def readme_commands(tree: Tree) -> list[Surface]:
    """The commands a README shows in its shell blocks, or after a prompt in an unnamed
    block. Every README declares the commands it shows, a translation those it repeats
    too: what is put to a model shows each once (:func:`shortlist`)."""
    found: list[Surface] = []
    texts = tree.texts(tree.named(_README))
    for path in sorted(texts, key=_readme_order):
        shown: set[str] = set()
        block = ""  # "" outside a block, else "shell", "prompt" (unnamed) or "other"
        for line in texts[path].splitlines():
            if _FENCE.match(line):
                info = line.strip()[3:].strip().lower()
                named = "shell" if info in _SHELLS else "other"
                block = "" if block else (named if info else "prompt")
                continue
            command = line.strip()
            prompted = _PROMPT.match(command)
            if block == "other" or not block or (block == "prompt" and not prompted):
                continue
            if prompted:
                command = command[prompted.end() :]
            if command and not command.startswith("#") and _clip(command) not in shown:
                shown.add(_clip(command))
                found.append(Surface("command", path, _clip(command)))
    return found


def _manifest_names(tree: Tree, name: str) -> list[str]:
    return tree.named(re.compile(rf"^{re.escape(name)}$"))


def _script_names(table: Any) -> list[str]:
    return [str(key) for key in table] if isinstance(table, dict) else []


def package_scripts(tree: Tree) -> list[Surface]:
    """``npm run <script>`` for every script a ``package.json`` declares."""
    found: list[Surface] = []
    for path, text in sorted(tree.texts(_manifest_names(tree, "package.json")).items()):
        try:
            data = json.loads(text)
        # A hostile manifest, nested deeper than Python reads, stops nothing.
        except (ValueError, RecursionError):  # unparsable or too deep: no script to name
            continue
        scripts = data.get("scripts") if isinstance(data, dict) else None
        found += [Surface("command", path, _clip(f"npm run {n}")) for n in _script_names(scripts)]
    return found


def python_scripts(tree: Tree) -> list[Surface]:
    """The console commands a ``pyproject.toml`` installs."""
    found: list[Surface] = []
    for path, text in sorted(tree.texts(_manifest_names(tree, "pyproject.toml")).items()):
        try:
            data = tomllib.loads(text)
        # A hostile manifest, nested deeper than Python reads, stops nothing.
        except (ValueError, RecursionError):  # unparsable or too deep: no script to name
            continue
        project = data.get("project")
        tool = data.get("tool")
        poetry = tool.get("poetry") if isinstance(tool, dict) else None
        tables = [
            project.get("scripts") if isinstance(project, dict) else None,
            poetry.get("scripts") if isinstance(poetry, dict) else None,
        ]
        for table in tables:
            found += [Surface("command", path, _clip(name)) for name in _script_names(table)]
    return found


_MAKE = re.compile(r"^(makefile|gnumakefile|justfile|.*\.mk)$", re.IGNORECASE)
#: The name is taken whole (``*+``) and never handed back: ``[^:=]*`` reads the same
#: characters, so giving some back cannot help a match, and on a long ``name :=`` line
#: trying it every way took time growing with the square of the line.
_TARGET = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*+)[^:=]*:(?!=)")
#: A line that may name a target: :data:`_TARGET` tells which.
MAKE_COARSE: Final[str] = "^[A-Za-z]"


def make_targets(tree: Tree) -> list[Surface]:
    """``make <target>`` (``just <recipe>``) for every named target."""
    found: list[Surface] = []
    rows = tree.grep(MAKE_COARSE, tree.named(_MAKE), literal=True)
    for path, _, line in rows:
        match = _TARGET.match(line)
        if match:
            tool = "just" if path.rsplit("/", 1)[-1].lower() == "justfile" else "make"
            found.append(Surface("command", path, f"{tool} {match.group(1)}"))
    return found


@dataclass(frozen=True, slots=True)
class Rule:
    """One declaration pattern of one language.

    ``coarse`` is what ``git grep -E`` looks for (POSIX extended, so it runs on
    every git build); ``exact`` reads the hit in Python, in time that grows with the
    length of the line and no faster (a line can be as long as a file). Its group
    ``what`` is the declared name or path, an optional group ``verb`` the HTTP method.
    """

    kind: str
    specs: tuple[str, ...]
    coarse: str
    exact: re.Pattern[str]


def _rule(kind: str, suffixes: str, coarse: str, exact: str) -> Rule:
    specs = tuple(s if "." in s else f"*.{s}" for s in suffixes.split())
    return Rule(kind, specs, coarse, re.compile(exact))


_JS: Final[str] = "js mjs cjs ts jsx tsx"
_VERBS: Final[str] = "get|post|put|delete|patch"
#: Quote characters, spelled without a backslash: POSIX patterns do not define ``\"``.
_DQ: Final[str] = '"'
_Q: Final[str] = "[\"']"
_QB: Final[str] = "[\"'`]"

_SP: Final[str] = "[[:space:]]*"
_GO_VERBS: Final[str] = "GET|POST|PUT|DELETE|PATCH|Get|Post|Put|Delete|Patch|HandleFunc|Handle"
_NET_VERBS: Final[str] = "Get|Post|Put|Delete|Patch"


def _named_in(opening: str) -> str:
    """``opening``, then anything up to ``name = "<what>"``, read so that no character
    is read twice: the stretch after one opening never runs over the next. A lazy
    ``.*?`` there was tried again from every opening of a line, so a line of many
    openings took time growing with the square of its length (seconds at 100 KB).
    Whatever the leftmost opening would match, the opening nearest before ``name``
    matches too."""
    return opening + rf"(?:(?!{opening}).)*?name\s*=\s*\"(?P<what>[\w-]+)\""


RULES: Final[tuple[Rule, ...]] = (
    # ---- sub-commands of a command-line program
    _rule(
        "command",
        "py",
        r"(\.command\(|add_parser\()" + _SP + _Q,
        r"(?:\.command|add_parser)\(\s*[\"'](?P<what>[\w-]+)[\"']",
    ),
    _rule("command", "go", "Use:" + _SP + _DQ, r"Use:\s*\"(?P<what>[\w-]+)"),
    _rule("command", "rs", r"#\[command\(", _named_in(r"#\[command\(")),
    _rule("command", _JS, r"\.command\(" + _SP + _QB, r"\.command\(\s*[\"'`](?P<what>[\w:-]+)"),
    _rule("command", "rb", "desc[[:space:]]+" + _Q, r"^\s*desc\s+[\"'](?P<what>[\w:-]+)"),
    _rule(
        "command",
        "php",
        r"\$signature" + _SP + "=",
        r"\$signature\s*=\s*[\"'](?P<what>[\w:-]+)",
    ),
    _rule("command", "java kt", r"@Command\(", _named_in(r"@Command\(")),
    # ---- routes of a web service
    _rule(
        "route",
        "py",
        rf"@[A-Za-z_.]+\.({_VERBS}|route|websocket)\(",
        rf"@[\w.]+\.(?P<verb>{_VERBS}|route|websocket)\(\s*[\"'](?P<what>[^\"']*)[\"']",
    ),
    _rule(
        "route",
        "urls.py */urls.py",
        r"(path|re_path|url)\(" + _SP + "r?" + _Q,
        r"\b(?:path|re_path|url)\(\s*r?[\"'](?P<what>[^\"']*)[\"']",
    ),
    _rule(
        "route",
        _JS,
        rf"\.({_VERBS})\(" + _SP + _QB + "/",
        rf"\.(?P<verb>{_VERBS})\(\s*[\"'`](?P<what>/[^\"'`]*)",
    ),
    _rule(
        "route",
        "go",
        rf"\.({_GO_VERBS})\(" + _SP + _DQ,
        rf"\.(?P<verb>{_GO_VERBS})\(\s*\"(?P<what>(?:[A-Z]+ )?/[^\"]*)\"",
    ),
    _rule(
        "route",
        "rb",
        rf"({_VERBS}|resources|resource)[[:space:]]+[:'" + _DQ + "]",
        rf"^\s*(?P<verb>{_VERBS}|resources|resource)\s+[\"':](?P<what>[\w/:.-]+)",
    ),
    _rule(
        "route",
        "java kt",
        rf"@({_NET_VERBS}|Request)Mapping\(",
        rf"@(?P<verb>{_NET_VERBS}|Request)Mapping\("
        r"\s*(?:(?:value|path)\s*=\s*)?\[?\"(?P<what>[^\"]*)\"",
    ),
    _rule(
        "route",
        "php",
        rf"Route::({_VERBS}|any)\(",
        rf"Route::(?P<verb>{_VERBS}|any)\(\s*[\"'](?P<what>[^\"']*)[\"']",
    ),
    _rule("route", "rs", r"\.route\(" + _SP + _DQ + "/", r"\.route\(\s*\"(?P<what>/[^\"]*)\""),
    _rule(
        "route",
        "rs",
        rf"#\[({_VERBS})\(" + _DQ,
        rf"#\[(?P<verb>{_VERBS})\(\"(?P<what>[^\"]*)\"",
    ),
    _rule(
        "route",
        "cs",
        rf"\[Http({_NET_VERBS})\(" + _DQ,
        rf"\[Http(?P<verb>{_NET_VERBS})\(\"(?P<what>[^\"]*)\"",
    ),
    _rule(
        "route",
        "cs",
        rf"\.Map({_NET_VERBS})\(" + _DQ,
        rf"\.Map(?P<verb>{_NET_VERBS})\(\"(?P<what>[^\"]*)\"",
    ),
)
#: Words a pattern's ``verb`` group can hold that are not an HTTP method.
_NOT_A_METHOD: Final[frozenset[str]] = frozenset(
    {"ROUTE", "HANDLE", "HANDLEFUNC", "REQUEST", "RESOURCES", "RESOURCE", "ANY", "WEBSOCKET"}
)


def declared(tree: Tree, rule: Rule) -> list[Surface]:
    """What one :class:`Rule` finds in the tree."""
    found: list[Surface] = []
    for path, _, line in tree.grep(rule.coarse, rule.specs):
        match = rule.exact.search(line)
        if not match:
            continue
        verb = (match.groupdict().get("verb") or "").upper()
        what = match.group("what")
        text = what if verb in _NOT_A_METHOD or not verb else f"{verb} {what}"
        if text.strip():
            found.append(Surface(rule.kind, path, _clip(text)))
    return found


def declared_commands(tree: Tree) -> list[Surface]:
    return [s for rule in RULES if rule.kind == "command" for s in declared(tree, rule)]


def routes(tree: Tree) -> list[Surface]:
    return [s for rule in RULES if rule.kind == "route" for s in declared(tree, rule)]


# ------------------------------------------------------------------ settings

_ENV_FILE = re.compile(r"^\.?env\.(example|sample|template|dist)$|\.env\.(example|sample)$")
#: A settings file by its name: ``config.yaml``, ``settings.local.toml``,
#: ``appsettings.Development.json``, ``app.example.yaml``. The part after the stem is
#: at most one ``-``/``_`` piece, then dot pieces without a dot inside. Written so a
#: character can be read only one way: ``([._-][\w-]+)*``, the same names, let ``-``
#: and ``_`` be both a separator and a letter, and a file named ``config-`` with forty
#: dashes behind it took the matcher seconds, a few more took it hours.
_SETTINGS_FILE = re.compile(
    r"^(?:config|settings|defaults?|application|appsettings)(?:[_-][\w-]+)?(?:\.[\w-]+)*"
    r"\.(?:ya?ml|toml|ini|json)$"
    r"|\.(?:example|sample)\.(?:ya?ml|toml|ini|json)$",
    re.IGNORECASE,
)
_SETTING = re.compile(
    r"^(?:\[(?P<table>[\w.-]+)\]|(?P<key>[A-Za-z_][\w.-]*)\s*[:=]|\s{0,4}\"(?P<json>[\w.-]+)\"\s*:)"
)
#: A line that may hold a setting: :data:`_SETTING` tells which.
SETTING_COARSE: Final[str] = '^(\\[|[A-Za-z_]|[[:space:]]{0,4}")'
_ENV_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*+)=")
#: A line that may set a variable: :data:`_ENV_LINE` tells which.
ENV_COARSE: Final[str] = "^[A-Za-z_]"


def settings(tree: Tree) -> list[Surface]:
    """The names a settings file or an example environment file declares at its top level."""
    found: list[Surface] = []
    for path, _, line in tree.grep(ENV_COARSE, tree.named(_ENV_FILE), literal=True):
        variable = _ENV_LINE.match(line)
        if variable:
            found.append(Surface("setting", path, _clip(variable.group(1))))
    for path, _, line in tree.grep(SETTING_COARSE, tree.named(_SETTINGS_FILE), literal=True):
        match = _SETTING.match(line)
        if match:
            name = match.group("table") or match.group("key") or match.group("json")
            found.append(Surface("setting", path, _clip(name)))
    return found


# ------------------------------------------------------------------ pages

_PAGE_DIRS: Final[frozenset[str]] = frozenset({"pages", "views", "routes", "screens", "templates"})
_PAGE_SUFFIXES: Final[frozenset[str]] = frozenset(
    {".tsx", ".jsx", ".vue", ".svelte", ".astro", ".html", ".erb", ".ejs", ".hbs", ".cshtml"}
)


def pages(tree: Tree) -> list[Surface]:
    """Screen files, read from where they lie: a file with a markup suffix under a
    folder named for pages, named by its path below that folder."""
    found: list[Surface] = []
    for path in tree.paths:
        pure = PurePosixPath(path)
        folders = pure.parts[:-1]
        index = next((i for i, part in enumerate(folders) if part.lower() in _PAGE_DIRS), None)
        if index is None or pure.suffix.lower() not in _PAGE_SUFFIXES or pure.name.startswith("_"):
            continue
        name = "/".join((*folders[index + 1 :], pure.stem))
        found.append(Surface("page", path, _clip(name)))
    return found


# ------------------------------------------------------------------ all of it

Collector = Callable[[Tree], list[Surface]]
COLLECTORS: Final[tuple[Collector, ...]] = (
    readme_commands,
    package_scripts,
    python_scripts,
    make_targets,
    declared_commands,
    routes,
    settings,
    pages,
    doc_headings,
)


def collect(tree: Tree) -> list[Surface]:
    """Every surface of the tree, each once, in the collectors' order."""
    seen: dict[str, Surface] = {}
    for collector in COLLECTORS:
        for surface in collector(tree):
            seen.setdefault(surface.key, surface)
    return list(seen.values())


def declared_in(tree: Tree, paths: Iterable[str]) -> frozenset[str]:
    """The keys of every surface the collectors find in ``paths``, however many of their
    kind the whole tree has: what checking evidence again reads. A file the whole tree
    would leave past :data:`FILES_READ` is read here all the same, a few at a time."""
    wanted = sorted({path for path in paths if tree.has(path)})
    keys: set[str] = set()
    for start in range(0, len(wanted), FILES_READ):
        keys.update(s.key for s in collect(tree.within(wanted[start : start + FILES_READ])))
    return frozenset(keys)


def shortlist(surfaces: Iterable[Surface]) -> list[Surface]:
    """At most :data:`KIND_LIMIT` surfaces of each kind: what is put to a model. A
    command several READMEs show (a translation repeats those of the README it is made
    from) is put to it once, from the first of them, and counts once."""
    taken: dict[str, int] = {}
    kept: list[Surface] = []
    shown: set[str] = set()
    for surface in surfaces:
        if surface.kind == "command" and _README.match(surface.path.rsplit("/", 1)[-1]):
            if surface.text in shown:
                continue
            shown.add(surface.text)
        if taken.get(surface.kind, 0) < KIND_LIMIT:
            taken[surface.kind] = taken.get(surface.kind, 0) + 1
            kept.append(surface)
    return kept
