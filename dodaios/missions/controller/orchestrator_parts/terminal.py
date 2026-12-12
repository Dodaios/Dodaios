"""State transitions and the end of a mission: park, approve, fail."""
from __future__ import annotations

from typing import TYPE_CHECKING

from dodaios.missions.controller import orchestrator as _o

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

    from dodaios.missions.controller.decomposer import MissionPlan
    from dodaios.missions.controller.orchestrator_parts._host_state import (
        ControllerHostState as _HostBase,
    )
    from dodaios.missions.state_machine import MissionState
else:
    _HostBase = object


class _TerminalMixin(_HostBase):
    """State transitions and the end of a mission: park, approve, fail."""

    async def _safe_transition(
        self, mission_id: str, to_state: MissionState, reason: str
    ) -> bool:
        """Transition under the mission lock and report whether it committed."""
        lock = self._state_locks.setdefault(mission_id, _o.asyncio.Lock())
        async with lock:
            try:
                await self._manager.transition_state(
                    mission_id, to_state, reason=reason, source_actor="kontrollierer"
                )
                return True
            except _o.IllegalStateTransition:
                # already at the target state or further — not a crash
                _o.logger.debug(
                    "Mission %s: skip transition -> %s (already past)",
                    mission_id,
                    to_state.value,
                )
                return False

    async def _park_mission(
        self,
        mission_id: str,
        plan: MissionPlan,
        *,
        prompt: str,
        step_outcomes: dict[str, str],
        partial_artifacts: list[str],
    ) -> MissionState:
        """Checkpoint the mission and park it in WAITING_CAPACITY.

        The checkpoint records every step with its outcome and where its
        archived artifacts live (the per-task archive already ran in each
        task's ``finally``). The ``MissionWaitingCapacity`` event carries only
        counts and paths, so the voice layer renders it as a static phrase.
        """
        # Answers of approved read-only steps feed the final summary; they go
        # into the checkpoint so a resumed run can still report them.
        task_answers = self._task_answers.pop(mission_id, [])
        pending_review = self._pending_review.pop(mission_id, set())
        review_failures = self._review_failures.pop(mission_id, {})
        self._mission_failure_context.pop(mission_id, None)
        attempt = self._resume_attempt.get(mission_id, 0)
        done_before = self._resume_done_before.get(mission_id, 0)
        pending_before = self._resume_pending_before.get(mission_id, 0)
        idle_before = self._resume_idle_parks.get(mission_id, 0)
        wait = self._capacity_wait.pop(mission_id, {})
        reason = wait.get("reason") or "provider_quota"
        provider = wait.get("provider")
        error_detail = wait.get("error_detail")
        mission_dir = self._isolation_root / f"mission_{mission_id[:13]}"

        steps: list[dict[str, Any]] = []
        files_saved = 0
        for step in plan.steps:
            outcome = step_outcomes.get(step.task_id, "not_started")
            files_dir = mission_dir / "tasks" / step.task_id[:13] / "artifacts" / "files"
            try:
                n_files = sum(1 for p in files_dir.rglob("*") if p.is_file())
            except OSError:
                # Missing or unreadable: nothing countable was saved for it.
                n_files = 0
            files_saved += n_files
            steps.append({
                "task_id": step.task_id,
                "slug": step.slug,
                "prompt": step.prompt,
                "outcome": outcome,
                "done": outcome == _o.TaskOutcome.APPROVED,
                # Worker delivered, critic still owed: a resume only reviews.
                "pending_review": step.task_id in pending_review,
                "review_failures": review_failures.get(step.task_id, 0),
                "files_saved": n_files,
                "artifacts_dir": str(files_dir.parent),
            })
        steps_done = sum(1 for st in steps if st["done"])
        # Backoff: a resume that parked again without finishing a step or
        # delivering a new result for review waits longer before the next try
        # (5 min doubling to 60 min, jittered) instead of churning.
        # A paid run that hit its consent or cap limit is a new condition,
        # not churn: it never adds backoff.
        progressed = (
            steps_done > done_before
            or len(pending_review) > pending_before
            or str(reason).startswith("paid_")
        )
        idle_parks = idle_before + 1 if attempt > 0 and not progressed else 0
        backoff_s = _o.resume_backoff_s(idle_parks)
        ledger = self._ledgers.get(mission_id)

        checkpoint_path = ""
        try:
            checkpoint_path = str(await _o.asyncio.to_thread(
                _o.write_checkpoint,
                mission_dir,
                {
                    "mission_id": mission_id,
                    "prompt": prompt,
                    "reason": reason,
                    # The family the mission waits for. A paid run that parks
                    # again keeps waiting for its original subscription — never
                    # for the paid key, which needs a fresh approval.
                    "provider": (
                        self._resume_family.get(mission_id)
                        or self._wait_family.get(mission_id)
                        or provider
                    ),
                    "error_detail": error_detail,
                    "created_ms": _o.now_ms(),
                    "resume_attempts": attempt,
                    "idle_parks": idle_parks,
                    "next_resume_ms": _o.now_ms() + int(backoff_s * 1000) if backoff_s else 0,
                    "paid_spent_usd": round(ledger.spent_usd, 6) if ledger else None,
                    "plan": plan.model_dump(mode="json"),
                    "steps": steps,
                    "task_answers": task_answers,
                    "partial_artifacts": partial_artifacts,
                },
            ))
        except OSError:
            # The per-task archives still hold the work; only the index is
            # missing, and the event says so (empty checkpoint_path).
            _o.logger.exception("Mission %s: checkpoint write failed", mission_id)

        if not await self._safe_transition(
            mission_id, _o.MissionState.WAITING_CAPACITY, f"capacity:{reason}"
        ):
            # Cancelled (or otherwise finished) while the tasks wound down.
            current = await self._manager.mission(mission_id)
            return current.state if current is not None else _o.MissionState.FAILED
        await self._manager.store.append_and_publish(
            _o.EventEnvelope(
                mission_id=mission_id,
                source_actor="kontrollierer",
                ts_ms=_o.now_ms(),
                payload=_o.MissionWaitingCapacity(
                    reason=reason,  # type: ignore[arg-type]
                    provider=provider,
                    steps_done=steps_done,
                    steps_total=len(plan.steps),
                    files_saved=files_saved,
                    checkpoint_path=checkpoint_path,
                    error_detail=error_detail,
                    resume_attempt=attempt,
                    repeat=attempt > 0 and steps_done <= done_before,
                ),
            )
        )
        _o.logger.warning(
            "Mission %s parked in WAITING_CAPACITY (%s, provider=%s): %d/%d "
            "steps done, %d file(s) saved, checkpoint=%s",
            mission_id, reason, provider, steps_done, len(plan.steps),
            files_saved, checkpoint_path or "<none>",
        )
        return _o.MissionState.WAITING_CAPACITY

    async def _approve_mission(
        self, mission_id: str, plan: MissionPlan, *, prompt: str = ""
    ) -> None:
        # Hygiene: a retried-then-approved mission must not leak a stale
        # worker-failure context into a later run (mirror of _fail_mission).
        self._mission_failure_context.pop(mission_id, None)
        self._drop_review_state(mission_id)
        transitioned = await self._safe_transition(
            mission_id,
            _o.MissionState.APPROVED,
            "all_tasks_approved",
        )
        if not transitioned:
            return
        self._drop_checkpoint(mission_id)
        # Point `result_uri` at the real mission directory so the Outputs
        # view and any voice-readback consumer can resolve it to actual
        # files (diff.patch + untracked file copies persisted by
        # `_archive_task_artifacts`). Falls back to the virtual
        # `mission://<id>` form if the dir is missing — defensive: under
        # normal flow it always exists since `run_mission` mkdir's it.
        mission_dir = self._isolation_root / f"mission_{mission_id[:13]}"
        if mission_dir.exists():
            result_uri = mission_dir.resolve().as_uri()
        else:
            result_uri = f"mission://{mission_id}"
        # For read-only/informational missions the worker's actual answer is
        # the payload the user asked for — speak it back instead of the generic
        # completion phrase. For CODE tasks (those that produced files) the
        # answer_summary is empty, so we fall through to a deliverable-aware
        # summary that NAMES the archived file(s) — without this the user
        # hears the canned "Mission abgeschlossen" for a working code task
        # and assumes nothing was produced (live regression 2026-05-26: two
        # real HTML deliverables existed on disk that day and the user heard
        # about neither). Only when even that yields nothing (Edit-only on
        # tracked files, no archived basenames) do we fall back to the
        # generic phrase.
        answers = self._task_answers.pop(mission_id, [])
        answer_summary = _o.summarize_answers(answers)
        # "Always a document": a code/file task already wrote its artifact, but a
        # pure research/Q&A task delivers its answer as TEXT and would leave the
        # Outputs view empty (live forensic 2026-06-19: the same question yielded
        # a report once and an empty card the next time, depending on whether the
        # worker happened to write a file). When no genuine file deliverable
        # exists, materialise the worker's answer as a Markdown report in the
        # canonical deliverable subtree so EVERY successful mission shows a
        # document — and so the mirror + summary below pick it up like any other
        # deliverable. Best-effort: a write hiccup must never fail an APPROVED
        # mission, so it is wrapped (the function itself also never raises).
        try:
            _o.materialize_answer_document(
                mission_dir,
                answers=answers,
                prompt=prompt,
                expected_output=plan.expected_output,
            )
        except Exception:  # broad-except: report materialisation is never fatal
            # Defense-in-depth: the function already swallows its own OSError and
            # returns None, so this outer catch is unreachable today — it guards
            # against a future change to the function's error handling ever
            # flipping an APPROVED mission to FAILED.
            _o.logger.warning(
                "materialize_answer_document failed for %s", mission_id,
                exc_info=True,
            )
        # Mirror the archived deliverables into a user-visible folder
        # (~/Downloads/Jarvis-Outputs on Windows) so a non-coder can actually
        # find the file the worker created — instead of it living six levels
        # deep under sub-agents-outputs/. Best-effort: a delivery failure must
        # never flip an APPROVED mission to FAILED, so it is wrapped and the
        # summary falls back to the in-archive basename naming.
        delivered: list[Path] = []
        try:
            delivered = _o.deliver_to_user_folder(
                mission_dir, mission_short_id=mission_id[:13]
            )
        except Exception:  # broad-except: delivery is never mission-fatal
            _o.logger.warning(
                "deliver_to_user_folder failed for %s", mission_id, exc_info=True
            )
        # Build BOTH language variants so MissionApproved carries a genuinely
        # English summary_en — the announcer selects the field by the mission's
        # DISPATCH language, so a German-only summary_en made an English-dispatched
        # mission read its completion confirmation back in German (forensic
        # 2026-06-24: the deliverable summary was the deterministic German leak;
        # answer_summary already mirrors the request language via the worker).
        # Prefer, in order: a read-only task's spoken answer (already in the
        # request language), the delivered-file summary (names file + folder),
        # the in-archive basename summary, then the generic phrase.
        summary_de = (
            answer_summary
            or _o.build_delivered_summary(delivered, language="de")
            or _o.build_deliverable_summary(mission_dir, language="de")
            or "Mission abgeschlossen."
        )
        summary_en = (
            answer_summary
            or _o.build_delivered_summary(delivered, language="en")
            or _o.build_deliverable_summary(mission_dir, language="en")
            or "Mission completed."
        )
        # es/pt (every dispatch language besides de/en) get their own spoken
        # summary, so the readback never falls back to the English one.
        summary_local = ""
        mission_language = await self._mission_language(mission_id)
        if mission_language not in ("de", "en"):
            summary_local = (
                answer_summary
                or _o.build_delivered_summary(delivered, language=mission_language)
                or _o.build_deliverable_summary(mission_dir, language=mission_language)
                or _o.MISSION_COMPLETED_PHRASES.get(mission_language, "")
            )
        env = _o.EventEnvelope(
            mission_id=mission_id,
            source_actor="kontrollierer",
            ts_ms=_o.now_ms(),
            payload=_o.MissionApproved(
                result_uri=result_uri,
                tokens_used=0,
                cost_usd=self._budget.mission_cost(mission_id),
                wall_ms=0,
                summary_de=summary_de,
                summary_en=summary_en,
                summary_local=summary_local,
            ),
        )
        await self._manager.store.append_and_publish(env)

    async def _mission_language(self, mission_id: str) -> str:
        """The mission's dispatch language, English when it cannot be read."""
        try:
            view = await self._manager.store.get_mission_view(mission_id)
        except Exception:  # broad-except: the readback language is never mission-fatal
            _o.logger.warning(
                "could not read the dispatch language of %s", mission_id, exc_info=True
            )
            return "en"
        return str(view[2]) if view else "en"

    async def _fail_mission(
        self,
        mission_id: str,
        reason: str,
        *,
        partial_artifacts: list[str] | None = None,
    ) -> None:
        self._task_answers.pop(mission_id, None)  # hygiene: drop captured answers
        self._drop_review_state(mission_id)
        # Consume the classified worker-failure context (if any) so the
        # terminal MissionFailed event names the real cause instead of the
        # bare mission-level reason (2026-07-06 incident: error_class was
        # always None and the UI/voice could not name a dead credential).
        #
        # Attach the recorded worker-failure context ONLY when the terminal
        # reason is actually worker-caused. Any other reason (critic_*,
        # budget_exceeded, worktree_setup_failed, ...) has its own honest
        # cause — inheriting a leftover worker-error context would
        # misattribute the failure (review finding, 2026-07-07). The pop is
        # unconditional either way: terminal means the context is dead.
        failure_ctx = self._mission_failure_context.pop(mission_id, {})
        if reason not in ("task_error", "attempts_timed_out"):
            failure_ctx = {}
        # Only transition when not already terminal
        view = await self._manager.mission(mission_id)
        if view is None or view.state in (
            _o.MissionState.APPROVED,
            _o.MissionState.FAILED,
            _o.MissionState.CANCELLED,
            _o.MissionState.TIMED_OUT,
        ):
            return
        if not await self._safe_transition(mission_id, _o.MissionState.FAILED, reason):
            return
        self._drop_checkpoint(mission_id)
        env = _o.EventEnvelope(
            mission_id=mission_id,
            source_actor="kontrollierer",
            ts_ms=_o.now_ms(),
            payload=_o.MissionFailed(
                reason=reason,
                error_class=failure_ctx.get("error_class"),
                error_detail=failure_ctx.get("error_detail"),
                failed_provider=failure_ctx.get("failed_provider"),
                last_state=view.state.value,
                partial_artifacts=partial_artifacts or [],
            ),
        )
        await self._manager.store.append_and_publish(env)
        from dodaios.orchestrator import mission_jobs

        mission_jobs.interrupt_unfinished_tasks(mission_id, reason)
