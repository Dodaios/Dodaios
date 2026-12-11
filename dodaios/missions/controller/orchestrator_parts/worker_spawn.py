"""Spawning one worker, collecting its stream and scanning what it wrote."""
from __future__ import annotations

from typing import TYPE_CHECKING

from dodaios.missions.controller import orchestrator as _o

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

    from dodaios.missions.capacity import PaidCallGate
    from dodaios.missions.controller.decomposer import Step
    from dodaios.missions.controller.orchestrator import Controller
    from dodaios.missions.controller.orchestrator_parts._host_state import (
        ControllerHostState as _HostBase,
    )
    from dodaios.missions.workers.base import WorkerProtocol
else:
    _HostBase = object


class _WorkerSpawnMixin(_HostBase):
    """Spawning one worker, collecting its stream and scanning what it wrote."""

    @staticmethod
    async def _required_capability_error(
        requirements: tuple[str, ...], binding: Any,
        mission_id: str, worker_id: str,
    ) -> str | None:
        from dodaios.orchestrator.agent_capabilities import missing_capabilities

        missing = missing_capabilities(
            requirements, tuple(getattr(binding, "tool_names", ())),
        )
        if not missing:
            return None
        try:
            await binding.aclose()
        except Exception:  # broad-except: failed preflight still reports honestly
            _o.logger.exception(
                "Mission %s worker %s: required-capability grant cleanup failed",
                mission_id, worker_id,
            )
        return "Required worker capabilities are unavailable: " + ", ".join(missing)


    @staticmethod
    def _bind_worker_tools(worker: Any, timeout_s: float, mission_id: str, worker_id: str) -> Any:
        from dodaios.missions.workers.worker_tool_broker import EmptyWorkerToolBrokerBinding

        binding: Any = EmptyWorkerToolBrokerBinding()
        inventory = getattr(worker, "capability_inventory", None)
        bind_broker = getattr(inventory, "bind_broker", None)
        if callable(bind_broker):
            try:
                issued = bind_broker(
                    ttl_s=timeout_s + 60.0, mission_id=mission_id, worker_id=worker_id,
                )
                if issued is not None:
                    binding = issued
            except Exception:  # broad-except: unavailable tools degrade honestly
                _o.logger.exception(
                    "Mission %s worker %s: supervisor tool grant unavailable",
                    mission_id, worker_id,
                )
        return binding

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
        """Spawns the worker, drains the stream, and aggregates cost/tokens/session.

        ``mission_dir`` is the mission root (parent of the per-task ``log_dir``).
        ``env_builder(mission_dir)`` derives ``CODEX_HOME`` from it; passing the
        deep ``log_dir`` would place ``.codex`` inside a logs subfolder which is
        wrong (FIX-4: env_builder mission_dir consistency).
        """
        worker_id = f"{mission_id[:13]}::{step.task_id[:13]}::iter{iteration}"
        job = self._job_factory()
        cost = 0.0
        tokens = 0
        session_id: str | None = resume_session_id
        spawned_emitted = False
        worker_error: str | None = None
        worker_timed_out = False
        last_progress_at: float | None = None
        worker_timeout_s = (
            _o._ITER0_WORKER_TIMEOUT_S
            if iteration == 0
            else _o._CORRECTION_WORKER_TIMEOUT_S
        )
        broker_binding = self._bind_worker_tools(worker, worker_timeout_s, mission_id, worker_id)

        missing_error = await self._required_capability_error(
            step.capability_requirements, broker_binding, mission_id, worker_id,
        )
        if missing_error:
            return _o.Controller._SpawnResult(
                worker_id=worker_id,
                cost_usd=0.0,
                tokens_used=0,
                session_id=session_id,
                worker_error=missing_error,
            )

        async with job:
            hb_stop = _o.asyncio.Event()

            async def _heartbeat() -> None:
                """Write a liveness heartbeat every _HEARTBEAT_INTERVAL_S seconds.

                Runs concurrently with the worker drain. Any exception is
                swallowed so a transient DB hiccup never kills the worker path.
                """
                while not hb_stop.is_set():
                    try:
                        await self._manager.store.touch_heartbeat(mission_id, _o.now_ms())
                    except Exception as hb_exc:  # broad-except: heartbeat must never kill the
                        _o.logger.debug("Heartbeat write failed (non-fatal): %s", hb_exc)
                    try:
                        await _o.asyncio.wait_for(
                            hb_stop.wait(), timeout=_o._HEARTBEAT_INTERVAL_S
                        )
                    except TimeoutError:
                        pass

            hb_task = _o.asyncio.create_task(_heartbeat())
            try:
                kwargs: dict[str, Any] = {
                    "model": step.model,
                    "allowed_tools": step.allowed_tools,
                    "mission_id": mission_id,
                    "_broker_binding": broker_binding,
                    # Degressive per-iteration budget (2026-06-10 mandate):
                    # the main build gets the large slice, corrections the
                    # short one — they refine an existing workspace. Workers
                    # preserve + grade partial work on timeout, so an overrun
                    # costs the cap, never the deliverable.
                    "timeout_s": worker_timeout_s,
                }
                if resume_session_id:
                    kwargs["resume_session_id"] = resume_session_id

                async for ev in worker.spawn(
                    worker_prompt,
                    worktree=worktree,
                    env=self._env_builder(mission_dir),
                    job=job,
                    worker_id=worker_id,
                    log_dir=log_dir,
                    **kwargs,
                ):
                    # Publish WorkerSpawned on the first event
                    if not spawned_emitted:
                        pid = getattr(worker, "last_pid", 0) or 0
                        sid = getattr(ev, "session_id", None) or session_id
                        await self._publish_worker_spawned(
                            mission_id=mission_id,
                            worker_id=worker_id,
                            pid=int(pid) if pid else 0,
                            cli=worker.cli,
                            model=step.model,
                            worktree=str(worktree),
                            session_id=sid,
                            step=step,
                        )
                        spawned_emitted = True

                    # Capture session ID from the init event
                    ev_session_id = getattr(ev, "session_id", None)
                    if ev_session_id and not session_id:
                        session_id = ev_session_id

                    # Cost+Tokens aus result-Event aggregieren.
                    ev_cost = getattr(ev, "cost_usd", None)
                    if ev_cost is not None:
                        cost = float(ev_cost)
                    # Claude stream-json result events carry num_turns (not the
                    # older total_tokens used by some Codex flows). Read whichever
                    # is present so the field doesn't silently stay at 0 and
                    # mislead the budget tracker / Sub-Agents UI.
                    ev_tokens = (
                        getattr(ev, "tokens_used", None)
                        or getattr(ev, "total_tokens", None)
                        or getattr(ev, "num_turns", None)
                    )
                    if ev_tokens is not None:
                        tokens = int(ev_tokens)
                    # Fail-fast signal: claude emits a terminal result with
                    # is_error=True for billing errors ("Credit balance is too
                    # low"), authentication failures ("Not logged in"), and
                    # error_max_turns. Without this hook the loop above keeps
                    # retrying for MAX_CRITIC_LOOPS (3) iterations, each one
                    # roundtripping the Critic and burning credits + minutes,
                    # before failing with the misleading reason
                    # "critic_loop_exhausted". Capture the real cause once so
                    # the caller can short-circuit.
                    if getattr(ev, "is_error", False):
                        upstream = (
                            getattr(ev, "result", None)
                            or getattr(ev, "subtype", None)
                            or "worker reported is_error=True"
                        )
                        worker_error = str(upstream)[:300]
                    # Structured timeout signal — read independently of is_error
                    # so the orchestrator recognises a timeout without matching
                    # the result-text wording (codex/gemini used to omit
                    # "timeout" → real work discarded).
                    if getattr(ev, "timed_out", False):
                        worker_timed_out = True

                    # Live progress: translate streamed worker activity into a
                    # WorkerProgress event so the UI ReasoningPanel shows what a
                    # long-but-healthy mission is doing (instead of an opaque
                    # spinner the user restarts mid-run). Throttled so a fast
                    # stream can't flood the bus/store; the first note always
                    # goes out. Read-only, off the voice critical path (AP-9);
                    # a failure here must never disturb the worker drain.
                    note = _o._worker_progress_note(ev)
                    if note:
                        now_mono = _o.time.monotonic()
                        if (
                            last_progress_at is None
                            or now_mono - last_progress_at
                            >= _o._WORKER_PROGRESS_MIN_INTERVAL_S
                        ):
                            last_progress_at = now_mono
                            try:
                                await self._publish_worker_progress(
                                    mission_id=mission_id,
                                    worker_id=worker_id,
                                    note=note,
                                    tokens_so_far=tokens,
                                    cost_so_far=cost,
                                )
                            except Exception:  # broad-except: progress is best-effort
                                _o.logger.debug(
                                    "WorkerProgress publish failed (non-fatal)",
                                    exc_info=True,
                                )
            finally:
                hb_stop.set()
                await hb_task
                await broker_binding.aclose()

        broker_summary = broker_binding.execution_summary

        return _o.Controller._SpawnResult(
            worker_id=worker_id,
            cost_usd=cost,
            tokens_used=tokens,
            session_id=session_id,
            worker_error=worker_error,
            worker_timed_out=worker_timed_out,
            # Only INTEGRITY failures (outcome_unknown / still-active calls)
            # abort the iteration — an observed refusal keeps the work
            # reviewable and reaches the critic as context instead.
            supervisor_tool_failed=broker_summary.integrity_compromised,
            supervisor_tool_error=broker_summary.failure_summary,
            supervisor_tool_refusals=broker_summary.refusal_summary,
        )

    def _make_worker(self, mission_id: str, step: Step) -> tuple[Any, PaidCallGate | None]:
        """The worker for one iteration, and its paid-call gate if it bills.

        Subscriptions first — the factory moves between connected
        subscriptions itself. Only when none can run does the capacity rule
        (:func:`decide_route`) allow a paid worker: on an active approval of
        this run, or on the paid-fallback setting within the caps. Anything
        else raises :class:`WorkerCapacityUnavailable` and the mission parks.
        """
        try:
            worker = self._worker_factory(step)
            self._check_resume_billing(mission_id, worker)
            return worker, None
        except _o.WorkerCapacityUnavailable as exc:  # decided below: paid by consent, or re-raised
            unavailable = exc
        self._wait_family.setdefault(mission_id, unavailable.provider)
        pinned_family = self._resume_family.get(mission_id) or unavailable.provider
        decision, offer = self._paid_route(
            mission_id, reason=unavailable.reason, pinned_family=pinned_family
        )
        if decision.route != "paid" or offer is None or self._paid_option is None:
            reason = decision.reason or unavailable.reason
            if reason == unavailable.reason:
                raise unavailable
            raise _o.WorkerCapacityUnavailable(
                reason, offer.provider if offer is not None else unavailable.provider
            )
        _o.logger.warning(
            "Mission %s: no subscription has capacity (%s) — continuing on %s/%s "
            "(%s paid use, capped)",
            mission_id, unavailable.reason, offer.provider, offer.model,
            "automatic" if decision.automatic else "approved",
        )
        gate = self._make_gate(mission_id, offer)
        return self._paid_option.worker(offer, gate=gate, task_text=step.prompt), gate
