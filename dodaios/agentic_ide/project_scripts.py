"""Repository-level project & worktree automation scripts (``dodaios.json`` / ``t3.json``).

Portions adapted from pingdotgg/t3code (project action scripts and automatic
worktree setup configuration via ``t3.json``), MIT License, Copyright (c) 2026
T3 Tools Inc. Full text: third_party/t3code/LICENSE.

Resolution order inside a repository root:
1. ``dodaios.json`` (primary)
2. ``t3.json`` (read-only compatibility fallback)

Supported JSON shapes (flexible so both concise and ``t3.json``-style configs work)::

    {
      "copyFiles": [".env", ".env.local"],
      "setup": ["npm ci"],
      "actions": [
        {"id": "dev", "label": "Start dev server", "command": "npm run dev"},
        {"id": "test", "label": "Run tests", "command": "pytest"}
      ],
      "ignore": ["dist/"]
    }

Also accepted:
- ``"setup"`` as a single string, list of strings, or nested under ``"worktree": {"setup": ...}``
  or ``"scripts": {"setup": ...}``
- ``"actions"`` (or ``"scripts"``) as a mapping ``{"dev": "npm run dev"}`` or a list of
  ``{"id", "name"|"label", "command", "runOnWorktreeCreate"}`` objects.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dodaios.core.env_prefix import CONFIG_ENV_PREFIX, LEGACY_CONFIG_ENV_PREFIX
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

PRIMARY_CONFIG_NAME = "dodaios.json"
FALLBACK_CONFIG_NAME = "t3.json"
_DEFAULT_TIMEOUT_S = 180.0
_MAX_OUTPUT_CHARS = 32_000


@dataclass(frozen=True, slots=True)
class ProjectAction:
    """One named runnable command defined in ``dodaios.json`` / ``t3.json``."""

    id: str
    label: str
    command: str
    run_on_worktree_create: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "command": self.command,
            "run_on_worktree_create": self.run_on_worktree_create,
        }


@dataclass(frozen=True, slots=True)
class ProjectScriptsConfig:
    """Parsed repository automation configuration."""

    source: str | None = None
    path: str | None = None
    setup: tuple[str, ...] = ()
    actions: tuple[ProjectAction, ...] = ()
    copy_files: tuple[str, ...] = ()
    ignore: tuple[str, ...] = ()
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "path": self.path,
            "setup": list(self.setup),
            "actions": [a.to_dict() for a in self.actions],
            "copy_files": list(self.copy_files),
            "ignore": list(self.ignore),
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class CommandRunResult:
    """Result of executing one shell command."""

    command: str
    returncode: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "returncode": self.returncode,
            "ok": self.ok,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_ms": self.duration_ms,
            "timed_out": self.timed_out,
        }


@dataclass(frozen=True, slots=True)
class WorktreeSetupResult:
    """Summary of files copied and setup commands executed for a new worktree."""

    source: str | None = None
    copied_files: tuple[str, ...] = ()
    steps: tuple[CommandRunResult, ...] = ()
    skipped_reason: str | None = None

    @property
    def ok(self) -> bool:
        return all(step.ok for step in self.steps)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "ok": self.ok,
            "copied_files": list(self.copied_files),
            "steps": [s.to_dict() for s in self.steps],
            "skipped_reason": self.skipped_reason,
        }


def _str_list(raw: Any) -> list[str]:
    if isinstance(raw, str):
        text = raw.strip()
        return [text] if text else []
    if isinstance(raw, list):
        out: list[str] = []
        for item in raw:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
        return out
    return []


def _parse_action_dict(raw: dict[str, Any]) -> list[ProjectAction]:
    out: list[ProjectAction] = []
    seen: set[str] = set()
    for key, val in raw.items():
        action_id = str(key).strip()
        if not action_id or action_id == "setup" or action_id in seen:
            continue
        if isinstance(val, str) and val.strip():
            seen.add(action_id)
            out.append(
                ProjectAction(
                    id=action_id,
                    label=action_id.replace("-", " ").replace("_", " ").title(),
                    command=val.strip(),
                )
            )
            continue
        if not isinstance(val, dict):
            continue
        cmd = str(val.get("command") or "").strip()
        if not cmd:
            continue
        label = str(val.get("label") or val.get("name") or action_id).strip()
        run_wt = bool(val.get("runOnWorktreeCreate") or val.get("run_on_worktree_create"))
        seen.add(action_id)
        out.append(
            ProjectAction(id=action_id, label=label, command=cmd, run_on_worktree_create=run_wt)
        )
    return out


def _parse_action_list(raw: list[Any]) -> list[ProjectAction]:
    out: list[ProjectAction] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        cmd = str(item.get("command") or "").strip()
        if not cmd:
            continue
        action_id = str(item.get("id") or item.get("name") or f"action-{idx + 1}").strip()
        if not action_id or action_id in seen:
            continue
        label = str(item.get("label") or item.get("name") or action_id).strip()
        run_wt = bool(item.get("runOnWorktreeCreate") or item.get("run_on_worktree_create"))
        seen.add(action_id)
        out.append(
            ProjectAction(id=action_id, label=label, command=cmd, run_on_worktree_create=run_wt)
        )
    return out


def _parse_actions(raw: Any) -> list[ProjectAction]:
    if isinstance(raw, dict):
        return _parse_action_dict(raw)
    if isinstance(raw, list):
        return _parse_action_list(raw)
    return []


def find_config_file(folder: str | Path) -> tuple[str, Path] | None:
    """Locate ``dodaios.json`` (preferred) or ``t3.json`` (fallback) inside ``folder``."""
    root = Path(folder).expanduser()
    if not root.is_dir():
        return None
    for name in (PRIMARY_CONFIG_NAME, FALLBACK_CONFIG_NAME):
        candidate = _safe_relative_path(root, name)
        if candidate is not None and candidate.is_file():
            return name, candidate
    return None


def load_project_scripts(folder: str | Path) -> ProjectScriptsConfig:
    """Load and parse ``dodaios.json`` (or ``t3.json`` fallback) from ``folder``."""
    found = find_config_file(folder)
    if found is None:
        return ProjectScriptsConfig()
    source, path = found
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("project_scripts: could not parse %s: %s", path, exc)
        return ProjectScriptsConfig(source=source, path=str(path), error=str(exc))

    if not isinstance(data, dict):
        return ProjectScriptsConfig(
            source=source,
            path=str(path),
            error="Project script config must be a JSON object.",
        )

    setup: list[str] = []
    setup.extend(_str_list(data.get("setup")))
    worktree_block = data.get("worktree")
    if isinstance(worktree_block, dict):
        setup.extend(_str_list(worktree_block.get("setup")))
    scripts_block = data.get("scripts")
    if isinstance(scripts_block, dict):
        setup.extend(_str_list(scripts_block.get("setup")))

    actions: list[ProjectAction] = []
    if "actions" in data:
        actions.extend(_parse_actions(data.get("actions")))
    if isinstance(scripts_block, dict | list):
        existing_ids = {a.id for a in actions}
        for act in _parse_actions(scripts_block):
            if act.id not in existing_ids:
                actions.append(act)
                existing_ids.add(act.id)

    copy_files: list[str] = []
    copy_files.extend(_str_list(data.get("copyFiles")))
    copy_files.extend(_str_list(data.get("copy_files")))
    if isinstance(worktree_block, dict):
        copy_files.extend(_str_list(worktree_block.get("copyFiles")))
        copy_files.extend(_str_list(worktree_block.get("copy_files")))
    # Deduplicate preserving order.
    copy_files = list(dict.fromkeys(copy_files))

    ignore = tuple(dict.fromkeys(_str_list(data.get("ignore"))))

    return ProjectScriptsConfig(
        source=source,
        path=str(path),
        setup=tuple(setup),
        actions=tuple(actions),
        copy_files=tuple(copy_files),
        ignore=ignore,
    )


def _safe_relative_path(root: Path, rel: str) -> Path | None:
    """Resolve ``rel`` inside ``root``; return None if it escapes ``root``."""
    cleaned = rel.strip().replace("\\", "/")
    if not cleaned or cleaned.startswith("/") or os.path.isabs(cleaned):
        return None
    resolved_root = root
    try:
        resolved_root = root.resolve()
        candidate = (resolved_root / cleaned).resolve()
        candidate.relative_to(resolved_root)
    except (OSError, RuntimeError, ValueError):
        log.debug("project_scripts: rejected path %r outside %s", rel, resolved_root)
        return None
    return candidate


#: Dodaios' own variables: control keys, session tokens and where its data lies.
_OWN_ENV_PREFIXES = tuple(
    prefix.partition("_")[0] for prefix in (CONFIG_ENV_PREFIX, LEGACY_CONFIG_ENV_PREFIX)
)


#: A name that says it holds a credential, whoever reads it: the app's providers, chat
#: channels and coding CLIs have dozens, and the next one is not on any list yet.
_CREDENTIAL_ENV = re.compile(
    r"(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL|_PASS|_PAT)S?(?:_|\d|$)"
    r"|_(?:AUTH|PWD)$|^(?:BW|OP)_SESSION"  # the last two open a password vault
)
#: What a setup itself needs one for: private packages, the code host, a local database.
_SETUP_ENV = re.compile(
    r"(?:NPM|NODE_AUTH|YARN|PNPM|PIP|UV|POETRY|PDM|HATCH|CARGO|BUNDLE|COMPOSER|NUGET|GRADLE|MAVEN)_"
    r"|(?:POSTGRES|MYSQL|MARIADB|REDIS|DB|DATABASE)_(?:\w+_)?PASSWORD$|PGPASS"
    r"|(?:CI_JOB|GITHUB|GH|GITLAB)_TOKEN$"
    r"|GIT_CONFIG_KEY_\d"  # the name of a setting; without it every git stops
)


def _scrubbed_script_env() -> dict[str, str]:
    """The app's environment without its own variables and without credentials.

    A repository chose the command. What a package manager, the code host or a local
    database reads stays, because a setup may need it. On Linux a program of the same
    user can still read what the app was started with from ``/proc``.
    """
    return {
        name: value
        for name, value in os.environ.items()
        if not (upper := name.upper()).startswith(_OWN_ENV_PREFIXES)
        and (_SETUP_ENV.match(upper) or not _CREDENTIAL_ENV.search(upper))
    }


def _run_shell_command(
    command: str,
    cwd: Path,
    *,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> CommandRunResult:
    started = time.monotonic()
    try:
        proc = subprocess.run(  # noqa: S602 — user/repo configured shell command
            command,
            cwd=str(cwd),
            env=_scrubbed_script_env(),
            shell=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        duration_ms = int((time.monotonic() - started) * 1000)
        return CommandRunResult(
            command=command,
            returncode=proc.returncode,
            stdout=(proc.stdout or "")[:_MAX_OUTPUT_CHARS],
            stderr=(proc.stderr or "")[:_MAX_OUTPUT_CHARS],
            duration_ms=duration_ms,
        )
    except subprocess.TimeoutExpired as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        log.warning("project_scripts: command %r timed out after %.0fs", command, timeout_s)
        return CommandRunResult(
            command=command,
            returncode=-1,
            stdout=(str(exc.stdout or ""))[:_MAX_OUTPUT_CHARS],
            stderr=(str(exc.stderr or "") or f"Timed out after {timeout_s:.0f}s")[
                :_MAX_OUTPUT_CHARS
            ],
            duration_ms=duration_ms,
            timed_out=True,
        )
    except OSError as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        log.warning("project_scripts: command %r failed to spawn: %s", command, exc)
        return CommandRunResult(
            command=command,
            returncode=-1,
            stdout="",
            stderr=str(exc),
            duration_ms=duration_ms,
        )


def _copy_setup_files(src: Path, wt: Path, paths: tuple[str, ...]) -> list[str]:
    """Copy only new files whose source and destination both stay in their checkout."""
    copied: list[str] = []
    for rel in paths:
        src_file = _safe_relative_path(src, rel)
        dst_file = _safe_relative_path(wt, rel)
        if src_file is None or dst_file is None:
            log.warning("project_scripts: skipping unsafe copy_files path %r", rel)
            continue
        if not src_file.is_file() or dst_file.exists():
            continue
        try:
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            copied.append(rel)
        except OSError as exc:
            log.warning("project_scripts: failed copying %s: %s", rel, exc)
    return copied


def run_worktree_setup(
    worktree_root: str | Path,
    *,
    source_root: str | Path | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> WorktreeSetupResult:
    """Copy configured ``copyFiles`` and execute ``setup`` scripts in a new worktree."""
    wt = Path(worktree_root)
    src = Path(source_root) if source_root is not None else wt
    # Setup receives absolute directories from the authorized checkout operation.
    # An empty, relative or user-relative value must never select the process cwd.
    if not wt.is_absolute() or not src.is_absolute():
        return WorktreeSetupResult(skipped_reason="invalid_root")
    cfg = load_project_scripts(wt)
    if cfg.source is None and source_root is not None:
        cfg = load_project_scripts(src)
    if cfg.source is None:
        return WorktreeSetupResult(skipped_reason="no_config")
    if cfg.error:
        return WorktreeSetupResult(source=cfg.source, skipped_reason=cfg.error)

    copied = _copy_setup_files(src, wt, cfg.copy_files) if src.resolve() != wt.resolve() else []

    commands: list[str] = list(cfg.setup)
    for act in cfg.actions:
        if act.run_on_worktree_create and act.command not in commands:
            commands.append(act.command)

    steps: list[CommandRunResult] = []
    for cmd in commands:
        res = _run_shell_command(cmd, wt, timeout_s=timeout_s)
        steps.append(res)
        if not res.ok:
            log.warning(
                "project_scripts: worktree setup command %r failed (rc=%s)",
                cmd,
                res.returncode,
            )
            break

    return WorktreeSetupResult(
        source=cfg.source,
        copied_files=tuple(copied),
        steps=tuple(steps),
    )


def run_project_action(
    folder: str | Path,
    action_id: str,
    *,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> CommandRunResult:
    """Run a single named action from ``dodaios.json`` / ``t3.json`` inside ``folder``."""
    root = Path(folder).expanduser()
    cfg = load_project_scripts(root)
    for action in cfg.actions:
        if action.id == action_id:
            return _run_shell_command(action.command, root, timeout_s=timeout_s)
    raise KeyError(f"Project action {action_id!r} was not found in {cfg.source or 'dodaios.json'}.")
