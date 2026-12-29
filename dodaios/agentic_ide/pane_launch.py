"""Resolve coding terminal launch requests before allocating or briefing a pane."""

from __future__ import annotations

import asyncio
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger

from dodaios import agent_own_mode
from dodaios.core.workspace_view import VIEW_GRID
from dodaios.workspace import agents as workspace_agents
from dodaios.workspace import launch_picks

if TYPE_CHECKING:
    from dodaios.agent_chat.launch_models import ModelCatalogs

    from .creation_claims import Claim
    from .orchestration import WorkspaceOrchestrator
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


async def forked_worktree(
    source: Terminal, base: str, name: str | None, *, run_setup: bool
) -> tuple[str, str]:
    """The folder and branch of a new git worktree for a fork of pane ``source``, named
    ``name`` or after its work."""
    from . import fork, recap_engine
    from .session import SessionError

    wanted = (name or "").strip() or await asyncio.to_thread(
        fork.suggest_name, base, source.name, recap_engine.known_headline(source)
    )
    try:
        created = await asyncio.to_thread(fork.create_worktree, base, wanted, run_setup=run_setup)
    except fork.ForkError as exc:
        raise SessionError(str(exc)) from exc
    return str(created.folder), created.branch


def copy_note(in_worktree: bool) -> str:
    """What the agent that had a pane copied is told: only the person starts a repository's own
    scripts, so none ran (``Registry.fork_terminal``)."""
    apart, setup = "", ""
    if in_worktree:
        apart = " in its own worktree and branch"
        setup = " The repository's own setup scripts, if any, did not run."
    return (
        f"The copy continues the same conversation{apart}. The original is untouched.{setup} "
        "Send the copy its next task by its terminal_id."
    )


#: How long the settings of another computer may take to read before the pane asks, and how long
#: the answer holds: for the other panes of the same request.
_SETTINGS_TIMEOUT_S = 3.0
_SETTINGS_KEPT_S = 10.0
_settings_kept: dict[tuple[str, str], tuple[float, list[tuple[str, str]] | None]] = {}


async def permission(
    agent: str, picked: str | None, *, by_agent: bool, account: str | None, computer_id: str
) -> str:
    """The access mode a new pane starts in: the pick, checked, or, for a pane an agent opens,
    that CLI's own default on the computer it runs on (``agent_own_mode``), except for Plan."""
    from .session import SessionError

    if not by_agent:
        return launch_picks.normalize_permission(agent, picked)
    texts = await _settings_there(agent, computer_id) if computer_id else None
    try:
        return await asyncio.to_thread(
            agent_own_mode.pane_start, agent, plan=picked or "", account_id=account or "",
            computer_id=computer_id, texts=texts,
        )
    except ValueError as exc:
        raise SessionError(str(exc)) from exc


def opened_for(by_agent: bool) -> dict[str, str]:
    """What a terminal an agent opens keeps of that (``Terminal.told``); nothing for one the
    person opens. It names no chat: a team agent opens none."""
    from dodaios.cli_ctl.client import as_assistant
    from dodaios.safety.bypass import bypass_counts, started_outside

    if not by_agent:
        return {}
    return as_assistant({}, asks=not bypass_counts(), outside=started_outside())


def told_env(term: Terminal, env: Mapping[str, str] | None) -> dict[str, str] | None:
    """``env`` for the program of a terminal. In one an agent opened, whatever calls the app
    counts as the assistant's and asks as the terminal's own mode does; a plain shell has none
    and asks as the chat that opened it did."""
    from dodaios.cli_ctl.client import (
        ASSISTANT_CALLER_ENV,
        ASSISTANT_IN_BYPASS,
        FROM_OUTSIDE_ENV,
        as_assistant,
    )

    if not term.told:
        return dict(env) if env is not None else None
    if launch_picks.picks_for(term.agent) is None:
        asks = term.told.get(ASSISTANT_CALLER_ENV) != ASSISTANT_IN_BYPASS
    else:
        asks = not launch_picks.in_bypass(term.agent, term.permission_mode)
    whole = {**(os.environ if env is None else env), **term.told}
    return as_assistant(whole, asks=asks, outside=FROM_OUTSIDE_ENV in term.told)


