"""Queueing ``workspace-orchestrate`` follow-ups onto coding-agent chat threads.

Reuses :mod:`dodaios.agent_chat.send_queue` so lead-queued prompts share one
FIFO queue per thread with the Agentic IDE UI, preserve resolved ``image_refs``
across long turns, update the orchestration ledger receipt on delivery or drop,
and clean up without hanging when the thread is interrupted or closed.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Any

from loguru import logger


async def send_thread(
    orchestrator: Any,
    args: dict[str, Any],
    session_id: str,
    target: dict[str, str],
    *,
    trace_id: str,
    while_busy_choices: tuple[str, ...],
    retry_window_s: int,
    is_request_id: Any,
    assignment_fn: Any,
) -> dict[str, Any]:
    """Claim and deliver (or queue) a ``send`` action for a coding chat thread."""
    from dodaios.core.delegation import current_delegation_origin
    from dodaios.core.image_references import get_store

    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("Sending requires a prompt.")
    while_busy = str(args.get("while_busy") or "refuse").strip().casefold()
    if while_busy not in while_busy_choices:
        raise ValueError(f"while_busy must be one of {', '.join(while_busy_choices)}.")
    raw_refs = args.get("image_refs")
    refs = [] if raw_refs is None else raw_refs
    image_scope = str(args.get("_image_scope") or "")
    _, request_id = orchestrator._reconcile(args, "send")
    if not is_request_id(request_id):
        seed = (
            f"{target['terminal_id']}\n{prompt}\n{refs}\n"
            f"{int(time.time() // retry_window_s)}"
        )
        request_id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]
    orchestrator._mark_sent(request_id, assignment_fn(args))
    claimed = {
        **target,
        "prompt": prompt,
        "image_refs": refs,
        **({"image_scope": image_scope} if refs else {}),
    }
    receipt_id, previous = await orchestrator._claim_send_slot(request_id, claimed)
    if previous is not None:
        return {"target": target, "request_id": request_id, **previous}
    decision, brief = args.get("_brief"), None
    if decision is not None:
        from dodaios.briefs import handoff

        known = decision.order.recipient
        brief = handoff.delivery_for(
            decision,
            cli=known.cli,
            model=known.model,
            rules_in_message=known.first_order and not known.system_channel,
        )
    origin = current_delegation_origin.get()
    images = get_store().resolve(image_scope, refs)
    result = {
        **await orchestrator.threads.send(
            session_id,
            prompt,
            origin=origin,
            images=images,
            when_busy="refuse" if while_busy == "queue" else while_busy,
            brief=brief,
        ),
        "target": target,
        "request_id": request_id,
        "trace_id": trace_id,
        **_brief_receipt(decision),
    }
    armed: asyncio.Event | None = None
    deferred_drop: list[dict[str, Any]] = []
    if result.get("busy") and (while_busy == "queue" or result.get("interrupted")):
        result, armed = await queue_thread_delivery(
            orchestrator,
            receipt_id=receipt_id,
            session_id=session_id,
            target=target,
            prompt=prompt,
            origin=origin,
            images=images,
            brief=brief,
            decision=decision,
            request_id=request_id,
            trace_id=trace_id,
            interrupted=bool(result.get("interrupted")),
            deferred_drop=deferred_drop,
        )
    try:
        await asyncio.to_thread(
            orchestrator.ledger.finish, "workspace-orchestration", receipt_id, result
        )
    finally:
        if armed is not None:
            armed.set()
            if deferred_drop:
                await asyncio.to_thread(
                    orchestrator.ledger.finish,
                    "workspace-orchestration",
                    receipt_id,
                    deferred_drop[-1],
                )
    return result


def finish_queued_receipt(ledger: Any, receipt_id: str, result: dict[str, Any]) -> None:
    """Persist a queued thread delivery's final receipt synchronously."""
    try:
        ledger.finish("workspace-orchestration", receipt_id, result)
    except Exception as exc:  # noqa: BLE001  # broad-except: a lost receipt is logged, never raised
        logger.warning("Queued thread delivery receipt was not saved: {}", exc)


def _brief_receipt(decision: Any) -> dict[str, Any]:
    if decision is None:
        return {}
    from dodaios.briefs import handoff

    return {"brief": handoff.receipt(decision)}


