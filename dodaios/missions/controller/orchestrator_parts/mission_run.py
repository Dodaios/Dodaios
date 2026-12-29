"""Public run and cancel entry points, plan execution and the per-task critic loop."""
from __future__ import annotations

from typing import TYPE_CHECKING

from dodaios.missions.controller import orchestrator as _o

if TYPE_CHECKING:
    import asyncio
    from pathlib import Path
    from typing import Any

    from dodaios.missions.controller.decomposer import MissionPlan, Step
    from dodaios.missions.controller.orchestrator_parts._host_state import (
        ControllerHostState as _HostBase,
    )
    from dodaios.missions.critic.reflections import ReflectionMemory
    from dodaios.missions.state_machine import MissionState
else:
    _HostBase = object


class _MissionRunMixin(_HostBase):
    """Public run and cancel entry points, plan execution and the per-task critic loop."""

    async def run_mission(self, mission_id: str) -> MissionState:
        """Runs a mission end-to-end and returns the final state.

        Returns: APPROVED | FAILED | CANCELLED | TIMED_OUT | WAITING_CAPACITY.

        The in-flight asyncio task is tracked in ``_running_missions`` so an
        external cancel (REST ``POST /api/missions/{id}/cancel``) can abort
        the run mid-flight via :meth:`cancel_running_mission`.
        """
        task = _o.asyncio.current_task()
        if task is not None:
            self._running_missions[mission_id] = task
        try:
            return await self._run_mission_inner(mission_id)
        finally:
            self._running_missions.pop(mission_id, None)

    def amend_mission(self, mission_id: str, instruction: str) -> dict[str, Any]:
        """Keep a correction the user gave while the mission runs.

        The running worker cannot be told anything; every later attempt of
        every step is given the correction, and an attempt it arrived during
        is followed by one more. Raises ``ValueError`` for an empty or
        oversized instruction. Blocking file I/O: call off the event loop.
        """
        mission_dir = self._isolation_root / f"mission_{mission_id[:13]}"
        inbox = _o.CorrectionInbox(mission_dir)
        correction = inbox.add(instruction)
        _o.logger.info("Mission %s: correction %d recorded", mission_id, correction.number)
        return {
            "number": correction.number,
            "text": correction.text,
            "running": mission_id in self._running_missions,
        }

    def mission_corrections(self, mission_id: str) -> dict[str, Any]:
        """The mission's corrections and the ones a step finished without."""
        inbox = _o.CorrectionInbox(self._isolation_root / f"mission_{mission_id[:13]}")
        corrections = inbox.read()
        if not corrections:
            return {}
        return {
            "corrections": [item.to_dict() for item in corrections],
            "unapplied_corrections": [item.to_dict() for item in inbox.unapplied()],
        }

    def cancel_running_mission(self, mission_id: str) -> bool:
        """Cancel the in-flight ``run_mission`` task for this mission.

        Returns ``True`` iff a live task was found and received the cancel
        request. The cancellation propagates through the per-step TaskGroup;
        every worker's Job-Object context manager closes on exit and kills
        the worker subprocess tree — the same teardown path the wall-clock
        mission timeout uses. Callers must flip the mission state to
        CANCELLED *before* calling this so a late terminal transition from
        the dying task cannot race the user's decision (``_safe_transition``
        and ``_fail_mission`` both tolerate the already-terminal state).
        """
        # The caller made the mission terminal (CANCELLED): a parked mission's
        # checkpoint has nothing left to resume.
        self._drop_checkpoint(mission_id)
        task = self._running_missions.get(mission_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    def running_mission_ids(self) -> list[str]:
        """Ids of missions whose ``run_mission`` task is currently in flight.

        Public, read-only accessor over the private tracking map so the restart
        guard (POST /api/settings/restart-app) can refuse to silently kill live
        missions. A done/cancelled task is excluded — the same liveness test
        ``cancel_running_mission``/``cancel_all_running`` use — so a finished
        mission never spuriously blocks a restart.
        """
        return [
            mission_id
            for mission_id, task in self._running_missions.items()
            if task is not None and not task.done()
        ]

    async def cancel_all_running(self, *, reason: str = "app_shutdown") -> list[str]:
        """Finalize + kill every in-flight mission (shutdown/restart path).

        Live incident 2026-06-10 19:24:12 (missions 019eb27f + 019eb288):
        the app's self-restart killed the process with two missions in
        flight; nothing finalized them, so they lingered non-terminal until
        the recovery re-sweep buried them 30 minutes later as opaque
        crash_recovery / ERROR cards with zero artifacts. On shutdown each
        tracked mission is flipped to CANCELLED FIRST (terminal wall — the
        same protocol as the REST cancel route), then its run task is
        cancelled and awaited briefly so the dying tasks finish their
        teardown before the mission store closes.

        Returns the mission ids that were finalized. Never raises — a
        failing state flip is logged and the task is cancelled anyway.
        """
        finalized: list[str] = []
        tasks: list[asyncio.Task[Any]] = []
        for mission_id in list(self._running_missions.keys()):
            task = self._running_missions.get(mission_id)
            if task is None or task.done():
                continue
            # A mission resumed from a capacity checkpoint is parked again,
            # not cancelled: its checkpoint still holds the work, and the
            # next start resumes it (dodaios/missions/capacity.py). Under the
            # emergency stop only while a hold keeps the timer away from it.
            may_park = reason != "owner_stop" or _o.stop_holds().blocking() is not None
            if may_park and await self._repark_on_shutdown(mission_id, reason):
                task.cancel()
                tasks.append(task)
                finalized.append(mission_id)
                continue
            transitioned = False
            try:
                await self._manager.transition_state(
                    mission_id,
                    _o.MissionState.CANCELLED,
                    reason=reason,
                    source_actor="kontrollierer",
                )
                transitioned = True
            except _o.IllegalStateTransition:
                # Already terminal — still cancel the zombie task below.
                pass
            except Exception:  # broad-except: shutdown must never crash here
                _o.logger.exception(
                    "cancel_all_running: state flip failed for %s", mission_id
                )
            if transitioned:
                try:
                    await self._manager.store.append_and_publish(
                        _o.EventEnvelope(
                            mission_id=mission_id,
                            source_actor="kontrollierer",
                            ts_ms=_o.now_ms(),
                            payload=_o.MissionCancelled(
                                cascade=True,
                                reason=reason,
                            ),
                        )
                    )
                except Exception:  # broad-except: shutdown still kills the worker
                    _o.logger.exception(
                        "cancel_all_running: terminal event failed for %s",
                        mission_id,
                    )
            task.cancel()
            tasks.append(task)
            finalized.append(mission_id)
        if tasks:
            with _o.suppress(Exception):
                await _o.asyncio.wait(tasks, timeout=5.0)
            _o.logger.info(
                "cancel_all_running: finalized %d in-flight mission(s) as "
                "CANCELLED (%s): %s",
                len(finalized), reason, finalized,
            )
        return finalized

    async def _run_mission_inner(self, mission_id: str) -> MissionState:
        """Mission body — the tracking wrapper lives in :meth:`run_mission`."""
        view = await self._manager.mission(mission_id)
        if view is None:
            raise KeyError(f"Mission not found: {mission_id}")

        # Idempotency guard: a SUCCESSFULLY-completed (APPROVED) or explicitly
        # CANCELLED mission must never be re-run. Both the REST path
        # (missions_routes background_task) and the voice path (spawn_openclaw)
        # call run_mission with no such check, so a stale re-dispatch re-emitted
        # a second created->plan->approved lifecycle with no worker run (live
        # 2026-05-29 on mission_019e70d0 — a duplicate Outputs card + re-spend).
        # Error states (FAILED / TIMED_OUT / ESCALATED / ORCHESTRATOR_CRASH)
        # stay re-runnable ON PURPOSE: a crash_recovery'd mission must still be
        # retryable to completion (test_recovery_then_rerun_is_idempotent).
        # A parked mission continues only through `resume_mission`, from its
        # checkpoint — a fresh run would re-plan and redo finished steps.
        if view.state in (
            _o.MissionState.APPROVED,
            _o.MissionState.CANCELLED,
            _o.MissionState.WAITING_CAPACITY,
        ):
            _o.logger.info(
                "run_mission: %s already %s — skipping re-run",
                mission_id, view.state.value,
            )
            return view.state

        # PENDING -> RUNNING
        await self._safe_transition(mission_id, _o.MissionState.RUNNING, "kontrollierer-start")
        # Claim ownership before planning so recovery can tell, from the very
        # first second, whether the process running this mission still exists.
        try:
            await self._manager.store.touch_heartbeat(mission_id, _o.now_ms())
        except Exception as hb_exc:  # broad-except: ownership stamp is advisory; freshness guard
            _o.logger.debug("Initial mission heartbeat failed (non-fatal): %s", hb_exc)

        # Decomposer: determine the plan.
        try:
            plan = await self._decomposer.decompose(view.prompt)
        except Exception as exc:  # noqa: BLE001
            _o.logger.exception("Controller: decompose failed")
            await self._fail_mission(mission_id, f"decompose_failed: {exc}")
            return _o.MissionState.FAILED

        # MissionPlanReady on bus + DB
        await self._publish_plan_ready(mission_id, plan)
        _o.logger.info(
            "swarm team: coordinator -> scouts -> builders mission=%s "
            "steps=%d n_workers=%d slugs=%s expected_output=%r",
            mission_id,
            len(plan.steps),
            plan.n_workers,
            ",".join(step.slug for step in plan.steps),
            plan.expected_output,
        )
        # It asks as whoever ordered it does, also when the person runs it again.
        order = _o.joined(_o.handed_on(), await self._manager.store.order_of(mission_id))
        with _o.as_ordered(order):
            return await self._execute_plan(mission_id, view.prompt, plan)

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
        """One run of a mission's plan, with its paid-use ledger open.

        The ledger starts from what the mission already paid in earlier runs
        (cumulative cap); a manual approval of this run grants up to
        ``PAID_MISSION_CAP_USD`` more. What this run paid is logged as
        ``MissionPaidUsage`` when it ends.
        """
        ledger = _o.MissionPaidLedger(await self._mission_paid_spent(mission_id))
        if mission_id in self._paid_approval:
            ledger.grant_manual()
        self._ledgers[mission_id] = ledger
        self._run_paid[mission_id] = {}
        try:
            return await self._execute_plan_steps(
                mission_id,
                prompt,
                plan,
                done_task_ids=done_task_ids,
                restore_dirs=restore_dirs,
                review_only_task_ids=review_only_task_ids,
            )
        finally:
            await self._record_paid_usage(mission_id)
            self._ledgers.pop(mission_id, None)
            self._run_paid.pop(mission_id, None)
            self._wait_family.pop(mission_id, None)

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
        """Run the plan's open steps, then aggregate every step's outcome.

        ``done_task_ids`` are steps a checkpoint records as approved: they are
        not run again and count as approved. ``restore_dirs`` maps an open
        step to the artifacts its earlier attempt archived, restored into the
        fresh workspace before the worker starts (see ``resume_mission``).
        """
        restore_dirs = restore_dirs or {}

        # Mission directory for reflections + logs.
        # 2026-05-17 (BUG-LIVE-10): UUID7 IDs share the first 8 hex chars
        # when dispatched within the same millisecond — five sequential
        # missions in a burst test all collapsed into a single
        # `mission_019e3600` directory and overwrote each other's
        # artifacts. 13 chars (`019e3600-a84e`) include the random
        # block and stay collision-free under any realistic dispatch
        # cadence while keeping paths readable.
        mission_dir = self._isolation_root / f"mission_{mission_id[:13]}"
        mission_dir.mkdir(parents=True, exist_ok=True)
        reflections = _o.ReflectionMemory(mission_dir)

        # Parallel task execution with semaphore limit
        sem = _o.asyncio.Semaphore(min(plan.n_workers, self._max_workers))
        step_outcomes: dict[str, str] = {
            tid: _o.TaskOutcome.APPROVED
            for tid in done_task_ids
            if any(step.task_id == tid for step in plan.steps)
        }
        task_outcomes: list[str] = list(step_outcomes.values())
        orders: list[dict[str, Any]] = []

        async def _run(step: _o.Step) -> None:
            outcome = await self._run_task_with_critic_loop(
                mission_id=mission_id,
                mission_prompt=prompt,
                step=step,
                mission_dir=mission_dir,
                reflections=reflections,
                sem=sem,
                restore_dir=restore_dirs.get(step.task_id),
                review_only=step.task_id in review_only_task_ids,
            )
            task_outcomes.append(outcome)
            step_outcomes[step.task_id] = outcome
            orders.append(_o.handed_on())  # what a correction on the way made of it

        # Cross-mission concurrency cap: serialise the heavy claude
        # (worker + critic) phase so a burst of missions cannot overload the
        # Claude Max OAuth and crash the critics (critic_unavailable). The
        # within-mission `sem` above still bounds per-step parallelism.
        async with self._mission_sem:
            try:
                async with _o.asyncio.timeout(self._mission_deadline_s):
                    async with _o.asyncio.TaskGroup() as tg:
                        for step in plan.steps:
                            if step.task_id in step_outcomes:
                                continue  # approved in an earlier run
                            tg.create_task(_run(step), name=f"task-{step.task_id[:13]}")
            except TimeoutError:
                # The mission ran past its wall-clock deadline. TaskGroup
                # cancellation has already propagated to the worker(s) — their
                # Job Objects close on context exit and kill the subprocesses.
                # Fail HONESTLY as a timeout (not the generic "worker aborted").
                _o.logger.warning(
                    "run_mission: mission %s exceeded the %.0fs wall-clock "
                    "deadline — failing as attempts_timed_out",
                    mission_id, self._mission_deadline_s,
                )
                partial = self._collect_partial_artifacts(mission_id, plan)
                await self._fail_mission(
                    mission_id, "attempts_timed_out", partial_artifacts=partial
                )
                return _o.MissionState.FAILED

        # The checkpoint and what the end of the mission starts ask as its steps did.
        _o.mark_asks_first(_o.joined(*orders))

        # Aggregate
        # A plan that produced no task outcomes at all must never be approved
        # (all(...) over an empty list is vacuously True). Treat zero work as a
        # task error, not a silent success.
        if not task_outcomes:
            _o.logger.warning(
                "run_mission: %s produced no task outcomes — failing", mission_id
            )
            await self._fail_mission(mission_id, "task_error")
            return _o.MissionState.FAILED
        if all(o == _o.TaskOutcome.APPROVED for o in task_outcomes):
            await self._approve_mission(mission_id, plan, prompt=prompt)
            return _o.MissionState.APPROVED

        # Which task failed determines the failure reason.
        # Collect per-iter diff paths once so we can attach them to every
        # failure mode (not just CRITIC_UNAVAILABLE) — even a budget-cap
        # or critic-reject is more recoverable when the user can see the
        # work the worker actually produced.
        partial = self._collect_partial_artifacts(mission_id, plan)
        # A task without worker capacity parks the whole mission with a
        # checkpoint — the finished steps are kept, nothing is failed and no
        # provider is switched (dodaios/missions/capacity.py). Only an exceeded
        # budget outranks it: that is a hard stop, not a wait.
        if (
            _o.TaskOutcome.WAITING_CAPACITY in task_outcomes
            and _o.TaskOutcome.BUDGET_EXCEEDED not in task_outcomes
        ):
            return await self._park_mission(
                mission_id,
                plan,
                prompt=prompt,
                step_outcomes=step_outcomes,
                partial_artifacts=partial,
            )
        # Execution/setup failures outrank review outcomes in a multi-task
        # mission. Otherwise one review time guard can mask a real worker crash
        # in another step and show the user the wrong terminal cause.
        if _o.TaskOutcome.BUDGET_EXCEEDED in task_outcomes:
            await self._fail_mission(
                mission_id, "budget_exceeded", partial_artifacts=partial
            )
        elif _o.TaskOutcome.SETUP_FAILED in task_outcomes:
            # Worktree-create failure (path cap / git index lock / missing git
            # binary / no .git repo) — surface an actionable cause instead of
            # the generic "worker aborted" (#8). AP-23 wave-2 finding 1: the
            # classified reason (git_missing / source_checkout_unavailable)
            # set by `_run_task_with_critic_loop`'s except clause takes
            # priority over the pre-existing generic fallback.
            setup_reason = self._setup_failure_reason.pop(
                mission_id, "worktree_setup_failed"
            )
            await self._fail_mission(
                mission_id, setup_reason, partial_artifacts=partial
            )
        elif _o.TaskOutcome.TIMED_OUT in task_outcomes:
            # Final-attempt wall-clock timeout — honest "timeout" reason instead
            # of the generic "worker aborted" (deep-dive 2026-06-07,
            # mission 019ea1da). The WorkerKilled event already carries
            # reason="timeout"; surface the same truth at the mission level so
            # the voice layer never speaks the "worker aborted" phrase for a run
            # that simply ran out of time.
            # A worker timeout outranks review outcomes in another step because
            # it is an execution failure and must remain visible. Budget remains
            # the only higher-priority aggregate terminal cause.
            await self._fail_mission(
                mission_id, "attempts_timed_out", partial_artifacts=partial
            )
        elif _o.TaskOutcome.ERROR in task_outcomes:
            await self._fail_mission(
                mission_id, "task_error", partial_artifacts=partial
            )
        # CRITIC_UNAVAILABLE has priority over the other review outcomes: when
        # the critic crashed before iter0's verdict, later empty-diff rounds do
        # not turn that infrastructure failure into ordinary exhaustion.
        elif _o.TaskOutcome.CRITIC_UNAVAILABLE in task_outcomes:
            await self._fail_mission(
                mission_id, "critic_unavailable", partial_artifacts=partial
            )
        elif _o.TaskOutcome.REJECTED in task_outcomes:
            await self._fail_mission(
                mission_id, "critic_rejected", partial_artifacts=partial
            )
        elif _o.TaskOutcome.TIME_BUDGET_EXHAUSTED in task_outcomes:
            await self._fail_mission(
                mission_id,
                "review_time_budget_exhausted",
                partial_artifacts=partial,
            )
        elif _o.TaskOutcome.EXHAUSTED in task_outcomes:
            await self._fail_mission(
                mission_id, "critic_loop_exhausted", partial_artifacts=partial
            )
        else:
            await self._fail_mission(
                mission_id, "task_error", partial_artifacts=partial
            )
        return _o.MissionState.FAILED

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
        """Runs a step through the Worker+Critic loop (max MAX_CRITIC_LOOPS).

        ``restore_dir`` is this step's archived artifacts from a run that was
        parked for capacity; its work is put back into the fresh workspace so
        the worker continues instead of starting over.
        """
        async with sem:
            try:
                # Pre-spawn budget check — do not start a worker if already over.
                self._budget.assert_under_limit(mission_id)
            except _o.BudgetExceeded as exc:
                _o.logger.warning("Task %s: pre-spawn budget exceeded: %s", step.task_id, exc)
                return _o.TaskOutcome.BUDGET_EXCEEDED

            try:
                # `step.needs_repo` (default True) decides the workspace shape:
                # True → full registered worktree of the repo (isolation for
                # repo tasks); False → lean empty git repo for standalone
                # external-artefact tasks so the worker isn't forced to explore
                # the whole codebase first. The AGENTS.md contract is
                # materialised into BOTH shapes identically (below), and
                # `_capture_diff` works against both because each has a HEAD.
                #
                # Off the loop: a full worktree of this repo is several git
                # subprocesses and thousands of file writes. Run inline it
                # froze every route and WebSocket of the desktop app for 15 s+
                # (loop-watchdog stack 2026-10-02: worktree.create ->
                # _write_base_sha -> CreateProcess).
                worktree = await _o.asyncio.to_thread(
                    self._create_worktree,
                    mission_slug=_o._short_slug(mission_prompt),
                    task_id=step.task_id,
                    needs_repo=step.needs_repo,
                )
            except (
                _o.SourceCheckoutUnavailableError,
                _o.subprocess.CalledProcessError,
                ValueError,
                OSError,
            ) as exc:
                # OSError added (AP-23 wave-2 finding 1): a missing git binary
                # raises FileNotFoundError (an OSError subclass), which used
                # to escape uncaught here and crash every mission — even a
                # pure in-process API-worker task, since every task is
                # wrapped in a worktree first. Classify the cause so the
                # aggregation branch in ``run_mission`` can surface an
                # actionable reason instead of the generic
                # "worktree_setup_failed" for every facet.
                _o.logger.exception("Task %s: worktree-create failed: %s", step.task_id, exc)
                self._setup_failure_reason[mission_id] = (
                    _o._classify_worktree_setup_failure(exc)
                )
                return _o.TaskOutcome.SETUP_FAILED

            # BUG-021 fix: materialise AGENTS.md contract into the worktree so
            # the worker has Read/Write/Edit tool grants in scope. claude
            # --print reads AGENTS.md from cwd; without it the worker boots
            # in chat-only mode and hallucinates "I created the file"
            # without invoking a Write tool. Best-effort: a failure here
            # only regresses to the pre-fix behaviour and must not block
            # the mission.
            try:
                _o.materialize_worker_contract(worktree, mission_id)
            except Exception:  # noqa: BLE001
                _o.logger.warning(
                    "materialize_worker_contract failed for %s",
                    worktree, exc_info=True,
                )

            restored = False
            if restore_dir is not None:
                restored = await _o.asyncio.to_thread(
                    self._restore_task_workspace, worktree, restore_dir
                )

            if review_only and not restored:
                # Only the review is owed and the delivered result could not
                # be put back: re-running the worker would redo (and possibly
                # re-bill) finished work. Park; after MAX_REVIEW_RETRIES such
                # failures the step fails honestly as critic_unavailable.
                _o.logger.warning(
                    "Task %s: the saved result for its pending review could not "
                    "be restored — parking instead of re-running the worker",
                    step.task_id,
                )
                try:
                    return self._park_for_review(
                        mission_id, step, "provider_unavailable", self._critic_family(),
                        "the saved result could not be restored for review",
                        counts_as_failure=True,
                    )
                finally:
                    await _o.asyncio.shield(
                        _o.asyncio.to_thread(self._remove_worktree_only, worktree)
                    )

            try:
                return await self._run_iterations(
                    mission_id=mission_id,
                    mission_prompt=mission_prompt,
                    step=step,
                    mission_dir=mission_dir,
                    worktree=worktree,
                    reflections=reflections,
                    resumed=restored,
                    review_only=review_only and restored,
                )
            finally:
                # Archive + teardown run in a worker thread (git and file
                # copies would otherwise stall the loop) and are shielded: a
                # second cancellation interrupts only this wait, never the
                # cleanup, which the thread always finishes.
                await _o.asyncio.shield(
                    _o.asyncio.to_thread(
                        self._finish_task_workspace,
                        worktree=worktree,
                        mission_dir=mission_dir,
                        task_id=step.task_id,
                    )
                )

    def _create_worktree(self, **kwargs: Any) -> Path:
        """``WorktreeManager.create``, one at a time. Worker thread only."""
        with self._worktree_lock:
            return self._worktrees.create(**kwargs)

    def _remove_worktree_only(self, worktree: Path) -> None:
        """Remove a workspace WITHOUT archiving it — its archive must keep the
        earlier, delivered result. Worker thread only."""
        try:
            with self._worktree_lock:
                self._worktrees.remove(worktree, force=True)
        except Exception:  # noqa: BLE001
            _o.logger.warning("worktree cleanup failed for %s", worktree, exc_info=True)

    def _finish_task_workspace(
        self, *, worktree: Path, mission_dir: Path, task_id: str
    ) -> None:
        """Archive a task's artifacts, then remove its worktree. Worker thread only."""
        # Persist worker artifacts BEFORE the worktree teardown.
        # Without this step the worktree (and everything the agent
        # wrote into it) is gone the moment the task finishes,
        # leaving the "outputs folder" the user expects in the
        # sub-agents-outputs sidebar permanently empty even on a
        # successful mission.
        try:
            saved = self._archive_task_artifacts(
                worktree=worktree,
                mission_dir=mission_dir,
                task_id=task_id,
            )
        except Exception:  # noqa: BLE001
            _o.logger.warning("artifact archive failed for %s", worktree, exc_info=True)
            saved = None
        # Behind a link is another folder, and the cleanup removes the link only.
        if saved is None and worktree.is_dir() and not _o.is_replaced_by_link(worktree):
            _o.logger.warning("Kept %s: nothing else has the work of this task", worktree)
            return
        # Otherwise the worktree cleanup MUST run for every return path so we
        # don't leak per-task git worktrees on disk (Phase-6 hard rule #4).
        try:
            with self._worktree_lock:
                self._worktrees.remove(worktree, force=True)
        except Exception:  # noqa: BLE001
            _o.logger.warning("worktree cleanup failed for %s", worktree, exc_info=True)
