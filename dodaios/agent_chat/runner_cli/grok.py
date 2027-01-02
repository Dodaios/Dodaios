"""Grok Build planning, model catalog and background-task tracking."""

from __future__ import annotations

import json
import re
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from dodaios.agent_chat import dodaios_harness, mcp_mounts
from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.cli_catalog import catalog_key
from dodaios.agent_chat.effort import (
    ORDER,
)
from dodaios.agent_chat.permissions import (
    normalize_permission,
)
from dodaios.agent_chat.runner_cli.base import (
    _REMOTE_PLANNING,
    CLI_BINARIES,
    CliPlan,
    CliUnavailable,
    _argv_prompt,
    _identity_message,
    _resolved_cwd,
    log,
)
from dodaios.agent_chat.runner_cli.claude import identity_turn_flags
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.response_style import KEEP_GOING_ON_TOOL_FAILURE

#: The unified CLI's account list, kept as long as the other CLIs' lists.
_UNIFIED_CATALOG_TTL_S = 600.0
_UNIFIED_CATALOG: dict[str, Any] = {"key": "", "at": 0.0, "rows": None}


def grok_argv_prefix() -> list[str]:
    binary = _rc._which(*CLI_BINARIES["grok-cli"])
    if not binary:
        raise CliUnavailable("Grok Build (grok) is not installed or not on PATH.")
    return [binary]


def plan_grok(
    *,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    permission_mode: str,
    resume: str | None,
    identity: dodaios_harness.Identity | None = None,
) -> CliPlan:
    # Grok Build takes the prompt on argv, so the identity rides in front of
    # it — the compact cut, and only on a fresh conversation.
    prompt = _identity_message("grok-cli", prompt, identity, resume)
    mode = normalize_permission("grok-cli", permission_mode)
    work = _resolved_cwd(cwd)
    after_turn = None
    if not _REMOTE_PLANNING.get():
        if identity is not None:
            # grok has no --mcp-config; a project `.grok/config.toml` is how
            # print-mode actually sees Jarvis' tools (gmail, calendar, the rest).
            dodaios_harness.install_grok_jarvis_mcp(work, identity.session_id)
        else:
            mounted = mcp_mounts.mount_grok_jarvis_mcp(work)
            if mounted is not None:
                _, after_turn = mounted
    argv = [
        *_rc.grok_argv_prefix(),
        "--no-auto-update",
        "--no-alt-screen",
        "--output-format",
        "streaming-messages-json",
        "--include-partial-messages",
        "--cwd",
        str(work),
    ]
    if mode == "plan":
        argv += ["--permission-mode", "plan"]
    else:
        # Print-mode grok cannot answer a permission prompt. default and
        # acceptEdits therefore decline MCP tools (live Morning Briefing,
        # 2026-09-17: jarvis__gmail "Tool not found" / cancelled) and abort
        # the whole turn (live Bot ersteller, 2026-09-17: run_terminal_command
        # "User cancelled"). Jarvis' gateway still gates every call.
        argv += ["--always-approve"]
    argv += ["--rules", KEEP_GOING_ON_TOOL_FAILURE]
    if identity is not None:
        argv += identity_turn_flags("grok-cli", identity)
    if model:
        argv += ["-m", model]
    if effort:
        argv += ["--reasoning-effort", effort]
    if resume:
        argv += ["-r", resume]
        sid = resume
    else:
        sid = str(uuid.uuid4())
        argv += ["--session-id", sid]
    argv += ["-p", _argv_prompt(argv, prompt)]
    env = dodaios_harness.apply_env(_rc._account_env("grok-build"))
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return CliPlan(argv, env, None, "claude", sid, after_turn=after_turn)