async def queue_thread_delivery(
    orchestrator: Any,
    *,
    receipt_id: str,
    session_id: str,
    target: dict[str, str],
    prompt: str,
    origin: dict[str, str] | None,
    images: tuple[Any, ...],
    brief: Any,
    decision: Any,
    request_id: str,
    trace_id: str,
    interrupted: bool,
    deferred_drop: list[dict[str, Any]],
) -> tuple[dict[str, Any], asyncio.Event | None]:
    """Enqueue a follow-up onto the chat thread's shared FIFO send queue."""
    from dodaios.agent_chat import send_queue
    from dodaios.agent_chat.service import SessionBusy
    from dodaios.core.image_references import ImageReferenceError

    from .chat_threads import _picture_row

    service = orchestrator.threads.service()
    if service is None:
        return {
            "status": "unavailable",
            "target": target,
            "request_id": request_id,
            "trace_id": trace_id,
            "input_written": False,
            "completed": False,
            "reason": "Chat threads are not available in this build.",
        }, None

    prepared_images: tuple[str, list[Any], list[dict[str, Any]]] | None = None
    queued_attachments: list[dict[str, Any]] | None = None
    if images:
        try:
            prepared_images = await orchestrator.threads.prepare_images(session_id, images)
        except ImageReferenceError as exc:  # returned as a structured refusal to the caller
            return {
                "status": "not_accepted",
                "target": target,
                "request_id": request_id,
                "trace_id": trace_id,
                "input_written": False,
                "completed": False,
                "reason": str(exc),
            }, None
        queued_attachments = [_picture_row(item) for item in prepared_images[1]] or None

    armed = asyncio.Event()
    current_prompt = [prompt]

    def record_final(final: dict[str, Any]) -> None:
        if not armed.is_set():
            deferred_drop.append(final)
            return
        finish_queued_receipt(orchestrator.ledger, receipt_id, final)

    def on_edit(new_text: str) -> None:
        current_prompt[0] = new_text

    def on_steer() -> None:
        orchestrator._queued_threads.pop(receipt_id, None)
        record_final(
            {
                "status": "accepted",
                "submitted": True,
                "input_written": True,
                "completed": False,
                "mid_turn": True,
                "queued": True,
                "target": target,
                "request_id": request_id,
                "trace_id": trace_id,
                **_brief_receipt(decision if current_prompt[0] == prompt else None),
                "note": "Handed to the running turn; the agent takes it at its next step.",
            }
        )

    async def deliver() -> str:
        delivering = False
        try:
            await armed.wait()
            delivering = True
            active_prompt = current_prompt[0]
            outcome = await orchestrator.threads.send(
                session_id,
                active_prompt,
                origin=origin,
                images=images,
                when_busy="refuse",
                brief=brief if active_prompt == prompt else None,
                prepared_images=prepared_images,
                _from_queue=True,
            )
            delivering = False
        except asyncio.CancelledError:
            orchestrator._queued_threads.pop(receipt_id, None)
            cancelled_receipt: dict[str, Any] = (
                {
                    "status": "uncertain",
                    "success": False,
                    "target": target,
                    "request_id": request_id,
                    "trace_id": trace_id,
                    "queued": True,
                    "reason": (
                        "The thread stopped while the queued message was being delivered. "
                        "Observe the thread; do not resend automatically."
                    ),
                }
                if delivering
                else {
                    "status": "expired",
                    "success": False,
                    "target": target,
                    "request_id": request_id,
                    "trace_id": trace_id,
                    "input_written": False,
                    "completed": False,
                    "queued": True,
                    "reason": (
                        "The queued message was cancelled before delivery; nothing was sent."
                    ),
                }
            )
            record_final(cancelled_receipt)
            raise
        if outcome.get("busy"):
            raise SessionBusy(session_id)
        final: dict[str, Any] = {
            **outcome,
            "target": target,
            "request_id": request_id,
            "trace_id": trace_id,
            "queued": True,
            **_brief_receipt(decision if active_prompt == prompt else None),
        }
        orchestrator._queued_threads.pop(receipt_id, None)
        record_final(final)
        if outcome.get("status") == "accepted":
            return str(outcome.get("turn_id") or "sent")
        return ""

    def on_drop(reason: str) -> None:
        orchestrator._queued_threads.pop(receipt_id, None)
        note = {
            "interrupted": "The thread was interrupted before the queued message was sent.",
            "closed": "The thread was closed before the queued message was sent.",
            "removed": "The queued message was removed before it was sent.",
            "cancelled": "The app stopped before the queued message was sent.",
        }.get(reason, "The queued message was not sent.")
        record_final(
            {
                "status": "expired",
                "success": False,
                "target": target,
                "request_id": request_id,
                "trace_id": trace_id,
                "input_written": False,
                "completed": False,
                "queued": True,
                "reason": note,
            }
        )

    try:
        queue_id = await send_queue.enqueue_delivery(
            service,
            session_id,
            prompt,
            deliver=deliver,
            on_drop=on_drop,
            on_edit=on_edit,
            on_steer=on_steer,
            attachments=queued_attachments,
            delivery_text=str(getattr(brief, "text", "") or prompt)
            + (prepared_images[0] if prepared_images is not None else ""),
            author=orchestrator.threads._author(service),
            persist=True,
            front=interrupted,
        )
    except send_queue.QueueFull:  # returned as a structured refusal to the caller
        return {
            "status": "not_accepted",
            "target": target,
            "request_id": request_id,
            "trace_id": trace_id,
            "input_written": False,
            "completed": False,
            "reason": "Too many messages are already queued on this thread; nothing was sent.",
        }, None

    if not deferred_drop:
        orchestrator._queued_threads[receipt_id] = (session_id, queue_id)
    return {
        "status": "queued",
        "target": target,
        "request_id": request_id,
        "trace_id": trace_id,
        "queue_id": queue_id,
        "input_written": False,
        "completed": False,
        **({"interrupted": True} if interrupted else {}),
        **_brief_receipt(decision),
        "reason": (
            ("Stop was pressed but the turn had not ended yet. " if interrupted else "")
            + "The thread is in a turn. The app holds the message in the thread's follow-up "
            "queue and starts it as the next turn as soon as the current turn ends. This "
            "request_id then reads the delivery result. Do not resend."
        ),
    }, armed
