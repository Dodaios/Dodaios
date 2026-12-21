"""Small, read-only project observations for an engineering brief.

A manifest says what is declared. A file name or symbol suggests where to
inspect next. Neither proves an implementation works, nor that the receiving
agent runs on this computer. No commands, source bodies or account paths
belong in this inventory. More focused reads use repo_reader.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import time
import tomllib
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from itertools import islice
from pathlib import Path
from typing import Any

from dodaios.agentic_ide.file_index import cached_index, tokenize
from dodaios.agentic_ide.folders import consent_guarded_dirs
from dodaios.briefs.repo_reader import project_root, read_text, safe_path, safe_text, shareable
from dodaios.briefs.terms import STOP_WORDS

__all__ = ["discover"]

log = logging.getLogger(__name__)

_PATH = re.compile(r"[\w./@+-]{1,160}")
_MANIFEST = re.compile(
    r"package\.json|pyproject\.toml|requirements\.txt|Cargo\.toml|go\.mod|"
    r"project\.godot|ProjectVersion\.txt|[\w.-]+\.uproject|[\w.-]+\.csproj"
)
_SOURCE = re.compile(
    r"\.(?:py|[cm]?[jt]sx?|vue|svelte|rs|go|cs|cpp|swift|java|kt|gd|rb|php|dart|lua)$"
)
_DESIGN = re.compile(
    r"(?i)(?:^|[./_-])(?:tokens|theme|design[._-]?system|tailwind|components\.json|"
    r"styles?|openapi|swagger|schema|migration[s]?|routes?|api|models?|contracts?)\b"
    r"|\.(?:proto|graphql|prisma|sql)$"
)
_BUILD = re.compile(
    r"(?i)^(?:\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml|(?:.*/)?(?:Dockerfile|"
    r"Makefile|docker-compose\.ya?ml|compose\.ya?ml|CMakeLists\.txt|tsconfig\.json|"
    r"pom\.xml|build\.gradle(?:\.kts)?|Gemfile|pubspec\.yaml|composer\.json|"
    r"package-lock\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?|uv\.lock|poetry\.lock|"
    r"Cargo\.lock|(?:vite|playwright|vitest|jest)\.config\.\w+|pytest\.ini))$"
)
_GUIDANCE = {"AGENTS.md", "CLAUDE.md", "GEMINI.md", "CONTRIBUTING.md", "README.md"}
_TEST = re.compile(r"(?:^|[./_-])(?:tests?|specs?)[./_-]", re.I)
_DECLARATION = re.compile(
    r"(?m)^[ \t]*(?:(?:export|default|public|private|async|pub)[ \t]+)*"
    r"(?:def|function|func|fn|class|type|interface|struct|const|extends)\s+"
    r"([a-zA-Z_]\w{1,52})\b"
)
_IMPORT = re.compile(
    r"""(?m)(?:^[ \t]*(?:from|import|use|using)\s+([A-Za-z_]\w{0,63})"""
    r"""|(?:\bfrom\s+|\bimport\s+|\brequire\(\s*)["']((?:@[\w.-]+/)?[\w-]+))"""
)
_PACKAGE = re.compile(r"(?:@[\w.-]+/)?[\w.-]+(?:/[\w.-]+){0,3}")
_VERSION = re.compile(r"[\d .^~*<>=!,|+-]{1,44}(?:[a-zA-Z]{1,8}\d*)?")
_LOCKS = {"package.json": "package-lock.json", "pyproject.toml": "uv.lock",
          "Cargo.toml": "Cargo.lock"}


@dataclass(frozen=True, slots=True)
class _Metadata:
    rows: tuple[tuple[str, str], ...] = ()
    imports: frozenset[str] = frozenset()


def _rank(rel: str, words: set[str]) -> tuple[int, int, str]:
    return -len(tokenize(rel) & words), rel.count("/"), rel


def _anchors(request: str, words: set[str]) -> set[str]:
    """Keep contiguous phrases and named identifiers. In a large, mixed tree
    a common word like 'model' or 'editor' is too little to justify a file.
    """
    tokens = re.findall(r"[^\W_]+", request)
    anchors = {t.casefold() for t in tokens if len(t) >= 3 and any(c.isupper() for c in t[1:])}
    lower = [t.casefold() for t in tokens]
    return anchors | {a + b for a, b in zip(lower, lower[1:], strict=False)
                      if a in words and b in words}


def _fits(rel: str, anchors: set[str]) -> bool:
    stem = re.sub(r"[\W_]", "", Path(rel).stem.casefold())
    return any(key in stem for key in anchors)


def _indexed(root: Path, words: set[str]) -> set[str]:
    """Keep only files whose names fit the request and their potential manifests."""
    paths: set[str] = set()
    index = cached_index(root)
    if index is not None:
        for entry in index.entries:
            if _MANIFEST.fullmatch(entry.rel.rsplit("/", 1)[-1]) or words & entry.stem_tokens:
                if _PATH.fullmatch(entry.rel) and shareable(entry.rel):
                    paths.add(entry.rel)
            if len(paths) >= 256:
                break
    return paths


def _sample(root: Path, words: set[str]) -> tuple[set[str], bool]:
    """Reuse warm source hits. On a cold project, check a bounded set of directories."""
    paths = _indexed(root, words)
    guarded = consent_guarded_dirs(root)
    pending = deque(["", ".github/workflows"])
    empty = True
    for _ in range(16):
        if not pending:
            break
        base = pending.popleft()
        directory = safe_path(root, base) if base else root
        if directory is None or str(directory) in guarded:
            continue
        children: list[str] = []
        try:
            with os.scandir(directory) as entries:
                for item in islice(entries, 256 if not base else 96):
                    if item.name != ".git":
                        empty = False
                    rel = f"{base}/{item.name}" if base else item.name
                    if not _PATH.fullmatch(rel) or not shareable(rel):
                        continue
                    if item.is_file(follow_symlinks=False):
                        paths.add(rel)
                    elif rel.count("/") < 3 and item.is_dir(follow_symlinks=False):
                        children.append(rel)
        except OSError:  # an unreadable directory is not evidence that a workspace is empty
            empty = False
            continue
        pending.extend(sorted(children, key=lambda p: _rank(p, words))[:12])
    return (set(), True) if empty else (paths, False)


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _packages(raw: dict[str, Any], groups: tuple[str, ...]) -> Iterator[tuple[str, str]]:
    for group in groups:
        for name, value in _mapping(raw.get(group)).items():
            version = value if isinstance(value, str) else _mapping(value).get("version")
            if isinstance(version, str):
                yield name, version


def _requirements(items: Any) -> Iterator[tuple[str, str]]:
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, str):
                continue
            item = item.partition("#")[0].strip()
            match = re.fullmatch(r"([\w.-]+)(?:\[[\w,.-]+])?\s*(.*)", item)
            if match:
                yield match[1], match[2].strip()


def _declarations(name: str, text: str) -> Iterator[tuple[str, str]]:
    """Extract names and version constraints only. Discard paths, URLs and script bodies."""
    if name == "package.json":
        package = _mapping(json.loads(text))
        manager = package.get("packageManager")
        if isinstance(manager, str) and "@" in manager:
            manager_name, manager_version = manager.split("@", 1)
            if manager_name in {"npm", "yarn", "pnpm", "bun"}:
                yield manager_name, manager_version
        yield from _packages(package, ("engines", "dependencies", "devDependencies"))
        for key in ("test", "build", "typecheck", "lint"):
            if _mapping(package.get("scripts")).get(key):
                yield f"script.{key}", ""
    elif name == "pyproject.toml":
        data = tomllib.loads(text)
        project = _mapping(data.get("project"))
        python = project.get("requires-python")
        if isinstance(python, str):
            yield "python", python
        yield from _requirements(project.get("dependencies"))
        tool = _mapping(data.get("tool"))
        if "pytest" in tool:
            yield "tool.pytest", ""
        yield from _packages(_mapping(tool.get("poetry")), ("dependencies",))
    elif name == "requirements.txt":
        yield from _requirements(text.splitlines())
    elif name == "Cargo.toml":
        yield from _packages(tomllib.loads(text), ("dependencies", "dev-dependencies"))
    elif name == "go.mod":
        yield from re.findall(r"(?m)^[ \t]*(?:require\s+)?([\w./-]+)\s+v?([\d.]+)\b", text)
    elif name.endswith(".csproj"):
        yield from re.findall(r'<PackageReference\s+Include="([\w.-]+)"\s+Version="([^"]+)"', text)
    elif name.endswith(".uproject"):
        association = _mapping(json.loads(text)).get("EngineAssociation")
        if isinstance(association, str):
            yield "Unreal", association
    elif name == "ProjectVersion.txt":
        if version := re.search(r"(?m)^m_EditorVersion:\s*([\w.]+)", text):
            yield "Unity", version[1]
    elif name == "project.godot":
        if version := re.search(r'(?m)^config/features=.*?\("([\d.]+)"', text):
            yield "Godot", version[1]


def _lock_versions(name: str, text: str) -> Iterator[tuple[str, str]]:
    if name == "package-lock.json":
        packages = _mapping(_mapping(json.loads(text)).get("packages"))
        for location, data in packages.items():
            version = _mapping(data).get("version")
            if location.startswith("node_modules/") and isinstance(version, str):
                yield location.removeprefix("node_modules/"), version
    elif isinstance(packages_list := tomllib.loads(text).get("package"), list):
        for item in packages_list:
            package = _mapping(item).get("name")
            version = _mapping(item).get("version")
            if isinstance(package, str) and isinstance(version, str):
                yield package, version


@lru_cache(maxsize=64)
def _extract(path: Path, stamp: tuple[int, ...]) -> _Metadata:
    """Only keep validated metadata, keyed by file generation. Never cache requests."""
    lock = path.name in _LOCKS.values()
    if lock or _MANIFEST.fullmatch(path.name):
        if stamp[1] > 96_000:  # a partial version constraint can be mistaken for an exact pin
            return _Metadata()
        text = read_text(path, 96_000)
        try:
            parse = _lock_versions if lock else _declarations
            return _Metadata(tuple(
                (name, version)
                for name, version in islice(parse(path.name, text), 256)
                if len(name) <= 64 and _PACKAGE.fullmatch(name)
                and (not version or _VERSION.fullmatch(version))
                and safe_text(name) == name
            ))
        except (ValueError, RecursionError):  # incomplete, malformed or oversized manifest
            return _Metadata()
    text = read_text(path, 16_000)
    return _Metadata(
        tuple((m[1], "") for m in islice(_DECLARATION.finditer(text), 12)
              if safe_text(m[1]) == m[1]),
        frozenset((m[1] or m[2]).casefold().replace("_", "-")
                  for m in islice(_IMPORT.finditer(text), 40)),
    )


def _metadata(root: Path, rel: str) -> _Metadata | None:
    path = safe_path(root, rel)
    if path is None or not path.is_file():
        return None
    try:
        info = path.stat()
        return _extract(path, (info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns))
    except OSError:  # missing after the directory listing
        return None


def _manifest(root: Path, rel: str, words: set[str], imports: set[str]) -> str:
    observed = _metadata(root, rel)
    if observed is None:
        return ""
    rows = observed.rows
    # A long manifest's first packages are arbitrary. Keep explicit matches and
    # declarations about the project's runtime and checks, not an alphabetical slice.
    if len(rows) > 10:
        rows = tuple(
            (name, value) for name, value in rows
            if name.casefold().rsplit("/", 1)[-1] in words
            or name.casefold().replace("_", "-") in imports
            or name in {"python", "node", "tool.pytest", "pnpm", "yarn", "bun", "npm"}
            or name.startswith("script.")
        )
    pin: dict[str, set[str]] = {}
    lock = _LOCKS.get(Path(rel).name)
    if lock == "package-lock.json" and any(n in {"pnpm", "yarn", "bun"} for n, _ in rows):
        lock = None
    if lock and rows:
        locked = _metadata(root, Path(rel).with_name(lock).as_posix())
        if locked:
            for name, value in locked.rows:
                pin.setdefault(name, set()).add(value)
    order = sorted(rows, key=lambda pair: -len(words & tokenize(pair[0])))
    details = []
    for package, version in order[:10]:
        value = f"{package} {version}".rstrip()
        if len(pin.get(package, ())) == 1:
            value += f" [locked {next(iter(pin[package]))}]"
        details.append(value)
    return f"{rel} ({', '.join(details)})" if details else rel


@lru_cache(maxsize=64)
def _on_path(command: str, generation: int, path_hash: int) -> bool:
    return bool(shutil.which(command))


def _host(words: set[str], manifests: list[str]) -> str:
    """Tool names on the app host only. No engine launch or active hardware probe."""
    cues = set(words)
    if words & {"build", "test", "check", "install", "verify", "deploy"}:
        for rel in manifests:
            cues.update(tokenize(rel.rsplit("/", 1)[-1]))
    commands: list[str] = []
    engine = next((
        name for extension, name in ((".godot", "godot"), (".uproject", "UnrealEditor"),
                                     ("ProjectVersion.txt", "Unity"))
        if any(p.endswith(extension) for p in manifests)
    ), "")
    for group, names in (
        ({"pyproject", "python", "pytest"}, ("python", "pytest")),
        ({"package", "node", "npm"}, ("node", "npm")),
        ({"cargo", "rust"}, ("cargo",)),
        ({"video", "audio", "ffmpeg", "ffprobe"}, ("ffmpeg", "ffprobe")),
        ({"game", "shooter"}, (engine,) if engine else ("godot", "Unity", "UnrealEditor")),
        ({"godot"}, ("godot",)),
        ({"unity"}, ("Unity",)),
        ({"unreal"}, ("UnrealEditor",)),
        ({"blender", "mesh", "skeletal"}, ("blender",)),
        ({"docker"}, ("docker",)),
        ({"cuda", "gpu"}, ("nvidia-smi",)),
    ):
        if cues & group:
            commands.extend(names)
    generation = int(time.monotonic() // 60)
    path_hash = hash(os.environ.get("PATH", ""))
    found = [name for name in dict.fromkeys(commands) if _on_path(name, generation, path_hash)]
    hardware = cues & {"gpu", "memory", "cpu", "performance", "game", "video", "desktop", "shooter"}
    if not hardware and not found:
        return ""
    details = [platform.system(), platform.machine()]
    if hardware and (cores := os.cpu_count()):
        details.append(f"{cores} logical CPUs")
    if hardware:
        try:
            import psutil

            memory = psutil.virtual_memory().total / (1024 ** 3)
            details.append(f"{memory:.1f} GiB reported RAM")
        except (ImportError, OSError, RuntimeError):  # incomplete host information is enough
            log.debug("App memory total unavailable")
    if found:
        details.append("on PATH: " + ", ".join(found))
    return "App host only (agent access unverified): " + ", ".join(details)


def _context(
    paths: set[str], sources: list[str], words: set[str]
) -> tuple[list[str], set[str]]:
    """A monorepo's other applications are not evidence about the requested one."""
    candidates = [p for p in paths if _MANIFEST.fullmatch(p.rsplit("/", 1)[-1])]
    roots = {p.rpartition("/")[0] for p in candidates}
    keep = {""}
    if len(roots) == 1 and len(paths) < 32:
        keep.update(roots)
    for base in roots - keep:
        if base.rsplit("/", 1)[-1].casefold() in words or any(
            p.startswith(base + "/") for p in sources
        ):
            keep.add(base)
    ignore = tuple(p + "/" for p in roots - keep)
    scoped = (p for p in candidates if p.rpartition("/")[0] in keep)
    return (
        sorted(scoped, key=lambda p: _rank(p, words))[:5],
        {p for p in paths if not p.startswith(ignore)},
    )


def _include(rel: str, words: set[str], anchors: set[str], small: bool) -> bool:
    if rel.startswith(".github/workflows/"):
        stem = Path(rel).stem
        return stem in {"ci", "test", "tests", "build", "checks", "lint"} or bool(
            tokenize(stem) & words
        )
    return (
        small or _fits(rel, anchors) or rel in _GUIDANCE
        or rel in {"uv.lock", "pnpm-lock.yaml", "package-lock.json"}
    )


def _leads(root: Path, paths: set[str], words: set[str], anchors: set[str]) -> Iterator[str]:
    for label, match in (
        ("Guidance", lambda p: p.rsplit("/", 1)[-1] in _GUIDANCE),
        ("Design and API leads", lambda p: not _TEST.search(p) and not p.endswith(".md")
         and _DESIGN.search(p)),
        ("Build and CI", _BUILD.fullmatch),
        ("Tests", lambda p: _SOURCE.search(p) and _TEST.search(p)),
    ):
        hits = [
            p for p in paths if match(p) and _include(p, words, anchors, len(paths) <= 32)
        ]
        top = sorted(hits, key=lambda p: _rank(p, words))[:4]
        verified = [p for p in top if safe_path(root, p) is not None]
        if verified:
            yield label + ": " + ", ".join(verified)


def _selected(
    paths: set[str], words: set[str], anchors: set[str]
) -> tuple[list[str], list[str], set[str]]:
    candidates = [p for p in paths if _SOURCE.search(p) and not _TEST.search(p)]
    related = [p for p in candidates if _fits(p, anchors)]
    manifests, paths = _context(paths, related, words)
    if not related and len(paths) <= 32:
        focused = [p for p in candidates if p in paths]
        related = [p for p in focused if tokenize(p.rsplit("/", 1)[-1]) & words]
    focused = sorted(related, key=lambda p: _rank(p, words))[:3]
    return manifests, focused, paths.difference(focused, manifests)


def _observations(root: Path, request: str) -> Iterator[str]:
    words = tokenize(request) - STOP_WORDS
    anchors = _anchors(request, words)
    paths, empty = _sample(root, words)
    manifests, focused, remaining = _selected(paths, words, anchors)
    if empty:
        yield "Selected folder has no files beyond possible Git metadata."
    elif manifests or any(_SOURCE.search(p) for p in paths):
        yield "Existing project evidence (partial). Recheck use and versions."
    else:
        yield "No implementation identified in the sample. Inspect before choosing a stack."

    sources: list[str] = []
    imports: set[str] = set()
    for rel in focused:
        if data := _metadata(root, rel):
            imports.update(data.imports)
            symbols = ", ".join(name for name, _ in data.rows[:4])
            sources.append(f"{rel} ({symbols})" if symbols else rel)
    for rel in manifests:
        if evidence := _manifest(root, rel, words, imports):
            yield "Declared in " + evidence
    for source in sources:
        yield "Inspect " + source
    yield from _leads(root, remaining, words, anchors)
    if host := _host(words, manifests):
        yield host


def discover(folder: str, request: str, *, max_chars: int = 1800) -> str:
    """Gather selective evidence off-loop. A missing folder gives no local facts."""
    if max_chars < 64 or not request.strip():
        return ""
    root = project_root(folder)
    if root is None:
        return ""
    lines: list[str] = []
    remaining = min(2400, max_chars)
    try:
        for line in _observations(root, request[:6000]):
            # A long validated path can look like one opaque credential. Check
            # the individual segments, preserving the path as read from disk.
            check = line.replace("/", " ")
            if len(line) <= remaining and safe_text(check) == check:
                lines.append(line)
                remaining -= len(line) + 1
    except (OSError, ValueError, RuntimeError):  # optional evidence must not block a handoff
        log.debug("Workspace observations incomplete")
    return "\n".join(lines)
