"""Composer input, appshot attachment, and announcement delivery for LiveVoiceSession."""

from __future__ import annotations

import asyncio
import base64
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from dodaios.live.announcements import report_for_call
from dodaios.live.state import TranscriptFragment

if TYPE_CHECKING:
    from dodaios.live.session import LiveVoiceSession


async def show_content(session: LiveVoiceSession, *, title: str, markdown: str) -> None:
    """Put content on the user's screen and keep it in this call's record."""
    from dodaios.core.events import VoiceContentShown

    if session._ledger is not None:
        said = await asyncio.to_thread(session._ledger.transcript, session.session_id)
        at = max((int(row["end_ms"]) for row in said), default=-1) + 1
        body = f"**{title}**\n\n{markdown}" if title else markdown
        fragment = TranscriptFragment(
            session.session_id, f"shown-{uuid4().hex}", "assistant", f"\n\n{body}\n\n", at, at
        )
        await asyncio.to_thread(session._ledger.transcript_snapshot, fragment)
    if session._bus is not None:
        await session._bus.publish(
            VoiceContentShown(
                source_layer="live.session", session_id=session.session_id,
                title=title, markdown=markdown,
            )
        )


async def deliver_announcement(
    session: LiveVoiceSession, text: str, *, report: str | None = None, **kwargs: Any
) -> bool:
    if not session.is_active:
        return False
    report = report_for_call(text, report, session._conversation_language, kwargs.get("language"))
    if report:
        return await session._deliver_report(text, report, kwargs)
    await session._connection.send(
        {"type": "session.commentary.append", "delegation_id": None, "content": text[:1000]}
    )
    return True


async def deliver_report(
    session: LiveVoiceSession, text: str, report: str, kwargs: dict[str, Any]
) -> bool:
    """Render a report in the call language when the user has left the floor open."""
    if not session._report_floor(kwargs):
        return False
    from dodaios.realtime.report_prompt import report_update_prompt

    prompt = report_update_prompt(
        text,
        report,
        language=session._conversation_language or str(kwargs.get("language") or session._language),
        kind=str(kwargs.get("spoken_kind") or "completion"),
    )
    return await session._submit_report(prompt, kwargs)


async def submit_report(
    session: LiveVoiceSession, prompt: str, kwargs: dict[str, Any]
) -> bool:
    """Put one report prompt on the wire; the caller checked the floor."""
    session._call_report = kwargs.get("call_report")
    session._report_sent()
    try:
        await session._connection.send(
            {
                "type": "response.item.create",
                "item": {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "[Application event, not the user speaking]\n" + prompt,
                        }
                    ],
                },
            }
        )
        await session._connection.send({"type": "response.create"})
    except BaseException:  # broad-except: rollback state and re-raise wire/cancel error
        session._cancel_report_timeout()
        session._report_state = ""
        raise
    return True


async def attach_composer_content(session: LiveVoiceSession, content: list[dict]) -> None:
    await session._connection.send({
        "type": "response.item.create",
        "item": {"type": "message", "role": "user", "content": content},
    })
    await session._connection.send({
        "type": "session.thinking.append", "delegation_id": None,
        "content": "The user attached files to this conversation. Their contents are in "
        "your backend context. Delegate the next question about them. "
        "Do not answer merely because files arrived.",
    })


async def submit_composer(
    session: LiveVoiceSession,
    *,
    request_id: str,
    text: str,
    attachments: list[tuple[str, list[dict], str]],
    display_attachments: list[dict] | None = None,
) -> None:
    """Deliver an explicit composer submission to the existing call."""
    chips = tuple(
        row for row in (display_attachments or [])
        if isinstance(row, dict) and isinstance(row.get("name"), str) and row["name"]
    )
    async with session._composer_lock:
        if not session.is_active or session._recovering or session._resume_needs_input:
            raise RuntimeError("The voice connection is not ready; your input is retained.")
        if request_id in session._composer_requests:
            return
        if len(session._composer_requests) >= 2048:
            raise RuntimeError("This call has reached its input limit.")
        new_files = 0
        for key, content, note in attachments:
            if key in session._composer_attachments:
                continue
            await session._attach_composer_content(content)
            session._composer_attachments.add(key)
            file_chips = chips if new_files == 0 and session._composer_captions_owned else ()
            new_files += 1
            await session._record_composer_input("file-" + key, note, attachments=file_chips)
        if attachments and not text:
            text = "Describe the attached file or image and its relevant contents."
        if text:
            if not session._composer_captions_owned:
                await session._record_composer_input(
                    "typed-" + request_id, text, attachments=chips,
                )
            await session.handle_control({"type": "text_input", "text": text})
        session._composer_requests.add(request_id)


async def record_composer_input(
    session: LiveVoiceSession,
    identifier: str,
    text: str,
    attachments: tuple[dict, ...] = (),
) -> None:
    assert session._ledger is not None
    timestamp = max(session._last_end.values()) + 1
    fragment = TranscriptFragment(
        session.session_id, identifier, "user", text, timestamp, timestamp,
    )
    if not await asyncio.to_thread(session._ledger.append, fragment):
        return
    session._last_end["user"] = timestamp
    caption = session._transcript.feed(
        session_id=session.session_id, trace_id=session._indicator_trace_id,
        event_id=identifier, role="user", text=text,
        start_ms=timestamp, end_ms=timestamp,
        attachments=attachments,
    )
    if session._bus is not None:
        await session._bus.publish(caption)
    await session._send_json({
        "type": "transcript", "role": "user", "text": caption.text,
        "fragment": text, "event_id": identifier, "is_final": True,
        "start_ms": timestamp, "end_ms": timestamp,
    })


async def attach_appshot(
    session: LiveVoiceSession, image: bytes, mime: str, note: str
) -> bool:
    """Put an appshot into the thinking backend's context, silently."""
    if not session.is_active or session._recovering or session._resume_needs_input:
        return False
    from dodaios.core.image_references import appshot_context

    note += "\n\n" + appshot_context(session.session_id, image, mime, session._config)
    await session._connection.send(
        {
            "type": "session.thinking.append",
            "delegation_id": None,
            "content": (
                "The user just took an appshot of their front window. It is "
                "in your backend's context. Delegate any question about what "
                "they are looking at; do not describe it yourself, and do "
                "not comment on the appshot unless asked."
            ),
        }
    )
    await session._connection.send(
        {
            "type": "response.item.create",
            "item": {
                "type": "message",
                "role": "user",
                "content": [
                    {"type": "input_text", "text": note},
                    {
                        "type": "input_image",
                        "image_url": f"data:{mime};base64,"
                        + base64.b64encode(image).decode("ascii"),
                    },
                ],
            },
        }
    )
    return True
