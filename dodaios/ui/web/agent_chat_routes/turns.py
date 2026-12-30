"""Model preload, session warm-up and turn cancel."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import (
    APIRouter,
    HTTPException,
    Request,
)

from dodaios.agent_chat import send_queue
from dodaios.ui.web import agent_chat_routes as _r
from dodaios.ui.web.agent_chat_routes.models import (
    DriftActionBody,
    PreloadBody,
    StopActivityBody,
)

router = APIRouter()


def _preload_local_model(session: Any) -> bool:
    """Start loading this chat's local model (Ollama) in the background."""
    return _r._preload_provider_model(
        str(getattr(session, "provider", "") or ""), str(getattr(session, "model", "") or "")
    )


def _preload_provider_model(provider: str, model: str) -> bool:
    """Start loading a local model in the background; ``True`` when one loads.

    A local model that is not in memory costs a load of seconds on the first
    message; started while the person types or dictates, the load is done
    by the time they send. Only a brain with a ``preload`` method does
    anything (a capability, not a provider name); every other one is a no-op.
    """
    from dodaios.agent_chat.runner_brain import _default_model, brain_manager

    manager = brain_manager()
    getter = getattr(manager, "_get_brain", None)
    if manager is None or not provider or not callable(getter):
        return False
    key = f"local-preload:{provider}"
    if key in _r._WARMING:
        return True
    model = model.strip() or _default_model(manager, provider) or ""
    try:
        brain = getter(provider, model)
    except Exception:  # noqa: BLE001 — an unknown provider has nothing to load
        return False
    preload = getattr(brain, "preload", None)
    if not callable(preload):
        return False
    task = asyncio.create_task(preload(), name=f"local-model-preload-{provider}")
    _r._WARMING[key] = task
    task.add_done_callback(lambda _done: _r._WARMING.pop(key, None))
    return True


@router.post(
    "/preload",
    summary="Load a local model before the next message is sent",
    description=(
        "Loads the picked local model (Ollama) into memory in the background while "
        "the person types or dictates, so the first answer does not wait for the "
        "load. Sends no prompt. A no-op for hosted providers and coding agents."
    ),
)
async def preload_model(body: PreloadBody) -> dict[str, Any]:
    return {"loading": _r._preload_provider_model(body.provider, body.model)}


@router.post(
    "/sessions/{session_id}/warm",
    summary="Load a chat's local model before the next message",
    description=(
        "Loads the chat's local model (Ollama) into memory in the background, so the "
        "message that follows answers without a load wait. Makes no model call. A "
        "no-op for every other chat."
    ),
)
async def warm_session(session_id: str, request: Request) -> dict[str, Any]:
    svc = await _r._async_service(request)
    session = await _r._session_or_bound_agent_chat(svc, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    return {"warming": _r._preload_local_model(session), "session_id": session_id}


@router.post(
    "/sessions/{session_id}/cancel",
    summary="Stop the turn this chat session is running",
    # Cancelling throws away work in flight: the runner is interrupted mid-turn
    # and whatever it had not yet written is lost. The CLI safety gate and the
    # Command Registry must treat it as destructive and ask before firing.
    openapi_extra={"x-jarvis-dangerous": True},
)
async def cancel_turn(session_id: str, request: Request) -> dict[str, Any]:
    svc = await _r._async_service(request)
    session = await asyncio.to_thread(svc.store.get_session, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    cancelled = svc.is_running(session_id)
    sides = 0
    if session.surface == "jarvis":
        from dodaios.agent_chat import side_threads

        # One Stop for the conversation: the answers being written beside the
        # main thread stop with it (the chat shows no control of their own).
        sides = await side_threads.stop_all(svc, session_id)
    if not cancelled and not sides and svc.parked_work.stop(session_id):
        # Nothing is answering, so the stop means the requests still waiting
        # for their agents: their results no longer continue here. The agents'
        # own work is not touched. During a turn, stop ends that turn only.
        cancelled = True
    # Who ended a turn is otherwise invisible: name the control that asked.
    headers = request.headers
    _r.log.info(
        "agent chat %s: stop requested over HTTP (via=%s, running=%s, fetch-site=%s)",
        session_id,
        (headers.get("x-jarvis-stop-via") or "unnamed")[:40],
        cancelled,
        (headers.get("sec-fetch-site") or "none")[:20],
    )
    if session.surface in ("jarvis", "society"):
        await svc.controls.pause(session_id, "Stopped by the user")
    else:
        # Stop halts the agent: messages waiting behind it do not start by themselves.
        send_queue.pause(svc, session_id)
        cancelled = await svc.cancel(session_id)
    # The runner can already be gone while the transcript still shows Working.
    # Closing that turn is what makes the stop button leave the chat.
    if not svc.is_running(session_id):
        cancelled = await svc.seal_stopped_turn(session_id) or cancelled
    return {"cancelled": cancelled or bool(sides), "session_id": session_id}


@router.post(
    "/sessions/{session_id}/activities/stop",
    summary="Request a stop for one active background task without stopping its turn",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def stop_activity(
    session_id: str, body: StopActivityBody, request: Request
) -> dict[str, bool]:
    svc = await _r._async_service(request)
    if await asyncio.to_thread(svc.store.get_session, session_id) is None:
        raise HTTPException(status_code=404, detail="session not found")
    return {"accepted": await svc.stop_activity(session_id, body.turn_id, body.task_id)}


@router.post(
    "/sessions/{session_id}/delegated/{run_id}/intervene",
    summary="Pause or steer the delegated turn that reported a drift alert",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def intervene(
    session_id: str, run_id: str, body: DriftActionBody, request: Request,
) -> dict[str, bool]:
    from dodaios.core.route_safety import ASSISTANT_CALL_HEADER
    from dodaios.orchestrator.verification.live_watch import allows

    svc = await _r._async_service(request)
    sid = body.worker_session_id
    if not allows(svc, run_id, sid, body.turn_id, body.action, session_id):
        raise HTTPException(status_code=409, detail="This delegated action is no longer available.")
    if body.action == "pause":
        # A pause stops just this turn. A new message can continue the thread.
        send_queue.pause(svc, sid)
        accepted = await svc.cancel(sid, expected_turn_id=body.turn_id)
    else:
        if not body.text.strip():
            raise HTTPException(status_code=422, detail="A steering message is required.")
        author = None
        if ASSISTANT_CALL_HEADER in request.headers:
            from dodaios.society.roster import LEAD_AGENT_ID

            author = {"agent_id": LEAD_AGENT_ID, "name": svc._assistant_name()}
        accepted = await svc.steer(sid, body.text, author=author, expected_turn_id=body.turn_id)
    if not accepted:
        raise HTTPException(status_code=409, detail="The delegated turn has moved on.")
    return {"accepted": True}
