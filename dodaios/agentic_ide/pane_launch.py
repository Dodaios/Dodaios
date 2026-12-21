"""Resolve coding terminal launch requests before allocating or briefing a pane."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dodaios.workspace import agents as workspace_agents
from dodaios.workspace import launch_picks

if TYPE_CHECKING:
    from dodaios.agent_chat.launch_models import ModelCatalogs

    from .session import Terminal


# Words around a spoken CLI name that never name the CLI ("Claude Code agent").
_CLI_FILLER = frozenset(
    {
        "agent", "agents", "agenten", "terminal", "terminals", "session", "sessions",
        "pane", "panes", "coding", "cli", "new",
    }
)  # fmt: skip


def coding_cli(spoken: str) -> str | None:
    """The coding CLI a spoken or typed name means, or ``None``.

    Reads it the way the spoken spawn path does (``intent.canonical_agent``),
    then forgives what a transcript wraps around the name or garbles after it:
    "Claude Code agent" and "Claude Cotec" both mean a Claude Code pane.
    """
    from .intent import canonical_agent
    from .session import accepts_prompts

    words = [w for w in re.split(r"[\s_-]+", spoken.casefold()) if w]
    kept = [w for w in words if w not in _CLI_FILLER] or words
    for attempt in (" ".join(words), " ".join(kept), *kept[:1]):
        found = canonical_agent(attempt) if attempt else None
        if found and accepts_prompts(found):
            return found
    return None


def default_cli() -> str | None:
    """The best healthy installed coding CLI, for a request that names none."""
    from .default_selection import select_default_coding_agent
    from .session import accepts_prompts, agent_argv

    picked = select_default_coding_agent(chat_only=False)
    if picked is not None and accepts_prompts(picked.cli) and agent_argv(picked.cli) is not None:
        return picked.cli
    for info in workspace_agents.coding_agents():
        if accepts_prompts(info.name) and agent_argv(info.name) is not None:
            return info.name
    return None


def pane_model(
    agent: str,
    model: str | None,
    folder: Path | str | None,
    account: str | None = None,
    *,
    default_folder: str = "",
    remote: bool = False,
) -> str:
    """Validate the pick using the same account and folder as the pane."""
    from .session import SessionError

    if not model:
        return ""

    with launch_picks.pane_catalog(Path(folder or default_folder), account, remote=remote) as live:
        try:
            return launch_picks.require_model(
                agent,
                model,
                live=live,
            )
        except ValueError as exc:
            raise SessionError(str(exc)) from exc


def remote_commands(agents: Sequence[str]) -> dict[str, str]:
    """What must be on a computer's PATH before the agents can start there."""
    from .session import agent_display, remote_agent_argv

    needed = {"tmux": "tmux"}
    for agent in agents:
        spec = workspace_agents.get_agent(agent)
        argv = remote_agent_argv(agent)
        if spec is not None and spec.is_coding_agent and not spec.shell_launch and argv:
            needed[agent_display(agent)] = argv[0]
    return needed


async def check_remote_runners(computer_id: str, agents: Sequence[str], where: str) -> None:
    """Check the chosen runners together before a delegated batch allocates a pane."""
    from dodaios.computers.remote_terminal import pool_for
    from dodaios.computers.service import ComputerError
    from dodaios.computers.ssh import SshError

    from . import remote
    from .session import SessionError

    try:
        await remote.preflight(pool_for(computer_id), remote_commands(agents), where)
    except (remote.MoveError, ComputerError, SshError, OSError) as exc:
        raise SessionError(f"Could not start the coding agents on {where}: {exc}") from exc


def argv(term: Terminal, workspace_folder: str) -> tuple[str, ...]:

    from .session import SessionError

    with launch_picks.pane_catalog(
        Path(term.cwd(workspace_folder)),
        term.account,
        remote=bool(term.computer_id),
    ) as live:
        try:
            return launch_picks.launch_argv(
                term.agent,
                model=term.model,
                effort=term.effort,
                permission_mode=term.permission_mode,
                require_selected_model=True,
                live=live,
            )
        except ValueError as exc:
            raise SessionError(str(exc)) from exc


def place_refs(args: dict[str, Any]) -> dict[str, str]:
    """The project and workspace new panes join, as named; empty when the request names none.

    A named folder stands for its project, found by path.
    """
    project = args.get("project_id") or args.get("project") or args.get("folder") or ""
    workspace = args.get("workspace_id") or args.get("workspace") or ""
    if not (str(project).strip() or str(workspace).strip()):
        return {}
    return {"project": str(project), "workspace": str(workspace)}


def receipt(term: Terminal, terminal_id: str, request_id: str) -> dict[str, str]:
    return {
        "terminal_id": terminal_id,
        "name": term.name,
        "cli": term.agent,
        "request_id": request_id,
        **({"model": term.model} if term.model else {}),
    }


def _count(entry: dict[str, Any]) -> int:
    from .session import MAX_PANES_PER_REQUEST

    try:
        count = int(entry.get("count") or 1)
    except (TypeError, ValueError):
        return 1  # An unreadable count means one pane.
    return max(1, min(count, MAX_PANES_PER_REQUEST))


def unknown_cli(spoken: str) -> dict[str, Any]:
    from .session import accepts_prompts

    return {
        "status": "needs_clarification",
        "success": False,
        "kind": "cli",
        "reason": f"'{spoken}' is not a coding CLI this app can open.",
        "candidates": [a.name for a in workspace_agents.coding_agents() if accepts_prompts(a.name)],
    }


