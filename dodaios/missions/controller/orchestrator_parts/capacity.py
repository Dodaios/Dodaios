"""Provider-capacity checks and the paid-use decision."""
from __future__ import annotations

from typing import TYPE_CHECKING

from dodaios.missions.controller import orchestrator as _o

if TYPE_CHECKING:
    from dodaios.missions.capacity import (
        CapacityDecision,
        CapacityWaitReason,
        PaidOffer,
        RouteDecision,
    )
    from dodaios.missions.controller.decomposer import Step
    from dodaios.missions.controller.orchestrator_parts._host_state import (
        ControllerHostState as _HostBase,
    )
    from dodaios.missions.state_machine import MissionState
else:
    _HostBase = object


class _CapacityMixin(_HostBase):
    """Provider-capacity checks and the paid-use decision."""

    async def _capacity_is_back(self, mission_id: str) -> bool:
        """Whether a parked mission can make progress now, offline.

        - Its backoff (repeat parks without progress) must have expired.
        - A step that still needs its worker: the worker factory answers on a
          subscription (any — moving between subscriptions is free) or on the
          metered provider the mission was configured for.
        - A step whose review is pending: a critic has capacity.
        - Otherwise: consented automatic paid use (setting ON, caps left).

        Never calls a provider: the factory and critic probes read login
        files, quota/auth flags and key viability only.
        """
        mission_dir = self._isolation_root / f"mission_{mission_id[:13]}"
        checkpoint = await _o.asyncio.to_thread(_o.read_checkpoint, mission_dir)
        plan = _o._plan_from_checkpoint(checkpoint)
        if checkpoint is None or plan is None:
            return True  # resume_mission fails it honestly (checkpoint_missing)
        next_ms = checkpoint.get("next_resume_ms")
        if isinstance(next_ms, (int, float)) and not isinstance(next_ms, bool):
            if _o.now_ms() < next_ms:
                return False
        done = _o._done_task_ids(checkpoint)
        open_steps = [step for step in plan.steps if step.task_id not in done]
        if not open_steps:
            return True
        pending = {
            str(entry.get("task_id"))
            for entry in checkpoint.get("steps") or []
            if isinstance(entry, dict) and entry.get("pending_review") is True
        }
        work_steps = [step for step in open_steps if step.task_id not in pending]
        review_steps = [step for step in open_steps if step.task_id in pending]
        pinned = checkpoint.get("provider")
        pinned_family = pinned if isinstance(pinned, str) and pinned else None
        if work_steps and await self._worker_capacity_back(
            mission_id, work_steps[0], pinned_family
        ):
            return True
        if review_steps and await _o.asyncio.to_thread(self._critic_capacity_back):
            return True
        raw_reason = checkpoint.get("reason")
        reason: CapacityWaitReason = (
            raw_reason  # type: ignore[assignment]
            if raw_reason in _o.CAPACITY_WAIT_REASON_VALUES
            else "provider_quota"
        )
        spent = await self._mission_paid_spent(mission_id)
        decision = await _o.asyncio.to_thread(
            self._automatic_paid_decision, reason, pinned_family, spent
        )
        return decision.route == "paid"

    async def _worker_capacity_back(
        self, mission_id: str, step: Step, pinned_family: str | None
    ) -> bool:
        try:
            worker = await _o.asyncio.to_thread(self._worker_factory, step)
        except _o.WorkerCapacityUnavailable:  # still no capacity: stay parked, ask again next tick
            return False
        except Exception:  # broad-except: a broken probe means "not yet", logged
            _o.logger.warning(
                "Mission %s: capacity probe failed — staying parked", mission_id,
                exc_info=True,
            )
            return False
        family = _o.worker_family(worker)
        if _o.is_subscription_family(family) or family == pinned_family:
            return True
        if not await _o.asyncio.to_thread(self._policy.pinned):
            return True  # a key-only install's keys are its primary (AP-22)
        _o.logger.info(
            "Mission %s stays parked: the configured worker is now the metered "
            "%s, which needs the user's consent", mission_id, family,
        )
        return False

    def _critic_capacity_back(self) -> bool:
        probe = getattr(self._runner, "capacity_available", None)
        if not callable(probe):
            return True
        try:
            return bool(probe())
        except Exception:  # broad-except: a broken probe means "not yet", logged
            _o.logger.warning("critic capacity probe failed — staying parked", exc_info=True)
            return False

    def _automatic_paid_decision(
        self, reason: CapacityWaitReason, pinned_family: str | None, spent_usd: float
    ) -> RouteDecision:
        """Would the paid-fallback SETTING let a parked mission go on now?
        (A manual approval resumes through ``decide_capacity`` instead.)"""
        enabled = self._policy.paid_fallback_enabled()
        offer = None
        if enabled and self._paid_option is not None and self._policy.pinned():
            offer = self._paid_option.offer(
                pinned_family=pinned_family, open_steps=1, reason=reason
            )
        return _o.decide_route(
            subscription_ok=False,
            unavailable_reason=reason,
            manual_approval=False,
            paid_fallback_enabled=enabled,
            paid_option_available=offer is not None,
            mission_remaining_usd=max(_o.PAID_MISSION_CAP_USD - spent_usd, 0.0),
            daily_remaining_usd=self._policy.daily.remaining() if enabled else 0.0,
        )

    async def paid_offer(self, mission_id: str) -> PaidOffer | None:
        """The paid alternative for a parked mission, or None.

        Computed fresh on every call and never stored: an offer is only what
        the user is looking at right now. No provider is called.
        """
        if self._paid_option is None:
            return None
        view = await self._manager.mission(mission_id)
        if view is None or view.state != _o.MissionState.WAITING_CAPACITY:
            return None
        mission_dir = self._isolation_root / f"mission_{mission_id[:13]}"
        checkpoint = await _o.asyncio.to_thread(_o.read_checkpoint, mission_dir)
        plan = _o._plan_from_checkpoint(checkpoint)
        if checkpoint is None or plan is None:
            return None
        open_steps = len(plan.steps) - len(_o._done_task_ids(checkpoint))
        pinned = checkpoint.get("provider")
        reason = checkpoint.get("reason")
        return await _o.asyncio.to_thread(
            self._paid_option.offer,
            pinned_family=pinned if isinstance(pinned, str) else None,
            open_steps=max(open_steps, 1),
            reason=reason if isinstance(reason, str) else "provider_quota",
        )

    async def paid_spent_usd(self, mission_id: str) -> float:
        """What this mission has paid for API use so far, across all runs."""
        ledger = self._ledgers.get(mission_id)
        if ledger is not None:
            return round(ledger.spent_usd, 6)
        return round(await self._mission_paid_spent(mission_id), 6)

    async def _mission_paid_spent(self, mission_id: str) -> float:
        """Sum of the mission's recorded ``MissionPaidUsage`` events. Fails
        closed: an unreadable history counts as a spent automatic cap."""
        try:
            events = await self._manager.store.events_for_mission(mission_id)
        except Exception:  # broad-except: logged; the cap must not open on a read error
            _o.logger.warning(
                "Mission %s: paid-usage history unreadable — treating the "
                "automatic cap as spent", mission_id, exc_info=True,
            )
            return _o.PAID_MISSION_CAP_USD
        return sum(
            float(e.payload.cost_usd)
            for e in events
            if isinstance(e.payload, _o.MissionPaidUsage)
        )

    async def decide_capacity(
        self,
        mission_id: str,
        decision: CapacityDecision,
        *,
        provider: str | None = None,
        model: str | None = None,
    ) -> MissionState:
        """Apply the user's answer to a parked mission's paid-API offer.

        - ``wait``: logged; the mission stays parked and keeps waiting for its
          own subscription.
        - ``cancel``: logged; the mission is cancelled, its work stays saved.
        - ``approve_paid``: only for the offer the user saw — ``provider`` and
          ``model`` must match the current offer, or nothing happens. The
          approval covers this one run of this one mission; it is never
          stored, and reaching the cost cap parks the mission again.

        Raises :class:`CapacityDecisionRejected` when the decision cannot apply.
        """
        view = await self._manager.mission(mission_id)
        if view is None:
            raise KeyError(f"Mission not found: {mission_id}")
        if view.state != _o.MissionState.WAITING_CAPACITY:
            raise _o.CapacityDecisionRejected(
                f"mission is {view.state.value}, not waiting for capacity"
            )
        offer = await self.paid_offer(mission_id)
        if decision == "approve_paid":
            if offer is None:
                raise _o.CapacityDecisionRejected("no paid option is available for this mission")
            if (provider, model) != (offer.provider, offer.model):
                raise _o.CapacityDecisionRejected(
                    "the paid option changed since it was shown; review it again"
                )
        mission_dir = self._isolation_root / f"mission_{mission_id[:13]}"
        checkpoint = await _o.asyncio.to_thread(_o.read_checkpoint, mission_dir) or {}
        reason = checkpoint.get("reason")
        await self._manager.store.append_and_publish(
            _o.EventEnvelope(
                mission_id=mission_id,
                source_actor="ui",
                ts_ms=_o.now_ms(),
                payload=_o.MissionCapacityDecision(
                    decision=decision,
                    provider=offer.provider if offer else None,
                    model=offer.model if offer else None,
                    estimated_cost_usd=offer.estimated_cost_usd if offer else None,
                    cost_cap_usd=offer.cost_cap_usd if offer else None,
                    reason=reason if isinstance(reason, str) else "",
                ),
            )
        )
        _o.logger.info(
            "Mission %s capacity decision: %s (offer=%s)", mission_id, decision,
            f"{offer.provider}/{offer.model} est=${offer.estimated_cost_usd:.2f} "
            f"cap=${offer.cost_cap_usd:.2f}" if offer else "none",
        )
        if decision == "wait":
            return _o.MissionState.WAITING_CAPACITY
        if decision == "cancel":
            if not await self._safe_transition(
                mission_id, _o.MissionState.CANCELLED, "ui_cancel"
            ):
                current = await self._manager.mission(mission_id)
                return current.state if current is not None else _o.MissionState.FAILED
            await self._manager.store.append_and_publish(
                _o.EventEnvelope(
                    mission_id=mission_id,
                    source_actor="ui",
                    ts_ms=_o.now_ms(),
                    payload=_o.MissionCancelled(cascade=False, reason="ui_cancel"),
                )
            )
            self._drop_checkpoint(mission_id)
            return _o.MissionState.CANCELLED

        assert offer is not None  # approve_paid was validated above
        claim = await self._claim_resume(mission_id)
        if isinstance(claim, _o.MissionState):
            return claim
        run = _o.asyncio.create_task(
            self._run_claimed_resume(mission_id, claim, paid=offer),
            name=f"mission-paid-resume-{mission_id[:13]}",
        )
        self._background_runs.add(run)
        run.add_done_callback(self._background_runs.discard)
        return _o.MissionState.RUNNING
