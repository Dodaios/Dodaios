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
from typing import Any, Literal

from dodaios.missions.budget import BudgetTracker
from dodaios.missions.capacity import (
    CapacityDecision,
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
    Controller,
    EnvBuilderFn,
    JobFactoryFn,
    WorkerFactoryFn,
    _ResumeClaim,
)
from dodaios.missions.critic.reflections import ReflectionMemory
from dodaios.missions.critic.runner import CriticRunner
from dodaios.missions.critic.verdict import CriticVerdict
from dodaios.missions.events import EventEnvelope
from dodaios.missions.isolation.worktree import WorktreeManager
from dodaios.missions.manager import MissionManager
from dodaios.missions.state_machine import MissionState
from dodaios.missions.workers.base import WorkerProtocol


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

    async def run_mission(self, mission_id: str) -> MissionState:
        raise NotImplementedError

    def amend_mission(self, mission_id: str, instruction: str) -> dict[str, Any]:
        raise NotImplementedError

    def mission_corrections(self, mission_id: str) -> dict[str, Any]:
        raise NotImplementedError

    @staticmethod
    def _can_start_correction(iteration: int, task_t0: float) -> bool:
        raise NotImplementedError

    def cancel_running_mission(self, mission_id: str) -> bool:
        raise NotImplementedError

    def running_mission_ids(self) -> list[str]:
        raise NotImplementedError

    async def cancel_all_running(self, *, reason: str = "app_shutdown") -> list[str]:
        raise NotImplementedError

    async def _run_mission_inner(self, mission_id: str) -> MissionState:
        raise NotImplementedError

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

    async def _execute_plan_steps(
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

    async def _run_task_with_critic_loop(
        self,
        *,
        mission_id: str,
        mission_prompt: str,
        step: Step,
        mission_dir: Path,
        reflections: ReflectionMemory,
        sem: asyncio.Semaphore,
        restore_dir: Path | None = None,
        review_only: bool = False,
    ) -> str:
        raise NotImplementedError

    def _create_worktree(self, **kwargs: Any) -> Path:
        raise NotImplementedError

    def _remove_worktree_only(self, worktree: Path) -> None:
        raise NotImplementedError

    def _finish_task_workspace(self, *, worktree: Path, mission_dir: Path, task_id: str) -> None:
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

    async def _spawn_worker_collect(
        self,
        *,
        worker: WorkerProtocol,
        worker_prompt: str,
        worktree: Path,
        mission_dir: Path,
        log_dir: Path,
        mission_id: str,
        step: Step,
        iteration: int,
        resume_session_id: str | None,
    ) -> Controller._SpawnResult:
        raise NotImplementedError

    async def _safety_scan(
        self, *, mission_id: str, worker_id: str, diff_text: str, log_text: str
    ) -> str | None:
        raise NotImplementedError

    async def _publish_worker_progress(
        self, *, mission_id: str, worker_id: str, note: str, tokens_so_far: int, cost_so_far: float
    ) -> None:
        raise NotImplementedError

    async def _publish_worker_killed(
        self,
        *,
        mission_id: str,
        worker_id: str,
        reason: str,
        error_class: str | None = None,
        error_detail: str | None = None,
    ) -> None:
        raise NotImplementedError

    def _capture_diff(self, worktree: Path) -> str:
        raise NotImplementedError

    def _augment_diff_with_external_writes(
        self, diff_text: str, stream_text: str, worktree: Path
    ) -> str:
        raise NotImplementedError

    def _augment_diff_with_command_evidence(self, diff_text: str, stream_text: str) -> str:
        raise NotImplementedError

    def _augment_diff_with_desktop_action_evidence(self, diff_text: str, stream_text: str) -> str:
        raise NotImplementedError

    def _archive_task_artifacts(
        self, *, worktree: Path, mission_dir: Path, task_id: str, drain_iteration_diffs: bool = True
    ) -> Path | None:
        raise NotImplementedError

    def _read_stream_log(self, log_dir: Path) -> str:
        raise NotImplementedError

    async def _safe_transition(self, mission_id: str, to_state: MissionState, reason: str) -> bool:
        raise NotImplementedError

    async def resume_waiting_missions(self) -> list[str]:
        raise NotImplementedError

    async def _capacity_is_back(self, mission_id: str) -> bool:
        raise NotImplementedError

    async def _worker_capacity_back(
        self, mission_id: str, step: Step, pinned_family: str | None
    ) -> bool:
        raise NotImplementedError

    def _critic_capacity_back(self) -> bool:
        raise NotImplementedError

    def _automatic_paid_decision(
        self, reason: CapacityWaitReason, pinned_family: str | None, spent_usd: float
    ) -> RouteDecision:
        raise NotImplementedError

    async def resume_mission(self, mission_id: str) -> MissionState:
        raise NotImplementedError

    async def _claim_resume(self, mission_id: str) -> _ResumeClaim | MissionState:
        raise NotImplementedError

    async def _finish_claim(
        self,
        mission_id: str,
        prompt: str,
        plan: MissionPlan,
        done: set[str],
        restore_dirs: dict[str, Path],
        checkpoint: dict[str, Any],
    ) -> _ResumeClaim:
        raise NotImplementedError

    async def _run_claimed_resume(
        self, mission_id: str, claim: _ResumeClaim, *, paid: PaidOffer | None
    ) -> MissionState:
        raise NotImplementedError

    async def paid_offer(self, mission_id: str) -> PaidOffer | None:
        raise NotImplementedError

    @property
    def capacity_policy(self) -> CapacityPolicy:
        raise NotImplementedError

    @property
    def paid_option(self) -> PaidOption | None:
        raise NotImplementedError

    async def paid_spent_usd(self, mission_id: str) -> float:
        raise NotImplementedError

    async def _mission_paid_spent(self, mission_id: str) -> float:
        raise NotImplementedError

    async def decide_capacity(
        self,
        mission_id: str,
        decision: CapacityDecision,
        *,
        provider: str | None = None,
        model: str | None = None,
    ) -> MissionState:
        raise NotImplementedError

    def _make_worker(self, mission_id: str, step: Step) -> tuple[Any, PaidCallGate | None]:
        raise NotImplementedError

    def _ledger(self, mission_id: str) -> MissionPaidLedger:
        raise NotImplementedError

    def _authorize_paid(self, mission_id: str) -> RouteDecision:
        raise NotImplementedError

    def _paid_route(
        self, mission_id: str, *, reason: CapacityWaitReason, pinned_family: str | None
    ) -> tuple[RouteDecision, PaidOffer | None]:
        raise NotImplementedError

    def _make_gate(self, mission_id: str, offer: PaidOffer) -> PaidCallGate:
        raise NotImplementedError

    def _critic_gate(self, mission_id: str) -> PaidCallGate | None:
        raise NotImplementedError

    def _paid_exhausted(self, mission_id: str) -> bool:
        raise NotImplementedError

    def _note_paid_charge(
        self, mission_id: str, offer: PaidOffer, automatic: bool, cost: float
    ) -> None:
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

    async def _mission_language(self, mission_id: str) -> str:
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

    async def _publish_worker_draft(
        self,
        *,
        mission_id: str,
        worker_id: str,
        diff: str,
        cost_usd: float,
        tokens_used: int,
        session_id: str,
    ) -> EventEnvelope:
        raise NotImplementedError

    async def _publish_critic_verdict(
        self, *, mission_id: str, worker_id: str, verdict: CriticVerdict, iteration: int
    ) -> None:
        raise NotImplementedError

    async def _publish_correction(
        self,
        *,
        mission_id: str,
        worker_id: str,
        instruction: str,
        iteration: int,
        next_model: str,
        source_actor: Literal["critic", "ui"] = "critic",
    ) -> None:
        raise NotImplementedError
