"""Capability matrix and matching helpers across all coding-agent and ACP runners.

Provides a shared, runner-agnostic capability contract so mission orchestration
and worker spawning select workers that satisfy a task's required capabilities
(e.g. ``code_edit``, ``shell``, ``web_search``, ``vision``, ``long_context``)
across every registered runner without hardcoding a single CLI.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final, Literal

Capability = Literal[
    "code_edit",
    "shell",
    "web_search",
    "vision",
    "long_context",
    "mcp_tools",
    "subagents",
    "streaming",
]

KNOWN_CAPABILITIES: Final[frozenset[str]] = frozenset(
    {
        "code_edit",
        "shell",
        "web_search",
        "vision",
        "long_context",
        "mcp_tools",
        "subagents",
        "streaming",
    }
)

ACP_RUNNERS: Final[frozenset[str]] = frozenset({"hermes", "openclaw"})

# Keep runner IDs local to the orchestrator layer to avoid introducing a
# cross-layer import cycle into ``dodaios.agent_chat``; parity with
# ``dodaios.agent_chat.runner_cli.plans.CLI_RUNNERS`` is enforced by tests.
CLI_RUNNERS: Final[frozenset[str]] = frozenset(
    {
        "claude-cli",
        "grok-cli",
        "agy-cli",
        "codex-cli",
        "devin-cli",
        "devin-cloud-cli",
        "opencode-cli",
        "kimi-cli",
        "glm-cli",
        "dsh-cli",
        "cursor-cli",
        "custom-cli",
    }
)


@dataclass(frozen=True, slots=True)
class RunnerCapabilityProfile:
    """Declared capabilities and limits for one worker/agent runner."""

    runner: str
    capabilities: frozenset[str]
    max_context_tokens: int
    supports_acp: bool = False
    notes: str = ""


_BASE_CLI_CAPS: Final[frozenset[str]] = frozenset(
    {"code_edit", "shell", "streaming"}
)

# Shared capability matrix covering every runner registered in CLI_RUNNERS,
# ACP runtimes, and the direct brain API runner. Never hardcodes one CLI as
# the sole supported worker.
RUNNER_CAPABILITY_MATRIX: Final[Mapping[str, RunnerCapabilityProfile]] = {
    "claude-cli": RunnerCapabilityProfile(
        runner="claude-cli",
        capabilities=frozenset(
            {
                "code_edit",
                "shell",
                "web_search",
                "vision",
                "long_context",
                "mcp_tools",
                "subagents",
                "streaming",
            }
        ),
        max_context_tokens=200_000,
    ),
    "codex-cli": RunnerCapabilityProfile(
        runner="codex-cli",
        capabilities=frozenset(
            {
                "code_edit",
                "shell",
                "web_search",
                "vision",
                "long_context",
                "mcp_tools",
                "subagents",
                "streaming",
            }
        ),
        max_context_tokens=200_000,
    ),
    "agy-cli": RunnerCapabilityProfile(
        runner="agy-cli",
        capabilities=frozenset(
            {
                "code_edit",
                "shell",
                "web_search",
                "vision",
                "long_context",
                "mcp_tools",
                "subagents",
                "streaming",
            }
        ),
        max_context_tokens=200_000,
    ),
    "cursor-cli": RunnerCapabilityProfile(
        runner="cursor-cli",
        capabilities=frozenset(
            {
                "code_edit",
                "shell",
                "web_search",
                "long_context",
                "mcp_tools",
                "streaming",
            }
        ),
        max_context_tokens=128_000,
    ),
    "opencode-cli": RunnerCapabilityProfile(
        runner="opencode-cli",
        capabilities=frozenset(
            {
                "code_edit",
                "shell",
                "long_context",
                "mcp_tools",
                "streaming",
            }
        ),
        max_context_tokens=128_000,
    ),
    "devin-cli": RunnerCapabilityProfile(
        runner="devin-cli",
        capabilities=frozenset(
            {
                "code_edit",
                "shell",
                "web_search",
                "long_context",
                "streaming",
            }
        ),
        max_context_tokens=128_000,
    ),
    "devin-cloud-cli": RunnerCapabilityProfile(
        runner="devin-cloud-cli",
        capabilities=frozenset(
            {
                "code_edit",
                "shell",
                "web_search",
                "long_context",
                "streaming",
            }
        ),
        max_context_tokens=128_000,
        notes="Remote cloud worker execution.",
    ),
    "grok-cli": RunnerCapabilityProfile(
        runner="grok-cli",
        capabilities=frozenset(
            {
                "code_edit",
                "shell",
                "web_search",
                "long_context",
                "streaming",
            }
        ),
        max_context_tokens=128_000,
    ),
    "kimi-cli": RunnerCapabilityProfile(
        runner="kimi-cli",
        capabilities=frozenset(
            {
                "code_edit",
                "shell",
                "long_context",
                "streaming",
            }
        ),
        max_context_tokens=128_000,
    ),
    "glm-cli": RunnerCapabilityProfile(
        runner="glm-cli",
        capabilities=frozenset(
            {
                "code_edit",
                "shell",
                "long_context",
                "streaming",
            }
        ),
        max_context_tokens=128_000,
    ),
    "dsh-cli": RunnerCapabilityProfile(
        runner="dsh-cli",
        capabilities=_BASE_CLI_CAPS,
        max_context_tokens=64_000,
        notes="Shell-driven CLI runner without guaranteed vision or MCP.",
    ),
    "custom-cli": RunnerCapabilityProfile(
        runner="custom-cli",
        capabilities=_BASE_CLI_CAPS,
        max_context_tokens=64_000,
        notes="User-configured custom CLI runner.",
    ),
    "hermes": RunnerCapabilityProfile(
        runner="hermes",
        capabilities=frozenset(
            {
                "code_edit",
                "shell",
                "web_search",
                "long_context",
                "mcp_tools",
                "subagents",
                "streaming",
            }
        ),
        max_context_tokens=128_000,
        supports_acp=True,
    ),
    "openclaw": RunnerCapabilityProfile(
        runner="openclaw",
        capabilities=frozenset(
            {
                "code_edit",
                "shell",
                "web_search",
                "long_context",
                "mcp_tools",
                "subagents",
                "streaming",
            }
        ),
        max_context_tokens=128_000,
        supports_acp=True,
    ),
    "brain": RunnerCapabilityProfile(
        runner="brain",
        capabilities=frozenset(
            {
                "web_search",
                "vision",
                "long_context",
                "mcp_tools",
                "streaming",
            }
        ),
        max_context_tokens=128_000,
        notes="Direct API brain runner without native worktree shell unless tool-granted.",
    ),
}


def _normalize_runner(runner: str) -> str:
    return (runner or "").strip().lower()


def _normalize_capabilities(required: Iterable[str]) -> frozenset[str]:
    return frozenset(c.strip().lower() for c in required if c and c.strip())


def all_known_runners() -> tuple[str, ...]:
    """Every CLI, ACP, and built-in runner covered by the capability matrix."""
    return tuple(sorted(set(CLI_RUNNERS) | set(ACP_RUNNERS) | set(RUNNER_CAPABILITY_MATRIX)))


def capabilities_for_runner(
    runner: str,
    *,
    overrides: Mapping[str, RunnerCapabilityProfile] | None = None,
) -> RunnerCapabilityProfile:
    """Return the capability profile for ``runner``, with a conservative fallback."""
    key = _normalize_runner(runner)
    if overrides and key in overrides:
        return overrides[key]
    if key in RUNNER_CAPABILITY_MATRIX:
        return RUNNER_CAPABILITY_MATRIX[key]
    if key in CLI_RUNNERS:
        return RunnerCapabilityProfile(
            runner=key,
            capabilities=_BASE_CLI_CAPS,
            max_context_tokens=64_000,
        )
    return RunnerCapabilityProfile(
        runner=key or "unknown",
        capabilities=frozenset({"streaming"}),
        max_context_tokens=32_000,
        notes="Unrecognized runner; conservative minimal capabilities assumed.",
    )


def missing_capabilities(
    runner: str,
    required: Iterable[str],
    *,
    overrides: Mapping[str, RunnerCapabilityProfile] | None = None,
) -> tuple[str, ...]:
    """Sorted capabilities required by the task that ``runner`` does not declare."""
    need = _normalize_capabilities(required)
    profile = capabilities_for_runner(runner, overrides=overrides)
    return tuple(sorted(need - profile.capabilities))


def runner_satisfies(
    runner: str,
    required: Iterable[str],
    *,
    min_context_tokens: int = 0,
    overrides: Mapping[str, RunnerCapabilityProfile] | None = None,
) -> bool:
    """True when ``runner`` declares all ``required`` capabilities and context size."""
    profile = capabilities_for_runner(runner, overrides=overrides)
    if profile.max_context_tokens < max(0, int(min_context_tokens)):
        return False
    return _normalize_capabilities(required).issubset(profile.capabilities)


def select_capable_runners(
    required: Iterable[str],
    available: Iterable[str] | None = None,
    *,
    preferred: str | None = None,
    min_context_tokens: int = 0,
    overrides: Mapping[str, RunnerCapabilityProfile] | None = None,
) -> list[str]:
    """Return all capable runners from ``available`` in deterministic priority order.

    If ``preferred`` is capable and present, it is placed first. Remaining
    capable runners are ordered by descending context window, descending
    capability count, and lexicographical runner name so selection is stable.
    """
    pool = (
        tuple(dict.fromkeys(_normalize_runner(r) for r in available if _normalize_runner(r)))
        if available is not None
        else all_known_runners()
    )
    pref = _normalize_runner(preferred or "")
    capable = [
        runner
        for runner in pool
        if runner_satisfies(
            runner,
            required,
            min_context_tokens=min_context_tokens,
            overrides=overrides,
        )
    ]

    def _rank(runner: str) -> tuple[int, int, int, str]:
        profile = capabilities_for_runner(runner, overrides=overrides)
        return (
            0 if runner == pref else 1,
            -profile.max_context_tokens,
            -len(profile.capabilities),
            runner,
        )

    return sorted(capable, key=_rank)


def pick_worker_runner(
    required: Iterable[str],
    available: Iterable[str] | None = None,
    *,
    preferred: str | None = None,
    min_context_tokens: int = 0,
    overrides: Mapping[str, RunnerCapabilityProfile] | None = None,
) -> str | None:
    """Pick the single best capable runner, or None if no runner satisfies ``required``."""
    matches = select_capable_runners(
        required,
        available=available,
        preferred=preferred,
        min_context_tokens=min_context_tokens,
        overrides=overrides,
    )
    return matches[0] if matches else None


__all__ = [
    "ACP_RUNNERS",
    "KNOWN_CAPABILITIES",
    "RUNNER_CAPABILITY_MATRIX",
    "Capability",
    "RunnerCapabilityProfile",
    "all_known_runners",
    "capabilities_for_runner",
    "missing_capabilities",
    "pick_worker_runner",
    "runner_satisfies",
    "select_capable_runners",
]
