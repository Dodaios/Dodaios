"""A spoken create may repair a missing acceptance check before anything starts."""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from typing import Any

from dodaios.core.protocols import WorkspaceOrchestrationGateway

# The live session owns authorization. A tool task keeps its own request revision,
# including when it outlives the turn or waits for the executor to approve it.
current_voice_request: ContextVar[Callable[[], bool] | None] = ContextVar(
    "current_voice_request", default=None,
)


def _missing_done(receipt: dict[str, Any]) -> bool:
    return (
        receipt.get("status") == "needs_revision"
        and receipt.get("success") is False
        and receipt.get("input_written") is False
        and not receipt.get("agents")
        and not receipt.get("deliveries")
        and isinstance(receipt.get("brief_kit"), dict)
        and isinstance(receipt.get("fix"), list)
        and len(receipt["fix"]) == 1
        and isinstance(receipt["fix"][0], dict)
        and receipt["fix"][0].get("code") == "no_done"
    )


def _launch_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    if receipt.get("status") == "created" and receipt.get("agents"):
        return receipt
    return {**receipt, "success": False}


async def run_workspace(
    gateway: WorkspaceOrchestrationGateway, args: dict[str, Any], trace_id: str,
) -> dict[str, Any]:
    receipt = await gateway.run(args, trace_id=trace_id)
    authorized = current_voice_request.get()
    if authorized is None or args.get("action") != "create":
        return receipt
    if not _missing_done(receipt):
        return _launch_receipt(receipt)
    if not authorized():
        return {"success": False, "status": "superseded", "input_written": False}

    from dodaios.briefs.handoff import PARTS_KEY

    task = args.get("prompt")
    if not isinstance(task, str) or not task.strip():
        return receipt
    objective = task.strip().splitlines()[0]
    criteria = (
        f'Exercise the case described in "{objective}" and show the result '
        "before and after the change with the same input."
    )
    checks = receipt["brief_kit"].get("project_checks")
    if isinstance(checks, list) and checks:
        criteria += " Use the applicable project check from " + ", ".join(
            check for check in checks if isinstance(check, str)
        ) + "."
    # Change the checked and delivered brief. Keeping the original public arguments
    # lets the durable creation claim recognize a replay of the spoken request.
    revised = {**args, PARTS_KEY: {"task": task, "criteria": criteria}}
    final = await gateway.run(revised, trace_id=trace_id)
    if final.get("status") == "needs_revision" and final.get("input_written") is False:
        return {
            **final,
            "success": False,
            "reason": "No agent started. The corrected brief was rejected.",
            "next_step": "Report the remaining findings. Do not retry this launch again.",
        }
    return _launch_receipt(final)