async def check_outside(term: Terminal) -> None:
    """Refuse an order of work from outside to a running terminal that would act on it unasked."""
    from dodaios.safety.bypass import started_outside

    from .session import SessionError

    if started_outside() and not await asyncio.to_thread(
        agent_own_mode.open_to_outside, term.agent, term.permission_mode,
        account_id=term.account or "", computer_id=term.computer_id or "",
    ):
        raise SessionError(
            f"This work came from outside, so it asks before it acts, and {term.name} would act "
            "on it without asking. Nothing was sent. Open a new agent for it, or leave it to "
            "the person."
        )


def acts_unasked(term: Terminal) -> bool:
    """Whether an order typed into a running terminal is one the person says yes to first,
    outside Bypass: its agent stands in Bypass, and one opened for the same order would not,
    because the person's own setting for that coding agent says less. Blocking."""
    return launch_picks.in_bypass(term.agent, term.permission_mode) and (
        term.permission_mode
        != agent_own_mode.pane_start(
            term.agent, account_id=term.account or "", computer_id=term.computer_id or ""
        )
    )


def asks_before(orchestrator: WorkspaceOrchestrator, args: dict[str, Any]) -> list[str]:
    """The terminal the person says yes to before this order or answer reaches it, by its name
    (:func:`need_a_yes`)."""
    action, name = args.get("action"), str(args.get("agent") or "").strip()
    if action not in ("send", "respond"):
        return []
    try:
        target, _ = orchestrator._reconcile(args, action)
    except ValueError:  # the send itself refuses these IDs
        return []
    if not target["terminal_id"] and action == "respond" and name and not name.startswith("#"):
        # Found as the answer itself finds it: the title of a thread names no terminal.
        target = orchestrator.resolve(args, orchestrator.graph()).get("target") or target
    if not target["terminal_id"]:
        return []
    found = orchestrator.registry.find_terminal(
        target["terminal_id"], target["workspace_id"] or None
    )
    return need_a_yes([found[1] if found else None])


def need_a_yes(terms: Iterable[Terminal | None]) -> list[str]:
    """The names of those among ``terms`` an order asks for first (:func:`acts_unasked`). Work
    from outside is not asked about: such a terminal does not take it (:func:`check_outside`)."""
    from dodaios.safety.bypass import started_outside

    if started_outside():
        return []
    return [term.name for term in terms if term is not None and acts_unasked(term)]


def asked_about(tool: str, args: dict[str, Any]) -> list[str]:
    """The terminals a call of ``tool`` types into that the person says yes to first, by name:
    for the question itself and for the card that says why it is asked. Blocking."""
    if tool == "workspace-orchestrate":
        from .orchestration import get_orchestrator

        return get_orchestrator().asks_before(args)
    if tool not in ("agentic-ide-prompt", "agentic-ide-fanout"):
        return []
    from .session import get_registry

    registry, named = get_registry(), args.get("terminals")
    if tool == "agentic-ide-prompt":
        found = registry.find_terminal(str(args.get("name") or ""))
        return need_a_yes([found[1] if found else None])
    # The panes a fan-out opens itself run in their coding agent's own default mode.
    fleet, front = named if isinstance(named, list) else [], registry.session
    return need_a_yes([front.find(str(name)) for name in fleet]) if front else []


def ask_by_name(name: str, config: dict[str, Any] | None) -> str:
    """The refusal of an order that turns out to be for the terminal ``name``, not for the one
    the model named and the person was asked about. ``""`` in Bypass, where nothing asks."""
    from dodaios.safety.tool_executor import runs_in_bypass

    return "" if runs_in_bypass(config) else (
        f"The user means the terminal {name} and is asked before it gets this. Nothing was "
        "sent. Call the command again with that name."
    )


def check_keys(action: str) -> None:
    """Refuse the keys and answers of work from outside: a question of a running terminal, a
    permission prompt too, is the person's to answer."""
    from dodaios.safety.bypass import started_outside

    from .session import SessionError

    if action in {"keys", "respond"} and started_outside():
        raise SessionError(
            "This work came from outside, and only the person answers a terminal's questions. "
            "Nothing was sent."
        )