def parse_grok_models(text: str) -> list[str] | None:
    """Model ids from ``grok models``, or ``None`` when it named no account's.

    The command prints ``Available models:`` and one bulleted id per line. Signed
    out it still prints a placeholder list under "You are not authenticated.",
    which is not what any account can pick.
    """
    if "not authenticated" in text.lower():
        return None
    _, found, listed = text.partition("Available models:")
    if not found:
        return None
    ids = re.findall(r"^\s*[*-]\s+(\S+)", listed, flags=re.MULTILINE)
    return list(dict.fromkeys(ids)) or None


def _read_unified_models(timeout_s: float = 20.0) -> list[dict[str, Any]] | None:
    """The unified CLI's own list: Grok plus the third-party models of the plan.

    Asked from the CLI, because ``models_cache.json`` may still hold the list
    the 1.x CLI left behind. Blocking: call it off the event loop.
    """
    try:
        argv = [*_rc.grok_argv_prefix(), "models"]
    except CliUnavailable as exc:
        log.debug("agent chat: grok models unavailable: %s", exc)
        return None
    env = _rc._account_env("grok-build")
    key = catalog_key(argv, env, Path.home())
    now = time.monotonic()
    if _UNIFIED_CATALOG["key"] == key and now - _UNIFIED_CATALOG["at"] < _UNIFIED_CATALOG_TTL_S:
        return _UNIFIED_CATALOG["rows"]
    ids: list[str] | None = None
    try:
        proc = subprocess.run(  # noqa: S603 — fixed argv, no shell
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env=env,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        ids = parse_grok_models(proc.stdout or "")
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("agent chat: grok models failed: %s", exc)
    if not ids:
        # Not kept: the next read must see a sign-in that just finished.
        return None
    rows = [{"id": model, "label": model} for model in ids]
    _UNIFIED_CATALOG.update(key=key, at=now, rows=rows)
    return rows


def read_grok_models() -> list[dict[str, Any]] | None:
    """The models the signed-in Grok Build account can pick.

    The unified CLI (2.x) is asked for its list; 1.x publishes a file. Names
    and effort levels of models the file also knows are taken from there.
    """
    from dodaios.agent_chat import model_lists
    from dodaios.grok_build_auth import UNIFIED_MAJOR, installed_grok_major

    cached = _read_grok_models_file()
    major = installed_grok_major()
    if major is None or major < UNIFIED_MAJOR:
        models = cached
    else:
        known = {row["id"]: row for row in cached or []}
        listed = _read_unified_models()
        models = [known.get(row["id"], row) for row in listed] if listed else None
    if models:
        model_lists.remember("grok-cli", models)
    return models


def _effort_choices(levels: Any) -> list[str]:
    """The efforts a model accepts, weakest first, after "" (the CLI's own)."""
    seen: list[str] = []
    for level in levels or []:
        if isinstance(level, dict):
            value = str(level.get("value") or level.get("id") or "")
        else:
            value = str(level)
        value = value.strip().lower()
        if value and value not in seen:
            seen.append(value)
    ordered = [level for level in ORDER if level in seen]
    ordered += [level for level in seen if level not in ordered]
    return ["", *ordered] if ordered else []


def _default_effort_choice(info: dict[str, Any]) -> str:
    """The model's declared default effort from ``models_cache.json``, else ``""``."""
    for entry in info.get("reasoning_efforts") or []:
        if isinstance(entry, dict) and entry.get("default") is True:
            val = str(entry.get("value") or entry.get("id") or "").strip().lower()
            if val:
                return val
    raw = info.get("reasoning_effort") or info.get("default_reasoning_effort")
    return raw.strip().lower() if isinstance(raw, str) and raw.strip() else ""


def _cached_model_row(entry: Any) -> dict[str, Any] | None:
    """One ``models_cache.json`` entry as a picker row; ``None`` when not offered."""
    if not isinstance(entry, dict):
        return None
    info = entry.get("info")
    if not isinstance(info, dict):
        info = entry
    slug = str(info.get("id") or info.get("model") or "").strip()
    if not slug or info.get("hidden") is True:
        return None
    row: dict[str, Any] = {
        "id": slug,
        "label": str(info.get("name") or slug),
        "efforts": _effort_choices(info.get("reasoning_efforts")),
    }
    default_eff = _default_effort_choice(info)
    if default_eff:
        row["default_effort"] = default_eff
    note = str(info.get("description") or "").strip()
    if note:
        row["note"] = note
    return row


def _read_grok_models_file() -> list[dict[str, Any]] | None:
    """Grok Build's account catalog from ``$GROK_HOME/models_cache.json``.

    The CLI refreshes that file itself. It is the same list the Grok Build
    picker shows for this login (verified against grok 1.0.40: a dict of
    model id to ``{info: {id, name, hidden, reasoning_efforts}}``). ``None``
    when the file is missing or unreadable — the caller keeps
    ``GROK_BUILD_MODELS``.
    """
    env = _rc._account_env("grok-build")
    home = Path(env.get("GROK_HOME") or Path.home() / ".grok")
    path = home / "models_cache.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.debug("agent chat: grok models cache unreadable at %s: %s", path, exc)
        return None
    models = data.get("models") if isinstance(data, dict) else None
    if isinstance(models, dict):
        entries = list(models.values())
    elif isinstance(models, list):
        entries = models
    else:
        return None
    rows = [row for row in map(_cached_model_row, entries) if row is not None]
    return rows or None


def _extract_grok_entries(
    raw: Any, *, prefix: str, skip_non_invocable: bool = False
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        if skip_non_invocable and entry.get("userInvocable") is False:
            continue
        name = str(entry.get("name") or "").strip().lstrip(prefix)
        if name:
            out.append({"name": name, "description": str(entry.get("description") or "").strip()})
    return out


def read_grok_inspect(
    folder: Path | None = None, *, timeout_s: float = 10.0
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    """Ask ``grok inspect --json`` for this folder's user-invocable skills and agents.

    Runs locally with no model call (under a second). Returns ``(skills, agents)``
    where each row is ``{"name", "description"}``, or ``None`` when the CLI is
    unavailable or returns invalid output so callers fall back to disk.
    """
    try:
        argv = [*_rc.grok_argv_prefix(), "--no-auto-update", "inspect", "--json"]
    except CliUnavailable as exc:
        log.debug("agent chat: grok inspect skipped (%s)", exc)
        return None
    env = dodaios_harness.apply_env(_rc._account_env("grok-build"))
    env.setdefault("PYTHONIOENCODING", "utf-8")
    cwd = str(folder) if folder and folder.is_dir() else None
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            timeout=timeout_s,
            env=env,
            cwd=cwd,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("agent chat: grok inspect unavailable (%s)", type(exc).__name__)
        return None
    if proc.returncode != 0:
        return None
    try:
        data = json.loads(proc.stdout.decode("utf-8", errors="replace"))
    except ValueError as exc:
        log.debug("agent chat: grok inspect returned invalid JSON (%s)", exc)
        return None
    if not isinstance(data, dict):
        return None
    skills = _extract_grok_entries(data.get("skills"), prefix="/", skip_non_invocable=True)
    agents = _extract_grok_entries(data.get("agents"), prefix="@")
    return skills, agents


def read_grok_usage(folder: Path | None = None, *, timeout_s: float = 10.0) -> str:
    """Run ``grok usage`` read-only and return its plain-text summary."""
    argv = [*_rc.grok_argv_prefix(), "--no-auto-update", "usage"]
    env = dodaios_harness.apply_env(_rc._account_env("grok-build"))
    env.setdefault("PYTHONIOENCODING", "utf-8")
    cwd = str(folder) if folder and folder.is_dir() else None
    proc = subprocess.run(
        argv,
        capture_output=True,
        timeout=timeout_s,
        env=env,
        cwd=cwd,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    err = proc.stderr.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0 and not out:
        return err or f"grok usage exited with status {proc.returncode}."
    return out or err or "No usage data returned."
