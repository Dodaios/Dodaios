"""Planner table: maps each CLI family to its plan builder, with identity refresh."""

from __future__ import annotations

import asyncio
from typing import Any, Final

from dodaios.agent_chat.runner_cli import own_modes
from dodaios.agent_chat.runner_cli.agy import plan_agy
from dodaios.agent_chat.runner_cli.base import CliPlan
from dodaios.agent_chat.runner_cli.claude import plan_claude, plan_glm
from dodaios.agent_chat.runner_cli.codex import plan_codex
from dodaios.agent_chat.runner_cli.cursor import plan_cursor
from dodaios.agent_chat.runner_cli.custom import plan_custom_cli, plan_dsh
from dodaios.agent_chat.runner_cli.devin import plan_devin, plan_devin_cloud
from dodaios.agent_chat.runner_cli.grok import plan_grok
from dodaios.agent_chat.runner_cli.kimi import plan_kimi
from dodaios.agent_chat.runner_cli.opencode import plan_opencode
from dodaios.agent_own_mode import OwnMode

_PLANNERS: Final[dict[str, Any]] = {
    "claude-cli": plan_claude,
    "grok-cli": plan_grok,
    "agy-cli": plan_agy,
    "codex-cli": plan_codex,
    "devin-cli": plan_devin,
    "devin-cloud-cli": plan_devin_cloud,
    "opencode-cli": plan_opencode,
    "kimi-cli": plan_kimi,
    "glm-cli": plan_glm,
    "dsh-cli": plan_dsh,
    "cursor-cli": plan_cursor,
    "custom-cli": plan_custom_cli,
}

#: Where each of them keeps the access mode the person starts it in. One that an agent opens runs
#: in that mode (``dodaios.agent_own_mode``), so every planner has its line here too.
OWN_MODES: Final[dict[str, OwnMode]] = {
    "claude-cli": own_modes.CLAUDE,
    "grok-cli": own_modes.GROK,
    "agy-cli": own_modes.AGY,
    "codex-cli": own_modes.CODEX,
    "opencode-cli": own_modes.OPENCODE,
    "kimi-cli": own_modes.KIMI,
    "glm-cli": own_modes.GLM,
    "dsh-cli": own_modes.DSH,
    "cursor-cli": own_modes.CURSOR,
    "devin-cli": own_modes.DEVIN,
    "custom-cli": own_modes.CUSTOM,
}


#: Every runner this module drives — the catalog route's "is this a CLI
#: seat" question, answered from the planners rather than a second list.
CLI_RUNNERS: Final[frozenset[str]] = frozenset(_PLANNERS)


async def subscription_speeds(runner: str, model: str, account_id: str) -> list[dict[str, str]]:
    """Only native planners with a subscription protocol can offer speed choices."""
    from dodaios.agent_chat import runner_cli
    from dodaios.agent_chat.speed_access import PLATFORMS, available

    platform = PLATFORMS.get(runner)
    if runner not in CLI_RUNNERS or not platform or not model or len(model) > 160:
        return []
    with runner_cli.cli_catalog_scope(account_id=account_id):
        try:
            env = await asyncio.to_thread(runner_cli._account_env, platform)
        except runner_cli.CliUnavailable:
            return []  # A removed or unreadable account cannot grant a tier.
        return await available(runner, model, env)


#: How long an ACP runtime may keep running after it answered the prompt.
_ACP_EXIT_GRACE_S: Final[float] = 10.0


#: An ACP runtime gets this long after ``session/cancel`` to end its turn
#: itself before the process is killed.
_ACP_CANCEL_GRACE_S: Final[float] = 5.0


#: Stall watchdog for ACP turns (AP-19), checked every tick:
#: * the runtime must open its session within the handshake limit — generous,
#:   since an agent may finish its own setup first;
#: * afterwards, the model must say something within the idle limit. The
#:   counter resets on every frame, and pauses while a tool runs or the person
#:   has an approval card open.
_ACP_HANDSHAKE_TIMEOUT_S: Final[float] = 420.0

_ACP_IDLE_TIMEOUT_S: Final[float] = 300.0

_ACP_WATCH_TICK_S: Final[float] = 2.0


def _release_plan(plan: CliPlan | None) -> None:
    """Run a plan's ``after_turn`` once."""
    if plan is None or plan.after_turn is None:
        return
    release, plan.after_turn = plan.after_turn, None
    release()


def remote_binary(runner: str, plan: CliPlan) -> str:
    """The host resolves its own executable, including user-defined and ACP plans."""
    from dodaios.agent_chat.runner_cli.base import CLI_BINARIES

    names = CLI_BINARIES.get(runner)
    if names and names[0]:
        return names[0]
    if not plan.argv or not supports_cli_runner(runner):
        return ""
    command = plan.argv[0].replace("\\", "/").rsplit("/", 1)[-1]
    return command.removesuffix(".exe").removesuffix(".cmd")


def supports_cli_runner(runner: str) -> bool:
    return runner in _PLANNERS
