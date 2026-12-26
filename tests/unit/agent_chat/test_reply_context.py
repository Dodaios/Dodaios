"""Tests for inline reply-to-message context normalization, prompt composition, and route wiring."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from dodaios.agent_chat.reply_context import (
    MAX_REPLY_EXCERPT_CHARS,
    MAX_REPLY_TEXT_CHARS,
    compose_reply_prompt,
    normalize_reply_to,
    reply_receipt,
)
from dodaios.ui.web.agent_chat_routes.models import MessageBody, ReplyToBody


def test_normalize_and_receipt_for_assistant_reply() -> None:
    norm = normalize_reply_to(
        {
            "message_id": "  msg-42  ",
            "author": "assistant",
            "text": "Line one.\nLine two with details.",
            "excerpt": "",
        }
    )
    assert norm is not None
    assert norm["message_id"] == "msg-42"
    assert norm["author"] == "assistant"
    assert norm["text"] == "Line one.\nLine two with details."
    assert norm["excerpt"] == "Line one. Line two with details."

    receipt = reply_receipt(norm)
    assert receipt == {
        "message_id": "msg-42",
        "author": "assistant",
        "excerpt": "Line one. Line two with details.",
    }


def test_normalize_rejects_empty_and_truncates_oversized_text() -> None:
    assert normalize_reply_to(None) is None
    assert normalize_reply_to({}) is None
    assert normalize_reply_to({"message_id": "x", "text": "   ", "excerpt": "  "}) is None

    long_text = "a" * (MAX_REPLY_TEXT_CHARS + 500)
    norm = normalize_reply_to({"message_id": "m-long", "author": "user", "text": long_text})
    assert norm is not None
    assert norm["author"] == "user"
    assert len(norm["text"]) <= MAX_REPLY_TEXT_CHARS + 1
    assert norm["text"].endswith("…")
    assert len(norm["excerpt"]) <= MAX_REPLY_EXCERPT_CHARS


def test_compose_reply_prompt_formats_assistant_and_user_quotes() -> None:
    assistant_prompt = compose_reply_prompt(
        "Yes, publish the posts now.",
        {
            "message_id": "a-1",
            "author": "assistant",
            "text": "First paragraph.\n\nSecond paragraph.",
            "excerpt": "First paragraph.",
        },
    )
    assert assistant_prompt == (
        "[Replying to Dodaios's message:\n"
        "> First paragraph.\n"
        ">\n"
        "> Second paragraph.]\n\n"
        "Yes, publish the posts now."
    )

    user_prompt = compose_reply_prompt(
        "Actually make it 16:00 instead.",
        {
            "message_id": "u-1",
            "author": "user",
            "text": "Schedule it for 15:00.",
            "excerpt": "Schedule it for 15:00.",
        },
    )
    assert user_prompt == (
        "[Replying to your earlier message:\n"
        "> Schedule it for 15:00.]\n\n"
        "Actually make it 16:00 instead."
    )


def test_message_body_accepts_reply_to_payload() -> None:
    body = MessageBody(
        text="Go ahead with that.",
        reply_to=ReplyToBody(
            message_id="msg-1",
            author="assistant",
            text="Should I publish the deferred posts?",
            excerpt="Should I publish the deferred posts?",
        ),
    )
    assert body.reply_to is not None
    assert body.reply_to.message_id == "msg-1"
    assert body.reply_to.author == "assistant"


@pytest.mark.asyncio
async def test_send_or_queue_forwards_reply_to_only_when_present() -> None:
    from dodaios.agent_chat.send_queue import send_or_queue

    class _FakeSvc:
        def __init__(self) -> None:
            self.store = type("_Store", (), {"get_session": lambda _self, _sid: None})()
            self.send = AsyncMock(return_value="turn-1")

    svc = _FakeSvc()
    await send_or_queue(svc, "s-1", "Hello")
    svc.send.assert_awaited_once_with("s-1", "Hello", None, tool_choices=None)

    svc.send.reset_mock()
    reply = {
        "message_id": "m-9",
        "author": "assistant",
        "text": "Earlier answer",
        "excerpt": "Earlier answer",
    }
    await send_or_queue(svc, "s-1", "Follow up", reply_to=reply)
    svc.send.assert_awaited_once_with("s-1", "Follow up", None, tool_choices=None, reply_to=reply)
