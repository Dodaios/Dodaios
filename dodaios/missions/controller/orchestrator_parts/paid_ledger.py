"""The per-mission paid-use ledger, its gates and the usage record."""
from __future__ import annotations

from typing import TYPE_CHECKING

from dodaios.missions.controller import orchestrator as _o

if TYPE_CHECKING:
    from dodaios.missions.capacity import (
        CapacityWaitReason,
        MissionPaidLedger,
        PaidCallGate,
        PaidOffer,
        RouteDecision,
    )
    from dodaios.missions.controller.orchestrator_parts._host_state import (
        ControllerHostState as _HostBase,
    )
else:
    _HostBase = object


class _PaidLedgerMixin(_HostBase):
    """The per-mission paid-use ledger, its gates and the usage record."""

    def _ledger(self, mission_id: str) -> MissionPaidLedger:
        ledger = self._ledgers.get(mission_id)
        if ledger is None:
            # Outside a run (never on the normal path): start empty but
            # remember it, so parallel callers still share one ledger.
            ledger = self._ledgers.setdefault(mission_id, _o.MissionPaidLedger())
        return ledger

    def _authorize_paid(self, mission_id: str) -> RouteDecision:
        """The consent check in front of every paid call (fresh each time)."""
        approval = self._paid_approval.get(mission_id)
        ledger = self._ledger(mission_id)
        enabled = approval is None and self._policy.paid_fallback_enabled()
        return _o.decide_route(
            subscription_ok=False,
            unavailable_reason="paid_consent_revoked",
            manual_approval=approval is not None,
            paid_fallback_enabled=enabled,
            paid_option_available=True,
            mission_remaining_usd=ledger.remaining(automatic=approval is None),
            daily_remaining_usd=self._policy.daily.remaining() if enabled else 0.0,
        )

    def _paid_route(
        self, mission_id: str, *, reason: CapacityWaitReason, pinned_family: str | None
    ) -> tuple[RouteDecision, PaidOffer | None]:
        """Decide paid-vs-park for a mission no subscription can serve."""
        approval = self._paid_approval.get(mission_id)
        offer: PaidOffer | None = approval
        enabled = False
        if approval is None:
            enabled = self._policy.paid_fallback_enabled()
            if enabled and self._paid_option is not None and self._policy.pinned():
                offer = self._paid_option.offer(
                    pinned_family=pinned_family, open_steps=1, reason=reason
                )
        ledger = self._ledger(mission_id)
        decision = _o.decide_route(
            subscription_ok=False,
            unavailable_reason=reason,
            manual_approval=approval is not None,
            paid_fallback_enabled=enabled,
            paid_option_available=offer is not None,
            mission_remaining_usd=ledger.remaining(automatic=approval is None),
            daily_remaining_usd=self._policy.daily.remaining() if enabled else 0.0,
        )
        return decision, offer

    def _make_gate(self, mission_id: str, offer: PaidOffer) -> PaidCallGate:
        return _o.PaidCallGate(
            mission_id=mission_id,
            offer=offer,
            ledger=self._ledger(mission_id),
            daily=self._policy.daily,
            authorize=lambda: self._authorize_paid(mission_id),
            on_charge=lambda o, automatic, cost: self._note_paid_charge(
                mission_id, o, automatic, cost
            ),
        )

    def _critic_gate(self, mission_id: str) -> PaidCallGate | None:
        """A paid-critic gate when consent exists right now (an approval of
        this run, or the setting on a subscription install), else None."""
        approval = self._paid_approval.get(mission_id)
        if approval is not None:
            return self._make_gate(mission_id, approval)
        if self._paid_option is None or not self._policy.paid_fallback_enabled():
            return None
        if not self._policy.pinned():
            return None
        offer = self._paid_option.offer(
            pinned_family=self._critic_family(), open_steps=1, reason="provider_quota"
        )
        return self._make_gate(mission_id, offer) if offer is not None else None

    def _paid_exhausted(self, mission_id: str) -> bool:
        """True when this mission cannot spend another cent on its consent."""
        approval = self._paid_approval.get(mission_id)
        return self._ledger(mission_id).remaining(automatic=approval is None) <= 0

    def _note_paid_charge(
        self, mission_id: str, offer: PaidOffer, automatic: bool, cost: float
    ) -> None:
        run = self._run_paid.setdefault(mission_id, {})
        entry = run.setdefault(
            (offer.provider, offer.model, automatic),
            {"cost": 0.0, "estimate": float(offer.estimated_cost_usd)},
        )
        entry["cost"] += cost

    async def _record_paid_usage(self, mission_id: str) -> None:
        """Log what this run paid (event + log line), one event per provider,
        model and consent kind. An approved run is always logged, even when
        its approval ended up unused."""
        run = dict(self._run_paid.get(mission_id) or {})
        approval = self._paid_approval.get(mission_id)
        if approval is not None:
            run.setdefault(
                (approval.provider, approval.model, False),
                {"cost": 0.0, "estimate": float(approval.estimated_cost_usd)},
            )
        for (provider, model, automatic), entry in run.items():
            spent = round(entry["cost"], 6)
            _o.logger.info(
                "Mission %s paid %s use on %s/%s cost $%.4f (cap $%.2f)",
                mission_id, "automatic" if automatic else "approved",
                provider, model, spent, _o.PAID_MISSION_CAP_USD,
            )
            try:
                await self._manager.store.append_and_publish(
                    _o.EventEnvelope(
                        mission_id=mission_id,
                        source_actor="kontrollierer",
                        ts_ms=_o.now_ms(),
                        payload=_o.MissionPaidUsage(
                            provider=provider,
                            model=model,
                            cost_usd=spent,
                            cost_cap_usd=_o.PAID_MISSION_CAP_USD,
                            estimated_cost_usd=round(entry["estimate"], 6),
                            automatic=automatic,
                        ),
                    )
                )
            except Exception:  # broad-except: the log line above still records it
                _o.logger.exception("Mission %s: paid-usage event could not be stored", mission_id)
