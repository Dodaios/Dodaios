"""Internal identities for tool calls and their results."""

from collections.abc import Iterable
from uuid import uuid4

from dodaios.core.protocols import BrainMessage


def history_tool_call_ids(messages: Iterable[BrainMessage]) -> set[str]:
    return {
        str(block["id"])
        for message in messages
        if message.role == "assistant" and isinstance(message.content, list)
        for block in message.content
        if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("id")
    }


def reserve_tool_call_id(preferred: str | None, used: set[str]) -> str:
    call_id = str(preferred or "")
    while not call_id or call_id in used:
        call_id = f"call_{uuid4().hex}"
    used.add(call_id)
    return call_id
