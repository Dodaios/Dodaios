"""HTTP route for in-place mid-thread runner and model switching."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from dodaios.agent_chat.mid_thread_switch import switch_session_runner
from dodaios.agent_chat.service import NoSuchSession, SessionBusy
from dodaios.ui.web import agent_chat_routes as _r

router = APIRouter(prefix="/api/agent-chat", tags=["agent-chat"])


class SwitchRunnerBody(BaseModel):
    runner: str = Field(..., min_length=1, max_length=120)
    model: str = Field("", max_length=200)


@router.post(
    "/sessions/{session_id}/switch-runner",
    summary="Switch a session's runner and/or model in place with context carryover",
)
def switch_runner(
    session_id: str,
    body: SwitchRunnerBody,
    request: Request,
) -> dict[str, Any]:
    """Switch runner/model mid-thread while preserving session id, cwd, and timeline."""
    svc = _r._service(request)  # noqa: SLF001 — shared agent-chat service accessor
    try:
        result = switch_session_runner(
            svc,
            session_id,
            runner=body.runner,
            model=body.model,
        )
    except NoSuchSession as exc:
        raise HTTPException(404, "session not found") from exc
    except SessionBusy as exc:
        raise HTTPException(409, "Stop the running turn before switching runner.") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if result.session.surface == "agent":
        from dodaios.agent_chat import provider_failover

        provider_failover.clear_exhausted(result.to_runner)
    return result.to_dict()


__all__ = ["SwitchRunnerBody", "router", "switch_runner"]
