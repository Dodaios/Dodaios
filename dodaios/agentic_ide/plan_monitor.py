"""One handoff for a coding plan. Verify each writer before combining its commit."""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict, replace
from typing import Any

from dodaios.core.coding_plan import Assignment
from dodaios.orchestrator import jobs
from dodaios.orchestrator.verification import (
    driver,
    gates,
    handoff_summary,
    recorder,
    run_context,
    scope_guard,
)
from dodaios.orchestrator.verification.senior_contracts import (
    SeniorHandoffSummary,
    notice,
)
from dodaios.orchestrator.verification.workdir import WorkDir
from dodaios.rsi import bind

from . import plan_checkouts


def _binding(session: Any, task: str, job_id: str) -> tuple[dict[str, Any], str]:
    parent = jobs.get_ledger().get(job_id)
    root = parent.root_span_id if parent else job_id
    return bind.before_send(session, task, root or job_id)


def _last_report(checking: recorder.RunRecorder, run_id: str, service: Any, sid: str) -> Any:
    from dodaios.agent_chat.team.port import TurnResult

    turn = str((checking.store.get(run_id) or {}).get("turn_id") or "")
    messages = service.store.list_events_matching(
        sid, ("assistant_text",), field="turn_id", value=turn
    )
    text = "\n".join(str(m["payload"].get("text") or "") for m in messages)
    return TurnResult("ok", text=text, turn_id=turn)


class PlanMonitor:
    def __init__(self, service: Any, lead: str, decision: Any) -> None:
        self.service = service
        self.lead = lead or jobs.owner_of()[0]
        self.ticket = decision.ticket() if decision else None
        self.intent = decision.order.person_words[:4000] if decision else ""
        self.outputs: dict[str, SeniorHandoffSummary] = {}

    def rules(self) -> str:
        from dodaios.briefs.decisions import for_brief

        block = for_brief(getattr(self.ticket, "decisions", ()))
        return block + "\n" if block else ""

    async def writer(
        self, job_id: str, node: Assignment, session: Any, made: WorkDir,
        prompt: str, ask: Any,
    ) -> tuple[Any, str]:
        """Run one task, keeping the plan's explicit scope and original approval."""
        run_id = f"{job_id}.{node.id}"
        sid = session.session_id
        scope = await scope_guard.activate(run_id, sid, made.folder, "", owned=node.owns)
        if scope_guard.blocked(scope):
            raise ValueError(scope.warning)
        try:
            return await self._run(job_id, node, session, made, prompt, ask, scope)
        finally:
            scope_guard.release(run_id)

    async def _run(
        self, job_id: str, node: Assignment, session: Any, made: WorkDir,
        prompt: str, ask: Any, scope: Any,
    ) -> tuple[Any, str]:
        run_id, sid = scope.claim.run_id, session.session_id
        context = await asyncio.to_thread(
            run_context.prepare, self.service, session, self.lead, scope, self.ticket, self.intent,
        )
        checking = recorder.recorder() if node.owns else None
        policy: dict[str, Any] = {}
        block = ""
        if checking:
            policy, block = await asyncio.to_thread(_binding, session, node.task, job_id)
        started = int(time.time() * 1000)
        with context.watching(self.service, run_id, sid):
            result = await ask(prompt + (f"\n\n{block}" if block else ""))
        if result.status != "ok":
            raise ValueError(result.error or result.status)
        if self.service.pending_questions(sid) or self.service.pending_approvals(sid):
            raise ValueError("This agent needs input. Open its thread before continuing.")
        head = await asyncio.to_thread(plan_checkouts.result_commit, made, node)
        if checking is not None:
            from dodaios.agent_chat.team.signals import parse_step

            report = parse_step(result.text)
            if not report.stated or report.status != "done" or not report.text.strip():
                raise ValueError(report.note or "Missing task evidence or explicit done status.")
            checked = await self._judge(
                checking, context, job_id, sid, run_id, node, started, policy
            )
            self.outputs[node.id] = checked
            if checked.verdict in (driver.FAILED, driver.SUPERSEDED, driver.NEEDS_DECISION):
                raise ValueError(" ".join(checked.needs_user_call) or "The task did not pass.")
            if checked.interventions:
                head = await asyncio.to_thread(plan_checkouts.result_commit, made, node)
                result = await asyncio.to_thread(_last_report, checking, run_id, self.service, sid)
        return result, head

    async def _judge(
        self, checking: recorder.RunRecorder, context: run_context.RunContext,
        job_id: str, sid: str, run_id: str, node: Assignment, started: int, policy: dict[str, Any],
    ) -> SeniorHandoffSummary:
        member = run_context.PlanMember(job_id, asyncio.get_running_loop().create_future())
        checking.note_submission(
            job_id=run_id, session_id=sid, prompt=node.task, started_ms=started, policy=policy,
            context=replace(context, plan=member),
        )
        try:
            async with asyncio.timeout(driver.EVIDENCE_WAIT_S + 15 * 60):
                return await member.result
        except (TimeoutError, asyncio.CancelledError):
            checking.discard_member(run_id, sid)
            if member.retry_turn:
                await self.service.cancel(sid, expected_turn_id=member.retry_turn)
            raise

    async def handoff(
        self, job_id: str, final: dict[str, Any], base: str, *,
        error: str = "", stopped: bool = False,
    ) -> dict[str, Any]:
        summary = await asyncio.to_thread(self._combined, job_id, final, base, error, stopped)
        payload = notice(summary)
        await run_context.post(self.service, self.lead, payload)
        return payload

    def _combined(
        self, job_id: str, final: dict[str, Any], base: str, error: str, stopped: bool,
    ) -> SeniorHandoffSummary:
        """The combined reviewer can establish its own checks, never independent CI."""
        verdict = driver.UNVERIFIED
        reason = "The plan produced no independent checks on the combined change."
        scan: dict[str, Any] = {}
        if stopped:
            verdict, reason = driver.SUPERSEDED, "The plan was stopped."
        elif error:
            verdict, reason = driver.FAILED, error
        elif final.get("folder"):
            scan = gates.check_run({
                "workdir": final["folder"], "base_sha": base, "isolated": True,
            }).to_detail()
            if scan["status"] == gates.VIOLATIONS:
                verdict, reason = driver.FAILED, "The combined change contains a hard violation."
            elif scan["status"] == gates.CLEAN and final.get("tests") and scan["committed"]:
                verdict, reason = driver.SELF_CHECKED, "The reviewing agent ran the combined tests."
        decisions = [asdict(d) for d in getattr(self.ticket, "decisions", ())]
        handoff = handoff_summary.build({
            "run_id": job_id, "session_id": final.get("thread", ""), "state": "ended",
            "turn_status": "error" if error else "done", "verdict": verdict,
            "verdict_reason": reason,
        }, [
            {"step": "bound", "detail": {"decisions": decisions}},
            {"step": "gates", "detail": scan},
            {"step": "self_checks", "detail": {"passed": verdict == driver.SELF_CHECKED}},
        ])
        sent = tuple(
            replace(order, run_id=job_id)
            for value in self.outputs.values() for order in value.interventions
        )
        return replace(
            handoff, interventions=sent,
            caught_and_verified=handoff.caught_and_verified + tuple(
                f"Sent back for {', '.join(o.rules or o.checks) or o.template}" for o in sent
            ),
        )
