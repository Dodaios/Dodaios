"""Capability catalog derived from the registered local agent runners."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from dodaios.core.worker_provider_slugs import GROK_BUILD_SUBAGENT_SLUGS

# WorkerProtocol implementations already exercised through MissionController.
# Other registered runners remain available to interactive agent chat only;
# registration by itself is not a safe mission adapter.
MISSION_WORKERS = frozenset({"claude-cli", "codex-cli", "agy-cli"}) | frozenset(
    slug for slug in GROK_BUILD_SUBAGENT_SLUGS if slug.endswith("-cli")
)


@dataclass(frozen=True, slots=True)
class RunnerCapability:
    runner: str
    available: bool | None
    operations: tuple[str, ...]
    reason: str = ""
    mode: Literal["mission_worker", "chat_only"] = "chat_only"


def missing_capabilities(required: tuple[str, ...], available: tuple[str, ...]) -> tuple[str, ...]:
    """Return exact unmet broker-tool requirements in stable order."""
    available_set = set(available)
    return tuple(sorted({name for name in required if name not in available_set}))


def list_runner_capabilities(probe: bool = False) -> list[RunnerCapability]:
    """List registered runners; optionally check local installation, never auth.

    ``None`` means installation has not been checked. ACP availability needs a
    configured society and model route, so this registry-only probe does not
    claim that an ACP runtime can execute a task.
    """
    from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
    from dodaios.agent_runtimes import RUNNER_RUNTIMES

    rows: list[RunnerCapability] = []
    mode: Literal["mission_worker", "chat_only"]
    if probe:
        from dodaios.agent_chat.runner_cli.base import cli_installed

    for runner in sorted(set(CLI_RUNNERS) | set(RUNNER_RUNTIMES)):
        if runner in CLI_RUNNERS:
            available = cli_installed(runner) if probe else None
            if runner in MISSION_WORKERS:
                reason = (
                    "" if available is not False
                    else "Runner executable is not installed or not on PATH."
                )
                mode = "mission_worker"
            else:
                reason = (
                    "Registered for interactive chat; no mission WorkerProtocol adapter is wired."
                )
                mode = "chat_only"
            operations = ("chat",)
        else:
            # ACP registration is not proof of a configured agent, route or session.
            available = None
            reason = "ACP runtime is registered for interactive chat; mission adapter is not wired."
            mode = "chat_only"
            operations = ("chat",)
        rows.append(RunnerCapability(runner, available, operations, reason, mode))
    return rows
