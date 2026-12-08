"""Coding-thread slash commands for non-Claude CLI providers.

Claude Code and GLM run over an interactive ``stream-json`` control channel
that parses and executes slash commands inside the CLI itself. Other coding
CLIs run in headless/print mode (or ACP) where session-control commands such as
``/model``, ``/effort``, ``/plan``, ``/permissions``, ``/rename``, ``/status``,
``/diff``, ``/usage`` and Codex ``/compact`` are not parsed from a raw prompt
string.

This module is the single source of truth for:

* which thread-owned slash commands each coding-thread runner advertises in
  ``typeahead`` (never advertising a command the runner cannot honour);
* executing immediate local commands (updating the session row, emitting
  ``session_updated`` and a ``notice`` event without spending an LLM turn);
* rewriting prompt-backed commands (``/plan <task>``, ``/ask <prompt>``,
  Codex ``/init`` and ``/prompts:<name>``, Cursor ``.cursor/commands/*.md``)
  before dispatching the turn to the CLI.
"""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat import thread_clear
from dodaios.agent_chat.effort import ORDER as EFFORT_ORDER
from dodaios.agent_chat.permissions import normalize_permission, permission_ids
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

__all__ = [
    "COMMAND_NOTICE_KIND",
    "CommandOutcome",
    "ParsedCommand",
    "execute",
    "handover_suggestion",
    "handles",
    "parse",
    "parse_teamwork_args",
    "register_team_starter",
    "suggestions_for",
    "teamwork_suggestion",
]

#: Notice ``kind`` emitted for coding-thread slash command output.
COMMAND_NOTICE_KIND: Final[str] = "thread_command"

#: Runners handled by Claude Code's native stream-json slash runtime.
_CLAUDE_NATIVE: Final[frozenset[str]] = frozenset({"claude-cli", "glm-cli"})

#: Coding-thread runners that accept ``--model`` / model selection.
_MODEL_RUNNERS: Final[frozenset[str]] = frozenset(
    {
        "codex-cli",
        "agy-cli",
        "grok-cli",
        "opencode-cli",
        "kimi-cli",
        "cursor-cli",
        "devin-cli",
    }
)

#: Coding-thread runners that accept reasoning effort.
_EFFORT_RUNNERS: Final[frozenset[str]] = frozenset({"codex-cli", "agy-cli", "grok-cli"})

#: Coding-thread runners that support a ``plan`` permission mode.
_PLAN_RUNNERS: Final[frozenset[str]] = frozenset(
    {
        "codex-cli",
        "agy-cli",
        "grok-cli",
        "opencode-cli",
        "kimi-cli",
        "cursor-cli",
        "devin-cli",
    }
)

#: Coding-thread runners with selectable permission modes.
_PERMISSION_RUNNERS: Final[frozenset[str]] = frozenset(
    {
        "codex-cli",
        "agy-cli",
        "grok-cli",
        "opencode-cli",
        "cursor-cli",
        "devin-cli",
    }
)

#: All non-Claude coding-thread runners handled by this module.
_SUPPORTED_RUNNERS: Final[frozenset[str]] = frozenset(
    {
        "codex-cli",
        "agy-cli",
        "grok-cli",
        "opencode-cli",
        "kimi-cli",
        "cursor-cli",
        "devin-cli",
        "dsh-cli",
    }
)

_TITLE_MAX_CHARS: Final[int] = 120
_DIFF_MAX_CHARS: Final[int] = 4000
_COMMAND_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*/([A-Za-z0-9][\w:.\-]*)(?:\s+(.*))?$", re.DOTALL
)
_CODEX_INIT_PROMPT: Final[str] = (
    "Inspect this repository and create or update AGENTS.md with concise, accurate "
    "contributor and coding-agent instructions covering project structure, build and "
    "test commands, conventions, and pitfalls."
)


@dataclass(frozen=True, slots=True)
class ParsedCommand:
    name: str
    args: str


@dataclass(frozen=True, slots=True)
class CommandOutcome:
    """Result of handling a coding-thread slash command.

    * ``handled=True, prompt=None`` — the command finished locally (no LLM turn).
    * ``handled=True, prompt="..."`` — the command updated session state and/or
      rewrote the prompt to be sent as a normal CLI turn.
    * ``handled=False`` — not a thread-owned command; pass the original text through.
    """

    handled: bool
    prompt: str | None = None
    display_text: str | None = None


