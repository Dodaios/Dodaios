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

Only the committed tree is read, through ``git ls-tree`` and ``git grep`` at a
fixed revision: never the person's working tree, and no file is read whole
unless it is a README or a manifest. When git cannot read the tree (a timeout,
a missing object, no git at all) :class:`Unreadable` is raised: an empty answer
always means "nothing there", never "could not look".
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Callable, Iterable, Sequence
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
_TEXT_LIMIT: Final[int] = 140
_SHA = re.compile(r"[0-9a-f]{40,64}")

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
        return path in self._list()

    def oid(self, path: str) -> str:
        """The object id of ``path`` at this revision, ``""`` when it is not there. Equal
        ids mean equal bytes: what a file declared, it still declares."""
        return self._list().get(path, ("", ""))[1]

    def within(self, paths: Iterable[str]) -> Tree:
        """The same revision, seen through ``paths`` only: every collector run on the view
        reads those files and no others, and no cap of the whole tree applies."""
        view = Tree(self.folder, self.rev)
        view._listing = self._list()
        view._scope = frozenset(paths)
        return view

    def grep(
        self, pattern: str, specs: Sequence[str], *, literal: bool = False
    ) -> list[tuple[str, int, str]]:
        """``(path, line number, line)`` for the lines that match the POSIX extended
        ``pattern`` in the files ``specs`` names: git path patterns, or exact paths
        when ``literal``. :class:`Unreadable` when git failed."""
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
        prefix = ["--literal-pathspecs"] if literal else []
        result = gitcmd.git(
            [*prefix, "grep", "-n", "-I", "-z", "-E", "-e", pattern, self.rev, "--", *specs],
            self.folder,
        )
        if result.code == 1 and not result.out:  # git grep's "no line matched"
            return []
        if not result.ok:
            raise Unreadable(f"git grep at {self.rev[:12]}: {result.tail(300)}")
        found: list[tuple[str, int, str]] = []
        for row in result.out.splitlines():
            name, _, rest = row.partition("\0")
            number, _, line = rest.partition("\0")
            path = name.removeprefix(self.rev + ":")
            if number.isdigit() and product_path(path):
                found.append((path, int(number), line))
        return found

    def texts(self, paths: Sequence[str]) -> dict[str, str]:
        """The whole text of a few small files (a README, a manifest), by path."""
        files: dict[str, list[str]] = {}
        for path, _, line in self.grep("^", list(paths)[:FILES_READ], literal=True):
            files.setdefault(path, []).append(line)
        return {path: "\n".join(lines) for path, lines in files.items()}

    def named(self, name: re.Pattern[str]) -> list[str]:
        """Product files whose file name matches, the shallowest first."""
        hits = [p for p in self.paths if name.search(p.rsplit("/", 1)[-1])]
        return sorted(hits, key=lambda p: (p.count("/"), p))[:FILES_READ]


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


def doc_headings(tree: Tree) -> list[Surface]:
    """Markdown headings down to the third level, the highest levels first.

    A ``# comment`` inside a fenced code block is not a heading."""
    rows = tree.grep(r"^(#{1,3} +[^ #]|[[:space:]]*```|[[:space:]]*~~~)", _DOC_SPECS)
    fenced: dict[str, bool] = {}
    found: list[tuple[int, int, str, int, Surface]] = []
    for path, number, line in rows:
        *folders, name = path.split("/")
        if _NOT_ABOUT_USE.match(name) or _DECISION_DIRS & {f.lower() for f in folders}:
            continue
        if _FENCE.match(line):
            fenced[path] = not fenced.get(path, False)
            continue
        if fenced.get(path, False):
            continue
        marks, _, title = line.partition(" ")
        title = _clip(title.strip().rstrip("#"))
        if title:
            found.append((len(marks), path.count("/"), path, number, Surface("doc", path, title)))
    return [surface for *_, surface in sorted(found, key=lambda row: row[:4])]


