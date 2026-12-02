"""The replay worlds of an installation's round: what replays the lead's turns in it.

Built once at the start of a learning round (:func:`build`) and dropped at its
end, so the round's :class:`~dodaios.rsi.budget.Budget` is one per round. It is built
only when everything a replay needs is there and paid for the right way:

* a recorded lead turn: the newest one names the lead's CLI, model and effort
  and its chat, whose tool list the replay offers;
* the lead runs on a CLI that has a replay (:data:`CLIS`: Claude Code and
  Codex). When it runs on one that has none, the round replays on a stand-in:
  the CLI, model and effort of the newest recorded turn on a CLI that has a
  replay (:func:`_replayed_turn`). Both arms of a comparison then run on that
  stand-in, so a pair stays on one model; what is learned there applies to the
  lead on any CLI, which the stand-in does not prove (``Built.stand_in`` says
  so in the round's report);
* the CLI is signed in to its plan and no API key reaches it (it would bill
  that key per token instead), and the plan is not cooling down after a limit.
  On Codex the login file itself must say that only the plan can be billed
  (``codex_auth.only_bills_plan``);
* on Codex, every switch that keeps a replay from running anything works in the
  installed version (``lead_codex.still_on``);
* the app's tool list can be read (the replay offers it, ``replay_tools``).

Without any of these there is no world, the first_move tasks wait, and nothing
is spent. The night's report says why (``reason``).

The brief world (:mod:`dodaios.rsi.bench.brief_world`) is built on the same
platform, driver and budget, so the two domains share one round's budget; it
needs a pinned lead input and the person's clones besides (``brief_reason``
says why there is none).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import subprocess
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from dodaios.core.paths import replay_workspace_dir
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.rsi.budget import CEILING_CALLS, REPLAY_CALLS, Budget, plan_usage

from . import brief_world
from .brief_replay import BriefWorld
from .lead_cli import ClaudeReplay, Replay
from .lead_codex import CodexReplay, still_on
from .lead_replay import FirstMoveWorld, Platform

__all__ = ["CLIS", "Built", "build"]

log = logging.getLogger(__name__)

#: Environment variables that make Claude Code bill a key instead of the plan.
_KEY_VARS: Final[tuple[str, ...]] = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


@dataclass(frozen=True, slots=True)
class Built:
    world: FirstMoveWorld | None
    #: Why there is no world ("" when there is one).
    reason: str = ""
    #: The brief world on the same budget, when it could be built.
    brief: BriefWorld | None = None
    #: Why there is no brief world ("" when there is one).
    brief_reason: str = ""
    #: Set when the replays run on another CLI than the lead's own: which, and why.
    stand_in: str = ""


def _cooling() -> bool:
    try:
        from dodaios.claude_auth_state import claude_auth_dead
        from dodaios.claude_quota_state import claude_in_quota_cooldown

        return bool(claude_in_quota_cooldown() or claude_auth_dead())
    except Exception:  # broad-except: an unreadable state is a reason to wait
        log.debug("self-improvement: the plan's state could not be read", exc_info=True)
        return True


def _claude_prefix() -> list[str]:
    from dodaios.agent_chat.runner_cli import claude_argv_prefix

    return claude_argv_prefix()


def _claude_unfit(prefix: Sequence[str], env: dict[str, str]) -> str:
    from dodaios.brain.background_policy import login_state

    if any(env.get(name) for name in _KEY_VARS):
        return "an API key reaches the lead's CLI; it would be billed per token"
    if login_state("claude-cli") is not True:
        return "the lead's CLI is not signed in to its plan"
    if _cooling():
        return "the lead's plan is cooling down after a limit"
    return ""


def _codex_prefix() -> list[str]:
    from dodaios.agent_chat.runner_cli import codex_argv_prefix

    return codex_argv_prefix()


def _codex_cooling() -> bool:
    try:
        from dodaios.codex_auth_state import codex_needs_reauth
        from dodaios.codex_quota_state import codex_in_quota_cooldown

        return bool(codex_in_quota_cooldown() or codex_needs_reauth())
    except Exception:  # broad-except: an unreadable state is a reason to wait
        log.debug("self-improvement: the plan's state could not be read", exc_info=True)
        return True


def _codex_unfit(prefix: Sequence[str], env: dict[str, str]) -> str:
    from dodaios.codex_auth import only_bills_plan

    home = Path(env.get("CODEX_HOME") or Path.home() / ".codex")
    if not only_bills_plan(home):
        return "the lead's CLI is not signed in so that only its plan can be billed"
    if _codex_cooling():
        return "the lead's plan is cooling down after a limit"
    broken = still_on(prefix, env)
    return f"this version of the lead's CLI cannot be held back: {broken}" if broken else ""


@dataclass(frozen=True, slots=True)
class LeadCli:
    """What a round has to know about a lead CLI before it replays on it."""

    #: The account platform whose plan is billed and whose windows are read.
    account: str
    #: How the CLI is started.
    prefix: Callable[[], list[str]]
    #: Why it cannot be used now ("" when it can). Starts no turn.
    unfit: Callable[[Sequence[str], dict[str, str]], str]
    driver: type[Replay]


#: The lead CLIs a replay can run. GLM's plan is Claude Code too, but bills its own
#: key; it waits until its billing can be told apart from a per-token key.
CLIS: Final[dict[str, LeadCli]] = {
    "claude-cli": LeadCli("claude", _claude_prefix, _claude_unfit, ClaudeReplay),
    "codex-cli": LeadCli("codex", _codex_prefix, _codex_unfit, CodexReplay),
}


def _version(prefix: list[str], env: dict[str, str]) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - the CLI's own argv
            [*prefix, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            env=env,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,  # normal priority, as the replay
        )
    except (OSError, subprocess.SubprocessError):  # a version we cannot read is named as such
        return "unknown"
    return (done.stdout or "").strip()[:80] or "unknown"


def _tool_rows(session_id: str, loop: Any) -> list[dict[str, Any]]:
    from dodaios.mcp.dodaios_tools_server import tool_rows

    if loop is None or loop.is_closed():
        return []
    future = asyncio.run_coroutine_threadsafe(tool_rows(session_id), loop)
    return list(future.result(timeout=60))


def build(
    *,
    home: Path,
    turns: Any,
    loop: Any,
    idle: Callable[[], bool],
    cap: int = REPLAY_CALLS,
    bench: Any = None,
    folders: Iterable[str | Path] = (),
    halted: Callable[[], bool] | None = None,
) -> Built:
    """The worlds for this round, or why there are none. Blocking; call it off the event loop.

    ``bench`` keeps the brief world's pinned input; ``folders`` are the
    person's clones the round's intake of past coding work read. ``halted``
    answers true once the backend lets go of the round: the budget starts no
    call after that, and the driver cuts the replay in flight. The replays go
    on while comparisons are open, up to the round's ceiling while the plan's
    windows can be read, and up to ``cap`` while they cannot.
    """
    newest = turns.turns(limit=1)
    if not newest:
        return Built(None, "no lead turn is on record yet")
    lead = _replayed_turn(newest[0], turns)
    cli = CLIS.get(lead.cli) if lead is not None else None
    if lead is None or cli is None:
        return Built(None, f"no replay for the lead's CLI ({newest[0].cli}) yet")
    stand_in = ""
    if lead.cli != newest[0].cli:
        stand_in = (
            f"the lead runs on {newest[0].cli}, which has no replay yet; "
            f"replayed on {lead.cli} ({lead.model or 'its default model'}) instead"
        )
    if getattr(sys, "frozen", False):
        return Built(None, "this build cannot start the replay's tool server")
    try:
        from dodaios.agent_chat.runner_cli import (
            SILENT_TURN_REMINDER_ENV,
            _account_env,  # noqa: PLC2701 - the lead's own account environment
        )

        env = _account_env(cli.account)
        prefix = cli.prefix()
    except Exception as exc:  # broad-except: no CLI or no account: no replay tonight
        return Built(None, f"the lead's CLI cannot start: {type(exc).__name__}")
    unfit = cli.unfit(prefix, env)
    if unfit:
        return Built(None, unfit)
    try:
        rows = _tool_rows(lead.session_id, loop)
    except Exception:  # broad-except: without the tool list a replay would offer other tools
        log.info("self-improvement: the lead's tool list could not be read", exc_info=True)
        rows = []
    if not rows:
        return Built(None, "the lead's tool list could not be read")
    scratch = Path(home) / "rsi" / "replay"
    scratch.mkdir(parents=True, exist_ok=True)
    blob = json.dumps(rows, sort_keys=True, ensure_ascii=False, default=str)
    tools_file = scratch / "tools.json"
    tools_file.write_text(blob, encoding="utf-8")
    env = {**env, SILENT_TURN_REMINDER_ENV: "0"}
    platform = Platform(
        cli=lead.cli,
        model=lead.model,
        effort=lead.effort,
        cli_version=_version(prefix, env),
        tools=hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16],
    )
    driver = cli.driver(
        tools_file=tools_file,
        scratch=scratch,
        env=env,
        argv_prefix=prefix,
        session_id=lead.session_id,
        halted=halted,
        cwd=replay_workspace_dir(),
    )
    world = FirstMoveWorld(
        platform=platform,
        driver=driver,
        budget=Budget(
            CEILING_CALLS,
            fallback=cap,
            # How full the lead's plan windows are; ``None``: unreadable.
            usage=lambda: plan_usage(cli.account),
            idle=idle,
            halted=halted,
        ),
        offered=frozenset(str(row["name"]) for row in rows),
        recorded=turns.turn,
    )
    try:
        brief = brief_world.build(world, home=home, turns=turns, bench=bench, folders=folders)
    except Exception as exc:  # broad-except: the brief world is optional; first_move still runs
        log.info("self-improvement: no brief world tonight", exc_info=True)
        brief = f"the brief replay could not be set up: {type(exc).__name__}"
    if isinstance(brief, str):
        return Built(world, brief_reason=brief, stand_in=stand_in)
    return Built(world, brief=brief, stand_in=stand_in)


#: How many recorded turns are looked through for a stand-in.
_STAND_IN_TURNS: Final = 500


def _replayed_turn(newest: Any, turns: Any) -> Any | None:
    """The turn whose CLI, model and effort the round replays on; ``None``: there is none.

    The lead's own (``newest``) when its CLI has a replay; else the newest recorded
    turn on a CLI that has one. A CLI the lead no longer uses still has to pass every
    check of :func:`build` (signed in to its plan, no key, its switches working).
    """
    if newest.cli in CLIS:
        return newest
    for turn in turns.turns(limit=_STAND_IN_TURNS):
        if turn.cli in CLIS:
            return turn
    return None
