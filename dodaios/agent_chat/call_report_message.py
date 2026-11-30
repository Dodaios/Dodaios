"""Post the full report of work ordered by voice to the originating chat."""

from __future__ import annotations

import json
from typing import Any

from dodaios.core.events import DelegationResultReady


async def post_call_report(service: Any, event: DelegationResultReady) -> None:
    key = f"call-report:{event.voice_delivery_id}"
    if not service.store.claim_voice_turn(key, event.session_id):
        return
    try:
        material = json.loads(event.report) if event.report else {}
        report = str(material.get("report") or "").strip()
        await service.post_notice(
            event.session_id,
            {
                "kind": "call_message",
                "text": f"**{event.agent_name}**\n\n{report}" if report else event.text,
                "assignment_id": event.request_id,
                "thread_id": event.thread_id,
                "status": event.status,
            },
        )
    except BaseException:  # broad-except: cancellation must release the delivery claim too
        service.store.release_voice_turn(key)
        raise
