"""Project-aware TypeScript diagnostics for the Agentic IDE.

Locates the nearest ``tsconfig.json`` for a workspace path (strictly bounded
inside the workspace root), invokes the project's local ``tsc --noEmit --pretty
false`` binary (falling back to ``tsc`` on ``PATH``), and parses structured
diagnostics ``{file, line, col, code, severity, message}``.

Read-only and graceful: returns ``available=False`` with a plain ``reason``
whenever no ``tsconfig.json`` or ``tsc`` binary is available, or when ``tsc``
does not finish within the bounded timeout.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from loguru import logger

from dodaios.core.path_guards import validate_repo_relative_path
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

#: Default bounded timeout for a single ``tsc --noEmit`` run.
DEFAULT_TIMEOUT_S = 20.0
#: Maximum diagnostics returned in one response.
MAX_DIAGNOSTICS = 200

# Standard `tsc --pretty false` formats:
#   src/app.ts(12,5): error TS2322: Type 'string' is not assignable to type 'number'.
#   src/app.ts:12:5 - error TS2322: Type 'string' is not assignable to type 'number'.
_PAREN_DIAG_RE = re.compile(
    r"^(?P<file>.+?)\((?P<line>\d+),(?P<col>\d+)\):\s+"
    r"(?P<severity>error|warning|message)\s+(?P<code>TS\d+):\s+(?P<message>.+)$"
)
_COLON_DIAG_RE = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+)\s+-\s+"
    r"(?P<severity>error|warning|message)\s+(?P<code>TS\d+):\s+(?P<message>.+)$"
)


@dataclass(slots=True)
class TsDiagnostic:
    """One parsed TypeScript compiler diagnostic."""

    file: str
    line: int
    col: int
    code: str
    severity: str
    message: str


@dataclass(slots=True)
class TsDiagnosticsResult:
    """Structured result of a TypeScript diagnostics check."""

    available: bool
    reason: str = ""
    tsconfig: str = ""
    diagnostics: list[TsDiagnostic] = field(default_factory=list)
    error_count: int = 0
    warning_count: int = 0
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _resolve_target_dir(workspace_root: Path, target_path: str) -> Path:
    """Resolve ``target_path`` strictly inside ``workspace_root`` to a start directory."""
    root = workspace_root.expanduser().resolve()
    if not root.is_dir():
        raise ValueError("The workspace folder does not exist.")
    cleaned = (target_path or "").strip()
    if not cleaned:
        return root

    rel = validate_repo_relative_path(cleaned, allow_sensitive=True)
    candidate = (root / rel).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError("Target path escapes the workspace root.") from exc

    if candidate.is_dir():
        return candidate
    parent = candidate.parent
    try:
        parent.relative_to(root)
    except ValueError as exc:
        logger.debug("ts_diagnostics: parent {} outside root {} ({})", parent, root, exc)
        return root
    return parent if parent.is_dir() else root


def find_nearest_tsconfig(workspace_root: str | Path, target_path: str = "") -> Path | None:
    """Walk upward from ``target_path`` to ``workspace_root`` for ``tsconfig.json``.

    Never traverses above ``workspace_root``. Raises ``ValueError`` if
    ``target_path`` attempts to escape ``workspace_root``.
    """
    root = Path(workspace_root).expanduser().resolve()
    current = _resolve_target_dir(root, target_path)
    while True:
        candidate = current / "tsconfig.json"
        if candidate.is_file():
            resolved = candidate.resolve()
            try:
                resolved.relative_to(root)
            except ValueError as exc:
                logger.debug(
                    "ts_diagnostics: tsconfig {} escapes root {} ({})", resolved, root, exc
                )
                return None
            return resolved
        if current == root or current.parent == current:
            return None
        current = current.parent


def resolve_tsc_binary(tsconfig_dir: Path, workspace_root: Path) -> list[str] | None:
    """Locate local ``node_modules/.bin/tsc`` (inside the workspace) or ``tsc`` on PATH."""
    root = workspace_root.resolve()
    current = tsconfig_dir.resolve()
    names = ("tsc.cmd", "tsc.exe", "tsc") if os.name == "nt" else ("tsc",)

    while True:
        bin_dir = current / "node_modules" / ".bin"
        for name in names:
            cand = bin_dir / name
            if cand.is_file():
                return [str(cand)]
        js_entry = current / "node_modules" / "typescript" / "bin" / "tsc"
        if js_entry.is_file():
            node_bin = shutil.which("node")
            if node_bin:
                return [node_bin, str(js_entry)]
        if current == root or current.parent == current:
            break
        current = current.parent

    on_path = shutil.which("tsc")
    return [on_path] if on_path else None


def _normalize_diag_file(raw_file: str, project_dir: Path, workspace_root: Path) -> str:
    text = raw_file.strip()
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = (project_dir / candidate).resolve()
    else:
        candidate = candidate.resolve()
    try:
        return candidate.relative_to(workspace_root.resolve()).as_posix()
    except ValueError as exc:
        logger.debug("ts_diagnostics: diagnostic path {} outside workspace ({})", candidate, exc)
        return text.replace("\\", "/")


def parse_tsc_output(
    output: str,
    project_dir: Path,
    workspace_root: Path,
    *,
    max_items: int = MAX_DIAGNOSTICS,
) -> tuple[list[TsDiagnostic], bool]:
    """Parse ``tsc --noEmit --pretty false`` output into structured diagnostics."""
    diagnostics: list[TsDiagnostic] = []
    truncated = False
    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = _PAREN_DIAG_RE.match(line) or _COLON_DIAG_RE.match(line)
        if not match:
            continue
        if len(diagnostics) >= max_items:
            truncated = True
            break
        diagnostics.append(
            TsDiagnostic(
                file=_normalize_diag_file(match.group("file"), project_dir, workspace_root),
                line=int(match.group("line")),
                col=int(match.group("col")),
                code=match.group("code"),
                severity=match.group("severity"),
                message=match.group("message").strip(),
            )
        )
    return diagnostics, truncated


def run_typescript_diagnostics(
    workspace_root: str | Path,
    target_path: str = "",
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
) -> TsDiagnosticsResult:
    """Run read-only TypeScript type-checking for the nearest project in ``workspace_root``."""
    root = Path(workspace_root).expanduser()
    if not root.is_dir():
        return TsDiagnosticsResult(available=False, reason="The workspace folder is missing.")
    resolved_root = root.resolve()

    tsconfig = find_nearest_tsconfig(resolved_root, target_path)
    if tsconfig is None:
        return TsDiagnosticsResult(
            available=False,
            reason="No tsconfig.json found inside the workspace.",
        )

    rel_tsconfig = tsconfig.relative_to(resolved_root).as_posix()
    tsc_cmd = resolve_tsc_binary(tsconfig.parent, resolved_root)
    if tsc_cmd is None:
        return TsDiagnosticsResult(
            available=False,
            reason="TypeScript compiler (tsc) is not installed.",
            tsconfig=rel_tsconfig,
        )

    bounded_timeout = max(1.0, min(float(timeout), 60.0))
    cmd = [*tsc_cmd, "--noEmit", "--pretty", "false", "-p", str(tsconfig)]
    try:
        completed = subprocess.run(
            cmd,
            cwd=str(tsconfig.parent),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=bounded_timeout,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except FileNotFoundError as exc:
        logger.info("ts_diagnostics: tsc binary not found ({})", exc)
        return TsDiagnosticsResult(
            available=False,
            reason="TypeScript compiler (tsc) is not installed.",
            tsconfig=rel_tsconfig,
        )
    except subprocess.TimeoutExpired:
        logger.info("TypeScript diagnostics timed out after {}s for {}", bounded_timeout, tsconfig)
        return TsDiagnosticsResult(
            available=False,
            reason="TypeScript compiler timed out.",
            tsconfig=rel_tsconfig,
        )

    combined = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
    diagnostics, truncated = parse_tsc_output(combined, tsconfig.parent, resolved_root)
    error_count = sum(1 for item in diagnostics if item.severity == "error")
    warning_count = sum(1 for item in diagnostics if item.severity == "warning")
    return TsDiagnosticsResult(
        available=True,
        tsconfig=rel_tsconfig,
        diagnostics=diagnostics,
        error_count=error_count,
        warning_count=warning_count,
        truncated=truncated,
    )


__all__ = [
    "DEFAULT_TIMEOUT_S",
    "MAX_DIAGNOSTICS",
    "TsDiagnostic",
    "TsDiagnosticsResult",
    "find_nearest_tsconfig",
    "parse_tsc_output",
    "resolve_tsc_binary",
    "run_typescript_diagnostics",
]