def resolve_spoken_cli(spoken: str, model: str) -> tuple[str | None, dict[str, Any] | None]:
    """Resolve ``spoken`` to a coding CLI, allowing model-family aliases when ``model`` fits."""
    from dodaios.agent_chat.launch_models import cli_names_model_family

    cli = coding_cli(spoken) if spoken else None
    if spoken and cli is None and not cli_names_model_family(spoken, model):
        return None, unknown_cli(spoken)
    return cli, None


def first_unknown_cli(
    entries: Sequence[dict[str, Any]], args: dict[str, Any],
) -> dict[str, Any] | None:
    """Return an ``unknown_cli`` refusal if any launch entry has an unresolvable CLI."""
    for entry in entries:
        spoken = str(entry.get("cli") or args.get("cli") or "").strip()
        model = str(entry.get("model") or args.get("model") or "").strip()
        _, refusal = resolve_spoken_cli(spoken, model)
        if refusal is not None:
            return refusal
    return None


def _default_pane_model(
    cli: str, folder: str, live: ModelCatalogs | None, *, remote: bool
) -> str:
    """Smart default model for an auto-selected pane CLI, validated against its catalog."""
    from .chat_threads import chat_provider
    from .default_selection import select_default_model
    from .session import SessionError

    row = chat_provider(cli)
    if row is None:
        return ""
    candidate = select_default_model(row, live=live, folder=folder)
    if not candidate:
        return ""
    try:
        pane_model(cli, candidate, Path(folder), remote=remote)
        return candidate
    except SessionError:  # keep the CLI's own default if the pane rejects the hint
        return ""


def _pick(
    entry: dict[str, Any],
    args: dict[str, Any],
    *,
    folder: str,
    inherit: bool,
    remote: bool,
    launcher: Callable[[str], tuple[str, ...] | None],
    installed: dict[str, bool],
    live: ModelCatalogs | None,
) -> tuple[str | None, int, dict[str, str]] | dict[str, Any]:
    from dodaios.agent_chat.launch_models import LaunchModelError, resolve_model

    from .chat_threads import chat_provider
    from .session import SessionError

    spoken, model, effort = (
        str(entry.get(key) or args.get(key) or "").strip() for key in ("cli", "model", "effort")
    )
    cli, refusal = resolve_spoken_cli(spoken, model)
    if refusal is not None:
        return refusal
    if model:
        row = chat_provider(cli)
        if cli and row is None:
            return LaunchModelError(
                f"{cli} has no model catalog. Omit the model or choose a runner that offers it."
            ).receipt()
        try:
            row, model = resolve_model(model, row=row, installed=installed, cwd=folder, live=live)
            cli = row.agent
            pane_model(cli, model, Path(folder), remote=remote)
        except LaunchModelError as exc:  # Its receipt explains the refusal to the caller.
            return exc.receipt()
        except SessionError as exc:
            return LaunchModelError(str(exc)).receipt()
    elif not cli and (not inherit or effort):
        cli = default_cli()
        if not cli:
            return {
                "status": "not_accepted",
                "success": False,
                "reason": "Install a coding runner before opening a terminal.",
            }
        model = _default_pane_model(cli, folder, live, remote=remote)
    if cli and launcher(cli) is None:
        return {
            "status": "not_accepted",
            "success": False,
            "reason": f"Install or configure {cli} before opening a terminal.",
        }
    picks = {"model": model} if model else {}
    if cli and (level := launch_picks.normalize_effort(cli, effort)):
        picks["effort"] = level
    return cli, _count(entry), picks


async def groups(
    args: dict[str, Any],
    *,
    folder: str,
    inherit: bool = False,
    remote: bool = False,
) -> list[tuple[str | None, int, dict[str, str]]] | dict[str, Any]:
    """Resolve the whole batch before the first pane opens."""
    from dodaios.agent_chat.launch_models import LaunchSpeedError, live_catalog

    from .session import agent_argv, remote_agent_argv

    raw = args.get("agents")
    entries = [e for e in raw if isinstance(e, dict)] if isinstance(raw, list) and raw else [args]
    if any(
        str(entry.get("speed") or args.get("speed") or "").strip().casefold()
        not in {"", "standard", "default"}
        for entry in entries
    ):
        return LaunchSpeedError(
            "A launch speed can only be selected for chat threads. Choose Chat mode for "
            "this speed tier or omit the launch speed for a terminal pane."
        ).receipt()
    if refusal := first_unknown_cli(entries, args):
        return refusal
    launcher = remote_agent_argv if remote else agent_argv
    installed = {}
    live = None
    if args.get("model") or any(entry.get("model") for entry in entries):
        installed = await asyncio.to_thread(
            lambda: {a.name: launcher(a.name) is not None for a in workspace_agents.coding_agents()}
        )
        live = launch_picks.portable_models() if remote else await live_catalog(folder, installed)
    resolved = []
    for entry in entries:
        pick = await asyncio.to_thread(
            _pick,
            entry,
            args,
            folder=folder,
            inherit=inherit and entry is args,
            remote=remote,
            launcher=launcher,
            installed=installed,
            live=live,
        )
        if isinstance(pick, dict):
            return pick
        resolved.append(pick)
    return resolved
