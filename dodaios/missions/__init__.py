"""Phase-6 Self-Healing Mission Orchestrator.

Subsystem for Worker-Critic loops with worktree isolation, SQLite event store,
and Action/Observation invariant. All components live under
``dodaios.missions.*``. Wave-4 migration: the former ``jarvis.sub_jarvis``
Phase-5 code has been fully removed — Mission Manager + Jarvis-Agent Bridge
are now the only heavy workers (see docs/jarvis-agents-bridge.md §11).

Foundation decisions: docs/adr/0009-self-healing-worker-critic.md
Implementation plan:  docs/phase6-prompt-chain.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dodaios import lazy_attr, lazy_names

__version__ = "0.1.0"

__all__ = [
    "CODEX_SUBAGENT_SLUGS",
    "GROK_BUILD_SUBAGENT_SLUGS",
    "canonical_worker_provider",
    "uuid7_str",
    "write_marker",
]

if TYPE_CHECKING:
    from dodaios.missions.ids import uuid7_str
    from dodaios.missions.standalone_run import write_marker
    from dodaios.missions.worker_runtime.provider_map import (
        CODEX_SUBAGENT_SLUGS,
        GROK_BUILD_SUBAGENT_SLUGS,
        canonical_worker_provider,
    )

_LAZY: dict[str, str] = {
    "CODEX_SUBAGENT_SLUGS": "worker_runtime.provider_map",
    "GROK_BUILD_SUBAGENT_SLUGS": "worker_runtime.provider_map",
    "canonical_worker_provider": "worker_runtime.provider_map",
    "uuid7_str": "ids",
    "write_marker": "standalone_run",
}


def __getattr__(name: str) -> Any:
    return lazy_attr(__name__, _LAZY, name)


def __dir__() -> list[str]:
    return lazy_names(__name__, _LAZY)