def parse(text: str) -> ParsedCommand | None:
    """Split ``/name [args]`` from the start of ``text``, or ``None``."""
    match = _COMMAND_RE.match(text or "")
    if match is None:
        return None
    return ParsedCommand(name=match.group(1).lower(), args=(match.group(2) or "").strip())


def _canonical_name(name: str) -> str:
    if name == "models":
        return "model"
    if name == "title":
        return "rename"
    if name == "handoff":
        return "handover"
    if name == "team":
        return "teamwork"
    return name


def handover_suggestion() -> Any:
    """The ``/handover`` row offered on every coding-thread runner."""
    from dodaios.agent_chat.typeahead import GROUP_CLI, Suggestion

    return Suggestion(
        value="handover",
        label="handover",
        hint="Hand over this thread's context to another agent/model or a fresh session",
        kind="command",
        group=GROUP_CLI,
        argument_hint="[agent or model]",
        aliases=("handoff",),
    )


def teamwork_suggestion() -> Any:
    """The ``/teamwork`` row offered on every coding-thread runner."""
    from dodaios.agent_chat.typeahead import GROUP_CLI, Suggestion

    return Suggestion(
        value="teamwork",
        label="teamwork",
        hint="Start a multi-agent team thread on a task, or open team setup",
        kind="command",
        group=GROUP_CLI,
        argument_hint="[--mode peers|planner_builder] [task]",
        aliases=("team",),
    )


def parse_teamwork_args(args: str) -> tuple[str, str]:
    """Extract ``(mode, task)`` from ``/teamwork [--mode peers|planner_builder] <task>``."""
    rest = (args or "").strip()
    mode = "peers"
    while rest.startswith("--"):
        head, _, tail = rest.partition(" ")
        flag = head.lower()
        tail = tail.lstrip()
        if flag in {"--peers", "--peer"}:
            mode = "peers"
            rest = tail
        elif flag in {"--planned", "--planner-builder", "--planner_builder", "--plan"}:
            mode = "planner_builder"
            rest = tail
        elif flag == "--mode":
            val, _, after = tail.partition(" ")
            low = val.lower()
            if low in {"peers", "peer"}:
                mode = "peers"
            elif low in {"planner_builder", "planner-builder", "planned", "plan"}:
                mode = "planner_builder"
            else:
                break
            rest = after.lstrip()
        else:
            break
    return mode, rest.strip()


def _cursor_command_file(name: str, cwd: str | Path | None) -> Path | None:
    """Resolve ``.cursor/commands/<name>.md`` in project or user home."""
    candidates: list[Path] = []
    if cwd:
        candidates.append(Path(cwd).expanduser() / ".cursor" / "commands")
    candidates.append(Path.home() / ".cursor" / "commands")
    for base in candidates:
        if not base.is_dir():
            continue
        direct = base / f"{name}.md"
        if direct.is_file():
            return direct
    return None


def _codex_prompt_file(name: str) -> Path | None:
    """Resolve ``$CODEX_HOME/prompts/<stem>.md`` for ``prompts:<stem>``."""
    if not name.startswith("prompts:"):
        return None
    stem = name.split(":", 1)[1].strip()
    if not stem or "/" in stem or "\\" in stem or ".." in stem:
        return None
    from dodaios.agent_chat.typeahead import codex_home

    path = codex_home() / "prompts" / f"{stem}.md"
    return path if path.is_file() else None


