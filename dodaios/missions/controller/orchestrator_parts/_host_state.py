"""Typing-only view of the host class for the mixins in this package.

The mixins read attributes that `Controller.__init__` sets and call methods their
sibling mixins define. This class declares them so the type checker sees them. It is
imported under `TYPE_CHECKING` only; at run time the mixins derive from `object` and
nothing here exists.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

from dodaios.missions.budget import BudgetTracker
from dodaios.missions.capacity import (
    CapacityPolicy,
    CapacityWaitReason,
    MissionPaidLedger,
    PaidCallGate,
    PaidOffer,
    PaidOption,
    RouteDecision,
)
from dodaios.missions.controller.decomposer import MissionDecomposer, MissionPlan, Step
from dodaios.missions.controller.orchestrator import (
    EnvBuilderFn,
    JobFactoryFn,
    WorkerFactoryFn,
    _ResumeClaim,
)
from dodaios.missions.critic.reflections import ReflectionMemory
from dodaios.missions.critic.runner import CriticRunner
from dodaios.missions.isolation.worktree import WorktreeManager
from dodaios.missions.manager import MissionManager
from dodaios.missions.state_machine import MissionState


class ControllerHostState:
    """Attributes and cross-mixin methods of the host, typed for checking only."""

    _SpawnResult: Any

    @property
    def _worktree_lock(self) -> threading.Lock:
        raise NotImplementedError

    _manager: MissionManager
    _paid_option: PaidOption | None
    _policy: CapacityPolicy
    _decomposer: MissionDecomposer
    _runner: CriticRunner
    _worktrees: WorktreeManager
    _env_builder: EnvBuilderFn
    _budget: BudgetTracker
    _worker_factory: WorkerFactoryFn
    _job_factory: JobFactoryFn
    _isolation_root: Path
    _max_workers: int
    _mission_sem: asyncio.Semaphore
    _mission_deadline_s: float
    _state_locks: dict[str, asyncio.Lock]
    _safety_enabled: bool
    _extra_blocked_globs: tuple[str, ...]
    _task_iter_diffs: dict[str, list[tuple[int, str]]]
    _mission_failure_context: dict[str, dict[str, str | None]]
    _setup_failure_reason: dict[str, str]
    _capacity_wait: dict[str, dict[str, str | None]]
    _resume_family: dict[str, str]
    _resume_attempt: dict[str, int]
    _resume_done_before: dict[str, int]
    _pending_review: dict[str, set[str]]
    _review_failures: dict[str, dict[str, int]]
    _paid_approval: dict[str, PaidOffer]
    _ledgers: dict[str, MissionPaidLedger]
    _run_paid: dict[str, dict[tuple[str, str, bool], dict[str, float]]]
    _wait_family: dict[str, str]
    _resume_idle_parks: dict[str, int]
    _resume_pending_before: dict[str, int]
    _background_runs: set[asyncio.Task[Any]]
    _task_answers: dict[str, list[str]]
    _running_missions: dict[str, asyncio.Task[Any]]

    async def _execute_plan(
        self,
        mission_id: str,
        prompt: str,
        plan: MissionPlan,
        *,
        done_task_ids: frozenset[str] = frozenset(),
        restore_dirs: dict[str, Path] | None = None,
        review_only_task_ids: frozenset[str] = frozenset(),
    ) -> MissionState:
        raise NotImplementedError

    async def _run_iterations(
        self,
        *,
        mission_id: str,
        mission_prompt: str,
        step: Step,
        mission_dir: Path,
        worktree: Path,
        reflections: ReflectionMemory,
        resumed: bool = False,
        review_only: bool = False,
    ) -> str:
        raise NotImplementedError

    async def _publish_worker_progress(
        self, *, mission_id: str, worker_id: str, note: str, tokens_so_far: int, cost_so_far: float
    ) -> None:
        raise NotImplementedError

    def _archive_task_artifacts(
        self, *, worktree: Path, mission_dir: Path, task_id: str, drain_iteration_diffs: bool = True
    ) -> Path | None:
        raise NotImplementedError

    async def _safe_transition(self, mission_id: str, to_state: MissionState, reason: str) -> bool:
        raise NotImplementedError

    async def _capacity_is_back(self, mission_id: str) -> bool:
        raise NotImplementedError

    async def _claim_resume(self, mission_id: str) -> _ResumeClaim | MissionState:
        raise NotImplementedError

    async def _run_claimed_resume(
        self, mission_id: str, claim: _ResumeClaim, *, paid: PaidOffer | None
    ) -> MissionState:
        raise NotImplementedError

    async def _mission_paid_spent(self, mission_id: str) -> float:
        raise NotImplementedError

    def _paid_route(
        self, mission_id: str, *, reason: CapacityWaitReason, pinned_family: str | None
    ) -> tuple[RouteDecision, PaidOffer | None]:
        raise NotImplementedError

    def _make_gate(self, mission_id: str, offer: PaidOffer) -> PaidCallGate:
        raise NotImplementedError

    async def _record_paid_usage(self, mission_id: str) -> None:
        raise NotImplementedError

    def _drop_checkpoint(self, mission_id: str) -> None:
        raise NotImplementedError

    async def _repark_on_shutdown(self, mission_id: str, reason: str) -> bool:
        raise NotImplementedError

    def _drop_review_state(self, mission_id: str) -> None:
        raise NotImplementedError

    def _critic_family(self) -> str:
        raise NotImplementedError

    def _park_for_review(
        self,
        mission_id: str,
        step: Step,
        reason: str,
        provider: str,
        detail: str,
        *,
        counts_as_failure: bool,
    ) -> str:
        raise NotImplementedError

    def _check_resume_billing(self, mission_id: str, worker: Any) -> None:
        raise NotImplementedError

    def _restore_task_workspace(self, worktree: Path, artifacts: Path) -> bool:
        raise NotImplementedError

    async def _park_mission(
        self,
        mission_id: str,
        plan: MissionPlan,
        *,
        prompt: str,
        step_outcomes: dict[str, str],
        partial_artifacts: list[str],
    ) -> MissionState:
        raise NotImplementedError

    async def _approve_mission(
        self, mission_id: str, plan: MissionPlan, *, prompt: str = ""
    ) -> None:
        raise NotImplementedError

    async def _fail_mission(
        self, mission_id: str, reason: str, *, partial_artifacts: list[str] | None = None
    ) -> None:
        raise NotImplementedError

    def _collect_partial_artifacts(self, mission_id: str, plan: MissionPlan | None) -> list[str]:
        raise NotImplementedError

    async def _publish_plan_ready(self, mission_id: str, plan: MissionPlan) -> None:
        raise NotImplementedError

    async def _publish_worker_spawned(
        self,
        *,
        mission_id: str,
        worker_id: str,
        pid: int,
        cli: str,
        model: str,
        worktree: str,
        session_id: str | None,
        step: Step,
    ) -> None:
        raise NotImplementedError
