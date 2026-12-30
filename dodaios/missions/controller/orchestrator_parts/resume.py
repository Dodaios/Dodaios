"""Parking on a limit, checkpoints and resuming missions."""
from __future__ import annotations

from typing import TYPE_CHECKING

from dodaios.missions.controller import orchestrator as _o

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

    from dodaios.missions.capacity import PaidOffer
    from dodaios.missions.controller.decomposer import MissionPlan, Step
    from dodaios.missions.controller.orchestrator import _ResumeClaim
    from dodaios.missions.controller.orchestrator_parts._host_state import (
        ControllerHostState as _HostBase,
    )
    from dodaios.missions.state_machine import MissionState
else:
    _HostBase = object


class _ResumeMixin(_HostBase):
    """Parking on a limit, checkpoints and resuming missions."""

    async def resume_waiting_missions(self) -> list[str]:
        """One pass over parked missions: resume each whose provider has
        capacity again.

        Sequential on purpose — resumed missions must not compete for the one
        subscription window that just came back. Returns the resumed ids.
        A mission stays parked while the owner's stop holds.
        """
        resumed: list[str] = []
        for mission_id, _prompt, state in await self._manager.store.list_non_terminal_missions():
            if state != _o.MissionState.WAITING_CAPACITY.value:
                continue
            if mission_id in self._running_missions:
                continue
            # Looked at again after the probe: the owner can say stop while it runs.
            if _o.stop_holds().blocking() or not await self._capacity_is_back(mission_id):
                continue
            if _o.stop_holds().blocking():
                continue
            # Its own task, shielded: cancelling the timer loop on shutdown
            # must not tear a resumed mission down half-way. The shutdown path
            # (`cancel_all_running`) finalizes it like any in-flight mission.
            task = _o.asyncio.create_task(
                self.resume_mission(mission_id), name=f"mission-resume-{mission_id[:13]}"
            )
            await _o.asyncio.shield(task)
            resumed.append(mission_id)
        return resumed

    async def resume_mission(self, mission_id: str) -> MissionState:
        """Continue a WAITING_CAPACITY mission exactly from its checkpoint.

        Steps the checkpoint records as approved are not run again; open
        steps get their archived partial work restored into a fresh workspace,
        and the critic's earlier reflections still lead their prompts. Tracked
        in ``_running_missions`` like ``run_mission`` so cancel and shutdown
        reach it.
        """
        claim = await self._claim_resume(mission_id)
        if isinstance(claim, _o.MissionState):
            return claim
        # The owner can say stop during the claim, when no list of running missions names
        # this one yet. From the next line on the stop finds it there.
        if _o.stop_holds().blocking() and await self._repark_on_shutdown(mission_id, "owner_stop"):
            return _o.MissionState.WAITING_CAPACITY
        return await self._run_claimed_resume(mission_id, claim, paid=None)

    async def _claim_resume(self, mission_id: str) -> _ResumeClaim | MissionState:
        """Take a parked mission out of WAITING_CAPACITY for exactly one run.

        Returns the claim, or the mission's current state when it is not
        resumable by this caller (not parked, already running here, or its
        checkpoint is unusable — then it is failed honestly).
        """
        if mission_id in self._running_missions:
            # Already running here — that caller owns the mission and its
            # tracking; a second resume must not touch either.
            view = await self._manager.mission(mission_id)
            return view.state if view is not None else _o.MissionState.FAILED
        view = await self._manager.mission(mission_id)
        if view is None:
            raise KeyError(f"Mission not found: {mission_id}")
        if view.state != _o.MissionState.WAITING_CAPACITY:
            _o.logger.info(
                "resume_mission: %s is %s, not parked — nothing to resume",
                mission_id, view.state.value,
            )
            return view.state

        mission_dir = self._isolation_root / f"mission_{mission_id[:13]}"
        checkpoint = await _o.asyncio.to_thread(_o.read_checkpoint, mission_dir)
        plan = _o._plan_from_checkpoint(checkpoint)
        if checkpoint is None or plan is None:
            _o.logger.error(
                "resume_mission: %s has no usable checkpoint in %s — cannot "
                "continue exactly where it stopped",
                mission_id, mission_dir,
            )
            await self._fail_mission(mission_id, "checkpoint_missing")
            return _o.MissionState.FAILED

        plan_ids = {step.task_id for step in plan.steps}
        done = _o._done_task_ids(checkpoint) & plan_ids
        restore_dirs: dict[str, Path] = {}
        for step in plan.steps:
            artifacts = mission_dir / "tasks" / step.task_id[:13] / "artifacts"
            if step.task_id not in done and artifacts.is_dir():
                restore_dirs[step.task_id] = artifacts

        # The claim: only the caller that moves the mission out of
        # WAITING_CAPACITY runs it, so a mission is never resumed twice.
        if not await self._safe_transition(
            mission_id, _o.MissionState.RUNNING, "capacity_resumed"
        ):
            current = await self._manager.mission(mission_id)
            return current.state if current is not None else _o.MissionState.FAILED
        try:
            return await self._finish_claim(
                mission_id, view.prompt, plan, done, restore_dirs, checkpoint
            )
        except BaseException:
            # The claim moved the mission to RUNNING; nobody will run it now.
            # Put it back so the next tick (or the user) can resume it.
            _o.logger.exception("resume_mission: %s claim failed — parking it again", mission_id)
            await self._safe_transition(
                mission_id, _o.MissionState.WAITING_CAPACITY, "capacity:resume_claim_failed"
            )
            raise

    async def _finish_claim(
        self,
        mission_id: str,
        prompt: str,
        plan: MissionPlan,
        done: set[str],
        restore_dirs: dict[str, Path],
        checkpoint: dict[str, Any],
    ) -> _ResumeClaim:
        """The part of a claim that runs after the RUNNING transition."""
        plan_ids = {step.task_id for step in plan.steps}
        try:
            await self._manager.store.touch_heartbeat(mission_id, _o.now_ms())
        except Exception as hb_exc:  # broad-except: ownership stamp is advisory
            _o.logger.debug("Resume heartbeat failed (non-fatal): %s", hb_exc)
        review_only: set[str] = set()
        review_failures: dict[str, int] = {}
        for entry in checkpoint.get("steps") or []:
            if not isinstance(entry, dict) or entry.get("task_id") not in plan_ids:
                continue
            task_id = str(entry["task_id"])
            if entry.get("pending_review") is True and task_id not in done:
                review_only.add(task_id)
            failures = entry.get("review_failures")
            if isinstance(failures, int) and failures > 0:
                review_failures[task_id] = failures
        return _o._ResumeClaim(
            prompt=prompt,
            plan=plan,
            done=frozenset(done),
            restore_dirs=restore_dirs,
            checkpoint=checkpoint,
            review_only=frozenset(review_only),
            review_failures=review_failures,
        )

    async def _run_claimed_resume(
        self, mission_id: str, claim: _ResumeClaim, *, paid: PaidOffer | None
    ) -> MissionState:
        """Run a claimed mission's open steps. ``paid`` is the offer the user
        approved for this one run; it exists only inside this call."""
        task = _o.asyncio.current_task()
        if task is not None:
            self._running_missions[mission_id] = task
        try:
            checkpoint = claim.checkpoint
            pinned = checkpoint.get("provider")
            if isinstance(pinned, str) and pinned:
                self._resume_family[mission_id] = pinned
            attempts = checkpoint.get("resume_attempts")
            self._resume_attempt[mission_id] = (
                attempts if isinstance(attempts, int) else 0
            ) + 1
            self._resume_done_before[mission_id] = len(claim.done)
            self._resume_pending_before[mission_id] = len(claim.review_only)
            idle = checkpoint.get("idle_parks")
            self._resume_idle_parks[mission_id] = (
                idle if isinstance(idle, int) and not isinstance(idle, bool) else 0
            )
            answers = checkpoint.get("task_answers")
            if isinstance(answers, list) and answers:
                self._task_answers[mission_id] = [str(a) for a in answers]
            if paid is not None:
                self._paid_approval[mission_id] = paid
            if claim.review_failures:
                self._review_failures[mission_id] = dict(claim.review_failures)

            _o.logger.info(
                "resume_mission: %s resumes on %s — %d/%d step(s) already done, "
                "%d with partial work to restore (attempt %d)",
                mission_id,
                f"{paid.provider}/{paid.model} (approved paid run)" if paid else pinned,
                len(claim.done), len(claim.plan.steps), len(claim.restore_dirs),
                self._resume_attempt[mission_id],
            )
            with _o.as_ordered(checkpoint):
                return await self._execute_plan(
                    mission_id,
                    claim.prompt,
                    claim.plan,
                    done_task_ids=claim.done,
                    restore_dirs=claim.restore_dirs,
                    review_only_task_ids=claim.review_only,
                )
        finally:
            if self._running_missions.get(mission_id) is task:
                self._running_missions.pop(mission_id, None)
            self._resume_family.pop(mission_id, None)
            self._resume_attempt.pop(mission_id, None)
            self._resume_done_before.pop(mission_id, None)
            self._resume_pending_before.pop(mission_id, None)
            self._resume_idle_parks.pop(mission_id, None)
            self._paid_approval.pop(mission_id, None)
            self._pending_review.pop(mission_id, None)
            self._review_failures.pop(mission_id, None)

    def _drop_checkpoint(self, mission_id: str) -> None:
        """Delete a terminal mission's checkpoint. ``getattr``: bare test
        fixtures build the class without __init__."""
        root = getattr(self, "_isolation_root", None)
        if root is None:
            return
        _o.delete_checkpoint(root / f"mission_{mission_id[:13]}")

    async def _repark_on_shutdown(self, mission_id: str, reason: str) -> bool:
        """Shutdown path for a running mission that HAS a capacity checkpoint:
        park it again (its checkpoint resumes it after the restart) instead of
        cancelling it. False when it has none or cannot be parked."""
        mission_dir = self._isolation_root / f"mission_{mission_id[:13]}"
        checkpoint = await _o.asyncio.to_thread(_o.read_checkpoint, mission_dir)
        if checkpoint is None:
            return False
        if not await self._safe_transition(
            mission_id, _o.MissionState.WAITING_CAPACITY, f"capacity:{reason}"
        ):
            return False
        raw_reason = checkpoint.get("reason")
        wait_reason = (
            raw_reason if raw_reason in _o.CAPACITY_WAIT_REASON_VALUES else "provider_unavailable"
        )
        steps = [e for e in checkpoint.get("steps") or [] if isinstance(e, dict)]
        provider = checkpoint.get("provider")
        try:
            await self._manager.store.append_and_publish(
                _o.EventEnvelope(
                    mission_id=mission_id,
                    source_actor="kontrollierer",
                    ts_ms=_o.now_ms(),
                    payload=_o.MissionWaitingCapacity(
                        reason=wait_reason,  # type: ignore[arg-type]
                        provider=provider if isinstance(provider, str) else None,
                        steps_done=sum(1 for e in steps if e.get("done") is True),
                        steps_total=len(steps),
                        checkpoint_path=str(mission_dir / "checkpoint.json"),
                        resume_attempt=int(checkpoint.get("resume_attempts") or 0),
                        # Nothing new for the voice layer: the app is stopping.
                        repeat=True,
                    ),
                )
            )
        except Exception:  # broad-except: the state flip already parked it
            _o.logger.exception("Mission %s: re-park event could not be stored", mission_id)
        _o.logger.info("Mission %s parked again on %s (checkpoint kept)", mission_id, reason)
        return True

    def _drop_review_state(self, mission_id: str) -> None:
        """Forget a mission's pending-review bookkeeping (terminal paths).
        ``getattr``: bare test fixtures build the class without __init__."""
        for attr in ("_pending_review", "_review_failures"):
            getattr(self, attr, {}).pop(mission_id, None)

    def _critic_family(self) -> str:
        """The family that grades missions (for the capacity readback)."""
        family_fn = getattr(self._runner, "critic_family", None)
        if callable(family_fn):
            try:
                return str(family_fn())
            except Exception:  # broad-except: a label only; logged
                _o.logger.warning("critic family unreadable", exc_info=True)
        return "claude"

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
        """Park a step whose worker delivered but whose critic could not run.

        The step is marked ``pending_review`` in the checkpoint so a resume
        runs only the critic on the archived result. Capacity waits are
        unbounded (the window comes back); other critic failures count, and
        after ``MAX_REVIEW_RETRIES`` the task fails as critic_unavailable.
        """
        failures = self._review_failures.setdefault(mission_id, {})
        if counts_as_failure:
            failures[step.task_id] = failures.get(step.task_id, 0) + 1
            if failures[step.task_id] >= _o.MAX_REVIEW_RETRIES:
                _o.logger.error(
                    "Task %s: critic failed %d times on delivered work — "
                    "surfacing critic_unavailable",
                    step.task_id, failures[step.task_id],
                )
                return _o.TaskOutcome.CRITIC_UNAVAILABLE
        self._pending_review.setdefault(mission_id, set()).add(step.task_id)
        self._capacity_wait[mission_id] = {
            "reason": reason,
            "provider": provider,
            "error_detail": detail or None,
        }
        return _o.TaskOutcome.WAITING_CAPACITY

    def _check_resume_billing(self, mission_id: str, worker: Any) -> None:
        """A resumed mission may move to ANY subscription (free) or run on the
        metered provider it was configured for; a different metered family is
        a billing switch and goes through the capacity rule instead."""
        pinned = self._resume_family.get(mission_id)
        if pinned is None:
            return
        family = _o.worker_family(worker)
        if _o.is_subscription_family(family) or family == pinned:
            return
        raise _o.WorkerCapacityUnavailable(
            "provider_unavailable",
            pinned,
            f"the configured worker is now the metered {family}; that needs consent",
        )