# ------------------------------------------------------------------ commands

_README = re.compile(r"^readme(\.[a-z-]+)?\.(md|mdx|markdown|rst|txt)$|^readme$", re.IGNORECASE)
_SHELLS: Final[frozenset[str]] = frozenset(
    {"sh", "bash", "shell", "zsh", "console", "shell-session", "powershell", "ps1", "bat", "cmd"}
)
_PROMPT = re.compile(r"^(\$|>|PS>|%)\s+")


def readme_commands(tree: Tree) -> list[Surface]:
    """The commands a README shows in its shell blocks, or after a prompt in an unnamed block."""
    found: list[Surface] = []
    shown: set[str] = set()  # a translated README repeats the commands of the first
    texts = tree.texts(tree.named(_README))
    for path in sorted(texts, key=lambda p: (p.count("/"), p)):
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


def make_targets(tree: Tree) -> list[Surface]:
    """``make <target>`` (``just <recipe>``) for every named target."""
    found: list[Surface] = []
    rows = tree.grep(r"^[A-Za-z][A-Za-z0-9_-]*[^:=]*:", tree.named(_MAKE), literal=True)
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
    every git build); ``exact`` reads the hit in Python. Its group ``what`` is the
    declared name or path, an optional group ``verb`` the HTTP method.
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

RULES: Final[tuple[Rule, ...]] = (
    # ---- sub-commands of a command-line program
    _rule(
        "command",
        "py",
        r"(\.command\(|add_parser\()" + _SP + _Q,
        r"(?:\.command|add_parser)\(\s*[\"'](?P<what>[\w-]+)[\"']",
    ),
    _rule("command", "go", "Use:" + _SP + _DQ, r"Use:\s*\"(?P<what>[\w-]+)"),
    _rule(
        "command",
        "rs",
        r"#\[command\(.*name" + _SP + "=",
        r"#\[command\(.*?name\s*=\s*\"(?P<what>[\w-]+)\"",
    ),
    _rule("command", _JS, r"\.command\(" + _SP + _QB, r"\.command\(\s*[\"'`](?P<what>[\w:-]+)"),
    _rule("command", "rb", "^" + _SP + "desc[[:space:]]+" + _Q, r"desc\s+[\"'](?P<what>[\w:-]+)"),
    _rule(
        "command",
        "php",
        r"\$signature" + _SP + "=",
        r"\$signature\s*=\s*[\"'](?P<what>[\w:-]+)",
    ),
    _rule(
        "command",
        "java kt",
        r"@Command\(.*name" + _SP + "=",
        r"@Command\(.*?name\s*=\s*\"(?P<what>[\w-]+)\"",
    ),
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
        rf"^{_SP}({_VERBS}|resources|resource)[[:space:]]+[:'" + _DQ + "]",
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


def settings(tree: Tree) -> list[Surface]:
    """The names a settings file or an example environment file declares at its top level."""
    found: list[Surface] = []
    for path, _, line in tree.grep(
        r"^[A-Za-z_][A-Za-z0-9_]*=", tree.named(_ENV_FILE), literal=True
    ):
        found.append(Surface("setting", path, _clip(line.partition("=")[0])))
    name = "[A-Za-z0-9_.-]+"
    coarse = (
        rf"^(\[{name}\]|[A-Za-z_][A-Za-z0-9_.-]*{_SP}[:=]|[[:space:]]{{0,4}}{_DQ}{name}{_DQ}{_SP}:)"
    )
    rows = tree.grep(coarse, tree.named(_SETTINGS_FILE), literal=True)
    for path, _, line in rows:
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
    """At most :data:`KIND_LIMIT` surfaces of each kind: what is put to a model."""
    taken: dict[str, int] = {}
    kept: list[Surface] = []
    for surface in surfaces:
        if taken.get(surface.kind, 0) < KIND_LIMIT:
            taken[surface.kind] = taken.get(surface.kind, 0) + 1
            kept.append(surface)
    return kept