def _expand_markdown_template(path: Path, args: str) -> str:
    """Read a Markdown command/prompt template and substitute ``$ARGUMENTS`` / ``$1..$9``."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    body = raw
    if body.startswith("---"):
        end = body.find("\n---", 3)
        if end != -1:
            body = body[end + 4 :]
    body = body.strip()
    if not body:
        return args
    parts = args.split() if args else []
    replaced = False
    if "$ARGUMENTS" in body:
        body = body.replace("$ARGUMENTS", args)
        replaced = True
    for idx in range(1, 10):
        placeholder = f"${idx}"
        if placeholder in body:
            body = body.replace(placeholder, parts[idx - 1] if idx - 1 < len(parts) else "")
            replaced = True
    if args and not replaced:
        body = f"{body}\n\n{args}"
    return body


def suggestions_for(runner: str) -> list[Any]:
    """Thread-owned slash commands offered on ``surface='agent'`` for ``runner``."""
    if runner in _CLAUDE_NATIVE or runner not in _SUPPORTED_RUNNERS:
        return []
    from dodaios.agent_chat.typeahead import GROUP_CLI, Suggestion

    rows: list[Suggestion] = []
    clear_row = thread_clear.suggestion()
    if runner == "cursor-cli":
        clear_row = Suggestion(
            value=clear_row.value,
            label=clear_row.label,
            hint=clear_row.hint,
            kind=clear_row.kind,
            group=clear_row.group,
            argument_hint=clear_row.argument_hint,
            aliases=(*clear_row.aliases, "new-chat", "newchat"),
        )
    rows.append(clear_row)
    rows.append(handover_suggestion())
    rows.append(teamwork_suggestion())

    if runner in _MODEL_RUNNERS:
        rows.append(
            Suggestion(
                value="model",
                label="model",
                hint="Show or switch the active model for this thread",
                kind="command",
                group=GROUP_CLI,
                argument_hint="[model]",
                aliases=("models",),
            )
        )
    if runner in _EFFORT_RUNNERS:
        rows.append(
            Suggestion(
                value="effort",
                label="effort",
                hint="Show or set reasoning effort for this thread",
                kind="command",
                group=GROUP_CLI,
                argument_hint="[low|medium|high|max]",
            )
        )
    if runner in _PLAN_RUNNERS:
        rows.append(
            Suggestion(
                value="plan",
                label="plan",
                hint="Switch to plan mode, or run a task in plan mode",
                kind="command",
                group=GROUP_CLI,
                argument_hint="[task]",
            )
        )
    if runner in _PERMISSION_RUNNERS:
        rows.append(
            Suggestion(
                value="permissions",
                label="permissions",
                hint="Show or change the permission mode for this thread",
                kind="command",
                group=GROUP_CLI,
                argument_hint="[mode]",
            )
        )
    if runner == "cursor-cli":
        rows.append(
            Suggestion(
                value="ask",
                label="ask",
                hint="Switch to read-only Ask mode, or run a question in Ask mode",
                kind="command",
                group=GROUP_CLI,
                argument_hint="[prompt]",
            )
        )
    if runner == "grok-cli":
        rows.append(
            Suggestion(
                value="usage",
                label="usage",
                hint="Show Grok Build plan and token usage",
                kind="command",
                group=GROUP_CLI,
            )
        )
    rows.extend(
        [
            Suggestion(
                value="rename",
                label="rename",
                hint="Rename this coding thread",
                kind="command",
                group=GROUP_CLI,
                argument_hint="<name>",
                aliases=("title",),
            ),
            Suggestion(
                value="status",
                label="status",
                hint="Show active provider, model, effort, permissions and folder",
                kind="command",
                group=GROUP_CLI,
            ),
            Suggestion(
                value="diff",
                label="diff",
                hint="Show git status and diff summary for the working folder",
                kind="command",
                group=GROUP_CLI,
            ),
        ]
    )
    return rows


def _runner_allows(runner: str, cmd: str) -> bool:
    if cmd in {"rename", "status", "diff"}:
        return True
    gates: dict[str, frozenset[str]] = {
        "model": _MODEL_RUNNERS,
        "effort": _EFFORT_RUNNERS,
        "plan": _PLAN_RUNNERS,
        "permissions": _PERMISSION_RUNNERS,
        "ask": frozenset({"cursor-cli"}),
        "usage": frozenset({"grok-cli"}),
        "compact": frozenset({"codex-cli"}),
        "init": frozenset({"codex-cli"}),
    }
    return runner in gates.get(cmd, frozenset())


def handles(session: Any, runner: str, text: str, attachments: Any = None) -> bool:
    """Whether this module owns ``text`` on ``session``/``runner``."""
    if getattr(session, "surface", "") != "agent" or attachments:
        return False
    parsed = parse(text)
    if parsed is None:
        return False
    canonical = _canonical_name(parsed.name)
    # ``/handover`` and ``/teamwork`` work uniformly across every coding-thread runner.
    if canonical in {"handover", "teamwork"}:
        return True
    if runner in _CLAUDE_NATIVE or runner not in _SUPPORTED_RUNNERS:
        return False
    if _runner_allows(runner, canonical):
        return True
    if runner == "codex-cli" and parsed.name.startswith("prompts:"):
        return True
    if runner == "cursor-cli":
        return _cursor_command_file(parsed.name, getattr(session, "cwd", None)) is not None
    return False


def _git_diff_summary(cwd: str) -> str:
    folder = Path(cwd).expanduser() if cwd else None
    if folder is None or not folder.is_dir():
        return "No working folder is set for this thread."
    try:
        status_proc = subprocess.run(
            ["git", "status", "--short"],
            cwd=str(folder),
            capture_output=True,
            timeout=5.0,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        diff_proc = subprocess.run(
            ["git", "diff", "--stat"],
            cwd=str(folder),
            capture_output=True,
            timeout=5.0,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("thread_commands: git diff failed: %s", exc)
        return f"Could not run git in {folder}: {exc}"
    if status_proc.returncode != 0:
        err = status_proc.stderr.decode("utf-8", errors="replace").strip()
        return err or "Not a git repository."
    status_out = status_proc.stdout.decode("utf-8", errors="replace").strip()
    diff_out = diff_proc.stdout.decode("utf-8", errors="replace").strip()
    if not status_out and not diff_out:
        return "Working tree is clean."
    sections = [s for s in (status_out, diff_out) if s]
    combined = "\n\n".join(sections)
    if len(combined) > _DIFF_MAX_CHARS:
        combined = combined[: _DIFF_MAX_CHARS - 1].rstrip() + "…"
    return combined


def _session_folder(cwd: str | None) -> Path | None:
    return Path(cwd).expanduser() if cwd else None


async def _emit_notice(service: Any, session_id: str, text: str) -> None:
    from dodaios.agent_chat.events import make_event

    await service._emit(
        session_id,
        make_event("notice", {"kind": COMMAND_NOTICE_KIND, "text": text}),
    )


async def _emit_session_patch(service: Any, session_id: str, patch: dict[str, Any]) -> None:
    from dodaios.agent_chat.events import make_event

    await service._emit(session_id, make_event("session_updated", patch))


async def _exec_model(service: Any, session: Any, args: str) -> CommandOutcome:
    sid = session.session_id
    if not args:
        await _emit_notice(service, sid, f"Active model: {session.model or '(default)'}")
        return CommandOutcome(handled=True)
    model = args.split()[0]
    service.store.update_session(sid, model=model)
    await _emit_session_patch(service, sid, {"model": model})
    await _emit_notice(service, sid, f"Model set to {model}.")
    return CommandOutcome(handled=True)


async def _exec_effort(service: Any, session: Any, args: str) -> CommandOutcome:
    sid = session.session_id
    if not args:
        current = session.effort or "default"
        choices = ", ".join(EFFORT_ORDER)
        await _emit_notice(service, sid, f"Active effort: {current} (choices: {choices}, default)")
        return CommandOutcome(handled=True)
    level = args.split()[0].lower()
    if level in {"default", "none", "auto"}:
        service.store.update_session(sid, effort="")
        await _emit_session_patch(service, sid, {"effort": ""})
        await _emit_notice(service, sid, "Effort reset to default.")
        return CommandOutcome(handled=True)
    if level not in EFFORT_ORDER:
        choices = ", ".join(EFFORT_ORDER)
        await _emit_notice(
            service, sid, f"Unknown effort '{level}'. Choose one of: {choices}, default."
        )
        return CommandOutcome(handled=True)
    service.store.update_session(sid, effort=level)
    await _emit_session_patch(service, sid, {"effort": level})
    await _emit_notice(service, sid, f"Effort set to {level}.")
    return CommandOutcome(handled=True)


async def _exec_permissions(service: Any, session: Any, runner: str, args: str) -> CommandOutcome:
    sid = session.session_id
    valid = list(permission_ids(runner))
    if not args:
        current = session.permission_mode or (valid[0] if valid else "default")
        choices = ", ".join(valid) if valid else "default"
        await _emit_notice(service, sid, f"Active permissions: {current} (choices: {choices})")
        return CommandOutcome(handled=True)
    picked = normalize_permission(runner, args.split()[0])
    service.store.update_session(sid, permission_mode=picked)
    await _emit_session_patch(service, sid, {"permission_mode": picked})
    await _emit_notice(service, sid, f"Permissions set to {picked}.")
    return CommandOutcome(handled=True)


async def _exec_plan(
    service: Any, session: Any, runner: str, args: str, text: str
) -> CommandOutcome:
    sid = session.session_id
    service.store.update_session(sid, permission_mode="plan")
    await _emit_session_patch(service, sid, {"permission_mode": "plan"})
    if not args:
        await _emit_notice(service, sid, "Switched to plan mode.")
        return CommandOutcome(handled=True)
    # Antigravity also expands /plan natively; other runners receive the task directly.
    next_prompt = f"/plan {args}" if runner == "agy-cli" else args
    return CommandOutcome(handled=True, prompt=next_prompt, display_text=text.strip())


async def _exec_ask(service: Any, session: Any, args: str, text: str) -> CommandOutcome:
    sid = session.session_id
    service.store.update_session(sid, permission_mode="ask")
    await _emit_session_patch(service, sid, {"permission_mode": "ask"})
    if not args:
        await _emit_notice(service, sid, "Switched to Ask mode (read-only).")
        return CommandOutcome(handled=True)
    return CommandOutcome(handled=True, prompt=args, display_text=text.strip())


async def _exec_rename(service: Any, session: Any, args: str) -> CommandOutcome:
    sid = session.session_id
    new_title = " ".join(args.split())[:_TITLE_MAX_CHARS]
    if not new_title:
        await _emit_notice(service, sid, "Usage: /rename <new thread title>")
        return CommandOutcome(handled=True)
    service.store.update_session(sid, title=new_title)
    await _emit_session_patch(service, sid, {"title": new_title})
    await _emit_notice(service, sid, f'Thread renamed to "{new_title}".')
    return CommandOutcome(handled=True)


async def _exec_status(service: Any, session: Any, runner: str) -> CommandOutcome:
    lines = [
        f"Provider: {session.provider} ({runner})",
        f"Model: {session.model or '(default)'}",
        f"Effort: {session.effort or 'default'}",
        f"Permissions: {session.permission_mode or 'default'}",
        f"Folder: {session.cwd or '(none)'}",
        f"Session: {session.vendor_session or '(new)'}",
    ]
    await _emit_notice(service, session.session_id, "\n".join(lines))
    return CommandOutcome(handled=True)


async def _exec_grok_usage(service: Any, session: Any) -> CommandOutcome:
    from dodaios.agent_chat.runner_cli import read_grok_usage

    folder = _session_folder(session.cwd)
    try:
        summary = await asyncio.to_thread(read_grok_usage, folder)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        log.debug("thread_commands: grok usage failed: %s", exc)
        summary = f"Could not read Grok Build usage: {exc}"
    await _emit_notice(service, session.session_id, summary)
    return CommandOutcome(handled=True)


async def _exec_codex_compact(service: Any, session: Any) -> CommandOutcome:
    sid = session.session_id
    vendor_session = getattr(session, "vendor_session", None)
    if not vendor_session:
        await _emit_notice(service, sid, "Nothing to compact yet — send a message first.")
        return CommandOutcome(handled=True)
    from dodaios.agent_chat.runner_cli import compact_codex_thread

    ok, message = await compact_codex_thread(vendor_session, _session_folder(session.cwd))
    await _emit_notice(service, sid, message if ok else f"Compact failed: {message}")
    return CommandOutcome(handled=True)


async def _exec_provider_specific(
    service: Any, session: Any, runner: str, parsed: ParsedCommand, text: str
) -> CommandOutcome:
    cmd, args, sid = _canonical_name(parsed.name), parsed.args, session.session_id
    if cmd == "ask" and runner == "cursor-cli":
        return await _exec_ask(service, session, args, text)
    if cmd == "usage" and runner == "grok-cli":
        return await _exec_grok_usage(service, session)
    if runner == "codex-cli" and cmd == "compact":
        return await _exec_codex_compact(service, session)
    if runner == "codex-cli" and cmd == "init":
        prompt = f"{_CODEX_INIT_PROMPT}\n\n{args}" if args else _CODEX_INIT_PROMPT
        return CommandOutcome(handled=True, prompt=prompt, display_text=text.strip())
    if runner == "codex-cli" and parsed.name.startswith("prompts:"):
        prompt_file = _codex_prompt_file(parsed.name)
        if prompt_file is None:
            await _emit_notice(service, sid, f"Prompt '/{parsed.name}' was not found.")
            return CommandOutcome(handled=True)
        expanded = _expand_markdown_template(prompt_file, args)
        return CommandOutcome(handled=True, prompt=expanded, display_text=text.strip())
    if runner == "cursor-cli":
        cmd_file = _cursor_command_file(parsed.name, getattr(session, "cwd", None))
        if cmd_file is not None:
            expanded = _expand_markdown_template(cmd_file, args)
            return CommandOutcome(handled=True, prompt=expanded, display_text=text.strip())
    return CommandOutcome(handled=False)


def _models_for_row(row: Any) -> list[tuple[str, str]]:
    from dodaios.agent_chat import model_lists
    from dodaios.agent_chat.catalog import claude_code_models

    base = claude_code_models() if row.id == "claude-api" else row.curated_models
    models: list[tuple[str, str]] = [(m.id, m.label) for m in base]
    for entry in model_lists.recall(row.runner) or []:
        eid = str(entry.get("id") or "")
        if eid:
            models.append((eid, str(entry.get("label") or eid)))
    return models


def _resolve_handover_target(raw: str) -> tuple[str, str] | None:
    """Resolve a ``/handover <target>`` argument into ``(provider_id, model_id)``."""
    from dodaios.agent_chat.catalog import rows_for

    needle = " ".join((raw or "").split()).strip()
    if not needle:
        return None
    low = needle.lower()
    rows = rows_for("agent")

    first, _, rest = needle.partition(" ")
    first_low = first.lower()
    for row in rows:
        if first_low in {row.id.lower(), row.agent.lower(), row.label.lower()}:
            return row.id, rest.strip() or row.default_model

    partial_model: tuple[str, str] | None = None
    partial_provider: tuple[str, str] | None = None
    for row in rows:
        for mid, label in _models_for_row(row):
            if low in {mid.lower(), label.lower()}:
                return row.id, mid
            if partial_model is None and (low in mid.lower() or low in label.lower()):
                partial_model = (row.id, mid)
        if partial_provider is None and (low in row.id.lower() or low in row.label.lower()):
            partial_provider = (row.id, row.default_model)
    return partial_model or partial_provider


async def _exec_handover(service: Any, session: Any, runner: str, args: str) -> CommandOutcome:
    from dodaios.agent_chat import context_handover
    from dodaios.agent_chat.effort import normalize_effort
    from dodaios.agent_chat.permissions import PLAN_MODES, ladder_key
    from dodaios.agent_chat.service import resolve_runner

    sid = session.session_id
    if service.is_running(sid):
        await _emit_notice(service, sid, "Wait for the running turn to finish before handing over.")
        return CommandOutcome(handled=True)

    target_spec = args.strip()
    if not target_spec:
        service.store.update_session(sid, vendor_session="")
        await _emit_session_patch(service, sid, {"vendor_session": ""})
        label = context_handover.seat_label(session.provider, session.model)
        await _emit_notice(
            service,
            sid,
            f"Fresh context handover armed on {label}. "
            "Your next message starts a fresh session with this thread's context.",
        )
        return CommandOutcome(handled=True)

    resolved = _resolve_handover_target(target_spec)
    if resolved is None:
        await _emit_notice(
            service,
            sid,
            f"No matching agent or model found for '{target_spec}'. "
            "Pick one from the model menu or try e.g. /handover antigravity "
            "or /handover gemini-4-neon.",
        )
        return CommandOutcome(handled=True)

    target_provider, target_model = resolved
    target_runner = resolve_runner(target_provider, surface="agent")
    before_ladder = ladder_key("agent", runner)
    after_ladder = ladder_key("agent", target_runner)
    permission = normalize_permission(after_ladder, session.permission_mode, source=before_ladder)
    build = (
        normalize_permission(after_ladder, session.build_mode, source=before_ladder)
        if getattr(session, "build_mode", "")
        else ""
    )
    if permission not in PLAN_MODES or build in PLAN_MODES:
        build = ""
    effort = (
        normalize_effort(target_provider, session.effort)
        if target_provider == session.provider
        else ""
    )
    fields: dict[str, Any] = {
        "provider": target_provider,
        "model": target_model,
        "effort": effort,
        "permission_mode": permission,
        "build_mode": build,
        "vendor_session": "",
    }
    if target_provider != session.provider:
        fields["account_id"] = ""
    from dodaios.agent_chat.thread_sessions import handover_placement

    computer_id, cwd = await asyncio.to_thread(handover_placement, session, runner, target_runner)
    if computer_id != (session.computer_id or ""):
        fields["computer_id"] = computer_id
    if cwd != session.cwd:
        fields["cwd"] = cwd
    service.store.update_session(sid, **fields)
    await _emit_session_patch(service, sid, {**fields, "vendor_session": ""})
    label = context_handover.seat_label(target_provider, target_model)
    await _emit_notice(
        service,
        sid,
        f"Switched to {label} — context handover armed for your next message.",
    )
    return CommandOutcome(handled=True)


_team_starter: Any = None


def register_team_starter(starter: Any) -> None:
    """Register the UI-layer callback used by ``/teamwork`` to launch a team thread."""
    global _team_starter
    _team_starter = starter


async def _exec_teamwork(service: Any, session: Any, args: str) -> CommandOutcome:
    from dodaios.agent_chat.team import TeamError

    sid = session.session_id
    mode, task = parse_teamwork_args(args)
    if not task:
        await _emit_notice(
            service,
            sid,
            "Usage: /teamwork [--mode peers|planner_builder] <task>",
        )
        return CommandOutcome(handled=True)
    starter = getattr(service, "team_starter", None)
    try:
        if starter is not None:
            thread = await starter(task=task, cwd=session.cwd or "", mode=mode)
        elif _team_starter is not None:
            thread = await _team_starter(service, task=task, cwd=session.cwd or "", mode=mode)
        else:
            raise TeamError("Team threads are not available on this surface.")
    except (TeamError, ValueError, RuntimeError) as exc:
        log.debug("thread_commands: /teamwork refused: %s", exc)
        await _emit_notice(service, sid, f"Could not start team thread: {exc}")
        return CommandOutcome(handled=True)
    member_count = len(thread.get("members") or [])
    title = str(thread.get("title") or task[:60])
    await _emit_notice(
        service,
        sid,
        f'Started team thread "{title}" ({member_count} agents, {mode}).',
    )
    return CommandOutcome(handled=True)


async def execute(
    service: Any,
    session: Any,
    runner: str,
    text: str,
    attachments: Any = None,
) -> CommandOutcome:
    """Execute a coding-thread slash command or rewrite it for the CLI turn."""
    if not handles(session, runner, text, attachments):
        return CommandOutcome(handled=False)
    parsed = parse(text)
    assert parsed is not None
    cmd, args = _canonical_name(parsed.name), parsed.args
    if cmd == "handover":
        return await _exec_handover(service, session, runner, args)
    if cmd == "teamwork":
        return await _exec_teamwork(service, session, args)
    if cmd == "model":
        return await _exec_model(service, session, args)
    if cmd == "effort":
        return await _exec_effort(service, session, args)
    if cmd == "permissions":
        return await _exec_permissions(service, session, runner, args)
    if cmd == "plan":
        return await _exec_plan(service, session, runner, args, text)
    if cmd == "rename":
        return await _exec_rename(service, session, args)
    if cmd == "status":
        return await _exec_status(service, session, runner)
    if cmd == "diff":
        summary = await asyncio.to_thread(_git_diff_summary, session.cwd or "")
        await _emit_notice(service, session.session_id, summary)
        return CommandOutcome(handled=True)
    return await _exec_provider_specific(service, session, runner, parsed, text)
