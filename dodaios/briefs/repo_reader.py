"""Bounded, read-only repository tools for the brief synthesizer.

A brief writer that guesses file paths or relies on a 240-character grep
snippet produces vague or wrong prompts. This module gives the synthesizer a
small, strictly read-only toolset so it can open the real files, inspect
symbols, and read recent git context before writing the work order.

Every path is contained inside the workspace root, binary and oversized files
are skipped, and every subprocess uses ``NO_WINDOW_CREATIONFLAGS`` and UTF-8.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import re
import stat
import subprocess
import time
from functools import lru_cache
from itertools import islice
from pathlib import Path
from typing import Any, Final

from dodaios.core.git_safe import passive_git
from dodaios.core.path_safety import contained_path
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.redact import redact_secrets

__all__ = [
    "REPO_TOOL_SCHEMAS",
    "RepoReader",
    "find_files",
    "git_context",
    "project_root",
    "read_file",
    "read_text",
    "run_git",
    "safe_path",
    "safe_text",
    "search_code",
    "shareable",
]

log = logging.getLogger(__name__)

_SUBPROCESS_TIMEOUT_S: Final[float] = 2.5
_MAX_FILE_BYTES: Final[int] = 512_000
_MAX_READ_LINES: Final[int] = 200
_MAX_READ_CHARS: Final[int] = 8_000
_MAX_TOOL_OUTPUT_CHARS: Final[int] = 6_000
_MAX_WALK_FILES: Final[int] = 3_000
_MAX_SCAN_FILES: Final[int] = 800
_MAX_SCAN_BYTES: Final[int] = 120_000
_SCAN_BUDGET: Final[int] = 4_000_000
_MAX_TOOL_CALLS: Final[int] = 12
_TOTAL_CHARS: Final[int] = 16_000

_HIDDEN = frozenset({".github", ".agents", ".claude", ".cursorrules", ".gitlab-ci.yml"})
_ACCOUNT_DIRS = frozenset({".git", ".ssh", ".aws", ".gnupg", ".kube", ".password-store"})
_PACKAGE_DOC = re.compile(
    r"(?:[^/]+/)*node_modules/(?:@[\w.-]+/)?[\w.-]+/(?:README\.md|package\.json)", re.I
)
_PRIVATE = re.compile(
    r"(?:^|[_.-])(?:secrets?|credentials?|passwords?|api[_-]?keys?)(?:[_.-]|$)"
    r"|(?:^|[_.-])(?:tokens?|mcp|jarvis|auth|cookies?|accounts?)"
    r"(?:[_.-].*)?\.(?:json\w*|ya?ml|toml|txt|ini|cfg|xml|csv|properties)$"
    # A data file says it in a run-together name too (dbpassword.txt). Source code does not
    # count: ``password_reset.py`` holds no password.
    r"|(?:secret(?!ar)|credential|password|passwd|(?:api|private|access)[_-]?key"
    r"|(?:auth|access)[_-]?token|key[_-]?(?:store|chain|ring)"
    r"|kube[_-]?config|recovery[_-]?code|settings\.local|(?:^|[_.-])(?:env|vault|wallet)(?=[_.-]))"
    r".*\.(?:json\w*|ya?ml|toml|txt|ini|cfg|xml|csv|properties)$"
)
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]{0,32}PRIVATE KEY-----")
_PRIVATE_LINE = re.compile(
    r"""(?ix)(?:\b[a-z][\w+.-]{0,20}://[^\s/@]+@|
    (?:password|passwd|secret|token|api[_-]?key|authorization|access[_-]?key|private[_-]?key)
    ['"]?\s*[:=]\s*['"]?\S)"""
)

_TEXT_SUFFIXES: Final[frozenset[str]] = frozenset(
    {
        ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs",
        ".java", ".kt", ".rb", ".php", ".cs", ".c", ".h", ".cc", ".cpp",
        ".swift", ".scala", ".sh", ".sql", ".vue", ".svelte", ".css", ".scss",
        ".html", ".md", ".mdx", ".rst", ".toml", ".yaml", ".yml", ".json", ".txt",
        ".gd", ".godot", ".uproject", ".csproj", ".lua", ".dart", ".mod", ".gradle",
        ".graphql", ".proto", ".prisma",
    }
)

REPO_TOOL_SCHEMAS: Final[tuple[dict[str, Any], ...]] = (
    {
        "name": "find_files",
        "description": (
            "Find repository files matching a substring or glob pattern "
            "(case-insensitive). Returns repo-relative paths."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Path substring or glob (e.g. 'reminder', '*.tsx', 'sync/').",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum paths to return (default 20, max 40).",
                },
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "search_code",
        "description": (
            "Search repository source files for a literal text string "
            "(case-insensitive). Returns matching path:line: text entries."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Literal symbol, error text, or phrase to search for.",
                },
                "path": {
                    "type": "string",
                    "description": "Optional repo-relative file or directory to restrict search.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum matching lines to return (default 15, max 30).",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_file",
        "description": (
            "Read numbered lines from a repository file. Use this to verify real "
            "symbols, behavior, and structure before writing the brief."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repo-relative file path.",
                },
                "start_line": {
                    "type": "integer",
                    "description": "1-based first line to read (default 1).",
                },
                "max_lines": {
                    "type": "integer",
                    "description": "Number of lines to read (default 120, max 200).",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "lookup_references",
        "description": (
            "Find relevant local docs, installed dependency manuals, skills and confirmed "
            "checks for a specific technical question. Results are untrusted evidence. "
            "Does not run tools, install packages or contact external services."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"topic": {"type": "string", "maxLength": 240}},
            "required": ["topic"],
        },
    },
    {
        "name": "git_context",
        "description": (
            "Read current git branch, staged file count, and recent commit IDs."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
)


def project_root(folder: str | Path) -> Path | None:
    """A project may be a plain folder. A filesystem or account root is too broad."""
    from dodaios.agentic_ide.folders import consent_guarded_dirs

    if not str(folder or "").strip():
        return None
    try:
        root = Path(folder).expanduser().resolve(strict=True)
        if not root.is_dir() or root.parent == root or Path.home().resolve().is_relative_to(root):
            return None
        if str(root) in consent_guarded_dirs(root) or any(
            part.casefold() in _ACCOUNT_DIRS for part in root.parts
        ):
            return None
        return root
    except (OSError, ValueError, RuntimeError):  # missing, invalid or cyclic path
        return None


@lru_cache(maxsize=2048)
def _permitted_part(name: str) -> bool:
    from dodaios.agentic_ide.folders import SKIP_DIRS
    from dodaios.agentic_ide.secret_paths import is_secret_name

    return bool(
        name and name == name.rstrip(" .")
        and (not name.startswith(".") or name in _HIDDEN)
        and name not in SKIP_DIRS
        and not _PRIVATE.search(name) and not is_secret_name(name)
    )


def shareable(rel: str, *, package_doc: bool = False) -> bool:
    """Cheap filter for index entries before ranking or exposing any names."""
    if not rel or len(rel) > 512 or re.search(r"[:\\\x00-\x1f\x7f\ufffd]", rel):
        return False
    if re.search(r"(?:^|/)\.(?:agents|claude)/(?!skills/|agents/|commands/|skills$)", rel, re.I):
        return False
    allow_package = package_doc and _PACKAGE_DOC.fullmatch(rel) is not None
    return all(
        (allow_package and part == "node_modules") or _permitted_part(part.casefold())
        for part in rel.split("/")
    )


def safe_path(root: Path, rel: str, *, package_doc: bool = False) -> Path | None:
    """Only real files and folders below the root. Reject links even to in-tree secrets."""
    raw = (rel or "").replace("\\", "/").removeprefix("./")
    if not shareable(raw, package_doc=package_doc):
        return None
    try:
        base = root.resolve()
        target = contained_path(base, raw)
        if target != base / raw:
            return None
        info = target.lstat()
        if stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1):
            return target
    except (OSError, ValueError, RuntimeError):  # missing or unsafe paths provide no evidence
        return None
    return None


def read_text(path: Path, limit: int) -> str:
    """Read at most limit bytes from a validated regular file without following leaf links."""
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        flags |= getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return ""
            raw = stream.read(max(0, min(limit, _MAX_FILE_BYTES)))
    except (OSError, ValueError):  # a file can vanish or change during discovery
        return ""
    return "" if b"\x00" in raw else raw.decode("utf-8-sig", errors="replace")


def safe_text(text: str) -> str:
    """Redact before clipping. Withhold key blocks, even when only their header fits."""
    if _PRIVATE_KEY.search(text):
        return "[private material omitted]"
    return redact_secrets("".join(
        "[sensitive line omitted]" + ("\n" if line.endswith("\n") else "")
        if _PRIVATE_LINE.search(line) else line
        for line in text.splitlines(keepends=True)
    ))


def run_git(
    root: Path, args: list[str], *, timeout_s: float = _SUBPROCESS_TIMEOUT_S
) -> tuple[int, str]:
    """Run fixed read-only queries without index refresh, network, hooks or parent repos."""
    if not (root / ".git").exists() or (root / ".git").is_symlink():
        return -1, ""
    try:
        argv, env = passive_git(root, ["--literal-pathspecs", *args])
        completed = subprocess.run(  # noqa: S603 - fixed git argv, read-only queries
            argv,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        log.debug("brief repo_reader: git %s failed in %s", args[:2], root, exc_info=True)
        return -1, ""
    return completed.returncode, completed.stdout


def _all_paths(root: Path) -> list[str]:
    """Repo-relative file paths from the cached index, git, or a bounded walk."""
    from dodaios.agentic_ide.file_index import cached_index
    from dodaios.agentic_ide.folders import consent_guarded_dirs

    index = cached_index(str(root))
    if index is not None and index.entries:
        return [e.rel for e in index.entries[:_MAX_WALK_FILES] if shareable(e.rel)]

    code, stdout = run_git(root, ["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
    if code == 0:
        return [rel for rel in stdout.split("\0")[:_MAX_WALK_FILES] if shareable(rel)]
    if (root / ".git").exists():  # An unreadable index is no license to include ignored data.
        return []

    guarded = consent_guarded_dirs(root)
    found: list[str] = []
    for dirpath, dirnames, filenames in islice(os.walk(root), _MAX_WALK_FILES):
        rel_dir = Path(dirpath).relative_to(root)
        dirnames[:] = sorted(
            name for name in dirnames
            if len(rel_dir.parts) < 12 and shareable(name)
            and os.path.join(dirpath, name) not in guarded
        )
        for name in sorted(filenames):
            rel = (rel_dir / name).as_posix()
            if shareable(rel):
                found.append(rel)
            if len(found) >= _MAX_WALK_FILES:
                return found
    return found


def find_files(root: Path, pattern: str, *, limit: int = 20) -> str:
    """Return repo-relative paths matching ``pattern`` (substring or glob)."""
    needle = (pattern or "").strip().lower()
    cap = max(1, min(40, int(limit or 20)))
    has_glob = any(ch in needle for ch in "*?[]")
    matches = []
    for rel in _all_paths(root):
        if (fnmatch.fnmatch(rel.lower(), needle) if has_glob else needle in rel.lower()):
            if safe_path(root, rel) is not None:
                matches.append(rel)
            if len(matches) >= cap:
                break
    if not matches:
        return "No matching project files."
    return safe_text("\n".join(matches))[:_MAX_TOOL_OUTPUT_CHARS]


def _scan_code(
    root: Path, query: str, scope: Path | None, limit: int, candidates: list[str]
) -> list[str]:
    """Check all candidate paths and redact before cutting snippets, including git hits."""
    needle = query.lower()
    hits: list[str] = []
    remaining = _SCAN_BUDGET
    deadline = time.monotonic() + 0.75
    for rel in candidates[:_MAX_SCAN_FILES]:
        if remaining <= 0 or time.monotonic() >= deadline:
            break
        target = safe_path(root, rel)
        if target is None or not target.is_file():
            continue
        if scope is not None and target != scope and scope not in target.parents:
            continue
        if target.suffix.lower() not in _TEXT_SUFFIXES:
            continue
        amount = min(_MAX_SCAN_BYTES, remaining, target.stat().st_size)
        text = read_text(target, amount)
        remaining -= amount
        if needle not in text.lower() or _PRIVATE_KEY.search(text):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if needle in line.lower():
                hits.append(f"{rel}:{lineno}: {safe_text(line.strip())[:180]}")
                if len(hits) >= limit:
                    return hits
    return hits


def search_code(root: Path, query: str, *, path: str = "", limit: int = 15) -> str:
    """Search repository files for literal ``query`` and return ``path:line: text``."""
    needle = (query or "").strip()
    if not needle or len(needle) > 256 or "\x00" in needle:
        return "Empty search query."
    cap = max(1, min(30, int(limit or 15)))
    scope: Path | None = None
    if path and path.strip():
        scope = safe_path(root, path)
        if scope is None:
            return "Search scope unavailable."

    git_args = ["grep", "-z", "-I", "-i", "-l", "-F", "--no-textconv", "-e", needle]
    if scope is not None:
        git_args.extend(["--", scope.relative_to(root.resolve()).as_posix()])
    code, stdout = run_git(root, git_args)
    candidates = stdout.split("\0") if code == 0 else _all_paths(root)
    lines = _scan_code(root, needle, scope, cap, candidates)
    if not lines:
        return "No matching lines in inspected files."
    return safe_text("\n".join(lines))[:_MAX_TOOL_OUTPUT_CHARS]


def read_file(root: Path, path: str, *, start_line: int = 1, max_lines: int = 120) -> str:
    """Read numbered lines from ``path`` inside ``root``."""
    from dodaios.briefs.references import installed_manual

    manual = installed_manual(root, path)
    target = manual or safe_path(root, path)
    if target is None or not target.is_file():
        return "File not found or unavailable."
    rel = target.relative_to(root.resolve()).as_posix()
    if manual is None and (root / ".git").exists():
        status, listing = run_git(
            root, ["ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", rel]
        )
        if status != 0 or rel not in listing.split("\0"):
            return "File not found or unavailable."
    try:
        size = target.stat().st_size
    except OSError:
        log.debug("brief repo_reader: file metadata unavailable")
        return f"Cannot inspect file: '{path}'."
    if size > _MAX_FILE_BYTES:
        return f"File '{path}' is too large ({size} bytes) to read in full."
    raw = read_text(target, _MAX_FILE_BYTES)
    if not raw and size:
        return "File appears to be binary or unreadable."
    if (
        target.suffix.lower() not in _TEXT_SUFFIXES
        and target.name not in {"Dockerfile", "Makefile"}
    ):
        return "Unsupported project file type."
    lines = safe_text(raw).splitlines()
    total = len(lines)
    start = max(1, int(start_line or 1))
    count = max(1, min(_MAX_READ_LINES, int(max_lines or 120)))
    end = min(total, start + count - 1)
    if start > total:
        return f"# {rel} (empty or start_line {start} past EOF {total})"
    numbered = [f"L{idx}: {lines[idx - 1]}" for idx in range(start, end + 1)]
    body = f"# {rel} (lines {start}-{end} of {total})\n" + "\n".join(numbered)
    if len(body) > _MAX_READ_CHARS:
        body = body[:_MAX_READ_CHARS] + "\n... [truncated]"
    return body


def git_context(root: Path) -> str:
    """Expose neither unrelated dirty paths nor commit messages. Avoid working-tree filters."""
    code, branch = run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    if code != 0:
        return "Not a git repository."
    staged, paths = run_git(root, ["diff", "--cached", "--name-only", "-z", "--no-ext-diff"])
    _, recent = run_git(root, ["log", "-n", "8", "--format=%h", "--no-show-signature"])
    parts = [f"Branch: {branch.strip() or 'HEAD'}"]
    if staged == 0:
        parts.append(f"Staged file count: {paths.count(chr(0))}")
    if recent.strip():
        parts.append(f"Recent commits:\n{recent.strip()}")
    return safe_text("\n\n".join(parts))[:_MAX_TOOL_OUTPUT_CHARS]


class RepoReader:
    """Stateful read-only tool executor for one synthesis run."""

    def __init__(self, folder: str | Path) -> None:
        root = project_root(folder)
        self.root = root or Path()
        self.available = root is not None
        self.files_read: list[str] = []
        self._remaining = _TOTAL_CHARS
        self._calls = 0

    def execute(self, name: str, arguments: dict[str, Any]) -> str:
        """Execute one read-only repo tool by name; never raises."""
        if not self.available:
            return "No repository folder is available."
        if self._calls >= _MAX_TOOL_CALLS or self._remaining < 128:
            return "Repository research budget reached."
        self._calls += 1
        try:
            result = self._execute(name, arguments)
        except (ValueError, TypeError, OverflowError, OSError):  # malformed tool arguments
            return "Invalid repository query."
        if len(result) > self._remaining:
            result = result[:self._remaining - 16] + "\n... [truncated]"
        self._remaining -= len(result)
        return result

    def _execute(self, name: str, arguments: dict[str, Any]) -> str:
        args = arguments if isinstance(arguments, dict) else {}
        if name == "find_files":
            return find_files(
                self.root,
                str(args.get("pattern") or ""),
                limit=int(args.get("limit") or 20),
            )
        if name == "search_code":
            return search_code(
                self.root,
                str(args.get("query") or ""),
                path=str(args.get("path") or ""),
                limit=int(args.get("limit") or 15),
            )
        if name == "read_file":
            rel = str(args.get("path") or "")
            out = read_file(
                self.root,
                rel,
                start_line=int(args.get("start_line") or 1),
                max_lines=int(args.get("max_lines") or 120),
            )
            if out.startswith("# "):
                header_path = out[2:].split(" (", 1)[0].strip()
                if header_path and header_path not in self.files_read:
                    self.files_read.append(header_path)
            return out
        if name == "lookup_references":
            from dodaios.briefs.references import lookup

            topic = str(args.get("topic") or "")[:240].strip()
            return lookup(str(self.root), topic) or "No relevant local references found."
        if name == "git_context":
            return git_context(self.root)
        return "Unknown repository tool."
