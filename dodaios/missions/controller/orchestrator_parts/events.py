"""Publishing mission, worker and critic events."""
from __future__ import annotations

from typing import TYPE_CHECKING

from dodaios.missions.controller import orchestrator as _o

if TYPE_CHECKING:
    from typing import Any, Literal

    from dodaios.missions.controller.decomposer import MissionPlan, Step
    from dodaios.missions.controller.orchestrator_parts._host_state import (
        ControllerHostState as _HostBase,
    )
    from dodaios.missions.critic.verdict import CriticVerdict
    from dodaios.missions.events import EventEnvelope
else:
    _HostBase = object


class _EventsMixin(_HostBase):
    """Publishing mission, worker and critic events."""

    async def _publish_worker_progress(
        self,
        *,
        mission_id: str,
        worker_id: str,
        note: str,
        tokens_so_far: int,
        cost_so_far: float,
    ) -> None:
        """Emit a lightweight WorkerProgress event for the UI live-progress panel.

        Transparency only — the payload carries a human-readable ``note`` plus
        the running token/cost totals. The WS fan-out + frontend ReasoningPanel
        already render this event type; the producer was the only missing link.
        """
        env = _o.EventEnvelope(
            mission_id=mission_id,
            worker_id=worker_id,
            source_actor="worker",
            ts_ms=_o.now_ms(),
            payload=_o.WorkerProgress(
                worker_id=worker_id,
                note=note,
                tokens_so_far=tokens_so_far,
                cost_so_far=cost_so_far,
            ),
        )
        await self._manager.store.append_and_publish(env)

    async def _publish_worker_killed(
        self,
        *,
        mission_id: str,
        worker_id: str,
        reason: str,
        error_class: str | None = None,
        error_detail: str | None = None,
    ) -> None:
        """Emits a WorkerKilled event on the bus + store."""
        # Reason is mapped onto the literal set in events.WorkerKilled.
        # path_guard:* is reduced to "path_guard" (voice-listener routing
        # distinguishes path_guard vs injection_detected for more precise TTS).
        if reason.startswith("path_guard"):
            mapped: str = "path_guard"
        elif reason in (
            "budget", "timeout", "user", "parent_cancelled",
            "injection_detected", "worker_error",
        ):
            mapped = reason
        else:
            mapped = "injection_detected"
        env = _o.EventEnvelope(
            mission_id=mission_id,
            worker_id=worker_id,
            source_actor="kontrollierer",
            ts_ms=_o.now_ms(),
            payload=_o.WorkerKilled(
                worker_id=worker_id,
                reason=mapped,  # type: ignore[arg-type]
                error_class=error_class,
                error_detail=error_detail,
            ),
        )
        await self._manager.store.append_and_publish(env)

    async def _publish_plan_ready(self, mission_id: str, plan: MissionPlan) -> None:
        env = _o.EventEnvelope(
            mission_id=mission_id,
            source_actor="kontrollierer",
            ts_ms=_o.now_ms(),
            payload=_o.MissionPlanReady(
                plan=[s.model_dump() for s in plan.steps],
                n_workers=plan.n_workers,
                expected_output=plan.expected_output,
            ),
        )
        await self._manager.store.append_and_publish(env)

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
        env = _o.EventEnvelope(
            mission_id=mission_id,
            worker_id=worker_id,
            source_actor="kontrollierer",
            ts_ms=_o.now_ms(),
            payload=_o.WorkerSpawned(
                worker_id=worker_id,
                step=step.model_dump(),
                pid=pid,
                cli=cli,  # type: ignore[arg-type]
                model=model,
                worktree=worktree,
                session_id=session_id,
            ),
        )
        await self._manager.store.append_and_publish(env)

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
        env = _o.EventEnvelope(
            mission_id=mission_id,
            worker_id=worker_id,
            source_actor="worker",
            ts_ms=_o.now_ms(),
            payload=_o.WorkerDraftReady(
                worker_id=worker_id,
                artifact_uri=f"diff://{worker_id}",
                diff=diff[:8000],  # Cap protects the event store from huge diffs.
                tokens_used=tokens_used,
                cost_usd=cost_usd,
                session_id=session_id,
            ),
        )
        await self._manager.store.append_and_publish(env)
        return env

    async def _publish_critic_verdict(
        self,
        *,
        mission_id: str,
        worker_id: str,
        verdict: CriticVerdict,
        iteration: int,
    ) -> None:
        axes_dict: dict[str, dict[str, Any]] = {
            ax_name: ax.model_dump() for ax_name, ax in verdict.axes.items()
        }
        env = _o.EventEnvelope(
            mission_id=mission_id,
            worker_id=worker_id,
            source_actor="critic",
            ts_ms=_o.now_ms(),
            payload=_o.CriticVerdictReady(
                worker_id=worker_id,
                verdict=verdict.verdict,  # type: ignore[arg-type]
                summary=verdict.summary,
                confidence=verdict.confidence,
                axes=axes_dict,
                iteration=iteration,
            ),
        )
        await self._manager.store.append_and_publish(env)
        try:
            await self._manager.store.advance_mission_iteration(
                mission_id,
                iteration=iteration,
                ts_ms=_o.now_ms(),
            )
        except Exception:  # broad-except: event remains authoritative
            _o.logger.warning(
                "critic verdict header update failed for %s iter-%d",
                mission_id,
                iteration,
                exc_info=True,
            )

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
        env = _o.EventEnvelope(
            mission_id=mission_id,
            worker_id=worker_id,
            source_actor=source_actor,
            ts_ms=_o.now_ms(),
            payload=_o.WorkerCorrectionRequired(
                worker_id=worker_id,
                correction_instruction=instruction,
                iteration=iteration,
                next_model=next_model,
            ),
        )
        await self._manager.store.append_and_publish(env)
