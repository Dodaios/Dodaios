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
import subprocess
from pathlib import Path
from typing import Any, Final

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

__all__ = [
    "REPO_TOOL_SCHEMAS",
    "RepoReader",
    "find_files",
    "git_context",
    "read_file",
    "search_code",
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

_SKIP_DIRS: Final[frozenset[str]] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
        "target",
        ".next",
    }
)

_TEXT_SUFFIXES: Final[frozenset[str]] = frozenset(
    {
        ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs",
        ".java", ".kt", ".rb", ".php", ".cs", ".c", ".h", ".cc", ".cpp",
        ".swift", ".scala", ".sh", ".sql", ".vue", ".svelte", ".css", ".scss",
        ".html", ".md", ".toml", ".yaml", ".yml", ".json", ".txt",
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
        "name": "git_context",
        "description": (
            "Read current git branch, short status, and the last 8 commits."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
)


def _safe_path(root: Path, rel: str) -> Path | None:
    """Resolve ``rel`` strictly inside ``root``; ``None`` if it escapes or is invalid."""
    raw = (rel or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
        return None
    parts = [part for part in raw.split("/") if part]
    if any(part == ".." for part in parts):
        return None
    try:
        base = root.resolve()
        target = (base / raw).resolve()
        target.relative_to(base)
    except (OSError, ValueError):
        log.debug("brief repo_reader: rejected unsafe path %r", rel)
        return None
    return target


def _run_git(
    root: Path, args: list[str], *, timeout_s: float = _SUBPROCESS_TIMEOUT_S
) -> tuple[int, str]:
    """Run one read-only git command under ``root``; returns ``(returncode, stdout)``."""
    try:
        completed = subprocess.run(  # noqa: S603 - fixed git argv, read-only queries
            ["git", "-C", str(root), *args],  # noqa: S607
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.SubprocessError):
        log.debug("brief repo_reader: git %s failed in %s", args[:2], root, exc_info=True)
        return -1, ""
    return completed.returncode, completed.stdout


def _all_paths(root: Path) -> list[str]:
    """Repo-relative file paths from the cached index, git, or a bounded walk."""
    try:
        from dodaios.agentic_ide.file_index import cached_index

        index = cached_index(str(root))
        if index is not None and index.entries:
            return [entry.rel for entry in index.entries][:_MAX_WALK_FILES]
    except Exception:  # noqa: BLE001  # broad-except: optional index cache falls back to git/walk
        log.debug("brief repo_reader: file index lookup skipped", exc_info=True)

    code, stdout = _run_git(root, ["ls-files"])
    if code == 0 and stdout.strip():
        return [line.strip() for line in stdout.splitlines() if line.strip()][:_MAX_WALK_FILES]

    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        rel_dir = Path(dirpath).relative_to(root)
        for name in sorted(filenames):
            rel = name if rel_dir == Path(".") else f"{rel_dir.as_posix()}/{name}"
            found.append(rel)
            if len(found) >= _MAX_WALK_FILES:
                return found
    return found


def find_files(root: Path, pattern: str, *, limit: int = 20) -> str:
    """Return repo-relative paths matching ``pattern`` (substring or glob)."""
    needle = (pattern or "").strip().lower()
    cap = max(1, min(40, int(limit or 20)))
    paths = _all_paths(root)
    if not needle:
        matches = paths[:cap]
    else:
        has_glob = any(ch in needle for ch in "*?[]")
        matches = [
            rel
            for rel in paths
            if (fnmatch.fnmatch(rel.lower(), needle) if has_glob else needle in rel.lower())
        ][:cap]
    if not matches:
        return f"No files matched '{pattern}'."
    return "\n".join(matches)[:_MAX_TOOL_OUTPUT_CHARS]


def _scan_code_fallback(
    root: Path, query: str, scope: Path | None, limit: int
) -> list[str]:
    """Bounded literal search without git (for plain folders)."""
    needle = query.lower()
    hits: list[str] = []
    for rel in _all_paths(root)[:_MAX_SCAN_FILES]:
        target = _safe_path(root, rel)
        if target is None or not target.is_file():
            continue
        if scope is not None and target != scope and scope not in target.parents:
            continue
        if target.suffix.lower() not in _TEXT_SUFFIXES:
            continue
        try:
            text = target.read_text(encoding="utf-8", errors="replace")[:_MAX_SCAN_BYTES]
        except OSError:
            log.debug("brief repo_reader: skipping unreadable file %s", rel)
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if needle in line.lower():
                hits.append(f"{rel}:{lineno}: {line.strip()[:180]}")
                if len(hits) >= limit:
                    return hits
    return hits


def search_code(root: Path, query: str, *, path: str = "", limit: int = 15) -> str:
    """Search repository files for literal ``query`` and return ``path:line: text``."""
    needle = (query or "").strip()
    if not needle:
        return "Empty search query."
    cap = max(1, min(30, int(limit or 15)))
    scope: Path | None = None
    rel_scope = ""
    if path and path.strip():
        scope = _safe_path(root, path)
        if scope is None or not scope.exists():
            return f"Search scope '{path}' does not exist in repository."
        rel_scope = scope.relative_to(root.resolve()).as_posix()

    git_args = ["grep", "-I", "-i", "-n", "-F", "-e", needle]
    if rel_scope:
        git_args.extend(["--", rel_scope])
    code, stdout = _run_git(root, git_args)
    if code in (0, 1):
        lines = [line.strip()[:220] for line in stdout.splitlines()[:cap] if line.strip()]
    else:
        lines = _scan_code_fallback(root, needle, scope, cap)
    if not lines:
        return f"No matches for '{needle}'."
    return "\n".join(lines)[:_MAX_TOOL_OUTPUT_CHARS]


def read_file(root: Path, path: str, *, start_line: int = 1, max_lines: int = 120) -> str:
    """Read numbered lines from ``path`` inside ``root``."""
    target = _safe_path(root, path)
    if target is None or not target.is_file():
        return f"File not found: '{path}'."
    try:
        size = target.stat().st_size
    except OSError:
        log.debug("brief repo_reader: stat failed for %s", path)
        return f"Cannot inspect file: '{path}'."
    if size > _MAX_FILE_BYTES:
        return f"File '{path}' is too large ({size} bytes) to read in full."
    try:
        raw = target.read_bytes()
    except OSError:
        log.debug("brief repo_reader: read failed for %s", path)
        return f"Cannot read file: '{path}'."
    if b"\x00" in raw[:4096]:
        return f"File '{path}' appears to be binary."

    lines = raw.decode("utf-8", errors="replace").splitlines()
    total = len(lines)
    start = max(1, int(start_line or 1))
    count = max(1, min(_MAX_READ_LINES, int(max_lines or 120)))
    end = min(total, start + count - 1)
    rel = target.relative_to(root.resolve()).as_posix()
    if start > total:
        return f"# {rel} (empty or start_line {start} past EOF {total})"
    numbered = [f"L{idx}: {lines[idx - 1]}" for idx in range(start, end + 1)]
    body = f"# {rel} (lines {start}-{end} of {total})\n" + "\n".join(numbered)
    if len(body) > _MAX_READ_CHARS:
        body = body[:_MAX_READ_CHARS] + "\n... [truncated]"
    return body


def git_context(root: Path) -> str:
    """Return branch, short status, and recent commit titles for ``root``."""
    code, branch = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    if code != 0:
        return "Not a git repository."
    _, status = _run_git(root, ["status", "--short"])
    _, recent = _run_git(root, ["log", "-n", "8", "--oneline"])
    parts = [f"Branch: {branch.strip() or 'HEAD'}"]
    if status.strip():
        dirty = "\n".join(status.splitlines()[:20])
        parts.append(f"Working tree changes:\n{dirty}")
    else:
        parts.append("Working tree: clean")
    if recent.strip():
        parts.append(f"Recent commits:\n{recent.strip()}")
    return "\n\n".join(parts)[:_MAX_TOOL_OUTPUT_CHARS]


class RepoReader:
    """Stateful read-only tool executor for one synthesis run."""

    def __init__(self, folder: str | Path) -> None:
        self.root = Path(folder).expanduser()
        self.available = bool(str(folder or "").strip()) and self.root.is_dir()
        self.files_read: list[str] = []

    def execute(self, name: str, arguments: dict[str, Any]) -> str:
        """Execute one read-only repo tool by name; never raises."""
        if not self.available:
            return "No repository folder is available."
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
        if name == "git_context":
            return git_context(self.root)
        return f"Unknown tool: {name}"