async def mode_there(term: Terminal, computer_id: str) -> str:
    """The mode of a terminal that moves to a computer. One an agent moves does no more there than
    one the agent opens there. Where the CLI reads its setting itself, the one there counts."""
    from dodaios.agent_chat.permissions import allows_more
    from dodaios.agent_chat.service import by_the_person

    if by_the_person() or term.permission_mode in ("", agent_own_mode.OWN_SETTINGS):
        return term.permission_mode
    there = await permission(
        term.agent, None, by_agent=True, account=term.account, computer_id=computer_id
    )
    runner = agent_own_mode.runner_of_agent(term.agent)
    lower = there in ("", agent_own_mode.OWN_SETTINGS) or allows_more(
        runner, term.permission_mode, runner, there
    )
    return there if lower else term.permission_mode


async def _settings_there(agent: str, computer_id: str) -> list[tuple[str, str]] | None:
    """The coding agent's own settings files on a connected computer, read over the connection
    that is open; ``None`` when there is none or it does not answer."""
    from dodaios.computers.remote_terminal import pool_for
    from dodaios.computers.service import ComputerError
    from dodaios.computers.ssh import SshError

    runner = agent_own_mode.runner_of_agent(agent)
    script = agent_own_mode.script_elsewhere(runner)
    pool = pool_for(computer_id)
    if not script or not pool.connected():
        return None
    read_at, texts = _settings_kept.get((computer_id, runner), (-_SETTINGS_KEPT_S, None))
    if time.monotonic() - read_at < _SETTINGS_KEPT_S:
        return texts
    try:
        _, answer, _ = await pool.run(script, timeout_s=_SETTINGS_TIMEOUT_S)
        texts = agent_own_mode.texts_elsewhere(runner, answer)
    except (ComputerError, SshError, OSError, TimeoutError) as exc:
        logger.warning("Agentic IDE: settings of {} not read there: {}", agent, exc)
        texts = None
    _settings_kept[computer_id, runner] = (time.monotonic(), texts)
    return texts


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


def receipt(term: Terminal, terminal_id: str, request_id: str) -> dict[str, str]:
    return {
        "terminal_id": terminal_id,
        "name": term.name,
        "cli": term.agent,
        "request_id": request_id,
        **({"model": term.model} if term.model else {}),
        **({"access": term.permission_mode} if term.permission_mode else {}),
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


def _open_at(folder: str, graph: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """The open workspace of ``folder``, the one on screen first."""
    from .session import _same_folder

    found = [
        (p, w) for p in graph["projects"] for w in p["workspaces"]
        if w["status"] == "open" and _same_folder(str(w["folder"]), folder)
    ]
    found.sort(key=lambda pair: pair[1]["id"] != graph["active_workspace_id"])
    return found[0] if found else None


async def grid_place(
    orchestrator: WorkspaceOrchestrator, args: dict[str, Any], graph: dict[str, Any],
    fallback: str, *, trace_id: str, claim: Claim,
) -> tuple[dict[str, Any], dict[str, Any]] | dict[str, Any]:
    """The open workspace new terminals join, or the reply to the request.

    ``fallback``: why agents that would have been chat threads are terminals. A thread needs no
    open workspace, so where the request says a folder (or, for a fallback, a project) that has
    none, the terminals open it.
    """
    refs = {
        "project": str(args.get("project_id") or args.get("project") or ""),
        "workspace": str(args.get("workspace_id") or args.get("workspace") or ""),
    }
    note = {"mode_note": fallback} if fallback else {}
    if refs["workspace"] or not (args.get("folder") or fallback and refs["project"]):
        picked = orchestrator._workspace(refs, graph, "")
        return {**picked, **note} if isinstance(picked, dict) else picked
    place = orchestrator._thread_place(args, graph)
    if "folder" not in place:
        return {**place, **note}
    if (found := _open_at(place["folder"], graph)) is not None:
        return found
    opened = await orchestrator._open_workspace(
        {**args, "mode": VIEW_GRID, "folder": place["folder"], "name": ""},
        graph, trace_id=trace_id, claim=claim,
    )
    return {**opened, **note}
